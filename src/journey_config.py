"""Configuracion multi-jornada e identificacion automatica a partir del archivo Excel."""
from __future__ import annotations

import json
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
from openpyxl.utils import get_column_letter

from . import config
from .logger import get_logger
from .models import FieldType

log = get_logger("journey_config")


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    s = str(value).strip().lower()
    s = "".join(
        ch for ch in unicodedata.normalize("NFD", s) if unicodedata.category(ch) != "Mn"
    )
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


@dataclass
class OMROptionSpec:
    label: str
    roi: Optional[Tuple[float, float, float, float]] = None


@dataclass
class FieldSpec:
    id: str
    column: str
    label: str
    type: FieldType
    required: bool = True
    omr_mode: str = "single"  # single | checkbox
    omr_options: List[OMROptionSpec] = field(default_factory=list)
    checkbox_true_value: str = "SÍ"
    checkbox_false_value: str = "NO"
    ocr_roi: Optional[Tuple[float, float, float, float]] = None
    ocr_hint: str = "text"  # text | date | integer | name | comment
    default_when_skipped: str = "N/A"
    conditional_on: Optional[Dict[str, Any]] = None
    allowed_values: List[str] = field(default_factory=list)
    constant_value: Optional[str] = None
    validation: Dict[str, Any] = field(default_factory=dict)

    @property
    def has_calibrated_roi(self) -> bool:
        if self.type == FieldType.OMR:
            return bool(self.omr_options) and all(o.roi is not None for o in self.omr_options)
        if self.type == FieldType.OCR:
            return self.ocr_roi is not None
        return True


@dataclass
class FolioConfig:
    column: str = "A"
    policy: str = "por_archivo"  # por_jornada | por_evento | por_archivo | por_lote
    zero_pad: int = 2
    as_integer: bool = True
    start_number: int = 1
    enabled: bool = True


@dataclass
class ColumnAFConfig:
    column: Optional[str] = "AF"
    mode: str = "manual"  # manual | configured_user | default_value
    default_value: str = ""


@dataclass
class CommentClassificationConfig:
    enabled: bool = True
    comment_column: Optional[str] = "AD"
    require_classification_when_comment_present: bool = True
    mark_value: Any = 1
    categories: Dict[str, str] = field(default_factory=dict)


@dataclass
class JourneyConfig:
    id: str
    name: str
    verified: bool
    excel_headers_verified: bool
    rois_verified: bool
    verification_notes: List[str]
    sheet_name: str
    header_row: int
    header_rows: List[int]
    start_row: int
    expected_headers: Dict[str, str]
    min_header_match_ratio: float
    ref_width: float
    ref_height: float
    pages_per_cedula: int
    reference_pdf: Optional[str]
    constants: Dict[str, str]
    folio: FolioConfig
    column_af: ColumnAFConfig
    comment_classification: CommentClassificationConfig
    fields: List[FieldSpec]
    thresholds: config.ConfidenceThresholds
    blue_cfg: config.BlueConfig
    detection_cfg: config.DetectionConfig
    alignment_cfg: config.AlignmentConfig
    source_path: Optional[Path] = None

    def field_by_id(self, field_id: str) -> Optional[FieldSpec]:
        for f in self.fields:
            if f.id == field_id:
                return f
        return None

    def field_by_column(self, col: str) -> Optional[FieldSpec]:
        col_u = col.upper()
        for f in self.fields:
            if f.column.upper() == col_u:
                return f
        return None

    def omr_fields(self) -> List[FieldSpec]:
        return [f for f in self.fields if f.type == FieldType.OMR]

    def ocr_fields(self) -> List[FieldSpec]:
        return [f for f in self.fields if f.type == FieldType.OCR]

    def uncalibrated_fields(self) -> List[str]:
        return [
            f"{f.column}:{f.label}"
            for f in self.fields
            if f.type in (FieldType.OMR, FieldType.OCR) and not f.has_calibrated_roi
        ]

    @property
    def is_capture_ready(self) -> bool:
        """True solo si encabezados Excel y ROIs de cedula estan verificados."""
        return (
            self.verified
            and self.excel_headers_verified
            and self.rois_verified
            and len(self.uncalibrated_fields()) == 0
        )

    def scale_for(self, page_width_px: int, page_width_pt: float) -> float:
        return (page_width_px / float(page_width_pt)) * (page_width_pt / self.ref_width)


