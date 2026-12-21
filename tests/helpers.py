"""Generadores de PDFs y Excels sinteticos para pruebas funcionales y benchmarks.

NOTA: Los datos sinteticos validan el pipeline completo (OMR, OCR local, confianza,
SQLite, Excel y rendimiento), pero NO sustituyen la calibracion ni medicion de
precision con cedulas manuscritas reales escaneadas.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

import cv2
import numpy as np
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
import pymupdf as fitz

from src import config
from src.journey_config import (
    ColumnAFConfig,
    CommentClassificationConfig,
    FieldSpec,
    FolioConfig,
    JourneyConfig,
    OMROptionSpec,
)
from src.models import COMMENT_CATEGORIES, FieldType


def build_synthetic_journey(
    journey_id: str = "jornada_sintetica_v1",
    name: str = "Jornada Sintética de Prueba",
    sheet_name: str = "Captura Jornada",
    start_row: int = 4,
    folio_policy: str = "por_archivo",
    as_integer_folio: bool = True,
) -> JourneyConfig:
    """Crea una jornada calibrada sintetica con campos OMR, checkbox y OCR."""
    fields = [
        FieldSpec(id="folio", column="A", label="Folio", type=FieldType.AUTO_FOLIO, required=True),
        FieldSpec(
            id="tipo_jornada",
            column="B",
            label="Tipo de jornada",
            type=FieldType.CONSTANT,
            constant_value=name,
            required=True,
        ),
        FieldSpec(
            id="dependencia_organizadora",
            column="C",
            label="Dependencia organizadora",
            type=FieldType.CONSTANT,
            constant_value="SEMA",
            required=True,
        ),
        FieldSpec(
            id="lugar",
            column="D",
            label="Lugar",
            type=FieldType.OCR,
            ocr_roi=(80.0, 95.0, 260.0, 36.0),
            ocr_hint="text",
            required=True,
        ),
        FieldSpec(
            id="edad",
            column="F",
            label="Edad",
            type=FieldType.OCR,
            ocr_roi=(400.0, 95.0, 90.0, 36.0),
            ocr_hint="integer",
            required=True,
            validation={"min_int": 1, "max_int": 120},
        ),
        FieldSpec(
            id="sexo",
            column="H",
            label="Sexo",
            type=FieldType.OMR,
            omr_mode="single",
            required=True,
            allowed_values=["Hombre", "Mujer"],
            omr_options=[
                OMROptionSpec("Hombre", (100.0, 175.0, 90.0, 28.0)),
                OMROptionSpec("Mujer", (220.0, 175.0, 90.0, 28.0)),
            ],
        ),
        FieldSpec(
            id="calificacion_trato",
            column="J",
            label="Calificación del trato",
            type=FieldType.OMR,
            omr_mode="single",
            required=True,
            allowed_values=["BUENO", "REGULAR", "MALO"],
            omr_options=[
                OMROptionSpec("BUENO", (100.0, 240.0, 90.0, 28.0)),
                OMROptionSpec("REGULAR", (220.0, 240.0, 90.0, 28.0)),
                OMROptionSpec("MALO", (340.0, 240.0, 90.0, 28.0)),
            ],
        ),
        FieldSpec(
            id="beneficio_economico",
            column="T",
            label="Beneficio económico",
            type=FieldType.OMR,
            omr_mode="checkbox",
            checkbox_true_value="SÍ",
            checkbox_false_value="NO",
            required=True,
            allowed_values=["SÍ", "NO"],
            omr_options=[OMROptionSpec("SÍ", (100.0, 310.0, 34.0, 28.0))],
        ),
        FieldSpec(
            id="comentarios_sugerencias",
            column="AD",
            label="Comentarios y sugerencias",
            type=FieldType.OCR,
            ocr_roi=(80.0, 390.0, 440.0, 44.0),
            ocr_hint="comment",
            required=False,
        ),
        FieldSpec(
            id="persona_captura",
            column="AF",
            label="Persona que realizó la captura",
            type=FieldType.CONFIGURABLE,
            required=False,
        ),
    ]

    return JourneyConfig(
        id=journey_id,
        name=name,
        verified=True,
        excel_headers_verified=True,
        rois_verified=True,
        verification_notes=["Configuracion sintetica para pruebas automatizadas."],
        sheet_name=sheet_name,
        header_row=2,
        header_rows=[1, 2, 3],
        start_row=start_row,
        expected_headers={
            "A": "Folio",
            "B": "Tipo de Jornada",
            "C": "Dependencia organizadora",
            "D": "Lugar",
            "F": "Edad",
            "H": "Sexo",
            "J": "Trato",
            "T": "Economico",
            "AD": "Comentarios y sugerencias",
            "AF": "Capturo",
        },
        min_header_match_ratio=0.70,
        ref_width=612.0,
        ref_height=792.0,
        pages_per_cedula=1,
        reference_pdf=None,
        constants={"B": name, "C": "SEMA"},
        folio=FolioConfig(
            column="A",
            policy=folio_policy,
            zero_pad=2,
            as_integer=as_integer_folio,
            start_number=1,
            enabled=True,
        ),
        column_af=ColumnAFConfig(column="AF", mode="manual", default_value=""),
        comment_classification=CommentClassificationConfig(
            enabled=True,
            comment_column="AD",
            require_classification_when_comment_present=True,
            mark_value=1,
            categories=dict(COMMENT_CATEGORIES),
        ),
        fields=fields,
        thresholds=config.ConfidenceThresholds(
            omr_min_confidence=0.45,
            ocr_min_confidence=0.65,
            ocr_illegible_confidence=0.35,
            ocr_empty_ink_ratio=0.0012,
            ocr_min_ink_ratio=0.0025,
        ),
        blue_cfg=config.BLUE,
        detection_cfg=config.DETECTION,
        alignment_cfg=config.AlignmentConfig(deskew=True, ecc=False),
    )


def create_synthetic_excel(
    path: Path,
    sheet_name: str = "Captura Jornada",
    existing_rows: int = 0,
    extra_sheet_formula: bool = True,
) -> Path:
    """Crea un libro Excel de pruebas con encabezados en filas 1-3, estilos y formulas."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name

    headers_r2 = {
        "A": "Folio",
        "B": "Tipo de Jornada",
        "C": "Dependencia organizadora",
        "D": "Lugar",
        "E": "Fecha",
        "F": "Edad",
        "G": "Servicio Recibido",
        "H": "Sexo",
        "I": "Dependencia responsable",
        "J": "Trato",
        "T": "Economico",
        "AD": "Comentarios y sugerencias",
        "AF": "Capturo",
        "AG": "Todo bien",
        "AH": "Orientación",
        "AI": "Sugerencia",
        "AJ": "Queja",
        "AK": "Equipo y material",
        "AL": "Felicitación",
        "AM": "Infraestructura",
        "AN": "Personal",
    }
    hdr_fill = PatternFill("solid", fgColor="1F4E78")
    hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    data_fill = PatternFill("solid", fgColor="F2F6FC")
    data_font = Font(name="Calibri", size=10, bold=False, color="111111")
    thin = Side(style="thin", color="CCCCCC")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    for col_letter, title in headers_r2.items():
        c = ws[f"{col_letter}2"]
        c.value = title
        c.fill = hdr_fill
        c.font = hdr_font
        c.alignment = Alignment(horizontal="center")

    # Estilo plantilla en fila 4
    for col_letter in headers_r2:
        c = ws[f"{col_letter}4"]
        c.fill = data_fill
        c.font = data_font
        c.border = border

    for i in range(existing_rows):
        r = 4 + i
        ws[f"A{r}"] = i + 1
        ws[f"B{r}"] = "Jornada Sintética de Prueba"
        ws[f"C{r}"] = "SEMA"
        ws[f"D{r}"] = f"Colonia Previa {i + 1}"
        ws[f"F{r}"] = 30 + i
        ws[f"H{r}"] = "Mujer"
        ws[f"J{r}"] = "BUENO"
        ws[f"T{r}"] = "SÍ"
        for col_letter in headers_r2:
            ws[f"{col_letter}{r}"].fill = data_fill
            ws[f"{col_letter}{r}"].font = data_font
            ws[f"{col_letter}{r}"].border = border

    if extra_sheet_formula:
        ws2 = wb.create_sheet("Resumen")
        ws2["A1"] = "Total capturas"
        ws2["B1"] = f"=COUNTA('{sheet_name}'!A4:A200)"

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    wb.close()
    return path


