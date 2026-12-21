# Benchmarks y Métricas de Rendimiento — `survey_reader` V1

Todas las cifras de este documento corresponden a mediciones reales ejecutadas localmente mediante [tests/benchmark_50pages.py](file:///c:/survey_reader/tests/benchmark_50pages.py) y guardadas en `logs/benchmark_50pages_latest.json`. No se incluyen cifras estimadas ni inventadas.

> **Aviso metodológico (§23):** El benchmark emplea un PDF sintético de 50 páginas (1 página = 1 cédula) con marcas OMR en tinta azul y texto limpio generado por software para medir de forma reproducible consumo de RAM, CPU, estabilidad y tiempos de extremo a extremo. **El 50/50 sintético valida la integración técnica del pipeline y NO representa una medición de precisión real sobre escritura manuscrita humana.**

---

## 1. Entorno de pruebas medido

| Parámetro | Valor real medido |
|---|---|
| **Sistema operativo** | Windows 10/11 x64 (`Windows-10-10.0.26300-SP0`) |
| **Procesador** | `AMD64 Family 25 Model 68 Stepping 1, AuthenticAMD` (12 hilos lógicos) |
| **RAM del sistema** | 15.25 GB totales (2.88 GB disponibles durante el benchmark; ~0.88 GB al inicio del diagnóstico) |
| **Python** | 3.10.8 (`.venv`) |
| **PDF de prueba** | 50 páginas (1 cédula por página), **4,979.1 KB (~4.86 MB)**, JPEG calidad 92 a 180 DPI (simula escaneo de oficina) |
| **Motor OCR** | `RapidOCREngine` — `latin_PP-OCRv5_rec_mobile.onnx` + `PP-OCRv6_det_small.onnx` sobre `onnxruntime 1.23.2` (CPU, sin GPU) |
| **Configuración V1** | `omr_dpi=180`, `ocr_dpi=250` (recorte `clip`), `max_threads=2`, `gc_interval_pages=5`, `fitz.TOOLS.store_shrink(100)` |

---

## 2. Comparativa Antes vs. Después (Lote de 50 páginas)

| Métrica | Antes (Línea base sin optimizar) | Después (`survey_reader` V1 optimizada) | Diferencia |
|---|---:|---:|---:|
| **Estrategia de páginas** | Precarga 50 páginas en RAM a 250 DPI | Secuencial: 1 página a la vez + liberación explícita | Sin retención de lote |
| **Control de hilos CPU** | Sin límite (12 hilos OpenCV) | Limitado a 2 hilos (`OpenCV` + `ONNX` + `BLAS`) | Contención eliminada |
| **Estrategia OCR** | Detector completo (`use_det=True`) en todas las ROIs (incl. vacías) | Omite ROIs vacías + recorte ajustado + `use_det=False` en 1 línea | ~37× menos tiempo OCR |
| **RAM inicial del proceso** | 143.95 MB | 78.98 MB (96.05 MB tras cargar RapidOCR: **+17.07 MB**) | Carga única ligera |
| **RAM máxima (Peak RSS)** | **1,251.98 MB** | **148.46 MB** | **−88.1% (−1,103.52 MB)** |
| **RAM al terminar** | 432.51 MB | **143.77 MB** | **−66.8%** |
| **Promedio RAM págs. 1–10 vs. 41–50** | +1,091.09 MB al precargar | `142.98 MB` → `146.40 MB` (**+3.42 MB**) | **Sin fuga de memoria** |
| **Tiempo promedio por página** | 3,986.51 ms/pág | **541.20 ms/pág** | **7.37× más rápido** |
| **Tiempo total (50 páginas)** | 199.33 s *(proyectado desde muestra de 10 págs.)* | **28.92 s** *(medido completo en 50/50 págs.)* | **6.89× más rápido** |
| **CPU promedio del proceso** | Hilos sin tope | **107.3%** (~1.07 de 12 hilos = **8.9% CPU del sistema**) | Uso controlado |
| **Resultados sintéticos** | — | 50/50 procesadas, 50/50 auto-guardadas, 0 errores, OMR 50/50, OCR 50/50 | Estable |

---

## 3. Desglose de tiempos por componente (V1 Optimizada — 50 páginas)

| Etapa del pipeline | Tiempo promedio / página | Tiempo total (50 págs.) | % del tiempo por página |
|---|---:|---:|---:|
| Renderizado PDF (`180 DPI`) | 51.84 ms | 2,592.0 ms | 9.6% |
| Alineación geométrica (`deskew`) | 108.73 ms | 5,436.5 ms | 20.1% |
| Reconocimiento OMR (`blue_mask` + `evaluate`) | 99.11 ms | 4,955.7 ms | 18.3% |
| Reconocimiento OCR (`RapidOCR` en ROIs activas) | 99.30 ms | 4,965.0 ms | 18.3% |
| Guardado atómico Excel + SQLite | 164.75 ms | 8,237.5 ms | 30.4% |
| Confianza, huellas y control de ciclo | 17.47 ms | 873.5 ms | 3.2% |
| **Total por página** | **541.20 ms** | **28.92 s (pared)** | **100%** |

---

## 4. Curva de estabilidad de RAM (50 páginas consecutivas)

Muestra de RSS medido al finalizar cada página (MB):
- Páginas 1–5: `144.02, 140.03, 144.89, 144.96, 140.37`
- Páginas 11–15: `145.16, 145.23, 140.69, 141.76, 145.36`
- Páginas 26–30: `141.74, 146.20, 146.27, 146.50, 146.72`
- Páginas 46–50: `143.56, 148.45, 148.46, 143.82, 143.77`

La memoria permanece completamente acotada entre **140 MB y 148.5 MB** durante todo el lote gracias a la combinación de procesamiento secuencial, `fitz.TOOLS.store_shrink(100)`, `del` explícito de matrices OpenCV y `gc.collect()` cada 5 páginas.
