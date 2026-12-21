# Propuesta Técnica: Políticas de Folios, Duplicados y Columna AF

Este documento detalla los mecanismos configurables implementados en `survey_reader` V1 para las tres políticas administrativas pendientes de definición final por el área usuaria.

---

## 1. Gestión de Folios (Columna A)

Los folios son secuenciales (`01, 02, 03 ... n`, almacenados como entero o texto con ceros a la izquierda según `folio.as_integer` y `folio.zero_pad`) y **siempre son asignados automáticamente por `ExcelManager`**; nunca se leen por OCR.

### Observación sobre el Excel real proporcionado (`1. Captura Muestra respaldo.xlsx`)

Al inspeccionar la hoja `Captura Jornada` (92 registros entre filas 4 y 95), se observó que:
- Los folios se almacenan como números enteros en columna `A` (`1, 2, 3, ...`).
- Existen registros de dos fechas distintas dentro del mismo libro (`27/02/2026` y `03/09/2026`) y el folio **se reinició en 1** al cambiar de evento/fecha (la fila 95 tiene folio `39`, aunque hay 92 filas pobladas).

### Políticas configurables implementadas (`folio.policy` en el JSON de jornada)

| Política | Comportamiento | Ventajas | Riesgos / Cuándo usarla |
|---|---|---|---|
| `por_archivo` *(defecto seguro)* | Consulta el folio máximo existente en la columna A del Excel seleccionado y continúa en `max + 1`. | Nunca colisiona con folios previos del archivo; no requiere configuración adicional. | Si un mismo Excel agrupa varios eventos que deben reiniciar en `01`, continuará la secuencia global. |
| `por_lote` | Inicia en `start_number` (1) para cada PDF/lote procesado. | Adecuada cuando cada PDF equivale a una jornada/evento independiente cuyo folio debe iniciar en `01`. | Si un mismo evento se escanea en dos PDFs divididos, el segundo reiniciaría en `01`. |
| `por_evento` | Mantiene contador persistente en SQLite (`folio_counters`) por clave `evento:<jornada>:<event_key>`. | Permite escanear un mismo evento en múltiples PDFs manteniendo secuencia continua y reiniciar al cambiar de evento. | Requiere indicar el identificador del evento al iniciar la captura. |
| `por_jornada` | Mantiene contador global persistente en SQLite para toda la jornada (`jornada:<id>`). | Garantiza unicidad absoluta entre múltiples archivos Excel de una misma jornada anual. | No reinicia al cambiar de archivo o sede. |

**Protección activa en todas las políticas:** `ExcelManager` nunca sobrescribe filas ni folios existentes.

---

## 2. Propuesta Técnica de Detección de Duplicados

Para evitar re-capturas accidentales sin descartar documentos automáticamente sin supervisión humana, `survey_reader` implementa trazabilidad de huellas digitales en SQLite (`src/persistence.py`):

### Señales registradas en SQLite

1. **Huella digital del archivo PDF (`pdf_sha256`):** hash SHA-256 calculado por bloques de 64 KB (sin cargar el archivo completo en RAM) almacenado en la tabla `batches` y en `processed_fingerprints`.
2. **Huella digital de cada página (`page_sha256`):** hash SHA-256 de una miniatura determinista en escala de grises (36 DPI) + dimensiones de la página (`src/pdf_reader.py:compute_page_fingerprint`). Detecta páginas duplicadas incluso si fueron copiadas a un PDF distinto o renombrado.
3. **Metadatos de contexto:** nombre del PDF, número de página original, ruta del Excel de destino, lote, folio asignado y estado de guardado (`GUARDADO_AUTOMATICO` / `GUARDADO_CONFIRMADO`).

### Políticas configurables (`duplicate_policy` en `config/app_settings.json`)

| Valor | Comportamiento | Estado recomendado |
|---|---|---|
| `warn` *(predeterminado en V1)* | Detecta el PDF o la página ya procesada, muestra advertencia explícita al usuario y **envía la página a revisión humana** (impidiendo el guardado automático silencioso) para que el operador decida si desea volver a guardarla o cancelarla. | **Recomendado hasta aprobación final** (cumple la regla de no descartar ni reinsertar automáticamente). |
| `skip` | Omite automáticamente las páginas cuya huella `page_sha256` ya figura como guardada en el mismo Excel, registrando el aviso en el resumen del lote sin eliminar el PDF. | Recomendado una vez aprobada la política para lotes parcialmente re-escaneados. |
| `allow` | Registra la advertencia en el log pero permite el procesamiento normal (útil para pruebas o reprocesamiento intencional en un nuevo Excel). | Solo para pruebas o casos autorizados. |

### Protección intra-sesión (siempre activa)

Independientemente de `duplicate_policy`, las cédulas guardadas automáticamente (`GUARDADO_AUTOMATICO`) o ya confirmadas (`GUARDADO_CONFIRMADO`) **nunca se vuelven a insertar** al pulsar `CONFIRMAR CAPTURA` ni al recuperar una sesión desde SQLite.

---

## 3. Configuración de la Columna AF (`Persona que realizó la captura`)

El origen del nombre del operador aún está pendiente de definición administrativa. Por ello, `survey_reader` nunca inventa un nombre y ofrece tres modos configurables (`column_af_mode` en `config/app_settings.json` y `column_af.mode` por jornada):

1. `manual` *(defecto)*: el operador escribe su nombre en el campo "Persona que captura (Col AF)" de la interfaz (o `--operator` en CLI). Si se deja vacío, la celda se conserva vacía.
2. `configured_user`: toma el nombre configurado en `column_af_value` dentro de `config/app_settings.json`, permitiendo sobreescribirlo manualmente si se desea.
3. `default_value`: usa un valor predeterminado definido específicamente en la configuración de la jornada (`column_af.default_value`).
