// Shared filter state (docs/contracts.md section 4).
// Controls write with setFilters; modules read with getFilters and subscribe.
// datasets: [] and categories: [] mean "all". country is an ISO3 code or null.
// gapsMode (boolean) turns the gap layer on; gapTypes lists important-area
// dataset ids for it, and [] means every type (same rule as datasets).
// Datasets ticked when the page opens (decision 24 Nov): the map is the page's
// centerpiece, so it should not start empty. The map draws only ticked datasets.
// WDPA is shown as two layers, MPA (protected areas) and OECM (other effective area-based
// conservation measures); "WDPA" in a datasets list (old share links, chat) means both.
export const WDPA_LAYERS = ["MPA", "OECM"];
const INITIAL_DATASETS = ["MPA", "EBSA"];

// A datasets list with "WDPA" replaced by MPA and OECM, in place, without repeats.
export function expandWdpa(ids) {
  if (!Array.isArray(ids)) return ids;
  const out = [];
  for (const id of ids) {
    for (const part of id === "WDPA" ? WDPA_LAYERS : [id]) if (!out.includes(part)) out.push(part);
  }
  return out;
}
// "Select several" mode (map tools button, 6 Dec): while on, a plain click on a country adds it to
// the selection like ctrl or cmd click. Not part of the filter state or share links.
export const selectMode = { on: false };

const state = {
  datasets: INITIAL_DATASETS.slice(),
  country: null,
  // Several countries selected at once (26 Nov, decision B option a): 2 to MAX_SELECTED ISO3
  // codes shown together by countryCompare.js, or [] for none. `country` stays the one focused
  // country (the last one added) that the map layers, stats panel and national view use.
  countries: [],
  // Name of a custom region defined in chat ("Pacific region") for the countries above; "" for a
  // plain multi-selection. Any other change of `countries` clears it (26 Nov).
  regionName: "",
  // Overlap view (26 Nov, overlaps.js): "off" (layers on top of each other, the default), "types"
  // (where the ticked important-area datasets overlap) or "categories" (only where the ticked
  // categories overlap). While it is not "off", regions.js and wdpaFull.js draw nothing.
  overlap: "off",
  categories: [],
  nameQuery: "",
  gapsMode: false,
  gapTypes: [],
};
const listeners = new Set();

// Copy of one value (arrays are copied, primitives returned as is).
function copy(value) {
  return Array.isArray(value) ? value.slice() : value;
}

// Equality by content: arrays compare element by element.
function same(a, b) {
  if (Array.isArray(a) && Array.isArray(b)) {
    return a.length === b.length && a.every((item, i) => item === b[i]);
  }
  return a === b;
}

// Returns a copy, so callers cannot change the internal state.
export function getFilters() {
  const out = {};
  for (const key of Object.keys(state)) out[key] = copy(state[key]);
  return out;
}

export const MAX_SELECTED = 25; // the report endpoint's limit
export const OVERLAP_MODES = ["off", "types", "categories"];

// A list of country codes: trimmed, upper case, 3 letters, no repeats, at most MAX_SELECTED.
export function cleanCountries(list) {
  const out = [];
  for (const item of Array.isArray(list) ? list : []) {
    const code = String(item || "").trim().toUpperCase();
    if (/^[A-Z]{3}$/.test(code) && !out.includes(code) && out.length < MAX_SELECTED) out.push(code);
  }
  return out;
}

// Sets the selected countries: 2 or more become `countries` with the last one as `country`;
// one becomes a plain single selection; none clears both.
export function setSelection(list) {
  const codes = cleanCountries(list);
  if (codes.length >= 2) setFilters({ countries: codes, country: codes[codes.length - 1] });
  else setFilters({ countries: [], country: codes[0] || null });
}

// Adds a country to the selection, or removes it when it is already there (ctrl or cmd click).
// A single selected country is the start of the list.
export function toggleCountry(iso3) {
  const code = String(iso3 || "").trim().toUpperCase();
  if (!/^[A-Z]{3}$/.test(code)) return;
  const f = getFilters();
  const current = f.countries.length ? f.countries : f.country ? [f.country] : [];
  setSelection(current.includes(code) ? current.filter((c) => c !== code) : current.concat(code));
}

// Merges known keys only. Notifies once, and only if something changed.
// Setting `country` without `countries` (a plain click, the search box, chat, a share link)
// ends a multi-country selection.
export function setFilters(partial) {
  if (!partial || typeof partial !== "object") return;
  let has = (key) => Object.prototype.hasOwnProperty.call(partial, key);
  if (has("country") && !has("countries")) partial = { ...partial, countries: [] };
  // A changed selection drops the custom region's name unless the same call sets it (chat).
  if (Object.prototype.hasOwnProperty.call(partial, "countries") && !has("regionName")) partial = { ...partial, regionName: "" };
  has = (key) => Object.prototype.hasOwnProperty.call(partial, key);
  let changed = false;
  for (const key of Object.keys(state)) {
    if (!has(key)) continue;
    let next = partial[key];
    if (key === "datasets") next = expandWdpa(next);
    if (key === "countries") next = cleanCountries(next);
    if (key === "overlap" && !OVERLAP_MODES.includes(next)) continue; // unknown values are ignored
    if (key === "regionName") next = typeof next === "string" ? next.trim().slice(0, 60) : "";
    if (same(state[key], next)) continue;
    state[key] = copy(next);
    changed = true;
  }
  if (!changed) return;
  // Iterate a copy so (un)subscribing inside a listener is safe.
  for (const fn of Array.from(listeners)) {
    try {
      fn(getFilters());
    } catch (err) {
      console.error("filter listener failed", err);
    }
  }
}

// Registers fn; returns a function that removes it.
export function subscribe(fn) {
  if (typeof fn !== "function") return () => {};
  listeners.add(fn);
  return () => listeners.delete(fn);
}

// Debug handle for the browser console, like the window.__demo* globals.
window.__filterState = { getFilters, setFilters, subscribe };
