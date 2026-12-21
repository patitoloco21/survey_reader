"""Pruebas de la capa web (dominio, pipeline con dobles de prueba y API end-to-end)."""
from __future__ import annotations

import fitz
import numpy as np
import pytest

from web.backend.app.application.extraction import (
    CheckboxExtractor,
    HandwritingExtractor,
    MarkChoiceExtractor,
    PageProcessor,
)
from web.backend.app.domain.models import (
    ExtractedField,
    ExtractionStatus,
    FieldType,
    MarkOption,
    Template,
    TemplateField,
)
from web.backend.app.domain.validators import best_choice, normalize_date
from web.backend.app.ports import MarkDetector, RecognizedText, TextRecognizer, TextRefiner


# ---------------- Dobles de prueba ----------------
class FakeOCR(TextRecognizer):
    def __init__(self, text, conf=0.9):
        self.text, self.conf = text, conf

    def recognize(self, crop_bgr, hint="text"):
        return RecognizedText(self.text, self.conf, 0.05)


class FakeRefiner(TextRefiner):
    name = "fake"

    def __init__(self, value=None):
        self.value = value
        self.calls = 0

    def refine(self, field, ocr):
        self.calls += 1
        if self.value is None:
            return None
        return ExtractedField(field.key, field.label, self.value, ocr.text, 0.95, ExtractionStatus.OK, "ocr+fake")


class DarkMeanDetector(MarkDetector):
    def fill_ratio(self, crop):
        return float((crop < 128).mean()) if crop.size else 0.0


PAGE = np.full((1000, 800, 3), 255, np.uint8)


# ---------------- Dominio ----------------
@pytest.mark.parametrize("raw,expected", [
    ("14/12/2026", "14/12/2026"),
    ("3-1-26", "03/01/2026"),
    ("5 de Diciembre del 2026", "05/12/2026"),
    ("basura", None),
    ("31/02/2026", None),
])
def test_normalize_date(raw, expected):
    assert normalize_date(raw) == expected


def test_best_choice_fuzzy():
    opt, score = best_choice("Vacunacion antirabica", ["Esterilización", "Vacunación antirrábica", "Consulta"])
    assert opt == "Vacunación antirrábica" and score > 0.8


def test_template_validation_detects_missing_roi_and_duplicates():
    t = Template("x", "X", [TemplateField("a", "A", FieldType.TEXT), TemplateField("a", "A2", FieldType.TEXT, (0, 0, .1, .1))])
    errors = t.validate()
    assert any("repetidas" in e for e in errors) and any("ROI" in e for e in errors)


# ---------------- Pipeline ----------------
def test_handwriting_uses_refiner_and_normalizes_choice():
    f = TemplateField("serv", "Servicio", FieldType.CHOICE_TEXT, (0.1, 0.1, 0.3, 0.05), options=["Consulta", "Vacunación"])
    r = HandwritingExtractor(FakeOCR("vacunasion"), FakeRefiner("Vacunacion"), 0.6).extract(f, PAGE)
    assert r.value == "Vacunación" and r.source == "ocr+fake" and r.status == ExtractionStatus.OK


def test_handwriting_falls_back_to_ocr_when_ai_unavailable():
    f = TemplateField("fecha", "Fecha", FieldType.DATE, (0.1, 0.1, 0.3, 0.05))
    r = HandwritingExtractor(FakeOCR("14/12/26", 0.8), FakeRefiner(None), 0.6).extract(f, PAGE)
    assert r.value == "14/12/2026" and r.source == "ocr"


def test_empty_ocr_skips_ai_call():
    refiner = FakeRefiner("x")
    f = TemplateField("n", "Nombre", FieldType.TEXT, (0.1, 0.1, 0.3, 0.05))
    r = HandwritingExtractor(FakeOCR(""), refiner, 0.6).extract(f, PAGE)
    assert r.status == ExtractionStatus.EMPTY and refiner.calls == 0


def test_mark_choice_and_checkbox():
    page = PAGE.copy()
    page[100:120, 400:440] = 0  # marca en la segunda opcion
    det = DarkMeanDetector()
    mc = TemplateField("p1", "P1", FieldType.MARK_CHOICE, mark_options=[
        MarkOption("Si", (0.25, 0.1, 0.05, 0.02)), MarkOption("No", (0.5, 0.1, 0.05, 0.02))])
    assert MarkChoiceExtractor(det, 0.2).extract(mc, page).value == "No"
    cb = TemplateField("c", "C", FieldType.CHECKBOX, (0.5, 0.1, 0.05, 0.02))
    assert CheckboxExtractor(det, 0.2).extract(cb, page).value == "SI"


