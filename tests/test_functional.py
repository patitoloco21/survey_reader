"""Suite de 20 pruebas funcionales obligatorias + validacion sobre Excel real."""
from __future__ import annotations

import shutil
import zipfile
from pathlib import Path
from typing import Dict
from unittest.mock import patch

import numpy as np
import openpyxl
import pytest

from src import config
from src.excel_manager import ExcelManager
from src.journey_config import JourneyRegistry
from src.models import (
    CedulaStatus,
    ExcelSaveStatus,
    FieldStatus,
    REVIEW_NOTIFICATION,
)
from src.ocr.base import BaseOCREngine, OCRResult
from src.ocr.preprocessing import compute_roi_ink_ratio
from src.ocr.rapidocr_engine import RapidOCREngine
from src.persistence import SessionStore
from src.pipeline import BatchProcessor, UnverifiedJourneyError
from tests.helpers import (
    build_synthetic_journey,
    create_synthetic_excel,
    create_synthetic_pdf,
)


REAL_EXCEL = Path("ejemplo_de_excel/1. Captura Muestra respaldo.xlsx")


class DeterministicTestOCR(BaseOCREngine):
    """Motor OCR determinista para pruebas unitarias rapidas de logica de flujo."""

    name = "test_ocr"

    def __init__(self, script: Dict[str, OCRResult] | None = None):
        super().__init__(lang="latin", max_threads=1)
        self.script = script or {}
        self.calls = 0

    def load(self) -> None:
        self._loaded = True

    def recognize_roi(self, bgr_roi: np.ndarray, hint: str = "text") -> OCRResult:
        self.calls += 1
        ink = compute_roi_ink_ratio(bgr_roi)
        if hint in self.script:
            base = self.script[hint]
            return OCRResult(
                text=base.text,
                confidence=base.confidence,
                elapsed_ms=0.5,
                engine_name=self.name,
                ink_ratio=ink,
                error=base.error,
            )
        if ink < 0.002:
            return OCRResult(text="", confidence=0.0, elapsed_ms=0.2, engine_name=self.name, ink_ratio=ink)
        if hint == "integer":
            return OCRResult(text="34", confidence=0.96, elapsed_ms=0.5, engine_name=self.name, ink_ratio=ink)
        if hint == "comment":
            return OCRResult(text="Excelente atencion", confidence=0.93, elapsed_ms=0.5, engine_name=self.name, ink_ratio=ink)
        return OCRResult(text="Colonia Centro", confidence=0.95, elapsed_ms=0.5, engine_name=self.name, ink_ratio=ink)


@pytest.fixture(scope="module")
def rapid_ocr_engine() -> RapidOCREngine:
    eng = RapidOCREngine(lang="latin", max_threads=2)
    eng.load()
    return eng


def _make_processor(tmp_path: Path, ocr_engine: BaseOCREngine, dup_policy: str = "warn") -> BatchProcessor:
    settings = config.AppSettings(
        db_path=str(tmp_path / "session.db"),
        backups_dir=str(tmp_path / "backups"),
        omr_dpi=150,
        ocr_dpi=200,
        max_threads=2,
        duplicate_policy=dup_policy,
    )
    store = SessionStore(tmp_path / "session.db")
    return BatchProcessor(settings=settings, store=store, ocr_engine=ocr_engine)


# 1. PDF de una pagina
def test_01_single_page_pdf(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "j.xlsx")
    pdf = create_synthetic_pdf(tmp_path / "one.pdf", [{"lugar": "Puebla", "edad": "34"}])
    proc = _make_processor(tmp_path, DeterministicTestOCR())

    summary, cedulas = proc.process_pdf_batch(excel, pdf, journey, operator_name="Operador 1")
    assert summary.total_pages == 1
    assert len(cedulas) == 1
    assert cedulas[0].page_number == 1
    assert cedulas[0].status == CedulaStatus.CONFIDENT
    assert cedulas[0].excel_save_status == ExcelSaveStatus.AUTO_SAVED


