"""Repositorios: plantillas en JSON (faciles de compartir) y lotes en SQLite."""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from dataclasses import asdict
from pathlib import Path
from typing import List, Optional

from ...domain.models import (
    Batch,
    BatchState,
    ExcelMapping,
    ExtractedField,
    ExtractionStatus,
    FieldType,
    MarkOption,
    PageResult,
    Template,
    TemplateField,
)
from ...ports import BatchRepository, TemplateRepository


# ---------------- Mapeo dict <-> dominio ----------------
def template_from_dict(d: dict) -> Template:
    fields = []
    for f in d.get("fields", []):
        fields.append(
            TemplateField(
                key=f["key"],
                label=f.get("label", f["key"]),
                type=FieldType(f.get("type", "text")),
                roi=tuple(f["roi"]) if f.get("roi") else None,
                excel_column=f.get("excel_column") or None,
                hint=f.get("hint", ""),
                options=list(f.get("options", [])),
                mark_options=[MarkOption(o["label"], tuple(o["roi"])) for o in f.get("mark_options", [])],
                constant_value=str(f.get("constant_value", "")),
                required=bool(f.get("required", False)),
            )
        )
    excel = d.get("excel")
    return Template(
        id=d["id"],
        name=d.get("name", d["id"]),
        description=d.get("description", ""),
        sample_pdf=d.get("sample_pdf"),
        fields=fields,
        excel=ExcelMapping(
            workbook_id=excel["workbook_id"],
            file_name=excel.get("file_name", ""),
            sheet=excel.get("sheet", ""),
            header_row=int(excel.get("header_row", 1)),
            start_row=int(excel.get("start_row", 2)),
            headers=dict(excel.get("headers") or {}),
        ) if excel and excel.get("workbook_id") else None,
    )


def template_to_dict(t: Template) -> dict:
    d = asdict(t)
    for f in d["fields"]:
        f["type"] = f["type"].value if hasattr(f["type"], "value") else f["type"]
    return d


def batch_to_dict(b: Batch) -> dict:
    d = asdict(b)
    d["state"] = b.state.value
    for p in d["pages"]:
        for f in p["fields"].values():
            f["status"] = f["status"].value if hasattr(f["status"], "value") else f["status"]
    return d


def batch_from_dict(d: dict) -> Batch:
    pages = [
        PageResult(
            page_index=p["page_index"],
            fields={
                k: ExtractedField(**{**v, "status": ExtractionStatus(v["status"])})
                for k, v in p["fields"].items()
            },
        )
        for p in d.get("pages", [])
    ]
    return Batch(**{**d, "state": BatchState(d["state"]), "pages": pages})


# ---------------- Implementaciones ----------------
_SAFE_ID = re.compile(r"^[a-zA-Z0-9_\-]+$")


class JsonTemplateRepository(TemplateRepository):
    def __init__(self, directory: Path):
        self._dir = directory
        self._dir.mkdir(parents=True, exist_ok=True)

    def _path(self, template_id: str) -> Path:
        if not _SAFE_ID.match(template_id):
            raise ValueError("Identificador de plantilla invalido")
        return self._dir / f"{template_id}.json"

    def list(self) -> List[Template]:
        out = []
        for p in sorted(self._dir.glob("*.json")):
            try:
                out.append(template_from_dict(json.loads(p.read_text(encoding="utf-8"))))
            except (ValueError, KeyError):
                continue
        return out

    def get(self, template_id: str) -> Optional[Template]:
        p = self._path(template_id)
        if not p.exists():
            return None
        return template_from_dict(json.loads(p.read_text(encoding="utf-8")))

    def save(self, template: Template) -> None:
        p = self._path(template.id)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(template_to_dict(template), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)  # escritura atomica

    def delete(self, template_id: str) -> bool:
        p = self._path(template_id)
        if p.exists():
            p.unlink()
            return True
        return False


class SqliteBatchRepository(BatchRepository):
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS batches (id TEXT PRIMARY KEY, created_at TEXT, data TEXT)"
            )
            self._conn.commit()

    def save(self, batch: Batch) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO batches (id, created_at, data) VALUES (?, ?, ?)",
                (batch.id, batch.created_at, json.dumps(batch_to_dict(batch), ensure_ascii=False)),
            )
            self._conn.commit()

    def get(self, batch_id: str) -> Optional[Batch]:
        with self._lock:
            row = self._conn.execute("SELECT data FROM batches WHERE id = ?", (batch_id,)).fetchone()
        return batch_from_dict(json.loads(row[0])) if row else None

    def list(self) -> List[Batch]:
        with self._lock:
            rows = self._conn.execute("SELECT data FROM batches ORDER BY created_at DESC").fetchall()
        return [batch_from_dict(json.loads(r[0])) for r in rows]
