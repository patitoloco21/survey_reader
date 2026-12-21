"""Puertos (interfaces) de la arquitectura hexagonal.

Los casos de uso dependen SOLO de estas abstracciones; la infraestructura las implementa.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterator, List, Optional

import numpy as np

from ..domain.models import Batch, ExtractedField, Template, TemplateField


@dataclass
class RecognizedText:
    text: str
    confidence: float
    ink_ratio: float = 0.0
    error: Optional[str] = None


class TextRecognizer(ABC):
    """Reconoce texto manuscrito en un recorte de imagen (siempre local)."""

    @abstractmethod
    def recognize(self, crop_bgr: np.ndarray, hint: str = "text") -> RecognizedText: ...


class TextRefiner(ABC):
    """Corrige/normaliza el texto OCR con un LLM. Recibe SOLO texto, nunca imagenes."""

    name: str = "base"

    @abstractmethod
    def refine(self, field: TemplateField, ocr: RecognizedText) -> Optional[ExtractedField]:
        """Devuelve None si no pudo refinar (la cadena seguira con el valor OCR)."""


class ImageReader(ABC):
    """Lee un campo manuscrito directamente desde el recorte (IA con vision)."""

    name: str = "base"

    @abstractmethod
    def read(self, field: TemplateField, crop_png: bytes) -> Optional[ExtractedField]:
        """Devuelve None si no pudo leer (la cadena seguira con el OCR local)."""


@dataclass
class SheetPreview:
    name: str
    max_row: int
    max_col: int
    rows: List[List[str]]  # primeras filas, como texto


class WorkbookInspector(ABC):
    @abstractmethod
    def sheets(self, path: str, preview_rows: int = 15) -> List[SheetPreview]: ...

    @abstractmethod
    def headers(self, path: str, sheet: str, header_row: int) -> dict: ...

    @abstractmethod
    def first_free_row(self, path: str, sheet: str, start_row: int, columns: List[str]) -> int: ...

    @abstractmethod
    def allowed_values(self, path: str, data_sheet: str, headers: dict) -> dict: ...


class MarkDetector(ABC):
    """Mide cuanto esta marcada una casilla (OMR)."""

    @abstractmethod
    def fill_ratio(self, crop_bgr: np.ndarray) -> float: ...


class DocumentRenderer(ABC):
    @abstractmethod
    def page_count(self, pdf_path: str) -> int: ...

    @abstractmethod
    def iter_pages(self, pdf_path: str, dpi: int) -> Iterator[np.ndarray]: ...

    @abstractmethod
    def render_png(self, pdf_path: str, page_index: int, dpi: int) -> bytes: ...


class TemplateRepository(ABC):
    @abstractmethod
    def list(self) -> List[Template]: ...

    @abstractmethod
    def get(self, template_id: str) -> Optional[Template]: ...

    @abstractmethod
    def save(self, template: Template) -> None: ...

    @abstractmethod
    def delete(self, template_id: str) -> bool: ...


class BatchRepository(ABC):
    @abstractmethod
    def save(self, batch: Batch) -> None: ...

    @abstractmethod
    def get(self, batch_id: str) -> Optional[Batch]: ...

    @abstractmethod
    def list(self) -> List[Batch]: ...


class Exporter(ABC):
    media_type: str = "application/octet-stream"
    extension: str = ""

    @abstractmethod
    def export(self, template: Template, batch: Batch, **options) -> bytes: ...
