"""Motor de evaluacion de confianza por campo (OMR y OCR) con umbrales configurables."""
from __future__ import annotations

import re
from typing import Dict

from . import config
from .journey_config import FieldSpec
from .models import FieldResult, FieldStatus
from .ocr.base import OCRResult


_DATE_PATTERNS = (
    re.compile(r"^\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}$"),
    re.compile(r"^\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}$"),
)


def evaluate_ocr_field(
    field_spec: FieldSpec,
    ocr_res: OCRResult,
    thresholds: config.ConfidenceThresholds = config.THRESHOLDS,
) -> FieldResult:
    """Evalua confianza y estado de un campo manuscrito sin inventar informacion.

    Distingue explicitamente:
    - PROCESSING_ERROR: fallo tecnico del motor OCR.
    - UNANSWERED: recorte sin tinta relevante (respuesta vacia).
    - ILLEGIBLE: tinta presente pero sin texto legible o confianza muy baja.
    - LOW_CONFIDENCE: texto reconocido por debajo del umbral o con formato dudoso.
    - RECOGNIZED: texto reconocido sobre el umbral configurado y valido.
    """
    text = (ocr_res.text or "").strip()
    conf = float(max(0.0, min(1.0, ocr_res.confidence)))
    ink_ratio = float(ocr_res.ink_ratio)

    details: Dict[str, object] = {
        "engine": ocr_res.engine_name,
        "elapsed_ms": round(ocr_res.elapsed_ms, 2),
        "ink_ratio": round(ink_ratio, 6),
        "lines": ocr_res.lines,
    }

    if ocr_res.error:
        return FieldResult(
            field_id=field_spec.id,
            column=field_spec.column,
            label=field_spec.label,
            recognition_type="OCR",
            value="",
            raw_value=text,
            confidence=0.0,
            status=FieldStatus.PROCESSING_ERROR,
            reason=f"error técnico OCR: {ocr_res.error}",
            required=field_spec.required,
            roi_pt=field_spec.ocr_roi,
            details=details,
        )

    # 1. Campo genuinamente vacio (sin tinta visible) -> UNANSWERED (no ILLEGIBLE)
    if not text and ink_ratio < thresholds.ocr_min_ink_ratio:
        return FieldResult(
            field_id=field_spec.id,
            column=field_spec.column,
            label=field_spec.label,
            recognition_type="OCR",
            value="",
            raw_value="",
            confidence=1.0 if not field_spec.required else 0.0,
            status=FieldStatus.UNANSWERED,
            reason="campo sin respuesta" if field_spec.required else "",
            required=field_spec.required,
            roi_pt=field_spec.ocr_roi,
            details=details,
        )

    # 2. Hay tinta en la zona pero OCR no obtuvo texto o confianza es ilegible
    if (not text and ink_ratio >= thresholds.ocr_min_ink_ratio) or (
        conf < thresholds.ocr_illegible_confidence
    ):
        return FieldResult(
            field_id=field_spec.id,
            column=field_spec.column,
            label=field_spec.label,
            recognition_type="OCR",
            value=text,
            raw_value=text,
            confidence=round(conf, 4),
            status=FieldStatus.ILLEGIBLE,
            reason="escritura ilegible",
            required=field_spec.required,
            roi_pt=field_spec.ocr_roi,
            details=details,
        )

    # 3. Validaciones deterministicas por tipo de dato (NUNCA inventa ni corrige con IA)
    format_issue = _check_field_format(field_spec, text)
    if format_issue:
        return FieldResult(
            field_id=field_spec.id,
            column=field_spec.column,
            label=field_spec.label,
            recognition_type="OCR",
            value=text,
            raw_value=text,
            confidence=round(min(conf, thresholds.ocr_min_confidence - 0.05), 4),
            status=FieldStatus.LOW_CONFIDENCE,
            reason=format_issue,
            required=field_spec.required,
            roi_pt=field_spec.ocr_roi,
            details=details,
        )

    # 4. Evaluacion frente al umbral configurable de confianza OCR
    if conf < thresholds.ocr_min_confidence:
        return FieldResult(
            field_id=field_spec.id,
            column=field_spec.column,
            label=field_spec.label,
            recognition_type="OCR",
            value=text,
            raw_value=text,
            confidence=round(conf, 4),
            status=FieldStatus.LOW_CONFIDENCE,
            reason=f"baja confianza OCR ({conf:.2f} < {thresholds.ocr_min_confidence:.2f})",
            required=field_spec.required,
            roi_pt=field_spec.ocr_roi,
            details=details,
        )

    return FieldResult(
        field_id=field_spec.id,
        column=field_spec.column,
        label=field_spec.label,
        recognition_type="OCR",
        value=text,
        raw_value=text,
        confidence=round(conf, 4),
        status=FieldStatus.RECOGNIZED,
        reason="",
        required=field_spec.required,
        roi_pt=field_spec.ocr_roi,
        details=details,
    )


def evaluate_omr_confidence(
    field_result: FieldResult,
    thresholds: config.ConfidenceThresholds = config.THRESHOLDS,
) -> FieldResult:
    """Aplica el umbral configurable de confianza OMR al resultado del detector."""
    if (
        field_result.status == FieldStatus.RECOGNIZED
        and field_result.confidence < thresholds.omr_min_confidence
    ):
        field_result.status = FieldStatus.LOW_CONFIDENCE
        field_result.reason = (
            f"confianza OMR por debajo del umbral ({field_result.confidence:.2f} < "
            f"{thresholds.omr_min_confidence:.2f})"
        )
        field_result.value = ""
    return field_result


def _check_field_format(field_spec: FieldSpec, text: str) -> str:
    """Valida restricciones basicas (p. ej. edad numerica o formato fecha) sin inventar."""
    hint = (field_spec.ocr_hint or "text").lower()
    val_rules = field_spec.validation or {}

    if hint == "integer":
        clean = text.strip()
        if not clean.isdigit():
            return f"se esperaba número entero, se leyó '{text}'"
        num = int(clean)
        min_v = val_rules.get("min_int")
        max_v = val_rules.get("max_int")
        if min_v is not None and num < int(min_v):
            return f"valor {num} fuera de rango mínimo ({min_v})"
        if max_v is not None and num > int(max_v):
            return f"valor {num} fuera de rango máximo ({max_v})"

    elif hint == "date":
        clean = text.strip()
        if not any(p.match(clean) for p in _DATE_PATTERNS):
            return f"formato de fecha dudoso ('{text}')"

    regex = val_rules.get("regex")
    if regex and not re.match(regex, text):
        return f"el texto '{text}' no coincide con el formato esperado"

    return ""
