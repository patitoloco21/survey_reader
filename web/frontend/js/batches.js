// Procesamiento de lotes y revision humana.
import { api } from "./api.js";
import { bus } from "./bus.js";
import { escapeHtml } from "./templates.js";

const $ = (id) => document.getElementById(id);
let templates = [];
let current = null; // lote abierto en revision
let pollTimer = null;

export function initProcess() {
  bus.on("templates-changed", (list) => {
    templates = list;
    $("proc-tpl").innerHTML = list.map((t) => `<option value="${t.id}">${escapeHtml(t.name)}</option>`).join("") ||
      `<option value="">(Crea primero una plantilla)</option>`;
    onTemplatePicked();
  });
  $("proc-tpl").onchange = onTemplatePicked;
  $("btn-process").onclick = startBatch;
  $("only-review").onchange = () => current && renderReview(current);
  refreshBatches();
}

async function onTemplatePicked() {
  const t = templates.find((x) => x.id === $("proc-tpl").value);
  const x = t?.excel;
  $("proc-row-wrap").classList.toggle("hidden", !x);
  $("proc-start-row").value = "";
  if (!x) return;
  try {
    const r = await api.headers(x.workbook_id, x.sheet, x.header_row, x.start_row);
    $("proc-start-row").placeholder = `Automático: fila ${r.next_free_row}`;
    $("proc-row-hint").textContent = `Hoja "${x.sheet}" de ${x.file_name}. Déjalo vacío para usar la siguiente fila libre (${r.next_free_row}).`;
  } catch { $("proc-row-hint").textContent = ""; }
}

async function startBatch() {
  const tpl = $("proc-tpl").value, file = $("proc-file").files[0];
  if (!tpl || !file) { alert("Elige una plantilla y un PDF."); return; }
  $("btn-process").disabled = true;
  try {
    const b = await api.createBatch(tpl, file, $("proc-start-row").value || null);
    poll(b.id);
  } catch (e) {
    $("proc-status").textContent = "Error: " + e.message;
    $("btn-process").disabled = false;
  }
}

function poll(id) {
  clearInterval(pollTimer);
  const tick = async () => {
    const b = await api.getBatch(id);
    const pct = b.total_pages ? Math.round((b.processed_pages / b.total_pages) * 100) : 0;
    $("proc-status").innerHTML = `<div class="progress"><div style="width:${pct}%"></div></div>
      <span class="badge ${b.state}">${b.state}</span> ${b.processed_pages}/${b.total_pages} páginas ${b.error ? "· " + escapeHtml(b.error) : ""}`;
    if (b.state === "done" || b.state === "failed") {
      clearInterval(pollTimer);
      $("btn-process").disabled = false;
      refreshBatches();
      if (b.state === "done") openBatch(b.id);
    }
  };
  tick();
  pollTimer = setInterval(tick, 1500);
}

async function refreshBatches() {
  const list = await api.listBatches();
  const name = (id) => templates.find((t) => t.id === id)?.name ?? id;
  $("batch-table").querySelector("tbody").innerHTML = list.map((b) => `
    <tr><td>${b.created_at.replace("T", " ")}</td><td>${escapeHtml(b.pdf_name)}</td><td>${escapeHtml(name(b.template_id))}</td>
    <td><span class="badge ${b.state}">${b.state}</span></td><td>${b.processed_pages}/${b.total_pages}</td>
    <td><button data-open="${b.id}">Revisar</button></td></tr>`).join("");
  document.querySelectorAll("[data-open]").forEach((btn) => (btn.onclick = () => openBatch(btn.dataset.open)));
}

async function openBatch(id) {
  current = await api.getBatch(id);
  bus.emit("navigate", "review");
  renderReview(current);
}

function renderReview(b) {
  $("review-title").textContent = `Lote: ${b.pdf_name} (${b.pages.length} cédulas)`;
  for (const [btn, fmt] of [["btn-xlsx", "xlsx"], ["btn-csv", "csv"]]) {
    $(btn).href = api.exportUrl(b.id, fmt);
    $(btn).classList.remove("hidden");
  }
  const only = $("only-review").checked;
  const pages = b.pages.filter((p) => !only || p.needs_review);
  $("review-body").innerHTML = pages.map((p) => `
    <div class="page-card ${p.needs_review ? "review" : ""}">
      <h4>Cédula ${p.page_index + 1} ${p.needs_review ? "⚠️ requiere revisión" : "✔"}</h4>
      <table class="table"><thead><tr><th>Campo</th><th>Recorte</th><th>Valor</th><th>OCR original</th><th>Confianza</th><th>Estado</th></tr></thead><tbody>
      ${Object.values(p.fields).map((f) => `
        <tr><td>${escapeHtml(f.label)}</td>
        <td><img class="crop" loading="lazy" src="${api.cropUrl(b.id, p.page_index, f.key)}" /></td>
        <td><input class="value" data-page="${p.page_index}" data-key="${escapeHtml(f.key)}" value="${escapeHtml(f.value)}" /></td>
        <td class="muted">${escapeHtml(f.raw_text)}</td>
        <td>${Math.round(f.confidence * 100)}% <small class="muted">${f.source}</small></td>
        <td><span class="badge ${f.status}">${f.status}</span> <small class="muted">${escapeHtml(f.note)}</small></td></tr>`).join("")}
      </tbody></table>
    </div>`).join("") || `<p class="muted">Nada pendiente 🎉</p>`;

  $("review-body").querySelectorAll("input.value").forEach((inp) => {
    inp.onchange = async () => {
      current = await api.correct(b.id, +inp.dataset.page, inp.dataset.key, inp.value);
      const badge = inp.closest("tr").querySelector(".badge");
      badge.className = "badge corrected"; badge.textContent = "corrected";
    };
  });
}
