// Mapeo visual del Excel compartido: hoja, filas, encabezados y valores permitidos.
import { api } from "./api.js";

const $ = (id) => document.getElementById(id);
const colLetter = (i) => { let s = ""; i++; while (i > 0) { const m = (i - 1) % 26; s = String.fromCharCode(65 + m) + s; i = Math.floor((i - 1) / 26); } return s; };

let tpl = null;
let sheets = [];
let columnSpecs = {}; // { colLetter: { type, options, constant_value } }
let allowedValues = {}; // { colLetter: [...] }
let onChange = () => {};

export function initExcel(changeCb) {
  onChange = changeCb;
  $("xl-file").onchange = upload;
  $("xl-sheet").onchange = () => { tpl.excel.sheet = $("xl-sheet").value; refreshHeaders(); };
  $("xl-header-row").onchange = () => setRow("header", +$("xl-header-row").value);
  $("xl-start-row").onchange = () => setRow("start", +$("xl-start-row").value);
  $("btn-automap").onclick = autoMap;
  $("btn-open-xl").onclick = () => showTab("xl");
  $("tab-pdf").onclick = () => showTab("pdf");
  $("tab-xl").onclick = () => showTab("xl");
  $("tab-test").onclick = () => showTab("test");
}

export function showTab(which) {
  $("tab-pdf").classList.toggle("active", which === "pdf");
  $("tab-xl").classList.toggle("active", which === "xl");
  $("tab-test").classList.toggle("active", which === "test");
  $("stage").classList.toggle("hidden", which !== "pdf");
  document.querySelectorAll(".pdf-only").forEach((el) => el.classList.toggle("hidden", which !== "pdf"));
  $("xl-preview").classList.toggle("hidden", which !== "xl");
  $("test-preview").classList.toggle("hidden", which !== "test");
}

export async function bindTemplate(template) {
  tpl = template;
  sheets = [];
  columnSpecs = {};
  allowedValues = {};
  $("xl-file").value = "";
  if (tpl.excel?.workbook_id) {
    try {
      sheets = (await api.getWorkbook(tpl.excel.workbook_id, 40)).sheets;
      const r = await api.headers(tpl.excel.workbook_id, tpl.excel.sheet, tpl.excel.header_row, tpl.excel.start_row);
      tpl.excel.headers = r.headers;
      tpl.excel._nextFree = r.next_free_row;
      allowedValues = r.allowed_values || {};
      columnSpecs = r.column_specs || {};
    } catch {
      tpl.excel = null;
    }
  }
  render();
}

async function upload(e) {
  const file = e.target.files[0];
  if (!file) return;
  try {
    const wb = await api.uploadWorkbook(file);
    const first = await api.getWorkbook(wb.workbook_id, 40);
    sheets = first.sheets;
    const guess = guessRows(sheets[0]);
    tpl.excel = {
      workbook_id: wb.workbook_id,
      file_name: wb.file_name,
      sheet: sheets[0]?.name ?? "",
      header_row: guess.header,
      start_row: guess.start,
      headers: {},
    };
    await refreshHeaders();
    showTab("xl");
  } catch (err) {
    alert("No se pudo leer el Excel:\n" + err.message);
  }
}

/** Heuristica: la fila de encabezados es la que tiene mas celdas de texto en las primeras filas. */
function guessRows(sheet) {
  if (!sheet) return { header: 1, start: 2 };
  let best = 0, header = 1;
  sheet.rows.slice(0, 10).forEach((r, i) => {
    const n = r.filter((v) => v && isNaN(+v)).length;
    if (n > best) { best = n; header = i + 1; }
  });
  let start = header + 1;
  while (start - 1 < sheet.rows.length && sheet.rows[start - 1].filter((v) => v && isNaN(+v)).length > best * 0.6) start++;
  return { header, start };
}

