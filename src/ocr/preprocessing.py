"""Preprocesamiento ligero, recorte ajustado de tinta y medicion para ROIs manuscritas."""
from __future__ import annotations

import cv2
import numpy as np


def _ink_binary_mask(inner_bgr: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(inner_bgr, cv2.COLOR_BGR2GRAY)
    bg = float(np.percentile(gray, 90))
    thresh = max(40.0, bg - 35.0)
    dark_mask = gray < thresh

    # Detectar tambien tinta azul clara con luminancia media (resta uint8 sin int16)
    blue_diff = cv2.subtract(inner_bgr[:, :, 0], inner_bgr[:, :, 2])
    blue_ink = blue_diff >= 25

    ink_mask = (dark_mask | blue_ink).astype(np.uint8) * 255
    if ink_mask.shape[0] >= 5 and ink_mask.shape[1] >= 5:
        ink_mask = cv2.medianBlur(ink_mask, 3)
    return ink_mask


def compute_roi_ink_ratio(bgr_roi: np.ndarray, border_margin_ratio: float = 0.08) -> float:
    """Estima la fraccion de pixeles con trazo (tinta oscura o azul) en una ROI.

    Permite distinguir un campo vacio (UNANSWERED) de escritura/garabatos no
    legibles (ILLEGIBLE), recortando un margen proporcional a la dimension menor
    (max 14 px) para ignorar bordes de caja sin cortar letras en campos anchos.
    """
    if bgr_roi is None or bgr_roi.size == 0:
        return 0.0
    h, w = bgr_roi.shape[:2]
    if h < 4 or w < 4:
        return 0.0

    margin = min(14, max(4, int(round(min(h, w) * border_margin_ratio))))
    if 2 * margin >= h or 2 * margin >= w:
        margin = max(1, min(h, w) // 8)
    inner = bgr_roi[margin : h - margin, margin : w - margin]
    if inner.size == 0:
        return 0.0

    ink_mask = _ink_binary_mask(inner)
    return float(cv2.countNonZero(ink_mask)) / float(ink_mask.size)


def crop_to_ink_bbox(
    bgr_roi: np.ndarray, border_margin_ratio: float = 0.08, pad_px: int = 8
) -> np.ndarray:
    """Recorta margenes blancos y bordes tenues de caja alrededor de los trazos reales."""
    if bgr_roi is None or bgr_roi.size == 0:
        return bgr_roi
    h, w = bgr_roi.shape[:2]
    if h < 8 or w < 8:
        return bgr_roi

    # Margen proporcional a la dimension menor (max 14 px): omite borde de caja sin cortar texto
    margin = min(14, max(4, int(round(min(h, w) * border_margin_ratio))))
    if 2 * margin >= h or 2 * margin >= w:
        margin = max(1, min(h, w) // 8)
    my, mx = margin, margin
    inner = bgr_roi[my : h - my, mx : w - mx]
    gray = cv2.cvtColor(inner, cv2.COLOR_BGR2GRAY)
    bg = float(np.percentile(gray, 90))
    # Umbral mas estricto para ignorar lineas grises claras de recuadros impresos
    strong_dark = gray < max(40.0, bg - 55.0)
    blue_ink = cv2.subtract(inner[:, :, 0], inner[:, :, 2]) >= 28
    mask = (strong_dark | blue_ink).astype(np.uint8) * 255
    if mask.shape[0] >= 5 and mask.shape[1] >= 5:
        mask = cv2.medianBlur(mask, 3)

    ys, xs = np.nonzero(mask)
    if xs.size == 0:
        # Respaldo con umbral suave si la escritura es muy tenue
        mask = _ink_binary_mask(inner)
        ys, xs = np.nonzero(mask)
        if xs.size == 0:
            return inner

    x0 = max(0, int(xs.min()) + mx - pad_px)
    y0 = max(0, int(ys.min()) + my - pad_px)
    x1 = min(w, int(xs.max()) + mx + pad_px + 1)
    y1 = min(h, int(ys.max()) + my + pad_px + 1)
    return bgr_roi[y0:y1, x0:x1]


def prepare_handwriting_roi(
    bgr_roi: np.ndarray, min_height: int = 48, tight_crop: bool = False
) -> np.ndarray:
    """Normaliza contraste y agrega margen blanco suave para mejorar inferencia OCR.

    No binariza agresivamente para conservar trazos finos de boligrafo.
    """
    if bgr_roi is None or bgr_roi.size == 0:
        return bgr_roi

    img = crop_to_ink_bbox(bgr_roi) if tight_crop else bgr_roi
    h, w = img.shape[:2]

    # Escalar suavemente recortes muy bajos (p. ej. edad o fecha en cajas pequeñas)
    if h < min_height and h > 0:
        factor = min(3.0, float(min_height) / float(h))
        img = cv2.resize(
            img,
            (max(1, int(round(w * factor))), max(1, int(round(h * factor)))),
            interpolation=cv2.INTER_CUBIC,
        )

    # Normalizacion ligera de contraste en luminancia (LAB + CLAHE conservador)
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8))
    l_eq = clahe.apply(l_ch)
    enhanced = cv2.cvtColor(cv2.merge((l_eq, a_ch, b_ch)), cv2.COLOR_LAB2BGR)

    pad = max(6, int(round(min(enhanced.shape[:2]) * 0.10)))
    return cv2.copyMakeBorder(
        enhanced, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(255, 255, 255)
    )
