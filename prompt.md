# PROMPT MAESTRO — SURVEY_READER V1
## Desarrollo, integración, optimización y validación de una aplicación inteligente de captura de cédulas

**Versión:** 1.0  
**Lenguaje principal:** Python  
**Volumen de referencia:** 50 cédulas por lote  
**Prioridad técnica:** Bajo consumo de RAM y CPU, estabilidad e integridad de datos.

---

# 1. ROL Y RESPONSABILIDADES

Actúa como un equipo multidisciplinario de ingeniería de software compuesto por:

- Principal Software Architect.
- Senior Python Developer.
- Computer Vision Engineer.
- OCR/OMR Engineer.
- Python Performance Engineer.
- Desktop Application Developer.
- QA Automation Engineer.
- Data Integrity Engineer.

Tu responsabilidad es inspeccionar, diseñar, implementar, optimizar, probar y documentar una primera versión funcional del proyecto `survey_reader`.

No debes limitarte a generar recomendaciones, documentación o fragmentos de código.

Debes trabajar directamente sobre el repositorio existente y entregar una implementación funcional, integrada y verificable.

El resultado esperado es una aplicación capaz de procesar documentos PDF multipágina que contienen cédulas escaneadas, reconocer sus respuestas, relacionarlas con las columnas correspondientes de un Excel y automatizar la captura de información.

---

# 2. OBJETIVO GENERAL DEL PROYECTO

Desarrollar una aplicación de escritorio que automatice la captura de información contenida en cédulas escaneadas.

El sistema deberá combinar:

- OMR (Optical Mark Recognition): reconocimiento de casillas y opciones marcadas.
- Handwriting OCR: reconocimiento de texto manuscrito.
- Computer Vision: procesamiento, limpieza y alineación de imágenes.
- Confidence Scoring: evaluación de confianza por respuesta.
- Human-in-the-loop: validación y corrección manual de respuestas dudosas.
- Excel Automation: escritura automatizada en archivos Excel existentes.

El usuario deberá poder seleccionar el archivo Excel correspondiente a la jornada, elegir un PDF escaneado, procesar sus páginas, revisar los resultados dudosos y guardar la información sin tener que capturar manualmente cada respuesta.

---

# 3. REGLA FUNDAMENTAL: INSPECCIÓN ANTES DE IMPLEMENTAR

Antes de modificar cualquier archivo, realiza una inspección técnica completa del repositorio.

Debes:

1. Leer la documentación existente.
2. Inspeccionar la estructura de carpetas.
3. Identificar la arquitectura actual.
4. Revisar las dependencias.
5. Identificar los módulos funcionales.
6. Identificar los módulos incompletos.
7. Comprobar el procesamiento actual de PDF.
8. Comprobar la alineación de imágenes.
9. Comprobar el reconocimiento OMR.
10. Comprobar la evaluación de confianza.
11. Comprobar la escritura actual en Excel.
12. Identificar pruebas existentes.
13. Identificar posibles problemas de rendimiento.
14. Determinar cómo integrar el reconocimiento manuscrito.

La arquitectura existente es la fuente principal de verdad.

No reemplaces módulos funcionales simplemente porque prefieras otra tecnología.

No reescribas el proyecto desde cero.

No elimines funcionalidades existentes sin justificación técnica.

### Arquitectura previa que debes investigar

El proyecto tiene antecedentes de una implementación modular en Python que incluye:

- `pdf_reader.py`
- `alignment.py`
- `image_processing`
- `template.py`
- `answer_detector.py`
- `calibrate_rois.py`
- `cell_mapping.json`
- `openpyxl`
- OpenCV.
- PyMuPDF.

Se han descrito las siguientes funcionalidades:

- Lectura de PDF en memoria.
- Procesamiento individual de páginas.
- Corrección de inclinación.
- Alineación geométrica.
- Alineación fina mediante ECC.
- Segmentación de tinta azul.
- Operaciones morfológicas.
- Detección de marcas.
- Evaluación heurística de confianza.
- Identificación de respuestas ambiguas.
- Detección de preguntas sin responder.
- Detección de selecciones múltiples.
- Calibración visual de regiones de interés.
- Escritura directa en celdas de Excel.

