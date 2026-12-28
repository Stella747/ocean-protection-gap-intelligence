// "Well protected" card (#well-protected-panel), 26 Nov. Optional requirement: "shows which important
// areas are already well protected, using MPAtlas protection-level data".
//
// A checkbox draws GET /well-protected: important areas (EBSA, IMMA, KBA, ISRA) of which at least
// min_pct percent (metrics.json, 50) lies inside MPAtlas zones at the highly protected levels (full,
// high), computed by scripts/build_gaps.py. The country filter applies (iso3). Heavy dark-green
// outline (#003000, 9.2:1 on OSM water; CIEDE2000 22.9 from the nearest map colour) with a lighter
// green fill; a tooltip names the area and its share. Not stored in the filter state or share links.
// Tells the legend what is drawn: window "wellprotectedresult", detail {on, datasets}.
// All text goes in with textContent (the tooltip gets a DOM element).
import { API_BASE } from "./config.js";
import { map } from "./map.js";
import { getFilters, subscribe } from "./state.js";
import { buildLevelKey } from "./mpatlasLayer.js";

export const WELL_OUTLINE = "#003000";
export const WELL_FILL = "#66bb6a";
export const WELL_STYLE = { color: WELL_OUTLINE, weight: 3, fillColor: WELL_FILL, fillOpacity: 0.45 };
const TIMEOUT_MS = 30000;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function wellUrl(country) {
  return `${API_BASE}/well-protected${country ? `?iso3=${encodeURIComponent(country)}` : ""}`;
}

export function initWellProtected() {
  const root = document.getElementById("well-protected-panel");
  if (!root) return;
  const title = el("h2", "", "Well protected");
  title.id = "well-protected-title";
  root.setAttribute("aria-labelledby", title.id);
  const row = el("div", "filter-option");
  const box = el("input");
  box.type = "checkbox";
  box.id = "well-protected-toggle";
  const label = el("label", "", "Show important areas that are already well protected");
  label.htmlFor = box.id;
  row.append(box, label);
  const status = el("p", "hint");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  const note = el("p", "hint", "Well protected: at least half of the important area lies in MPAtlas zones graded full or high protection. Indicative only: zones MPAtlas has not graded do not count.");
  // The levels behind "well protected", with a button to shade them on the map (mpatlasLayer.js).
  root.replaceChildren(title, row, status, note, buildLevelKey("well"));

  map.createPane("wellPane").style.zIndex = 415; // above overlaps (410), below gaps (420)
  let layer = null;
  let counter = 0;
  let lastCountry;
  const say = (text) => {
    status.textContent = text;
  };
  const announce = (on, datasets = []) =>
    window.dispatchEvent(new CustomEvent("wellprotectedresult", { detail: { on, datasets } }));
  const clear = () => {
    if (layer) map.removeLayer(layer);
    layer = null;
  };

  async function refresh() {
    const id = ++counter;
    const country = getFilters().country;
    lastCountry = country;
    if (!box.checked) {
      clear();
      say("");
      announce(false);
      return;
    }
    say("Loading...");
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
    let body = null;
    let problem = null;
    try {
      const response = await fetch(wellUrl(country), { signal: controller.signal });
      if (response.ok) body = await response.json();
      else problem = response.status === 503 ? "This has not been built yet." : "Could not load the well protected areas.";
    } catch (err) {
      problem = "Could not reach the server.";
    } finally {
      clearTimeout(timer);
    }
    if (id !== counter) return;
    clear();
    if (!body) {
      say(problem);
      announce(false);
      return;
    }
    const features = body.features || [];
    if (!features.length) {
      say(country ? "No well protected important areas for this country." : "No well protected important areas.");
      announce(true, []);
      return;
    }
    layer = L.geoJSON(body, {
      pane: "wellPane",
      style: () => ({ ...WELL_STYLE }),
      onEachFeature: (feature, leafletLayer) => {
        const p = feature.properties || {};
        const tip = el("span", "", `${p.name || "Unnamed"} (${p.dataset}): ${Number(p.pct_highly_protected).toLocaleString("en-GB", { maximumFractionDigits: 1 })}% in full or high protection`);
        leafletLayer.bindTooltip(tip, { sticky: true });
      },
    }).addTo(map);
    const datasets = Array.from(new Set(features.map((f) => (f.properties || {}).dataset).filter(Boolean)));
    say(`${features.length} well protected important area${features.length === 1 ? "" : "s"}${country ? ` in or near ${country}` : ""}.`);
    announce(true, datasets);
  }

  box.addEventListener("change", refresh);
  subscribe((filters) => {
    if (filters.country !== lastCountry && box.checked) refresh();
  });
}
