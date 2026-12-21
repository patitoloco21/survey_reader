import { api } from "./api.js";
import { bus } from "./bus.js";
import { initTemplates } from "./templates.js";
import { initProcess } from "./batches.js";

function navigate(view) {
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
  document.querySelectorAll("header nav button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
}

document.querySelectorAll("header nav button").forEach((b) => (b.onclick = () => navigate(b.dataset.view)));
bus.on("navigate", navigate);

initProcess();          // se suscribe a "templates-changed" antes de cargar plantillas
await initTemplates();

api.info().then((i) => {
  const ia = i.ai_provider === "none" ? "desactivada" : `${i.ai_provider} (${i.ai_mode === "vision" ? "lee recortes" : "solo texto"})`;
  document.getElementById("info").textContent = `OCR local: ${i.ocr_engine} · IA: ${ia}`;
});
