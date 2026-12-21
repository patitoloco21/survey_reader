// Editor guiado de plantillas: checklist desde Excel, dibujo sin popups, mover/redimensionar y prueba en vivo.
import { api } from "./api.js";
import { bus } from "./bus.js";
import { bindTemplate, getColumnSpecs, headerOptions, initExcel, renderExcelGrid, showTab } from "./excel.js";

const $ = (id) => document.getElementById(id);
const slug = (s) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
const r4 = (n) => Math.round(n * 10000) / 10000;
const clamp01 = (n) => Math.min(1, Math.max(0, n));

const TYPE_LABEL = {
  text: "Texto",
  date: "Fecha",
  row_choice: "Fila IA",
  choice_text: "Lista",
  constant: "Fijo",
  checkbox: "Casilla",
  mark_choice: "Opciones OMR",
};

const state = {
  template: emptyTemplate(),
  selected: -1,
  page: 0,
  pages: 0,
  drawMode: null, // null | "field" | "mark" | "redraw"
  tested: false,
  notice: "", // mensaje de confirmacion en banner ("✅ Listo: Fecha")
};

function emptyTemplate() {
  return { id: "", name: "", description: "", sample_pdf: null, excel: null, fields: [] };
}

export async function initTemplates() {
  $("tpl-select").onchange = (e) => loadTemplate(e.target.value);
  $("tpl-name").oninput = (e) => (state.template.name = e.target.value);
  $("tpl-sample").onchange = onSampleUpload;
  $("btn-add-field").onclick = addFreeField;
  $("btn-add-mark").onclick = () => startDraw("mark");
  $("btn-redraw").onclick = () => startDraw("redraw");
  $("btn-make-const").onclick = makeConstant;
  $("btn-save-tpl").onclick = save;
  $("btn-del-tpl").onclick = remove;
  $("btn-del-field").onclick = deleteField;
  $("btn-test-tpl").onclick = runTest;
  $("chk-only-pending").onchange = renderChecklist;
  $("pg-prev").onclick = () => setPage(state.page - 1);
  $("pg-next").onclick = () => setPage(state.page + 1);
  window.addEventListener("keydown", (e) => { if (e.key === "Escape" && state.drawMode) stopDraw(); });
  bindFieldEditor();
  bindCanvasInteractions();
  initExcel(() => { render(); });
  await refreshList();
  await bindTemplate(state.template);
  render();
}

async function refreshList(selectId = "") {
  const list = await api.listTemplates();
  $("tpl-select").innerHTML = `<option value="">— Nueva plantilla —</option>` +
    list.map((t) => `<option value="${t.id}">${escapeHtml(t.name)}</option>`).join("");
  $("tpl-select").value = selectId;
  bus.emit("templates-changed", list);
}

async function loadTemplate(id) {
  state.template = id ? await api.getTemplate(id) : emptyTemplate();
  state.selected = -1;
  state.tested = false;
  state.notice = "";
  stopDraw();
  $("tpl-name").value = state.template.name;
  $("tpl-errors").textContent = "";
  state.pages = 0; state.page = 0;
  if (state.template.sample_pdf) {
    state.pages = 1;
    setPage(0, true);
  } else {
    $("stage-img").removeAttribute("src");
    $("pg-label").textContent = "Sin muestra";
  }
  await bindTemplate(state.template);
  render();
}

async function onSampleUpload(e) {
  const file = e.target.files[0];
  if (!file) return;
  const res = await api.uploadSample(file);
  state.template.sample_pdf = res.sample_id;
  state.pages = res.pages;
  setPage(0, true);
  showTab("pdf");
  render();
}

function setPage(p, force = false) {
  if (!state.template.sample_pdf) return;
  if (!force && (p < 0 || p >= state.pages)) return;
  state.page = Math.max(0, p);
  $("stage-img").src = api.samplePageUrl(state.template.sample_pdf, state.page);
  $("pg-label").textContent = `Página ${state.page + 1}${state.pages > 1 ? " / " + state.pages : ""}`;
}

