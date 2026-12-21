# Arquitectura Técnica — `survey_reader` V1

## 1. Visión general

`survey_reader` V1 evoluciona la arquitectura modular en Python existente (conservando intactos sus módulos OMR, alineación, renderizado PDF y depuración) para entregar una aplicación de escritorio orientada a la captura confiable de lotes de ~50 cédulas escaneadas con bajo consumo de RAM y CPU.

### Regla fundamental de dominio
- **El Excel es el punto de entrada:** el usuario selecciona el libro Excel de la jornada; el sistema lo inspecciona en modo lectura, identifica la jornada automáticamente por hoja y encabezados, valida compatibilidad y localiza la siguiente fila disponible sin sobrescribir registros.
- **1 página PDF = 1 cédula independiente:** nunca se mezclan respuestas entre páginas y siempre se preserva el número de página original.

---

## 2. Diagrama de arquitectura modular

```mermaid
flowchart TD
    UI["Interfaz de Escritorio Tkinter/ttk\n(src/ui/app.py, review_panel.py, document_viewer.py)"]
    REG["JourneyRegistry\n(src/journey_config.py + config/jornadas/*.json)"]
    PIPE["BatchProcessor Secuencial\n(src/pipeline.py)"]
    PDF["PyMuPDF Bajo Demanda\n(src/pdf_reader.py)"]
    ALIGN["Corrección Geométrica\n(src/alignment.py)"]
    OMR["OMREngine\n(src/omr_engine.py → answer_detector.py + image_processing.py)"]
    OCR["BaseOCREngine Modular\n(src/ocr/ → RapidOCR ONNX CPU)"]
    CONF["Motor de Confianza por Campo\n(src/confidence.py)"]
    SQLITE["Persistencia Temporal SQLite\n(src/persistence.py)"]
    EXCEL["ExcelManager Único y Atómico\n(src/excel_manager.py)"]
    MET["PerformanceTracker\n(src/metrics.py)"]

    UI --> REG
    UI --> PIPE
    UI --> PDF
    PIPE --> PDF
    PIPE --> ALIGN
    PIPE --> OMR
    PIPE --> OCR
    PIPE --> CONF
    PIPE --> SQLITE
    PIPE --> EXCEL
    PIPE --> MET
```

---

## 3. Responsabilidades por módulo