def test_page_processor_marks_required_empty_for_review():
    f = TemplateField("n", "Nombre", FieldType.TEXT, (0.1, 0.1, 0.3, 0.05), required=True)
    proc = PageProcessor({FieldType.TEXT: HandwritingExtractor(FakeOCR(""), FakeRefiner(), 0.6)})
    res = proc.process_page(Template("t", "T", [f]), 0, PAGE)
    assert res.needs_review


# ---------------- API end-to-end ----------------
@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("SR_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SR_OCR_ENGINE", "null")
    monkeypatch.setenv("SR_AI_PROVIDER", "none")
    from web.backend.app.core import container

    container.get_container.cache_clear()
    from web.backend.app.main import app

    yield TestClient(app)
    container.get_container.cache_clear()


def _pdf_bytes(pages=2):
    doc = fitz.open()
    for _ in range(pages):
        p = doc.new_page()
        p.draw_rect(fitz.Rect(300, 80, 330, 95), color=(0, 0, 0), fill=(0, 0, 0))
    return doc.tobytes()


def test_full_flow(client):
    sample = client.post("/api/samples", files={"file": ("m.pdf", _pdf_bytes(1), "application/pdf")}).json()
    assert sample["pages"] == 1
    assert client.get(f"/api/samples/{sample['sample_id']}/pages/0.png").status_code == 200

    tpl = {
        "name": "Jornada Prueba", "sample_pdf": sample["sample_id"],
        "fields": [
            {"key": "nombre", "label": "Nombre", "type": "text", "roi": [0.1, 0.8, 0.4, 0.05], "excel_column": "AE"},
            {"key": "marca", "label": "Marca", "type": "checkbox", "roi": [0.49, 0.1, 0.06, 0.02]},
        ],
    }
    saved = client.post("/api/templates", json=tpl).json()
    assert saved["id"] == "jornada_prueba"

    bad = client.post("/api/templates", json={"name": "Mal", "fields": [{"key": "a", "label": "A", "type": "text"}]})
    assert bad.status_code == 422

    b = client.post("/api/batches", data={"template_id": saved["id"]},
                    files={"file": ("lote.pdf", _pdf_bytes(2), "application/pdf")}).json()
    batch = client.get(f"/api/batches/{b['id']}").json()  # TestClient ejecuta la tarea en segundo plano
    assert batch["state"] == "done" and len(batch["pages"]) == 2
    assert batch["pages"][0]["fields"]["marca"]["value"] == "SI"

    upd = client.put(f"/api/batches/{b['id']}/pages/0/fields/nombre", json={"value": "Juan Pérez"}).json()
    assert upd["pages"][0]["fields"]["nombre"]["status"] == "corrected"

    assert client.get(f"/api/batches/{b['id']}/pages/0/crop/nombre.png").status_code == 200
    x = client.get(f"/api/batches/{b['id']}/export.xlsx")
    assert x.status_code == 200 and x.content[:2] == b"PK"


# ---------------- Vision (recortes) ----------------
class FakeVision:
    name = "fakevision"

    def __init__(self, value=None):
        self.value, self.calls = value, 0

    def read(self, field, crop_png):
        self.calls += 1
        assert crop_png.startswith(b"\x89PNG")  # se envia el recorte real
        if self.value is None:
            return None
        return ExtractedField(field.key, field.label, self.value, "", 0.9, ExtractionStatus.OK, "vision:fake")


def test_vision_reads_crop_and_normalizes_date():
    f = TemplateField("fecha", "Fecha", FieldType.DATE, (0.1, 0.1, 0.3, 0.05))
    v = FakeVision("5 de dic 2026")
    r = HandwritingExtractor(FakeOCR("5 dc 2O26"), FakeRefiner("x"), 0.6, v).extract(f, PAGE)
    assert r.value == "05/12/2026" and r.source == "vision:fake" and r.raw_text == "5 dc 2O26"


def test_vision_failure_falls_back_to_text_chain():
    f = TemplateField("n", "Nombre", FieldType.TEXT, (0.1, 0.1, 0.3, 0.05))
    r = HandwritingExtractor(FakeOCR("Juan"), FakeRefiner("Juan P."), 0.6, FakeVision(None)).extract(f, PAGE)
    assert r.value == "Juan P." and r.source == "ocr+fake"


