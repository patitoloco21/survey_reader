# Graph Report - .  (2026-11-19)

## Corpus Check
- Corpus is ~27,295 words - fits in a single context window. You may not need a graph.

## Summary
- 122 nodes · 255 edges · 7 communities
- Extraction: 90% EXTRACTED · 10% INFERRED · 0% AMBIGUOUS · INFERRED: 25 edges (avg confidence: 0.5)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- [[_COMMUNITY_CLI & Main Pipeline Orchestration|CLI & Main Pipeline Orchestration]]
- [[_COMMUNITY_Answer Detection & Question Models|Answer Detection & Question Models]]
- [[_COMMUNITY_Pipeline Configuration Settings|Pipeline Configuration Settings]]
- [[_COMMUNITY_PDF Page Rendering & Ingestion|PDF Page Rendering & Ingestion]]
- [[_COMMUNITY_Survey Parsing & Review Workflow|Survey Parsing & Review Workflow]]
- [[_COMMUNITY_Image Alignment & Deskewing|Image Alignment & Deskewing]]
- [[_COMMUNITY_Excel Export & Report Generation|Excel Export & Report Generation]]

## God Nodes (most connected - your core abstractions)
1. `SurveyResult` - 16 edges
2. `process_pdf()` - 13 edges
3. `QuestionResult` - 11 edges
4. `get_logger()` - 11 edges
5. `iter_pages()` - 11 edges
6. `Template` - 11 edges
7. `main()` - 10 edges
8. `evaluate()` - 10 edges
9. `save_results()` - 10 edges
10. `InkStats` - 10 edges

## Surprising Connections (you probably didn't know these)
- `Path` --uses--> `SurveyResult`  [INFERRED]
  main.py → src/survey_parser.py
- `load_reference()` --calls--> `iter_pages()`  [EXTRACTED]
  main.py → src/pdf_reader.py
- `main()` --calls--> `save_results()`  [EXTRACTED]
  main.py → src/excel_handler.py
- `main()` --calls--> `process_pdf()`  [EXTRACTED]
  main.py → src/survey_parser.py
- `Path` --uses--> `SurveyResult`  [INFERRED]
  src/excel_handler.py → src/survey_parser.py

## Import Cycles
- None detected.

## Communities (7 total, 0 thin omitted)

### Community 0 - "CLI & Main Pipeline Orchestration"
Cohesion: 0.12
Nodes (20): Logger, load_reference(), main(), parse_args(), pick_excel_file(), Path, Punto de entrada: procesa por lotes todos los PDF de input/., Abre un dialogo nativo para seleccionar un archivo Excel existente. (+12 more)

### Community 1 - "Answer Detection & Question Models"
Cohesion: 0.16
Nodes (20): BlueConfig, DetectionConfig, Question, evaluate(), OptionResult, ndarray, Decide que opcion esta marcada, o si la pregunta debe revisarse., blue_mask() (+12 more)

### Community 2 - "Pipeline Configuration Settings"
Cohesion: 0.13
Nodes (17): AlignmentConfig, BlueConfig, DetectionConfig, Parametros globales del sistema., Deteccion de tinta azul., Decision marcada / no marcada / REVISAR., Correccion geometrica del escaneo., ndarray (+9 more)

### Community 3 - "PDF Page Rendering & Ingestion"
Cohesion: 0.17
Nodes (13): iter_pages(), page_count(), PageImage, ndarray, Path, Lectura de PDF y renderizado en memoria.  PyMuPDF abre el archivo en modo lect, Una pagina renderizada, lista para OpenCV., Pixeles por punto PDF. (+5 more)

### Community 4 - "Survey Parsing & Review Workflow"
Cohesion: 0.23
Nodes (9): QuestionResult, process_pdf(), AlignmentConfig, ndarray, Path, PDF -> respuestas. Lanza excepcion solo ante fallos irrecuperables., Pixeles por punto de referencia., Template (+1 more)

### Community 5 - "Image Alignment & Deskewing"
Cohesion: 0.33
Nodes (9): align_ecc(), deskew(), estimate_skew(), AlignmentConfig, ndarray, Correccion geometrica del escaneo.  1. Deskew (por defecto): las lineas horizo, Angulo de rotacion en grados (positivo = horario)., Registro euclidiano (rotacion + traslacion) contra la referencia. (+1 more)

### Community 6 - "Excel Export & Report Generation"
Cohesion: 0.33
Nodes (9): build_headers(), Path, SurveyResult, Creacion y actualizacion incremental de output/resultados.xlsx., Anexa filas al Excel; si el archivo ya fue procesado, actualiza su fila., _row(), save_results(), _style_row() (+1 more)

## Knowledge Gaps
- **4 isolated node(s):** `ndarray`, `Path`, `ndarray`, `Path`
  These have ≤1 connection - possible missing edges or undocumented components.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `SurveyResult` connect `CLI & Main Pipeline Orchestration` to `Pipeline Configuration Settings`, `Survey Parsing & Review Workflow`, `Excel Export & Report Generation`?**
  _High betweenness centrality (0.130) - this node is a cross-community bridge._
- **Why does `iter_pages()` connect `PDF Page Rendering & Ingestion` to `CLI & Main Pipeline Orchestration`, `Pipeline Configuration Settings`, `Survey Parsing & Review Workflow`?**
  _High betweenness centrality (0.103) - this node is a cross-community bridge._
- **Why does `process_pdf()` connect `Survey Parsing & Review Workflow` to `CLI & Main Pipeline Orchestration`, `Answer Detection & Question Models`, `Pipeline Configuration Settings`, `PDF Page Rendering & Ingestion`?**
  _High betweenness centrality (0.087) - this node is a cross-community bridge._
- **Are the 7 inferred relationships involving `SurveyResult` (e.g. with `Path` and `Path`) actually correct?**
  _`SurveyResult` has 7 INFERRED edges - model-reasoned connections that need verification._
- **Are the 7 inferred relationships involving `QuestionResult` (e.g. with `InkStats` and `Question`) actually correct?**
  _`QuestionResult` has 7 INFERRED edges - model-reasoned connections that need verification._
- **What connects `Punto de entrada: procesa por lotes todos los PDF de input/.`, `Abre un dialogo nativo para seleccionar un archivo Excel existente.`, `Correccion geometrica del escaneo.  1. Deskew (por defecto): las lineas horizo` to the rest of the system?**
  _37 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `CLI & Main Pipeline Orchestration` be split into smaller, more focused modules?**
  _Cohesion score 0.12307692307692308 - nodes in this community are weakly interconnected._