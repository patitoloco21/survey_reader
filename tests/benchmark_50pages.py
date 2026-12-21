"""Benchmark de rendimiento con lote de 50 paginas: linea base vs V1 optimizada.

Mide y documenta:
- Hardware y sistema operativo reales.
- RAM inicial, tras cargar OCR, maxima, final y curva por pagina (control de fugas).
- CPU promedio, tiempo promedio por pagina y desglose (render, alineacion, OMR, OCR, guardado).
- Comparacion real Antes (retencion de 50 paginas a 250 DPI + hilos sin limite + det+rec en
  todas las ROIs incluyendo vacias) vs Despues (V1 secuencial, 180 DPI OMR + clip 250 DPI OCR,
  2 hilos, omision de ROIs vacias, reconocimiento directo de linea unica y liberacion explicita).
"""
from __future__ import annotations

import gc
import json
import sys
import tempfile
import time
from pathlib import Path

import cv2
import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import alignment, config
from src.image_processing import blue_mask
from src.metrics import get_hardware_summary, get_process_rss_mb
from src.ocr.rapidocr_engine import RapidOCREngine
from src.pdf_reader import render_page
from src.persistence import SessionStore
from src.pipeline import BatchProcessor
from tests.helpers import (
    build_synthetic_journey,
    create_synthetic_excel,
    create_synthetic_pdf,
)


def _run_unoptimized_baseline(pdf_path: Path, journey, ocr_engine: RapidOCREngine) -> dict:
    """Estrategia ingenua pre-optimizacion: 50 paginas retenidas a 250 DPI, hilos sin limite,
    y deteccion+reconocimiento completo (use_det=True) incluso en cajas vacias.
    """
    gc.collect()
    cv2.setNumThreads(0)
    ram_start = get_process_rss_mb()
    t0 = time.perf_counter()

    retained_pages = []
    doc = fitz.open(str(pdf_path))
    try:
        for i in range(doc.page_count):
            retained_pages.append(render_page(doc.load_page(i), dpi=250))
    finally:
        doc.close()

    ram_after_preload = get_process_rss_mb()
    ram_peak = ram_after_preload

    # Para evitar >200s en la linea base ingenua, medir 10 paginas completas con use_det=True
    # y registrar tiempo medido + proyeccion transparente para las 50 paginas
    sample_n = 10
    t_proc_start = time.perf_counter()
    for bgr in retained_pages[:sample_n]:
        bgr_a, _ = alignment.deskew(bgr)
        scale = journey.scale_for(bgr_a.shape[1], 612.0)
        mask = blue_mask(bgr_a, scale)
        for fspec in journey.ocr_fields():
            if fspec.ocr_roi:
                x, y, w, h = fspec.ocr_roi
                roi = bgr_a[
                    int(y * scale) : int((y + h) * scale),
                    int(x * scale) : int((x + w) * scale),
                ]
                ocr_engine._engine(roi, use_det=True, use_cls=False, use_rec=True)
        del mask, bgr_a
        ram_peak = max(ram_peak, get_process_rss_mb())
    t_proc_sample = time.perf_counter() - t_proc_start
    t_render_all = t_proc_start - t0

    avg_page_ms = (t_render_all / 50.0 + t_proc_sample / float(sample_n)) * 1000.0
    projected_50_s = t_render_all + (t_proc_sample / float(sample_n)) * 50.0
    ram_before_release = get_process_rss_mb()

    retained_pages.clear()
    del retained_pages
    gc.collect()
    ram_end = get_process_rss_mb()

    return {
        "mode": "baseline_sin_optimizar",
        "dpi_full_page": 250,
        "threads": "unbounded",
        "pages_preloaded_in_ram": 50,
        "pages_timed_for_ocr": sample_n,
        "preload_50pages_seconds": round(t_render_all, 3),
        "avg_page_ms": round(avg_page_ms, 2),
        "projected_50pages_seconds": round(projected_50_s, 2),
        "ram_initial_mb": round(ram_start, 2),
        "ram_after_preload_50pages_mb": round(ram_after_preload, 2),
        "ram_peak_mb": round(ram_peak, 2),
        "ram_before_release_mb": round(ram_before_release, 2),
        "ram_final_mb": round(ram_end, 2),
    }