# 2. PDF multipagina (cada pagina = 1 cedula independiente)
def test_02_multipage_pdf(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "multi.xlsx")
    pdf = create_synthetic_pdf(
        tmp_path / "multi.pdf",
        [
            {"sexo": ["Hombre"], "trato": ["BUENO"]},
            {"sexo": ["Mujer"], "trato": ["REGULAR"]},
            {"sexo": ["Hombre"], "trato": ["MALO"]},
        ],
    )
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    summary, cedulas = proc.process_pdf_batch(excel, pdf, journey)

    assert summary.processed_pages == 3
    assert [c.page_number for c in cedulas] == [1, 2, 3]
    assert [c.fields["sexo"].value for c in cedulas] == ["Hombre", "Mujer", "Hombre"]
    assert [c.fields["calificacion_trato"].value for c in cedulas] == ["BUENO", "REGULAR", "MALO"]


# 3. 50 paginas
def test_03_fifty_pages_pdf(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "batch50.xlsx")
    specs = [
        {"sexo": ["Mujer" if i % 2 == 0 else "Hombre"], "trato": ["BUENO"], "lugar": f"Col {i+1}", "edad": str(20 + (i % 50))}
        for i in range(50)
    ]
    pdf = create_synthetic_pdf(tmp_path / "fifty.pdf", specs, render_dpi=120)
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    summary, cedulas = proc.process_pdf_batch(excel, pdf, journey)

    assert summary.total_pages == 50
    assert summary.processed_pages == 50
    assert summary.auto_saved == 50
    assert len(cedulas) == 50
    assert cedulas[0].folio == "01"
    assert cedulas[-1].folio == "50"
    wb = openpyxl.load_workbook(excel, read_only=True)
    ws = wb["Captura Jornada"]
    assert ws.cell(53, 1).value == 50
    wb.close()


# 4. OMR con respuesta clara
def test_04_omr_clear_answer(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "omr_ok.xlsx")
    pdf = create_synthetic_pdf(
        tmp_path / "ok.pdf", [{"sexo": ["Hombre"], "trato": ["REGULAR"], "beneficio_economico": True}]
    )
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    _, cedulas = proc.process_pdf_batch(excel, pdf, journey)
    c = cedulas[0]
    assert c.fields["sexo"].status == FieldStatus.RECOGNIZED
    assert c.fields["sexo"].value == "Hombre"
    assert c.fields["calificacion_trato"].value == "REGULAR"
    assert c.fields["beneficio_economico"].value == "SÍ"


# 5. OMR sin respuesta
def test_05_omr_unanswered(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "omr_empty.xlsx")
    pdf = create_synthetic_pdf(tmp_path / "empty.pdf", [{"sexo": [], "trato": ["BUENO"]}])
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    summary, cedulas = proc.process_pdf_batch(excel, pdf, journey)
    c = cedulas[0]
    assert c.fields["sexo"].status == FieldStatus.UNANSWERED
    assert c.fields["sexo"].value == ""
    assert c.status == CedulaStatus.PENDING_REVIEW
    assert summary.auto_saved == 0


# 6. OMR con varias marcas
def test_06_omr_multiple_marks(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "omr_multi.xlsx")
    pdf = create_synthetic_pdf(tmp_path / "mm.pdf", [{"sexo": ["Hombre", "Mujer"], "trato": ["BUENO"]}])
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    _, cedulas = proc.process_pdf_batch(excel, pdf, journey)
    c = cedulas[0]
    assert c.fields["sexo"].status == FieldStatus.MULTIPLE_MARKS
    assert c.fields["sexo"].value == ""  # Nunca convertida en definitiva
    assert "Hombre" in c.fields["sexo"].reason and "Mujer" in c.fields["sexo"].reason
    assert c.status == CedulaStatus.PENDING_REVIEW


# 7. Escritura sintetica reconocida con motor OCR local real (RapidOCR ONNX)
def test_07_ocr_local_rapidocr_synthetic(tmp_path: Path, rapid_ocr_engine: RapidOCREngine):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "ocr_real.xlsx")
    pdf = create_synthetic_pdf(
        tmp_path / "ocr.pdf",
        [{"lugar": "Barranca Honda", "edad": "44", "sexo": ["Mujer"], "trato": ["BUENO"]}],
        render_dpi=200,
    )
    proc = _make_processor(tmp_path, rapid_ocr_engine)
    _, cedulas = proc.process_pdf_batch(excel, pdf, journey)
    c = cedulas[0]
    assert "barranca" in c.fields["lugar"].raw_value.lower()
    assert c.fields["lugar"].confidence >= 0.70
    assert c.fields["edad"].raw_value == "44"
    assert c.fields["edad"].status == FieldStatus.RECOGNIZED


