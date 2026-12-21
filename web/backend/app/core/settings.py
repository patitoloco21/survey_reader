"""Configuracion centralizada (12-factor): variables de entorno o archivo .env."""
from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[4]  # raiz del repositorio survey_reader
WEB_DIR = ROOT / "web"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(WEB_DIR / ".env"), env_prefix="SR_", extra="ignore"
    )

    data_dir: Path = WEB_DIR / "data"
    dpi: int = 200
    preview_dpi: int = 110
    max_upload_mb: int = 60

    # OCR local (reutiliza src/ocr)
    ocr_engine: str = "rapidocr"
    ocr_lang: str = "latin"
    ocr_threads: int = 2

    # IA: "none" | "deepseek" | "openai"
    ai_provider: str = "none"
    # "vision": se envia el RECORTE del campo a la IA (fallback a OCR local si falla)
    # "text":   solo se envia el texto leido por el OCR local
    ai_mode: str = "vision"
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    deepseek_vision_model: str = "deepseek-flash"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    openai_vision_model: str = "gpt-4o-mini"

    # Umbrales
    min_confidence: float = 0.6
    mark_threshold: float = 0.04

    @property
    def templates_dir(self) -> Path:
        return self.data_dir / "templates"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def workbooks_dir(self) -> Path:
        return self.data_dir / "workbooks"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "batches.sqlite3"
