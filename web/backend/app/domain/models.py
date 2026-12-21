"""Entidades de dominio puras (sin dependencias de frameworks ni infraestructura)."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

# ROI relativa a la pagina: (x, y, ancho, alto) en fracciones 0..1, origen arriba-izquierda.
RelativeROI = Tuple[float, float, float, float]


class FieldType(str, Enum):
    TEXT = "text"            # texto manuscrito libre (nombre, comentarios...)
    DATE = "date"            # fecha manuscrita -> normalizada a DD/MM/AAAA
    CHOICE_TEXT = "choice_text"  # texto manuscrito que debe mapearse a una lista cerrada
    ROW_CHOICE = "row_choice"    # un solo rectangulo sobre la fila de opciones impresas (IA vision)
    CONSTANT = "constant"    # valor fijo para todo el lote (no requiere ROI)
    CHECKBOX = "checkbox"    # casilla marcada / no marcada (OMR local)
    MARK_CHOICE = "mark_choice"  # opcion unica entre varias casillas (OMR local)

    @property
    def is_handwriting(self) -> bool:
        return self in (FieldType.TEXT, FieldType.DATE, FieldType.CHOICE_TEXT)


class ExtractionStatus(str, Enum):
    OK = "ok"
    LOW_CONFIDENCE = "low_confidence"
    EMPTY = "empty"
    ERROR = "error"
    CORRECTED = "corrected"  # corregido manualmente por una persona


@dataclass
class MarkOption:
    label: str
    roi: RelativeROI


@dataclass
class TemplateField:
    key: str
    label: str
    type: FieldType
    roi: Optional[RelativeROI] = None
    excel_column: Optional[str] = None
    hint: str = ""
    options: List[str] = field(default_factory=list)           # para CHOICE_TEXT / ROW_CHOICE
    mark_options: List[MarkOption] = field(default_factory=list)  # para MARK_CHOICE
    constant_value: str = ""                                  # para CONSTANT
    required: bool = False

    def validate(self) -> List[str]:
        errors: List[str] = []
        if not self.key.strip():
            errors.append("El campo necesita una clave")
        if self.type == FieldType.CONSTANT:
            return errors
        if self.type == FieldType.MARK_CHOICE:
            if len(self.mark_options) < 2:
                errors.append(f"'{self.label}': agrega al menos 2 opciones marcables")
        elif self.roi is None:
            errors.append(f"'{self.label}': falta dibujar la zona (ROI)")
        if self.type in (FieldType.CHOICE_TEXT, FieldType.ROW_CHOICE) and not self.options:
            errors.append(f"'{self.label}': define la lista de valores permitidos")
        for roi in [self.roi] + [o.roi for o in self.mark_options]:
            if roi is not None and not all(0.0 <= v <= 1.0 for v in roi):
                errors.append(f"'{self.label}': ROI fuera de rango 0..1")
        return errors


@dataclass
class ExcelMapping:
    """Libro de Excel de referencia: de aqui salen columnas y la fila donde se empieza a capturar."""

    workbook_id: str
    file_name: str = ""
    sheet: str = ""
    header_row: int = 1
    start_row: int = 2
    headers: Dict[str, str] = field(default_factory=dict)  # letra -> encabezado

    def validate(self) -> List[str]:
        errors = []
        if self.header_row < 1 or self.start_row < 1:
            errors.append("Las filas de Excel empiezan en 1")
        if self.start_row <= self.header_row:
            errors.append("La fila de inicio de captura debe estar debajo de los encabezados")
        return errors


@dataclass
class Template:
    id: str
    name: str
    fields: List[TemplateField] = field(default_factory=list)
    description: str = ""
    sample_pdf: Optional[str] = None  # nombre del PDF de muestra usado para calibrar
    excel: Optional[ExcelMapping] = None

    def validate(self) -> List[str]:
        errors: List[str] = []
        if not self.name.strip():
            errors.append("La plantilla necesita un nombre")
        if self.excel:
            errors.extend(self.excel.validate())
            for f in self.fields:
                if f.excel_column and self.excel.headers and f.excel_column.upper() not in self.excel.headers:
                    errors.append(f"'{f.label}': la columna {f.excel_column} no existe en la hoja")
        keys = [f.key for f in self.fields]
        if len(keys) != len(set(keys)):
            errors.append("Hay claves de campo repetidas")
        for f in self.fields:
            errors.extend(f.validate())
        return errors


@dataclass
class ExtractedField:
    key: str
    label: str
    value: str
    raw_text: str = ""
    confidence: float = 0.0
    status: ExtractionStatus = ExtractionStatus.EMPTY
    source: str = ""  # ocr | ocr+ai | omr | manual
    note: str = ""


@dataclass
class PageResult:
    page_index: int
    fields: Dict[str, ExtractedField] = field(default_factory=dict)

    @property
    def needs_review(self) -> bool:
        return any(
            f.status in (ExtractionStatus.LOW_CONFIDENCE, ExtractionStatus.ERROR)
            for f in self.fields.values()
        )


class BatchState(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"


@dataclass
class Batch:
    id: str
    template_id: str
    pdf_name: str
    state: BatchState = BatchState.PENDING
    total_pages: int = 0
    processed_pages: int = 0
    pages: List[PageResult] = field(default_factory=list)
    error: str = ""
    created_at: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)
