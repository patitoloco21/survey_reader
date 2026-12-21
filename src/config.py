"""Parametros globales y configuracion persistente de survey_reader V1."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

import cv2

BASE_DIR = Path(__file__).resolve().parent.parent

INPUT_DIR = BASE_DIR / "input"
OUTPUT_DIR = BASE_DIR / "output"
DEBUG_DIR = BASE_DIR / "debug"
LOG_DIR = BASE_DIR / "logs"
CONFIG_DIR = BASE_DIR / "config"
JORNADAS_DIR = CONFIG_DIR / "jornadas"
DATA_DIR = BASE_DIR / "data"
MODELS_DIR = BASE_DIR / "models"
BACKUPS_DIR = BASE_DIR / "backups"
DEFAULT_SCANS_DIR = BASE_DIR / "ESCANEADOS"
APP_SETTINGS_FILE = CONFIG_DIR / "app_settings.json"
DEFAULT_DB_PATH = DATA_DIR / "survey_reader.db"

TEMPLATE_FILE = BASE_DIR / "templates" / "encuesta_v1.json"
EXCEL_FILE = OUTPUT_DIR / "resultados.xlsx"

RENDER_DPI = 200
REVIEW = "REVISAR"
ERROR = "ERROR"


@dataclass
class BlueConfig:
    """Deteccion de tinta azul (compatibilidad con motor OMR existente)."""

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
    """Decision marcada / no marcada / REVISAR para OMR."""

    pad_x_pt: float = 1.0
    pad_y_pt: float = 4.0
    min_ink_ratio: float = 0.006
    strong_ink_ratio: float = 0.030
    multi_mark_min_ratio: float = 0.012
    multi_mark_rel: float = 0.55
    min_confidence: float = 0.45
    margin_weight: float = 0.65
    checkbox_mark_ratio: float = 0.015
    checkbox_weak_ratio: float = 0.005


@dataclass
class AlignmentConfig:
    """Correccion geometrica del escaneo."""

    deskew: bool = True
    max_skew_deg: float = 5.0
    ecc: bool = False
    ecc_iterations: int = 120
    ecc_eps: float = 1e-5


@dataclass
class ConfidenceThresholds:
    """Umbrales configurables de evaluacion de confianza por campo."""

    omr_min_confidence: float = 0.45
    ocr_min_confidence: float = 0.70
    ocr_illegible_confidence: float = 0.35
    ocr_empty_ink_ratio: float = 0.0012
    ocr_min_ink_ratio: float = 0.0025


@dataclass
class AppSettings:
    """Configuracion portable de la aplicacion (sin rutas absolutas fijas)."""

    scans_dir: str = "ESCANEADOS"
    db_path: str = "data/survey_reader.db"
    backups_dir: str = "backups"
    models_dir: str = "models"
    omr_dpi: int = 180
    ocr_dpi: int = 250
    viewer_dpi: int = 180
    ocr_engine: str = "rapidocr"
    ocr_lang: str = "latin"
    max_threads: int = 2
    duplicate_policy: str = "warn"  # warn | skip | allow
    column_af_mode: str = "manual"  # manual | configured_user | default_value
    column_af_value: str = ""
    allow_unverified_capture: bool = False
    gc_interval_pages: int = 5
    viewer_cache_pages: int = 2
    thresholds: ConfidenceThresholds = field(default_factory=ConfidenceThresholds)

    def resolve_path(self, value: str, base_dir: Path = BASE_DIR) -> Path:
        p = Path(value)
        return p if p.is_absolute() else (base_dir / p)

    @property
    def resolved_scans_dir(self) -> Path:
        return self.resolve_path(self.scans_dir)

    @property
    def resolved_db_path(self) -> Path:
        return self.resolve_path(self.db_path)

    @property
    def resolved_backups_dir(self) -> Path:
        return self.resolve_path(self.backups_dir)

    @property
    def resolved_models_dir(self) -> Path:
        return self.resolve_path(self.models_dir)


BLUE = BlueConfig()
DETECTION = DetectionConfig()
ALIGNMENT = AlignmentConfig()
THRESHOLDS = ConfidenceThresholds()


def load_app_settings(path: Optional[Path] = None) -> AppSettings:
    """Carga app_settings.json si existe; devuelve valores por defecto seguros."""
    cfg_path = Path(path or APP_SETTINGS_FILE)
    if not cfg_path.exists():
        return AppSettings()
    with open(cfg_path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    thresholds_raw = raw.pop("thresholds", None) or {}
    known = {f for f in AppSettings.__dataclass_fields__ if f != "thresholds"}
    filtered = {k: v for k, v in raw.items() if k in known}
    t_known = set(ConfidenceThresholds.__dataclass_fields__)
    thresholds = ConfidenceThresholds(
        **{k: v for k, v in thresholds_raw.items() if k in t_known}
    )
    return AppSettings(**filtered, thresholds=thresholds)


def save_app_settings(settings: AppSettings, path: Optional[Path] = None) -> Path:
    """Guarda la configuracion de la aplicacion en JSON legible."""
    cfg_path = Path(path or APP_SETTINGS_FILE)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(asdict(settings), fh, indent=2, ensure_ascii=False)
    return cfg_path


def apply_thread_limits(max_threads: int = 2) -> int:
    """Limita hilos internos de OpenCV y bibliotecas BLAS/OpenMP para controlar CPU."""
    threads = max(1, int(max_threads))
    for var in (
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        os.environ[var] = str(threads)
    try:
        cv2.setNumThreads(threads)
    except Exception:
        pass
    return threads
