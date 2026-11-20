"""Imagenes de depuracion: solo se generan con --debug."""
from pathlib import Path

import cv2
import numpy as np

from . import config
from .logger import get_logger

log = get_logger("debug_view")

GREEN = (0, 170, 0)
RED = (0, 0, 220)
GRAY = (150, 150, 150)


def render_overlay(bgr: np.ndarray, mask: np.ndarray, results) -> np.ndarray:
    """Dibuja ROIs, tinta detectada, respuesta elegida y confianza."""
    out = bgr.copy()
    tint = np.zeros_like(out)
    tint[:, :] = (255, 0, 255)
    out = np.where(mask[:, :, None] > 0,
                   cv2.addWeighted(out, 0.35, tint, 0.65, 0), out)

    for qr in results:
        for opt in qr.options:
            x, y, w, h = opt.rect
            if opt.selected:
                color, thick = GREEN, 3
            elif qr.needs_review:
                color, thick = RED, 2
            else:
                color, thick = GRAY, 1
            cv2.rectangle(out, (x, y), (x + w, y + h), color, thick)
            cv2.putText(out, opt.label + " " + format(opt.ratio, ".3f"),
                        (x + 2, max(12, y - 4)), cv2.FONT_HERSHEY_SIMPLEX,
                        0.38, color, 1, cv2.LINE_AA)
        x0 = min(o.rect[0] for o in qr.options)
        y0 = min(o.rect[1] for o in qr.options)
        label = qr.id + ": " + qr.answer + " (" + format(qr.confidence, ".2f") + ")"
        if qr.reason != "ok":
            label += " [" + qr.reason + "]"
        cv2.putText(out, label, (max(5, x0 - 130), y0 + 14),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                    RED if qr.needs_review else GREEN, 2, cv2.LINE_AA)
    return out


def save_overlay(bgr, mask, results, pdf_name: str, page_index: int,
                 debug_dir: Path = None) -> Path:
    debug_dir = Path(debug_dir or config.DEBUG_DIR)
    debug_dir.mkdir(parents=True, exist_ok=True)
    path = debug_dir / (Path(pdf_name).stem + "_page" +
                        str(page_index + 1) + "_detected.png")
    cv2.imwrite(str(path), render_overlay(bgr, mask, results))
    log.debug("Debug guardado en %s", path)
    return path
