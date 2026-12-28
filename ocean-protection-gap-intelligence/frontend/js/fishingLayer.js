// Fishing pressure layer (30 Nov): the "GFW: Global Fishing Watch" row of the filters panel and the
// "Pressure" category. Draws GET /layers/fishing (backend/services/fishing_grid.py): Global Fishing
// Watch AIS apparent fishing effort as grid cells, 1 degree on the world view, 0.5 degree at zoom 4-5
// and the native 0.1 degree cells from zoom 6, for the current view only. Cells are rated by fishing
// hours per km2: "high" = top 10% of cells (the pressured areas, darkest), "medium" = above the
// median (light). Below the median nothing is drawn.
// Shown while GFW is in the state's datasets, or while the category filter asks for "pressure";
// hidden by a category filter without "pressure" and by the overlap view. The country and name
// filters do not apply (cells have no country), and the row says so. Not clickable (canvas).
// Tells the legend what is drawn: window "fishinglayer", detail {on, year, resolution}.
// All text goes in with textContent.
import { API_BASE } from "./config.js";
import { map } from "./map.js";
import { getFilters, setFilters, subscribe } from "./state.js";
import { styleForFeature } from "./layerStyles.js";

const DATASET = "GFW";
const CATEGORY = "pressure";
const PANE = "fishingPane";
export const LEVEL_FILL = { high: 0.6, medium: 0.18 };
export const LEVEL_LABEL = {
  high: "High fishing pressure (top 10% of cells)",
  medium: "Medium fishing pressure (above the median cell)",
};
const OWN = ["loading...", "hidden by category filter", "not built yet", "failed to load",
  "country and name filters do not apply"];
const DEBOUNCE_MS = 250;

function announce(detail) {
  window.dispatchEvent(new CustomEvent("fishinglayer", { detail }));
}

export function isWanted(filters) {
  if (filters.overlap && filters.overlap !== "off") return false;
  const asked = filters.datasets.includes(DATASET) || filters.categories.includes(CATEGORY);
  return asked && (!filters.categories.length || filters.categories.includes(CATEGORY));
}

export function initFishingLayer() {
  const input = document.getElementById(`filter-dataset-${DATASET}`);
  const status = input ? input.closest(".filter-option").querySelector(".filter-status") : null;
  map.createPane(PANE).style.zIndex = 302; // above the WDPA layer's base (300), below MPAtlas (305) and regions (400)
  const base = styleForFeature({ dataset: DATASET });
  const renderer = L.canvas({ pane: PANE });
  const group = L.layerGroup();
  let updates = 0;
  let timer = null;
  let inflight = null;
  let lastKey = "";

  const say = (text) => {
    if (status) status.textContent = text;
  };
  const clearOwn = () => {
    if (status && OWN.includes(status.textContent)) say("");
  };

  function hide() {
    if (inflight) inflight.abort();
    inflight = null;
    group.clearLayers();
    if (map.hasLayer(group)) map.removeLayer(group);
    lastKey = "";
    announce({ on: false });
  }

  function viewParams() {
    const b = map.getBounds();
    const zoom = map.getZoom();
    const round = (v) => Math.round(v * 100) / 100;
    const box = [b.getWest(), Math.max(-90, b.getSouth()), b.getEast(), Math.min(90, b.getNorth())].map(round);
    return zoom <= 3 ? { zoom, query: `zoom=${zoom}` } : { zoom, query: `zoom=${zoom}&bbox=${box.join(",")}` };
  }

  function draw(body) {
    group.clearLayers();
    const res = body.resolution_deg;
    for (const [west, south, , , level] of body.cells) {
      const fill = LEVEL_FILL[level];
      if (fill === undefined) continue;
      // Leaflet draws the view's own copy of the world; a cell is drawn once at its longitude.
      L.rectangle([[south, west], [south + res, west + res]], {
        pane: PANE, renderer, interactive: false, stroke: level === "high", weight: 0.5,
        color: base.color, fillColor: base.color, fillOpacity: fill,
      }).addTo(group);
    }
    if (!map.hasLayer(group)) group.addTo(map);
  }

  async function refresh() {
    const token = ++updates;
    const filters = getFilters();
    if (!isWanted(filters)) {
      hide();
      if (filters.categories.length && !filters.categories.includes(CATEGORY) && filters.datasets.includes(DATASET)) {
        say("hidden by category filter");
      } else clearOwn();
      return;
    }
    const { zoom, query } = viewParams();
    if (query === lastKey) return;
    if (inflight) inflight.abort();
    const controller = new AbortController();
    inflight = controller;
    say("loading...");
    let body = null;
    try {
      const response = await fetch(`${API_BASE}/layers/fishing?${query}`, { signal: controller.signal });
      if (response.status === 503) {
        say("not built yet");
        setFilters({ datasets: getFilters().datasets.filter((id) => id !== DATASET) });
        return;
      }
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      body = await response.json();
    } catch (error) {
      if (error && error.name === "AbortError") return;
      say("failed to load");
      return;
    } finally {
      if (inflight === controller) inflight = null;
    }
    if (token !== updates || !isWanted(getFilters())) return;
    lastKey = query;
    draw(body);
    const f = getFilters();
    if (f.country || String(f.nameQuery || "").trim()) say("country and name filters do not apply");
    else clearOwn();
    announce({ on: true, year: body.year, resolution: body.resolution_deg, zoom, truncated: body.truncated });
  }

  function later() {
    clearTimeout(timer);
    timer = setTimeout(refresh, DEBOUNCE_MS);
  }

  subscribe(() => {
    lastKey = ""; // filters changed: ask again even for the same view
    refresh();
  });
  map.on("moveend", later);
  refresh();
}
