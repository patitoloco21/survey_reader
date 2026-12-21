"""Punto de entrada unificado de survey_reader V1.

Modos de ejecucion:
- Sin argumentos (o --gui): abre la aplicacion de escritorio (flujo V1).
- --cli --excel <ruta.xlsx> --pdf <ruta.pdf>: ejecucion por linea de comandos V1.
- --legacy: conserva el flujo batch OMR original sobre input/*.pdf.
"""
from __future__ import annotations

import argparse
import sys
import time
import traceback
from pathlib import Path
from tkinter import Tk, filedialog

from src import config
from src.cell_writer import write_to_cells
from src.excel_handler import save_results
from src.journey_config import JourneyRegistry
from src.logger import setup_logging
from src.pdf_reader import iter_pages
from src.pipeline import BatchProcessor
from src.survey_parser import SurveyResult, process_pdf
from src.template import load_template


def pick_excel_file(initial_dir: Path = None) -> Path | None:
    """Abre un dialogo nativo para seleccionar un archivo Excel existente."""
    root = Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    path = filedialog.askopenfilename(
        title="Selecciona el archivo Excel de resultados",
        initialdir=str(initial_dir or config.OUTPUT_DIR),
        filetypes=[("Excel", "*.xlsx"), ("Todos los archivos", "*.*")],
    )
    root.destroy()
    return Path(path) if path else None


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Survey Reader V1 — Captura inteligente de cedulas escaneadas."
    )
    p.add_argument("--gui", action="store_true", help="Iniciar interfaz grafica de escritorio (por defecto).")
    p.add_argument("--cli", action="store_true", help="Ejecutar flujo V1 en linea de comandos.")
    p.add_argument("--legacy", action="store_true", help="Ejecutar flujo batch OMR original sobre input/.")
    p.add_argument("--excel", type=Path, default=None, help="Archivo Excel de la jornada.")
    p.add_argument("--pdf", type=Path, default=None, help="Archivo PDF escaneado a procesar (modo --cli).")
    p.add_argument("--journey", type=str, default=None, help="ID de jornada explicito (opcional).")
    p.add_argument("--operator", type=str, default="", help="Nombre de quien realiza la captura (Columna AF).")
    p.add_argument("--ocr-engine", type=str, default=None, help="Motor OCR local: rapidocr|paddleocr|tesseract|null.")
    p.add_argument("--threads", type=int, default=None, help="Limite de hilos CPU para OpenCV/OCR.")
    p.add_argument("--input", type=Path, default=config.INPUT_DIR)
    p.add_argument("--template", type=Path, default=config.TEMPLATE_FILE)
    p.add_argument("--dpi", type=int, default=config.RENDER_DPI)
    p.add_argument("--pattern", default="*.pdf")
    p.add_argument("--debug", action="store_true")
    p.add_argument("--debug-dir", type=Path, default=config.DEBUG_DIR)
    p.add_argument("--no-align", action="store_true")
    p.add_argument("--reference", type=Path, default=None)
    p.add_argument(
        "--cell-mapping",
        type=Path,
        default=config.BASE_DIR / "templates" / "cell_mapping.json",
    )
    p.add_argument("--no-cell-mapping", action="store_true")
    p.add_argument("--verbose", "-v", action="store_true")
    return p.parse_args(argv)


def load_reference(pdf_path: Path, pages, dpi: int):
    return {p.index: p.bgr for p in iter_pages(pdf_path, dpi=dpi, only=pages)}


