"""Adaptador HTTP (FastAPI). Traduce peticiones a casos de uso y DTOs."""
from __future__ import annotations

import re
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import List, Optional

import cv2
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response

from ..application.extraction import crop_relative
from ..application.services import NotFoundError, ValidationError, suggest_column, suggest_column_spec
from ..core.container import Container, get_container
from ..domain.models import Batch, FieldType
from ..infrastructure.export.exporters import EXPORTERS
from ..infrastructure.persistence.repositories import template_from_dict, template_to_dict
from .schemas import (
    BatchDTO,
    CorrectionDTO,
    HeadersDTO,
    InfoDTO,
    PageResultDTO,
    SampleDTO,
    TemplateDTO,
    WorkbookDTO,
)

router = APIRouter(prefix="/api")
_SAFE = re.compile(r"^[a-zA-Z0-9_\-]+$")


def _batch_dto(b: Batch, with_pages: bool = True) -> BatchDTO:
    d = {k: v for k, v in asdict(b).items() if k not in ("pages", "meta")}
    d["state"] = b.state.value
    if with_pages:
        d["pages"] = [
            {
                "page_index": p.page_index,
                "needs_review": p.needs_review,
                "fields": {k: {**asdict(f), "status": f.status.value} for k, f in p.fields.items()},
            }
            for p in b.pages
        ]
    return BatchDTO(**d)


async def _save_upload(c: Container, file: UploadFile) -> tuple[str, Path]:
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "Solo se aceptan archivos PDF")
    data = await file.read()
    if len(data) > c.settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, "Archivo demasiado grande")
    if not data.startswith(b"%PDF"):
        raise HTTPException(400, "El archivo no parece un PDF valido")
    file_id = uuid.uuid4().hex[:12]
    path = c.settings.uploads_dir / f"{file_id}.pdf"
    path.write_bytes(data)
    return file_id, path


def _sample_path(c: Container, sample_id: str) -> Path:
    if not _SAFE.match(sample_id):
        raise HTTPException(400, "Identificador invalido")
    p = c.settings.uploads_dir / f"{sample_id}.pdf"
    if not p.exists():
        raise HTTPException(404, "Muestra no encontrada")
    return p


# ---------------- Info ----------------
@router.get("/info", response_model=InfoDTO)
def info(c: Container = Depends(get_container)):
    return InfoDTO(ai_provider=c.refiner_name,
                   ai_mode=c.settings.ai_mode if c.vision else "text",
                   vision_disabled_reason=getattr(c.vision, "disabled_reason", "") if c.vision else "",
                   ocr_engine=c.settings.ocr_engine,
                   field_types=[t.value for t in FieldType])


# ---------------- Excel de referencia ----------------
@router.post("/workbooks", response_model=WorkbookDTO)
async def upload_workbook(file: UploadFile = File(...), c: Container = Depends(get_container)):
    data = await file.read()
    if len(data) > c.settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, "Archivo demasiado grande")
    try:
        wb_id = c.workbooks.save(file.filename or "libro.xlsx", data)
        sheets = c.workbooks.sheets(wb_id)
    except ValidationError as e:
        raise HTTPException(422, {"errors": e.errors})
    except Exception as e:  # archivo corrupto / protegido
        raise HTTPException(422, {"errors": [f"No se pudo leer el Excel: {e}"]})
    return WorkbookDTO(workbook_id=wb_id, file_name=file.filename or "", sheets=[asdict(s) for s in sheets])


@router.get("/workbooks/{workbook_id}", response_model=WorkbookDTO)
def get_workbook(workbook_id: str, rows: int = Query(15, ge=1, le=60), c: Container = Depends(get_container)):
    try:
        sheets = c.workbooks.sheets(workbook_id, rows)
    except NotFoundError as e:
        raise HTTPException(404, str(e))
    return WorkbookDTO(workbook_id=workbook_id, file_name="", sheets=[asdict(s) for s in sheets])


@router.get("/workbooks/{workbook_id}/headers", response_model=HeadersDTO)
def workbook_headers(
    workbook_id: str,
    sheet: str,
    header_row: int = Query(1, ge=1),
    start_row: Optional[int] = Query(None, ge=1),
    label: List[str] = Query(default=[]),
    c: Container = Depends(get_container),
):
    """Encabezados de la fila elegida + sugerencia de columna para cada nombre de campo."""
    try:
        headers = c.workbooks.headers(workbook_id, sheet, header_row)
        allowed = c.workbooks.allowed_values(workbook_id, sheet, headers)
        specs = {col: suggest_column_spec(hdr, allowed.get(col, [])) for col, hdr in headers.items()}
        nxt = None
        if start_row:
            nxt = c.workbooks.first_free_row(workbook_id, sheet, start_row, list(headers))
    except NotFoundError as e:
        raise HTTPException(404, str(e))
    except ValidationError as e:
        raise HTTPException(422, {"errors": e.errors})
    return HeadersDTO(headers=headers, suggestions={l: suggest_column(l, headers) for l in label},
                      allowed_values=allowed, column_specs=specs, next_free_row=nxt)


# ---------------- Plantillas ----------------
@router.get("/templates", response_model=list[TemplateDTO])
def list_templates(c: Container = Depends(get_container)):
    return [template_to_dict(t) for t in c.templates.list()]


@router.get("/templates/{template_id}", response_model=TemplateDTO)
def get_template(template_id: str, c: Container = Depends(get_container)):
    try:
        return template_to_dict(c.templates.get(template_id))
    except (NotFoundError, ValueError) as e:
        raise HTTPException(404, str(e))