Estos elementos son antecedentes que debes verificar en el repositorio. No asumas que siguen implementados exactamente de esa manera.

### Primera entrega de diagnóstico

Antes de implementar, presenta:

- Arquitectura encontrada.
- Módulos existentes.
- Funcionalidades comprobadas.
- Funcionalidades faltantes.
- Problemas encontrados.
- Dependencias actuales.
- Cuellos de botella potenciales.
- Plan de integración.
- Archivos que planeas crear o modificar.

Después continúa con la implementación, salvo que exista un bloqueo que requiera información o autorización del usuario.

---

# 4. REGLAS DE ARQUITECTURA

## 4.1 Mantener Python

El proyecto debe continuar utilizando Python como lenguaje principal.

No migres toda la aplicación a C, C++ o Rust.

La prioridad es optimizar el uso de recursos y aprovechar las bibliotecas nativas existentes.

Tecnologías preferidas:

| Componente | Tecnología |
|---|---|
| Lenguaje principal | Python |
| PDF | PyMuPDF |
| Procesamiento de imágenes | OpenCV |
| Operaciones numéricas | NumPy |
| Excel | openpyxl |
| OCR | Motor local evaluado |
| Persistencia temporal | SQLite |
| Interfaz | Tecnología existente |

No agregues tecnologías innecesarias.

## 4.2 Arquitectura modular

Mantén separadas las responsabilidades:

- Interfaz de usuario.
- Selección y gestión de archivos.
- Configuración de jornadas.
- Lectura de PDF.
- Procesamiento de imágenes.
- Alineación.
- Reconocimiento OMR.
- Reconocimiento OCR.
- Evaluación de confianza.
- Gestión de resultados.
- Revisión humana.
- Mapeo de Excel.
- Escritura de Excel.
- Persistencia temporal.
- Registro de errores y métricas.

Evita que la lógica de reconocimiento esté acoplada directamente a la interfaz gráfica.

## 4.3 Integración de motores

Diseña interfaces modulares para los motores OMR y OCR.

El motor OCR deberá poder sustituirse sin tener que modificar el resto de la aplicación.

---

# 5. FLUJO PRINCIPAL DE LA APLICACIÓN

El funcionamiento obligatorio será el siguiente:

## Paso 1. Selección del Excel

El usuario selecciona manualmente el archivo Excel de la jornada que desea capturar.

El sistema deberá:

1. Abrir el archivo seleccionado.
2. Identificar la jornada mediante su configuración asociada.
3. Cargar la plantilla de cédula.
4. Cargar el mapeo de campos.
5. Identificar la hoja de destino.
6. Identificar la fila inicial.
7. Comprobar que la estructura del archivo sea compatible.

El Excel será el punto de entrada del proceso.

No obligues al usuario a seleccionar la jornada dos veces.

Si no puede identificarse una configuración válida, solicita la información necesaria. No adivines la jornada.

## Paso 2. Selección del PDF

Los documentos escaneados estarán dentro de una carpeta denominada:

`ESCANEADOS`

El usuario deberá seleccionar manualmente el PDF que desea procesar.

La aplicación deberá utilizar esa carpeta como ubicación predeterminada de búsqueda.

La ruta debe ser configurable y no depender de una ruta absoluta específica de una computadora.

No proceses automáticamente todos los documentos de la carpeta.

## Paso 3. Lectura del PDF

Un PDF puede contener múltiples cédulas.

Regla confirmada:

**Cada cédula ocupa exactamente una página del PDF.**

Por tanto:

- Una página equivale a una cédula.
- Cada página es una unidad independiente.
- No se deben combinar respuestas de páginas distintas.
- Debe conservarse el número de página original.
- Cada página debe generar un registro independiente.

Ejemplo: un PDF de 50 páginas contiene 50 cédulas.

## Paso 4. Procesamiento

Cada página deberá pasar por:

1. Extracción de imagen.
2. Corrección de inclinación.
3. Alineación con la plantilla.
4. Limpieza de ruido.
5. Identificación de regiones de interés.
6. Reconocimiento OMR.
7. Reconocimiento OCR.
8. Evaluación de confianza.
9. Preparación de resultados.
10. Determinación del estado de la cédula.

