# Survey Reader Web

Página web para capturar automáticamente los datos escritos a mano en las cédulas escaneadas (por ejemplo: nombre de quien firma, tipo de servicio, servicio recibido y fecha), además de las casillas marcadas.

## Cómo se procesa cada campo

```mermaid
flowchart LR
  PDF --> R["Render de página (src/pdf_reader)"]
  R --> C["Recorte de la zona del campo"]
  C -->|manuscrito| OCR["OCR local (src/ocr): detecta vacíos"]
  OCR -->|con tinta| VIS["DeepSeek visión: lee el recorte"]
  VIS -. si falla .-> TXT["DeepSeek texto: corrige el OCR"]
  TXT -. si falla .-> V
  VIS --> V["Validadores: fecha, lista cerrada"]
  C -->|casillas| OMR["Detección de tinta local"]
  V --> DB[(SQLite)]
  OMR --> DB
  DB --> UI["Revisión humana"] --> XLSX["Tu Excel, desde la fila elegida"]
```

> **Datos enviados:** con `SR_AI_MODE=vision` se envía a DeepSeek **solo el recorte de cada campo manuscrito**, nunca la página completa. Los campos vacíos no se envían (el OCR local los detecta primero). Si DeepSeek rechaza imágenes, la visión se desactiva sola y se usa OCR local + corrección de texto.

## Ejecutar

```powershell
.\.venv\Scripts\python.exe -m pip install fastapi "uvicorn[standard]" python-multipart httpx pydantic-settings
copy web\.env.example web\.env     # y coloca tu SR_DEEPSEEK_API_KEY
.\.venv\Scripts\python.exe -m uvicorn web.backend.app.main:app --port 8000
```
Abre http://localhost:8000. La documentación de la API está en http://localhost:8000/docs.

## Uso
1. **Plantillas:**
   - **Excel de captura:** sube tu Excel. El sistema detecta la hoja, la fila de encabezados y la primera fila de datos; en la pestaña **Excel** puedes ver la hoja y hacer clic en una fila para marcarla como *Encabezados* o *Inicio de captura*.
   - **Cédula:** sube una cédula escaneada, pulsa **+ Campo** y dibuja un rectángulo sobre cada dato. La columna de Excel se sugiere sola según el nombre del dato (o usa **✨ Auto-mapear columnas**). Tipos:
   - *Texto manuscrito*: nombre, comentarios.
   - *Fecha manuscrita*: se normaliza a DD/MM/AAAA.
   - *Texto con lista de opciones*: por ejemplo "Servicio recibido"; el resultado se ajusta a una de las opciones que definas.
   - *Casilla* / *Opción marcada*: se detectan con OMR local, sin IA.
   Opcionalmente indica la columna de Excel. La plantilla se guarda en `web/data/templates/*.json`, así que puedes compartirla copiando ese archivo.
2. **Procesar PDF:** elige la plantilla y sube el PDF del lote (1 página = 1 cédula). Opcionalmente indica en qué fila del Excel empezar; si lo dejas vacío, se usa la siguiente fila libre.
3. **Revisar y exportar:** corrige lo marcado y descarga **tu mismo Excel** con los datos escritos en sus columnas (se trabaja sobre una copia; tu archivo original no se modifica). Las celdas dudosas llevan un comentario "Revisar".

## Arquitectura (hexagonal)

```text
web/backend/app/
  domain/          Entidades (Template, TemplateField, Batch...) y validadores. Sin dependencias.
  ports/           Interfaces: TextRecognizer, TextRefiner, MarkDetector, DocumentRenderer, repositorios, Exporter
  application/     Casos de uso (TemplateService, BatchService, ExportService) y el pipeline de extracción
  infrastructure/  vision/ (adapta src/), ai/ (DeepSeek/OpenAI), persistence/ (JSON + SQLite), export/
  api/             FastAPI: rutas y DTOs Pydantic
  core/            Settings (.env) y container (composition root / inyección de dependencias)
web/frontend/      HTML + JS con módulos ES, sin paso de compilación
```

| Patrón | Dónde |
|---|---|
| Ports & Adapters | `ports/` ↔ `infrastructure/` (por ejemplo, `LocalOCRRecognizer` adapta `src.ocr`) |
| Strategy | Un extractor por `FieldType`; normalizadores por tipo; exportadores xlsx/csv |
| Chain of Responsibility | OCR local → IA → validador, con *fallback* al OCR si la IA falla |
| Template Method | `PageProcessor.process_page` |
| Factory | `build_refiner` / `build_recognizer` según `.env` |
| Null Object | `NullRefiner`, `NullRecognizer` (IA u OCR desactivados) |
| Repository | `JsonTemplateRepository`, `SqliteBatchRepository` |
| Decorator-like | Reintentos con *backoff* y caché por hash en el refinador IA |
| Dependency Injection | `core/container.py` + `Depends` de FastAPI |
| Observer | `frontend/js/bus.js` |

**Añadir otro proveedor de IA:** implementa `TextRefiner` (o reutiliza `OpenAICompatibleRefiner` si la API es compatible con OpenAI) y regístralo en `build_refiner`.

## Pruebas
```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_web.py -q
```
