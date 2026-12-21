"""Pipeline de extraccion por pagina.

- Template Method: `process_page` define los pasos fijos (recortar -> extraer -> evaluar).
- Strategy: cada FieldType tiene su extractor (manuscrito vs. marcas).
- Chain of Responsibility: OCR local -> refinador IA (opcional) -> normalizador/validador.
"""
from __future__ import annotations

from typing import Dict, Optional, Protocol

import cv2
import numpy as np

from ..domain.models import (
    ExtractedField,
    ExtractionStatus,
    FieldType,
    PageResult,
    RelativeROI,
    Template,
    TemplateField,
)
from ..domain.validators import normalize
from ..ports import ImageReader, MarkDetector, TextRecognizer, TextRefiner


def _png(crop: np.ndarray) -> bytes:
    if crop is None or crop.size == 0:
        return b""
    ok, buf = cv2.imencode(".png", crop)
    return buf.tobytes() if ok else b""


def crop_relative(page_bgr: np.ndarray, roi: RelativeROI, pad: float = 0.003) -> np.ndarray:
    h, w = page_bgr.shape[:2]
    x, y, rw, rh = roi
    x0, y0 = max(0, int((x - pad) * w)), max(0, int((y - pad) * h))
    x1, y1 = min(w, int((x + rw + pad) * w)), min(h, int((y + rh + pad) * h))
    if x1 <= x0 or y1 <= y0:
        return np.zeros((0, 0, 3), dtype=np.uint8)
    return page_bgr[y0:y1, x0:x1].copy()


class FieldExtractor(Protocol):
    def extract(self, field: TemplateField, page_bgr: np.ndarray) -> ExtractedField: ...


_HINTS = {FieldType.DATE: "date", FieldType.TEXT: "text", FieldType.CHOICE_TEXT: "text"}


class HandwritingExtractor:
    def __init__(self, recognizer: TextRecognizer, refiner: TextRefiner, min_confidence: float,
                 vision: Optional[ImageReader] = None):
        self._recognizer = recognizer
        self._refiner = refiner
        self._min_conf = min_confidence
        self._vision = vision

    def extract(self, field: TemplateField, page_bgr: np.ndarray) -> ExtractedField:
        crop = crop_relative(page_bgr, field.roi)  # type: ignore[arg-type]
        # Eslabon 1: OCR local (gratis). Sirve para detectar campos vacios y no pagar IA por ellos.
        ocr = self._recognizer.recognize(crop, hint=field.hint or _HINTS.get(field.type, "text"))
        blank = not ocr.text.strip() and ocr.ink_ratio < 0.002 and not ocr.error
        if blank:
            return ExtractedField(field.key, field.label, "", "", 1.0, ExtractionStatus.EMPTY, "ocr")

        # Eslabon 2: IA con vision sobre el recorte.
        if self._vision is not None:
            seen = self._vision.read(field, _png(crop))
            if seen is not None:
                if not seen.value:
                    return ExtractedField(field.key, field.label, "", ocr.text, seen.confidence,
                                          ExtractionStatus.EMPTY, seen.source)
                value, factor = normalize(field, seen.value)
                conf = round(seen.confidence * factor, 3)
                status = ExtractionStatus.OK if conf >= self._min_conf else ExtractionStatus.LOW_CONFIDENCE
                return ExtractedField(field.key, field.label, value, ocr.text, conf, status, seen.source)

        if ocr.error and not ocr.text:
            status = ExtractionStatus.EMPTY if ocr.ink_ratio < 0.002 else ExtractionStatus.ERROR
            return ExtractedField(field.key, field.label, "", "", 0.0, status, "ocr", ocr.error)
        if not ocr.text.strip():
            return ExtractedField(field.key, field.label, "", "", 0.0, ExtractionStatus.EMPTY, "ocr")

        # Eslabon 3: IA de texto (o solo OCR). Si falla o esta desactivada, seguimos con el OCR.
        refined = self._refiner.refine(field, ocr)
        if refined and refined.value:
            value, factor = normalize(field, refined.value)
            conf, source = refined.confidence * factor, refined.source
        else:
            value, factor = normalize(field, ocr.text)
            conf, source = ocr.confidence * factor, "ocr"

        status = ExtractionStatus.OK if conf >= self._min_conf else ExtractionStatus.LOW_CONFIDENCE
        return ExtractedField(field.key, field.label, value, ocr.text, round(conf, 3), status, source)