def _run_legacy(args, log) -> int:
    """Conserva compatibilidad exacta con el flujo original sobre input/*.pdf."""
    if args.excel is None:
        selected = pick_excel_file()
        args.excel = selected if selected is not None else config.EXCEL_FILE

    align_cfg = config.AlignmentConfig(
        deskew=not args.no_align, ecc=args.reference is not None
    )
    try:
        template = load_template(args.template)
    except Exception as exc:
        log.error("No se pudo cargar la plantilla %s: %s", args.template, exc)
        return 2

    args.input.mkdir(parents=True, exist_ok=True)
    pdfs = sorted(p for p in args.input.glob(args.pattern) if p.suffix.lower() == ".pdf")
    if not pdfs:
        log.warning("No se encontraron PDF en %s", args.input.resolve())
        return 1

    reference = None
    if args.reference:
        try:
            reference = load_reference(args.reference, template.pages, args.dpi)
        except Exception as exc:
            log.warning("No se pudo cargar referencia ECC (%s); continuando sin ECC", exc)
            align_cfg.ecc = False

    question_ids = [q.id for q in template.questions]
    results, started = [], time.time()
    for i, pdf in enumerate(pdfs, start=1):
        log.info("[%d/%d] %s", i, len(pdfs), pdf.name)
        try:
            results.append(
                process_pdf(
                    pdf,
                    template,
                    dpi=args.dpi,
                    debug=args.debug,
                    debug_dir=args.debug_dir,
                    reference=reference,
                    align_cfg=align_cfg,
                )
            )
        except Exception as exc:
            log.error("Fallo al procesar %s: %s", pdf.name, exc)
            log.debug("Traza:\n%s", traceback.format_exc())
            results.append(SurveyResult(filename=pdf.name, error=str(exc)))

    use_cell_mapping = (
        not args.no_cell_mapping and args.cell_mapping and args.cell_mapping.exists()
    )
    try:
        if use_cell_mapping:
            for result in results:
                if not result.error:
                    write_to_cells(result, args.excel, args.cell_mapping)
            excel_path = args.excel
        else:
            excel_path = save_results(results, question_ids, args.excel)
    except Exception as exc:
        log.error("No se pudo escribir el Excel: %s", exc)
        return 3

    ok = sum(1 for r in results if r.status == "OK")
    rev = sum(1 for r in results if r.status == config.REVIEW)
    err = sum(1 for r in results if r.status == config.ERROR)
    log.info(
        "Listo en %.1fs | OK: %d | REVISAR: %d | ERROR: %d | %s",
        time.time() - started,
        ok,
        rev,
        err,
        excel_path,
    )
    return 0


def _run_cli_v1(args, log) -> int:
    """Flujo V1 en linea de comandos: Excel -> Jornada -> PDF multipagina."""
    if not args.excel or not args.pdf:
        log.error("En modo --cli debes especificar --excel <archivo.xlsx> y --pdf <archivo.pdf>.")
        return 2

    settings = config.load_app_settings()
    if args.ocr_engine:
        settings.ocr_engine = args.ocr_engine
    if args.threads:
        settings.max_threads = args.threads
    config.apply_thread_limits(settings.max_threads)

    registry = JourneyRegistry()
    override = registry.get(args.journey) if args.journey else None
    inspection = registry.inspect_excel(args.excel, journey_override=override)
    if inspection.errors or inspection.detected_journey is None:
        for err in inspection.errors:
            log.error("%s", err)
        return 2

    journey = inspection.detected_journey
    log.info(
        "Jornada identificada: %s | Hoja: '%s' | Siguiente fila: %s",
        journey.name,
        journey.sheet_name,
        inspection.next_available_row,
    )
    for w in inspection.warnings:
        log.warning("%s", w)

    processor = BatchProcessor(settings=settings)
    try:
        summary, _cedulas = processor.process_pdf_batch(
            excel_path=args.excel,
            pdf_path=args.pdf,
            journey=journey,
            operator_name=args.operator,
        )
    except Exception as exc:
        log.error("No se pudo completar el lote: %s", exc)
        return 3

    log.info(
        "Resumen lote %s | Total=%d | Auto-guardadas=%d | Pendientes=%d | Errores=%d",
        summary.batch_id[:8],
        summary.processed_pages,
        summary.auto_saved,
        summary.pending_review,
        summary.errors,
    )
    return 0


def main(argv=None) -> int:
    args = parse_args(argv)
    log = setup_logging(args.verbose)
    if args.legacy:
        return _run_legacy(args, log)
    if args.cli:
        return _run_cli_v1(args, log)
    from src.ui.app import launch_gui

    return launch_gui()


if __name__ == "__main__":
    sys.exit(main())
