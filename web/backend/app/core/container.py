"""Composition Root: unico lugar donde se conectan puertos con implementaciones (DI)."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Optional, Tuple

from ..application.extraction import (
    CheckboxExtractor,
    ConstantExtractor,
    HandwritingExtractor,
    MarkChoiceExtractor,
    PageProcessor,
    RowChoiceExtractor,
)
from ..application.services import BatchService, ExportService, TemplateService, WorkbookService
from ..domain.models import FieldType
from ..infrastructure.ai.refiners import (
    NullRefiner,
    OpenAICompatibleRefiner,
    OpenAICompatibleVisionReader,
)
from ..infrastructure.export.workbook import OpenpyxlInspector
from ..infrastructure.persistence.repositories import JsonTemplateRepository, SqliteBatchRepository
from ..ports import ImageReader, TextRecognizer, TextRefiner
from .settings import Settings


def build_ai(s: Settings) -> Tuple[TextRefiner, Optional[ImageReader]]:
    """Factory del proveedor de IA: devuelve (refinador de texto, lector de recortes o None)."""
    provider = s.ai_provider.strip().lower()
    cfg = {
        "deepseek": (s.deepseek_api_key, s.deepseek_base_url, s.deepseek_model, s.deepseek_vision_model),
        "openai": (s.openai_api_key, s.openai_base_url, s.openai_model, s.openai_vision_model),
    }.get(provider)
    if not cfg or not cfg[0]:
        return NullRefiner(), None
    key, url, model, vision_model = cfg
    text = OpenAICompatibleRefiner(key, url, model, provider)
    vision = OpenAICompatibleVisionReader(text, vision_model, provider) if s.ai_mode == "vision" else None
    return text, vision


def build_recognizer(s: Settings) -> TextRecognizer:
    from ..infrastructure.vision.adapters import LocalOCRRecognizer, NullRecognizer

    if s.ocr_engine == "null":
        return NullRecognizer()
    return LocalOCRRecognizer(s.ocr_engine, s.ocr_lang, s.ocr_threads)


@dataclass
class Container:
    settings: Settings
    templates: TemplateService
    batches: BatchService
    exports: ExportService
    workbooks: WorkbookService
    processor: PageProcessor
    renderer: object
    refiner_name: str
    vision: Optional[ImageReader]


@lru_cache
def get_container() -> Container:
    from ..infrastructure.vision.adapters import InkMarkDetector, PyMuPDFRenderer

    s = Settings()
    for d in (s.templates_dir, s.uploads_dir, s.workbooks_dir):
        d.mkdir(parents=True, exist_ok=True)
    template_repo = JsonTemplateRepository(s.templates_dir)
    batch_repo = SqliteBatchRepository(s.db_path)
    renderer = PyMuPDFRenderer()
    refiner, vision = build_ai(s)
    detector = InkMarkDetector()
    workbooks = WorkbookService(OpenpyxlInspector(), s.workbooks_dir)
    handwriting = HandwritingExtractor(build_recognizer(s), refiner, s.min_confidence, vision)
    processor = PageProcessor({
        FieldType.TEXT: handwriting,
        FieldType.DATE: handwriting,
        FieldType.CHOICE_TEXT: handwriting,
        FieldType.ROW_CHOICE: RowChoiceExtractor(s.min_confidence, vision),
        FieldType.CONSTANT: ConstantExtractor(),
        FieldType.CHECKBOX: CheckboxExtractor(detector, s.mark_threshold),
        FieldType.MARK_CHOICE: MarkChoiceExtractor(detector, s.mark_threshold),
    })
    return Container(
        settings=s,
        templates=TemplateService(template_repo, workbooks),
        batches=BatchService(template_repo, batch_repo, renderer, processor, s.dpi),
        exports=ExportService(template_repo, batch_repo, workbooks),
        workbooks=workbooks,
        processor=processor,
        renderer=renderer,
        refiner_name=refiner.name,
        vision=vision,
    )
