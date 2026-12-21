"""Paquete modular de Handwriting OCR local intercambiable."""
from .base import BaseOCREngine, OCRResult
from .factory import available_engines, create_ocr_engine

__all__ = ["BaseOCREngine", "OCRResult", "create_ocr_engine", "available_engines"]
