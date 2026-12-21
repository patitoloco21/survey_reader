"""Exportadores (Strategy): Excel y CSV."""
from __future__ import annotations

import csv
import io
from copy import copy
from typing import List, Optional, Tuple

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import column_index_from_string, get_column_letter

from ...domain.models import Batch, Template
from ...ports import Exporter


def _columns(template: Template) -> List[Tuple[str, str, str]]:
    """(letra_columna, clave, encabezado). Respeta excel_column; el resto se acomoda despues."""
    used = {f.excel_column.upper() for f in template.fields if f.excel_column}
    cols, next_idx = [], 2  # A = Pagina
    for f in template.fields:
        if f.excel_column:
            cols.append((f.excel_column.upper(), f.key, f.label))
            continue
        while get_column_letter(next_idx) in used:
            next_idx += 1
        letter = get_column_letter(next_idx)
        used.add(letter)
        cols.append((letter, f.key, f.label))
    return sorted(cols, key=lambda c: column_index_from_string(c[0]))


class ExcelExporter(Exporter):
    media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    extension = "xlsx"

    def export(self, template: Template, batch: Batch, workbook_path: Optional[str] = None,
               start_row: Optional[int] = None, **_) -> bytes:
        if template.excel and workbook_path:
            return self._export_into_workbook(template, batch, workbook_path, start_row)
        return self._export_new(template, batch)

    def _export_into_workbook(self, template: Template, batch: Batch, path: str, start_row: Optional[int]) -> bytes:
        """Escribe en una COPIA del Excel compartido, respetando hoja, columnas y fila de inicio."""
        mapping = template.excel
        wb = load_workbook(path, keep_vba=path.lower().endswith(".xlsm"))
        ws = wb[mapping.sheet] if mapping.sheet in wb.sheetnames else wb.active
        row = start_row or mapping.start_row
        cols = [(f.excel_column.upper(), f.key) for f in template.fields if f.excel_column]
        style_row = mapping.start_row
        for page in batch.pages:
            for letter, key in cols:
                f = page.fields.get(key)
                if not f:
                    continue
                cell = ws[f"{letter}{row}"]
                cell.value = f.value or None
                src = ws[f"{letter}{style_row}"]
                if row != style_row and src.has_style and not cell.has_style:
                    cell._style = copy(src._style)
                if f.status.value in ("low_confidence", "error"):
                    cell.comment = Comment(f"Revisar: confianza {round(f.confidence * 100)}%", "survey_reader")
            row += 1
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def _export_new(self, template: Template, batch: Batch) -> bytes:
        wb = Workbook()
        ws = wb.active
        ws.title = "Captura"
        review_fill = PatternFill("solid", fgColor="FFF3CD")
        ws["A1"] = "Pagina"
        ws["A1"].font = Font(bold=True)
        cols = _columns(template)
        for letter, _, header in cols:
            ws[f"{letter}1"] = header
            ws[f"{letter}1"].font = Font(bold=True)
        for row, page in enumerate(batch.pages, start=2):
            ws[f"A{row}"] = page.page_index + 1
            for letter, key, _ in cols:
                f = page.fields.get(key)
                if not f:
                    continue
                cell = ws[f"{letter}{row}"]
                cell.value = f.value
                if f.status.value in ("low_confidence", "error"):
                    cell.fill = review_fill
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()


class CsvExporter(Exporter):
    media_type = "text/csv"
    extension = "csv"

    def export(self, template: Template, batch: Batch, **_) -> bytes:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["pagina"] + [f.label for f in template.fields])
        for p in batch.pages:
            w.writerow([p.page_index + 1] + [p.fields[f.key].value if f.key in p.fields else "" for f in template.fields])
        return buf.getvalue().encode("utf-8-sig")


EXPORTERS = {"xlsx": ExcelExporter(), "csv": CsvExporter()}
