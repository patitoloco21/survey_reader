# `survey_reader` V1 — Aplicación Inteligente de Captura de Cédulas

Aplicación de escritorio en Python para automatizar la captura de cédulas escaneadas en archivos PDF multipágina (regla **1 página = 1 cédula**) hacia libros de Excel existentes, combinando **OMR** (casillas marcadas), **Handwriting OCR local** (sin costos ni envío de datos a la nube), **evaluación de confianza por campo**, **revisión humana con visor original** y **persistencia segura en SQLite**.

---

## 1. Requisitos e Instalación

- **Sistema operativo:** Windows 10/11 (x64)
- **Python:** 3.10+ (probado en `Python 3.10.8`)
- **Hardware:** CPU estándar (no requiere GPU); consumo medido en lotes de 50 páginas: **<150 MB de RAM pico**.

### Instalación paso a paso

```powershell
# 1. Crear y activar entorno virtual (si aún no existe)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Instalar dependencias base y de soporte
pip install PyMuPDF opencv-python numpy openpyxl onnxruntime Pillow psutil pytest pyclipper six Shapely PyYAML tqdm omegaconf requests colorlog

# 3. Instalar RapidOCR sin sobrescribir opencv-python (conserva funciones GUI de calibrate_rois.py)
pip install --no-deps rapidocr
```

> **Nota sobre modelos OCR offline:** La primera vez que se inicializa `RapidOCREngine`, descarga los modelos ligeros ONNX PP-OCRv5 Latin Mobile (~15 MB total) en la caché local del paquete. A partir de ese momento, la aplicación opera **100% offline** sin tráfico de red.

---

## 2. Ejecución

### Modo escritorio (interfaz gráfica V1 — recomendado)

```powershell
.\.venv\Scripts\python.exe main.py
```

### Modo línea de comandos V1

```powershell
.\.venv\Scripts\python.exe main.py --cli --excel "ruta\jornada.xlsx" --pdf "ESCANEADOS\lote.pdf" --operator "Nombre Operador"
```

### Modo legado (flujo OMR original sobre `input/*.pdf`)

```powershell
.\.venv\Scripts\python.exe main.py --legacy --no-cell-mapping
```

### Calibración visual de ROIs sobre una cédula real

```powershell
.\.venv\Scripts\python.exe tools/calibrate_rois.py "ESCANEADOS\cedula_real.pdf" --page 1
```

---

## 3. Estructura de carpetas

```text
survey_reader/
├── main.py                              # Punto de entrada unificado (GUI V1 / CLI V1 / Legacy)
├── requirements.txt                     # Dependencias verificadas
├── pytest.ini                           # Configuración de pytest
├── ESCANEADOS/                          # Carpeta predeterminada configurable para PDFs escaneados
├── config/
│   ├── app_settings.json                # Rutas configurables, DPI, hilos, OCR, duplicados, Col AF
│   └── jornadas/
│       ├── bienestar_animal.json        # Jornada de Bienestar Animal (encabezados A-AN verificados; ROIs pendientes)
│       └── encuesta_satisfaccion.json   # Jornada demo calibrada (compatibilidad templates/encuesta_v1.json)
├── src/
│   ├── config.py                        # Configuración global y control de hilos CPU
│   ├── models.py                        # FieldStatus (7 estados), CedulaStatus, CedulaResult, BatchSummary
│   ├── journey_config.py                # Registro multi-jornada, detección desde Excel y validación estructural
│   ├── pdf_reader.py                    # PyMuPDF en memoria, carga bajo demanda y clip ROI de alta resolución
│   ├── alignment.py                     # Deskew Hough y registro fino ECC (conservado)
│   ├── image_processing.py              # Segmentación de tinta azul optimizada en memoria y morfología
│   ├── answer_detector.py               # Detector OMR heurístico original (conservado)
│   ├── omr_engine.py                    # Interfaz modular OMR (opción única + checkbox + evidencia diagnóstica)
│   ├── ocr/                             # Paquete OCR intercambiable (RapidOCR, PaddleOCR, Tesseract, Null)
│   ├── confidence.py                    # Evaluación de confianza por campo y distinción vacío vs ilegible
│   ├── persistence.py                   # SQLite en modo WAL (sesiones, correcciones, huellas, folios)
│   ├── excel_manager.py                 # Gestor único atómico con respaldo y modo OOXML quirúrgico
│   ├── metrics.py                       # Instrumentación de RAM, CPU y tiempos (sin PII)
│   ├── pipeline.py                      # Orquestador secuencial 1 página = 1 cédula
│   └── ui/                              # Interfaz Tkinter/ttk (app.py, review_panel.py, document_viewer.py)
├── templates/                           # Plantillas legadas conservadas
├── tools/calibrate_rois.py              # Herramienta de calibración visual de coordenadas ROI
├── tests/
│   ├── helpers.py                       # Generadores sintéticos para pruebas y benchmark
│   ├── test_functional.py               # 22 pruebas funcionales e integración automatizadas
│   └── benchmark_50pages.py             # Benchmark comparativo real de 50 páginas
└── docs/
    ├── ARQUITECTURA.md                  # Arquitectura detallada y optimización OOXML/memoria
    ├── EVALUACION_OCR.md                # Comparativa de motores OCR y justificación de RapidOCR ONNX
    ├── DUPLICADOS_Y_FOLIOS.md           # Propuestas técnicas y políticas configurables
    └── BENCHMARK_Y_METRICAS.md          # Resultados reales de RAM, CPU y latencia en 50 páginas
```

