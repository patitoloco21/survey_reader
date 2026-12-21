"""Gestor unico y seguro de escritura en Excel con respaldo y preservacion OOXML.

Caracteristicas clave:
- Unico responsable de todas las escrituras sobre el archivo Excel de destino.
- Crea respaldo automatico (.bak.xlsx) antes de modificar el archivo.
- Conserva estilos, formatos, formulas y hojas secundarias.
- Detecta graficas, dibujos, imagenes o extensiones XML (x14:dataValidations)
  que openpyxl perderia, y activa automaticamente el escritor OOXML quirurgico
  que preserva byte-a-byte el resto del libro.
- Escritura atomica: escribe a copia temporal, verifica integridad con lectura
  de comprobacion y reemplaza el archivo destino con os.replace().
- Politica de folios configurable: por_archivo | por_lote | por_jornada | por_evento.
"""
from __future__ import annotations

import os
import re
import shutil
import threading
import xml.etree.ElementTree as ET
import zipfile
from copy import copy
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

import openpyxl
from openpyxl.utils import column_index_from_string, get_column_letter

from . import config
from .journey_config import (
    JourneyConfig,
    find_next_available_row_fast,
    inspect_xlsx_advanced_features,
)
from .logger import get_logger
from .models import CedulaResult
from .persistence import SessionStore

log = get_logger("excel_manager")

_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_EXCEL_EPOCH = date(1899, 12, 30)


def format_folio(number: int, zero_pad: int = 2) -> str:
    return str(int(number)).zfill(max(1, int(zero_pad)))


def _parse_date_value(raw: str) -> Optional[date]:
    s = (raw or "").strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d", "%d/%m/%y", "%d-%m-%y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _date_to_excel_serial(d: date) -> int:
    return (d - _EXCEL_EPOCH).days


def _coerce_cell_value(col: str, raw_val: Any, journey: JourneyConfig) -> Tuple[Any, str]:
    """Convierte el valor segun tipo de campo. Devuelve (valor_tipado, tipo_xml)."""
    if raw_val is None:
        return None, "empty"
    if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
        return raw_val, "number"
    if isinstance(raw_val, datetime):
        return raw_val.date(), "date"
    if isinstance(raw_val, date):
        return raw_val, "date"

    text = str(raw_val).strip()
    if text == "":
        return None, "empty"

    fspec = journey.field_by_column(col)
    if fspec is not None:
        if fspec.ocr_hint == "integer" and text.isdigit():
            return int(text), "number"
        if fspec.ocr_hint == "date":
            parsed = _parse_date_value(text)
            if parsed is not None:
                return parsed, "date"
    return text, "string"


