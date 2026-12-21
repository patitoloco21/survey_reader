"""OpenCV: mascara de tinta azul, limpieza morfologica y metricas de ROI.

Optimizado en memoria: evita copias int16 de imagen completa usando resta saturada
nativa de OpenCV (cv2.subtract en uint8, matematicamente equivalente para umbrales > 0).
"""
from dataclasses import dataclass

import cv2
import numpy as np

from . import config
from .logger import get_logger

log = get_logger("image_processing")


def _odd(n: int) -> int:
    n = max(1, int(round(n)))
    return n if n % 2 == 1 else n + 1


def blue_mask(
    bgr: np.ndarray,
    scale: float = 1.0,
    cfg: config.BlueConfig = config.BLUE,
) -> np.ndarray:
    """Mascara binaria (0/255) con los pixeles de tinta azul."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    m_hsv = cv2.inRange(
        hsv,
        np.array(cfg.hsv_lower, np.uint8),
        np.array(cfg.hsv_upper, np.uint8),
    )

    # Resta saturada uint8: equivalente a (b - r >= delta) cuando delta > 0, sin int16
    b, g, r = cv2.split(bgr)
    diff_br = cv2.subtract(b, r)
    diff_bg = cv2.subtract(b, g)
    m_dom = np.where(
        (diff_br >= cfg.dark_delta_r)
        & (diff_bg >= cfg.dark_delta_g)
        & (b >= cfg.dark_min_blue),
        255,
        0,
    ).astype(np.uint8)
    del b, g, r, diff_br, diff_bg

    mask = cv2.bitwise_or(m_hsv, m_dom)
    del m_hsv, m_dom
    mask[hsv[:, :, 1] < cfg.min_saturation] = 0
    del hsv
    return clean_mask(mask, scale, cfg)


def clean_mask(
    mask: np.ndarray,
    scale: float = 1.0,
    cfg: config.BlueConfig = config.BLUE,
) -> np.ndarray:
    """Apertura (quita ruido) + cierre (une trazos) + filtro de blobs."""
    k_open = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (_odd(cfg.open_kernel_pt * scale),) * 2
    )
    k_close = cv2.getStructuringElement(
        cv2.MORPH_ELLIPSE, (_odd(cfg.close_kernel_pt * scale),) * 2
    )
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k_open)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k_close)

    min_area = max(4.0, cfg.min_blob_area_pt2 * scale * scale)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    if n > 1:
        keep = np.zeros(n, dtype=bool)
        keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= min_area
        mask = np.where(keep[labels], 255, 0).astype(np.uint8)
    return mask


@dataclass
class InkStats:
    """Evidencia de tinta dentro de una ROI."""

    pixels: int  # pixeles azules
    area: int  # pixeles de la ROI
    ratio: float  # densidad = pixels / area
    components: int  # trazos separados
    largest: int  # area del trazo mayor
    spread: float  # (bbox de la tinta) / (area de la ROI)

    @property
    def dominant(self) -> float:
        return self.largest / self.pixels if self.pixels else 0.0


def ink_stats(mask_roi: np.ndarray) -> InkStats:
    area = int(mask_roi.size)
    if area == 0:
        return InkStats(0, 0, 0.0, 0, 0, 0.0)
    pixels = int(cv2.countNonZero(mask_roi))
    if pixels == 0:
        return InkStats(0, area, 0.0, 0, 0, 0.0)

    n, _, stats, _ = cv2.connectedComponentsWithStats(mask_roi, 8)
    comps = max(0, n - 1)
    largest = int(stats[1:, cv2.CC_STAT_AREA].max()) if comps else 0

    ys, xs = np.nonzero(mask_roi)
    bbox = (xs.max() - xs.min() + 1) * (ys.max() - ys.min() + 1)
    return InkStats(pixels, area, pixels / area, comps, largest, bbox / area)


def crop(img: np.ndarray, rect) -> np.ndarray:
    """Recorte seguro: recorta el rectangulo a los limites de la imagen."""
    x, y, w, h = rect
    h_img, w_img = img.shape[:2]
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(w_img, int(x + w)), min(h_img, int(y + h))
    if x1 <= x0 or y1 <= y0:
        return img[0:0, 0:0]
    return img[y0:y1, x0:x1]
