"""Creacion y actualizacion incremental de output/resultados.xlsx."""
from pathlib import Path
from typing import Iterable, List

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import config
from .logger import get_logger
from .survey_parser import SurveyResult

log = get_logger("excel_handler")

SHEET = "Resultados"
HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
REVIEW_FILL = PatternFill("solid", fgColor="FFF2CC")
ERROR_FILL = PatternFill("solid", fgColor="F8CBAD")
OK_FILL = PatternFill("solid", fgColor="E2EFDA")


def build_headers(question_ids: List[str]) -> List[str]:
    return (["Archivo", "Fecha/Hora"] + question_ids +
            ["Conf " + q for q in question_ids] +
            ["Estado", "Observaciones"])


def _row(result: SurveyResult, question_ids: List[str]) -> list:
    answers = result.answers
    confs = result.confidences
    row = [result.filename, result.processed_at]
    row += [answers.get(q, config.REVIEW if not result.error else "")
            for q in question_ids]
    row += [confs.get(q, "") for q in question_ids]
    notes = list(result.notes)
    if result.error:
        notes.insert(0, "ERROR: " + result.error)
    else:
        notes += [q.id + ":" + q.reason for q in result.questions if q.reason != "ok"]
    row += [result.status, "; ".join(notes)]
    return row


def save_results(results: Iterable[SurveyResult], question_ids: List[str],
                 path: Path = None, replace_existing: bool = True) -> Path:
    """Anexa filas al Excel; si el archivo ya fue procesado, actualiza su fila."""
    path = Path(path or config.EXCEL_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    headers = build_headers(question_ids)

    if path.exists():
        wb = load_workbook(path)
        ws = wb[SHEET] if SHEET in wb.sheetnames else wb.create_sheet(SHEET)
        if ws.max_row == 0 or ws.cell(1, 1).value is None:
            ws.append(headers)
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = SHEET
        ws.append(headers)

    index = {ws.cell(r, 1).value: r for r in range(2, ws.max_row + 1)}

    for result in results:
        row = _row(result, question_ids)
        target = index.get(result.filename) if replace_existing else None
        if target is None:
            ws.append(row)
            target = ws.max_row
            index[result.filename] = target
        else:
            for c, value in enumerate(row, start=1):
                ws.cell(target, c, value)
        _style_row(ws, target, headers, result)

    _style_sheet(ws, headers)
    wb.save(path)
    log.info("Excel actualizado: %s", path)
    return path


def _style_row(ws, row: int, headers: List[str], result: SurveyResult) -> None:
    fill = {"OK": OK_FILL, config.REVIEW: REVIEW_FILL}.get(result.status, ERROR_FILL)
    ws.cell(row, headers.index("Estado") + 1).fill = fill
    for c, name in enumerate(headers, start=1):
        cell = ws.cell(row, c)
        if name.startswith("Conf ") and isinstance(cell.value, (int, float)):
            cell.number_format = "0.00"
        if cell.value == config.REVIEW:
            cell.fill = REVIEW_FILL
            cell.font = Font(bold=True, color="9C6500")


def _style_sheet(ws, headers: List[str]) -> None:
    for c, name in enumerate(headers, start=1):
        cell = ws.cell(1, c)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center")
        width = 26 if name == "Archivo" else (
            34 if name == "Observaciones" else max(10, len(name) + 3))
        ws.column_dimensions[get_column_letter(c)].width = width
    ws.freeze_panes = "C2"