@dataclass
class ExcelInspectionResult:
    """Resultado de inspeccion estructural de un archivo Excel seleccionado."""

    excel_path: Path
    sheets: List[str]
    detected_journey: Optional[JourneyConfig] = None
    candidate_matches: List[Tuple[JourneyConfig, float]] = field(default_factory=list)
    is_compatible: bool = False
    header_mismatches: List[str] = field(default_factory=list)
    advanced_features: List[str] = field(default_factory=list)
    requires_ooxml_preservation: bool = False
    next_available_row: Optional[int] = None
    existing_data_rows: int = 0
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def load_journey_config(path: Path) -> JourneyConfig:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    excel = data["excel"]
    tpl = data.get("template", {})
    ref = tpl.get("reference", {})
    folio_raw = data.get("folio", {})
    af_raw = data.get("column_af", {})
    cc_raw = data.get("comment_classification", {})

    fields: List[FieldSpec] = []
    for item in data.get("fields", []):
        opts = [
            OMROptionSpec(
                label=str(o["label"]),
                roi=tuple(float(v) for v in o["roi"]) if o.get("roi") else None,
            )
            for o in item.get("omr_options", [])
        ]
        ocr_roi_raw = item.get("ocr_roi")
        fields.append(
            FieldSpec(
                id=str(item["id"]),
                column=str(item["column"]).upper(),
                label=str(item["label"]),
                type=FieldType(item["type"]),
                required=bool(item.get("required", True)),
                omr_mode=str(item.get("omr_mode", "single")),
                omr_options=opts,
                checkbox_true_value=str(item.get("checkbox_true_value", "SÍ")),
                checkbox_false_value=str(item.get("checkbox_false_value", "NO")),
                ocr_roi=tuple(float(v) for v in ocr_roi_raw) if ocr_roi_raw else None,
                ocr_hint=str(item.get("ocr_hint", "text")),
                default_when_skipped=str(item.get("default_when_skipped", "N/A")),
                conditional_on=item.get("conditional_on"),
                allowed_values=list(item.get("allowed_values", [])),
                constant_value=item.get("constant_value"),
                validation=dict(item.get("validation", {})),
            )
        )

    t_raw = data.get("thresholds", {})
    thresholds = config.ConfidenceThresholds(
        **{k: v for k, v in t_raw.items() if k in config.ConfidenceThresholds.__dataclass_fields__}
    )
    b_raw = data.get("blue_config", {})
    blue_cfg = config.BlueConfig(
        **{
            k: tuple(v) if isinstance(v, list) else v
            for k, v in b_raw.items()
            if k in config.BlueConfig.__dataclass_fields__
        }
    )
    d_raw = data.get("detection_config", {})
    detection_cfg = config.DetectionConfig(
        **{k: v for k, v in d_raw.items() if k in config.DetectionConfig.__dataclass_fields__}
    )
    a_raw = data.get("alignment_config", {})
    alignment_cfg = config.AlignmentConfig(
        **{k: v for k, v in a_raw.items() if k in config.AlignmentConfig.__dataclass_fields__}
    )

    header_rows = list(excel.get("header_rows") or [int(excel.get("header_row", 1))])
    return JourneyConfig(
        id=str(data["id"]),
        name=str(data["name"]),
        verified=bool(data.get("verified", False)),
        excel_headers_verified=bool(data.get("excel_headers_verified", False)),
        rois_verified=bool(data.get("rois_verified", False)),
        verification_notes=list(data.get("verification_notes", [])),
        sheet_name=str(excel["sheet_name"]),
        header_row=int(excel.get("header_row", header_rows[-1])),
        header_rows=[int(r) for r in header_rows],
        start_row=int(excel["start_row"]),
        expected_headers={k.upper(): str(v) for k, v in excel.get("expected_headers", {}).items()},
        min_header_match_ratio=float(excel.get("min_header_match_ratio", 0.70)),
        ref_width=float(ref.get("width", 612.0)),
        ref_height=float(ref.get("height", 792.0)),
        pages_per_cedula=int(tpl.get("pages_per_cedula", 1)),
        reference_pdf=tpl.get("reference_pdf"),
        constants={k.upper(): str(v) for k, v in data.get("constants", {}).items()},
        folio=FolioConfig(
            column=str(folio_raw.get("column", "A")).upper(),
            policy=str(folio_raw.get("policy", "por_archivo")),
            zero_pad=int(folio_raw.get("zero_pad", 2)),
            as_integer=bool(folio_raw.get("as_integer", True)),
            start_number=int(folio_raw.get("start_number", 1)),
            enabled=bool(folio_raw.get("enabled", True)),
        ),
        column_af=ColumnAFConfig(
            column=str(af_raw["column"]).upper() if af_raw.get("column") else None,
            mode=str(af_raw.get("mode", "manual")),
            default_value=str(af_raw.get("default_value", "")),
        ),
        comment_classification=CommentClassificationConfig(
            enabled=bool(cc_raw.get("enabled", True)),
            comment_column=(
                str(cc_raw["comment_column"]).upper() if cc_raw.get("comment_column") else None
            ),
            require_classification_when_comment_present=bool(
                cc_raw.get("require_classification_when_comment_present", True)
            ),
            mark_value=cc_raw.get("mark_value", 1),
            categories={k.upper(): str(v) for k, v in cc_raw.get("categories", {}).items()},
        ),
        fields=fields,
        thresholds=thresholds,
        blue_cfg=blue_cfg,
        detection_cfg=detection_cfg,
        alignment_cfg=alignment_cfg,
        source_path=path,
    )


