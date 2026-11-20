"""Lectura de PDF y renderizado en memoria.

PyMuPDF abre el archivo en modo lectura, renderiza cada pagina a un buffer RGB
en RAM y ese buffer se convierte en un array de NumPy para OpenCV. No se
escribe ningun PNG/JPG intermedio y el PDF original nunca se modifica.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional, Sequence

import cv2
import pymupdf as fitz  # PyMuPDF
import numpy as np

from .logger import get_logger

log = get_logger("pdf_reader")


@dataclass
class PageImage:
    """Una pagina renderizada, lista para OpenCV."""
    index: int          # 0-based
    bgr: np.ndarray     # imagen BGR (uint8)
    width_pt: float     # ancho de la pagina en puntos PDF
    height_pt: float
    dpi: int

    @property
    def scale(self) -> float:
        """Pixeles por punto PDF."""
        return self.bgr.shape[1] / float(self.width_pt)


def page_count(pdf_path: Path) -> int:
    with fitz.open(str(pdf_path)) as doc:
        return doc.page_count


def render_page(page: "fitz.Page", dpi: int) -> np.ndarray:
    """Renderiza una pagina a un array BGR sin tocar el disco."""
    pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False)
    rgb = np.frombuffer(pix.samples, dtype=np.uint8)
    rgb = rgb.reshape(pix.height, pix.width, pix.n)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def iter_pages(pdf_path: Path, dpi: int = 200,
               only: Optional[Sequence[int]] = None) -> Iterator[PageImage]:
    """Genera las paginas pedidas (o todas) como PageImage."""
    wanted = set(only) if only is not None else None
    doc = fitz.open(str(pdf_path))
    try:
        if doc.needs_pass:
            raise ValueError("El PDF esta protegido con contrasena")
        if doc.page_count == 0:
            raise ValueError("El PDF no contiene paginas")
        for i in range(doc.page_count):
            if wanted is not None and i not in wanted:
                continue
            page = doc.load_page(i)
            rect = page.rect
            img = render_page(page, dpi)
            log.debug("Pagina %d renderizada: %dx%d px (%.1fx%.1f pt)",
                      i + 1, img.shape[1], img.shape[0], rect.width, rect.height)
            yield PageImage(i, img, rect.width, rect.height, dpi)
    finally:
        doc.close()  # solo lectura: el archivo original queda intacto
