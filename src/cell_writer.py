"""Escritura de resultados en celdas especificas de un Excel existente."""
import json
from pathlib import Path

from openpyxl import load_workbook

from .logger import get_logger
from .survey_parser import SurveyResult

log = get_logger("cell_writer")


def load_cell_mapping(path: Path) -> dict:
    """Carga el JSON de mapeo de celdas."""
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def write_to_cells(result: SurveyResult, excel_path: Path,
                   mapping_path: Path) -> Path:
    """Escribe las respuestas de UNA encuesta en las celdas mapeadas.

    El archivo Excel debe existir previamente.
    """
    mapping = load_cell_mapping(mapping_path)
    sheet_name = mapping.get("sheet", "Hoja1")
    question_map = mapping.get("questions", {})
    meta_map = mapping.get("metadata", {})

    wb = load_workbook(excel_path)

    if sheet_name not in wb.sheetnames:
        available = ", ".join(wb.sheetnames)
        raise ValueError(
            f"La hoja '{sheet_name}' no existe en {excel_path.name}. "
            f"Hojas disponibles: {available}")

    ws = wb[sheet_name]

    # Escribir respuestas de cada pregunta
    for question_id, cell_ref in question_map.items():
        answer = result.answers.get(question_id, "")
        ws[cell_ref] = answer
        log.debug("%s -> celda %s = %s", question_id, cell_ref, answer)

    # Escribir metadatos opcionales
    if "filename" in meta_map:
        ws[meta_map["filename"]] = result.filename
    if "processed_at" in meta_map:
        ws[meta_map["processed_at"]] = result.processed_at
    if "status" in meta_map:
        ws[meta_map["status"]] = result.status

    wb.save(excel_path)
    log.info("Respuestas escritas en %s (hoja '%s')", excel_path.name, sheet_name)
    return excel_path
