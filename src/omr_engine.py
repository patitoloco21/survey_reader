"""Interfaz modular OMR que reutiliza el detector existente (answer_detector.py).

Conserva las heuristicas comprobadas de tinta azul y agrega soporte para:
- Preguntas de opcion unica (reutilizando directamente answer_detector.evaluate).
- Casillas individuales tipo checkbox (p. ej. columnas T-W de beneficios).
- Diagnostico detallado por opcion (densidad, trazos, manchas, marcas debiles/parciales).
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import numpy as np

from . import config
from .answer_detector import QuestionResult, evaluate as legacy_evaluate
from .image_processing import blue_mask, crop, ink_stats
from .journey_config import FieldSpec
from .logger import get_logger
from .models import FieldResult, FieldStatus
from .template import Option, Question

log = get_logger("omr_engine")


def _union_roi(rois: List[Tuple[float, float, float, float]]) -> Optional[Tuple[float, float, float, float]]:
    if not rois:
        return None
    x0 = min(r[0] for r in rois)
    y0 = min(r[1] for r in rois)
    x1 = max(r[0] + r[2] for r in rois)
    y1 = max(r[1] + r[3] for r in rois)
    return (x0, y0, x1 - x0, y1 - y0)


class OMREngine:
    """Motor OMR modular desacoplado de la interfaz grafica."""

    def __init__(
        self,
        blue_cfg: config.BlueConfig = config.BLUE,
        detection_cfg: config.DetectionConfig = config.DETECTION,
    ):
        self.blue_cfg = blue_cfg
        self.detection_cfg = detection_cfg

    def build_mask(self, bgr: np.ndarray, scale: float) -> np.ndarray:
        """Reutiliza el segmentador de tinta azul y limpieza morfologica existente."""
        return blue_mask(bgr, scale, self.blue_cfg)

    def evaluate_field(
        self,
        field_spec: FieldSpec,
        mask: np.ndarray,
        scale: float,
        page_index: int = 0,
    ) -> FieldResult:
        """Evalua un campo OMR (opcion unica o checkbox) y conserva evidencia diagnostica."""
        if not field_spec.has_calibrated_roi:
            return FieldResult(
                field_id=field_spec.id,
                column=field_spec.column,
                label=field_spec.label,
                recognition_type="OMR",
                value="",
                raw_value="",
                confidence=0.0,
                status=FieldStatus.PROCESSING_ERROR,
                reason="ROI OMR no calibrada para este campo",
                required=field_spec.required,
            )

        if field_spec.omr_mode == "checkbox":
            return self._evaluate_checkbox(field_spec, mask, scale)
        return self._evaluate_single_choice(field_spec, mask, scale, page_index)

    def _evaluate_single_choice(
        self,
        field_spec: FieldSpec,
        mask: np.ndarray,
        scale: float,
        page_index: int,
    ) -> FieldResult:
        options = [
            Option(label=opt.label, roi=opt.roi)  # type: ignore[arg-type]
            for opt in field_spec.omr_options
            if opt.roi is not None
        ]
        question = Question(
            id=field_spec.id,
            page=page_index,
            text=field_spec.label,
            options=options,
        )
        qr: QuestionResult = legacy_evaluate(question, mask, scale, self.detection_cfg)

        option_details: List[Dict[str, object]] = []
        for opt_res in qr.options:
            option_details.append(
                {
                    "label": opt_res.label,
                    "ratio": round(opt_res.stats.ratio, 5),
                    "pixels": opt_res.stats.pixels,
                    "components": opt_res.stats.components,
                    "spread": round(opt_res.stats.spread, 4),
                    "selected": opt_res.selected,
                }
            )

        # Traducir salida del detector existente a los 7 estados obligatorios
        best_opt = max(qr.options, key=lambda o: o.ratio) if qr.options else None
        if qr.reason == "ok":
            status = FieldStatus.RECOGNIZED
            value = qr.answer
            raw_value = qr.answer
            reason = ""
        elif qr.reason == "sin_marca":
            status = FieldStatus.UNANSWERED
            value = ""
            raw_value = ""
            reason = "sin marca detectada"
        elif qr.reason == "multiple_marcas":
            status = FieldStatus.MULTIPLE_MARKS
            marked = [
                o.label
                for o in qr.options
                if o.ratio >= self.detection_cfg.multi_mark_min_ratio
            ]
            value = ""  # Nunca convertir respuesta ambigua en definitiva
            raw_value = " | ".join(marked)
            reason = f"múltiples opciones marcadas ({', '.join(marked)})"
        else:  # baja_confianza (marca debil, incompleta o mancha/ruido)
            status = FieldStatus.LOW_CONFIDENCE
            value = ""  # Nunca asumir valor definitivo si es dudoso
            raw_value = best_opt.label if best_opt else ""
            if best_opt and best_opt.stats.ratio < self.detection_cfg.strong_ink_ratio * 0.5:
                reason = f"marca débil o parcial en '{raw_value}' (densidad {best_opt.stats.ratio:.4f})"
            elif best_opt and best_opt.stats.components > 6 and best_opt.stats.dominant < 0.35:
                reason = f"posible mancha o ruido disperso en '{raw_value}'"
            else:
                reason = f"marca ambigua en '{raw_value}' (confianza {qr.confidence:.2f})"

        return FieldResult(
            field_id=field_spec.id,
            column=field_spec.column,
            label=field_spec.label,
            recognition_type="OMR",
            value=value,
            raw_value=raw_value,
            confidence=qr.confidence,
            status=status,
            reason=reason,
            required=field_spec.required,
            roi_pt=_union_roi([o.roi for o in options]),
            details={"mode": "single", "options": option_details},
        )

    def _evaluate_checkbox(
        self, field_spec: FieldSpec, mask: np.ndarray, scale: float
    ) -> FieldResult:
        """Evalua una casilla binaria (SÍ / NO / ambigua por marca debil o mancha)."""
        opt_spec = field_spec.omr_options[0]
        opt = Option(label=opt_spec.label, roi=opt_spec.roi)  # type: ignore[arg-type]
        rect = opt.pixel_roi(scale, self.detection_cfg.pad_x_pt, self.detection_cfg.pad_y_pt)
        stats = ink_stats(crop(mask, rect))

        ratio = stats.ratio
        details = {
            "mode": "checkbox",
            "ratio": round(ratio, 5),
            "pixels": stats.pixels,
            "components": stats.components,
            "spread": round(stats.spread, 4),
            "dominant": round(stats.dominant, 4),
        }

        if ratio >= self.detection_cfg.checkbox_mark_ratio:
            conf = min(1.0, 0.70 + 0.30 * min(1.0, ratio / max(0.001, self.detection_cfg.strong_ink_ratio)))
            return FieldResult(
                field_id=field_spec.id,
                column=field_spec.column,
                label=field_spec.label,
                recognition_type="OMR",
                value=field_spec.checkbox_true_value,
                raw_value=field_spec.checkbox_true_value,
                confidence=round(conf, 3),
                status=FieldStatus.RECOGNIZED,
                reason="",
                required=field_spec.required,
                roi_pt=opt.roi,
                details=details,
            )

        if ratio < self.detection_cfg.checkbox_weak_ratio:
            return FieldResult(
                field_id=field_spec.id,
                column=field_spec.column,
                label=field_spec.label,
                recognition_type="OMR",
                value=field_spec.checkbox_false_value,
                raw_value=field_spec.checkbox_false_value,
                confidence=0.95,
                status=FieldStatus.RECOGNIZED,
                reason="",
                required=field_spec.required,
                roi_pt=opt.roi,
                details=details,
            )

        # Zona gris entre checkbox_weak_ratio y checkbox_mark_ratio -> marca debil/mancha -> dudosa
        conf = round(ratio / max(0.001, self.detection_cfg.checkbox_mark_ratio), 3)
        return FieldResult(
            field_id=field_spec.id,
            column=field_spec.column,
            label=field_spec.label,
            recognition_type="OMR",
            value="",
            raw_value=field_spec.checkbox_true_value,
            confidence=min(0.65, conf),
            status=FieldStatus.LOW_CONFIDENCE,
            reason=f"marca débil o parcial en casilla (densidad {ratio:.4f})",
            required=field_spec.required,
            roi_pt=opt.roi,
            details=details,
        )