def _draw_blue_mark(img: np.ndarray, roi_pt: tuple, scale: float, strength: str = "full") -> None:
    x, y, w, h = roi_pt
    x0, y0 = int(round(x * scale)), int(round(y * scale))
    x1, y1 = int(round((x + w) * scale)), int(round((y + h) * scale))
    blue_bgr = (210, 60, 20)
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    if strength == "full":
        thick = max(4, int(round(3.0 * scale)))
        cv2.line(img, (x0 + 8, y0 + 6), (x1 - 8, y1 - 6), blue_bgr, thick, cv2.LINE_AA)
        cv2.line(img, (x0 + 8, y1 - 6), (x1 - 8, y0 + 6), blue_bgr, thick, cv2.LINE_AA)
    elif strength == "weak":
        cv2.circle(img, (cx, cy), max(2, int(round(1.5 * scale))), blue_bgr, -1)


def _draw_scribble(img: np.ndarray, roi_pt: tuple, scale: float) -> None:
    """Dibuja garabato denso ilegible (tinta visible, texto no reconocible)."""
    x, y, w, h = roi_pt
    x0, y0 = int(round((x + 6) * scale)), int(round((y + 6) * scale))
    x1, y1 = int(round((x + w - 6) * scale)), int(round((y + h - 6) * scale))
    pts = []
    steps = 28
    for i in range(steps):
        px = int(x0 + (x1 - x0) * (i / float(steps - 1)))
        py = y0 + (y1 - y0) // 2 + int(((i % 3) - 1) * (y1 - y0) * 0.35)
        pts.append((px, py))
    for i in range(len(pts) - 1):
        cv2.line(img, pts[i], pts[i + 1], (150, 35, 15), max(3, int(round(2.0 * scale))))


