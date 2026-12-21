"""Inspeccion del Excel de referencia (openpyxl)."""
from __future__ import annotations

import difflib
import re
from typing import Dict, List, Optional

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter

from ...domain.validators import strip_accents
from ...ports import SheetPreview, WorkbookInspector

_CATALOG_NAMES = ("valores permitidos", "valor permitido", "catalogo", "catalogos", "listas", "opciones")


def _txt(v) -> str:
    if v is None:
        return ""
    return str(v).strip()


def _clean_header(text: str) -> str:
    t = strip_accents(text.lower()).strip()
    t = re.sub(r"^\s*(?:\d+\s*[.\-–)]+|[a-z]\s*\))\s*", "", t)  # quita "2.-", "a)"
    t = re.sub(r"[¿?¡!.:;,()\"']", " ", t)
    return re.sub(r"\s+", " ", t).strip()


class OpenpyxlInspector(WorkbookInspector):
    def sheets(self, path: str, preview_rows: int = 15) -> List[SheetPreview]:
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            out = []
            for ws in wb.worksheets:
                max_col = min(ws.max_column or 1, 60)
                rows = [
                    [_txt(v) for v in r]
                    for r in ws.iter_rows(min_row=1, max_row=preview_rows, max_col=max_col, values_only=True)
                ]
                out.append(SheetPreview(ws.title, ws.max_row or 0, max_col, rows))
            return out
        finally:
            wb.close()

    def headers(self, path: str, sheet: str, header_row: int) -> Dict[str, str]:
        """Encabezado por columna. Si la celda esta vacia (celdas combinadas), usa filas superiores."""
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            ws = wb[sheet]
            max_col = min(ws.max_column or 1, 200)
            grid = [
                [_txt(v) for v in r]
                for r in ws.iter_rows(min_row=1, max_row=header_row, max_col=max_col, values_only=True)
            ]
        finally:
            wb.close()
        headers: Dict[str, str] = {}
        for c in range(max_col):
            text = ""
            for r in range(len(grid) - 1, -1, -1):  # de la fila elegida hacia arriba
                if c < len(grid[r]) and grid[r][c]:
                    text = grid[r][c]
                    break
            if text:
                headers[get_column_letter(c + 1)] = text
        return headers

    def first_free_row(self, path: str, sheet: str, start_row: int, columns: List[str]) -> int:
        """Primera fila >= start_row donde todas las columnas mapeadas estan vacias."""
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            ws = wb[sheet]
            idx = [column_index_from_string(c) for c in columns] or [1]
            last = start_row - 1
            for r_i, row in enumerate(
                ws.iter_rows(min_row=start_row, max_col=max(idx), values_only=True), start=start_row
            ):
                if any(_txt(row[i - 1]) for i in idx if i - 1 < len(row)):
                    last = r_i
            return last + 1
        finally:
            wb.close()

    def allowed_values(self, path: str, data_sheet: str, headers: Dict[str, str]) -> Dict[str, List[str]]:
        """Busca una hoja tipo 'Valores Permitidos' y empareja sus listas con las columnas del Excel."""
        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            catalog_name: Optional[str] = None
            for name in wb.sheetnames:
                if name == data_sheet:
                    continue
                norm = strip_accents(name.lower()).strip()
                if any(k in norm for k in _CATALOG_NAMES):
                    catalog_name = name
                    break
            if not catalog_name:
                return {}
            ws = wb[catalog_name]
            max_col = min(ws.max_column or 1, 80)
            rows = [
                [_txt(v) for v in r]
                for r in ws.iter_rows(min_row=1, max_row=80, max_col=max_col, values_only=True)
            ]
        finally:
            wb.close()

        if len(rows) < 2:
            return {}

        # Detectar cuantas filas iniciales forman encabezados (1..3) comparando contra headers reales
        data_hdr_set = {_clean_header(v) for v in headers.values() if _clean_header(v)}

        def _row_looks_like_headers(r_idx: int) -> bool:
            if r_idx >= len(rows):
                return False
            non_empty = [v for v in rows[r_idx] if v]
            if not non_empty:
                return False
            matches = sum(1 for v in non_empty if _clean_header(v) in data_hdr_set)
            if matches > 0:
                return True
            return any("?" in v or "¿" in v for v in non_empty)

        hdr_rows = 1
        if _row_looks_like_headers(1):
            hdr_rows = 2
        if hdr_rows == 2 and _row_looks_like_headers(2):
            hdr_rows = 3

        catalog: List[tuple[str, List[str]]] = []
        for c in range(max_col):
            h = ""
            h_idx = -1
            for r_i in range(hdr_rows - 1, -1, -1):
                if c < len(rows[r_i]) and rows[r_i][c]:
                    h = rows[r_i][c]
                    h_idx = r_i
                    break
            if not h:
                continue
            vals: List[str] = []
            start = max(hdr_rows, h_idx + 1)
            for r in rows[start:]:
                if c < len(r) and r[c] and r[c] not in vals:
                    vals.append(r[c])
            if vals:
                catalog.append((_clean_header(h), vals))

        if not catalog:
            return {}

        matched: Dict[str, List[str]] = {}
        for col_letter, header in headers.items():
            target = _clean_header(header)
            if not target:
                continue
            best_vals: Optional[List[str]] = None
            best_score = 0.0
            for cat_hdr, vals in catalog:
                if not cat_hdr:
                    continue
                score = 1.0 if target == cat_hdr else difflib.SequenceMatcher(None, target, cat_hdr).ratio()
                if score > best_score:
                    best_score = score
                    best_vals = vals
            if best_vals and best_score >= 0.72:
                matched[col_letter] = best_vals
        return matched