function isFieldDone(f) {
  if (!f) return false;
  if (f.type === "constant") return true;
  if (f.type === "mark_choice") return f.mark_options.length >= 2;
  return !!f.roi;
}

function uniqueKey(base) {
  const keys = new Set(state.template.fields.map((f) => f.key));
  let k = base || "campo", i = 2;
  while (keys.has(k)) k = `${base}_${i++}`;
  return k;
}

// ---------------- Checklist guiado desde Excel ----------------
function pickColumn(colLetter, header) {
  const idx = state.template.fields.findIndex((f) => (f.excel_column || "").toUpperCase() === colLetter.toUpperCase());
  if (idx >= 0) {
    state.selected = idx;
    const f = state.template.fields[idx];
    if (f.type !== "constant" && !isFieldDone(f) && state.template.sample_pdf) {
      showTab("pdf");
      startDraw(f.type === "mark_choice" ? "mark" : "redraw");
    } else {
      if (f.type !== "constant") showTab("pdf");
      render();
    }
    return;
  }

  const spec = getColumnSpecs()[colLetter] || { type: "text", options: [], constant_value: "" };
  const field = {
    key: uniqueKey(slug(header) || colLetter.toLowerCase()),
    label: header,
    type: spec.type || "text",
    roi: null,
    excel_column: colLetter.toUpperCase(),
    hint: "",
    options: [...(spec.options || [])],
    mark_options: [],
    constant_value: spec.constant_value || "",
    required: false,
  };
  state.template.fields.push(field);
  state.selected = state.template.fields.length - 1;
  state.notice = "";

  if (field.type === "constant") {
    state.notice = `📌 "${field.label}" quedó como valor fijo (${field.constant_value || "escribe el valor"}). No necesitas dibujarlo.`;
    render();
    renderExcelGrid();
  } else if (state.template.sample_pdf) {
    showTab("pdf");
    startDraw("redraw");
  } else {
    state.notice = `Sube una cédula PDF para dibujar "${field.label}", o pulsa 📌 Valor fijo.`;
    render();
  }
}

function addFreeField() {
  if (!state.template.sample_pdf) {
    state.notice = "Primero sube una cédula de muestra (PDF).";
    renderBanner();
    return;
  }
  showTab("pdf");
  startDraw("field");
}

function makeConstant() {
  const f = state.template.fields[state.selected];
  if (!f) return;
  f.type = "constant";
  f.roi = null;
  stopDraw();
  state.notice = `📌 "${f.label}" ahora es valor fijo. Escríbelo en el panel izquierdo.`;
  render();
  setTimeout(() => $("fe-const").focus(), 0);
}

function nextPendingColumn() {
  const hdrs = headerOptions();
  if (!hdrs) return null;
  const doneCols = new Set(state.template.fields.filter(isFieldDone).map((f) => (f.excel_column || "").toUpperCase()));
  for (const [col, label] of Object.entries(hdrs)) {
    if (!doneCols.has(col.toUpperCase())) return { col, label };
  }
  return null;
}

// ---------------- Dibujo, mover y redimensionar ----------------
function startDraw(mode) {
  if (!state.template.sample_pdf) {
    state.notice = "Primero sube una cédula de muestra (PDF).";
    renderBanner();
    return;
  }
  if ((mode === "mark" || mode === "redraw") && state.selected < 0) return;
  state.drawMode = mode;
  $("stage").classList.add("drawing");
  render();
}

function stopDraw() {
  state.drawMode = null;
  $("stage").classList.remove("drawing");
  renderBanner();
}