# 8. Texto ilegible vs campo vacio
def test_08_illegible_text_vs_empty(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "illeg.xlsx")
    pdf = create_synthetic_pdf(
        tmp_path / "illeg.pdf",
        [{"lugar": "__SCRIBBLE__", "edad": "34", "comentario": ""}],
    )
    ocr = DeterministicTestOCR(
        script={
            "text": OCRResult(text="", confidence=0.12, engine_name="test_ocr"),
            "integer": OCRResult(text="34", confidence=0.95, engine_name="test_ocr"),
            "comment": OCRResult(text="", confidence=0.0, engine_name="test_ocr"),
        }
    )
    proc = _make_processor(tmp_path, ocr)
    _, cedulas = proc.process_pdf_batch(excel, pdf, journey)
    c = cedulas[0]
    assert c.fields["lugar"].status == FieldStatus.ILLEGIBLE
    assert c.fields["lugar"].reason == "escritura ilegible"
    # Comentario sin tinta debe ser UNANSWERED, NO ILLEGIBLE
    assert c.fields["comentarios_sugerencias"].status == FieldStatus.UNANSWERED


# 9. Cedula dudosa entre cedulas confiables (no detiene lote y emite notificacion)
def test_09_dubious_cedula_among_confident(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "mixed.xlsx")
    pdf = create_synthetic_pdf(
        tmp_path / "mixed.pdf",
        [
            {"sexo": ["Mujer"], "trato": ["BUENO"]},
            {"sexo": ["Hombre", "Mujer"], "trato": ["BUENO"]},  # dudosa en pagina 2
            {"sexo": ["Hombre"], "trato": ["REGULAR"]},
        ],
    )
    notifications = []
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    summary, cedulas = proc.process_pdf_batch(
        excel, pdf, journey, on_review_needed=lambda c, n: notifications.append((c.page_number, n))
    )
    assert summary.processed_pages == 3
    assert summary.auto_saved == 2
    assert summary.pending_review == 1
    assert cedulas[0].excel_save_status == ExcelSaveStatus.AUTO_SAVED
    assert cedulas[1].excel_save_status == ExcelSaveStatus.NOT_SAVED
    assert cedulas[2].excel_save_status == ExcelSaveStatus.AUTO_SAVED
    assert len(notifications) == 1
    assert notifications[0][0] == 2
    assert notifications[0][1][0]["title"] == REVIEW_NOTIFICATION
    assert notifications[0][1][0]["field"] == "Sexo"


# 10. Varias cedulas dudosas conservando campos confiables
def test_10_multiple_dubious_cedulas(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "multi_dub.xlsx")
    pdf = create_synthetic_pdf(
        tmp_path / "md.pdf",
        [
            {"sexo": [], "trato": ["BUENO"]},
            {"sexo": ["Hombre", "Mujer"], "trato": ["REGULAR"]},
            {"sexo": ["Mujer"], "trato": []},
        ],
    )
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    summary, cedulas = proc.process_pdf_batch(excel, pdf, journey)
    assert summary.pending_review == 3
    assert summary.auto_saved == 0
    # Campos confiables dentro de cedulas dudosas deben conservarse
    assert cedulas[0].fields["calificacion_trato"].value == "BUENO"
    assert cedulas[1].fields["calificacion_trato"].value == "REGULAR"
    assert cedulas[2].fields["sexo"].value == "Mujer"


