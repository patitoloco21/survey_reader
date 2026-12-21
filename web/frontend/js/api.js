// Cliente HTTP: unico modulo que conoce las URLs del backend.
async function request(method, url, body, isForm = false) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    if (isForm) opts.body = body;
    else { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  }
  const res = await fetch(url, opts);
  if (!res.ok) {
    let detail = res.statusText;
    try { const j = await res.json(); detail = j.detail?.errors?.join("\n") ?? JSON.stringify(j.detail); } catch {}
    throw new Error(detail);
  }
  return res.json();
}

export const api = {
  info: () => request("GET", "/api/info"),
  listTemplates: () => request("GET", "/api/templates"),
  getTemplate: (id) => request("GET", `/api/templates/${id}`),
  saveTemplate: (t) => request("POST", "/api/templates", t),
  deleteTemplate: (id) => request("DELETE", `/api/templates/${id}`),
  uploadSample: (file) => { const f = new FormData(); f.append("file", file); return request("POST", "/api/samples", f, true); },
  testSample: (id, page, tpl) => request("POST", `/api/samples/${id}/pages/${page}/test`, tpl),
  uploadWorkbook: (file) => { const f = new FormData(); f.append("file", file); return request("POST", "/api/workbooks", f, true); },
  getWorkbook: (id, rows = 15) => request("GET", `/api/workbooks/${id}?rows=${rows}`),
  headers: (id, sheet, headerRow, startRow, labels = []) => {
    const q = new URLSearchParams({ sheet, header_row: headerRow });
    if (startRow) q.set("start_row", startRow);
    labels.forEach((l) => q.append("label", l));
    return request("GET", `/api/workbooks/${id}/headers?${q}`);
  },
  samplePageUrl: (id, page) => `/api/samples/${id}/pages/${page}.png`,
  createBatch: (templateId, file, startRow) => {
    const f = new FormData(); f.append("template_id", templateId); f.append("file", file);
    if (startRow) f.append("start_row", startRow);
    return request("POST", "/api/batches", f, true);
  },
  listBatches: () => request("GET", "/api/batches"),
  getBatch: (id) => request("GET", `/api/batches/${id}`),
  correct: (id, page, key, value) => request("PUT", `/api/batches/${id}/pages/${page}/fields/${encodeURIComponent(key)}`, { value }),
  cropUrl: (id, page, key) => `/api/batches/${id}/pages/${page}/crop/${encodeURIComponent(key)}.png`,
  exportUrl: (id, fmt) => `/api/batches/${id}/export.${fmt}`,
};
