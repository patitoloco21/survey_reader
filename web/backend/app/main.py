"""Punto de entrada web.

Ejecutar desde la raiz del repo:
    .venv\\Scripts\\python.exe -m uvicorn web.backend.app.main:app --reload
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from .api.routes import router
from .core.settings import WEB_DIR

app = FastAPI(title="Survey Reader Web", version="1.0.0")
app.include_router(router)
app.mount("/app", StaticFiles(directory=str(WEB_DIR / "frontend"), html=True), name="frontend")


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/app/")
