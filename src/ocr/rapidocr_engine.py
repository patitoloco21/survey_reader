"""Motor OCR local basado en RapidOCR (modelos PP-OCRv5 Latin en ONNX Runtime CPU)."""
from __future__ import annotations

import time
from typing import Any, Dict, List, Tuple

import numpy as np

from ..logger import get_logger
from .base import BaseOCREngine, OCRResult
from .preprocessing import compute_roi_ink_ratio, prepare_handwriting_roi

log = get_logger("ocr.rapidocr")


class RapidOCREngine(BaseOCREngine):
    """Ejecuta modelos PaddleOCR PP-OCRv5 (Latin/Español) sobre ONNX Runtime en CPU.

    Optimizaciones V1 para bajo consumo de RAM/CPU:
    - Carga unica del modelo por sesion.
    - Omite inferencia OCR sobre recortes vacios (ink_ratio < empty_ink_threshold).
    - Reconocimiento directo (use_det=False) en campos de una sola linea tras recorte
      ajustado de tinta (~20-40ms vs ~1400ms con detector de escena completo), con
      respaldo automatico a detector si la confianza es baja o el campo es multilinea.
    - Control explicito de hilos ONNX Runtime (intra_op_num_threads / inter_op_num_threads).
    """

    name = "rapidocr"

    def __init__(
        self,
        lang: str = "latin",
        max_threads: int = 2,
        empty_ink_threshold: float = 0.0012,
    ):
        super().__init__(lang=lang, max_threads=max_threads)
        self.empty_ink_threshold = float(empty_ink_threshold)
        self._engine: Any = None

    def load(self) -> None:
        if self._loaded and self._engine is not None:
            return
        from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

        lang_map = {
            "latin": LangRec.LATIN,
            "es": LangRec.LATIN,
            "spanish": LangRec.LATIN,
            "en": LangRec.EN,
        }
        rec_lang = lang_map.get(self.lang.lower(), LangRec.LATIN)

        params = {
            "Global.use_det": True,
            "Global.use_cls": False,
            "Global.use_rec": True,
            "Global.text_score": 0.1,
            "Rec.lang_type": rec_lang,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.model_type": ModelType.MOBILE,
            "EngineConfig.onnxruntime.intra_op_num_threads": self.max_threads,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        }
        t0 = time.perf_counter()
        self._engine = RapidOCR(params=params)
        self._loaded = True
        log.info(
            "RapidOCR cargado (lang=%s, threads=%d) en %.2fs",
            self.lang,
            self.max_threads,
            time.perf_counter() - t0,
        )

    def _extract_outputs(self, out: Any) -> Tuple[str, float, List[Dict[str, Any]]]:
        txts = list(out.txts) if getattr(out, "txts", None) else []
        scores = list(out.scores) if getattr(out, "scores", None) else []
        lines: List[Dict[str, Any]] = []
        parts: List[str] = []
        valid_scores: List[float] = []
        for txt, sc in zip(txts, scores):
            t = str(txt).strip()
            if t:
                s_val = float(sc)
                parts.append(t)
                valid_scores.append(s_val)
                lines.append({"text": t, "confidence": round(s_val, 4)})
        full_text = " ".join(parts).strip()
        mean_conf = sum(valid_scores) / len(valid_scores) if valid_scores else 0.0
        return full_text, float(max(0.0, min(1.0, mean_conf))), lines

    def recognize_roi(self, bgr_roi: np.ndarray, hint: str = "text") -> OCRResult:
        t0 = time.perf_counter()
        ink_ratio = compute_roi_ink_ratio(bgr_roi)
        if bgr_roi is None or bgr_roi.size == 0:
            return OCRResult(
                text="",
                confidence=0.0,
                elapsed_ms=0.0,
                engine_name=self.name,
                ink_ratio=0.0,
            )

        # Optimizacion §18.3: evitar inferencia neuronal en campos sin tinta relevante
        if ink_ratio < self.empty_ink_threshold:
            return OCRResult(
                text="",
                confidence=0.0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                engine_name=self.name,
                ink_ratio=round(ink_ratio, 6),
            )

        if not self._loaded:
            self.load()

        try:
            is_multiline = (hint or "text").lower() == "comment"

            if not is_multiline:
                # Via rapida para campos de una linea: recorte ajustado + rec directo (~25ms)
                prep_tight = prepare_handwriting_roi(bgr_roi, tight_crop=True)
                out_fast = self._engine(prep_tight, use_det=False, use_cls=False, use_rec=True)
                full_text, mean_conf, lines = self._extract_outputs(out_fast)

                # Respaldo con detector si el reconocimiento directo tuvo baja confianza
                if not full_text or mean_conf < 0.65:
                    prep_full = prepare_handwriting_roi(bgr_roi, tight_crop=False)
                    out_det = self._engine(prep_full, use_det=True, use_cls=False, use_rec=True)
                    det_text, det_conf, det_lines = self._extract_outputs(out_det)
                    if det_text and det_conf > mean_conf:
                        full_text, mean_conf, lines = det_text, det_conf, det_lines
            else:
                # Comentarios potencialmente multilinea: detector + reconocimiento
                prep_full = prepare_handwriting_roi(bgr_roi, tight_crop=False)
                out_det = self._engine(prep_full, use_det=True, use_cls=False, use_rec=True)
                full_text, mean_conf, lines = self._extract_outputs(out_det)
                if not full_text:
                    prep_tight = prepare_handwriting_roi(bgr_roi, tight_crop=True)
                    out_rec = self._engine(prep_tight, use_det=False, use_cls=False, use_rec=True)
                    full_text, mean_conf, lines = self._extract_outputs(out_rec)

            return OCRResult(
                text=full_text,
                confidence=round(mean_conf, 4),
                lines=lines,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                engine_name=self.name,
                ink_ratio=round(ink_ratio, 6),
            )
        except Exception as exc:
            log.error("Fallo de inferencia RapidOCR: %s", exc)
            return OCRResult(
                text="",
                confidence=0.0,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                engine_name=self.name,
                ink_ratio=round(ink_ratio, 6),
                error=str(exc),
            )

    def unload(self) -> None:
        self._engine = None
        self._loaded = False