# 11. Correccion manual preserva raw_value y campos confiables
def test_11_manual_correction(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "corr.xlsx")
    pdf = create_synthetic_pdf(tmp_path / "corr.pdf", [{"sexo": ["Hombre", "Mujer"], "trato": ["BUENO"]}])
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    summary, cedulas = proc.process_pdf_batch(excel, pdf, journey)
    c = cedulas[0]
    raw_before = c.fields["sexo"].raw_value
    proc.apply_correction(c, "sexo", "Mujer", journey)

    assert c.fields["sexo"].value == "Mujer"
    assert c.fields["sexo"].raw_value == raw_before
    assert c.fields["sexo"].status == FieldStatus.MANUALLY_CORRECTED
    assert c.fields["calificacion_trato"].value == "BUENO"
    # Verificar persistencia en SQLite
    reloaded = proc.store.load_batch_cedulas(summary.batch_id)
    assert reloaded[0].fields["sexo"].value == "Mujer"
    assert reloaded[0].fields["sexo"].status == FieldStatus.MANUALLY_CORRECTED


# 12. Confirmacion de pendientes con clasificacion manual multiple AG-AN
def test_12_confirm_pending_with_manual_categories(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "conf.xlsx")
    pdf = create_synthetic_pdf(
        tmp_path / "conf.pdf",
        [{"sexo": ["Mujer"], "trato": ["BUENO"], "comentario": "Muy buena jornada"}],
    )
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    summary, cedulas = proc.process_pdf_batch(excel, pdf, journey, operator_name="Ana Captura")
    c = cedulas[0]
    # Por existir comentario, ninguna categoria se marca automaticamente y queda pendiente
    assert all(v is False for v in c.manual_categories.values())
    assert c.status == CedulaStatus.PENDING_REVIEW
    assert summary.auto_saved == 0

    # Intentar confirmar antes de clasificar debe fallar limpiamente
    with pytest.raises(ValueError, match="clasificación manual"):
        proc.confirm_pending_cedulas(summary.batch_id, cedulas, excel, journey, operator_name="Ana Captura")

    # Clasificacion manual multiple (AG y AL)
    proc.apply_manual_categories(c, {"AG": True, "AL": True, "AJ": False}, journey, reviewed=True)
    res = proc.confirm_pending_cedulas(summary.batch_id, cedulas, excel, journey, operator_name="Ana Captura")
    assert res["saved_count"] == 1

    wb = openpyxl.load_workbook(excel, read_only=True)
    ws = wb["Captura Jornada"]
    assert ws["AG4"].value == 1
    assert ws["AL4"].value == 1
    assert ws["AJ4"].value is None
    assert ws["AF4"].value == "Ana Captura"
    wb.close()


# 13. Cancelacion antes de confirmar
def test_13_cancel_before_confirm(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "cancel.xlsx")
    pdf = create_synthetic_pdf(
        tmp_path / "cancel.pdf",
        [
            {"sexo": ["Mujer"], "trato": ["BUENO"]},
            {"sexo": [], "trato": ["BUENO"]},  # pendiente
        ],
    )
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    summary, _cedulas = proc.process_pdf_batch(excel, pdf, journey)
    proc.cancel_pending_batch(summary.batch_id)

    batch = proc.store.get_batch(summary.batch_id)
    assert batch["status"] == "CANCELLED"
    # Solo la confiable (fila 4) debe existir en Excel; la pendiente NO se guardo
    wb = openpyxl.load_workbook(excel, read_only=True)
    ws = wb["Captura Jornada"]
    assert ws["A4"].value == 1
    assert ws["A5"].value is None
    wb.close()


# 14. Guardado automatico de confiables + no reinsercion al confirmar
def test_14_auto_save_confident_not_duplicated_on_confirm(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "auto.xlsx")
    pdf = create_synthetic_pdf(
        tmp_path / "auto.pdf",
        [
            {"sexo": ["Hombre"], "trato": ["BUENO"]},
            {"sexo": [], "trato": ["REGULAR"]},
        ],
    )
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    summary, cedulas = proc.process_pdf_batch(excel, pdf, journey)
    assert cedulas[0].excel_save_status == ExcelSaveStatus.AUTO_SAVED
    assert cedulas[1].excel_save_status == ExcelSaveStatus.NOT_SAVED

    proc.apply_correction(cedulas[1], "sexo", "Mujer", journey)
    res = proc.confirm_pending_cedulas(summary.batch_id, cedulas, excel, journey)
    assert res["saved_count"] == 1
    assert res["skipped_already_saved"] == 1

    wb = openpyxl.load_workbook(excel, read_only=True)
    ws = wb["Captura Jornada"]
    assert ws["A4"].value == 1
    assert ws["A5"].value == 2
    assert ws["A6"].value is None
    wb.close()


