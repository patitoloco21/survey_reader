"""Reglas de normalizacion por tipo de campo (patron Strategy por FieldType)."""
from __future__ import annotations

import difflib
import re
import unicodedata
from datetime import date
from typing import Callable, Dict, List, Optional, Tuple

from .models import FieldType, TemplateField

_MONTHS = {
    "ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6,
    "jul": 7, "ago": 8, "sep": 9, "set": 9, "oct": 10, "nov": 11, "dic": 12,
}


def strip_accents(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn"
    )


def normalize_date(text: str) -> Optional[str]:
    """Intenta convertir texto libre a DD/MM/AAAA. Devuelve None si no es una fecha valida."""
    t = strip_accents(text.lower()).strip()
    m = re.search(r"(\d{1,2})\s*[/\-. ]\s*(\d{1,2})\s*[/\-. ]\s*(\d{2,4})", t)
    if m:
        d, mo, y = (int(g) for g in m.groups())
    else:
        m = re.search(r"(\d{1,2})\s*(?:de\s*)?([a-z]{3,})\.?\s*(?:de\s*|del\s*)?(\d{2,4})", t)
        if not m or m.group(2)[:3] not in _MONTHS:
            return None
        d, mo, y = int(m.group(1)), _MONTHS[m.group(2)[:3]], int(m.group(3))
    if y < 100:
        y += 2000
    try:
        return date(y, mo, d).strftime("%d/%m/%Y")
    except ValueError:
        return None


def best_choice(text: str, options: List[str]) -> Tuple[Optional[str], float]:
    """Empareja texto OCR contra una lista cerrada (fuzzy). Devuelve (opcion, similitud)."""
    if not text.strip() or not options:
        return None, 0.0
    norm = lambda s: strip_accents(s.lower()).strip()
    target = norm(text)
    scored = [(o, difflib.SequenceMatcher(None, target, norm(o)).ratio()) for o in options]
    # bonus si una opcion esta contenida en el texto
    scored = [(o, max(s, 0.9 if norm(o) and norm(o) in target else 0.0)) for o, s in scored]
    return max(scored, key=lambda x: x[1])


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


Normalizer = Callable[[TemplateField, str], Tuple[str, float]]


def _text(f: TemplateField, raw: str) -> Tuple[str, float]:
    return clean_text(raw), 1.0


def _date(f: TemplateField, raw: str) -> Tuple[str, float]:
    d = normalize_date(raw)
    return (d, 1.0) if d else (clean_text(raw), 0.3)


def _choice(f: TemplateField, raw: str) -> Tuple[str, float]:
    opt, score = best_choice(raw, f.options)
    return (opt, score) if opt and score >= 0.55 else (clean_text(raw), 0.3)


NORMALIZERS: Dict[FieldType, Normalizer] = {
    FieldType.TEXT: _text,
    FieldType.DATE: _date,
    FieldType.CHOICE_TEXT: _choice,
    FieldType.ROW_CHOICE: _choice,
}


def normalize(field: TemplateField, raw: str) -> Tuple[str, float]:
    """Devuelve (valor_normalizado, factor_de_confianza 0..1)."""
    fn = NORMALIZERS.get(field.type, _text)
    return fn(field, raw)
