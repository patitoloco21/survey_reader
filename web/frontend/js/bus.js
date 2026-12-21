// Observer minimo (pub/sub) para desacoplar las vistas entre si.
const handlers = {};
export const bus = {
  on(evt, fn) { (handlers[evt] ||= []).push(fn); },
  emit(evt, payload) { (handlers[evt] || []).forEach((fn) => fn(payload)); },
};
