"""Decide que opcion esta marcada, o si la pregunta debe revisarse."""
from dataclasses import dataclass, field
from typing import List, Optional

import numpy as np

from . import config
from .image_processing import InkStats, crop, ink_stats
from .logger import get_logger
from .template import Question

log = get_logger("answer_detector")


@dataclass
class OptionResult:
    label: str
    rect: tuple                 # ROI en pixeles (x, y, w, h)
    stats: InkStats
    selected: bool = False

    @property
    def ratio(self) -> float:
        return self.stats.ratio


@dataclass
class QuestionResult:
    id: str
    page: int
    answer: str                 # etiqueta o "REVISAR"
    confidence: float           # 0.0 - 1.0
    reason: str                 # ok | sin_marca | multiple_marcas | baja_confianza
    options: List[OptionResult] = field(default_factory=list)

    @property
    def needs_review(self) -> bool:
        return self.answer == config.REVIEW


def evaluate(question: Question, mask: np.ndarray, scale: float,
             cfg: config.DetectionConfig = config.DETECTION) -> QuestionResult:
    results: List[OptionResult] = []
    for opt in question.options:
        rect = opt.pixel_roi(scale, cfg.pad_x_pt, cfg.pad_y_pt)
        results.append(OptionResult(opt.label, rect, ink_stats(crop(mask, rect))))

    ranked = sorted(results, key=lambda o: o.ratio, reverse=True)
    best = ranked[0]
    second: Optional[OptionResult] = ranked[1] if len(ranked) > 1 else None
    best_r = best.ratio
    second_r = second.ratio if second else 0.0

    # Confianza = separacion respecto al segundo lugar + intensidad absoluta.
    margin = (best_r - second_r) / best_r if best_r > 0 else 0.0
    strength = min(best_r / cfg.strong_ink_ratio, 1.0) if cfg.strong_ink_ratio else 0.0
    confidence = cfg.margin_weight * margin + (1.0 - cfg.margin_weight) * strength
    confidence = float(max(0.0, min(1.0, confidence)))

    if best_r < cfg.min_ink_ratio:
        answer, reason, confidence = config.REVIEW, "sin_marca", 0.0
    elif (second_r >= cfg.multi_mark_min_ratio and
          best_r > 0 and second_r / best_r >= cfg.multi_mark_rel):
        answer, reason = config.REVIEW, "multiple_marcas"
    elif confidence < cfg.min_confidence:
        answer, reason = config.REVIEW, "baja_confianza"
    else:
        answer, reason = best.label, "ok"
        best.selected = True

    log.debug("%s -> %s (%.2f, %s) | %s", question.id, answer, confidence, reason,
              ", ".join(o.label + "=" + format(o.ratio, ".4f") for o in results))
    return QuestionResult(question.id, question.page, answer, round(confidence, 3),
                          reason, results)
