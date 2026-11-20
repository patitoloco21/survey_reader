"""Orquesta la lectura completa de un PDF de encuesta."""
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

from . import alignment, config
from .answer_detector import QuestionResult, evaluate
from .debug import save_overlay
from .image_processing import blue_mask
from .logger import get_logger
from .pdf_reader import iter_pages
from .template import Template

log = get_logger("survey_parser")


@dataclass
class SurveyResult:
    filename: str
    processed_at: str = field(
        default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    questions: List[QuestionResult] = field(default_factory=list)
    error: Optional[str] = None
    notes: List[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.error:
            return config.ERROR
        if any(q.needs_review for q in self.questions):
            return config.REVIEW
        return "OK"

    @property
    def answers(self) -> Dict[str, str]:
        return {q.id: q.answer for q in self.questions}

    @property
    def confidences(self) -> Dict[str, float]:
        return {q.id: q.confidence for q in self.questions}


def process_pdf(pdf_path: Path, template: Template, dpi: int = config.RENDER_DPI,
                debug: bool = False, debug_dir: Path = None,
                reference: Dict[int, np.ndarray] = None,
                align_cfg: config.AlignmentConfig = config.ALIGNMENT) -> SurveyResult:
    """PDF -> respuestas. Lanza excepcion solo ante fallos irrecuperables."""
    pdf_path = Path(pdf_path)
    result = SurveyResult(filename=pdf_path.name)
    needed = template.pages
    seen = set()

    for page in iter_pages(pdf_path, dpi=dpi, only=needed):
        seen.add(page.index)
        bgr = page.bgr

        if align_cfg.deskew:
            bgr, angle = alignment.deskew(bgr, align_cfg)
            if abs(angle) >= 0.5:
                result.notes.append("pagina " + str(page.index + 1) +
                                    " rotada " + format(angle, ".1f") + " grados")
        if align_cfg.ecc and reference and page.index in reference:
            bgr, ok = alignment.align_ecc(bgr, reference[page.index], align_cfg)
            if not ok:
                result.notes.append("ECC fallo en pagina " + str(page.index + 1))

        scale = template.scale_for(bgr.shape[1], page.width_pt)
        mask = blue_mask(bgr, scale)

        page_results = [evaluate(q, mask, scale)
                        for q in template.questions_on(page.index)]
        result.questions.extend(page_results)

        if debug and page_results:
            save_overlay(bgr, mask, page_results, pdf_path.name, page.index, debug_dir)

    missing = [p for p in needed if p not in seen]
    if missing:
        raise ValueError("El PDF no tiene las paginas requeridas por la plantilla: " +
                         ", ".join(str(p + 1) for p in missing))

    result.questions.sort(key=lambda q: (q.page, q.id))
    log.info("%s -> %s | %s", pdf_path.name, result.status,
             ", ".join(q.id + "=" + q.answer for q in result.questions))
    return result
