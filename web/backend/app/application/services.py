"""Casos de uso (servicios de aplicacion). Solo dependen de puertos y dominio."""
from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from ..domain.models import Batch, BatchState, ExtractionStatus, Template
from ..ports import (
    BatchRepository,
    DocumentRenderer,
    Exporter,
    SheetPreview,
    TemplateRepository,
    WorkbookInspector,
)
from .extraction import PageProcessor


class NotFoundError(Exception):
    pass


class ValidationError(Exception):
    def __init__(self, errors: List[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def slugify(text: str) -> str:
    t = unicodedata.normalize("NFD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_") or uuid.uuid4().hex[:8]


class TemplateService:
    def __init__(self, repo: TemplateRepository, workbooks: Optional["WorkbookService"] = None):
        self._repo = repo
        self._workbooks = workbooks

    def list(self) -> List[Template]:
        return self._repo.list()

    def get(self, template_id: str) -> Template:
        t = self._repo.get(template_id)
        if not t:
            raise NotFoundError(f"Plantilla '{template_id}' no existe")
        return t

    def save(self, template: Template) -> Template:
        if not template.id:
            template.id = slugify(template.name)
        if template.excel and self._workbooks:
            # los encabezados se leen del archivo real (fuente de verdad), no del navegador
            template.excel.headers = self._workbooks.headers(
                template.excel.workbook_id, template.excel.sheet, template.excel.header_row)
        errors = template.validate()
        if errors:
            raise ValidationError(errors)
        self._repo.save(template)
        return template

    def delete(self, template_id: str) -> None:
        if not self._repo.delete(template_id):
            raise NotFoundError(f"Plantilla '{template_id}' no existe")


class BatchService:
    def __init__(
        self,
        templates: TemplateRepository,
        batches: BatchRepository,
        renderer: DocumentRenderer,
        processor: PageProcessor,
        dpi: int,
    ):
        self._templates = templates
        self._batches = batches
        self._renderer = renderer
        self._processor = processor
        self._dpi = dpi

    def create(self, template_id: str, pdf_name: str, pdf_path: str, start_row: Optional[int] = None) -> Batch:
        if not self._templates.get(template_id):
            raise NotFoundError(f"Plantilla '{template_id}' no existe")
        batch = Batch(
            id=uuid.uuid4().hex[:12],
            template_id=template_id,
            pdf_name=pdf_name,
            total_pages=self._renderer.page_count(pdf_path),
            created_at=datetime.now().isoformat(timespec="seconds"),
            meta={"pdf_path": pdf_path, "start_row": start_row},
        )
        self._batches.save(batch)
        return batch

    def run(self, batch_id: str) -> None:
        """Se ejecuta en segundo plano. Guarda el progreso pagina a pagina."""
        batch = self.get(batch_id)
        template = self._templates.get(batch.template_id)
        batch.state = BatchState.PROCESSING
        self._batches.save(batch)
        try:
            for idx, page in enumerate(self._renderer.iter_pages(batch.meta["pdf_path"], self._dpi)):
                batch.pages.append(self._processor.process_page(template, idx, page))
                batch.processed_pages = idx + 1
                self._batches.save(batch)
            batch.state = BatchState.DONE
        except Exception as exc:
            batch.state, batch.error = BatchState.FAILED, str(exc)
        self._batches.save(batch)

    def get(self, batch_id: str) -> Batch:
        b = self._batches.get(batch_id)
        if not b:
            raise NotFoundError(f"Lote '{batch_id}' no existe")
        return b

    def list(self) -> List[Batch]:
        return self._batches.list()

    def correct_field(self, batch_id: str, page_index: int, key: str, value: str) -> Batch:
        batch = self.get(batch_id)
        page = next((p for p in batch.pages if p.page_index == page_index), None)
        if not page or key not in page.fields:
            raise NotFoundError("Campo no encontrado")
        f = page.fields[key]
        f.value, f.status, f.source, f.confidence = value, ExtractionStatus.CORRECTED, "manual", 1.0
        self._batches.save(batch)
        return batch

    def pdf_path(self, batch_id: str) -> str:
        return self.get(batch_id).meta["pdf_path"]


class ExportService:
    def __init__(self, templates: TemplateRepository, batches: BatchRepository,
                 workbooks: Optional["WorkbookService"] = None):
        self._templates = templates
        self._batches = batches
        self._workbooks = workbooks

    def export(self, batch_id: str, exporter: Exporter, start_row: Optional[int] = None) -> bytes:
        batch = self._batches.get(batch_id)
        if not batch:
            raise NotFoundError(f"Lote '{batch_id}' no existe")
        template = self._templates.get(batch.template_id)
        if not template:
            raise NotFoundError("La plantilla del lote ya no existe")
        options = {}
        if template.excel and self._workbooks:
            path = self._workbooks.path(template.excel.workbook_id)
            row = start_row or batch.meta.get("start_row")
            if not row:  # primera fila libre (ninguna columna con datos) desde la fila de inicio
                cols = list(template.excel.headers) or [f.excel_column.upper() for f in template.fields if f.excel_column]
                row = self._workbooks.first_free_row(template.excel.workbook_id, template.excel.sheet,
                                                     template.excel.start_row, cols)
            options = {"workbook_path": str(path), "start_row": int(row)}
        return exporter.export(template, batch, **options)


class WorkbookService:
    """Excel compartido por el usuario: se guarda, se inspecciona y sirve de destino."""

    ALLOWED = (".xlsx", ".xlsm")

    def __init__(self, inspector: WorkbookInspector, directory: Path):
        self._inspector = inspector
        self._dir = directory

    def save(self, file_name: str, data: bytes) -> str:
        ext = Path(file_name).suffix.lower()
        if ext not in self.ALLOWED:
            raise ValidationError(["Solo se aceptan archivos .xlsx o .xlsm"])
        if not data.startswith(b"PK"):
            raise ValidationError(["El archivo no parece un Excel valido"])
        wb_id = uuid.uuid4().hex[:12]
        (self._dir / f"{wb_id}{ext}").write_bytes(data)
        return wb_id

    def path(self, workbook_id: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{12}", workbook_id or ""):
            raise NotFoundError("Libro no encontrado")
        for ext in self.ALLOWED:
            p = self._dir / f"{workbook_id}{ext}"
            if p.exists():
                return p
        raise NotFoundError("Libro no encontrado")

    def sheets(self, workbook_id: str, preview_rows: int = 15) -> List[SheetPreview]:
        return self._inspector.sheets(str(self.path(workbook_id)), preview_rows)

    def headers(self, workbook_id: str, sheet: str, header_row: int) -> Dict[str, str]:
        try:
            return self._inspector.headers(str(self.path(workbook_id)), sheet, header_row)
        except KeyError:
            raise ValidationError([f"La hoja '{sheet}' no existe en el Excel"])

    def first_free_row(self, workbook_id: str, sheet: str, start_row: int, columns: List[str]) -> int:
        return self._inspector.first_free_row(str(self.path(workbook_id)), sheet, start_row, columns)

    def allowed_values(self, workbook_id: str, data_sheet: str, headers: Dict[str, str]) -> Dict[str, List[str]]:
        return self._inspector.allowed_values(str(self.path(workbook_id)), data_sheet, headers)


def suggest_column_spec(header: str, values: List[str]) -> dict:
    """Propone tipo de campo, opciones y valor fijo usando el encabezado y 'Valores Permitidos'."""
    h_low = header.lower()
    if any(k in h_low for k in ("fecha", "día", "dia")):
        return {"type": "date", "options": [], "constant_value": ""}
    non_na = [v for v in values if v.upper() not in ("N/A", "NA")]
    if len(values) == 1 and non_na:
        return {"type": "constant", "options": [], "constant_value": non_na[0]}
    if 2 <= len(values) <= 5:
        return {"type": "row_choice", "options": values, "constant_value": ""}
    if len(values) > 5:
        return {"type": "choice_text", "options": values, "constant_value": ""}
    return {"type": "text", "options": [], "constant_value": ""}


def suggest_column(label: str, headers: Dict[str, str]) -> Optional[str]:
    """Sugiere la columna cuyo encabezado se parece mas al nombre del campo."""
    from ..domain.validators import best_choice

    if not headers:
        return None
    inv = {v: k for k, v in headers.items()}
    opt, score = best_choice(label, list(inv))
    return inv[opt] if opt and score >= 0.6 else None
