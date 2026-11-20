"""Parametros globales del sistema."""
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

INPUT_DIR = BASE_DIR / "input"
OUTPUT_DIR = BASE_DIR / "output"
DEBUG_DIR = BASE_DIR / "debug"
LOG_DIR = BASE_DIR / "logs"
TEMPLATE_FILE = BASE_DIR / "templates" / "encuesta_v1.json"
EXCEL_FILE = OUTPUT_DIR / "resultados.xlsx"

RENDER_DPI = 200
REVIEW = "REVISAR"
ERROR = "ERROR"


@dataclass
class BlueConfig:
    """Deteccion de tinta azul."""
    hsv_lower: tuple = (90, 55, 35)
    hsv_upper: tuple = (140, 255, 255)
    dark_delta_r: int = 22
    dark_delta_g: int = 12
    dark_min_blue: int = 35
    min_saturation: int = 45
    open_kernel_pt: float = 0.9
    close_kernel_pt: float = 1.8
    min_blob_area_pt2: float = 1.2


@dataclass
class DetectionConfig:
    """Decision marcada / no marcada / REVISAR."""
    pad_x_pt: float = 1.0
    pad_y_pt: float = 4.0
    min_ink_ratio: float = 0.006
    strong_ink_ratio: float = 0.030
    multi_mark_min_ratio: float = 0.012
    multi_mark_rel: float = 0.55
    min_confidence: float = 0.45
    margin_weight: float = 0.65


@dataclass
class AlignmentConfig:
    """Correccion geometrica del escaneo."""
    deskew: bool = True
    max_skew_deg: float = 5.0
    ecc: bool = False
    ecc_iterations: int = 120
    ecc_eps: float = 1e-5


BLUE = BlueConfig()
DETECTION = DetectionConfig()
ALIGNMENT = AlignmentConfig()