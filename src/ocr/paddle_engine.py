"""Adaptador opcional para PaddleOCR nativo (si se instala paddlepaddle + paddleocr)."""
from __future__ import annotations

import time
from typing import Any, Dict, List

import numpy as np

from ..logger import get_logger
from .base import BaseOCREngine, OCRResult
from .preprocessing import compute_roi_ink_ratio, prepare_handwriting_roi

log = get_logger("ocr.paddleocr")


class PaddleOCREngine(BaseOCREngine):
    """Adaptador modular para PaddleOCR nativo (CPU local, sin costo)."""

    name = "paddleocr"

    def __init__(self, lang: str = "es", max_threads: int = 2):
        super().__init__(lang=lang, max_threads=max_threads)
        self._engine: Any = None

    def load(self) -> None:
        if self._loaded and self._engine is not None:
            return
        from paddleocr import PaddleOCR  # type: ignore

        lang = "es" if self.lang.lower() in ("es", "latin", "spanish") else self.lang
        self._engine = PaddleOCR(
            use_angle_cls=False,
            lang=lang,
            use_gpu=False,
            cpu_threads=self.max_threads,
            show_log=False,
        )
        self._loaded = True
        log.info("PaddleOCR nativo cargado (lang=%s, threads=%d)", lang, self.max_threads)

    def recognize_roi(self, bgr_roi: np.ndarray, hint: str = "text") -> OCRResult:
        t0 = time.perf_counter()
        ink_ratio = compute_roi_ink_ratio(bgr_roi)
        if bgr_roi is None or bgr_roi.size == 0:
            return OCRResult(engine_name=self.name)
        if not self._loaded:
            self.load()
        try:
            prep = prepare_handwriting_roi(bgr_roi)
            raw = self._engine.ocr(prep, cls=False)
            lines: List[Dict[str, Any]] = []
            parts: List[str] = []
            scores: List[float] = []
            for block in raw or []:
                for item in block or []:
                    if len(item) >= 2 and isinstance(item[1], (list, tuple)):
                        t, sc = str(item[1][0]).strip(), float(item[1][1])
                        if t:
                            parts.append(t)
                            scores.append(sc)
                            lines.append({"text": t, "confidence": round(sc, 4)})
            conf = sum(scores) / len(scores) if scores else 0.0
            return OCRResult(
                text=" ".join(parts).strip(),
                confidence=round(float(max(0.0, min(1.0, conf))), 4),
                lines=lines,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                engine_name=self.name,
                ink_ratio=round(ink_ratio, 6),
            )
        except Exception as exc:
            log.error("Fallo PaddleOCR: %s", exc)
            return OCRResult(
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                engine_name=self.name,
                ink_ratio=round(ink_ratio, 6),
                error=str(exc),
            )

    def unload(self) -> None:
        self._engine = None
        self._loaded = False