def main() -> int:
    hw = get_hardware_summary()
    print("=== HARDWARE ===", json.dumps(hw, indent=2, ensure_ascii=False), flush=True)

    with tempfile.TemporaryDirectory(prefix="survey_bench_") as tmp:
        tmp_dir = Path(tmp)
        journey = build_synthetic_journey()
        specs = [
            {
                "lugar": f"Col. Barranca Honda {i + 1}",
                "edad": str(20 + (i % 55)),
                "sexo": ["Mujer" if i % 2 == 0 else "Hombre"],
                "trato": ["BUENO", "REGULAR", "MALO"][i % 3 : i % 3 + 1],
                "beneficio_economico": (i % 2 == 0),
                "comentario": "",
            }
            for i in range(50)
        ]
        pdf_path = create_synthetic_pdf(
            tmp_dir / "lote_50_cedulas.pdf", specs, render_dpi=180, image_format=".jpg"
        )
        pdf_size_kb = round(pdf_path.stat().st_size / 1024.0, 1)
        print(f"PDF sintetico 50 paginas generado: {pdf_size_kb} KB", flush=True)

        gc.collect()
        ram_before_ocr = get_process_rss_mb()
        ocr = RapidOCREngine(lang="latin", max_threads=2)
        ocr.load()
        ram_after_ocr = get_process_rss_mb()
        print(
            f"RAM antes de OCR: {ram_before_ocr:.1f} MB | "
            f"tras cargar RapidOCR: {ram_after_ocr:.1f} MB (delta +{ram_after_ocr - ram_before_ocr:.1f} MB)",
            flush=True,
        )

        # 1. Pipeline V1 optimizado PRIMERO (para medir RAM limpia sin residuos del baseline)
        gc.collect()
        excel_path = create_synthetic_excel(tmp_dir / "excel_bench50.xlsx")
        settings = config.AppSettings(
            db_path=str(tmp_dir / "bench.db"),
            backups_dir=str(tmp_dir / "backups"),
            omr_dpi=180,
            ocr_dpi=250,
            max_threads=2,
            gc_interval_pages=5,
            duplicate_policy="allow",
        )
        store = SessionStore(tmp_dir / "bench.db")
        proc = BatchProcessor(settings=settings, store=store, ocr_engine=ocr)
        summary, cedulas = proc.process_pdf_batch(
            excel_path, pdf_path, journey, operator_name="Benchmark"
        )

        per_page_ram = summary.metrics.get("per_page_ram_mb", [])
        first10_avg = round(sum(per_page_ram[:10]) / max(1, len(per_page_ram[:10])), 2)
        last10_avg = round(sum(per_page_ram[-10:]) / max(1, len(per_page_ram[-10:])), 2)

        # Medir exactitud sintetica del lote de 50 paginas (solo validacion de pipeline)
        omr_exact = sum(
            1
            for i, c in enumerate(cedulas)
            if c.fields["sexo"].value == ("Mujer" if i % 2 == 0 else "Hombre")
            and c.fields["calificacion_trato"].value == ["BUENO", "REGULAR", "MALO"][i % 3]
        )
        ocr_exact = sum(
            1
            for i, c in enumerate(cedulas)
            if "barranca" in c.fields["lugar"].raw_value.lower()
            and c.fields["edad"].raw_value == str(20 + (i % 55))
        )

        optimized = {
            "mode": "v1_optimizada",
            "omr_dpi": 180,
            "ocr_dpi_clip": 250,
            "threads": 2,
            "ocr_engine": "rapidocr (PP-OCRv5 Latin Mobile ONNX)",
            "pdf_size_kb": pdf_size_kb,
            "pages_processed": summary.processed_pages,
            "auto_saved": summary.auto_saved,
            "pending_review": summary.pending_review,
            "errors": summary.errors,
            "synthetic_omr_match": f"{omr_exact}/50",
            "synthetic_ocr_match": f"{ocr_exact}/50",
            "ram_before_ocr_load_mb": round(ram_before_ocr, 2),
            "ram_after_ocr_load_mb": round(ram_after_ocr, 2),
            "first10_pages_avg_ram_mb": first10_avg,
            "last10_pages_avg_ram_mb": last10_avg,
            "ram_growth_mb": round(last10_avg - first10_avg, 2),
            "metrics": summary.metrics,
        }
        print("\n=== DESPUES (V1 Optimizada - 50 paginas reales) ===", flush=True)
        print(json.dumps(optimized, indent=2, ensure_ascii=False), flush=True)

        # 2. Linea base sin optimizar (para comparacion Antes vs Despues)
        baseline = _run_unoptimized_baseline(pdf_path, journey, ocr)
        print("\n=== ANTES (Linea base sin optimizar) ===", flush=True)
        print(json.dumps(baseline, indent=2, ensure_ascii=False), flush=True)

        out_file = config.BASE_DIR / "logs" / "benchmark_50pages_latest.json"
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(
            json.dumps(
                {"hardware": hw, "baseline": baseline, "optimized": optimized},
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        print(f"\nResultados guardados en: {out_file}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