def inspect_xlsx_advanced_features(excel_path: Path) -> Tuple[List[str], bool]:
    """Detecta graficas, dibujos, imagenes, macros o extLst que openpyxl podria perder."""
    features: List[str] = []
    requires_ooxml = False
    try:
        with zipfile.ZipFile(excel_path, "r") as zf:
            names = zf.namelist()
            charts = [n for n in names if "xl/charts/" in n and n.endswith(".xml")]
            drawings = [n for n in names if "xl/drawings/" in n and n.endswith(".xml")]
            media = [n for n in names if "xl/media/" in n]
            pivots = [n for n in names if "xl/pivotTables/" in n]
            vba = [n for n in names if "vbaProject" in n]
            if charts:
                features.append(f"graficas ({len(charts)})")
                requires_ooxml = True
            if drawings:
                features.append(f"dibujos ({len(drawings)})")
                requires_ooxml = True
            if media:
                features.append(f"imagenes ({len(media)})")
                requires_ooxml = True
            if pivots:
                features.append(f"tablas dinamicas ({len(pivots)})")
                requires_ooxml = True
            if vba:
                features.append("macros VBA")
                requires_ooxml = True
            # Revisar extLst (p. ej. x14:dataValidations entre hojas) en worksheets
            for n in names:
                if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"):
                    raw = zf.read(n)
                    if b"x14:dataValidations" in raw or b"<extLst>" in raw:
                        features.append("extensiones XML / validaciones avanzadas (extLst)")
                        requires_ooxml = True
                        break
    except Exception as exc:
        log.warning("No se pudo inspeccionar estructura ZIP de %s: %s", excel_path.name, exc)
    return features, requires_ooxml


def _read_combined_headers(ws, header_rows: List[int], max_col: int = 50) -> Dict[str, str]:
    """Lee encabezados combinando filas de encabezado (soporta celdas combinadas multi-fila)."""
    max_r = max(header_rows)
    row_values: Dict[int, List[Any]] = {}
    for idx, row in enumerate(
        ws.iter_rows(min_row=1, max_row=max_r, max_col=max_col, values_only=True),
        start=1,
    ):
        if idx in header_rows:
            row_values[idx] = list(row)

    headers: Dict[str, str] = {}
    for col_idx in range(1, max_col + 1):
        parts: List[str] = []
        for r in sorted(header_rows):
            vals = row_values.get(r, [])
            if col_idx - 1 < len(vals) and vals[col_idx - 1] is not None:
                text = str(vals[col_idx - 1]).strip()
                if text:
                    parts.append(text)
        if parts:
            headers[get_column_letter(col_idx)] = " | ".join(parts)
    return headers