# 15. Escritura en fila correcta (respeta fila inicial y registros previos)
def test_15_write_correct_row_without_overwriting(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "existing.xlsx", existing_rows=3)
    pdf = create_synthetic_pdf(tmp_path / "new.pdf", [{"sexo": ["Hombre"], "trato": ["BUENO"]}])
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    _, cedulas = proc.process_pdf_batch(excel, pdf, journey)

    assert cedulas[0].excel_row == 7  # filas 4, 5, 6 ya ocupadas
    assert cedulas[0].folio == "04"
    wb = openpyxl.load_workbook(excel, read_only=True)
    ws = wb["Captura Jornada"]
    assert ws["D4"].value == "Colonia Previa 1"
    assert ws["A7"].value == 4
    wb.close()


# 16. Conservacion de estilos, formulas y componentes avanzados en copia del Excel real
def test_16_preserve_styles_and_real_excel_ooxml(tmp_path: Path):
    # Parte A: Excel sintetico con estilos y formula en otra hoja
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "styled.xlsx", existing_rows=1, extra_sheet_formula=True)
    pdf = create_synthetic_pdf(tmp_path / "s.pdf", [{"sexo": ["Mujer"], "trato": ["BUENO"]}])
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    proc.process_pdf_batch(excel, pdf, journey)

    wb = openpyxl.load_workbook(excel, data_only=False)
    assert wb["Captura Jornada"]["A5"].fill.fgColor.rgb == wb["Captura Jornada"]["A4"].fill.fgColor.rgb
    assert wb["Resumen"]["B1"].value == "=COUNTA('Captura Jornada'!A4:A200)"
    wb.close()

    # Parte B: Copia de trabajo del Excel REAL (ejemplo_de_excel/1. Captura Muestra respaldo.xlsx)
    if REAL_EXCEL.exists():
        real_copy = tmp_path / "real_copy.xlsx"
        shutil.copy2(REAL_EXCEL, real_copy)
        with zipfile.ZipFile(REAL_EXCEL, "r") as zorig:
            orig_charts = sorted(n for n in zorig.namelist() if "xl/charts/" in n)
            orig_media = sorted(n for n in zorig.namelist() if "xl/media/" in n)

        reg = JourneyRegistry()
        insp = reg.inspect_excel(real_copy)
        assert insp.detected_journey is not None
        assert insp.detected_journey.id == "bienestar_animal"
        assert insp.next_available_row == 96
        assert insp.requires_ooxml_preservation is True

        # Escribir 1 fila sintetica usando el ExcelManager en modo OOXML quirurgico
        mgr = ExcelManager(real_copy, journey, backups_dir=tmp_path / "bak")
        assert mgr.use_ooxml_preservation is True
        pdf2 = create_synthetic_pdf(tmp_path / "r2.pdf", [{"sexo": ["Mujer"], "trato": ["BUENO"]}])
        proc2 = _make_processor(tmp_path / "sub", DeterministicTestOCR())
        _, cedulas2 = proc2.process_pdf_batch(real_copy, pdf2, journey, excel_manager=mgr)
        assert cedulas2[0].excel_row == 96
        assert mgr._backup_created is not None and mgr._backup_created.exists()

        # Verificar que graficas, imagenes, extLst y hojas secundarias quedaron 100% intactas
        with zipfile.ZipFile(real_copy, "r") as znew:
            assert sorted(n for n in znew.namelist() if "xl/charts/" in n) == orig_charts
            assert sorted(n for n in znew.namelist() if "xl/media/" in n) == orig_media
            assert b"x14:dataValidations" in znew.read("xl/worksheets/sheet2.xml")

        wb_r = openpyxl.load_workbook(real_copy, read_only=True, data_only=False)
        assert wb_r.sheetnames == ["Valores Permitidos", "Captura Jornada", "Tablas y gráficas", "Reporte", "Hoja1"]
        ws_cj = wb_r["Captura Jornada"]
        row96 = next(ws_cj.iter_rows(min_row=96, max_row=96, max_col=12, values_only=True))
        assert row96[7] == "Mujer"
        assert row96[9] == "BUENO"
        wb_r.close()


