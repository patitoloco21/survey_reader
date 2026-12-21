"""Pantalla de revision humana para cedulas pendientes y clasificacion manual AG-AN."""
from __future__ import annotations

from pathlib import Path
from tkinter import messagebox, ttk
import tkinter as tk
from typing import Callable, Dict, List, Optional

from ..journey_config import JourneyConfig
from ..models import (
    COMMENT_CATEGORIES,
    CedulaResult,
    CedulaStatus,
    FieldResult,
    REVIEW_NOTIFICATION,
)
from .document_viewer import DocumentViewer


class ReviewPanel(ttk.Frame):
    """Permite revisar cedulas dudosas con visor original, editar solo campos dudosos,
    clasificar comentarios manualmente (AG-AN) y confirmar la captura definitiva.
    """

    def __init__(
        self,
        master,
        on_save_field: Callable[[CedulaResult, str, str], None],
        on_save_categories: Callable[[CedulaResult, Dict[str, bool], bool], None],
        on_confirm_all: Callable[[], None],
        on_cancel_review: Callable[[], None],
        viewer_dpi: int = 180,
        viewer_cache_pages: int = 2,
    ):
        super().__init__(master)
        self.on_save_field = on_save_field
        self.on_save_categories = on_save_categories
        self.on_confirm_all = on_confirm_all
        self.on_cancel_review = on_cancel_review

        self._journey: Optional[JourneyConfig] = None
        self._pending: List[CedulaResult] = []
        self._selected_idx: int = -1
        self._field_vars: Dict[str, tk.StringVar] = {}
        self._cat_vars: Dict[str, tk.BooleanVar] = {}
        self._cat_reviewed_var = tk.BooleanVar(value=False)

        self._build_ui(viewer_dpi, viewer_cache_pages)

    def _build_ui(self, viewer_dpi: int, viewer_cache_pages: int) -> None:
        # Banner superior amigable
        banner = ttk.Frame(self)
        banner.pack(fill="x", padx=8, pady=(6, 4))
        self._banner_var = tk.StringVar(
            value="No hay cédulas pendientes de revisión en este momento."
        )
        ttk.Label(
            banner,
            textvariable=self._banner_var,
            font=("Segoe UI", 10, "bold"),
            foreground="#9C4D00",
        ).pack(side="left")

        # Panel dividido en 3 columnas: lista pendientes | visor PDF | formulario revision
        paned = ttk.PanedWindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=8, pady=4)

        # 1. Lista de cedulas pendientes
        left = ttk.Labelframe(paned, text="Cédulas pendientes", width=210)
        self.listbox = tk.Listbox(left, exportselection=False, width=28, font=("Segoe UI", 9))
        list_scroll = ttk.Scrollbar(left, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=list_scroll.set)
        self.listbox.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)
        list_scroll.pack(side="right", fill="y", pady=4)
        self.listbox.bind("<<ListboxSelect>>", self._on_select_cedula)
        paned.add(left, weight=1)

        # 2. Visor original con zoom y desplazamiento
        center = ttk.Labelframe(paned, text="Página original del PDF (carga bajo demanda)")
        self.viewer = DocumentViewer(
            center, max_cache_pages=viewer_cache_pages, base_dpi=viewer_dpi
        )
        self.viewer.pack(fill="both", expand=True)
        paned.add(center, weight=3)

        # 3. Formulario scrollable de campos dudosos + clasificacion manual AG-AN
        right = ttk.Labelframe(paned, text="Revisión y corrección", width=360)
        self._form_canvas = tk.Canvas(right, highlightthickness=0)
        form_scroll = ttk.Scrollbar(right, orient="vertical", command=self._form_canvas.yview)
        self._form_inner = ttk.Frame(self._form_canvas)
        self._form_inner.bind(
            "<Configure>",
            lambda _e: self._form_canvas.configure(scrollregion=self._form_canvas.bbox("all")),
        )
        self._form_window = self._form_canvas.create_window(
            (0, 0), window=self._form_inner, anchor="nw"
        )
        self._form_canvas.configure(yscrollcommand=form_scroll.set)
        self._form_canvas.bind(
            "<Configure>",
            lambda e: self._form_canvas.itemconfig(self._form_window, width=e.width),
        )
        self._form_canvas.pack(side="left", fill="both", expand=True)
        form_scroll.pack(side="right", fill="y")
        paned.add(right, weight=2)

        # Barra inferior de navegacion y confirmacion
        footer = ttk.Frame(self)
        footer.pack(fill="x", padx=8, pady=(4, 8))

        ttk.Button(footer, text="← Anterior", command=self._prev_cedula).pack(side="left", padx=3)
        ttk.Button(footer, text="Siguiente →", command=self._next_cedula).pack(side="left", padx=3)
        ttk.Button(footer, text="Guardar cambios de esta cédula", command=self._save_current_cedula).pack(
            side="left", padx=12
        )

        ttk.Button(footer, text="Cancelar pendientes", command=self.on_cancel_review).pack(
            side="right", padx=4
        )
        self.confirm_btn = ttk.Button(
            footer,
            text="CONFIRMAR CAPTURA",
            command=self._handle_confirm_click,
        )
        self.confirm_btn.pack(side="right", padx=6)

    def load_pending(self, cedulas: List[CedulaResult], journey: JourneyConfig) -> None:
        self._journey = journey
        self._pending = [
            c
            for c in cedulas
            if not c.is_saved_to_excel and c.status != CedulaStatus.PROCESSING_ERROR
        ]
        self.viewer.clear_cache()
        self._refresh_listbox()
        if self._pending:
            self._banner_var.set(
                f"{REVIEW_NOTIFICATION} Hay {len(self._pending)} cédula(s) pendiente(s) de revisión antes de confirmar."
            )
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_set(0)
            self._show_cedula(0)
        else:
            self._selected_idx = -1
            self._clear_form()
            self._banner_var.set("Todas las cédulas están listas o ya fueron guardadas.")

    def _refresh_listbox(self) -> None:
        self.listbox.delete(0, "end")
        for idx, c in enumerate(self._pending, start=1):
            dub_count = len([f for f in c.dubious_fields() if f.field_id != "_duplicado"])
            needs_cat = bool(
                self._journey
                and self._journey.comment_classification.enabled
                and c.needs_comment_classification(
                    self._journey.comment_classification.comment_column or "AD",
                    self._journey.comment_classification.require_classification_when_comment_present,
                )
            )
            tag = "LISTA" if (dub_count == 0 and not needs_cat) else f"{dub_count} duda(s)"
            if needs_cat:
                tag += " + cat."
            self.listbox.insert("end", f"Cédula #{idx:02d} | Pág {c.page_number:02d} ({tag})")

    def _on_select_cedula(self, _event=None) -> None:
        sel = self.listbox.curselection()
        if not sel:
            return
        idx = int(sel[0])
        if idx != self._selected_idx:
            self._save_current_cedula(silent=True)
            self._show_cedula(idx)

    def _prev_cedula(self) -> None:
        if self._selected_idx > 0:
            self._save_current_cedula(silent=True)
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_set(self._selected_idx - 1)
            self._show_cedula(self._selected_idx - 1)

    def _next_cedula(self) -> None:
        if self._selected_idx + 1 < len(self._pending):
            self._save_current_cedula(silent=True)
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_set(self._selected_idx + 1)
            self._show_cedula(self._selected_idx + 1)

    def _clear_form(self) -> None:
        for w in self._form_inner.winfo_children():
            w.destroy()
        self._field_vars.clear()
        self._cat_vars.clear()

    def _show_cedula(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._pending) or self._journey is None:
            return
        self._selected_idx = idx
        cedula = self._pending[idx]
        self._clear_form()

        # Cargar pagina original bajo demanda en el visor
        dubious = cedula.dubious_fields()
        first_roi = next((f.roi_pt for f in dubious if f.roi_pt is not None), None)
        try:
            self.viewer.load_page(
                Path(cedula.pdf_path),
                cedula.page_index,
                highlight_roi_pt=first_roi,
                ref_width=self._journey.ref_width,
                fit=True,
            )
        except Exception as exc:
            messagebox.showwarning(
                "Visor de página",
                f"No se pudo cargar la imagen original de la página {cedula.page_number:02d}: {exc}",
            )

        # Encabezado de la cedula
        hdr = ttk.Frame(self._form_inner)
        hdr.pack(fill="x", padx=6, pady=(6, 4))
        ttk.Label(
            hdr,
            text=f"Cédula #{idx + 1:02d} — Página original {cedula.page_number:02d}",
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            hdr,
            text=f"Estado actual: {cedula.status.value}",
            foreground="#444444",
        ).pack(anchor="w")

        # Seccion de campos dudosos (UNICOS editables)
        dub_frame = ttk.Labelframe(self._form_inner, text=f"{REVIEW_NOTIFICATION} — Campos a revisar")
        dub_frame.pack(fill="x", padx=6, pady=4)

        if not dubious:
            ttk.Label(
                dub_frame,
                text="Todos los campos de esta cédula ya fueron revisados.",
                foreground="#1b6e1b",
            ).pack(anchor="w", padx=6, pady=6)
        else:
            for fr in dubious:
                self._add_dubious_field_widget(dub_frame, cedula, fr)

        # Seccion de clasificacion manual de comentarios (AG-AN)
        cc = self._journey.comment_classification
        if cc.enabled:
            self._build_comment_section(cedula)

        # Resumen solo lectura de campos confiables conservados
        confident = [
            f
            for f in cedula.fields.values()
            if not f.needs_review and f.field_id != "_duplicado"
        ]
        ok_frame = ttk.Labelframe(
            self._form_inner,
            text=f"Campos confiables conservados ({len(confident)}) — solo lectura",
        )
        ok_frame.pack(fill="x", padx=6, pady=(6, 8))
        for fr in confident:
            row_f = ttk.Frame(ok_frame)
            row_f.pack(fill="x", padx=4, pady=1)
            ttk.Label(
                row_f,
                text=f"[{fr.column}] {fr.label}:",
                font=("Segoe UI", 8, "bold"),
                width=24,
                anchor="w",
            ).pack(side="left")
            ttk.Label(
                row_f,
                text=f"{fr.value or '(vacío)'}  ({fr.status.value})",
                font=("Segoe UI", 8),
                foreground="#2b572b",
            ).pack(side="left", fill="x", expand=True)

    def _add_dubious_field_widget(
        self, parent: ttk.Frame, cedula: CedulaResult, fr: FieldResult
    ) -> None:
        box = ttk.Frame(parent, padding=4)
        box.pack(fill="x", padx=4, pady=3)

        title_row = ttk.Frame(box)
        title_row.pack(fill="x")
        col_prefix = f"[{fr.column}] " if fr.column else ""
        ttk.Label(
            title_row,
            text=f"{col_prefix}{fr.label}",
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left")
        if fr.roi_pt is not None:
            ttk.Button(
                title_row,
                text="Ubicar",
                width=7,
                command=lambda r=fr.roi_pt: self.viewer.set_highlight_roi(r),
            ).pack(side="right")

        ttk.Label(
            box,
            text=(
                f"Motivo: {fr.reason or fr.status.value} | "
                f"Tipo: {fr.recognition_type} | Confianza: {fr.confidence:.2f}"
            ),
            foreground="#a33a00",
            wraplength=310,
            font=("Segoe UI", 8),
        ).pack(anchor="w")

        if fr.raw_value:
            ttk.Label(
                box,
                text=f"Valor original reconocido: «{fr.raw_value}»",
                foreground="#555555",
                font=("Segoe UI", 8, "italic"),
            ).pack(anchor="w")

        if fr.field_id == "_duplicado":
            return

        var = tk.StringVar(value=fr.value or fr.raw_value)
        self._field_vars[fr.field_id] = var

        fspec = self._journey.field_by_id(fr.field_id) if self._journey else None
        allowed = fspec.allowed_values if fspec else []
        if allowed:
            widget = ttk.Combobox(box, textvariable=var, values=allowed, state="normal")
        else:
            widget = ttk.Entry(box, textvariable=var)
        widget.pack(fill="x", pady=(2, 2))
        ttk.Separator(parent, orient="horizontal").pack(fill="x", padx=4, pady=2)

    def _build_comment_section(self, cedula: CedulaResult) -> None:
        assert self._journey is not None
        cc = self._journey.comment_classification
        cat_frame = ttk.Labelframe(
            self._form_inner,
            text="Comentarios (AD) y Clasificación Manual (AG–AN)",
        )
        cat_frame.pack(fill="x", padx=6, pady=4)

        comment_field = None
        if cc.comment_column:
            for f in cedula.fields.values():
                if f.column.upper() == cc.comment_column.upper():
                    comment_field = f
                    break

        if comment_field is not None:
            ttk.Label(
                cat_frame,
                text="Texto reconocido en comentario (AD):",
                font=("Segoe UI", 8, "bold"),
            ).pack(anchor="w", padx=4, pady=(4, 0))
            cvar = self._field_vars.get(comment_field.field_id)
            if cvar is None:
                cvar = tk.StringVar(value=comment_field.value)
                self._field_vars[comment_field.field_id] = cvar
            ttk.Entry(cat_frame, textvariable=cvar).pack(fill="x", padx=4, pady=(2, 4))

        ttk.Label(
            cat_frame,
            text="Selección múltiple manual (ninguna categoría se marca automáticamente):",
            font=("Segoe UI", 8, "italic"),
            foreground="#444444",
            wraplength=310,
        ).pack(anchor="w", padx=4, pady=(2, 2))

        cats = list(cc.categories.items()) if cc.categories else COMMENT_CATEGORIES
        grid_f = ttk.Frame(cat_frame)
        grid_f.pack(fill="x", padx=4, pady=2)
        for i, (col_code, label_txt) in enumerate(cats):
            col_u = col_code.upper()
            bvar = tk.BooleanVar(value=bool(cedula.manual_categories.get(col_u, False)))
            self._cat_vars[col_u] = bvar
            ttk.Checkbutton(
                grid_f,
                text=f"{col_u}: {label_txt}",
                variable=bvar,
            ).grid(row=i // 2, column=i % 2, sticky="w", padx=4, pady=1)

        self._cat_reviewed_var.set(bool(cedula.categories_reviewed))
        ttk.Checkbutton(
            cat_frame,
            text="Confirmo que revisé la clasificación manual de este comentario",
            variable=self._cat_reviewed_var,
        ).pack(anchor="w", padx=4, pady=(4, 4))

    def _save_current_cedula(self, silent: bool = False) -> None:
        if self._selected_idx < 0 or self._selected_idx >= len(self._pending):
            return
        cedula = self._pending[self._selected_idx]

        # Guardar unicamente campos presentes en el formulario de revision
        for fid, var in self._field_vars.items():
            val = var.get().strip()
            fr = cedula.fields.get(fid)
            if fr is None:
                continue
            if fr.needs_review or val != fr.value:
                self.on_save_field(cedula, fid, val)

        # Guardar categorias manuales AG-AN
        if self._cat_vars:
            cats = {col: bool(bvar.get()) for col, bvar in self._cat_vars.items()}
            any_selected = any(cats.values())
            reviewed = bool(self._cat_reviewed_var.get() or any_selected)
            self.on_save_categories(cedula, cats, reviewed)

        self._refresh_listbox()
        self.listbox.selection_clear(0, "end")
        self.listbox.selection_set(self._selected_idx)
        if not silent:
            self._show_cedula(self._selected_idx)

    def _handle_confirm_click(self) -> None:
        self._save_current_cedula(silent=True)
        self.on_confirm_all()
