"""Persistencia temporal con SQLite para recuperacion de sesiones y control de duplicados."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import config
from .logger import get_logger
from .models import (
    CedulaResult,
    CedulaStatus,
    ExcelSaveStatus,
    FieldResult,
)

log = get_logger("persistence")


def compute_file_sha256(path: Path, chunk_size: int = 65536) -> str:
    """Calcula SHA-256 por bloques sin cargar todo el archivo en RAM."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def compute_bytes_sha256(data: bytes) -> str:
    """Calcula SHA-256 de una pagina o buffer de imagen."""
    return hashlib.sha256(data).hexdigest()


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    journey_id TEXT NOT NULL,
    journey_name TEXT NOT NULL,
    excel_path TEXT NOT NULL,
    pdf_path TEXT NOT NULL,
    pdf_sha256 TEXT NOT NULL,
    pdf_size_bytes INTEGER NOT NULL DEFAULT 0,
    total_pages INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'IN_PROGRESS',
    operator_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT,
    metrics_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    page_index INTEGER NOT NULL,
    page_number INTEGER NOT NULL,
    page_sha256 TEXT NOT NULL,
    cedula_status TEXT NOT NULL,
    excel_save_status TEXT NOT NULL,
    folio TEXT,
    excel_row INTEGER,
    fields_json TEXT NOT NULL,
    manual_corrections_json TEXT NOT NULL DEFAULT '{}',
    manual_categories_json TEXT NOT NULL DEFAULT '{}',
    categories_reviewed INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    timings_json TEXT NOT NULL DEFAULT '{}',
    processed_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(batch_id, page_index),
    FOREIGN KEY(batch_id) REFERENCES batches(batch_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS processed_fingerprints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pdf_sha256 TEXT NOT NULL,
    page_sha256 TEXT NOT NULL,
    pdf_filename TEXT NOT NULL,
    page_number INTEGER NOT NULL,
    journey_id TEXT NOT NULL,
    excel_path TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    folio TEXT,
    excel_save_status TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_fp_pdf ON processed_fingerprints(pdf_sha256, excel_path);
CREATE INDEX IF NOT EXISTS idx_fp_page ON processed_fingerprints(page_sha256, excel_path);
CREATE INDEX IF NOT EXISTS idx_pages_batch ON pages(batch_id, page_index);

CREATE TABLE IF NOT EXISTS folio_counters (
    scope_key TEXT PRIMARY KEY,
    last_folio INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class SessionStore:
    """Repositorio SQLite local para estado de lotes, correcciones y duplicados.

    Nunca almacena imagenes completas de paginas en SQLite; el PDF original
    es siempre la fuente bajo demanda.
    """

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path or config.DEFAULT_DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    # --- Lotes ---

    def create_batch(
        self,
        journey_id: str,
        journey_name: str,
        excel_path: Path,
        pdf_path: Path,
        pdf_sha256: str,
        total_pages: int,
        operator_name: str = "",
        batch_id: Optional[str] = None,
    ) -> str:
        bid = batch_id or str(uuid.uuid4())
        now = _now()
        size_bytes = pdf_path.stat().st_size if pdf_path.exists() else 0
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO batches (
                    batch_id, journey_id, journey_name, excel_path, pdf_path,
                    pdf_sha256, pdf_size_bytes, total_pages, status, operator_name,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'IN_PROGRESS', ?, ?, ?)
                """,
                (
                    bid,
                    journey_id,
                    journey_name,
                    str(excel_path),
                    str(pdf_path),
                    pdf_sha256,
                    size_bytes,
                    int(total_pages),
                    operator_name,
                    now,
                    now,
                ),
            )
        log.info("Lote creado en SQLite: %s (%d paginas)", bid, total_pages)
        return bid

    def update_batch_status(
        self,
        batch_id: str,
        status: str,
        metrics: Optional[Dict[str, Any]] = None,
    ) -> None:
        now = _now()
        completed_at = now if status in ("COMPLETED", "CANCELLED", "FAILED") else None
        with self._connect() as conn:
            if metrics is not None:
                conn.execute(
                    """
                    UPDATE batches
                    SET status = ?, updated_at = ?, completed_at = COALESCE(?, completed_at),
                        metrics_json = ?
                    WHERE batch_id = ?
                    """,
                    (status, now, completed_at, json.dumps(metrics, ensure_ascii=False), batch_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE batches
                    SET status = ?, updated_at = ?, completed_at = COALESCE(?, completed_at)
                    WHERE batch_id = ?
                    """,
                    (status, now, completed_at, batch_id),
                )

    def get_batch(self, batch_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM batches WHERE batch_id = ?", (batch_id,)
            ).fetchone()
            return dict(row) if row else None

    def get_recoverable_batches(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Lista sesiones interrumpidas o pendientes de confirmacion."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT b.*,
                    (SELECT COUNT(*) FROM pages p WHERE p.batch_id = b.batch_id) AS processed_count,
                    (SELECT COUNT(*) FROM pages p WHERE p.batch_id = b.batch_id
                     AND p.excel_save_status IN ('GUARDADO_AUTOMATICO', 'GUARDADO_CONFIRMADO')) AS saved_count,
                    (SELECT COUNT(*) FROM pages p WHERE p.batch_id = b.batch_id
                     AND p.excel_save_status NOT IN ('GUARDADO_AUTOMATICO', 'GUARDADO_CONFIRMADO')) AS pending_count
                FROM batches b
                WHERE b.status IN ('IN_PROGRESS', 'AWAITING_REVIEW')
                ORDER BY b.updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Paginas / Cedulas ---

    def upsert_page_result(
        self,
        cedula: CedulaResult,
        manual_corrections: Optional[Dict[str, Any]] = None,
    ) -> None:
        now = _now()
        fields_payload = {fid: fr.to_dict() for fid, fr in cedula.fields.items()}
        corr_payload = manual_corrections or {
            fid: {"raw": fr.raw_value, "corrected": fr.value}
            for fid, fr in cedula.fields.items()
            if fr.status.value == "MANUALLY_CORRECTED"
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO pages (
                    batch_id, page_index, page_number, page_sha256,
                    cedula_status, excel_save_status, folio, excel_row,
                    fields_json, manual_corrections_json, manual_categories_json,
                    categories_reviewed, error_message, timings_json,
                    processed_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(batch_id, page_index) DO UPDATE SET
                    page_sha256 = excluded.page_sha256,
                    cedula_status = excluded.cedula_status,
                    excel_save_status = excluded.excel_save_status,
                    folio = excluded.folio,
                    excel_row = excluded.excel_row,
                    fields_json = excluded.fields_json,
                    manual_corrections_json = excluded.manual_corrections_json,
                    manual_categories_json = excluded.manual_categories_json,
                    categories_reviewed = excluded.categories_reviewed,
                    error_message = excluded.error_message,
                    timings_json = excluded.timings_json,
                    updated_at = excluded.updated_at
                """,
                (
                    cedula.batch_id,
                    cedula.page_index,
                    cedula.page_number,
                    cedula.page_hash,
                    cedula.status.value,
                    cedula.excel_save_status.value,
                    cedula.folio,
                    cedula.excel_row,
                    json.dumps(fields_payload, ensure_ascii=False),
                    json.dumps(corr_payload, ensure_ascii=False),
                    json.dumps(cedula.manual_categories, ensure_ascii=False),
                    1 if cedula.categories_reviewed else 0,
                    cedula.error_message,
                    json.dumps(cedula.timings_ms, ensure_ascii=False),
                    cedula.processed_at,
                    now,
                ),
            )
            conn.execute(
                "UPDATE batches SET updated_at = ? WHERE batch_id = ?",
                (now, cedula.batch_id),
            )

    def load_batch_cedulas(self, batch_id: str) -> List[CedulaResult]:
        """Recupera todas las cedulas de un lote desde SQLite."""
        batch = self.get_batch(batch_id)
        if not batch:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pages WHERE batch_id = ? ORDER BY page_index ASC",
                (batch_id,),
            ).fetchall()

        cedulas: List[CedulaResult] = []
        for row in rows:
            raw_fields = json.loads(row["fields_json"])
            fields = {
                fid: FieldResult.from_dict(fdata) for fid, fdata in raw_fields.items()
            }
            cedulas.append(
                CedulaResult(
                    batch_id=batch_id,
                    page_index=int(row["page_index"]),
                    page_number=int(row["page_number"]),
                    pdf_path=batch["pdf_path"],
                    page_hash=row["page_sha256"],
                    journey_id=batch["journey_id"],
                    folio=row["folio"],
                    status=CedulaStatus(row["cedula_status"]),
                    excel_save_status=ExcelSaveStatus(row["excel_save_status"]),
                    excel_row=row["excel_row"],
                    fields=fields,
                    manual_categories=json.loads(row["manual_categories_json"] or "{}"),
                    categories_reviewed=bool(row["categories_reviewed"]),
                    error_message=row["error_message"],
                    processed_at=row["processed_at"],
                    timings_ms=json.loads(row["timings_json"] or "{}"),
                )
            )
        return cedulas

    def mark_page_saved(
        self,
        batch_id: str,
        page_index: int,
        save_status: ExcelSaveStatus,
        folio: str,
        excel_row: int,
        pdf_sha256: str,
        page_sha256: str,
        pdf_filename: str,
        page_number: int,
        journey_id: str,
        excel_path: str,
    ) -> None:
        """Marca una cedula como guardada en Excel y registra su huella digital."""
        now = _now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE pages
                SET excel_save_status = ?, folio = ?, excel_row = ?, updated_at = ?
                WHERE batch_id = ? AND page_index = ?
                """,
                (save_status.value, folio, excel_row, now, batch_id, page_index),
            )
            conn.execute(
                """
                INSERT INTO processed_fingerprints (
                    pdf_sha256, page_sha256, pdf_filename, page_number,
                    journey_id, excel_path, batch_id, folio,
                    excel_save_status, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pdf_sha256,
                    page_sha256,
                    pdf_filename,
                    page_number,
                    journey_id,
                    str(excel_path),
                    batch_id,
                    folio,
                    save_status.value,
                    now,
                ),
            )

    def mark_page_save_error(
        self, batch_id: str, page_index: int, error_message: str
    ) -> None:
        now = _now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE pages
                SET excel_save_status = ?, error_message = ?, updated_at = ?
                WHERE batch_id = ? AND page_index = ?
                """,
                (ExcelSaveStatus.SAVE_ERROR.value, error_message, now, batch_id, page_index),
            )

    # --- Duplicados ---

    def find_pdf_duplicates(
        self, pdf_sha256: str, excel_path: Optional[Path] = None
    ) -> List[Dict[str, Any]]:
        """Busca si el PDF ya fue registrado anteriormente."""
        with self._connect() as conn:
            if excel_path is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM batches
                    WHERE pdf_sha256 = ? AND excel_path = ?
                    ORDER BY created_at DESC
                    """,
                    (pdf_sha256, str(excel_path)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM batches WHERE pdf_sha256 = ? ORDER BY created_at DESC",
                    (pdf_sha256,),
                ).fetchall()
            return [dict(r) for r in rows]

    def find_page_duplicates(
        self, page_sha256: str, excel_path: Optional[Path] = None
    ) -> List[Dict[str, Any]]:
        """Busca si una pagina especifica ya fue guardada anteriormente."""
        with self._connect() as conn:
            if excel_path is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM processed_fingerprints
                    WHERE page_sha256 = ? AND excel_path = ?
                    ORDER BY recorded_at DESC
                    """,
                    (page_sha256, str(excel_path)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM processed_fingerprints
                    WHERE page_sha256 = ?
                    ORDER BY recorded_at DESC
                    """,
                    (page_sha256,),
                ).fetchall()
            return [dict(r) for r in rows]

    # --- Contadores de folios ---

    def get_folio_counter(self, scope_key: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT last_folio FROM folio_counters WHERE scope_key = ?",
                (scope_key,),
            ).fetchone()
            return int(row["last_folio"]) if row else 0

    def set_folio_counter(self, scope_key: str, last_folio: int) -> None:
        now = _now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO folio_counters (scope_key, last_folio, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(scope_key) DO UPDATE SET
                    last_folio = CASE
                        WHEN excluded.last_folio > folio_counters.last_folio
                        THEN excluded.last_folio
                        ELSE folio_counters.last_folio
                    END,
                    updated_at = excluded.updated_at
                """,
                (scope_key, int(last_folio), now),
            )