# 17. Error al guardar conserva estado en SQLite y no corrompe Excel
def test_17_error_while_saving_preserves_state(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "err_save.xlsx", existing_rows=1)
    orig_bytes = excel.read_bytes()
    pdf = create_synthetic_pdf(tmp_path / "e.pdf", [{"sexo": [], "trato": ["BUENO"]}])
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    summary, cedulas = proc.process_pdf_batch(excel, pdf, journey)
    proc.apply_correction(cedulas[0], "sexo", "Hombre", journey)

    with patch.object(ExcelManager, "append_cedulas", side_effect=PermissionError("Archivo abierto")):
        with pytest.raises(PermissionError):
            proc.confirm_pending_cedulas(summary.batch_id, cedulas, excel, journey)

    # Excel original intacto y correccion conservada en SQLite para recuperacion
    assert excel.read_bytes() == orig_bytes
    batch = proc.store.get_batch(summary.batch_id)
    assert batch["status"] == "AWAITING_REVIEW"
    reloaded = proc.store.load_batch_cedulas(summary.batch_id)
    assert reloaded[0].fields["sexo"].value == "Hombre"
    assert reloaded[0].excel_save_status == ExcelSaveStatus.SAVE_ERROR


# 18. Recuperacion de sesion desde SQLite sin duplicar guardadas
def test_18_session_recovery(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "rec.xlsx")
    pdf = create_synthetic_pdf(
        tmp_path / "rec.pdf",
        [
            {"sexo": ["Mujer"], "trato": ["BUENO"]},
            {"sexo": [], "trato": ["REGULAR"]},
        ],
    )
    proc1 = _make_processor(tmp_path, DeterministicTestOCR())
    summary, _ = proc1.process_pdf_batch(excel, pdf, journey)

    # Simular reinicio de aplicacion con una nueva instancia de BatchProcessor
    proc2 = _make_processor(tmp_path, DeterministicTestOCR())
    recoverable = proc2.store.get_recoverable_batches()
    assert any(b["batch_id"] == summary.batch_id for b in recoverable)

    _, resumed_cedulas = proc2.resume_batch(summary.batch_id)
    assert resumed_cedulas[0].excel_save_status == ExcelSaveStatus.AUTO_SAVED
    assert resumed_cedulas[1].excel_save_status == ExcelSaveStatus.NOT_SAVED

    proc2.apply_correction(resumed_cedulas[1], "sexo", "Hombre", journey)
    res = proc2.confirm_pending_cedulas(summary.batch_id, resumed_cedulas, excel, journey)
    assert res["saved_count"] == 1
    assert res["skipped_already_saved"] == 1


# 19. Prevencion de duplicaciones en misma sesion y politica de duplicados entre sesiones
def test_19_prevent_duplications(tmp_path: Path):
    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "dup.xlsx")
    pdf = create_synthetic_pdf(tmp_path / "dup.pdf", [{"sexo": [], "trato": ["BUENO"]}])
    proc = _make_processor(tmp_path, DeterministicTestOCR(), dup_policy="warn")
    summary, cedulas = proc.process_pdf_batch(excel, pdf, journey)
    proc.apply_correction(cedulas[0], "sexo", "Mujer", journey)

    res1 = proc.confirm_pending_cedulas(summary.batch_id, cedulas, excel, journey)
    res2 = proc.confirm_pending_cedulas(summary.batch_id, cedulas, excel, journey)
    assert res1["saved_count"] == 1
    assert res2["saved_count"] == 0  # Doble confirmacion nunca duplica

    # Reprocesar el mismo PDF con politica 'warn' genera advertencia y exige revision
    summary_again, cedulas_again = proc.process_pdf_batch(excel, pdf, journey)
    assert len(summary_again.duplicate_warnings) >= 1
    assert cedulas_again[0].status == CedulaStatus.PENDING_REVIEW

    # Con politica 'skip' se omite sin reinsertar
    proc_skip = _make_processor(tmp_path, DeterministicTestOCR(), dup_policy="skip")
    summary_skip, cedulas_skip = proc_skip.process_pdf_batch(excel, pdf, journey)
    assert summary_skip.skipped_duplicates == 1
    assert len(cedulas_skip) == 0