---

## 4. Flujo principal de uso

1. **Seleccionar el Excel (punto de entrada):** El usuario elige el archivo `.xlsx` de la jornada. `JourneyRegistry` inspecciona sus hojas y encabezados, identifica automáticamente la jornada (sin adivinar en caso de ambigüedad), determina la siguiente fila libre y detecta componentes avanzados (gráficas/validaciones).
2. **Seleccionar el PDF desde `ESCANEADOS`:** El usuario elige manualmente un PDF (no se procesan todos automáticamente). Cada página del PDF se trata como una cédula independiente conservando su número de página original.
3. **Procesamiento secuencial (1 página a la vez):**
   - Si todos los campos obligatorios son confiables (y no requiere clasificación manual de comentario), la cédula se **guarda automáticamente** en el Excel y se registra su folio y estado en SQLite.
   - Si algún campo es dudoso (`LOW_CONFIDENCE`, `ILLEGIBLE`, `UNANSWERED`, `MULTIPLE_MARKS`) o hay comentario por clasificar, los campos confiables se conservan en SQLite, se muestra la notificación **«¡Échale un ojo a esta respuesta!»** indicando página, campo y motivo, y el lote **continúa** sin detenerse.
4. **Revisión humana y `CONFIRMAR CAPTURA`:**
   - La pestaña de revisión carga bajo demanda la página original del PDF con **Zoom +, Zoom −, Ajustar, 100% y desplazamiento (arrastre)**.
   - Solo los campos dudosos son editables; los confiables se muestran como solo lectura.
   - Los comentarios manuscritos (columna `AD`) se clasifican **exclusivamente de forma manual** con selección múltiple en `AG`–`AN` (ninguna categoría se marca automáticamente ni usa análisis de sentimientos/IA).
   - Al pulsar **`CONFIRMAR CAPTURA`**, únicamente las cédulas pendientes revisadas se escriben atómicamente en Excel (las guardadas automáticamente jamás se duplican).

---

## 5. Configuración de jornadas, OMR, OCR y Mapeo Excel

- **Jornadas:** Agregar una nueva jornada consiste únicamente en crear un archivo JSON en `config/jornadas/` (sin modificar el motor principal). Las constantes como `SEMA` y `Jornada de Bienestar Animal` pertenecen únicamente a `bienestar_animal.json`.
- **Validación del Excel real (`ejemplo_de_excel/1. Captura Muestra respaldo.xlsx`):**
  - **Confirmado:** Hoja `Captura Jornada`, encabezados en filas 1–3, datos desde fila 4, columnas `A`–`AN` alineadas con la especificación, categorías `AG`–`AN` almacenan entero `1`, `Valores Permitidos` define los catálogos exactos (`BUENO/REGULAR/MALO`, `CALIDAD/MALA CALIDAD`, `-15 min. / de 15 a 30 min. / + 45 min.`, `SUFICIENTE/REGULAR/INSUFICIENTE`, `SÍ/NO/N/A`).
  - **Inconsistencia detectada en el archivo real:** La celda `J2` tiene el texto `'BUENO'` sobrescribiendo el encabezado de la pregunta 1 (`'Valores Permitidos'!I2`). El detector estructural contempla esta tolerancia.
  - **Protección OOXML:** El libro real contiene 10 gráficas, 3 dibujos, 9 imágenes, 51 fórmulas entre hojas y `x14:dataValidations`, además de `dimension="A1:AN1048453"`. `ExcelManager` detecta esto automáticamente y escribe mediante parcheo OOXML quirúrgico, preservando 100% de las gráficas y validaciones que `openpyxl` normalmente eliminaría.