| Módulo | Responsabilidad |
|---|---|
| [main.py](file:///c:/survey_reader/main.py) | Punto de entrada unificado: GUI por defecto (`--gui`), CLI V1 (`--cli`) y compatibilidad con el modo original (`--legacy`). |
| [src/config.py](file:///c:/survey_reader/src/config.py) | Parámetros globales, carga/guardado de `config/app_settings.json`, umbrales de confianza y control de hilos CPU (`apply_thread_limits`). |
| [src/models.py](file:///c:/survey_reader/src/models.py) | Modelos de dominio: `FieldStatus` (7 estados obligatorios), `FieldResult`, `CedulaStatus` (3 estados), `ExcelSaveStatus`, `CedulaResult` y `BatchSummary`. |
| [src/journey_config.py](file:///c:/survey_reader/src/journey_config.py) | Carga de `config/jornadas/*.json`, identificación automática de jornada desde Excel, validación de encabezados, detección de elementos OOXML avanzados y cálculo rápido de la siguiente fila libre sin recorrer 1M de filas vacías. |
| [src/pdf_reader.py](file:///c:/survey_reader/src/pdf_reader.py) | Renderizado en memoria con PyMuPDF: iteración secuencial, `render_single_page` bajo demanda para el visor, `render_page_roi` con `clip` de alta resolución para OCR y huella digital `compute_page_fingerprint`. |
| [src/alignment.py](file:///c:/survey_reader/src/alignment.py) | Corrección de inclinación (`deskew` por Hough) y alineación fina euclidiana (`align_ecc`). |
| [src/image_processing.py](file:///c:/survey_reader/src/image_processing.py) | Segmentación de tinta azul optimizada en memoria (`cv2.subtract` en `uint8` en lugar de copia `int16`), limpieza morfológica y `ink_stats`. |
| [src/answer_detector.py](file:///c:/survey_reader/src/answer_detector.py) | Heurísticas OMR originales conservadas sin reemplazo. |
| [src/omr_engine.py](file:///c:/survey_reader/src/omr_engine.py) | Envoltorio modular que reutiliza `answer_detector.evaluate` para opción única, agrega modo `checkbox` (columnas T–W) y traduce resultados a `FieldStatus` conservando evidencia diagnóstica por opción. |
| [src/ocr/](file:///c:/survey_reader/src/ocr/factory.py) | Paquete OCR intercambiable (`BaseOCREngine`, `RapidOCREngine`, `PaddleOCREngine`, `TesseractOCREngine`, `NullOCREngine`, `preprocessing.py`). |
| [src/confidence.py](file:///c:/survey_reader/src/confidence.py) | Evaluación de confianza por campo con umbrales configurables; diferencia `UNANSWERED` (sin tinta) de `ILLEGIBLE` (tinta presente pero ilegible), `LOW_CONFIDENCE`, `MULTIPLE_MARKS` y `PROCESSING_ERROR`. |
| [src/persistence.py](file:///c:/survey_reader/src/persistence.py) | Base de datos SQLite en modo WAL (`batches`, `pages`, `processed_fingerprints`, `folio_counters`) para recuperación de sesiones y detección de duplicados. Nunca almacena imágenes completas en SQLite. |
| [src/excel_manager.py](file:///c:/survey_reader/src/excel_manager.py) | Gestor único y atómico de escritura en Excel: respaldo `.bak` automático, protección anti-sobrescritura, verificación de integridad post-escritura y **modo OOXML quirúrgico** automático cuando el libro contiene gráficas, dibujos, imágenes o `x14:dataValidations`. |
| [src/metrics.py](file:///c:/survey_reader/src/metrics.py) | Instrumentación de RAM RSS, CPU y tiempos por etapa (render, alineación, OMR, OCR, confianza, guardado) sin registrar datos personales. |
| [src/pipeline.py](file:///c:/survey_reader/src/pipeline.py) | Orquestación secuencial 1 página a la vez, guardado automático de confiables, retención de dudosas con notificación «¡Échale un ojo a esta respuesta!», corrección manual, clasificación AG–AN y `CONFIRMAR CAPTURA`. |
| [src/ui/](file:///c:/survey_reader/src/ui/app.py) | Interfaz de escritorio Tkinter/ttk con visor de página original bajo demanda (`DocumentViewer`, caché LRU de 2 páginas, zoom/pan/ajuste) y pantalla de revisión humana (`ReviewPanel`). |

---

## 4. Estrategia de optimización de RAM y CPU

1. **Procesamiento estrictamente secuencial:** solo existe 1 página renderizada activa en memoria a la vez. Al finalizar la página, se liberan explícitamente las matrices (`del bgr, mask`) y se invoca `gc.collect()` cada `gc_interval_pages` (por defecto 5 páginas).
2. **Resolución adaptativa con recorte PyMuPDF (`clip`):**
   - Alineación y OMR operan a `180 DPI` (configurable 150–200 DPI).
   - OCR manuscrito recorta únicamente la ROI del campo a `250 DPI` mediante `page.get_pixmap(dpi=250, clip=rect)` cuando no hubo rotación significativa, reduciendo en >95% la memoria respecto a renderizar páginas enteras a 300 DPI.
   - El visor de revisión humana carga la página original bajo demanda desde el PDF y mantiene una caché LRU estricta de máximo 2 páginas.
3. **OCR cargado una sola vez por sesión:** `BatchProcessor.get_ocr_engine()` instancia los modelos ONNX de RapidOCR una sola vez y los reutiliza en todas las páginas del lote.
4. **Control de hilos CPU:** `apply_thread_limits(max_threads=2)` limita `cv2.setNumThreads`, `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `MKL_NUM_THREADS` y los hilos `intra_op`/`inter_op` de ONNX Runtime para evitar contención en equipos de oficina.
5. **Optimización de lectura/escritura Excel:** la lectura de la siguiente fila libre analiza directamente `<sheetData>` en XML (evitando recorrer >1,000,000 filas vacías con formato en libros reales como `1. Captura Muestra respaldo.xlsx`).

---

## 5. Estrategia de preservación de Excel (Hallazgo crítico con `openpyxl`)

Durante la inspección del archivo real `ejemplo_de_excel/1. Captura Muestra respaldo.xlsx`, se comprobó que el libro contiene:
- 5 hojas (`Valores Permitidos`, `Captura Jornada`, `Tablas y gráficas`, `Reporte`, `Hoja1`).
- 51 fórmulas entre hojas que referencian `'Captura Jornada'`.
- 10 gráficas embebidas (`xl/charts/chart1..10.xml`), 3 dibujos (`drawing1..3.xml`), 9 imágenes (`xl/media/*`) y validaciones de datos extendidas (`x14:dataValidations` dentro de `<extLst>`).
- Un rango declarado `dimension ref="A1:AN1048453"` con 92 filas de datos reales (filas 4–95).

Al abrir y guardar dicho archivo con `openpyxl` directamente, `openpyxl` emite advertencias y **elimina las extensiones `x14:dataValidations` y descarta la gráfica `rId1` de `drawing1.xml`**.

Por ello, `ExcelManager` detecta automáticamente estos componentes avanzados y ejecuta el **modo OOXML quirúrgico**:
1. Crea copia de seguridad en `backups/` antes de la primera escritura.
2. Copia el contenedor ZIP íntegro a un archivo temporal conservando byte a byte todas las hojas secundarias, gráficas, dibujos, imágenes, estilos y `<extLst>`.
3. Modifica únicamente los nodos `<row>` nuevos dentro de `<sheetData>` de la hoja destino, clonando el índice de estilo `s="..."` de la fila plantilla (incluyendo el formato de fecha de la columna E).
4. Valida la estructura ZIP, el XML bien formado y vuelve a leer las filas escritas con `openpyxl(..., read_only=True)` antes de ejecutar el reemplazo atómico `os.replace()`.