# 20. Seleccion de una jornada diferente + bloqueo de jornada no verificada
def test_20_different_journey_and_unverified_gate(tmp_path: Path):
    reg = JourneyRegistry()
    journeys = {j.id: j for j in reg.list_journeys()}
    assert "bienestar_animal" in journeys
    assert "encuesta_satisfaccion" in journeys

    # Excel de encuesta_satisfaccion detecta jornada diferente a bienestar_animal
    sample_excel = Path("output/resultados.xlsx")
    if sample_excel.exists():
        insp = reg.inspect_excel(sample_excel)
        assert insp.detected_journey is not None
        assert insp.detected_journey.id == "encuesta_satisfaccion"

    # Excel desconocido NO adivina jornada
    unknown_excel = tmp_path / "desconocido.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "OtraHoja"
    ws["A1"] = "ColX"
    wb.save(unknown_excel)
    wb.close()
    insp_unknown = reg.inspect_excel(unknown_excel)
    assert insp_unknown.detected_journey is None
    assert len(insp_unknown.errors) >= 1

    # Jornada Bienestar Animal (sin ROIs calibradas) bloquea captura productiva por defecto
    ba = journeys["bienestar_animal"]
    assert ba.is_capture_ready is False
    pdf = create_synthetic_pdf(tmp_path / "dummy.pdf", [{}])
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    with pytest.raises(UnverifiedJourneyError):
        proc.process_pdf_batch(unknown_excel, pdf, ba)


# 21. Smoke test de componentes GUI (DocumentViewer con cache acotada + ReviewPanel)
def test_21_ui_viewer_and_review_panel_smoke(tmp_path: Path):
    import tkinter as tk
    from src.ui.document_viewer import DocumentViewer
    from src.ui.review_panel import ReviewPanel

    journey = build_synthetic_journey()
    excel = create_synthetic_excel(tmp_path / "ui.xlsx")
    pdf = create_synthetic_pdf(
        tmp_path / "ui3.pdf",
        [
            {"sexo": [], "trato": ["BUENO"]},
            {"sexo": ["Hombre", "Mujer"], "trato": ["REGULAR"]},
            {"sexo": ["Mujer"], "trato": []},
        ],
    )
    proc = _make_processor(tmp_path, DeterministicTestOCR())
    _, cedulas = proc.process_pdf_batch(excel, pdf, journey)

    root = tk.Tk()
    root.withdraw()
    try:
        viewer = DocumentViewer(root, max_cache_pages=2, base_dpi=120)
        for p in range(3):
            viewer.load_page(pdf, p, fit=False)
        # Cache acotada a max 2 paginas en RAM (nunca retiene todas las paginas)
        assert len(viewer._cache) <= 2
        viewer.zoom_in()
        viewer.zoom_out()
        viewer.reset_zoom()

        panel = ReviewPanel(
            root,
            on_save_field=lambda c, fid, val: proc.apply_correction(c, fid, val, journey),
            on_save_categories=lambda c, cats, rev: proc.apply_manual_categories(c, cats, journey, rev),
            on_confirm_all=lambda: None,
            on_cancel_review=lambda: None,
            viewer_dpi=120,
            viewer_cache_pages=2,
        )
        panel.load_pending(cedulas, journey)
        assert len(panel._pending) == 3
        assert len(panel.viewer._cache) <= 2
    finally:
        root.destroy()


# 22. Regresion: pipeline OMR legado sigue funcionando sin cambios de resultados
def test_22_legacy_omr_pipeline_preserved():
    from src.survey_parser import process_pdf
    from src.template import load_template

    sample_pdf = Path("input/Encuesta de Satisfacción del Servicio.pdf")
    sample_tpl = Path("templates/encuesta_v1.json")
    if sample_pdf.exists() and sample_tpl.exists():
        tpl = load_template(sample_tpl)
        res = process_pdf(sample_pdf, tpl)
        assert res.status == "OK"
        assert res.answers == {
            "P1": "Excelente",
            "P2": "Si",
            "P3": "Regular",
            "P4": "Si",
            "P5": "Si",
            "P6": "Excelente",
        }

