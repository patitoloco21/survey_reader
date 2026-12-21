"""Motor OCR nulo para pruebas controladas o degradacion segura sin inventar texto."""
from __future__ import annotations

import numpy as np

from .base import BaseOCREngine, OCRResult
from .preprocessing import compute_roi_ink_ratio


class NullOCREngine(BaseOCREngine):
    """Nunca inventa texto; reporta tinta detectada y marca error/ilegible segun proceda."""

    name = "null"

    def load(self) -> None:
        self._loaded = True

    def recognize_roi(self, bgr_roi: np.ndarray, hint: str = "text") -> OCRResult:
        ink_ratio = compute_roi_ink_ratio(bgr_roi)
        return OCRResult(
            text="",
            confidence=0.0,
            elapsed_ms=0.1,
            engine_name=self.name,
            ink_ratio=round(ink_ratio, 6),
            error="Motor OCR no configurado (modo null)",
        )