def _compare_headers(
    expected: Dict[str, str], actual: Dict[str, str]
) -> Tuple[float, List[str]]:
    if not expected:
        return 1.0, []
    matched = 0
    mismatches: List[str] = []
    for col, exp_text in expected.items():
        act_text = actual.get(col, "")
        n_exp = _normalize_text(exp_text)
        n_act = _normalize_text(act_text)
        if not n_act:
            mismatches.append(f"Columna {col}: esperado '{exp_text}', encontrado vacio")
            continue
        if n_exp == n_act or n_exp in n_act or n_act in n_exp:
            matched += 1
        else:
            # Similitud por tokens significativos (>=3 chars) para tolerar typos menores de encabezados
            exp_tokens = {t for t in n_exp.split() if len(t) >= 3}
            act_tokens = {t for t in n_act.split() if len(t) >= 3}
            overlap = (
                len(exp_tokens & act_tokens) / max(1, len(exp_tokens))
                if exp_tokens
                else 0.0
            )
            if overlap >= 0.5:
                matched += 1
            else:
                mismatches.append(
                    f"Columna {col}: esperado '{exp_text}', encontrado '{act_text}'"
                )
    return matched / len(expected), mismatches


class JourneyRegistry:
    """Registro de jornadas configuradas en config/jornadas/*.json."""

    def __init__(self, jornadas_dir: Optional[Path] = None):
        self.jornadas_dir = Path(jornadas_dir or config.JORNADAS_DIR)
        self._journeys: Dict[str, JourneyConfig] = {}
        self.reload()

    def reload(self) -> None:
        self._journeys.clear()
        if not self.jornadas_dir.exists():
            return
        for path in sorted(self.jornadas_dir.glob("*.json")):
            try:
                jc = load_journey_config(path)
                self._journeys[jc.id] = jc
                log.debug("Jornada cargada: %s (%s)", jc.id, jc.name)
            except Exception as exc:
                log.error("Error cargando configuracion de jornada %s: %s", path.name, exc)

    def list_journeys(self) -> List[JourneyConfig]:
        return list(self._journeys.values())

    def get(self, journey_id: str) -> Optional[JourneyConfig]:
        return self._journeys.get(journey_id)

    def inspect_excel(
        self, excel_path: Path, journey_override: Optional[JourneyConfig] = None
    ) -> ExcelInspectionResult:
        """Abre el Excel en modo lectura, identifica la jornada y valida estructura."""
        excel_path = Path(excel_path)
        if not excel_path.exists():
            return ExcelInspectionResult(
                excel_path=excel_path,
                sheets=[],
                errors=[f"El archivo Excel no existe: {excel_path}"],
            )
        if excel_path.suffix.lower() not in (".xlsx", ".xlsm"):
            return ExcelInspectionResult(
                excel_path=excel_path,
                sheets=[],
                errors=[
                    f"Formato no soportado ({excel_path.suffix}). Se requiere .xlsx o .xlsm."
                ],
            )

        adv_features, requires_ooxml = inspect_xlsx_advanced_features(excel_path)

        try:
            wb = openpyxl.load_workbook(excel_path, read_only=True, data_only=False)
        except Exception as exc:
            return ExcelInspectionResult(
                excel_path=excel_path,
                sheets=[],
                errors=[f"No se pudo abrir el archivo Excel: {exc}"],
            )

        try:
            sheets = list(wb.sheetnames)
            candidates_pool = (
                [journey_override] if journey_override is not None else self.list_journeys()
            )
            matches: List[Tuple[JourneyConfig, float, List[str]]] = []

            for jc in candidates_pool:
                if jc.sheet_name not in sheets:
                    continue
                ws = wb[jc.sheet_name]
                actual_headers = _read_combined_headers(ws, jc.header_rows, max_col=45)
                score, mismatches = _compare_headers(jc.expected_headers, actual_headers)
                if score >= jc.min_header_match_ratio:
                    matches.append((jc, score, mismatches))

            matches.sort(key=lambda item: item[1], reverse=True)
            result = ExcelInspectionResult(
                excel_path=excel_path,
                sheets=sheets,
                candidate_matches=[(m[0], round(m[1], 3)) for m in matches],
                advanced_features=adv_features,
                requires_ooxml_preservation=requires_ooxml,
            )

            if adv_features:
                result.warnings.append(
                    "El Excel contiene elementos avanzados ("
                    + ", ".join(adv_features)
                    + "). Se activara el modo de escritura OOXML quirurgico para evitar perdida de graficas, dibujos o validaciones."
                )

            if len(matches) == 0:
                result.errors.append(
                    "No se pudo identificar una configuracion de jornada valida para este Excel. "
                    "Verifica el nombre de hoja y encabezados o selecciona la jornada manualmente."
                )
                return result

            if len(matches) > 1 and abs(matches[0][1] - matches[1][1]) < 0.05:
                result.errors.append(
                    "Multiples jornadas coinciden con la estructura del Excel ("
                    + ", ".join(m[0].name for m in matches)
                    + "). Selecciona la jornada explicitamente; el sistema no adivina la jornada."
                )
                return result

            chosen, score, mismatches = matches[0]
            result.detected_journey = chosen
            result.header_mismatches = mismatches
            result.is_compatible = True

            if mismatches:
                result.warnings.append(
                    f"Coincidencia estructural de encabezados: {score * 100:.1f}%. "
                    f"Diferencias detectadas ({len(mismatches)}): "
                    + "; ".join(mismatches[:5])
                )

            if not chosen.is_capture_ready:
                result.warnings.append(
                    "La configuracion de esta jornada aun tiene elementos pendientes de calibracion/verificacion "
                    f"({len(chosen.uncalibrated_fields())} campos sin ROI calibrada). "
                    "La captura productiva permanecera bloqueada hasta calibrar las ROIs reales."
                )

            # Determinar siguiente fila disponible leyendo rapido via XML o iter_rows acotado
            next_row, existing_rows = find_next_available_row_fast(
                excel_path, chosen.sheet_name, chosen.start_row
            )
            result.next_available_row = next_row
            result.existing_data_rows = existing_rows
            return result
        finally:
            wb.close()


