"""Aplicacion de escritorio principal de survey_reader V1 (Tkinter/ttk).

Flujo guiado para personas sin conocimientos tecnicos:
1. Seleccionar archivo Excel -> identifica jornada automaticamente y valida estructura.
2. Seleccionar archivo PDF desde ESCANEADOS (ruta configurable).
3. Procesamiento secuencial en 1 hilo trabajador con guardado automatico de confiables.
4. Revision humana con visor original y boton CONFIRMAR CAPTURA.
"""
from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional

from .. import config
from ..excel_manager import ExcelManager
from ..journey_config import ExcelInspectionResult, JourneyConfig, JourneyRegistry
from ..logger import get_logger
from ..models import (
    BatchSummary,
    CedulaResult,
    CedulaStatus,
    ExcelSaveStatus,
    REVIEW_NOTIFICATION,
)
from ..pdf_reader import page_count
from ..persistence import SessionStore
from ..pipeline import BatchProcessor, UnverifiedJourneyError
from .review_panel import ReviewPanel

log = get_logger("ui.app")


class SurveyReaderApp(tk.Tk):
    """Ventana principal de escritorio desacoplada de la logica de reconocimiento."""

    def __init__(self, settings: Optional[config.AppSettings] = None):
        super().__init__()
        self.title("Survey Reader V1 — Captura Inteligente de Cédulas")
        self.geometry("1240x780")
        self.minsize(1020, 660)

        self.settings = settings or config.load_app_settings()
        config.apply_thread_limits(self.settings.max_threads)
        self.registry = JourneyRegistry()
        self.store = SessionStore(self.settings.resolved_db_path)
        self.processor = BatchProcessor(settings=self.settings, store=self.store)

        self._excel_path: Optional[Path] = None
        self._pdf_path: Optional[Path] = None
        self._inspection: Optional[ExcelInspectionResult] = None
        self._journey: Optional[JourneyConfig] = None
        self._current_batch_id: Optional[str] = None
        self._current_cedulas: List[CedulaResult] = []
        self._current_summary: Optional[BatchSummary] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._cancel_event = threading.Event()

        self._build_ui()
        self._check_recoverable_sessions()

    def _build_ui(self) -> None:
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=6, pady=6)

        self.tab_capture = ttk.Frame(self.notebook)
        self.tab_review = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_capture, text="1. Selección y Procesamiento")
        self.notebook.add(self.tab_review, text="2. Revisión Humana y Confirmación")

        self._build_capture_tab()
        self._build_review_tab()

    def _build_capture_tab(self) -> None:
        pad = {"padx": 10, "pady": 6}

        # Paso 1: Excel
        step1 = ttk.Labelframe(self.tab_capture, text="Paso 1 — Selecciona el archivo Excel de la jornada")
        step1.pack(fill="x", **pad)

        row1 = ttk.Frame(step1)
        row1.pack(fill="x", padx=8, pady=6)
        ttk.Button(row1, text="Seleccionar Excel...", command=self._pick_excel).pack(side="left")
        self._excel_var = tk.StringVar(value="Ningún archivo seleccionado")
        ttk.Label(row1, textvariable=self._excel_var, font=("Segoe UI", 9, "bold")).pack(
            side="left", padx=10
        )

        row1b = ttk.Frame(step1)
        row1b.pack(fill="x", padx=8, pady=(0, 6))
        self._journey_var = tk.StringVar(value="Jornada identificada: —")
        ttk.Label(row1b, textvariable=self._journey_var, foreground="#1f4e78").pack(side="left")

        ttk.Label(row1b, text="   Jornada manual (solo si no se detecta):").pack(side="left", padx=(14, 4))
        self._manual_journey_var = tk.StringVar(value="")
        self._journey_combo = ttk.Combobox(
            row1b,
            textvariable=self._manual_journey_var,
            values=[j.name for j in self.registry.list_journeys()],
            state="readonly",
            width=34,
        )
        self._journey_combo.pack(side="left")
        self._journey_combo.bind("<<ComboboxSelected>>", self._on_manual_journey_selected)

        self._excel_notes_var = tk.StringVar(value="")
        ttk.Label(
            step1,
            textvariable=self._excel_notes_var,
            foreground="#7a4c00",
            wraplength=1120,
        ).pack(anchor="w", padx=8, pady=(0, 6))

        # Paso 2: PDF + Parametros de sesion
        step2 = ttk.Labelframe(self.tab_capture, text="Paso 2 — Selecciona el archivo PDF escaneado (carpeta ESCANEADOS)")
        step2.pack(fill="x", **pad)

        row2 = ttk.Frame(step2)
        row2.pack(fill="x", padx=8, pady=6)
        ttk.Button(row2, text="Seleccionar PDF...", command=self._pick_pdf).pack(side="left")
        self._pdf_var = tk.StringVar(value="Ningún PDF seleccionado")
        ttk.Label(row2, textvariable=self._pdf_var, font=("Segoe UI", 9, "bold")).pack(
            side="left", padx=10
        )
        self._pages_var = tk.StringVar(value="Total de páginas: 0")
        ttk.Label(row2, textvariable=self._pages_var).pack(side="right", padx=8)

        row2b = ttk.Frame(step2)
        row2b.pack(fill="x", padx=8, pady=(0, 6))
        ttk.Label(row2b, text="Carpeta ESCANEADOS:").pack(side="left")
        self._scans_dir_var = tk.StringVar(value=str(self.settings.resolved_scans_dir))
        ttk.Entry(row2b, textvariable=self._scans_dir_var, width=42).pack(side="left", padx=6)
        ttk.Button(row2b, text="Cambiar...", command=self._pick_scans_dir).pack(side="left")

        ttk.Label(row2b, text="   Persona que captura (Col AF):").pack(side="left", padx=(14, 4))
        self._operator_var = tk.StringVar(value=self.settings.column_af_value)
        ttk.Entry(row2b, textvariable=self._operator_var, width=26).pack(side="left")

        # Paso 3: Acciones y progreso
        step3 = ttk.Labelframe(self.tab_capture, text="Paso 3 — Procesamiento del lote (1 página = 1 cédula)")
        step3.pack(fill="both", expand=True, **pad)

        btn_row = ttk.Frame(step3)
        btn_row.pack(fill="x", padx=8, pady=6)
        self.btn_start = ttk.Button(
            btn_row, text="Iniciar procesamiento", command=self._start_processing
        )
        self.btn_start.pack(side="left", padx=4)
        self.btn_cancel = ttk.Button(
            btn_row, text="Detener", command=self._cancel_processing, state="disabled"
        )
        self.btn_cancel.pack(side="left", padx=4)
        self.btn_resume = ttk.Button(
            btn_row, text="Recuperar sesión pendiente...", command=self._open_recovery_dialog
        )
        self.btn_resume.pack(side="right", padx=4)

        self.progress = ttk.Progressbar(step3, orient="horizontal", mode="determinate")
        self.progress.pack(fill="x", padx=8, pady=4)

        # Indicadores claros
        stats = ttk.Frame(step3)
        stats.pack(fill="x", padx=8, pady=6)
        self._stat_vars: Dict[str, tk.StringVar] = {}
        labels = [
            ("processed", "Procesadas: 0"),
            ("auto_saved", "Capturadas automáticamente: 0"),
            ("pending", "Pendientes de revisión: 0"),
            ("errors", "Errores: 0"),
            ("confirm_state", "Estado de confirmación: En espera"),
        ]
        for key, init_text in labels:
            v = tk.StringVar(value=init_text)
            self._stat_vars[key] = v
            ttk.Label(stats, textvariable=v, font=("Segoe UI", 9, "bold")).pack(
                side="left", padx=12
            )

        # Panel de avisos amigables al usuario (sin trazas tecnicas)
        ttk.Label(step3, text="Avisos y notificaciones de captura:").pack(
            anchor="w", padx=8, pady=(4, 0)
        )
        log_frame = ttk.Frame(step3)
        log_frame.pack(fill="both", expand=True, padx=8, pady=(2, 8))
        self.notice_text = tk.Text(
            log_frame, height=12, state="disabled", wrap="word", font=("Segoe UI", 9)
        )
        nscroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.notice_text.yview)
        self.notice_text.configure(yscrollcommand=nscroll.set)
        self.notice_text.pack(side="left", fill="both", expand=True)
        nscroll.pack(side="right", fill="y")

    def _build_review_tab(self) -> None:
        self.review_panel = ReviewPanel(
            self.tab_review,
            on_save_field=self._on_review_save_field,
            on_save_categories=self._on_review_save_categories,
            on_confirm_all=self._on_confirm_capture,
            on_cancel_review=self._on_cancel_pending_review,
            viewer_dpi=self.settings.viewer_dpi,
            viewer_cache_pages=self.settings.viewer_cache_pages,
        )
        self.review_panel.pack(fill="both", expand=True)

    # --- Helpers de UI ---

    def _append_notice(self, message: str) -> None:
        self.notice_text.configure(state="normal")
        self.notice_text.insert("end", message + "\n")
        self.notice_text.see("end")
        self.notice_text.configure(state="disabled")

    def _update_counters(
        self,
        processed: int,
        auto_saved: int,
        pending: int,
        errors: int,
        confirm_state: str,
    ) -> None:
        self._stat_vars["processed"].set(f"Procesadas: {processed}")
        self._stat_vars["auto_saved"].set(f"Capturadas automáticamente: {auto_saved}")
        self._stat_vars["pending"].set(f"Pendientes de revisión: {pending}")
        self._stat_vars["errors"].set(f"Errores: {errors}")
        self._stat_vars["confirm_state"].set(f"Estado de confirmación: {confirm_state}")

    # --- Paso 1: Excel ---

    def _pick_excel(self) -> None:
        path = filedialog.askopenfilename(
            title="Selecciona el archivo Excel de la jornada",
            filetypes=[("Libros de Excel", "*.xlsx *.xlsm"), ("Todos los archivos", "*.*")],
        )
        if not path:
            return
        self._load_excel(Path(path))

    def _load_excel(self, path: Path, journey_override: Optional[JourneyConfig] = None) -> None:
        self._excel_path = path
        self._excel_var.set(str(path))
        inspection = self.registry.inspect_excel(path, journey_override=journey_override)
        self._inspection = inspection
        self._journey = inspection.detected_journey

        if inspection.errors:
            self._journey_var.set("Jornada identificada: No identificada automáticamente")
            self._excel_notes_var.set(" | ".join(inspection.errors))
            self._append_notice(f"Excel '{path.name}': " + " ".join(inspection.errors))
            return

        assert self._journey is not None
        self._journey_var.set(
            f"Jornada identificada: {self._journey.name} | "
            f"Hoja: '{self._journey.sheet_name}' | "
            f"Siguiente fila: {inspection.next_available_row}"
        )
        self._manual_journey_var.set(self._journey.name)
        notes = " ".join(inspection.warnings) if inspection.warnings else "Estructura compatible verificada."
        self._excel_notes_var.set(notes)
        self._append_notice(
            f"Excel cargado: {path.name} -> {self._journey.name} "
            f"(hoja '{self._journey.sheet_name}', siguiente fila {inspection.next_available_row})."
        )

    def _on_manual_journey_selected(self, _event=None) -> None:
        name = self._manual_journey_var.get()
        chosen = next((j for j in self.registry.list_journeys() if j.name == name), None)
        if chosen and self._excel_path:
            self._load_excel(self._excel_path, journey_override=chosen)

    # --- Paso 2: PDF ---

    def _pick_scans_dir(self) -> None:
        folder = filedialog.askdirectory(
            title="Selecciona la carpeta ESCANEADOS",
            initialdir=str(self.settings.resolved_scans_dir),
        )
        if folder:
            self._scans_dir_var.set(folder)
            self.settings.scans_dir = folder
            config.save_app_settings(self.settings)

    def _pick_pdf(self) -> None:
        initial = Path(self._scans_dir_var.get())
        if not initial.exists():
            initial = config.BASE_DIR
        path = filedialog.askopenfilename(
            title="Selecciona el PDF escaneado a procesar",
            initialdir=str(initial),
            filetypes=[("Documentos PDF", "*.pdf"), ("Todos los archivos", "*.*")],
        )
        if not path:
            return
        pdf_path = Path(path)
        try:
            total = page_count(pdf_path)
        except Exception as exc:
            log.error("Error leyendo PDF %s: %s", pdf_path, exc)
            messagebox.showerror(
                "No se pudo abrir el PDF",
                "El archivo PDF no se pudo leer o está protegido con contraseña. "
                "Revisa el archivo e intenta de nuevo.",
            )
            return

        self._pdf_path = pdf_path
        self._pdf_var.set(pdf_path.name)
        self._pages_var.set(f"Total de páginas (cédulas): {total}")
        self._append_notice(f"PDF seleccionado: {pdf_path.name} ({total} páginas).")

    # --- Paso 3: Procesamiento ---

    def _start_processing(self) -> None:
        if self._excel_path is None or self._journey is None:
            messagebox.showwarning(
                "Falta información",
                "Primero selecciona un archivo Excel con una jornada válida identificada.",
            )
            return
        if self._pdf_path is None:
            messagebox.showwarning(
                "Falta información",
                "Selecciona el archivo PDF escaneado que deseas procesar.",
            )
            return
        if not self._journey.is_capture_ready and not self.settings.allow_unverified_capture:
            messagebox.showwarning(
                "Plantilla pendiente de calibración",
                f"La jornada '{self._journey.name}' aún no tiene todas sus regiones de interés (ROIs) "
                "calibradas contra una cédula real. Por integridad de datos, la captura productiva está bloqueada "
                "hasta completar la calibración.",
            )
            return

        self._cancel_event.clear()
        self.btn_start.configure(state="disabled")
        self.btn_cancel.configure(state="normal")
        self.progress.configure(value=0, maximum=100)
        self._update_counters(0, 0, 0, 0, "Procesando...")
        self._append_notice("Iniciando procesamiento secuencial página por página...")

        operator = self._operator_var.get().strip()
        excel_path = self._excel_path
        pdf_path = self._pdf_path
        journey = self._journey

        def worker() -> None:
            try:
                counts = {"processed": 0, "auto_saved": 0, "pending": 0, "errors": 0}

                def on_progress(done: int, total: int, cedula: CedulaResult) -> None:
                    counts["processed"] += 1
                    if cedula.excel_save_status == ExcelSaveStatus.AUTO_SAVED:
                        counts["auto_saved"] += 1
                    elif cedula.status == CedulaStatus.PROCESSING_ERROR:
                        counts["errors"] += 1
                    else:
                        counts["pending"] += 1
                    pct = (done / float(max(1, total))) * 100.0
                    self.after(
                        0,
                        lambda: (
                            self.progress.configure(value=pct),
                            self._update_counters(
                                counts["processed"],
                                counts["auto_saved"],
                                counts["pending"],
                                counts["errors"],
                                "Procesando...",
                            ),
                        ),
                    )

                def on_review(cedula: CedulaResult, notes: List[Dict[str, str]]) -> None:
                    lines = [f"{REVIEW_NOTIFICATION} — Cédula página {cedula.page_number:02d}:"]
                    for n in notes:
                        lines.append(f"   • Campo: {n['field']} — Motivo: {n['reason']}")
                    if not notes:
                        lines.append("   • Requiere clasificación manual de comentario (AG–AN).")
                    msg = "\n".join(lines)
                    self.after(0, lambda m=msg: self._append_notice(m))

                summary, cedulas = self.processor.process_pdf_batch(
                    excel_path=excel_path,
                    pdf_path=pdf_path,
                    journey=journey,
                    operator_name=operator,
                    on_progress=on_progress,
                    on_review_needed=on_review,
                    cancel_event=self._cancel_event,
                )
                self.after(0, lambda: self._on_processing_finished(summary, cedulas))
            except UnverifiedJourneyError as exc:
                self.after(0, lambda e=str(exc): self._on_processing_error(e))
            except Exception as exc:
                log.exception("Error inesperado durante el procesamiento del lote")
                self.after(
                    0,
                    lambda: self._on_processing_error(
                        "Ocurrió un problema durante el procesamiento. "
                        "Se guardó el detalle técnico en el archivo de registro (logs/survey_reader.log)."
                    ),
                )

        self._worker_thread = threading.Thread(target=worker, daemon=True)
        self._worker_thread.start()

    def _cancel_processing(self) -> None:
        self._cancel_event.set()
        self._append_notice("Solicitando detención segura al terminar la página actual...")

    def _on_processing_finished(
        self, summary: BatchSummary, cedulas: List[CedulaResult]
    ) -> None:
        self.btn_start.configure(state="normal")
        self.btn_cancel.configure(state="disabled")
        self._current_batch_id = summary.batch_id
        self._current_cedulas = cedulas
        self._current_summary = summary

        for warn in summary.duplicate_warnings:
            self._append_notice(f"Aviso de duplicado: {warn}")

        confirm_state = (
            "Completado automáticamente"
            if summary.pending_review == 0 and summary.errors == 0
            else "Pendiente de revisión y confirmación"
        )
        self._update_counters(
            summary.processed_pages,
            summary.auto_saved,
            summary.pending_review,
            summary.errors,
            confirm_state,
        )
        self._append_notice(
            f"Lote procesado: {summary.processed_pages} página(s) | "
            f"Automáticas guardadas: {summary.auto_saved} | "
            f"Pendientes de revisión: {summary.pending_review} | Errores: {summary.errors}."
        )

        if self._journey is not None:
            self.review_panel.load_pending(cedulas, self._journey)
        if summary.pending_review > 0:
            self.notebook.select(self.tab_review)

    def _on_processing_error(self, friendly_message: str) -> None:
        self.btn_start.configure(state="normal")
        self.btn_cancel.configure(state="disabled")
        self._update_counters(0, 0, 0, 1, "Detenido con aviso")
        self._append_notice(f"Aviso: {friendly_message}")
        messagebox.showerror("Error en procesamiento", friendly_message)

    # --- Paso 4: Revision humana y CONFIRMAR CAPTURA ---

    def _on_review_save_field(
        self, cedula: CedulaResult, field_id: str, new_value: str
    ) -> None:
        if self._journey is None:
            return
        self.processor.apply_correction(cedula, field_id, new_value, self._journey)

    def _on_review_save_categories(
        self, cedula: CedulaResult, categories: Dict[str, bool], reviewed: bool
    ) -> None:
        if self._journey is None:
            return
        self.processor.apply_manual_categories(
            cedula, categories, self._journey, reviewed=reviewed
        )

    def _on_confirm_capture(self) -> None:
        if not self._current_batch_id or not self._excel_path or not self._journey:
            messagebox.showinfo("Sin lote activo", "No hay cédulas pendientes para confirmar.")
            return
        try:
            res = self.processor.confirm_pending_cedulas(
                batch_id=self._current_batch_id,
                cedulas=self._current_cedulas,
                excel_path=self._excel_path,
                journey=self._journey,
                operator_name=self._operator_var.get().strip(),
            )
        except ValueError as val_exc:
            messagebox.showwarning("Faltan campos por revisar", str(val_exc))
            return
        except Exception as exc:
            log.exception("Fallo al guardar pendientes en Excel durante CONFIRMAR CAPTURA")
            messagebox.showerror(
                "Error al guardar en Excel",
                "No se pudieron guardar las cédulas pendientes (verifica que el archivo Excel no esté abierto "
                "en otra aplicación). Tus correcciones siguen seguras en la base temporal para reintentar.",
            )
            return

        saved_now = res["saved_count"]
        auto_prev = res["skipped_already_saved"]
        self._append_notice(
            f"CONFIRMAR CAPTURA exitoso: {saved_now} cédula(s) pendiente(s) guardadas en Excel "
            f"({auto_prev} ya habían sido guardadas automáticamente)."
        )
        self._update_counters(
            len(self._current_cedulas),
            int(auto_prev),
            0,
            sum(1 for c in self._current_cedulas if c.status == CedulaStatus.PROCESSING_ERROR),
            "Confirmado y guardado",
        )
        self.review_panel.load_pending(self._current_cedulas, self._journey)
        messagebox.showinfo(
            "Captura confirmada",
            f"Se guardaron {saved_now} cédula(s) revisada(s) en:\n{self._excel_path.name}\n\n"
            f"Cédulas guardadas automáticamente previamente: {auto_prev}\n"
            f"Folios asignados: {', '.join(res['folios']) or 'N/A'}",
        )
        self.notebook.select(self.tab_capture)

    def _on_cancel_pending_review(self) -> None:
        if not self._current_batch_id:
            return
        if not messagebox.askyesno(
            "Cancelar pendientes",
            "¿Deseas cancelar el guardado de las cédulas pendientes?\n"
            "Las cédulas confiables ya guardadas automáticamente no se modificarán.",
        ):
            return
        self.processor.cancel_pending_batch(self._current_batch_id)
        self._append_notice("Revisión de pendientes cancelada. No se guardaron en Excel.")
        self._update_counters(
            len(self._current_cedulas),
            sum(1 for c in self._current_cedulas if c.excel_save_status == ExcelSaveStatus.AUTO_SAVED),
            0,
            sum(1 for c in self._current_cedulas if c.status == CedulaStatus.PROCESSING_ERROR),
            "Pendientes canceladas",
        )
        self.notebook.select(self.tab_capture)

    # --- Recuperacion de sesiones interrumpidas ---

    def _check_recoverable_sessions(self) -> None:
        pending_batches = self.store.get_recoverable_batches(limit=5)
        if pending_batches:
            self._append_notice(
                f"Se detectaron {len(pending_batches)} sesión(es) anterior(es) con cédulas "
                "pendientes de revisión. Puedes retomarla con 'Recuperar sesión pendiente...'."
            )

    def _open_recovery_dialog(self) -> None:
        batches = self.store.get_recoverable_batches(limit=15)
        if not batches:
            messagebox.showinfo(
                "Recuperar sesión",
                "No existen sesiones interrumpidas o pendientes de confirmación.",
            )
            return

        dlg = tk.Toplevel(self)
        dlg.title("Recuperar sesión pendiente")
        dlg.geometry("760x320")
        dlg.transient(self)
        dlg.grab_set()

        ttk.Label(
            dlg,
            text="Selecciona una sesión para continuar la revisión sin duplicar cédulas ya guardadas:",
        ).pack(anchor="w", padx=10, pady=8)

        lb = tk.Listbox(dlg, font=("Segoe UI", 9))
        lb.pack(fill="both", expand=True, padx=10, pady=4)
        for b in batches:
            lb.insert(
                "end",
                f"[{b['updated_at']}] {b['journey_name']} | PDF: {Path(b['pdf_path']).name} | "
                f"Guardadas: {b['saved_count']} | Pendientes: {b['pending_count']}",
            )

        def do_resume() -> None:
            sel = lb.curselection()
            if not sel:
                return
            chosen = batches[int(sel[0])]
            batch_meta, cedulas = self.processor.resume_batch(chosen["batch_id"])
            journey = self.registry.get(batch_meta["journey_id"])
            if journey is None:
                messagebox.showerror(
                    "Jornada no encontrada",
                    f"No se encontró la configuración de la jornada '{batch_meta['journey_id']}'.",
                )
                return
            self._excel_path = Path(batch_meta["excel_path"])
            self._pdf_path = Path(batch_meta["pdf_path"])
            self._journey = journey
            self._current_batch_id = chosen["batch_id"]
            self._current_cedulas = cedulas
            self._excel_var.set(str(self._excel_path))
            self._pdf_var.set(self._pdf_path.name)
            self._journey_var.set(f"Jornada recuperada: {journey.name}")
            self._operator_var.set(batch_meta.get("operator_name", ""))
            self.review_panel.load_pending(cedulas, journey)
            self._append_notice(
                f"Sesión recuperada ({chosen['batch_id'][:8]}): "
                f"{len(cedulas)} cédula(s) cargadas desde SQLite."
            )
            dlg.destroy()
            self.notebook.select(self.tab_review)

        btns = ttk.Frame(dlg)
        btns.pack(fill="x", padx=10, pady=8)
        ttk.Button(btns, text="Recuperar seleccionada", command=do_resume).pack(side="right", padx=4)
        ttk.Button(btns, text="Cerrar", command=dlg.destroy).pack(side="right", padx=4)


def launch_gui() -> int:
    app = SurveyReaderApp()
    app.mainloop()
    return 0
