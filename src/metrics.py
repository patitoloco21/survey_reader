"""Instrumentacion de rendimiento: RAM, CPU y tiempos por etapa sin registrar PII."""
from __future__ import annotations

import os
import platform
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .logger import get_logger

log = get_logger("metrics")

try:
    import psutil  # type: ignore
except ImportError:  # pragma: no cover
    psutil = None


def get_process_rss_mb() -> float:
    """Devuelve memoria fisica residente (RSS) del proceso actual en MB."""
    if psutil is not None:
        try:
            return psutil.Process(os.getpid()).memory_info().rss / (1024.0 * 1024.0)
        except Exception:
            pass
    # Fallback nativo en Windows via Win32 GetProcessMemoryInfo
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb
            ):
                return counters.WorkingSetSize / (1024.0 * 1024.0)
        except Exception:
            pass
    return 0.0


def get_system_ram_gb() -> Dict[str, float]:
    """Devuelve RAM total y disponible del sistema en GB."""
    if psutil is not None:
        try:
            vm = psutil.virtual_memory()
            return {
                "total_gb": round(vm.total / (1024.0**3), 2),
                "available_gb": round(vm.available / (1024.0**3), 2),
            }
        except Exception:
            pass
    return {"total_gb": 0.0, "available_gb": 0.0}


def get_hardware_summary() -> Dict[str, Any]:
    """Recopila caracteristicas tecnicas del entorno para reportes de benchmark."""
    ram = get_system_ram_gb()
    return {
        "os": platform.platform(),
        "python": platform.python_version(),
        "processor": platform.processor() or platform.machine(),
        "logical_cpus": os.cpu_count() or 1,
        "ram_total_gb": ram["total_gb"],
        "ram_available_gb": ram["available_gb"],
    }


@dataclass
class PageMetrics:
    page_number: int
    render_ms: float = 0.0
    alignment_ms: float = 0.0
    omr_ms: float = 0.0
    ocr_ms: float = 0.0
    confidence_ms: float = 0.0
    save_ms: float = 0.0
    total_ms: float = 0.0
    ram_mb: float = 0.0
    cpu_percent: float = 0.0

    def to_dict(self) -> Dict[str, float]:
        return {
            "page_number": self.page_number,
            "render_ms": round(self.render_ms, 2),
            "alignment_ms": round(self.alignment_ms, 2),
            "omr_ms": round(self.omr_ms, 2),
            "ocr_ms": round(self.ocr_ms, 2),
            "confidence_ms": round(self.confidence_ms, 2),
            "save_ms": round(self.save_ms, 2),
            "total_ms": round(self.total_ms, 2),
            "ram_mb": round(self.ram_mb, 2),
            "cpu_percent": round(self.cpu_percent, 1),
        }


@dataclass
class PerformanceTracker:
    """Rastreador de consumo de memoria, CPU y latencias por lote."""

    ram_initial_mb: float = field(default_factory=get_process_rss_mb)
    ram_after_ocr_load_mb: Optional[float] = None
    ram_peak_mb: float = 0.0
    ram_final_mb: float = 0.0
    started_at: float = field(default_factory=time.perf_counter)
    finished_at: Optional[float] = None
    pages: List[PageMetrics] = field(default_factory=list)
    _proc: Any = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self.ram_peak_mb = self.ram_initial_mb
        if psutil is not None:
            try:
                self._proc = psutil.Process(os.getpid())
                self._proc.cpu_percent(interval=None)
            except Exception:
                self._proc = None

    def mark_ocr_loaded(self) -> float:
        rss = get_process_rss_mb()
        self.ram_after_ocr_load_mb = rss
        self.ram_peak_mb = max(self.ram_peak_mb, rss)
        log.info(
            "Metrica RAM tras cargar OCR: %.1f MB (delta: +%.1f MB)",
            rss,
            rss - self.ram_initial_mb,
        )
        return rss

    def sample_cpu_percent(self) -> float:
        if self._proc is not None:
            try:
                return float(self._proc.cpu_percent(interval=None))
            except Exception:
                return 0.0
        return 0.0

    def record_page(self, pm: PageMetrics) -> None:
        rss = get_process_rss_mb()
        pm.ram_mb = rss
        pm.cpu_percent = self.sample_cpu_percent()
        self.ram_peak_mb = max(self.ram_peak_mb, rss)
        self.pages.append(pm)
        log.debug(
            "Metrica pagina %d | total=%.1fms (render=%.1f align=%.1f omr=%.1f ocr=%.1f save=%.1f) | RAM=%.1fMB | CPU=%.1f%%",
            pm.page_number,
            pm.total_ms,
            pm.render_ms,
            pm.alignment_ms,
            pm.omr_ms,
            pm.ocr_ms,
            pm.save_ms,
            pm.ram_mb,
            pm.cpu_percent,
        )

    def finish(self) -> Dict[str, Any]:
        self.finished_at = time.perf_counter()
        self.ram_final_mb = get_process_rss_mb()
        self.ram_peak_mb = max(self.ram_peak_mb, self.ram_final_mb)
        summary = self.summary()
        log.info(
            "Metricas lote | paginas=%d | total=%.2fs | prom=%.1fms/pag | RAM ini=%.1fMB ocr=%s max=%.1fMB fin=%.1fMB",
            summary["pages_count"],
            summary["total_seconds"],
            summary["avg_page_ms"],
            summary["ram_initial_mb"],
            f"{summary['ram_after_ocr_load_mb']:.1f}MB"
            if summary["ram_after_ocr_load_mb"] is not None
            else "N/A",
            summary["ram_peak_mb"],
            summary["ram_final_mb"],
        )
        return summary

    def summary(self) -> Dict[str, Any]:
        n = len(self.pages)
        elapsed = (self.finished_at or time.perf_counter()) - self.started_at
        avg = lambda attr: round(sum(getattr(p, attr) for p in self.pages) / n, 2) if n else 0.0
        total_ms = lambda attr: round(sum(getattr(p, attr) for p in self.pages), 2)
        cpu_vals = [p.cpu_percent for p in self.pages if p.cpu_percent > 0]
        return {
            "pages_count": n,
            "total_seconds": round(elapsed, 3),
            "ram_initial_mb": round(self.ram_initial_mb, 2),
            "ram_after_ocr_load_mb": (
                round(self.ram_after_ocr_load_mb, 2)
                if self.ram_after_ocr_load_mb is not None
                else None
            ),
            "ram_peak_mb": round(self.ram_peak_mb, 2),
            "ram_final_mb": round(self.ram_final_mb, 2),
            "avg_page_ms": avg("total_ms"),
            "avg_render_ms": avg("render_ms"),
            "avg_alignment_ms": avg("alignment_ms"),
            "avg_omr_ms": avg("omr_ms"),
            "avg_ocr_ms": avg("ocr_ms"),
            "avg_save_ms": avg("save_ms"),
            "total_alignment_ms": total_ms("alignment_ms"),
            "total_omr_ms": total_ms("omr_ms"),
            "total_ocr_ms": total_ms("ocr_ms"),
            "avg_cpu_percent": round(sum(cpu_vals) / len(cpu_vals), 1) if cpu_vals else 0.0,
            "per_page_ram_mb": [round(p.ram_mb, 2) for p in self.pages],
        }