function bindCanvasInteractions() {
  const stage = $("stage");
  let action = null; // { kind: "draw"|"move"|"resize", start, orig, el, roiRef, fieldIdx }

  const rel = (e) => {
    const r = $("stage-img").getBoundingClientRect();
    return { x: clamp01((e.clientX - r.left) / (r.width || 1)), y: clamp01((e.clientY - r.top) / (r.height || 1)) };
  };

  stage.addEventListener("mousedown", (e) => {
    if (state.drawMode) {
      e.preventDefault();
      const start = rel(e);
      const ghost = document.createElement("div");
      ghost.className = "box selected";
      stage.appendChild(ghost);
      action = { kind: "draw", start, ghost };
      return;
    }

    const handle = e.target.closest(".resize-handle");
    const box = e.target.closest(".box");
    if (!box) return;
    e.preventDefault();
    e.stopPropagation();
    const fieldIdx = +box.dataset.i;
    const markIdx = box.dataset.j !== undefined ? +box.dataset.j : -1;
    state.selected = fieldIdx;
    const f = state.template.fields[fieldIdx];
    const roi = markIdx >= 0 ? f.mark_options[markIdx].roi : f.roi;
    action = {
      kind: handle ? "resize" : "move",
      start: rel(e),
      orig: [...roi],
      fieldIdx,
      markIdx,
      box,
    };
    renderEditor();
    renderChecklist();
    renderFieldList();
    stage.querySelectorAll(".box").forEach((b) => b.classList.toggle("selected", +b.dataset.i === fieldIdx));
  });

  window.addEventListener("mousemove", (e) => {
    if (!action) return;
    const p = rel(e);
    if (action.kind === "draw") {
      Object.assign(action.ghost.style, boxStyle([
        Math.min(action.start.x, p.x), Math.min(action.start.y, p.y),
        Math.abs(p.x - action.start.x), Math.abs(p.y - action.start.y),
      ]));
      return;
    }
    const dx = p.x - action.start.x, dy = p.y - action.start.y;
    const [ox, oy, ow, oh] = action.orig;
    let next;
    if (action.kind === "move") {
      next = [r4(Math.min(1 - ow, Math.max(0, ox + dx))), r4(Math.min(1 - oh, Math.max(0, oy + dy))), ow, oh];
    } else {
      next = [ox, oy, r4(Math.max(0.01, Math.min(1 - ox, ow + dx))), r4(Math.max(0.006, Math.min(1 - oy, oh + dy)))];
    }
    Object.assign(action.box.style, boxStyle(next));
    action.next = next;
  });

  window.addEventListener("mouseup", (e) => {
    if (!action) return;
    const a = action;
    action = null;
    if (a.kind === "draw") {
      const p = rel(e);
      const roi = [r4(Math.min(a.start.x, p.x)), r4(Math.min(a.start.y, p.y)), r4(Math.abs(p.x - a.start.x)), r4(Math.abs(p.y - a.start.y))];
      a.ghost.remove();
      if (roi[2] < 0.005 || roi[3] < 0.003) return;
      onRoiDrawn(roi);
      return;
    }
    if (a.next) {
      const f = state.template.fields[a.fieldIdx];
      if (a.markIdx >= 0) f.mark_options[a.markIdx].roi = a.next;
      else f.roi = a.next;
      render();
    }
  });
}

function onRoiDrawn(roi) {
  const mode = state.drawMode;
  stopDraw();
  if (mode === "field") {
    const n = state.template.fields.length + 1;
    const label = `Campo ${n}`;
    state.template.fields.push({
      key: uniqueKey(`campo_${n}`), label, type: "text", roi, excel_column: null,
      hint: "", options: [], mark_options: [], constant_value: "", required: false,
    });
    state.selected = state.template.fields.length - 1;
    state.notice = `✅ Zona creada. Cambia su nombre y tipo en el panel izquierdo.`;
  } else if (mode === "mark") {
    const f = state.template.fields[state.selected];
    f.mark_options.push({ label: `Opción ${f.mark_options.length + 1}`, roi });
    state.notice = `✅ Opción agregada a "${f.label}". Edita su texto en el panel izquierdo.`;
  } else if (mode === "redraw") {
    const f = state.template.fields[state.selected];
    f.roi = roi;
    state.notice = `✅ Zona guardada para "${f.label}".`;
  }
  render();
  renderExcelGrid();
  if (mode === "field") setTimeout(() => { $("fe-label").focus(); $("fe-label").select(); }, 0);
}