class ExcelManager:
    """Gestor transaccional unico para lectura/escritura segura en archivos Excel."""

    def __init__(
        self,
        excel_path: Path,
        journey: JourneyConfig,
        backups_dir: Optional[Path] = None,
        store: Optional[SessionStore] = None,
        event_key: str = "",
    ):
        self.excel_path = Path(excel_path)
        self.journey = journey
        self.backups_dir = Path(backups_dir or config.BACKUPS_DIR)
        self.store = store
        self.event_key = event_key
        self._lock = threading.Lock()
        self._backup_created: Optional[Path] = None
        self._batch_folio_counter: int = journey.folio.start_number - 1

        if not self.excel_path.exists():
            raise FileNotFoundError(f"El archivo Excel no existe: {self.excel_path}")

        self.advanced_features, self.use_ooxml_preservation = inspect_xlsx_advanced_features(
            self.excel_path
        )
        if self.use_ooxml_preservation:
            log.info(
                "ExcelManager en modo OOXML quirurgico para %s (elementos preservados: %s)",
                self.excel_path.name,
                ", ".join(self.advanced_features),
            )

    def ensure_backup(self) -> Path:
        """Genera una copia de seguridad antes de la primera modificacion de sesion."""
        if self._backup_created and self._backup_created.exists():
            return self._backup_created
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_name = f"{self.excel_path.stem}_backup_{stamp}{self.excel_path.suffix}"
        backup_path = self.backups_dir / backup_name
        shutil.copy2(self.excel_path, backup_path)
        self._backup_created = backup_path
        log.info("Respaldo de Excel creado: %s", backup_path)
        return backup_path

    def get_next_available_row(self) -> int:
        next_row, _ = find_next_available_row_fast(
            self.excel_path, self.journey.sheet_name, self.journey.start_row
        )
        return max(self.journey.start_row, next_row)

    def _get_max_folio_in_excel(self) -> int:
        """Obtiene el folio numerico maximo existente en la columna configurada."""
        folio_col = self.journey.folio.column
        col_idx = column_index_from_string(folio_col)
        next_row = self.get_next_available_row()
        if next_row <= self.journey.start_row:
            return self.journey.folio.start_number - 1

        max_val = self.journey.folio.start_number - 1
        wb = openpyxl.load_workbook(self.excel_path, read_only=True, data_only=True)
        try:
            ws = wb[self.journey.sheet_name]
            for row in ws.iter_rows(
                min_row=self.journey.start_row,
                max_row=next_row - 1,
                min_col=col_idx,
                max_col=col_idx,
                values_only=True,
            ):
                val = row[0]
                if val is None:
                    continue
                s = str(val).strip()
                if s.isdigit():
                    max_val = max(max_val, int(s))
        finally:
            wb.close()
        return max_val

    def allocate_next_folios(self, count: int) -> List[Tuple[int, str]]:
        """Reserva folios secuenciales respetando la politica configurada sin sobrescribir."""
        if count <= 0:
            return []
        policy = (self.journey.folio.policy or "por_archivo").lower()
        zero_pad = self.journey.folio.zero_pad

        if policy == "por_lote":
            base = max(self._batch_folio_counter, self.journey.folio.start_number - 1)
            allocated = [(base + i, format_folio(base + i, zero_pad)) for i in range(1, count + 1)]
            self._batch_folio_counter = base + count
            return allocated

        excel_max = self._get_max_folio_in_excel()

        if policy in ("por_jornada", "por_evento") and self.store is not None:
            scope = (
                f"jornada:{self.journey.id}"
                if policy == "por_jornada"
                else f"evento:{self.journey.id}:{self.event_key or self.excel_path.stem}"
            )
            db_max = self.store.get_folio_counter(scope)
            base = max(excel_max, db_max, self.journey.folio.start_number - 1)
            allocated = [(base + i, format_folio(base + i, zero_pad)) for i in range(1, count + 1)]
            self.store.set_folio_counter(scope, base + count)
            return allocated

        # Politica por defecto: por_archivo (continua despues del mayor folio del Excel)
        base = max(excel_max, self.journey.folio.start_number - 1)
        return [(base + i, format_folio(base + i, zero_pad)) for i in range(1, count + 1)]

    def build_row_mapping(
        self,
        cedula: CedulaResult,
        folio_num: int,
        folio_str: str,
        operator_name: str = "",
    ) -> Dict[str, Any]:
        """Construye el diccionario columna -> valor para una cedula lista para guardar."""
        row_data: Dict[str, Any] = {}

        # 1. Constantes especificas de la jornada
        for col, const_val in self.journey.constants.items():
            row_data[col.upper()] = const_val

        # 2. Campos reconocidos o corregidos
        for fr in cedula.fields.values():
            col = fr.column.upper()
            if fr.recognition_type == "AUTO":
                continue
            if fr.recognition_type == "CONFIGURABLE":
                continue
            row_data[col] = fr.value

        # 3. Folio automatico (nunca por OCR)
        if self.journey.folio.enabled:
            row_data[self.journey.folio.column.upper()] = (
                folio_num if self.journey.folio.as_integer else folio_str
            )

        # 4. Columna AF (persona que realizo la captura, configurable)
        af_col = self.journey.column_af.column
        if af_col:
            af_val = operator_name.strip() or self.journey.column_af.default_value.strip()
            if af_val:
                row_data[af_col.upper()] = af_val

        # 5. Categorias manuales de comentarios (AG-AN): exclusivamente seleccion del usuario
        if self.journey.comment_classification.enabled:
            mark_val = self.journey.comment_classification.mark_value
            for cat_col in self.journey.comment_classification.categories:
                col_u = cat_col.upper()
                if cedula.manual_categories.get(col_u, False):
                    row_data[col_u] = mark_val
                else:
                    row_data.pop(col_u, None)

        return row_data

    def append_cedulas(
        self,
        cedulas: List[CedulaResult],
        operator_name: str = "",
    ) -> List[Tuple[CedulaResult, str, int]]:
        """Inserta una o varias cedulas en bloque de forma atomica y verificada.

        Devuelve lista de tuplas (cedula, folio_str, excel_row).
        Nunca reinserta cedulas que ya tienen estado guardado en Excel.
        """
        to_write = [c for c in cedulas if not c.is_saved_to_excel]
        if not to_write:
            return []

        with self._lock:
            self.ensure_backup()
            start_target_row = self.get_next_available_row()
            folios = self.allocate_next_folios(len(to_write))

            planned_rows: List[Tuple[int, Dict[str, Any]]] = []
            assignments: List[Tuple[CedulaResult, str, int]] = []
            for idx, (cedula, (f_num, f_str)) in enumerate(zip(to_write, folios)):
                target_row = start_target_row + idx
                row_map = self.build_row_mapping(
                    cedula, f_num, f_str, operator_name=operator_name
                )
                planned_rows.append((target_row, row_map))
                assignments.append((cedula, f_str, target_row))

            if self.use_ooxml_preservation:
                self._write_ooxml_atomic(planned_rows)
            else:
                self._write_openpyxl_atomic(planned_rows)

            log.info(
                "Escritas %d cedula(s) en %s (hoja '%s', filas %d-%d)",
                len(planned_rows),
                self.excel_path.name,
                self.journey.sheet_name,
                planned_rows[0][0],
                planned_rows[-1][0],
            )
            return assignments

    # --- Estrategia 1: Escritura openpyxl atomica para libros estandar ---

    def _write_openpyxl_atomic(self, planned_rows: List[Tuple[int, Dict[str, Any]]]) -> None:
        tmp_path = self.excel_path.with_name(f".{self.excel_path.stem}.tmp{self.excel_path.suffix}")
        try:
            wb = openpyxl.load_workbook(self.excel_path)
            if self.journey.sheet_name not in wb.sheetnames:
                raise ValueError(
                    f"La hoja '{self.journey.sheet_name}' no existe en {self.excel_path.name}"
                )
            ws = wb[self.journey.sheet_name]
            template_row = self.journey.start_row

            for target_row, row_map in planned_rows:
                # Comprobar que la fila destino no sobrescribe registros existentes
                for col_letter in row_map:
                    c_idx = column_index_from_string(col_letter)
                    existing = ws.cell(target_row, c_idx).value
                    if existing is not None and str(existing).strip() != "":
                        raise RuntimeError(
                            f"Proteccion anti-sobrescritura: la celda {col_letter}{target_row} ya tiene valor"
                        )

                for col_letter, raw_val in row_map.items():
                    c_idx = column_index_from_string(col_letter)
                    typed_val, val_kind = _coerce_cell_value(col_letter, raw_val, self.journey)
                    if val_kind == "empty":
                        continue
                    cell = ws.cell(target_row, c_idx)
                    # Clonar estilo de la fila plantilla si existe
                    if target_row != template_row:
                        src_cell = ws.cell(template_row, c_idx)
                        if src_cell.has_style:
                            cell.font = copy(src_cell.font)
                            cell.fill = copy(src_cell.fill)
                            cell.border = copy(src_cell.border)
                            cell.alignment = copy(src_cell.alignment)
                            cell.number_format = src_cell.number_format
                    cell.value = typed_val
                    if val_kind == "date" and cell.number_format == "General":
                        cell.number_format = "dd/mm/yyyy"

            wb.save(tmp_path)
            wb.close()

            self._verify_written_file(tmp_path, planned_rows)
            os.replace(tmp_path, self.excel_path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    # --- Estrategia 2: Escritura OOXML quirurgica (preserva graficas, dibujos y extLst) ---

    def _find_sheet_zip_path(self, zf: zipfile.ZipFile) -> str:
        ns = {"m": _NS_MAIN}
        wb_xml = ET.fromstring(zf.read("xl/workbook.xml"))
        rels_xml = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rel_map = {e.attrib["Id"]: e.attrib["Target"] for e in rels_xml}
        for s in wb_xml.findall(".//m:sheet", ns):
            if s.attrib.get("name") == self.journey.sheet_name:
                rid = s.attrib.get(
                    "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
                )
                if rid and rid in rel_map:
                    t = rel_map[rid].lstrip("/")
                    return t if t.startswith("xl/") else f"xl/{t}"
        raise ValueError(
            f"La hoja '{self.journey.sheet_name}' no existe en {self.excel_path.name}"
        )

    def _extract_template_styles(
        self, sheet_bytes: bytes
    ) -> Tuple[Dict[str, str], Optional[str], set]:
        """Extrae estilos (atributo s='...') por columna de la fila plantilla y filas existentes."""
        ns = {"m": _NS_MAIN}
        root = ET.fromstring(sheet_bytes)
        styles_by_col: Dict[str, str] = {}
        template_spans: Optional[str] = None
        existing_row_nums: set = set()
        populated_row_nums: set = set()

        for row_el in root.findall(".//m:sheetData/m:row", ns):
            rnum = int(row_el.attrib.get("r", 0))
            existing_row_nums.add(rnum)
            has_val = False
            for c_el in row_el.findall("m:c", ns):
                v_el = c_el.find("m:v", ns)
                is_el = c_el.find("m:is", ns)
                if (v_el is not None and (v_el.text or "").strip() != "") or (
                    is_el is not None and "".join(is_el.itertext()).strip() != ""
                ):
                    has_val = True
                    break
            if has_val:
                populated_row_nums.add(rnum)

            if rnum == self.journey.start_row or (not styles_by_col and has_val and rnum >= self.journey.start_row):
                template_spans = row_el.attrib.get("spans")
                for c_el in row_el.findall("m:c", ns):
                    ref = c_el.attrib.get("r", "")
                    m = re.match(r"^([A-Z]+)", ref)
                    if m and "s" in c_el.attrib:
                        styles_by_col[m.group(1)] = c_el.attrib["s"]

        return styles_by_col, template_spans, populated_row_nums

    def _build_ooxml_row(
        self,
        row_num: int,
        row_map: Dict[str, Any],
        styles_by_col: Dict[str, str],
        spans: Optional[str],
    ) -> str:
        # Ordenar celdas por indice de columna ascendente (requisito OOXML)
        ordered_cols = sorted(
            set(row_map.keys()) | set(styles_by_col.keys()),
            key=column_index_from_string,
        )
        cells_xml: List[str] = []
        for col in ordered_cols:
            ref = f"{col}{row_num}"
            s_attr = f' s="{styles_by_col[col]}"' if col in styles_by_col else ""
            raw_val = row_map.get(col)
            typed_val, kind = _coerce_cell_value(col, raw_val, self.journey)
            if kind == "empty":
                if s_attr:
                    cells_xml.append(f'<c r="{ref}"{s_attr}/>')
                continue
            if kind == "number":
                cells_xml.append(f'<c r="{ref}"{s_attr}><v>{typed_val}</v></c>')
            elif kind == "date":
                serial = _date_to_excel_serial(typed_val)
                cells_xml.append(f'<c r="{ref}"{s_attr}><v>{serial}</v></c>')
            else:
                escaped = xml_escape(str(typed_val))
                cells_xml.append(
                    f'<c r="{ref}"{s_attr} t="inlineStr">'
                    f'<is><t xml:space="preserve">{escaped}</t></is></c>'
                )

        spans_attr = f' spans="{spans}"' if spans else ""
        return f'<row r="{row_num}"{spans_attr}>' + "".join(cells_xml) + "</row>"

    def _write_ooxml_atomic(self, planned_rows: List[Tuple[int, Dict[str, Any]]]) -> None:
        tmp_path = self.excel_path.with_name(f".{self.excel_path.stem}.tmp{self.excel_path.suffix}")
        try:
            with zipfile.ZipFile(self.excel_path, "r") as zin:
                sheet_zip_path = self._find_sheet_zip_path(zin)
                sheet_bytes = zin.read(sheet_zip_path)
                styles_by_col, template_spans, populated_rows = self._extract_template_styles(
                    sheet_bytes
                )

                for target_row, _ in planned_rows:
                    if target_row in populated_rows:
                        raise RuntimeError(
                            f"Proteccion anti-sobrescritura: la fila {target_row} ya contiene datos"
                        )

                sheet_text = sheet_bytes.decode("utf-8")
                close_tag = "</sheetData>"
                if close_tag not in sheet_text:
                    raise RuntimeError("Estructura XML inesperada: falta </sheetData>")

                for target_row, row_map in planned_rows:
                    row_xml = self._build_ooxml_row(
                        target_row, row_map, styles_by_col, template_spans
                    )
                    # Si ya existe un elemento <row r="N"> vacio (solo estilos), reemplazarlo in-place
                    existing_pat = re.compile(
                        rf'<row\b[^>]*\br="{target_row}"[^>]*(?:/>|>.*?</row>)',
                        re.DOTALL,
                    )
                    if existing_pat.search(sheet_text):
                        sheet_text = existing_pat.sub(lambda _: row_xml, sheet_text, count=1)
                    else:
                        # Insertar respetando el orden estrictamente ascendente de r en OOXML
                        inserted = False
                        for m in re.finditer(r'<row\b[^>]*\br="(\d+)"', sheet_text):
                            if int(m.group(1)) > target_row:
                                pos = m.start()
                                sheet_text = sheet_text[:pos] + row_xml + sheet_text[pos:]
                                inserted = True
                                break
                        if not inserted:
                            sheet_text = sheet_text.replace(
                                close_tag, row_xml + close_tag, 1
                            )

                new_sheet_bytes = sheet_text.encode("utf-8")
                # Validar que el XML resultante sea 100% bien formado
                ET.fromstring(new_sheet_bytes)

                with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                    for item in zin.infolist():
                        if item.filename == sheet_zip_path:
                            zout.writestr(item, new_sheet_bytes)
                        else:
                            zout.writestr(item, zin.read(item.filename))

            self._verify_written_file(tmp_path, planned_rows)
            os.replace(tmp_path, self.excel_path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    def _verify_written_file(
        self, candidate_path: Path, planned_rows: List[Tuple[int, Dict[str, Any]]]
    ) -> None:
        """Verifica integridad del archivo temporal antes del reemplazo definitivo."""
        with zipfile.ZipFile(candidate_path, "r") as zf:
            bad = zf.testzip()
            if bad is not None:
                raise IOError(f"Archivo Excel temporal corrupto en miembro ZIP: {bad}")

        min_r = min(r for r, _ in planned_rows)
        max_r = max(r for r, _ in planned_rows)
        wb = openpyxl.load_workbook(candidate_path, read_only=True, data_only=False)
        try:
            if self.journey.sheet_name not in wb.sheetnames:
                raise IOError("Verificacion fallida: hoja destino ausente tras guardado")
            ws = wb[self.journey.sheet_name]
            readback: Dict[int, Tuple[Any, ...]] = {}
            for r_idx, vals in enumerate(
                ws.iter_rows(min_row=min_r, max_row=max_r, max_col=45, values_only=True),
                start=min_r,
            ):
                readback[r_idx] = vals

            for target_row, row_map in planned_rows:
                vals = readback.get(target_row)
                if vals is None:
                    raise IOError(f"Verificacion fallida: fila {target_row} no encontrada")
                for col_letter, expected_raw in row_map.items():
                    typed_exp, kind = _coerce_cell_value(col_letter, expected_raw, self.journey)
                    if kind == "empty":
                        continue
                    c_idx = column_index_from_string(col_letter) - 1
                    actual = vals[c_idx] if c_idx < len(vals) else None
                    if actual is None:
                        raise IOError(
                            f"Verificacion fallida: celda {col_letter}{target_row} quedo vacia"
                        )
        finally:
            wb.close()
