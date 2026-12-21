"""Adaptador opcional para Tesseract OCR (con limitaciones documentadas en manuscrito)."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np

from ..logger import get_logger
from .base import BaseOCREngine, OCRResult
from .preprocessing import compute_roi_ink_ratio, prepare_handwriting_roi

log = get_logger("ocr.tesseract")


class TesseractOCREngine(BaseOCREngine):
    """Adaptador local via binario tesseract CLI (no recomendado para manuscrito cursivo)."""

    name = "tesseract"

    def __init__(self, lang: str = "spa", max_threads: int = 2):
        super().__init__(lang=lang, max_threads=max_threads)
        self._exe: str = ""

    def load(self) -> None:
        exe = shutil.which("tesseract")
        if not exe:
            for candidate in (
                r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
            ):
                if Path(candidate).exists():
                    exe = candidate
                    break
        if not exe:
            raise RuntimeError("No se encontro el ejecutable 'tesseract' en el sistema.")
        self._exe = exe
        self._loaded = True

    def recognize_roi(self, bgr_roi: np.ndarray, hint: str = "text") -> OCRResult:
        t0 = time.perf_counter()
        ink_ratio = compute_roi_ink_ratio(bgr_roi)
        if bgr_roi is None or bgr_roi.size == 0:
            return OCRResult(engine_name=self.name)
        if not self._loaded:
            self.load()
        try:
            prep = prepare_handwriting_roi(bgr_roi)
            lang = "spa" if self.lang.lower() in ("latin", "es", "spanish", "spa") else self.lang
            psm = "6" if hint == "comment" else "7"
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                tmp_path = Path(tf.name)
            try:
                cv2.imwrite(str(tmp_path), prep)
                proc = subprocess.run(
                    [self._exe, str(tmp_path), "stdout", "-l", lang, "--psm", psm, "tsv"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
            finally:
                tmp_path.unlink(missing_ok=True)

            if proc.returncode != 0:
                raise RuntimeError(proc.stderr.strip() or f"tesseract exit {proc.returncode}")

            words, confs = [], []
            for line in proc.stdout.splitlines()[1:]:
                cols = line.split("\t")
                if len(cols) >= 12:
                    txt = cols[11].strip()
                    try:
                        c = float(cols[10])
                    except ValueError:
                        c = -1.0
                    if txt and c >= 0:
                        words.append(txt)
                        confs.append(c / 100.0)
            mean_conf = sum(confs) / len(confs) if confs else 0.0
            return OCRResult(
                text=" ".join(words).strip(),
                confidence=round(float(max(0.0, min(1.0, mean_conf))), 4),
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                engine_name=self.name,
                ink_ratio=round(ink_ratio, 6),
            )
        except Exception as exc:
            log.error("Fallo Tesseract: %s", exc)
            return OCRResult(
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                engine_name=self.name,
                ink_ratio=round(ink_ratio, 6),
                error=str(exc),
            )