## Paso 5. Clasificación del resultado

Cada cédula deberá clasificarse como:

- Confiable.
- Pendiente de revisión.
- Error de procesamiento.

No confundas un error de procesamiento con una respuesta vacía o ilegible.

---

# 6. RECONOCIMIENTO OMR

Reutiliza el detector existente si su funcionamiento es correcto.

Comprueba que pueda identificar:

- Una opción marcada.
- Ninguna opción marcada.
- Varias opciones marcadas.
- Marcas incompletas.
- Marcas débiles.
- Marcas ambiguas.
- Manchas o ruido.
- Casillas parcialmente rellenadas.

No conviertas una respuesta ambigua en una respuesta definitiva.

La evaluación debe realizarse por campo.

Conserva la información suficiente para mostrar al usuario por qué una marca fue considerada dudosa.

No reemplaces las heurísticas existentes sin realizar pruebas comparativas.

---

# 7. RECONOCIMIENTO DE ESCRITURA MANUSCRITA

El proyecto necesita incorporar Handwriting OCR.

No confundas OCR tradicional con reconocimiento de escritura manuscrita.

Investiga alternativas compatibles con la arquitectura actual.

Evalúa al menos:

- PaddleOCR.
- Tesseract, considerando sus limitaciones con escritura manuscrita.
- Google Cloud Vision.
- Azure AI Document Intelligence.

Compara:

- Precisión con escritura manuscrita en español.
- Funcionamiento local.
- Consumo de RAM.
- Consumo de CPU.
- Requisitos de hardware.
- Dependencias.
- Costos.
- Privacidad.
- Facilidad de integración.

### Restricciones

1. Prioriza motores locales y sin costo por procesamiento.
2. No contrates ni habilites servicios de pago.
3. No envíes información personal a servicios externos sin autorización explícita.
4. No introduzcas una API externa como dependencia obligatoria.
5. No afirmes que un motor funciona correctamente con escritura manuscrita hasta probarlo con documentos reales.

Implementa el reconocimiento a través de una interfaz modular.

El OCR debe trabajar sobre las regiones de interés correspondientes a campos manuscritos.

No es necesario aplicar OCR indiscriminadamente a toda la página si se conocen las regiones que contienen texto.

No omitas campos obligatorios.

Conserva el texto original reconocido y permite corregirlo manualmente.

No utilices IA generativa para inventar palabras, completar texto ilegible o interpretar respuestas ausentes.

---

# 8. EVALUACIÓN DE CONFIANZA

Implementa un sistema de confianza por campo.

No basta con calcular un porcentaje general para toda la página.

Cada campo deberá tener:

- Valor reconocido.
- Tipo de reconocimiento.
- Nivel o puntuación de confianza.
- Estado.
- Motivo de revisión cuando corresponda.

Estados posibles:

- `RECOGNIZED`
- `LOW_CONFIDENCE`
- `ILLEGIBLE`
- `UNANSWERED`
- `MULTIPLE_MARKS`
- `PROCESSING_ERROR`
- `MANUALLY_CORRECTED`

Los umbrales deben ser configurables.

No establezcas porcentajes arbitrarios como garantía de precisión.

Los valores deben calibrarse mediante pruebas con cédulas reales.

No confundas una respuesta vacía con una respuesta ilegible.

No inventes información para evitar una revisión humana.

---

# 9. PROCESAMIENTO INDEPENDIENTE POR CÉDULA

Esta regla es obligatoria.

## 9.1 Cédula confiable

Si todos los campos obligatorios cumplen las reglas de confianza:

1. Mapear los resultados.
2. Asignar el folio correspondiente.
3. Preparar el registro.
4. Guardar automáticamente en el Excel.
5. Registrar el resultado del guardado.
6. Continuar con la siguiente página.

## 9.2 Cédula dudosa

Si al menos un campo requiere revisión:

1. Conservar los campos reconocidos correctamente.
2. Marcar la cédula como pendiente.
3. Guardar su número de página.
4. Identificar los campos dudosos.
5. Registrar el motivo.
6. Notificar al usuario.
7. Continuar con la siguiente página.