@router.post("/templates", response_model=TemplateDTO)
def save_template(dto: TemplateDTO, c: Container = Depends(get_container)):
    try:
        t = c.templates.save(template_from_dict(dto.model_dump(mode="json")))
        return template_to_dict(t)
    except ValidationError as e:
        raise HTTPException(422, {"errors": e.errors})
    except NotFoundError as e:
        raise HTTPException(422, {"errors": [str(e)]})
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.delete("/templates/{template_id}")
def delete_template(template_id: str, c: Container = Depends(get_container)):
    try:
        c.templates.delete(template_id)
    except (NotFoundError, ValueError) as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


# ---------------- PDFs de muestra (para dibujar la plantilla) ----------------
@router.post("/samples", response_model=SampleDTO)
async def upload_sample(file: UploadFile = File(...), c: Container = Depends(get_container)):
    sample_id, path = await _save_upload(c, file)
    return SampleDTO(sample_id=sample_id, pages=c.renderer.page_count(str(path)))


@router.get("/samples/{sample_id}/pages/{page}.png")
def sample_page(sample_id: str, page: int, c: Container = Depends(get_container)):
    path = _sample_path(c, sample_id)
    try:
        png = c.renderer.render_png(str(path), page, c.settings.preview_dpi)
    except IndexError as e:
        raise HTTPException(404, str(e))
    return Response(png, media_type="image/png")


@router.post("/samples/{sample_id}/pages/{page}/test", response_model=PageResultDTO)
def test_sample_page(sample_id: str, page: int, dto: TemplateDTO, c: Container = Depends(get_container)):
    """Prueba la plantilla actual (incluso sin guardar) sobre la cedula de muestra."""
    from src.pdf_reader import render_single_page

    path = _sample_path(c, sample_id)
    template = template_from_dict({**dto.model_dump(mode="json"), "id": dto.id or "_preview"})
    ready = [f for f in template.fields if not f.validate()]
    template.fields = ready
    try:
        bgr = render_single_page(path, page, c.settings.dpi).bgr
    except IndexError as e:
        raise HTTPException(404, str(e))
    res = c.processor.process_page(template, page, bgr)
    return PageResultDTO(
        page_index=res.page_index,
        needs_review=res.needs_review,
        fields={k: {**asdict(f), "status": f.status.value} for k, f in res.fields.items()},
    )


# ---------------- Lotes ----------------
@router.post("/batches", response_model=BatchDTO)
async def create_batch(
    background: BackgroundTasks,
    template_id: str = Form(...),
    file: UploadFile = File(...),
    start_row: Optional[int] = Form(None),
    c: Container = Depends(get_container),
):
    _, path = await _save_upload(c, file)
    try:
        batch = c.batches.create(template_id, file.filename or "lote.pdf", str(path), start_row)
    except NotFoundError as e:
        raise HTTPException(404, str(e))
    background.add_task(c.batches.run, batch.id)
    return _batch_dto(batch)


@router.get("/batches", response_model=list[BatchDTO])
def list_batches(c: Container = Depends(get_container)):
    return [_batch_dto(b, with_pages=False) for b in c.batches.list()]


@router.get("/batches/{batch_id}", response_model=BatchDTO)
def get_batch(batch_id: str, c: Container = Depends(get_container)):
    try:
        return _batch_dto(c.batches.get(batch_id))
    except NotFoundError as e:
        raise HTTPException(404, str(e))


@router.put("/batches/{batch_id}/pages/{page}/fields/{key}", response_model=BatchDTO)
def correct_field(batch_id: str, page: int, key: str, dto: CorrectionDTO,
                  c: Container = Depends(get_container)):
    try:
        return _batch_dto(c.batches.correct_field(batch_id, page, key, dto.value))
    except NotFoundError as e:
        raise HTTPException(404, str(e))


@router.get("/batches/{batch_id}/pages/{page}/crop/{key}.png")
def field_crop(batch_id: str, page: int, key: str, c: Container = Depends(get_container)):
    """Recorte del campo para revision humana (se genera localmente, no sale del servidor)."""
    from src.pdf_reader import render_single_page

    try:
        batch = c.batches.get(batch_id)
        template = c.templates.get(batch.template_id)
    except NotFoundError as e:
        raise HTTPException(404, str(e))
    field = next((f for f in template.fields if f.key == key), None)
    if not field:
        raise HTTPException(404, "Campo no encontrado")
    rois = [field.roi] if field.roi else [o.roi for o in field.mark_options]
    x0 = min(r[0] for r in rois); y0 = min(r[1] for r in rois)
    x1 = max(r[0] + r[2] for r in rois); y1 = max(r[1] + r[3] for r in rois)
    img = render_single_page(c.batches.pdf_path(batch_id), page, c.settings.dpi).bgr
    crop = crop_relative(img, (x0, y0, x1 - x0, y1 - y0), pad=0.01)
    ok, buf = cv2.imencode(".png", crop)
    return Response(buf.tobytes(), media_type="image/png")


@router.get("/batches/{batch_id}/export.{fmt}")
def export_batch(batch_id: str, fmt: str, start_row: Optional[int] = Query(None, ge=1),
                 c: Container = Depends(get_container)):
    exporter = EXPORTERS.get(fmt)
    if not exporter:
        raise HTTPException(400, f"Formato no soportado: {fmt}")
    try:
        data = c.exports.export(batch_id, exporter, start_row)
    except NotFoundError as e:
        raise HTTPException(404, str(e))
    return Response(data, media_type=exporter.media_type,
                    headers={"Content-Disposition": f'attachment; filename="captura_{batch_id}.{fmt}"'})
