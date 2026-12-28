// The map region the user clicked, kept so the chat can answer "tell me about the selected region".
// Only six public fields are copied (no geometry, no other properties). The user's own uploaded
// files (dataset UPLOADED) are never kept, so they cannot be sent to the server.
// Names come from the datasets: show them with textContent only.
const FIELDS = ["region_id", "name", "dataset", "region_type", "iso3", "area_km2"];

let current = null;
const listeners = new Set();

function copySix(props) {
  if (!props || typeof props !== "object") return null;
  if (props.dataset === "UPLOADED" || typeof props.dataset !== "string" || !props.dataset) return null;
  const out = {};
  for (const key of FIELDS) {
    const value = props[key];
    if (value === undefined || value === null || value === "") continue;
    if (key === "area_km2") {
      const n = Number(value);
      if (Number.isFinite(n) && n >= 0) out[key] = n;
    } else if (typeof value === "string" || typeof value === "number") {
      out[key] = String(value);
    }
  }
  return out.name ? out : null;
}

function notify() {
  for (const fn of listeners) fn(current);
}

/** Remember a clicked region (a copy of the six fields). Returns the copy, or null when ignored. */
export function setSelectedRegion(props) {
  current = copySix(props);
  notify();
  return current;
}

export function getSelectedRegion() {
  return current ? { ...current } : null;
}

export function clearSelectedRegion() {
  if (current === null) return;
  current = null;
  notify();
}

/** Call fn(region|null) whenever the selection changes. Returns an unsubscribe function. */
export function subscribeSelectedRegion(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