Mensaje de notificación:

«¡Échale un ojo a esta respuesta!»

Ejemplo:

- Cédula: página 07.
- Campo: Lugar.
- Motivo: escritura ilegible.

Una cédula dudosa no debe detener el procesamiento del resto del PDF.

## 9.3 Protección contra errores

No guardes registros parciales como si fueran definitivos.

Si una cédula pendiente contiene campos confiables, consérvalos temporalmente y espera la revisión de los campos problemáticos.

No pierdas los resultados si el usuario cambia de pantalla o vuelve a una cédula anterior.

---

# 10. INTERFAZ DE REVISIÓN HUMANA

Desarrolla una pantalla de revisión para las cédulas pendientes.

Debe mostrar:

- Número de cédula.
- Número de página.
- Imagen original de la página.
- Campos que necesitan revisión.
- Valor OCR/OMR reconocido.
- Motivo de incertidumbre.
- Campo editable.
- Estado de revisión.

## 10.1 Visor de documentos

El usuario debe poder:

- Ampliar la imagen.
- Reducir el zoom.
- Desplazarse por la imagen.
- Ajustar a pantalla.
- Ver la página completa.
- Inspeccionar detalles de la escritura.

La imagen debe proceder de la página original del PDF.

No conserves todas las imágenes completas en memoria para permitir su revisión.

Carga la página original bajo demanda cuando el usuario seleccione una cédula.

## 10.2 Correcciones

El usuario debe poder modificar únicamente los campos dudosos.

Los campos confiables deberán conservar sus resultados.

Las correcciones deben guardarse en el almacenamiento temporal antes de confirmar el lote.

## 10.3 Confirmación

Implementa un botón:

`CONFIRMAR CAPTURA`

El comportamiento será:

1. Procesar todas las páginas.
2. Guardar automáticamente las cédulas confiables.
3. Mostrar las cédulas pendientes.
4. Permitir su revisión.
5. Permitir correcciones.
6. Permitir clasificación manual de comentarios.
7. Esperar la confirmación final.
8. Guardar las cédulas pendientes.
9. Mostrar un resumen final.

No guardes las cédulas pendientes antes de la confirmación.

Las cédulas que ya se guardaron automáticamente no deben volver a insertarse al confirmar el lote.

Si ocurre un error durante la confirmación, conserva el estado de las operaciones para permitir una recuperación segura.

---

# 11. COMENTARIOS Y CLASIFICACIÓN MANUAL

El comentario manuscrito se reconoce mediante OCR y se captura en la columna AD, después de validar el mapeo.

Está estrictamente prohibido implementar:

- Análisis de sentimientos.
- Clasificación semántica.
- Detección automática de quejas.
- Interpretación de sugerencias.
- Clasificación de comentarios mediante IA.

La clasificación es exclusivamente manual.

Las categorías son:

- AG: Todo bien.
- AH: Orientación.
- AI: Sugerencia.
- AJ: Queja.
- AK: Equipo y material.
- AL: Felicitación.
- AM: Infraestructura.
- AN: Personal.

Implementa selección múltiple.

El usuario puede seleccionar una o varias categorías para un mismo comentario.

No marques ninguna categoría automáticamente.

La clasificación manual deberá completarse antes de confirmar la captura de las cédulas pendientes.

---

# 12. CONFIGURACIÓN POR JORNADA

El sistema debe permitir agregar nuevas jornadas sin reescribir el motor principal.

Cada jornada deberá tener una configuración independiente que contenga:

- Identificador.
- Nombre.
- Plantilla de cédula.
- Hoja Excel.
- Fila inicial.
- Mapeo de campos.
- Constantes.
- Campos OMR.
- Campos OCR.
- Regiones de interés.
- Opciones de respuesta.
- Validaciones.
- Configuración de folios.

La primera jornada que se debe preparar es:

**Jornada de Bienestar Animal.**

Valores conocidos:

- Hoja: `Captura Jornada`.
- Primera fila de datos: 4.
- Dependencia organizadora: SEMA.
- Tipo de jornada: Jornada de Bienestar Animal.

Estos valores son específicos de esa jornada.

No los conviertas en constantes globales.

