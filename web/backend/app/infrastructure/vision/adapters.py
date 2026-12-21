"""Adaptadores que REUTILIZAN el codigo existente en `src/` (OCR local, PDF, preprocesado)."""
from __future__ import annotations

import threading
from typing import Iterator

import cv2
import fitz  # PyMuPDF
import numpy as np

from src.ocr.base import BaseOCREngine
from src.ocr.factory import create_ocr_engine
from src.ocr.preprocessing import compute_roi_ink_ratio
from src.pdf_reader import page_count as _page_count
from src.pdf_reader import render_page, render_single_page

from ...ports import DocumentRenderer, MarkDetector, RecognizedText, TextRecognizer


class LocalOCRRecognizer(TextRecognizer):
    """Adapter: expone cualquier motor de `src.ocr` (RapidOCR, Tesseract...) como TextRecognizer.

    El modelo se carga de forma perezosa una sola vez (thread-safe).
    """

    def __init__(self, engine_name: str = "rapidocr", lang: str = "latin", threads: int = 2):
        self._engine: BaseOCREngine = create_ocr_engine(engine_name, lang, threads)
        self._lock = threading.Lock()

    def recognize(self, crop_bgr: np.ndarray, hint: str = "text") -> RecognizedText:
        with self._lock:
            if not self._engine.is_loaded:
                self._engine.load()
            res = self._engine.recognize_roi(crop_bgr, hint=hint)
        return RecognizedText(
            text=res.text or "",
            confidence=float(res.confidence or 0.0),
            ink_ratio=float(res.ink_ratio or 0.0),
            error=res.error,
        )


class InkMarkDetector(MarkDetector):
    """OMR: reutiliza el calculo de proporcion de tinta de `src.ocr.preprocessing`."""

    def fill_ratio(self, crop_bgr: np.ndarray) -> float:
        if crop_bgr is None or crop_bgr.size == 0:
            return 0.0
        return float(compute_roi_ink_ratio(crop_bgr))


class PyMuPDFRenderer(DocumentRenderer):
    """Reutiliza `src.pdf_reader` (render en memoria, sin tocar disco)."""

    def page_count(self, pdf_path: str) -> int:
        return _page_count(pdf_path)

    def iter_pages(self, pdf_path: str, dpi: int) -> Iterator[np.ndarray]:
        with fitz.open(pdf_path) as doc:
            for page in doc:
                yield render_page(page, dpi)

    def render_png(self, pdf_path: str, page_index: int, dpi: int) -> bytes:
        img = render_single_page(pdf_path, page_index, dpi).bgr
        ok, buf = cv2.imencode(".png", img)
        if not ok:
            raise RuntimeError("No se pudo codificar la pagina a PNG")
        return buf.tobytes()


class NullRecognizer(TextRecognizer):
    """Null Object: util para pruebas o cuando no hay motor OCR instalado."""

    def recognize(self, crop_bgr: np.ndarray, hint: str = "text") -> RecognizedText:
        return RecognizedText(text="", confidence=0.0, error="OCR deshabilitado")
