"""Refinadores LLM: reciben SOLO el texto que produjo el OCR local (nunca la imagen)."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from typing import Dict, Optional

import httpx

from ...domain.models import ExtractedField, ExtractionStatus, FieldType, TemplateField
from ...ports import ImageReader, RecognizedText, TextRefiner

log = logging.getLogger("web.ai")

_SYSTEM_PROMPT = (
    "Eres un asistente que corrige texto obtenido por OCR de formularios manuscritos en "
    "espanol (Mexico). El OCR comete errores tipicos (letras confundidas, espacios, "
    "acentos). Corrige SOLO lo evidente, no inventes datos. Responde SIEMPRE un JSON: "
    '{"value": string, "confidence": number entre 0 y 1}. Si el texto es ilegible o vacio '
    'responde {"value": "", "confidence": 0}.'
)

_TYPE_RULES = {
    FieldType.TEXT: "Devuelve el texto corregido.",
    FieldType.DATE: "Es una fecha. Devuelvela en formato DD/MM/AAAA.",
    FieldType.CHOICE_TEXT: "Debes devolver EXACTAMENTE una de las opciones permitidas, la mas parecida.",
    FieldType.ROW_CHOICE: (
        "La imagen muestra una pregunta impresa con varias casillas/opciones. "
        "Identifica cual opcion fue marcada con pluma o lapiz (tachada con X o /, palomeada, "
        "encerrada en circulo o subrayada). Devuelve EXACTAMENTE una de las opciones permitidas. "
        "Si hay mas de una opcion marcada, devuelve la mas clara con confidence baja (<= 0.4). "
        "Si ninguna esta marcada, devuelve {\"value\": \"\", \"confidence\": 0.9}."
    ),
}


class PermanentAIError(RuntimeError):
    pass


class NullRefiner(TextRefiner):
    """Null Object: IA desactivada."""

    name = "none"

    def refine(self, field: TemplateField, ocr: RecognizedText) -> Optional[ExtractedField]:
        return None


class OpenAICompatibleRefiner(TextRefiner):
    """Adapter para cualquier API compatible con OpenAI Chat Completions (DeepSeek, OpenAI...)."""

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        name: str = "openai-compatible",
        timeout: float = 30.0,
        max_retries: int = 2,
    ):
        self.name = name
        self._model = model
        self._max_retries = max_retries
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
        )
        self._cache: Dict[str, ExtractedField] = {}

    def _build_user_prompt(self, field: TemplateField, ocr: RecognizedText) -> str:
        parts = [
            f"Campo: {field.label}",
            f"Instruccion: {_TYPE_RULES.get(field.type, '')}",
        ]
        if field.hint:
            parts.append(f"Pista: {field.hint}")
        if field.options:
            parts.append("Opciones permitidas: " + json.dumps(field.options, ensure_ascii=False))
        parts.append(f"Texto OCR: {ocr.text!r}")
        return "\n".join(parts)

    def _call(self, prompt, model: Optional[str] = None) -> dict:
        payload = {
            "model": model or self._model,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0,
        }
        last_exc: Optional[Exception] = None
        for attempt in range(self._max_retries + 1):  # reintentos con backoff
            try:
                r = self._client.post("/chat/completions", json=payload)
                if r.status_code in (400, 401, 403, 404, 422):
                    # error de configuracion (modelo sin vision, clave invalida): no reintentar
                    raise PermanentAIError(f"{r.status_code}: {r.text[:300]}")
                r.raise_for_status()
                content = r.json()["choices"][0]["message"]["content"]
                return json.loads(content)
            except (httpx.HTTPError, KeyError, ValueError) as exc:
                last_exc = exc
                time.sleep(0.8 * (2 ** attempt))
        raise RuntimeError(f"Fallo la llamada a {self.name}: {last_exc}")

    def refine(self, field: TemplateField, ocr: RecognizedText) -> Optional[ExtractedField]:
        if not ocr.text.strip():
            return None
        prompt = self._build_user_prompt(field, ocr)
        key = hashlib.sha256(prompt.encode()).hexdigest()
        if key in self._cache:  # cache: no pagar dos veces por el mismo texto
            return self._cache[key]
        try:
            data = self._call(prompt)
        except RuntimeError as exc:
            log.warning("%s", exc)
            return None
        value = str(data.get("value", "")).strip()
        conf = float(data.get("confidence", 0.0) or 0.0)
        result = ExtractedField(
            key=field.key,
            label=field.label,
            value=value,
            raw_text=ocr.text,
            confidence=max(0.0, min(1.0, conf)),
            status=ExtractionStatus.OK if value else ExtractionStatus.EMPTY,
            source=f"ocr+{self.name}",
        )
        self._cache[key] = result
        return result


class OpenAICompatibleVisionReader(ImageReader):
    """Envia el RECORTE del campo (PNG base64) a un modelo con vision compatible con OpenAI.

    Circuit breaker: si el proveedor rechaza imagenes (modelo sin vision, clave invalida),
    se desactiva para el resto de la sesion y la cadena sigue con OCR local + texto.
    """

    def __init__(self, text_client: OpenAICompatibleRefiner, model: str, name: str):
        self.name = name
        self._client = text_client
        self._model = model
        self._disabled_reason = ""
        self._cache: Dict[str, ExtractedField] = {}

    @property
    def disabled_reason(self) -> str:
        return self._disabled_reason

    def read(self, field: TemplateField, crop_png: bytes) -> Optional[ExtractedField]:
        if self._disabled_reason or not crop_png:
            return None
        key = hashlib.sha256(crop_png + field.key.encode() + field.type.value.encode()).hexdigest()
        if key in self._cache:
            return self._cache[key]
        intro = (
            f"Observa la pregunta y sus casillas en la imagen. Campo: {field.label}."
            if field.type == FieldType.ROW_CHOICE
            else f"Lee el texto manuscrito de la imagen. Campo: {field.label}."
        )
        text = "\n".join(filter(None, [
            intro,
            _TYPE_RULES.get(field.type, ""),
            f"Pista: {field.hint}" if field.hint else "",
            "Opciones permitidas: " + json.dumps(field.options, ensure_ascii=False) if field.options else "",
        ]))
        content = [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(crop_png).decode()}},
        ]
        try:
            data = self._client._call(content, model=self._model)
        except PermanentAIError as exc:
            self._disabled_reason = str(exc)
            log.error("Vision desactivada (%s): %s", self.name, exc)
            return None
        except RuntimeError as exc:
            log.warning("%s", exc)
            return None
        value = str(data.get("value", "")).strip()
        result = ExtractedField(
            key=field.key, label=field.label, value=value, raw_text="",
            confidence=max(0.0, min(1.0, float(data.get("confidence", 0.0) or 0.0))),
            status=ExtractionStatus.OK if value else ExtractionStatus.EMPTY,
            source=f"vision:{self.name}",
        )
        self._cache[key] = result
        return result
