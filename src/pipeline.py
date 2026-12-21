"""Orquestador secuencial V1: 1 pagina = 1 cedula, bajo consumo de RAM/CPU y guardado seguro."""
from __future__ import annotations

import gc
import threading
import time
import traceback
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np
import pymupdf as fitz

from . import alignment, config
from .confidence import evaluate_ocr_field, evaluate_omr_confidence
from .excel_manager import ExcelManager
from .image_processing import crop
from .journey_config import FieldSpec, JourneyConfig
from .logger import get_logger
from .metrics import PageMetrics, PerformanceTracker
from .models import (
    BatchSummary,
    CedulaResult,
    CedulaStatus,
    ExcelSaveStatus,
    FieldResult,
    FieldStatus,
    FieldType,
)
from .ocr.base import BaseOCREngine
from .ocr.factory import create_ocr_engine
from .omr_engine import OMREngine
from .pdf_reader import compute_page_fingerprint, render_page, render_page_roi
from .persistence import SessionStore, compute_file_sha256

log = get_logger("pipeline")


class UnverifiedJourneyError(RuntimeError):
    """Impide capturas productivas cuando el mapeo o las ROIs no estan verificadas."""


class DuplicatePDFError(RuntimeError):
    """Se lanza si la politica configurada impide reprocesar un PDF ya capturado."""


