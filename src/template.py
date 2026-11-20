"""Plantilla: preguntas, opciones y ROI independientes de la resolucion."""
import json
from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple

from .logger import get_logger

log = get_logger("template")


@dataclass
class Option:
    label: str
    roi: Tuple[float, float, float, float]  # x, y, w, h en pt (origen sup-izq)

    def pixel_roi(self, scale: float, pad_x: float = 0.0, pad_y: float = 0.0):
        x, y, w, h = self.roi
        return (int(round((x - pad_x) * scale)),
                int(round((y - pad_y) * scale)),
                int(round((w + 2 * pad_x) * scale)),
                int(round((h + 2 * pad_y) * scale)))


@dataclass
class Question:
    id: str
    page: int
    text: str
    options: List[Option]


@dataclass
class Template:
    name: str
    ref_width: float
    ref_height: float
    questions: List[Question]

    @property
    def pages(self) -> List[int]:
        return sorted({q.page for q in self.questions})

    def questions_on(self, page: int) -> List[Question]:
        return [q for q in self.questions if q.page == page]

    def scale_for(self, page_width_px: int, page_width_pt: float) -> float:
        """Pixeles por punto de referencia."""
        return (page_width_px / float(page_width_pt)) * \
               (page_width_pt / self.ref_width)


def load_template(path: Path) -> Template:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    ref = data.get("reference", {})
    questions = []
    for q in data["questions"]:
        options = [Option(o["label"], tuple(float(v) for v in o["roi"]))
                   for o in q["options"]]
        if len(options) < 2:
            raise ValueError("La pregunta " + str(q["id"]) + " necesita al menos 2 opciones")
        questions.append(Question(str(q["id"]), int(q["page"]),
                                  q.get("text", ""), options))
    if not questions:
        raise ValueError("La plantilla no define preguntas")
    tpl = Template(data.get("name", path.stem),
                   float(ref.get("width", 612.0)),
                   float(ref.get("height", 792.0)),
                   questions)
    log.info("Plantilla '%s': %d preguntas en %d pagina(s)",
             tpl.name, len(tpl.questions), len(tpl.pages))
    return tpl
