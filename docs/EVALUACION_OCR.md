# Evaluación Comparativa de Motores de Handwriting OCR (`survey_reader` V1)

## 1. Contexto y restricciones obligatorias

El proyecto requiere reconocer campos manuscritos en español (Lugar, Fecha, Edad, Servicio recibido, Dependencia responsable, Motivos, Comentarios y Nombre del Contralor Ciudadano) respetando estas restricciones técnicas y operativas:

1. **Prioridad absoluta a motores locales sin costo por procesamiento.**
2. **Prohibido contratar o habilitar servicios de pago.**
3. **Prohibido enviar datos personales (PII) de ciudadanos a servicios externos sin autorización explícita.**
4. **Ninguna API externa puede ser dependencia obligatoria.**
5. **Hardware de referencia verificado en pruebas:** CPU AMD64 (12 hilos lógicos), 15.25 GB RAM totales (~0.88–3 GB disponibles en operación normal), **sin GPU obligatoria**.
6. **Prohibido usar IA generativa** para inventar palabras, completar texto ilegible o inferir respuestas vacías.

---

## 2. Tabla comparativa de alternativas evaluadas

| Criterio | **RapidOCR (PP-OCRv5 Latin en ONNX Runtime)** *(Seleccionado V1)* | **PaddleOCR nativo (`paddlepaddle` + `paddleocr`)** | **Tesseract OCR (`tesseract` + `spa`)** | **Google Cloud Vision API** | **Azure AI Document Intelligence** |
|---|---|---|---|---|---|
| **Funcionamiento 100% local / offline** | Sí (tras caché inicial de modelos ONNX de ~15 MB) | Sí (tras descargar modelos) | Sí (requiere instalar binario externo `tesseract.exe`) | No (nube obligatoria) | No (nube obligatoria) |
| **Precisión en español manuscrito** | Buena en letra imprenta/molde limpia; moderada en cursiva irregular (requiere validación real y revisión humana en baja confianza) | Equivalente (misma familia PP-OCRv4/v5) | **Deficiente** en manuscrito libre/cursivo (entrenado principalmente en texto impreso) | Alta en manuscrito cursivo y mixto | Alta en manuscrito y formularios |
| **Consumo de RAM estimado (CPU)** | **Bajo (~150–260 MB)** | Alto (~800–1,400 MB) | Muy bajo (~40–80 MB) | Mínimo local (remoto) | Mínimo local (remoto) |
| **Consumo de CPU y control de hilos** | Control explícito (`intra_op_num_threads`, `inter_op_num_threads`) | Controlable, mayor sobrecarga MKL/framework | Controlable (`OMP_THREAD_LIMIT`) | Remoto | Remoto |
| **Requisitos de hardware** | CPU x86_64 estándar, sin GPU | CPU con >=4 GB RAM libres recomendados | CPU estándar | Conexión a internet | Conexión a internet |
| **Dependencias y compatibilidad Windows/Py3.10/NumPy 2.2** | Limpia (`onnxruntime` + `rapidocr`, compatible con NumPy 2.2 y OpenCV 5.0) | Pesada (>500 MB wheel); conflictos frecuentes con NumPy >=2.0 en Windows | Requiere instalador externo de Windows + paquete `spa.traineddata` | SDK + credenciales + facturación | SDK + credenciales + suscripción |
| **Costo por procesamiento** | **\$0 (Apache 2.0)** | \$0 (Apache 2.0) | \$0 (Apache 2.0) | Pago por cada 1,000 páginas | Pago por cada 1,000 páginas |
| **Privacidad de PII** | **Total (datos nunca salen del equipo)** | Total | Total | Riesgo alto (envía PII a nube externa) | Riesgo alto (envía PII a nube externa) |
| **Facilidad de integración modular** | Muy alta (Python puro + NumPy/OpenCV) | Media | Media (subproceso CLI / wrapper) | Media (descartada por política) | Media (descartada por política) |

---

## 3. Motor seleccionado y arquitectura modular

### Selección V1: `RapidOCREngine` (PP-OCRv5 Latin Mobile sobre ONNX Runtime)

Se seleccionó **RapidOCR con ONNX Runtime** (`Rec.lang_type=LangRec.LATIN`, `Rec.ocr_version=OCRVersion.PPOCRV5`, `Rec.model_type=ModelType.MOBILE`) porque ejecuta la misma arquitectura neuronal de reconocimiento latino/español de PaddleOCR pero con una fracción de la huella de memoria (~150–260 MB en lugar de >800 MB), control nativo de hilos CPU y compatibilidad limpia con el entorno existente (`Python 3.10.8`, `NumPy 2.2.6`, `OpenCV 5.0.0`).

### Desacoplamiento (`src/ocr/`)

La aplicación nunca invoca a RapidOCR directamente desde el pipeline ni desde la interfaz gráfica. Todo pasa por `BaseOCREngine` (`src/ocr/base.py`) y `create_ocr_engine()` (`src/ocr/factory.py`):

- `src/ocr/rapidocr_engine.py`: motor por defecto en V1.
- `src/ocr/paddle_engine.py`: adaptador opcional listo si se desea usar PaddleOCR nativo.
- `src/ocr/tesseract_engine.py`: adaptador opcional vía CLI local (no recomendado para manuscrito cursivo).
- `src/ocr/null_engine.py`: adaptador seguro para pruebas sin motor OCR (nunca inventa texto).

Cambiar de motor OCR requiere únicamente modificar `"ocr_engine"` en `config/app_settings.json` o pasar `--ocr-engine`, sin editar el resto de la aplicación.

### Alternativa futura evaluada (HTR especializado)

Para letra manuscrita cursiva muy compleja en versiones posteriores (V2), modelos Transformer HTR locales ajustados para español (por ejemplo, variantes de `TrOCR` cuantizadas en ONNX INT8) pueden añadirse como un nuevo adaptador implementando `BaseOCREngine`. No se adoptó en V1 porque su peso y consumo en RAM (~1.2–2.0 GB en CPU sin cuantización) exceden la memoria libre del equipo actual (<1 GB disponible al momento del diagnóstico).

---

## 4. Regla de honestidad sobre precisión real

> **IMPORTANTE:** Las pruebas automatizadas de esta V1 utilizan documentos sintéticos generados con texto limpio para verificar la integración del motor, el recorte de ROIs y la evaluación de confianza. **Estos resultados sintéticos NO constituyen una medición de precisión real sobre escritura manuscrita humana.**  
> Antes de habilitar la captura productiva de la *Jornada de Bienestar Animal*, deberá ejecutarse una prueba de calibración con un lote real de cédulas escaneadas a mano para ajustar los umbrales `ocr_min_confidence` y `ocr_illegible_confidence` en `config/jornadas/bienestar_animal.json`.