def test_blank_crop_does_not_call_vision():
    class Blank(TextRecognizer):
        def recognize(self, crop, hint="text"):
            return RecognizedText("", 0.0, 0.0)

    v = FakeVision("x")
    f = TemplateField("n", "Nombre", FieldType.TEXT, (0.1, 0.1, 0.3, 0.05))
    r = HandwritingExtractor(Blank(), FakeRefiner(), 0.6, v).extract(f, PAGE)
    assert r.status == ExtractionStatus.EMPTY and v.calls == 0


def test_vision_circuit_breaker_on_rejected_model(monkeypatch):
    from web.backend.app.infrastructure.ai import refiners as R

    text = R.OpenAICompatibleRefiner("k", "http://x", "m", "deepseek", max_retries=0)

    def boom(*a, **k):
        raise R.PermanentAIError("400: model does not support images")

    monkeypatch.setattr(text, "_call", boom)
    v = R.OpenAICompatibleVisionReader(text, "vm", "deepseek")
    f = TemplateField("n", "Nombre", FieldType.TEXT, (0, 0, .1, .1))
    assert v.read(f, b"\x89PNGxx") is None and "400" in v.disabled_reason
    assert v.read(f, b"\x89PNGyy") is None  # ya no vuelve a llamar


# ---------------- Excel compartido ----------------
def _xlsx_bytes():
    import io
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Captura Jornada"
    ws["A1"] = "REGISTRO DE JORNADAS"
    ws["A2"], ws["E2"], ws["G2"], ws["AE2"] = "Folio", "Fecha", "Servicio Recibido", "Nombre del Contralor Ciudadano"
    ws["A4"], ws["E4"] = "01", "01/12/2026"  # una fila ya capturada
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_excel_mapping_flow(client):
    import io
    from openpyxl import load_workbook

    wb = client.post("/api/workbooks", files={"file": ("captura.xlsx", _xlsx_bytes(), "application/octet-stream")}).json()
    assert wb["sheets"][0]["name"] == "Captura Jornada"

    h = client.get(f"/api/workbooks/{wb['workbook_id']}/headers",
                   params={"sheet": "Captura Jornada", "header_row": 2, "start_row": 3,
                           "label": ["Nombre de contralor ciudadano", "Fecha"]}).json()
    assert h["headers"]["AE"] == "Nombre del Contralor Ciudadano"
    assert h["suggestions"]["Nombre de contralor ciudadano"] == "AE" and h["suggestions"]["Fecha"] == "E"
    assert h["next_free_row"] == 5

    excel = {"workbook_id": wb["workbook_id"], "file_name": "captura.xlsx", "sheet": "Captura Jornada",
             "header_row": 2, "start_row": 3}
    bad = client.post("/api/templates", json={"name": "T", "excel": {**excel, "start_row": 2}, "fields": []})
    assert bad.status_code == 422
    bad_col = client.post("/api/templates", json={"name": "T", "excel": excel, "fields": [
        {"key": "m", "label": "M", "type": "checkbox", "roi": [0.49, 0.1, 0.06, 0.02], "excel_column": "ZZ"}]})
    assert bad_col.status_code == 422

    tpl = client.post("/api/templates", json={"name": "Con Excel", "excel": excel, "fields": [
        {"key": "marca", "label": "Marca", "type": "checkbox", "roi": [0.49, 0.1, 0.06, 0.02], "excel_column": "G"}]}).json()
    assert tpl["excel"]["headers"]["G"] == "Servicio Recibido"

    # automatico -> primera fila libre (5)
    b = client.post("/api/batches", data={"template_id": tpl["id"]},
                    files={"file": ("l.pdf", _pdf_bytes(2), "application/pdf")}).json()
    out = load_workbook(io.BytesIO(client.get(f"/api/batches/{b['id']}/export.xlsx").content))
    ws = out["Captura Jornada"]
    assert ws["G5"].value == "SI" and ws["G6"].value == "SI" and ws["A4"].value == "01"

    # fila elegida por el usuario al procesar
    b2 = client.post("/api/batches", data={"template_id": tpl["id"], "start_row": 10},
                     files={"file": ("l.pdf", _pdf_bytes(1), "application/pdf")}).json()
    ws2 = load_workbook(io.BytesIO(client.get(f"/api/batches/{b2['id']}/export.xlsx").content))["Captura Jornada"]
    assert ws2["G10"].value == "SI" and ws2["G5"].value is None