def find_next_available_row_fast(
    excel_path: Path, sheet_name: str, start_row: int
) -> Tuple[int, int]:
    """Encuentra la siguiente fila vacia sin recorrer 1M de filas vacias con estilo.

    Lee directamente los nodos <row> poblados del XML de la hoja en el archivo .xlsx.
    """
    import xml.etree.ElementTree as ET

    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    try:
        with zipfile.ZipFile(excel_path, "r") as zf:
            wb_xml = ET.fromstring(zf.read("xl/workbook.xml"))
            rels_xml = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            rel_map = {e.attrib["Id"]: e.attrib["Target"] for e in rels_xml}
            target = None
            for s in wb_xml.findall(".//m:sheet", ns):
                if s.attrib.get("name") == sheet_name:
                    rid = s.attrib.get(
                        "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
                    )
                    if rid and rid in rel_map:
                        t = rel_map[rid].lstrip("/")
                        target = t if t.startswith("xl/") else f"xl/{t}"
                    break
            if target and target in zf.namelist():
                root = ET.fromstring(zf.read(target))
                last_populated = start_row - 1
                populated_count = 0
                for row_el in root.findall(".//m:sheetData/m:row", ns):
                    rnum = int(row_el.attrib.get("r", 0))
                    if rnum < start_row:
                        continue
                    has_value = False
                    for c_el in row_el.findall("m:c", ns):
                        v_el = c_el.find("m:v", ns)
                        is_el = c_el.find("m:is", ns)
                        if (v_el is not None and (v_el.text or "").strip() != "") or (
                            is_el is not None and "".join(is_el.itertext()).strip() != ""
                        ):
                            has_value = True
                            break
                    if has_value:
                        populated_count += 1
                        if rnum > last_populated:
                            last_populated = rnum
                return last_populated + 1, populated_count
    except Exception as exc:
        log.warning("Lectura XML rapida fallo (%s); usando respaldo openpyxl", exc)

    # Respaldo seguro con openpyxl read_only y corte tras 50 filas vacias consecutivas
    wb = openpyxl.load_workbook(excel_path, read_only=True, data_only=True)
    try:
        ws = wb[sheet_name]
        last_populated = start_row - 1
        populated_count = 0
        consecutive_empty = 0
        for r_idx, row in enumerate(
            ws.iter_rows(min_row=start_row, max_col=45, values_only=True),
            start=start_row,
        ):
            if any(v is not None and str(v).strip() != "" for v in row):
                populated_count += 1
                last_populated = r_idx
                consecutive_empty = 0
            else:
                consecutive_empty += 1
                if consecutive_empty >= 50:
                    break
        return last_populated + 1, populated_count
    finally:
        wb.close()
