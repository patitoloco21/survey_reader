"""DTOs de la API (Pydantic). Separan el contrato HTTP del dominio."""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from ..domain.models import FieldType

ROI = Tuple[float, float, float, float]


class MarkOptionDTO(BaseModel):
    label: str
    roi: ROI


class TemplateFieldDTO(BaseModel):
    key: str
    label: str
    type: FieldType = FieldType.TEXT
    roi: Optional[ROI] = None
    excel_column: Optional[str] = Field(default=None, pattern=r"^[A-Za-z]{1,3}$")
    hint: str = ""
    options: List[str] = []
    mark_options: List[MarkOptionDTO] = []
    constant_value: str = ""
    required: bool = False


class ExcelMappingDTO(BaseModel):
    workbook_id: str
    file_name: str = ""
    sheet: str = ""
    header_row: int = Field(default=1, ge=1)
    start_row: int = Field(default=2, ge=1)
    headers: Dict[str, str] = {}


class TemplateDTO(BaseModel):
    id: str = ""
    name: str
    description: str = ""
    sample_pdf: Optional[str] = None
    excel: Optional[ExcelMappingDTO] = None
    fields: List[TemplateFieldDTO] = []


class ExtractedFieldDTO(BaseModel):
    key: str
    label: str
    value: str
    raw_text: str
    confidence: float
    status: str
    source: str
    note: str


class PageResultDTO(BaseModel):
    page_index: int
    needs_review: bool
    fields: Dict[str, ExtractedFieldDTO]


class BatchDTO(BaseModel):
    id: str
    template_id: str
    pdf_name: str
    state: str
    total_pages: int
    processed_pages: int
    error: str
    created_at: str
    pages: List[PageResultDTO] = []


class CorrectionDTO(BaseModel):
    value: str


class SampleDTO(BaseModel):
    sample_id: str
    pages: int


class InfoDTO(BaseModel):
    ai_provider: str
    ai_mode: str
    vision_disabled_reason: str = ""
    ocr_engine: str
    field_types: List[str]


class SheetDTO(BaseModel):
    name: str
    max_row: int
    max_col: int
    rows: List[List[str]]


class WorkbookDTO(BaseModel):
    workbook_id: str
    file_name: str
    sheets: List[SheetDTO]


class ColumnSuggestionDTO(BaseModel):
    type: str
    options: List[str] = []
    constant_value: str = ""


class HeadersDTO(BaseModel):
    headers: Dict[str, str]
    suggestions: Dict[str, Optional[str]] = {}
    allowed_values: Dict[str, List[str]] = {}
    column_specs: Dict[str, ColumnSuggestionDTO] = {}
    next_free_row: Optional[int] = None
