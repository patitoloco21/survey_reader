"""Correccion geometrica del escaneo.

1. Deskew (por defecto): las lineas horizontales de las tablas se detectan con
   Hough y la mediana de sus angulos endereza la pagina.
2. ECC (opcional): registro euclidiano contra la plantilla en blanco.
3. Homografia con features: NO en la v1; solo hace falta con fotos en
   perspectiva, no con escaneos.
"""
import cv2
import numpy as np

from . import config
from .logger import get_logger

log = get_logger("alignment")


def estimate_skew(bgr: np.ndarray, max_angle: float = 5.0) -> float:
    """Angulo de rotacion en grados (positivo = horario)."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 60, 180, apertureSize=3)
    min_len = int(0.20 * bgr.shape[1])
    lines = cv2.HoughLinesP(edges, 1, np.pi / 720, threshold=110,
                            minLineLength=min_len, maxLineGap=8)
    if lines is None:
        return 0.0
    angles = []
    for x1, y1, x2, y2 in lines.reshape(-1, 4):
        ang = np.degrees(np.arctan2(float(y2 - y1), float(x2 - x1)))
        if abs(ang) <= max_angle:
            angles.append(ang)
    if not angles:
        return 0.0
    return float(np.median(angles))


def rotate(bgr: np.ndarray, angle: float) -> np.ndarray:
    if abs(angle) < 0.05:
        return bgr
    h, w = bgr.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
    return cv2.warpAffine(bgr, m, (w, h), flags=cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_CONSTANT,
                          borderValue=(255, 255, 255))


def deskew(bgr: np.ndarray, cfg: config.AlignmentConfig = config.ALIGNMENT):
    angle = estimate_skew(bgr, cfg.max_skew_deg)
    if abs(angle) >= 0.05:
        log.debug("Deskew aplicado: %.2f grados", angle)
    return rotate(bgr, angle), angle


def align_ecc(bgr: np.ndarray, reference_bgr: np.ndarray,
              cfg: config.AlignmentConfig = config.ALIGNMENT):
    """Registro euclidiano (rotacion + traslacion) contra la referencia."""
    if reference_bgr is None:
        return bgr, False
    ref = reference_bgr
    if ref.shape[:2] != bgr.shape[:2]:
        ref = cv2.resize(ref, (bgr.shape[1], bgr.shape[0]),
                         interpolation=cv2.INTER_AREA)
    g_ref = cv2.GaussianBlur(cv2.cvtColor(ref, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    g_img = cv2.GaussianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    warp = np.eye(2, 3, dtype=np.float32)
    criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT,
                cfg.ecc_iterations, cfg.ecc_eps)
    try:
        cv2.findTransformECC(g_ref.astype(np.float32) / 255.0,
                             g_img.astype(np.float32) / 255.0,
                             warp, cv2.MOTION_EUCLIDEAN, criteria, None, 5)
    except cv2.error as exc:
        log.warning("ECC no convergio (%s); se continua sin alineacion fina",
                    str(exc).splitlines()[-1][:120])
        return bgr, False
    h, w = bgr.shape[:2]
    out = cv2.warpAffine(bgr, warp, (w, h),
                         flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                         borderMode=cv2.BORDER_CONSTANT,
                         borderValue=(255, 255, 255))
    return out, True