class BatchProcessor:
    """Procesa un PDF multipagina de forma estrictamente secuencial (1 pagina a la vez).

    Reglas de arquitectura garantizadas:
    - Cada pagina equivale a exactamente 1 cedula independiente.
    - Unico motor OCR cargado una sola vez por sesion y reutilizado.
    - Guardado automatico de cedulas confiables via ExcelManager unico.
    - Cedulas dudosas conservan campos confiables en SQLite y notifican sin detener el lote.
    - Liberacion explicita de imagenes y GC periodico para evitar crecimiento de RAM.
    """

    def __init__(
        self,
        settings: Optional[config.AppSettings] = None,
        store: Optional[SessionStore] = None,
        ocr_engine: Optional[BaseOCREngine] = None,
    ):
        self.settings = settings or config.load_app_settings()
        config.apply_thread_limits(self.settings.max_threads)
        self.store = store or SessionStore(self.settings.resolved_db_path)
        self._ocr_engine: Optional[BaseOCREngine] = ocr_engine

    def get_ocr_engine(self, tracker: Optional[PerformanceTracker] = None) -> BaseOCREngine:
        """Carga el motor OCR una sola vez por sesion bajo demanda."""
        if self._ocr_engine is None:
            self._ocr_engine = create_ocr_engine(
                engine_name=self.settings.ocr_engine,
                lang=self.settings.ocr_lang,
                max_threads=self.settings.max_threads,
            )
        if not self._ocr_engine.is_loaded:
            self._ocr_engine.load()
            if tracker is not None:
                tracker.mark_ocr_loaded()
        return self._ocr_engine

    def _resolve_operator_name(self, journey: JourneyConfig, operator_name: str) -> str:
        mode = (self.settings.column_af_mode or journey.column_af.mode or "manual").lower()
        if mode == "manual":
            return operator_name.strip()
        if mode == "configured_user":
            return (operator_name.strip() or self.settings.column_af_value.strip())
        if mode == "default_value":
            return (
                operator_name.strip()
                or self.settings.column_af_value.strip()
                or journey.column_af.default_value.strip()
            )
        return operator_name.strip()

    def _is_condition_met(
        self, field_spec: FieldSpec, current_fields: Dict[str, FieldResult]
    ) -> bool:
        """Evalua si un campo condicional aplica segun el campo padre (p. ej. L depende de K)."""
        cond = field_spec.conditional_on
        if not cond:
            return True
        parent_id = cond.get("field_id")
        expected_vals = [str(v).strip().upper() for v in cond.get("values", [])]
        parent = current_fields.get(str(parent_id))
        if parent is None:
            return True
        if parent.needs_review:
            # Si el campo padre es dudoso, no omitir el condicional silenciosamente
            return True
        return parent.value.strip().upper() in expected_vals

    def _extract_ocr_crop(
        self,
        page: "fitz.Page",
        bgr_aligned: np.ndarray,
        roi_pt: Tuple[float, float, float, float],
        journey: JourneyConfig,
        skew_angle: float,
        used_ecc: bool,
    ) -> np.ndarray:
        """Obtiene el recorte ROI para OCR a alta resolucion sin renderizar toda la pagina."""
        # Si no hubo rotacion significativa ni ECC, usar PyMuPDF clip directo a ocr_dpi (minima RAM)
        if abs(skew_angle) < 0.35 and not used_ecc:
            return render_page_roi(
                page,
                roi_pt,
                dpi=self.settings.ocr_dpi,
                ref_width=journey.ref_width,
                ref_height=journey.ref_height,
                pad_pt=2.0,
            )

        # Si la pagina requirio correccion geometrica, recortar desde la imagen alineada
        scale = journey.scale_for(bgr_aligned.shape[1], page.rect.width)
        x, y, w, h = roi_pt
        rect_px = (
            int(round((x - 2.0) * scale)),
            int(round((y - 2.0) * scale)),
            int(round((w + 4.0) * scale)),
            int(round((h + 4.0) * scale)),
        )
        return crop(bgr_aligned, rect_px).copy()

    def process_pdf_batch(
        self,
        excel_path: Path,
        pdf_path: Path,
        journey: JourneyConfig,
        operator_name: str = "",
        excel_manager: Optional[ExcelManager] = None,
        on_progress: Optional[Callable[[int, int, CedulaResult], None]] = None,
        on_review_needed: Optional[Callable[[CedulaResult, List[Dict[str, str]]], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        skip_page_indices: Optional[set] = None,
        existing_batch_id: Optional[str] = None,
    ) -> Tuple[BatchSummary, List[CedulaResult]]:
        """Ejecuta el procesamiento completo de un PDF multipagina (1 pagina = 1 cedula)."""
        excel_path = Path(excel_path)
        pdf_path = Path(pdf_path)

        if not journey.is_capture_ready and not self.settings.allow_unverified_capture:
            uncal = journey.uncalibrated_fields()
            raise UnverifiedJourneyError(
                f"La jornada '{journey.name}' no esta verificada para captura productiva "
                f"(encabezados_verificados={journey.excel_headers_verified}, "
                f"rois_verificadas={journey.rois_verified}, "
                f"campos_sin_ROI={len(uncal)}). "
                "Calibra las ROIs con una cedula real antes de habilitar capturas."
            )

        if not pdf_path.exists():
            raise FileNotFoundError(f"El archivo PDF no existe: {pdf_path}")

        tracker = PerformanceTracker()
        effective_operator = self._resolve_operator_name(journey, operator_name)
        pdf_sha256 = compute_file_sha256(pdf_path)

        # Control de duplicados configurable a nivel PDF
        duplicate_warnings: List[str] = []
        prior_pdf = self.store.find_pdf_duplicates(pdf_sha256, excel_path)
        if prior_pdf:
            msg = (
                f"El archivo '{pdf_path.name}' ya fue procesado anteriormente "
                f"(lote {prior_pdf[0]['batch_id'][:8]}, fecha {prior_pdf[0]['created_at']})."
            )
            duplicate_warnings.append(msg)
            log.warning("Duplicado PDF detectado (%s): %s", self.settings.duplicate_policy, msg)

        omr_engine = OMREngine(journey.blue_cfg, journey.detection_cfg)
        mgr = excel_manager or ExcelManager(
            excel_path=excel_path,
            journey=journey,
            backups_dir=self.settings.resolved_backups_dir,
            store=self.store,
        )

        # Cargar referencia ECC si la jornada la define
        reference_bgr: Optional[np.ndarray] = None
        if journey.alignment_cfg.ecc and journey.reference_pdf:
            ref_path = self.settings.resolve_path(journey.reference_pdf)
            if ref_path.exists():
                try:
                    with fitz.open(str(ref_path)) as rdoc:
                        if rdoc.page_count > 0:
                            reference_bgr = render_page(rdoc.load_page(0), self.settings.omr_dpi)
                except Exception as exc:
                    log.warning("No se pudo cargar PDF de referencia ECC (%s): %s", ref_path, exc)

        # Cargar motor OCR una sola vez si la jornada tiene campos OCR
        ocr_engine: Optional[BaseOCREngine] = None
        if journey.ocr_fields():
            ocr_engine = self.get_ocr_engine(tracker=tracker)

        doc = fitz.open(str(pdf_path))
        cedulas: List[CedulaResult] = []
        try:
            if doc.needs_pass:
                raise ValueError("El PDF esta protegido con contrasena")
            total_pages = doc.page_count
            if total_pages == 0:
                raise ValueError("El PDF no contiene paginas")

            batch_id = existing_batch_id or self.store.create_batch(
                journey_id=journey.id,
                journey_name=journey.name,
                excel_path=excel_path,
                pdf_path=pdf_path,
                pdf_sha256=pdf_sha256,
                total_pages=total_pages,
                operator_name=effective_operator,
            )

            summary = BatchSummary(
                batch_id=batch_id,
                journey_id=journey.id,
                journey_name=journey.name,
                excel_path=str(excel_path),
                pdf_path=str(pdf_path),
                total_pages=total_pages,
                duplicate_warnings=duplicate_warnings,
            )

            skip_set = skip_page_indices or set()
            for page_idx in range(total_pages):
                if cancel_event is not None and cancel_event.is_set():
                    log.info("Procesamiento detenido por solicitud del usuario en pagina %d", page_idx + 1)
                    break

                if page_idx in skip_set:
                    continue

                cedula, page_metrics, was_skipped_dup = self._process_single_page(
                    doc=doc,
                    page_idx=page_idx,
                    batch_id=batch_id,
                    pdf_path=pdf_path,
                    pdf_sha256=pdf_sha256,
                    excel_path=excel_path,
                    journey=journey,
                    omr_engine=omr_engine,
                    ocr_engine=ocr_engine,
                    excel_manager=mgr,
                    reference_bgr=reference_bgr,
                    operator_name=effective_operator,
                )

                tracker.record_page(page_metrics)
                if was_skipped_dup:
                    summary.skipped_duplicates += 1
                    summary.duplicate_warnings.append(
                        f"Página {page_idx + 1:02d} omitida por política 'skip' (ya capturada previamente)."
                    )
                    continue

                cedulas.append(cedula)
                summary.processed_pages += 1
                if cedula.excel_save_status == ExcelSaveStatus.AUTO_SAVED:
                    summary.auto_saved += 1
                elif cedula.status == CedulaStatus.PROCESSING_ERROR:
                    summary.errors += 1
                else:
                    summary.pending_review += 1

                if cedula.status == CedulaStatus.PENDING_REVIEW and on_review_needed is not None:
                    on_review_needed(cedula, cedula.notifications())

                if on_progress is not None:
                    on_progress(page_idx + 1, total_pages, cedula)

                # Liberacion periodica de memoria para lotes de ~50+ paginas
                if (page_idx + 1) % max(1, self.settings.gc_interval_pages) == 0:
                    gc.collect()

            metrics_summary = tracker.finish()
            summary.metrics = metrics_summary

            if cancel_event is not None and cancel_event.is_set():
                final_status = "CANCELLED"
            elif summary.pending_review > 0 or summary.errors > 0:
                final_status = "AWAITING_REVIEW"
            else:
                final_status = "COMPLETED"
                summary.confirmed = True

            self.store.update_batch_status(batch_id, final_status, metrics=metrics_summary)
            return summary, cedulas
        finally:
            doc.close()
            del reference_bgr
            gc.collect()

    def _process_single_page(
        self,
        doc: "fitz.Document",
        page_idx: int,
        batch_id: str,
        pdf_path: Path,
        pdf_sha256: str,
        excel_path: Path,
        journey: JourneyConfig,
        omr_engine: OMREngine,
        ocr_engine: Optional[BaseOCREngine],
        excel_manager: ExcelManager,
        reference_bgr: Optional[np.ndarray],
        operator_name: str,
    ) -> Tuple[CedulaResult, PageMetrics, bool]:
        """Procesa exactamente 1 pagina = 1 cedula y libera todos sus buffers de imagen."""
        pm = PageMetrics(page_number=page_idx + 1)
        t_page_start = time.perf_counter()
        bgr: Optional[np.ndarray] = None
        mask: Optional[np.ndarray] = None

        try:
            page = doc.load_page(page_idx)
            page_hash = compute_page_fingerprint(page)

            # Verificar duplicado a nivel pagina en SQLite
            dup_policy = (self.settings.duplicate_policy or "warn").lower()
            prior_page = self.store.find_page_duplicates(page_hash, excel_path)
            if prior_page and dup_policy == "skip":
                pm.total_ms = (time.perf_counter() - t_page_start) * 1000.0
                dummy = CedulaResult(
                    batch_id=batch_id,
                    page_index=page_idx,
                    page_number=page_idx + 1,
                    pdf_path=str(pdf_path),
                    page_hash=page_hash,
                    journey_id=journey.id,
                    status=CedulaStatus.CONFIDENT,
                )
                return dummy, pm, True

            # 1. Renderizado a DPI de trabajo (150-200 DPI)
            t0 = time.perf_counter()
            bgr = render_page(page, self.settings.omr_dpi)
            pm.render_ms = (time.perf_counter() - t0) * 1000.0

            # 2. Correccion de inclinacion y alineacion
            t0 = time.perf_counter()
            skew_angle = 0.0
            used_ecc = False
            if journey.alignment_cfg.deskew:
                bgr, skew_angle = alignment.deskew(bgr, journey.alignment_cfg)
            if journey.alignment_cfg.ecc and reference_bgr is not None:
                bgr, used_ecc = alignment.align_ecc(bgr, reference_bgr, journey.alignment_cfg)
            pm.alignment_ms = (time.perf_counter() - t0) * 1000.0

            scale = journey.scale_for(bgr.shape[1], page.rect.width)
            fields: Dict[str, FieldResult] = {}

            # 3. Campos constantes y configurables
            for fspec in journey.fields:
                if fspec.type == FieldType.CONSTANT:
                    val = fspec.constant_value or journey.constants.get(fspec.column, "")
                    fields[fspec.id] = FieldResult(
                        field_id=fspec.id,
                        column=fspec.column,
                        label=fspec.label,
                        recognition_type="CONSTANT",
                        value=val,
                        raw_value=val,
                        confidence=1.0,
                        status=FieldStatus.RECOGNIZED,
                        required=fspec.required,
                    )
                elif fspec.type == FieldType.CONFIGURABLE:
                    fields[fspec.id] = FieldResult(
                        field_id=fspec.id,
                        column=fspec.column,
                        label=fspec.label,
                        recognition_type="CONFIGURABLE",
                        value=operator_name,
                        raw_value=operator_name,
                        confidence=1.0,
                        status=FieldStatus.RECOGNIZED,
                        required=fspec.required,
                    )

            # 4. Reconocimiento OMR (reutilizando detector existente)
            t0 = time.perf_counter()
            omr_specs = journey.omr_fields()
            if omr_specs:
                mask = omr_engine.build_mask(bgr, scale)
                for fspec in omr_specs:
                    fr = omr_engine.evaluate_field(fspec, mask, scale, page_index=page_idx)
                    fr = evaluate_omr_confidence(fr, journey.thresholds)
                    fields[fspec.id] = fr
                del mask
                mask = None
            pm.omr_ms = (time.perf_counter() - t0) * 1000.0

            # 5. Reconocimiento OCR unicamente sobre ROIs manuscritas aplicables
            t0 = time.perf_counter()
            for fspec in journey.ocr_fields():
                if not self._is_condition_met(fspec, fields):
                    fields[fspec.id] = FieldResult(
                        field_id=fspec.id,
                        column=fspec.column,
                        label=fspec.label,
                        recognition_type="OCR",
                        value=fspec.default_when_skipped,
                        raw_value=fspec.default_when_skipped,
                        confidence=1.0,
                        status=FieldStatus.RECOGNIZED,
                        reason="",
                        required=False,
                        roi_pt=fspec.ocr_roi,
                    )
                    continue

                if fspec.ocr_roi is None or ocr_engine is None:
                    fields[fspec.id] = FieldResult(
                        field_id=fspec.id,
                        column=fspec.column,
                        label=fspec.label,
                        recognition_type="OCR",
                        value="",
                        raw_value="",
                        confidence=0.0,
                        status=FieldStatus.PROCESSING_ERROR,
                        reason="ROI OCR no calibrada o motor OCR no disponible",
                        required=fspec.required,
                    )
                    continue

                roi_bgr = self._extract_ocr_crop(
                    page, bgr, fspec.ocr_roi, journey, skew_angle, used_ecc
                )
                ocr_res = ocr_engine.recognize_roi(roi_bgr, hint=fspec.ocr_hint)
                del roi_bgr
                fields[fspec.id] = evaluate_ocr_field(fspec, ocr_res, journey.thresholds)
            pm.ocr_ms = (time.perf_counter() - t0) * 1000.0

            # Liberar imagen completa de pagina antes de persistir/guardar
            del bgr
            bgr = None

            # 6. Evaluacion global de la cedula (inicializar categorias manuales siempre en False)
            t0 = time.perf_counter()
            manual_cats = {
                col.upper(): False
                for col in journey.comment_classification.categories
            }
            cedula = CedulaResult(
                batch_id=batch_id,
                page_index=page_idx,
                page_number=page_idx + 1,
                pdf_path=str(pdf_path),
                page_hash=page_hash,
                journey_id=journey.id,
                fields=fields,
                manual_categories=manual_cats,
                categories_reviewed=False,
            )

            # Si hubo duplicado de pagina con politica 'warn', forzar revision humana
            if prior_page and dup_policy == "warn":
                cedula.status = CedulaStatus.PENDING_REVIEW
                # Marcar aviso sin corromper los campos reconocidos
                cedula.fields["_duplicado"] = FieldResult(
                    field_id="_duplicado",
                    column="",
                    label="Posible página duplicada",
                    recognition_type="AUTO",
                    value="",
                    raw_value=f"Folio previo {prior_page[0].get('folio') or 'N/D'}",
                    confidence=0.0,
                    status=FieldStatus.LOW_CONFIDENCE,
                    reason=(
                        f"Esta página coincide con una ya capturada el {prior_page[0]['recorded_at']} "
                        "(confirma si deseas volver a guardarla)."
                    ),
                    required=True,
                )
            else:
                cc = journey.comment_classification
                cedula.evaluate_status(
                    comment_column=cc.comment_column or "AD",
                    require_comment_classification=(
                        cc.enabled and cc.require_classification_when_comment_present
                    ),
                )
            pm.confidence_ms = (time.perf_counter() - t0) * 1000.0

            # 7. Persistencia SQLite + Guardado automatico si es CONFIABLE
            t0 = time.perf_counter()
            self.store.upsert_page_result(cedula)

            if cedula.status == CedulaStatus.CONFIDENT:
                try:
                    saved = excel_manager.append_cedulas([cedula], operator_name=operator_name)
                    if saved:
                        _, folio_str, excel_row = saved[0]
                        cedula.folio = folio_str
                        cedula.excel_row = excel_row
                        cedula.excel_save_status = ExcelSaveStatus.AUTO_SAVED
                        self.store.mark_page_saved(
                            batch_id=batch_id,
                            page_index=page_idx,
                            save_status=ExcelSaveStatus.AUTO_SAVED,
                            folio=folio_str,
                            excel_row=excel_row,
                            pdf_sha256=pdf_sha256,
                            page_sha256=page_hash,
                            pdf_filename=pdf_path.name,
                            page_number=page_idx + 1,
                            journey_id=journey.id,
                            excel_path=str(excel_path),
                        )
                except Exception as save_exc:
                    log.error(
                        "Error al guardar automaticamente pagina %d en Excel: %s",
                        page_idx + 1,
                        save_exc,
                    )
                    cedula.excel_save_status = ExcelSaveStatus.SAVE_ERROR
                    cedula.status = CedulaStatus.PENDING_REVIEW
                    cedula.error_message = f"Error al guardar en Excel: {save_exc}"
                    self.store.mark_page_save_error(batch_id, page_idx, str(save_exc))

            pm.save_ms = (time.perf_counter() - t0) * 1000.0
            pm.total_ms = (time.perf_counter() - t_page_start) * 1000.0
            cedula.timings_ms = pm.to_dict()
            self.store.upsert_page_result(cedula)
            return cedula, pm, False

        except Exception as exc:
            log.error("Error de procesamiento en pagina %d: %s", page_idx + 1, exc)
            log.debug("Traza pagina %d:\n%s", page_idx + 1, traceback.format_exc())
            pm.total_ms = (time.perf_counter() - t_page_start) * 1000.0
            err_cedula = CedulaResult(
                batch_id=batch_id,
                page_index=page_idx,
                page_number=page_idx + 1,
                pdf_path=str(pdf_path),
                page_hash="",
                journey_id=journey.id,
                status=CedulaStatus.PROCESSING_ERROR,
                excel_save_status=ExcelSaveStatus.NOT_SAVED,
                error_message=str(exc),
                timings_ms=pm.to_dict(),
            )
            self.store.upsert_page_result(err_cedula)
            return err_cedula, pm, False
        finally:
            if mask is not None:
                del mask
            if bgr is not None:
                del bgr
            # Vaciar cache interno de imagenes decodificadas de PyMuPDF tras cada pagina
            try:
                fitz.TOOLS.store_shrink(100)
            except Exception:
                pass

    # --- Operaciones de Revision Humana y Confirmacion ---

    def apply_correction(
        self,
        cedula: CedulaResult,
        field_id: str,
        new_value: str,
        journey: JourneyConfig,
    ) -> FieldResult:
        """Guarda correccion manual en memoria y en SQLite sin perder campos confiables."""
        fr = cedula.apply_manual_correction(field_id, new_value)
        cc = journey.comment_classification
        cedula.evaluate_status(
            comment_column=cc.comment_column or "AD",
            require_comment_classification=(
                cc.enabled and cc.require_classification_when_comment_present
            ),
        )
        self.store.upsert_page_result(cedula)
        return fr

    def apply_manual_categories(
        self,
        cedula: CedulaResult,
        categories: Dict[str, bool],
        journey: JourneyConfig,
        reviewed: bool = True,
    ) -> None:
        """Registra clasificacion manual multiple (AG-AN) en SQLite."""
        cedula.manual_categories = {k.upper(): bool(v) for k, v in categories.items()}
        cedula.categories_reviewed = bool(reviewed)
        cc = journey.comment_classification
        cedula.evaluate_status(
            comment_column=cc.comment_column or "AD",
            require_comment_classification=(
                cc.enabled and cc.require_classification_when_comment_present
            ),
        )
        self.store.upsert_page_result(cedula)

    def confirm_pending_cedulas(
        self,
        batch_id: str,
        cedulas: List[CedulaResult],
        excel_path: Path,
        journey: JourneyConfig,
        operator_name: str = "",
        excel_manager: Optional[ExcelManager] = None,
    ) -> Dict[str, object]:
        """Guarda en Excel las cedulas pendientes revisadas al pulsar CONFIRMAR CAPTURA.

        Reglas obligatorias garantizadas:
        - Nunca reinserta cedulas ya guardadas automaticamente.
        - Exige que no queden campos dudosos sin revisar ni comentarios sin clasificar.
        - Si ocurre error durante el guardado, conserva el estado en SQLite para recuperacion.
        """
        batch = self.store.get_batch(batch_id)
        if not batch:
            raise ValueError(f"Lote '{batch_id}' no encontrado en SQLite")

        pending = [
            c
            for c in cedulas
            if not c.is_saved_to_excel and c.status != CedulaStatus.PROCESSING_ERROR
        ]

        if not pending:
            self.store.update_batch_status(batch_id, "COMPLETED")
            return {"saved_count": 0, "skipped_already_saved": sum(1 for c in cedulas if c.is_saved_to_excel), "folios": []}

        # Validar que todas las pendientes fueron revisadas y comentarios clasificados
        cc = journey.comment_classification
        unready: List[str] = []
        for c in pending:
            # Limpiar aviso informativo _duplicado si el usuario confirmo
            dubious = [f for f in c.dubious_fields() if f.field_id != "_duplicado"]
            if dubious:
                names = ", ".join(f.label for f in dubious)
                unready.append(f"Página {c.page_number:02d}: faltan campos por revisar ({names})")
            if cc.enabled and cc.require_classification_when_comment_present:
                if c.needs_comment_classification(cc.comment_column or "AD", True):
                    unready.append(
                        f"Página {c.page_number:02d}: falta clasificación manual de comentario (AG-AN)"
                    )

        if unready:
            raise ValueError(
                "Aún hay cédulas pendientes de completar antes de confirmar:\n- "
                + "\n- ".join(unready)
            )

        # Remover pseudo-campo de aviso de duplicado antes de mapear a Excel
        for c in pending:
            c.fields.pop("_duplicado", None)
            c.error_message = None

        mgr = excel_manager or ExcelManager(
            excel_path=Path(excel_path),
            journey=journey,
            backups_dir=self.settings.resolved_backups_dir,
            store=self.store,
        )
        effective_operator = self._resolve_operator_name(journey, operator_name)

        try:
            assignments = mgr.append_cedulas(pending, operator_name=effective_operator)
        except Exception as exc:
            log.error("Error durante CONFIRMAR CAPTURA en lote %s: %s", batch_id, exc)
            for c in pending:
                c.excel_save_status = ExcelSaveStatus.SAVE_ERROR
                self.store.mark_page_save_error(batch_id, c.page_index, str(exc))
            self.store.update_batch_status(batch_id, "AWAITING_REVIEW")
            raise

        pdf_sha256 = batch["pdf_sha256"]
        pdf_name = Path(batch["pdf_path"]).name
        folios: List[str] = []
        for c, folio_str, excel_row in assignments:
            c.folio = folio_str
            c.excel_row = excel_row
            c.status = CedulaStatus.CONFIDENT
            c.excel_save_status = ExcelSaveStatus.CONFIRMED_SAVED
            folios.append(folio_str)
            self.store.mark_page_saved(
                batch_id=batch_id,
                page_index=c.page_index,
                save_status=ExcelSaveStatus.CONFIRMED_SAVED,
                folio=folio_str,
                excel_row=excel_row,
                pdf_sha256=pdf_sha256,
                page_sha256=c.page_hash,
                pdf_filename=pdf_name,
                page_number=c.page_number,
                journey_id=journey.id,
                excel_path=str(excel_path),
            )

        self.store.update_batch_status(batch_id, "COMPLETED")
        return {
            "saved_count": len(assignments),
            "skipped_already_saved": sum(
                1 for c in cedulas if c.excel_save_status == ExcelSaveStatus.AUTO_SAVED
            ),
            "folios": folios,
        }

    def cancel_pending_batch(self, batch_id: str) -> None:
        """Cancela la confirmacion sin guardar en Excel las cedulas pendientes."""
        self.store.update_batch_status(batch_id, "CANCELLED")
        log.info("Lote %s cancelado antes de confirmar pendientes.", batch_id)

    def resume_batch(self, batch_id: str) -> Tuple[Dict[str, object], List[CedulaResult]]:
        """Recupera un lote desde SQLite sin duplicar cedulas ya guardadas."""
        batch = self.store.get_batch(batch_id)
        if not batch:
            raise ValueError(f"Lote '{batch_id}' no existe en la base de datos.")
        cedulas = self.store.load_batch_cedulas(batch_id)
        return batch, cedulas
