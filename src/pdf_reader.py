"""Lectura de PDF y renderizado en memoria bajo demanda.

PyMuPDF abre el archivo en modo lectura, renderiza paginas o recortes ROI a
buffers RGB en RAM y los convierte en arrays NumPy para OpenCV. No se escribe
ningun PNG/JPG intermedio y el PDF original nunca se modifica.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional, Sequence, Tuple

import cv2
import numpy as np
import pymupdf as fitz  # PyMuPDF

from .logger import get_logger

log = get_logger("pdf_reader")


@dataclass
class PageImage:
    """Una pagina renderizada, lista para OpenCV."""

    index: int  # 0-based
    bgr: np.ndarray  # imagen BGR (uint8)
    width_pt: float  # ancho de la pagina en puntos PDF
    height_pt: float
    dpi: int

    @property
    def scale(self) -> float:
        """Pixeles por punto PDF."""
        return self.bgr.shape[1] / float(self.width_pt)


def page_count(pdf_path: Path) -> int:
    with fitz.open(str(pdf_path)) as doc:
        if doc.needs_pass:
            raise ValueError("El PDF esta protegido con contrasena")
        return doc.page_count


def render_page(page: "fitz.Page", dpi: int) -> np.ndarray:
    """Renderiza una pagina a un array BGR sin tocar el disco."""
    pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False)
    rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    del pix, rgb
    return bgr


def render_page_roi(
    page: "fitz.Page",
    roi_pt: Tuple[float, float, float, float],
    dpi: int = 250,
    ref_width: Optional[float] = None,
    ref_height: Optional[float] = None,
    pad_pt: float = 2.0,
) -> np.ndarray:
    """Renderiza unicamente un recorte ROI de alta resolucion usando PyMuPDF clip.

    Evita renderizar la pagina completa a 250-300 DPI para ahorrar RAM en OCR.
    """
    rect = page.rect
    sx = (rect.width / float(ref_width)) if ref_width else 1.0
    sy = (rect.height / float(ref_height)) if ref_height else 1.0
    x, y, w, h = roi_pt
    x0 = max(0.0, x * sx - pad_pt)
    y0 = max(0.0, y * sy - pad_pt)
    x1 = min(rect.width, (x + w) * sx + pad_pt)
    y1 = min(rect.height, (y + h) * sy + pad_pt)
    if x1 <= x0 or y1 <= y0:
        return np.zeros((0, 0, 3), dtype=np.uint8)

    clip = fitz.Rect(x0, y0, x1, y1)
    pix = page.get_pixmap(dpi=dpi, clip=clip, colorspace=fitz.csRGB, alpha=False)
    rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    del pix, rgb
    return bgr


def render_single_page(
    pdf_path: Path, page_index: int, dpi: int = 180
) -> PageImage:
    """Carga bajo demanda exactamente UNA pagina del PDF (visor de revision humana)."""
    doc = fitz.open(str(pdf_path))
    try:
        if doc.needs_pass:
            raise ValueError("El PDF esta protegido con contrasena")
        if page_index < 0 or page_index >= doc.page_count:
            raise IndexError(
                f"Indice de pagina {page_index} fuera de rango (total={doc.page_count})"
            )
        page = doc.load_page(page_index)
        rect = page.rect
        bgr = render_page(page, dpi)
        return PageImage(page_index, bgr, rect.width, rect.height, dpi)
    finally:
        doc.close()


def compute_page_fingerprint(page: "fitz.Page", fallback_bgr: Optional[np.ndarray] = None) -> str:
    """Huella SHA-256 ligera y determinista de una pagina para control de duplicados."""
    h = hashlib.sha256()
    try:
        pix = page.get_pixmap(dpi=36, colorspace=fitz.csGRAY, alpha=False)
        h.update(f"{page.rect.width:.1f}x{page.rect.height:.1f}|".encode("ascii"))
        h.update(pix.samples)
        del pix
        return h.hexdigest()
    except Exception:
        if fallback_bgr is not None and fallback_bgr.size > 0:
            thumb = cv2.resize(
                cv2.cvtColor(fallback_bgr, cv2.COLOR_BGR2GRAY),
                (64, 84),
                interpolation=cv2.INTER_AREA,
            )
            h.update(thumb.tobytes())
            return h.hexdigest()
        raise


def iter_pages(
    pdf_path: Path, dpi: int = 200, only: Optional[Sequence[int]] = None
) -> Iterator[PageImage]:
    """Genera las paginas pedidas (o todas) una por una como PageImage."""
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
            log.debug(
                "Pagina %d renderizada: %dx%d px (%.1fx%.1f pt)",
                i + 1,
                img.shape[1],
                img.shape[0],
                rect.width,
                rect.height,
            )
            yield PageImage(i, img, rect.width, rect.height, dpi)
    finally:
        doc.close()  # solo lectura: el archivo original queda intacto