- **Bloqueo preventivo:** `bienestar_animal.json` mantiene `"rois_verified": false` y `"verified": false` mientras no se calibren las coordenadas ROI con un PDF escaneado real de la cédula física, impidiendo capturas productivas con coordenadas inventadas.

---

## 6. Pruebas y Benchmarks

```powershell
# Ejecutar las 22 pruebas funcionales y de integración
.\.venv\Scripts\pytest.exe -v tests/test_functional.py

# Ejecutar benchmark de rendimiento con 50 páginas
.\.venv\Scripts\python.exe tests/benchmark_50pages.py
```

Resultados verificados: **22/22 pruebas aprobadas** y lote de 50 páginas en **28.92 s** con **148.46 MB de RAM pico** (+3.42 MB de variación a lo largo de las 50 páginas). Consulte los detalles completos en [docs/BENCHMARK_Y_METRICAS.md](file:///c:/survey_reader/docs/BENCHMARK_Y_METRICAS.md).

---

## 7. Documentación adicional

- [Arquitectura técnica y estrategia OOXML/RAM](file:///c:/survey_reader/docs/ARQUITECTURA.md)
- [Evaluación comparativa de motores OCR](file:///c:/survey_reader/docs/EVALUACION_OCR.md)
- [Políticas de folios, duplicados y columna AF](file:///c:/survey_reader/docs/DUPLICADOS_Y_FOLIOS.md)
- [Resultados medidos de benchmarks (50 páginas)](file:///c:/survey_reader/docs/BENCHMARK_Y_METRICAS.md)

---

## 8. Limitaciones conocidas y decisiones pendientes

### Limitaciones conocidas
1. **ROIs reales de Jornada de Bienestar Animal pendientes de calibración:** Al no contar todavía con un PDF escaneado real (ni plantilla en blanco) de la cédula física de Bienestar Animal, las coordenadas `omr_options[*].roi` y `ocr_roi` de `config/jornadas/bienestar_animal.json` están explícitamente en `null` y la captura productiva se mantiene bloqueada por seguridad.
2. **Precisión real manuscrita aún no calibrada:** `RapidOCR` (PP-OCRv5 Latin Mobile) fue validado técnicamente sobre documentos sintéticos y funciona localmente con bajo consumo; sin embargo, los umbrales `ocr_min_confidence` y `ocr_illegible_confidence` deben calibrarse con cédulas reales escritas a mano, y en letra cursiva muy irregular el flujo humano-en-el-bucle será determinante.
3. **Evaluación de fórmulas tras escritura OOXML:** Al guardar filas nuevas mediante OOXML quirúrgico, las fórmulas de `Tablas y gráficas` se preservan intactas y Excel recalcula sus valores automáticamente al abrir el libro (si alguna fórmula de plantilla fija un rango como `B4:B109`, convendrá ampliarlo en la plantilla Excel si un libro supera 106 cédulas).

### Decisiones administrativas pendientes
1. **Política definitiva de reinicio de folios** (`por_archivo` | `por_lote` | `por_evento` | `por_jornada`) — actualmente configurable (por defecto `por_archivo`).
2. **Política definitiva ante duplicados** (`warn` | `skip` | `allow`) — actualmente configurable (por defecto `warn`, envía a revisión humana sin descartar ni duplicar).
3. **Origen oficial de la columna AF (`Capturó`)** (`manual` | `configured_user` | `default_value`) — actualmente configurable (por defecto `manual`, sin inventar nombres).
