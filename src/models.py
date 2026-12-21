"""Modelos de dominio V1 para procesamiento por cedula, confianza y revision humana."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


REVIEW_NOTIFICATION = "¡Échale un ojo a esta respuesta!"

COMMENT_CATEGORIES: List[Tuple[str, str]] = [
    ("AG", "Todo bien"),
    ("AH", "Orientación"),
    ("AI", "Sugerencia"),
    ("AJ", "Queja"),
    ("AK", "Equipo y material"),
    ("AL", "Felicitación"),
    ("AM", "Infraestructura"),
    ("AN", "Personal"),
]


class FieldStatus(str, Enum):
    """Estados obligatorios de evaluacion por campo."""

    RECOGNIZED = "RECOGNIZED"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    ILLEGIBLE = "ILLEGIBLE"
    UNANSWERED = "UNANSWERED"
    MULTIPLE_MARKS = "MULTIPLE_MARKS"
    PROCESSING_ERROR = "PROCESSING_ERROR"
    MANUALLY_CORRECTED = "MANUALLY_CORRECTED"


class FieldType(str, Enum):
    """Tipo de origen de cada campo mapeado a columna Excel."""

    AUTO_FOLIO = "auto_folio"
    CONSTANT = "constant"
    OMR = "omr"
    OCR = "ocr"
    CONFIGURABLE = "configurable"
    MANUAL_CATEGORY = "manual_category"


class CedulaStatus(str, Enum):
    """Clasificacion obligatoria de cada cedula (1 pagina = 1 cedula)."""

    CONFIDENT = "CONFIABLE"
    PENDING_REVIEW = "PENDIENTE_REVISION"
    PROCESSING_ERROR = "ERROR_PROCESAMIENTO"


class ExcelSaveStatus(str, Enum):
    """Estado de persistencia definitiva en el archivo Excel."""

    NOT_SAVED = "NO_GUARDADO"
    AUTO_SAVED = "GUARDADO_AUTOMATICO"
    CONFIRMED_SAVED = "GUARDADO_CONFIRMADO"
    SAVE_ERROR = "ERROR_GUARDADO"


@dataclass
class FieldResult:
    """Resultado granular de reconocimiento y confianza para un campo individual."""

    field_id: str
    column: str
    label: str
    recognition_type: str  # OMR | OCR | AUTO | CONSTANT | CONFIGURABLE | MANUAL
    value: str = ""
    raw_value: str = ""
    confidence: float = 0.0
    status: FieldStatus = FieldStatus.UNANSWERED
    reason: str = ""
    required: bool = True
    roi_pt: Optional[Tuple[float, float, float, float]] = None
    details: Dict[str, Any] = field(default_factory=dict)

    @property
    def needs_review(self) -> bool:
        if self.status == FieldStatus.MANUALLY_CORRECTED:
            return False
        if self.status in (
            FieldStatus.LOW_CONFIDENCE,
            FieldStatus.ILLEGIBLE,
            FieldStatus.MULTIPLE_MARKS,
            FieldStatus.PROCESSING_ERROR,
        ):
            return True
        if self.status == FieldStatus.UNANSWERED and self.required:
            return True
        return False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "field_id": self.field_id,
            "column": self.column,
            "label": self.label,
            "recognition_type": self.recognition_type,
            "value": self.value,
            "raw_value": self.raw_value,
            "confidence": round(float(self.confidence), 4),
            "status": self.status.value,
            "reason": self.reason,
            "required": bool(self.required),
            "roi_pt": list(self.roi_pt) if self.roi_pt else None,
            "details": self.details,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FieldResult":
        roi = data.get("roi_pt")
        return cls(
            field_id=str(data["field_id"]),
            column=str(data["column"]),
            label=str(data["label"]),
            recognition_type=str(data["recognition_type"]),
            value=str(data.get("value", "")),
            raw_value=str(data.get("raw_value", "")),
            confidence=float(data.get("confidence", 0.0)),
            status=FieldStatus(data["status"]),
            reason=str(data.get("reason", "")),
            required=bool(data.get("required", True)),
            roi_pt=tuple(float(v) for v in roi) if roi else None,
            details=dict(data.get("details") or {}),
        )


@dataclass
class CedulaResult:
    """Unidad independiente de procesamiento: exactamente 1 pagina del PDF."""

    batch_id: str
    page_index: int  # 0-based
    page_number: int  # 1-based original PDF page
    pdf_path: str
    page_hash: str
    journey_id: str
    folio: Optional[str] = None
    status: CedulaStatus = CedulaStatus.PENDING_REVIEW
    excel_save_status: ExcelSaveStatus = ExcelSaveStatus.NOT_SAVED
    excel_row: Optional[int] = None
    fields: Dict[str, FieldResult] = field(default_factory=dict)
    manual_categories: Dict[str, bool] = field(default_factory=dict)
    categories_reviewed: bool = False
    error_message: Optional[str] = None
    processed_at: str = field(
        default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    )
    timings_ms: Dict[str, float] = field(default_factory=dict)

    def dubious_fields(self) -> List[FieldResult]:
        """Devuelve unicamente los campos que requieren revision humana."""
        return [f for f in self.fields.values() if f.needs_review]

    def has_comment_text(self, comment_column: str = "AD") -> bool:
        """Indica si existe texto de comentario reconocido o editado."""
        for f in self.fields.values():
            if f.column.upper() == comment_column.upper():
                return bool(f.value.strip())
        return False

    def needs_comment_classification(
        self, comment_column: str = "AD", require_when_present: bool = True
    ) -> bool:
        if not require_when_present:
            return False
        if not self.has_comment_text(comment_column):
            return False
        return not self.categories_reviewed

    def evaluate_status(
        self,
        comment_column: str = "AD",
        require_comment_classification: bool = False,
    ) -> CedulaStatus:
        """Recalcula el estado global de la cedula sin mezclar errores con dudas."""
        if self.error_message:
            self.status = CedulaStatus.PROCESSING_ERROR
            return self.status
        if any(f.status == FieldStatus.PROCESSING_ERROR for f in self.fields.values()):
            self.status = CedulaStatus.PROCESSING_ERROR
            return self.status
        if self.dubious_fields():
            self.status = CedulaStatus.PENDING_REVIEW
            return self.status
        if self.needs_comment_classification(
            comment_column, require_comment_classification
        ):
            self.status = CedulaStatus.PENDING_REVIEW
            return self.status
        self.status = CedulaStatus.CONFIDENT
        return self.status

    @property
    def is_saved_to_excel(self) -> bool:
        return self.excel_save_status in (
            ExcelSaveStatus.AUTO_SAVED,
            ExcelSaveStatus.CONFIRMED_SAVED,
        )

    def notifications(self) -> List[Dict[str, str]]:
        """Genera notificaciones amigables por cada campo dudoso."""
        notes: List[Dict[str, str]] = []
        for f in self.dubious_fields():
            notes.append(
                {
                    "title": REVIEW_NOTIFICATION,
                    "page": f"{self.page_number:02d}",
                    "field": f.label,
                    "column": f.column,
                    "status": f.status.value,
                    "reason": f.reason or f.status.value.lower(),
                }
            )
        return notes

    def apply_manual_correction(self, field_id: str, new_value: str) -> FieldResult:
        """Aplica correccion manual conservando el valor original reconocido."""
        if field_id not in self.fields:
            raise KeyError(f"Campo '{field_id}' no existe en la cedula pagina {self.page_number}")
        fr = self.fields[field_id]
        fr.value = str(new_value).strip()
        fr.status = FieldStatus.MANUALLY_CORRECTED
        fr.confidence = 1.0
        fr.reason = "corregido manualmente"
        return fr


@dataclass
class BatchSummary:
    """Resumen del estado de un lote procesado."""

    batch_id: str
    journey_id: str
    journey_name: str
    excel_path: str
    pdf_path: str
    total_pages: int = 0
    processed_pages: int = 0
    auto_saved: int = 0
    confirmed_saved: int = 0
    pending_review: int = 0
    errors: int = 0
    skipped_duplicates: int = 0
    duplicate_warnings: List[str] = field(default_factory=list)
    confirmed: bool = False
    metrics: Dict[str, Any] = field(default_factory=dict)
