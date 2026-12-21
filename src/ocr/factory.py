"""Fabrica de motores OCR locales intercambiables."""
from __future__ import annotations

from typing import Dict, List, Type

from ..logger import get_logger
from .base import BaseOCREngine
from .null_engine import NullOCREngine
from .paddle_engine import PaddleOCREngine
from .rapidocr_engine import RapidOCREngine
from .tesseract_engine import TesseractOCREngine

log = get_logger("ocr.factory")

_REGISTRY: Dict[str, Type[BaseOCREngine]] = {
    "rapidocr": RapidOCREngine,
    "paddleocr": PaddleOCREngine,
    "tesseract": TesseractOCREngine,
    "null": NullOCREngine,
}


def available_engines() -> List[str]:
    return list(_REGISTRY.keys())


def create_ocr_engine(
    engine_name: str = "rapidocr",
    lang: str = "latin",
    max_threads: int = 2,
) -> BaseOCREngine:
    key = (engine_name or "rapidocr").strip().lower()
    cls = _REGISTRY.get(key)
    if cls is None:
        raise ValueError(
            f"Motor OCR desconocido '{engine_name}'. Opciones disponibles: {', '.join(_REGISTRY)}"
        )
    return cls(lang=lang, max_threads=max_threads)
