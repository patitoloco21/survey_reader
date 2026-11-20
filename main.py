"""Punto de entrada: procesa por lotes todos los PDF de input/."""
import argparse
import sys
import time
import traceback
from pathlib import Path
from tkinter import Tk, filedialog

import cv2

from src import config
from src.logger import setup_logging
from src.pdf_reader import iter_pages
from src.survey_parser import SurveyResult, process_pdf
from src.template import load_template
from src.excel_handler import save_results
from src.cell_writer import write_to_cells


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
        description="Lector automatico de encuestas escaneadas (PDF).")
    p.add_argument("--input", type=Path, default=config.INPUT_DIR)
    p.add_argument("--excel", type=Path, default=None,
                   help="Archivo Excel de destino. Si no se indica, se abre un dialogo.")
    p.add_argument("--template", type=Path, default=config.TEMPLATE_FILE)
    p.add_argument("--dpi", type=int, default=config.RENDER_DPI)
    p.add_argument("--pattern", default="*.pdf")
    p.add_argument("--debug", action="store_true")
    p.add_argument("--debug-dir", type=Path, default=config.DEBUG_DIR)
    p.add_argument("--no-align", action="store_true")
    p.add_argument("--reference", type=Path, default=None,
                   help="PDF de la plantilla en blanco para alineacion fina (ECC)")
    p.add_argument("--cell-mapping", type=Path,
                   default=config.BASE_DIR / "templates" / "cell_mapping.json",
                   help="JSON con el mapeo de pregunta -> celda Excel.")
    p.add_argument("--no-cell-mapping", action="store_true",
                   help="Ignorar el mapeo de celdas y usar el modo tabla clasico.")
    p.add_argument("--verbose", "-v", action="store_true")
    return p.parse_args(argv)


def load_reference(pdf_path: Path, pages, dpi: int):
    return {p.index: p.bgr for p in iter_pages(pdf_path, dpi=dpi, only=pages)}


def main(argv=None) -> int:
    args = parse_args(argv)
    log = setup_logging(args.verbose)

    # --- Seleccion del Excel de destino ---
    if args.excel is None:
        selected = pick_excel_file()
        if selected is None:
            log.warning("No se selecciono archivo Excel; se usara el predeterminado: %s",
                        config.EXCEL_FILE)
            args.excel = config.EXCEL_FILE
        else:
            args.excel = selected
            log.info("Excel seleccionado: %s", args.excel)

    align_cfg = config.AlignmentConfig(deskew=not args.no_align,
                                       ecc=args.reference is not None)

    try:
        template = load_template(args.template)
    except Exception as exc:
        log.error("No se pudo cargar la plantilla %s: %s", args.template, exc)
        return 2

    args.input.mkdir(parents=True, exist_ok=True)
    pdfs = sorted(p for p in args.input.glob(args.pattern)
                  if p.suffix.lower() == ".pdf")
    if not pdfs:
        log.warning("No se encontraron PDF en %s", args.input.resolve())
        return 1

    reference = None
    if args.reference:
        try:
            reference = load_reference(args.reference, template.pages, args.dpi)
            log.info("Referencia de alineacion cargada: %s", args.reference.name)
        except Exception as exc:
            log.warning("No se pudo cargar la referencia (%s); se continua sin ECC", exc)
            align_cfg.ecc = False

    log.info("Procesando %d PDF de %s a %d DPI", len(pdfs), args.input.resolve(), args.dpi)
    question_ids = [q.id for q in template.questions]
    results, started = [], time.time()

    for i, pdf in enumerate(pdfs, start=1):
        log.info("[%d/%d] %s", i, len(pdfs), pdf.name)
        try:
            results.append(process_pdf(pdf, template, dpi=args.dpi, debug=args.debug,
                                       debug_dir=args.debug_dir, reference=reference,
                                       align_cfg=align_cfg))
        except Exception as exc:  # un PDF roto no detiene el lote
            log.error("Fallo al procesar %s: %s", pdf.name, exc)
            log.debug("Traza:\n%s", traceback.format_exc())
            results.append(SurveyResult(filename=pdf.name, error=str(exc)))

    # --- Escritura de resultados ---
    use_cell_mapping = (not args.no_cell_mapping
                        and args.cell_mapping
                        and args.cell_mapping.exists())

    try:
        if use_cell_mapping:
            log.info("Usando mapeo de celdas: %s", args.cell_mapping)
            for result in results:
                if not result.error:
                    write_to_cells(result, args.excel, args.cell_mapping)
            excel_path = args.excel
        else:
            excel_path = save_results(results, question_ids, args.excel)
    except PermissionError:
        log.error("No se pudo escribir el Excel: cierra %s e intenta de nuevo", args.excel)
        return 3
    except Exception as exc:
        log.error("No se pudo escribir el Excel: %s", exc)
        return 3

    ok = sum(1 for r in results if r.status == "OK")
    rev = sum(1 for r in results if r.status == config.REVIEW)
    err = sum(1 for r in results if r.status == config.ERROR)
    log.info("Listo en %.1fs | OK: %d | REVISAR: %d | ERROR: %d | %s",
             time.time() - started, ok, rev, err, excel_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