const boxStyle = ([x, y, w, h]) => ({
  left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%`,
});

// ---------------- Render ----------------
function render() {
  renderWizard();
  renderBanner();
  renderBoxes();
  renderChecklist();
  renderFieldList();
  renderEditor();
}

function renderWizard() {
  const hasExcel = !!state.template.excel;
  const hasPdf = !!state.template.sample_pdf;
  const hasField = state.template.fields.some(isFieldDone);
  $("wz-1").classList.toggle("done", hasExcel);
  $("wz-2").classList.toggle("done", hasPdf);
  $("wz-3").classList.toggle("done", hasField);
  $("wz-4").classList.toggle("done", state.tested);
  $("btn-test-tpl").disabled = !hasPdf || !hasField;
}

function renderBanner() {
  const b = $("guide-banner");
  const f = state.template.fields[state.selected];
  if (state.drawMode) {
    let msg = "✏️ Arrastra sobre la cédula para dibujar la zona.";
    if (state.drawMode === "redraw" && f) {
      if (f.type === "row_choice") {
        const opts = f.options.length ? ` (${f.options.join(" / ")})` : "";
        msg = `✏️ Encierra TODA la fila de opciones para <b>${escapeHtml(f.label)}</b>${escapeHtml(opts)}.`;
      } else if (f.type === "date") {
        msg = `✏️ Encierra solo el espacio donde se escribe la <b>Fecha</b> (${escapeHtml(f.label)}).`;
      } else {
        msg = `✏️ Encierra solo el espacio escrito para <b>${escapeHtml(f.label)}</b>.`;
      }
    } else if (state.drawMode === "mark" && f) {
      msg = `✏️ Dibuja la casilla de una opción para <b>${escapeHtml(f.label)}</b>.`;
    }
    b.className = "guide-banner";
    b.innerHTML = `<span>${msg}</span><span class="spacer"></span><button id="btn-cancel-draw" class="small-btn">Cancelar (Esc)</button>`;
    b.classList.remove("hidden");
    $("btn-cancel-draw").onclick = stopDraw;
    return;
  }

  if (state.notice) {
    const nxt = nextPendingColumn();
    b.className = "guide-banner ok";
    b.innerHTML = `<span>${escapeHtml(state.notice)}</span>` +
      (nxt ? `<span class="spacer"></span><button id="btn-next-col" class="small-btn primary">Siguiente: ${nxt.col} · ${escapeHtml(nxt.label.slice(0, 32))} →</button>` : "");
    b.classList.remove("hidden");
    const nb = $("btn-next-col");
    if (nb) nb.onclick = () => pickColumn(nxt.col, nxt.label);
    return;
  }

  b.classList.add("hidden");
}

function renderBoxes() {
  const stage = $("stage");
  stage.querySelectorAll(".box").forEach((b) => b.remove());
  state.template.fields.forEach((f, i) => {
    if (f.type === "constant") return;
    const items = f.type === "mark_choice"
      ? f.mark_options.map((o, j) => ({ roi: o.roi, text: `${f.label}: ${o.label}`, j }))
      : f.roi ? [{ roi: f.roi, text: f.label, j: -1 }] : [];
    for (const item of items) {
      const b = document.createElement("div");
      b.className = `box type-${f.type}${i === state.selected ? " selected" : ""}${f.type === "mark_choice" ? " mark" : ""}`;
      b.dataset.i = i;
      if (item.j >= 0) b.dataset.j = item.j;
      Object.assign(b.style, boxStyle(item.roi));
      b.innerHTML = `<span>${escapeHtml(item.text)}</span><div class="resize-handle" title="Arrastrar para cambiar tamaño"></div>`;
      stage.appendChild(b);
    }
  });
}

function renderChecklist() {
  const hdrs = headerOptions();
  $("checklist-box").classList.toggle("hidden", !hdrs);
  if (!hdrs) return;
  const specs = getColumnSpecs();
  const byCol = new Map(state.template.fields.filter((f) => f.excel_column).map((f) => [f.excel_column.toUpperCase(), f]));
  const entries = Object.entries(hdrs);
  const doneCount = entries.filter(([c]) => isFieldDone(byCol.get(c.toUpperCase()))).length;
  $("chk-summary").textContent = `${doneCount} de ${entries.length} columnas configuradas. Haz clic en cualquiera para marcarla.`;

  const onlyPending = $("chk-only-pending").checked;
  const selCol = (state.template.fields[state.selected]?.excel_column || "").toUpperCase();
  const items = entries.filter(([c]) => !onlyPending || !isFieldDone(byCol.get(c.toUpperCase())));
  $("excel-checklist").innerHTML = items.map(([col, label]) => {
    const f = byCol.get(col.toUpperCase());
    const done = isFieldDone(f);
    const spec = specs[col] || {};
    const typeKey = f ? f.type : (spec.type || "text");
    const icon = !done ? "⬜" : (f.type === "constant" ? "📌" : "✅");
    const tagText = f?.type === "constant" ? (f.constant_value || "Fijo")
      : (spec.options?.length && !f ? `${spec.options.length} opc.` : (TYPE_LABEL[typeKey] || typeKey));
    return `<li data-col="${col}" data-label="${escapeHtml(label)}" class="${done ? "done" : ""}${col.toUpperCase() === selCol ? " active" : ""}">
      <span>${icon}</span><b>${col}</b>
      <span class="chk-label" title="${escapeHtml(label)}">${escapeHtml(label)}</span>
      <span class="tag ${typeKey}">${escapeHtml(tagText)}</span>
    </li>`;
  }).join("") || `<li class="muted">¡Todas las columnas listas!</li>`;
  $("excel-checklist").querySelectorAll("li[data-col]").forEach((li) => {
    li.onclick = () => pickColumn(li.dataset.col, li.dataset.label);
  });
}

function renderFieldList() {
  $("fields-heading").textContent = `Campos configurados (${state.template.fields.length})`;
  $("field-list").innerHTML = state.template.fields.map((f, i) => `
    <li data-i="${i}" class="${i === state.selected ? "selected" : ""}">
      <span><i class="dot ${f.type}"></i>${escapeHtml(f.label)}</span>
      <small>${TYPE_LABEL[f.type] || f.type}${f.excel_column ? " · " + f.excel_column : ""}${isFieldDone(f) ? "" : " ⚠️"}</small>
    </li>`).join("");
  $("field-list").querySelectorAll("li").forEach((li) => (li.onclick = () => {
    state.selected = +li.dataset.i;
    stopDraw();
    render();
  }));
}

function renderEditor() {
  const f = state.template.fields[state.selected];
  $("field-editor").classList.toggle("hidden", !f);
  if (!f) return;
  $("fe-label").value = f.label;
  $("fe-key").value = f.key;
  $("fe-type").value = f.type;
  $("fe-const").value = f.constant_value || "";
  $("fe-col").value = f.excel_column || "";
  const hdrs = headerOptions();
  $("fe-col-select").classList.toggle("hidden", !hdrs);
  $("fe-col").classList.toggle("hidden", !!hdrs);
  if (hdrs) {
    $("fe-col-select").innerHTML = `<option value="">— No capturar en Excel —</option>` +
      Object.entries(hdrs).map(([L, h]) => `<option value="${L}"${L === (f.excel_column || "").toUpperCase() ? " selected" : ""}>${L} · ${escapeHtml(h)}</option>`).join("");
  }
  $("fe-hint").value = f.hint || "";
  $("fe-options").value = (f.options || []).join("\n");
  $("fe-required").checked = !!f.required;

  const isConst = f.type === "constant";
  const usesOptions = f.type === "choice_text" || f.type === "row_choice";
  const isMark = f.type === "mark_choice";
  document.querySelectorAll(".const-only").forEach((el) => el.classList.toggle("hidden", !isConst));
  document.querySelectorAll(".non-const-only").forEach((el) => el.classList.toggle("hidden", isConst));
  document.querySelector(".opt-only").classList.toggle("hidden", !usesOptions);
  document.querySelector(".mark-only").classList.toggle("hidden", !isMark);
  $("btn-redraw").classList.toggle("hidden", isConst || isMark);

  $("mark-list").innerHTML = (f.mark_options || []).map((o, j) =>
    `<li><input data-j="${j}" value="${escapeHtml(o.label)}" /> <button data-del="${j}">✕</button></li>`).join("");
  $("mark-list").querySelectorAll("input").forEach((inp) => (inp.oninput = () => { f.mark_options[+inp.dataset.j].label = inp.value; renderBoxes(); }));
  $("mark-list").querySelectorAll("button").forEach((b) => (b.onclick = () => { f.mark_options.splice(+b.dataset.del, 1); render(); }));
}

function bindFieldEditor() {
  const upd = (prop, fn = (v) => v, rerender = false) => (e) => {
    const f = state.template.fields[state.selected];
    if (!f) return;
    f[prop] = fn(e.target.type === "checkbox" ? e.target.checked : e.target.value);
    if (rerender) { render(); renderExcelGrid(); }
  };
  $("fe-label").onchange = upd("label", (v) => v, true);
  $("fe-key").onchange = upd("key", (v) => slug(v), true);
  $("fe-type").onchange = upd("type", (v) => v, true);
  $("fe-const").oninput = upd("constant_value", (v) => v, false);
  $("fe-const").onchange = () => renderChecklist();
  $("fe-col").onchange = upd("excel_column", (v) => v.trim().toUpperCase() || null, true);
  $("fe-col-select").onchange = upd("excel_column", (v) => v || null, true);
  $("fe-hint").oninput = upd("hint");
  $("fe-options").oninput = upd("options", (v) => v.split("\n").map((s) => s.trim()).filter(Boolean));
  $("fe-required").onchange = upd("required");
}

function deleteField() {
  if (state.selected < 0) return;
  state.template.fields.splice(state.selected, 1);
  state.selected = -1;
  state.notice = "";
  render();
  renderExcelGrid();
}

// ---------------- Prueba en vivo ----------------
async function runTest() {
  if (!state.template.sample_pdf) return;
  showTab("test");
  $("test-body").innerHTML = `<p class="muted">⏳ Leyendo página ${state.page + 1}…</p>`;
  try {
    const res = await api.testSample(state.template.sample_pdf, state.page, {
      ...state.template,
      name: state.template.name || "Prueba",
    });
    state.tested = true;
    renderWizard();
    const rows = Object.values(res.fields).map((f) => `
      <tr>
        <td><b>${escapeHtml(f.label)}</b></td>
        <td>${escapeHtml(f.value || "—")}</td>
        <td>${Math.round(f.confidence * 100)}% <small class="muted">${escapeHtml(f.source)}</small></td>
        <td><span class="badge ${f.status}">${f.status}</span> <small class="muted">${escapeHtml(f.note)}</small></td>
      </tr>`).join("");
    $("test-body").innerHTML = rows
      ? `<h3>Lectura de prueba (página ${state.page + 1})</h3>
         <table class="table"><thead><tr><th>Campo</th><th>Valor leído</th><th>Confianza</th><th>Estado</th></tr></thead><tbody>${rows}</tbody></table>
         <p class="help">Si algún valor no salió bien, vuelve a la pestaña <b>Cédula</b>, ajusta su cuadro o sus opciones, y prueba de nuevo.</p>`
      : `<p class="muted">No hay campos listos todavía (dibuja una zona o agrega un valor fijo).</p>`;
  } catch (err) {
    $("test-body").innerHTML = `<p class="errors">Error al probar: ${escapeHtml(err.message)}</p>`;
  }
}

async function save() {
  $("tpl-errors").textContent = "";
  try {
    const saved = await api.saveTemplate(state.template);
    state.template = saved;
    await bindTemplate(saved);
    await refreshList(saved.id);
    $("tpl-errors").innerHTML = `<span style="color:var(--success)">✔ Plantilla guardada</span>`;
    render();
  } catch (err) {
    $("tpl-errors").textContent = err.message;
  }
}

async function remove() {
  if (!state.template.id || !confirm(`¿Eliminar la plantilla "${state.template.name}"?`)) return;
  await api.deleteTemplate(state.template.id);
  await refreshList();
  loadTemplate("");
}

export function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