function setRow(kind, n) {
  if (!tpl.excel || !n || n < 1) return;
  if (kind === "header") {
    tpl.excel.header_row = n;
    if (tpl.excel.start_row <= n) tpl.excel.start_row = n + 1;
  } else {
    if (n <= tpl.excel.header_row) { alert("La captura debe empezar debajo de los encabezados."); render(); return; }
    tpl.excel.start_row = n;
  }
  refreshHeaders();
}

async function refreshHeaders() {
  if (!tpl.excel) return;
  try {
    const r = await api.headers(tpl.excel.workbook_id, tpl.excel.sheet, tpl.excel.header_row, tpl.excel.start_row);
    tpl.excel.headers = r.headers;
    tpl.excel._nextFree = r.next_free_row;
    allowedValues = r.allowed_values || {};
    columnSpecs = r.column_specs || {};
  } catch (err) {
    alert(err.message);
  }
  render();
  onChange();
}

async function autoMap() {
  if (!tpl.excel) return;
  const labels = tpl.fields.map((f) => f.label);
  const r = await api.headers(tpl.excel.workbook_id, tpl.excel.sheet, tpl.excel.header_row, null, labels);
  let n = 0;
  tpl.fields.forEach((f) => {
    const s = r.suggestions[f.label];
    if (s && !f.excel_column) {
      f.excel_column = s;
      const spec = r.column_specs?.[s];
      if (spec && !f.options.length && spec.options.length) f.options = spec.options;
      n++;
    }
  });
  onChange();
  render();
  alert(n ? `Se mapearon ${n} campo(s) automáticamente.` : "No se encontraron coincidencias nuevas.");
}

export function getColumnSpecs() { return columnSpecs; }
export function getAllowedValues() { return allowedValues; }
export function headerOptions() { return tpl?.excel?.headers ?? null; }

export function renderExcelGrid() { render(); }

function render() {
  const x = tpl?.excel;
  $("xl-config").classList.toggle("hidden", !x);
  $("xl-empty").classList.toggle("hidden", !!x);
  if (!x) { $("xl-grid").innerHTML = ""; return; }
  const catalogCount = Object.keys(allowedValues).length;
  $("xl-name").textContent = `${x.file_name || "Excel"} · siguiente fila libre: ${x._nextFree ?? "?"}` +
    (catalogCount ? ` · ${catalogCount} listas detectadas` : "");
  $("xl-sheet").innerHTML = sheets.map((s) => `<option${s.name === x.sheet ? " selected" : ""}>${esc(s.name)}</option>`).join("");
  $("xl-header-row").value = x.header_row;
  $("xl-start-row").value = x.start_row;

  const sheet = sheets.find((s) => s.name === x.sheet);
  if (!sheet) return;
  const mapped = new Map(tpl.fields.filter((f) => f.excel_column).map((f) => [f.excel_column.toUpperCase(), f.label]));
  const head = `<thead><tr><th></th>${Array.from({ length: sheet.max_col }, (_, i) => {
    const L = colLetter(i); const m = mapped.get(L);
    return `<th class="${m ? "mapped" : ""}" title="${m ? "← " + esc(m) : ""}">${L}${m ? " · " + esc(m) : ""}</th>`;
  }).join("")}</tr></thead>`;
  const body = sheet.rows.map((r, i) => {
    const n = i + 1;
    const cls = n === x.header_row ? "hdr" : n === x.start_row ? "start" : "";
    return `<tr data-row="${n}" class="${cls}"><th class="rn">${n}</th>${Array.from({ length: sheet.max_col }, (_, c) => `<td title="${esc(r[c] ?? "")}">${esc(r[c] ?? "")}</td>`).join("")}</tr>`;
  }).join("");
  $("xl-grid").innerHTML = head + `<tbody>${body}</tbody>`;
  $("xl-grid").querySelectorAll("tr[data-row]").forEach((tr) => (tr.onclick = () => {
    setRow(document.querySelector("input[name=xl-pick]:checked").value, +tr.dataset.row);
  }));
}

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
