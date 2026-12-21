"""Interfaz abstracta para motores de OCR manuscrito intercambiables."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np


@dataclass
class OCRResult:
    """Salida normalizada de cualquier motor OCR sobre una ROI."""

    text: str = ""
    confidence: float = 0.0
    lines: List[Dict[str, Any]] = field(default_factory=list)
    elapsed_ms: float = 0.0
    engine_name: str = ""
    ink_ratio: float = 0.0
    error: Optional[str] = None


class BaseOCREngine(ABC):
    """Contrato modular: permite reemplazar el motor OCR sin tocar el resto del sistema."""

    name: str = "base"

    def __init__(self, lang: str = "latin", max_threads: int = 2):
        self.lang = lang
        self.max_threads = max(1, int(max_threads))
        self._loaded = False

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    @abstractmethod
    def load(self) -> None:
        """Inicializa el modelo una sola vez por sesion."""

    @abstractmethod
    def recognize_roi(self, bgr_roi: np.ndarray, hint: str = "text") -> OCRResult:
        """Ejecuta OCR unicamente sobre el recorte de un campo manuscrito."""

    def unload(self) -> None:
        """Libera recursos del motor si es necesario."""
        self._loaded = False