La dependencia responsable cambia según cada cédula y debe reconocerse individualmente.

---

# 13. MAPEO DE EXCEL

Existe un mapeo preliminar de las columnas A–AN.

Este mapeo es una hipótesis de trabajo, no una especificación verificada.

Antes de utilizarlo:

1. Busca los archivos Excel disponibles.
2. Inspecciona sus hojas.
3. Identifica los encabezados reales.
4. Comprueba la fila inicial.
5. Compara el mapeo con los encabezados.
6. Identifica inconsistencias.
7. Busca la cédula original.
8. Comprueba las preguntas y opciones.
9. Verifica las regiones de interés.

No inventes encabezados, campos, respuestas o posiciones.

Si los archivos originales no están disponibles, implementa la infraestructura configurable y deja documentados los campos que requieren validación.

No habilites capturas reales utilizando un mapeo no verificado.

## 13.1 Mapeo preliminar de Bienestar Animal

| Columna | Campo | Tipo |
|---|---|---|
| A | Folio | Automático |
| B | Tipo de jornada | Constante |
| C | Dependencia organizadora | Constante |
| D | Lugar | OCR |
| E | Fecha | OCR |
| F | Edad | OCR |
| G | Servicio recibido | OCR |
| H | Sexo | OMR |
| I | Dependencia responsable | OCR |
| J | Calificación del trato | OMR |
| K | ¿Atendió sus necesidades? | OMR |
| L | Motivo de respuesta negativa | OCR |
| M | ¿Recibió información oportuna? | OMR |
| N | Calidad del servicio | OMR |
| O | ¿Material y equipo suficiente? | OMR |
| P | Tiempo de atención | OMR |
| Q | ¿Le pidieron algo a cambio? | OMR |
| R | ¿Qué le pidieron? | OCR |
| S | ¿Quién se lo pidió? | OCR |
| T | Beneficio económico | OMR |
| U | Beneficio de tiempo | OMR |
| V | Beneficio educativo y creativo | OMR |
| W | Ningún beneficio | OMR |
| X | Calidad de la difusión | OMR |
| Y | Horario adecuado | OMR |
| Z | Personal portaba gafete | OMR |
| AA | Módulo contaba con señaléticas | OMR |
| AB | Módulo contaba con infografías, folletos y volantes | OMR |
| AC | Servicios corresponden a los difundidos | OMR |
| AD | Comentarios y sugerencias | OCR |
| AE | Nombre del contralor ciudadano | OCR |
| AF | Persona que realizó la captura | Configurable |
| AG | Todo bien | Manual |
| AH | Orientación | Manual |
| AI | Sugerencia | Manual |
| AJ | Queja | Manual |
| AK | Equipo y material | Manual |
| AL | Felicitación | Manual |
| AM | Infraestructura | Manual |
| AN | Personal | Manual |

---

# 14. REGLAS DE EXCEL

El sistema trabajará sobre el archivo seleccionado por el usuario.

Debe:

- Utilizar la hoja configurada.
- Respetar la fila inicial.
- Identificar la siguiente fila disponible.
- No sobrescribir registros.
- Conservar formatos.
- Conservar fórmulas.
- Conservar estilos.
- No modificar otras hojas.
- Informar errores.
- Generar una copia de seguridad antes de modificar el archivo.

Utiliza `openpyxl` si la arquitectura existente ya lo utiliza correctamente.

Evita abrir y guardar el archivo repetidamente para cada campo.

Debe existir un único gestor responsable de las operaciones de escritura.

Implementa una estrategia segura para evitar que un error deje el Excel parcialmente corrupto.

Considera guardar primero en una copia temporal, validar su integridad y después reemplazar el archivo de destino de manera segura.

Ten en cuenta las limitaciones de `openpyxl` con determinados elementos avanzados de Excel y verifica que el archivo utilizado no contenga componentes que puedan perderse al guardarlo.

---

# 15. FOLIOS

Los folios son secuenciales:

`01, 02, 03, 04 ... n`

El sistema debe asignarlos automáticamente.

No deben reconocerse mediante OCR.

La política de reinicio todavía no está definida.

No supongas que se reinician por lote o por archivo sin confirmación.