# ---------------- Constant, RowChoice, Valores Permitidos y Test en vivo ----------------
def test_constant_extractor():
    from web.backend.app.application.extraction import ConstantExtractor

    f = TemplateField("tipo", "Tipo", FieldType.CONSTANT, constant_value="Jornada de Salud")
    assert not f.validate()
    r = ConstantExtractor().extract(f, PAGE)
    assert r.value == "Jornada de Salud" and r.source == "constant" and r.status == ExtractionStatus.OK


def test_row_choice_extractor_with_and_without_vision():
    from web.backend.app.application.extraction import RowChoiceExtractor

    f = TemplateField("trato", "Trato", FieldType.ROW_CHOICE, (0.1, 0.2, 0.8, 0.05),
                      options=["BUENO", "REGULAR", "MALO"])
    # Sin vision -> aviso claro para revision
    r_no = RowChoiceExtractor(0.6, None).extract(f, PAGE)
    assert r_no.status == ExtractionStatus.LOW_CONFIDENCE and "vision" in r_no.note.lower()
    # Con vision -> normaliza contra opciones permitidas
    r_ok = RowChoiceExtractor(0.6, FakeVision("bueno")).extract(f, PAGE)
    assert r_ok.value == "BUENO" and r_ok.status == ExtractionStatus.OK
    # Sin marca -> EMPTY
    r_empty = RowChoiceExtractor(0.6, FakeVision("")).extract(f, PAGE)
    assert r_empty.status == ExtractionStatus.EMPTY


def test_row_choice_requires_options():
    f = TemplateField("trato", "Trato", FieldType.ROW_CHOICE, (0.1, 0.2, 0.8, 0.05))
    assert any("valores permitidos" in e for e in f.validate())


def test_allowed_values_and_sample_test_endpoint(client):
    import io
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Captura Jornada"
    ws["A1"] = "Tipo de Jornada"
    ws["B1"] = "Fecha"
    ws["C1"] = "2.-¿El servicio recibido atendió sus necesidades?"
    ws["D1"] = "Trato"
    cat = wb.create_sheet("Valores Permitidos")
    cat["A1"], cat["A2"] = "Tipo de Jornada", "Jornada de Salud"
    cat["B1"], cat["B2"], cat["B3"] = "¿El servico recibido atendio sus necesidades?", "SÍ", "NO"
    buf = io.BytesIO()
    wb.save(buf)

    up = client.post("/api/workbooks", files={"file": ("cat.xlsx", buf.getvalue(), "application/octet-stream")}).json()
    h = client.get(f"/api/workbooks/{up['workbook_id']}/headers",
                   params={"sheet": "Captura Jornada", "header_row": 1}).json()
    assert h["allowed_values"]["A"] == ["Jornada de Salud"]
    assert h["allowed_values"]["C"] == ["SÍ", "NO"]
    assert h["column_specs"]["A"]["type"] == "constant"
    assert h["column_specs"]["A"]["constant_value"] == "Jornada de Salud"
    assert h["column_specs"]["B"]["type"] == "date"
    assert h["column_specs"]["C"]["type"] == "row_choice"
    assert h["column_specs"]["D"]["type"] == "text"

    # Prueba en vivo sobre la cedula de muestra (incluyendo un campo incompleto que se omite)
    sample = client.post("/api/samples", files={"file": ("m.pdf", _pdf_bytes(1), "application/pdf")}).json()
    draft = {
        "name": "Borrador",
        "sample_pdf": sample["sample_id"],
        "fields": [
            {"key": "tipo", "label": "Tipo de Jornada", "type": "constant", "constant_value": "Bienestar Animal"},
            {"key": "marca", "label": "Marca", "type": "checkbox", "roi": [0.49, 0.1, 0.06, 0.02]},
            {"key": "incompleto", "label": "Sin ROI", "type": "text"},
        ],
    }
    res = client.post(f"/api/samples/{sample['sample_id']}/pages/0/test", json=draft)
    assert res.status_code == 200
    fields = res.json()["fields"]
    assert fields["tipo"]["value"] == "Bienestar Animal"
    assert fields["marca"]["value"] == "SI"
    assert "incompleto" not in fields
