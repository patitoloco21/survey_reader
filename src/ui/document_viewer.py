"""Visor interactivo de pagina original PDF bajo demanda con zoom, pan y ajuste."""
from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
from tkinter import Canvas, ttk
import tkinter as tk
from typing import Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageTk

from ..pdf_reader import PageImage, render_single_page


class DocumentViewer(ttk.Frame):
    """Visor de paginas PDF con carga bajo demanda y cache acotada en RAM.

    - Carga unicamente la pagina seleccionada desde el PDF original.
    - Soporta Zoom +, Zoom -, Ajustar a pantalla, Pagina completa (100%) y
      desplazamiento arrastrando con el mouse o barras de desplazamiento.
    - Resalta opcionalmente la ROI del campo dudoso seleccionado.
    """

    def __init__(self, master, max_cache_pages: int = 2, base_dpi: int = 180):
        super().__init__(master)
        self.max_cache_pages = max(1, int(max_cache_pages))
        self.base_dpi = int(base_dpi)
        self._cache: "OrderedDict[Tuple[str, int, int], PageImage]" = OrderedDict()

        self._pdf_path: Optional[Path] = None
        self._page_index: Optional[int] = None
        self._current_page: Optional[PageImage] = None
        self._highlight_roi_pt: Optional[Tuple[float, float, float, float]] = None
        self._ref_width: float = 612.0
        self._zoom: float = 1.0
        self._photo: Optional[ImageTk.PhotoImage] = None

        self._build_ui()

    def _build_ui(self) -> None:
        toolbar = ttk.Frame(self)
        toolbar.pack(fill="x", padx=4, pady=(4, 2))

        ttk.Button(toolbar, text="Zoom +", width=8, command=self.zoom_in).pack(side="left", padx=2)
        ttk.Button(toolbar, text="Zoom -", width=8, command=self.zoom_out).pack(side="left", padx=2)
        ttk.Button(toolbar, text="Ajustar", width=9, command=self.fit_to_window).pack(side="left", padx=2)
        ttk.Button(toolbar, text="100%", width=6, command=self.reset_zoom).pack(side="left", padx=2)

        self._zoom_var = tk.StringVar(value="100%")
        ttk.Label(toolbar, textvariable=self._zoom_var, width=8).pack(side="left", padx=6)
        self._info_var = tk.StringVar(value="Sin página cargada")
        ttk.Label(toolbar, textvariable=self._info_var).pack(side="right", padx=6)

        canvas_frame = ttk.Frame(self)
        canvas_frame.pack(fill="both", expand=True, padx=4, pady=4)

        self.canvas = Canvas(canvas_frame, bg="#2b2b2b", highlightthickness=0)
        self.v_scroll = ttk.Scrollbar(canvas_frame, orient="vertical", command=self.canvas.yview)
        self.h_scroll = ttk.Scrollbar(canvas_frame, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self.v_scroll.set, xscrollcommand=self.h_scroll.set)

        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.v_scroll.grid(row=0, column=1, sticky="ns")
        self.h_scroll.grid(row=1, column=0, sticky="ew")
        canvas_frame.rowconfigure(0, weight=1)
        canvas_frame.columnconfigure(0, weight=1)

        # Pan con arrastre del mouse y zoom con rueda + Ctrl
        self.canvas.bind("<ButtonPress-1>", self._on_pan_start)
        self.canvas.bind("<B1-Motion>", self._on_pan_move)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)

    def _on_pan_start(self, event) -> None:
        self.canvas.scan_mark(event.x, event.y)

    def _on_pan_move(self, event) -> None:
        self.canvas.scan_dragto(event.x, event.y, gain=1)

    def _on_mousewheel(self, event) -> None:
        if event.state & 0x0004:  # Ctrl + rueda = zoom
            if event.delta > 0:
                self.zoom_in()
            else:
                self.zoom_out()
        else:
            self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def clear_cache(self) -> None:
        self._cache.clear()
        self._current_page = None
        self._photo = None
        self.canvas.delete("all")
        self._info_var.set("Sin página cargada")

    def _load_page_cached(self, pdf_path: Path, page_index: int, dpi: int) -> PageImage:
        key = (str(pdf_path), page_index, dpi)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        page_img = render_single_page(pdf_path, page_index, dpi=dpi)
        self._cache[key] = page_img
        while len(self._cache) > self.max_cache_pages:
            self._cache.popitem(last=False)
        return page_img

    def load_page(
        self,
        pdf_path: Path,
        page_index: int,
        highlight_roi_pt: Optional[Tuple[float, float, float, float]] = None,
        ref_width: float = 612.0,
        fit: bool = True,
    ) -> None:
        self._pdf_path = Path(pdf_path)
        self._page_index = int(page_index)
        self._highlight_roi_pt = highlight_roi_pt
        self._ref_width = float(ref_width)
        self._current_page = self._load_page_cached(self._pdf_path, self._page_index, self.base_dpi)
        self._info_var.set(f"{self._pdf_path.name} — Página {self._page_index + 1:02d}")
        if fit:
            self.fit_to_window()
        else:
            self._render_canvas()

    def set_highlight_roi(self, roi_pt: Optional[Tuple[float, float, float, float]]) -> None:
        self._highlight_roi_pt = roi_pt
        self._render_canvas()

    def zoom_in(self) -> None:
        self._zoom = min(3.5, self._zoom * 1.25)
        self._maybe_upgrade_dpi()
        self._render_canvas()

    def zoom_out(self) -> None:
        self._zoom = max(0.2, self._zoom / 1.25)
        self._render_canvas()

    def reset_zoom(self) -> None:
        self._zoom = 1.0
        self._render_canvas()

    def fit_to_window(self) -> None:
        if self._current_page is None:
            return
        self.update_idletasks()
        cw = max(200, self.canvas.winfo_width() - 20)
        ch = max(200, self.canvas.winfo_height() - 20)
        img_h, img_w = self._current_page.bgr.shape[:2]
        self._zoom = min(cw / float(img_w), ch / float(img_h), 1.5)
        self._render_canvas()

    def _maybe_upgrade_dpi(self) -> None:
        """Recarga la pagina actual a mayor DPI si el usuario hace zoom fuerte para leer escritura."""
        if (
            self._zoom >= 1.6
            and self._pdf_path is not None
            and self._page_index is not None
            and self._current_page is not None
            and self._current_page.dpi < 280
        ):
            old_w = self._current_page.bgr.shape[1]
            self._current_page = self._load_page_cached(self._pdf_path, self._page_index, 280)
            new_w = self._current_page.bgr.shape[1]
            self._zoom = self._zoom * (old_w / float(new_w))

    def _render_canvas(self) -> None:
        if self._current_page is None:
            return
        bgr = self._current_page.bgr
        img_h, img_w = bgr.shape[:2]
        target_w = max(1, int(round(img_w * self._zoom)))
        target_h = max(1, int(round(img_h * self._zoom)))

        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        if self._highlight_roi_pt is not None:
            scale = (img_w / float(self._current_page.width_pt)) * (
                self._current_page.width_pt / self._ref_width
            )
            x, y, w, h = self._highlight_roi_pt
            p1 = (max(0, int(round(x * scale))), max(0, int(round(y * scale))))
            p2 = (min(img_w - 1, int(round((x + w) * scale))), min(img_h - 1, int(round((y + h) * scale))))
            cv2.rectangle(rgb, p1, p2, (230, 50, 50), max(2, int(round(scale * 1.5))))

        pil_img = Image.fromarray(rgb)
        if target_w != img_w or target_h != img_h:
            resample = Image.Resampling.BILINEAR if target_w < img_w else Image.Resampling.BICUBIC
            pil_img = pil_img.resize((target_w, target_h), resample)

        self._photo = ImageTk.PhotoImage(pil_img)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self._photo)
        self.canvas.configure(scrollregion=(0, 0, target_w, target_h))
        self._zoom_var.set(f"{int(round(self._zoom * 100))}%")