Implementa una política configurable y documenta las alternativas:

- Por jornada.
- Por evento.
- Por archivo Excel.
- Por lote.

No sobrescribas folios existentes.

---

# 16. DETECCIÓN DE DUPLICADOS

La política de duplicados está pendiente de aprobación.

Investiga alternativas para detectar documentos procesados anteriormente.

Considera:

- Huella digital del PDF.
- Huella digital de cada página.
- Identificación de archivos.
- Registro de páginas procesadas en SQLite.

No descartes automáticamente documentos.

No vuelvas a insertar información sin comprobar el estado del procesamiento.

Presenta una propuesta técnica documentada y deja el comportamiento final configurable hasta recibir aprobación.

---

# 17. COLUMNA AF

La columna AF corresponde a la persona que realizó la captura.

Su origen todavía no está definido.

Prepara una configuración que permita elegir posteriormente entre:

- Entrada manual.
- Usuario configurado.
- Valor predeterminado.

No inventes el nombre del operador.

---

# 18. OPTIMIZACIÓN DE RAM Y CPU

Esta sección es prioritaria.

El volumen esperado es de aproximadamente 50 cédulas por lote.

La prioridad es reducir el consumo de memoria y procesador sin perjudicar la precisión.

## 18.1 Procesamiento secuencial

Procesa una página a la vez.

Flujo:

1. Extraer página.
2. Crear imagen de trabajo.
3. Alinear.
4. Ejecutar OMR.
5. Ejecutar OCR cuando corresponda.
6. Evaluar confianza.
7. Guardar resultados.
8. Liberar recursos.
9. Continuar con la siguiente página.

No conviertas las 50 páginas simultáneamente.

No acumules imágenes completas innecesariamente.

## 18.2 Resolución adaptativa

Evalúa inicialmente:

- 150–200 DPI para alineación y OMR.
- 200–300 DPI para OCR manuscrito.
- Resolución original para revisión visual.

Estos valores son parámetros iniciales de experimentación.

No sacrifiques precisión para reducir memoria.

Utiliza recortes de regiones de interés cuando sea posible.

## 18.3 OCR bajo demanda

Carga el modelo OCR una sola vez por sesión cuando el motor lo permita.

Evita inicializarlo por página.

Evita ejecutar reconocimiento sobre superficies que no contienen información relevante.

Evalúa opciones ligeras de inferencia y cuantización cuando sean compatibles.

No introduzcas GPU como requisito obligatorio.

## 18.4 Paralelización

No implementes procesamiento paralelo masivo en la V1.

Prioriza:

- Un proceso principal.
- Un trabajador de procesamiento.
- Un gestor de escritura.
- Inferencia OCR controlada.

Controla los hilos internos de OpenCV, NumPy y del motor OCR.

Evita la sobreasignación de CPU.

## 18.5 Liberación de memoria

Implementa:

- Liberación de referencias a imágenes.
- Cierre de documentos PDF.
- Reutilización de modelos.
- Procesamiento bajo demanda.
- Caché limitada.
- Evitar copias innecesarias de matrices.
- Recuperación de imágenes originales desde el PDF bajo demanda.

No conserves todas las imágenes completas en RAM durante el lote.

## 18.6 Bibliotecas nativas

Aprovecha las implementaciones nativas de OpenCV, NumPy y PyMuPDF.

No migres a C, C++ o Rust por razones teóricas de velocidad.

Solamente considera componentes nativos propios si los benchmarks identifican un cuello de botella concreto que no pueda resolverse razonablemente en Python.

---

# 19. PERSISTENCIA TEMPORAL CON SQLITE

Evalúa e implementa SQLite para administrar el estado de procesamiento.

Debe poder registrar:

- Identificador del lote.
- Ruta del PDF.
- Huella digital.
- Página.
- Estado de procesamiento.
- Resultados OCR.
- Resultados OMR.
- Confianza por campo.
- Campos pendientes.
- Correcciones manuales.
- Categorías manuales.
- Estado de guardado en Excel.
- Fecha de procesamiento.

La base de datos debe permitir recuperar una sesión interrumpida sin duplicar registros.

No introduzcas PostgreSQL, MongoDB ni un servidor externo para esta primera versión.