def create_synthetic_pdf(
    pdf_path: Path,
    pages_spec: List[Dict[str, object]],
    render_dpi: int = 180,
    image_format: str = ".png",
) -> Path:
    """Genera un PDF multipagina sintetico (1 pagina = 1 cedula) con marcas OMR y texto."""
    scale = render_dpi / 72.0
    w_px = int(round(612.0 * scale))
    h_px = int(round(792.0 * scale))

    doc = fitz.open()
    try:
        for idx, spec in enumerate(pages_spec):
            img = np.full((h_px, w_px, 3), 255, dtype=np.uint8)

            # Lineas horizontales de tabla para que deskew funcione de forma realista
            for ly in (60, 150, 220, 290, 370, 460):
                y_px = int(round(ly * scale))
                cv2.line(img, (int(40 * scale), y_px), (int(570 * scale), y_px), (60, 60, 60), 2)

            # Cajas de campos OMR y OCR
            boxes = [
                (80, 95, 260, 36),
                (400, 95, 90, 36),
                (100, 175, 90, 28),
                (220, 175, 90, 28),
                (100, 240, 90, 28),
                (220, 240, 90, 28),
                (340, 240, 90, 28),
                (100, 310, 34, 28),
                (80, 390, 440, 44),
            ]
            for bx, by, bw, bh in boxes:
                cv2.rectangle(
                    img,
                    (int(bx * scale), int(by * scale)),
                    (int((bx + bw) * scale), int((by + bh) * scale)),
                    (180, 180, 180),
                    1,
                )

            # Texto de Lugar (OCR)
            lugar = spec.get("lugar", f"Colonia Centro {idx + 1}")
            if lugar == "__SCRIBBLE__":
                _draw_scribble(img, (80, 95, 260, 36), scale)
            elif lugar:
                cv2.putText(
                    img,
                    str(lugar),
                    (int(88 * scale), int(121 * scale)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.75 * (scale / 2.5),
                    (40, 30, 30),
                    2,
                    cv2.LINE_AA,
                )

            # Edad (OCR)
            edad = spec.get("edad", "34")
            if edad == "__SCRIBBLE__":
                _draw_scribble(img, (400, 95, 90, 36), scale)
            elif edad:
                cv2.putText(
                    img,
                    str(edad),
                    (int(418 * scale), int(121 * scale)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.85 * (scale / 2.5),
                    (40, 30, 30),
                    2,
                    cv2.LINE_AA,
                )

            # Sexo (OMR)
            sexo_marks = spec.get("sexo", ["Mujer"])
            sexo_rois = {"Hombre": (100, 175, 90, 28), "Mujer": (220, 175, 90, 28)}
            for label in sexo_marks:
                if label in sexo_rois:
                    _draw_blue_mark(img, sexo_rois[label], scale, spec.get("sexo_strength", "full"))

            # Trato (OMR)
            trato_marks = spec.get("trato", ["BUENO"])
            trato_rois = {
                "BUENO": (100, 240, 90, 28),
                "REGULAR": (220, 240, 90, 28),
                "MALO": (340, 240, 90, 28),
            }
            for label in trato_marks:
                if label in trato_rois:
                    _draw_blue_mark(img, trato_rois[label], scale, spec.get("trato_strength", "full"))

            # Beneficio economico (checkbox OMR)
            if spec.get("beneficio_economico", True):
                _draw_blue_mark(img, (100, 310, 34, 28), scale, "full")

            # Comentario (OCR)
            comment = spec.get("comentario", "")
            if comment == "__SCRIBBLE__":
                _draw_scribble(img, (80, 390, 440, 44), scale)
            elif comment:
                cv2.putText(
                    img,
                    str(comment),
                    (int(88 * scale), int(420 * scale)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.70 * (scale / 2.5),
                    (35, 35, 35),
                    2,
                    cv2.LINE_AA,
                )

            # Inclinacion opcional para probar deskew
            skew_deg = float(spec.get("skew_deg", 0.0))
            if abs(skew_deg) > 0.01:
                m = cv2.getRotationMatrix2D((w_px / 2.0, h_px / 2.0), skew_deg, 1.0)
                img = cv2.warpAffine(
                    img, m, (w_px, h_px), borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255)
                )

            # Insertar pagina como imagen embebida en el PDF
            if image_format.lower() in (".jpg", ".jpeg"):
                ok, encoded = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])
            else:
                ok, encoded = cv2.imencode(".png", img)
            assert ok
            page = doc.new_page(width=612.0, height=792.0)
            page.insert_image(page.rect, stream=encoded.tobytes())

        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(pdf_path), deflate=True)
    finally:
        doc.close()
    return pdf_path