class CheckboxExtractor:
    def __init__(self, detector: MarkDetector, threshold: float):
        self._detector = detector
        self._threshold = threshold

    def extract(self, field: TemplateField, page_bgr: np.ndarray) -> ExtractedField:
        ratio = self._detector.fill_ratio(crop_relative(page_bgr, field.roi))  # type: ignore[arg-type]
        marked = ratio >= self._threshold
        # confianza: distancia relativa al umbral
        conf = min(1.0, abs(ratio - self._threshold) / max(self._threshold, 1e-6))
        status = ExtractionStatus.OK if conf >= 0.3 else ExtractionStatus.LOW_CONFIDENCE
        return ExtractedField(
            field.key, field.label, "SI" if marked else "NO", f"{ratio:.4f}", round(conf, 3), status, "omr"
        )


class MarkChoiceExtractor:
    def __init__(self, detector: MarkDetector, threshold: float):
        self._detector = detector
        self._threshold = threshold

    def extract(self, field: TemplateField, page_bgr: np.ndarray) -> ExtractedField:
        ratios = [(o.label, self._detector.fill_ratio(crop_relative(page_bgr, o.roi))) for o in field.mark_options]
        ratios.sort(key=lambda x: x[1], reverse=True)
        raw = ", ".join(f"{l}={r:.4f}" for l, r in ratios)
        best_label, best = ratios[0]
        second = ratios[1][1] if len(ratios) > 1 else 0.0
        if best < self._threshold:
            return ExtractedField(field.key, field.label, "", raw, 1.0, ExtractionStatus.EMPTY, "omr", "Sin marca")
        if second >= self._threshold and second > best * 0.7:
            return ExtractedField(field.key, field.label, best_label, raw, 0.3,
                                  ExtractionStatus.LOW_CONFIDENCE, "omr", "Posibles marcas multiples")
        conf = min(1.0, (best - second) / max(best, 1e-6))
        status = ExtractionStatus.OK if conf >= 0.4 else ExtractionStatus.LOW_CONFIDENCE
        return ExtractedField(field.key, field.label, best_label, raw, round(conf, 3), status, "omr")


class ConstantExtractor:
    """Devuelve un valor fijo configurado en la plantilla (sin leer la imagen)."""

    def extract(self, field: TemplateField, page_bgr: np.ndarray) -> ExtractedField:
        val = field.constant_value
        return ExtractedField(
            field.key, field.label, val, val, 1.0,
            ExtractionStatus.OK if val else ExtractionStatus.EMPTY, "constant",
        )


class RowChoiceExtractor:
    """Lee un solo rectangulo que abarca toda la pregunta y sus opciones impresas usando IA con vision."""

    def __init__(self, min_confidence: float, vision: Optional[ImageReader] = None):
        self._min_conf = min_confidence
        self._vision = vision

    def extract(self, field: TemplateField, page_bgr: np.ndarray) -> ExtractedField:
        if self._vision is None:
            return ExtractedField(
                field.key, field.label, "", "", 0.0, ExtractionStatus.LOW_CONFIDENCE, "row_choice",
                "Activa la IA con vision (SR_AI_PROVIDER=deepseek, SR_AI_MODE=vision) o usa 'Opcion marcada' por casilla",
            )
        crop = crop_relative(page_bgr, field.roi)  # type: ignore[arg-type]
        seen = self._vision.read(field, _png(crop))
        if seen is None:
            reason = getattr(self._vision, "disabled_reason", "") or "No se pudo consultar la IA con vision"
            return ExtractedField(
                field.key, field.label, "", "", 0.0, ExtractionStatus.ERROR, "row_choice", reason
            )
        if not seen.value:
            return ExtractedField(
                field.key, field.label, "", "", seen.confidence, ExtractionStatus.EMPTY, seen.source, "Sin marca"
            )
        value, factor = normalize(field, seen.value)
        conf = round(seen.confidence * factor, 3)
        status = ExtractionStatus.OK if conf >= self._min_conf else ExtractionStatus.LOW_CONFIDENCE
        note = "" if status == ExtractionStatus.OK else "Revisar marca"
        return ExtractedField(field.key, field.label, value, seen.value, conf, status, seen.source, note)


class PageProcessor:
    def __init__(self, extractors: Dict[FieldType, FieldExtractor]):
        self._extractors = extractors

    def process_page(self, template: Template, page_index: int, page_bgr: np.ndarray) -> PageResult:
        result = PageResult(page_index=page_index)
        for field in template.fields:
            extractor = self._extractors[field.type]
            try:
                ef = extractor.extract(field, page_bgr)
            except Exception as exc:  # un campo roto no tumba la pagina
                ef = ExtractedField(field.key, field.label, "", "", 0.0, ExtractionStatus.ERROR, "", str(exc))
            if field.required and ef.status == ExtractionStatus.EMPTY:
                ef.status = ExtractionStatus.LOW_CONFIDENCE
                ef.note = (ef.note + " | Campo obligatorio vacio").strip(" |")
            result.fields[field.key] = ef
        return result