Evita almacenar innecesariamente imágenes completas dentro de SQLite.

El PDF original debe seguir siendo la fuente para recuperar las páginas.

---

# 20. INTERFAZ DE USUARIO

La aplicación debe ser sencilla para una persona sin conocimientos técnicos.

Debe mostrar:

- Excel seleccionado.
- Jornada identificada.
- PDF seleccionado.
- Total de páginas.
- Progreso.
- Cédulas procesadas.
- Cédulas capturadas automáticamente.
- Cédulas pendientes.
- Errores.
- Estado de confirmación.

Incluye mensajes amigables.

Ejemplo:

«¡Échale un ojo a esta respuesta!»

No expongas excepciones técnicas directamente al usuario.

Registra los detalles en los logs.

Conserva la tecnología de interfaz existente si es funcional.

---

# 21. MÉTRICAS Y DIAGNÓSTICO

Implementa instrumentación de rendimiento.

Registra:

- RAM inicial.
- RAM después de cargar OCR.
- RAM máxima.
- RAM por página.
- Tiempo por página.
- Tiempo de OCR.
- Tiempo de OMR.
- Tiempo de alineación.
- Tiempo total.
- Uso de CPU cuando sea posible.

No almacenes información personal innecesariamente en los logs.

Las métricas deben permitir identificar qué componente consume más recursos.

No inventes benchmarks.

Documenta:

- Hardware.
- Sistema operativo.
- Configuración.
- Tamaño del PDF.
- Resolución.
- Motor OCR.
- Resultados medidos.

---

# 22. SEGURIDAD E INTEGRIDAD DE DATOS

Implementa medidas para:

- Evitar pérdida de información.
- Evitar duplicaciones.
- Proteger el Excel original.
- Crear respaldos.
- Recuperar sesiones.
- Validar rutas.
- Manejar errores de lectura.
- Manejar errores de escritura.
- Evitar corrupción de archivos.
- Mantener el estado de correcciones manuales.

No envíes datos personales a servicios externos sin autorización.

No incorpores servicios de pago.

No guardes contraseñas ni información sensible en archivos de configuración.

---

# 23. PRUEBAS FUNCIONALES

Crea pruebas automatizadas para:

1. PDF de una página.
2. PDF multipágina.
3. 50 páginas.
4. OMR con respuesta clara.
5. OMR sin respuesta.
6. OMR con varias marcas.
7. Escritura manuscrita.
8. Texto ilegible.
9. Cédula dudosa entre cédulas confiables.
10. Varias cédulas dudosas.
11. Corrección manual.
12. Confirmación de pendientes.
13. Cancelación antes de confirmar.
14. Guardado automático de confiables.
15. Escritura en fila correcta.
16. Conservación de estilos.
17. Error al guardar.
18. Recuperación de sesión.
19. Prevención de duplicaciones durante la misma sesión.
20. Selección de una jornada diferente.

Utiliza datos sintéticos cuando sea necesario.

No presentes resultados de datos sintéticos como prueba de precisión real del OCR manuscrito.

---

# 24. PRUEBAS DE RENDIMIENTO

Realiza pruebas con un lote de 50 páginas.

Evalúa:

- RAM inicial.
- RAM máxima.
- RAM después de cargar OCR.
- RAM al terminar.
- CPU.
- Tiempo promedio por página.
- Tiempo total.
- Estabilidad.
- Precisión del reconocimiento.

Comprueba que el consumo de memoria no crezca indefinidamente conforme se procesan páginas.

Compara los resultados antes y después de las optimizaciones.

No establezcas objetivos numéricos arbitrarios sin conocer el hardware.

Si el equipo disponible no permite completar un benchmark real, documenta la limitación.

---

# 25. CRITERIOS DE ACEPTACIÓN DE LA V1

La primera versión se considerará funcional cuando:

1. Permita seleccionar un Excel.
2. Identifique la configuración correspondiente.
3. Permita seleccionar un PDF desde `ESCANEADOS`.
4. Procese documentos multipágina.
5. Trate cada página como una cédula independiente.
6. Reutilice el OMR existente.
7. Incorpore Handwriting OCR.
8. Evalúe la confianza por campo.
9. Detecte respuestas dudosas.
10. Identifique la página y el campo problemático.
11. Continúe procesando el resto del lote.
12. Guarde automáticamente las cédulas confiables.
13. Muestre las pendientes con imagen original.
14. Permita zoom y desplazamiento.
15. Permita correcciones individuales.
16. Permita clasificación manual múltiple.
17. Espere la confirmación para guardar pendientes.
18. Escriba correctamente en Excel.
19. Conserve el formato.
20. Evite sobrescribir registros.
21. Permita recuperar estados de procesamiento.
22. Mantenga un consumo de recursos controlado.
23. Documente resultados y limitaciones.

---

# 26. DOCUMENTACIÓN OBLIGATORIA

Actualiza o crea:

- README.
- Documentación de arquitectura.
- Instalación.
- Dependencias.
- Ejecución.
- Estructura de carpetas.
- Configuración de jornadas.
- Configuración OMR.
- Configuración OCR.
- Mapeo Excel.
- Flujo de revisión.
- Gestión de folios.
- Persistencia SQLite.
- Métricas.
- Pruebas.
- Limitaciones conocidas.
- Decisiones pendientes.

No documentes como terminada una funcionalidad que solamente esté planeada.

---

# 27. FORMA DE TRABAJO Y RESTRICCIONES

Trabaja directamente sobre el repositorio.

No te limites a proponer código.

No generes una segunda aplicación desconectada.

No elimines archivos sin justificación.

No cambies tecnologías sin justificarlo.

No migres el proyecto a C, C++ o Rust.

No introduzcas servicios de pago sin autorización.

No inventes datos de formularios.

No inventes encabezados de Excel.

No inventes regiones de interés.

No ocultes errores.

No marques como terminada una función que no hayas probado.

Prioriza estabilidad, mantenibilidad y bajo consumo de recursos.

Si falta información:

1. Identifica exactamente qué información falta.
2. Avanza con los componentes que no dependan de ella.
3. Documenta el bloqueo.
4. Solicita los archivos o decisiones necesarios.
5. No inventes información para completar la implementación.

---

# 28. ENTREGABLES FINALES

Al terminar, entrega:

1. Diagnóstico de la arquitectura original.
2. Arquitectura final implementada.
3. Resumen de funcionalidades desarrolladas.
4. Lista de archivos creados.
5. Lista de archivos modificados.
6. Dependencias agregadas y justificación.
7. Motor OCR seleccionado y justificación.
8. Estrategia de procesamiento de imágenes.
9. Estrategia de gestión de memoria.
10. Estrategia de persistencia.
11. Instrucciones de instalación.
12. Instrucciones de ejecución.
13. Pruebas funcionales ejecutadas.
14. Benchmarks realizados.
15. Resultados de consumo de RAM y CPU.
16. Limitaciones conocidas.
17. Decisiones pendientes.
18. Archivos que necesita proporcionar el usuario.
19. Estado de cumplimiento de cada criterio de aceptación.

Utiliza una tabla para indicar cada criterio como:

- IMPLEMENTADO Y PROBADO.
- IMPLEMENTADO SIN VALIDACIÓN REAL.
- PENDIENTE.
- BLOQUEADO POR FALTA DE INFORMACIÓN.

---

# 29. OBJETIVO FINAL

Entregar una primera versión ejecutable de `survey_reader`, integrada con la arquitectura Python existente, capaz de:

- Seleccionar un Excel.
- Identificar su jornada.
- Seleccionar un PDF multipágina.
- Procesar cada página individualmente.
- Reconocer casillas y escritura manuscrita.
- Evaluar la confianza de cada respuesta.
- Guardar automáticamente las cédulas confiables.
- Notificar las cédulas dudosas.
- Permitir su revisión visual con zoom.
- Permitir correcciones manuales.
- Permitir clasificar comentarios manualmente.
- Esperar la confirmación para guardar las pendientes.
- Preservar la estructura del Excel.
- Procesar aproximadamente 50 cédulas con un consumo controlado de recursos.

**No busques construir el sistema más complejo. Construye el sistema más confiable, eficiente, mantenible y verificable que cumpla con estos requisitos.**