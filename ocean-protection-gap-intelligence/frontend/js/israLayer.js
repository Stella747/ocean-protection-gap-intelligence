// The ISRA layer (7 Dec): the "ISRA: important shark and ray areas" row of the filters panel. While ISRA is in
// the state's datasets, GET /layers/isra (about 2 MB, built by scripts/build_isra_layer.py) is loaded once and
// every Important Shark and Ray Area (IUCN SSC Shark Specialist Group) is drawn with the ISRA style of
// layerStyles.js. Like the WDPA and MPAtlas layers: outline and light fill only, not clickable (clicks still
// reach the layers below), the country and name filters and the category filter ("Should be protected") apply
// in the browser, and the overlap view hides it. regions.js never asks /regions for ISRA.
//
// LICENCE: the ISRA User Agreement (Feb 2026) forbids showing these shapes on a web map (terms 6 and 11). The
// team chose to show them on 7 Dec 2026 as an accepted risk (docs/data-licensing.md). Whenever the layer is
// on, the legend carries the required citation and a link to the ISRA e-atlas (legend.js, window "isralayer").
// The ISRA logo is never used (term 8). No years: the Protection over time card does not touch this layer.
// All text goes in with textContent.
import { API_BASE } from "./config.js";
import { map } from "./map.js";
import { getFilters, setFilters, subscribe } from "./state.js";
import { styleForFeature } from "./layerStyles.js";
import { whenBoundariesLoaded } from "./boundaries.js";
import { countryCodes, featureMatches } from "./wdpaFull.js";

const DATASET = "ISRA";
const CATEGORY = "important_area";
const PANE = "israPane";
const OWN = ["loading...", "hidden by category filter", "no areas match the country or name filter", "not built yet", "failed to load"];

// Tells the legend whether the layer is drawn: window "isralayer", detail {on, count}.
function announce(detail) {
  window.dispatchEvent(new CustomEvent("isralayer", { detail }));
}

export function initIsraLayer() {
  const input = document.getElementById(`filter-dataset-${DATASET}`);
  if (!input) return;
  const status = input.closest(".filter-option").querySelector(".filter-status");
  // Between the fishing grid (302) and MPAtlas (305); region overlays are at 400.
  map.createPane(PANE).style.zIndex = 303;
  const base = styleForFeature({ dataset: DATASET });
  const renderer = L.canvas({ pane: PANE });
  let data = null;
  let built = null; // { key, layer, count }
  let shown = null;
  let loading = false;
  let updates = 0;

  const say = (text) => {
    if (status) status.textContent = text;
  };
  const clearOwn = () => {
    if (status && OWN.includes(status.textContent)) say("");
  };
  const options = () => ({
    pane: PANE,
    renderer,
    interactive: false,
    style: () => ({
      color: base.color,
      weight: base.weight,
      dashArray: base.dashArray,
      fillColor: base.color,
      fillOpacity: base.fillOpacity,
    }),
  });

  function hide() {
    if (shown && map.hasLayer(shown)) map.removeLayer(shown);
    shown = null;
    announce({ on: false, count: 0 });
  }

  async function layerFor(filters) {
    const query = String(filters.nameQuery || "").trim().toLowerCase();
    const key = `${filters.country || ""}|${query}`;
    if (!built || built.key !== key) {
      if (filters.country) await whenBoundariesLoaded();
      const codes = countryCodes(filters.country);
      const features = (data.features || []).filter((f) => featureMatches(f.properties, codes, query));
      if (built && built.layer !== shown) built.layer.remove();
      built = { key, layer: L.geoJSON({ type: "FeatureCollection", features }, options()), count: features.length };
    }
    return built;
  }

  async function update() {
    const token = ++updates;
    const filters = getFilters();
    const overlapOn = filters.overlap && filters.overlap !== "off";
    if (overlapOn || !filters.datasets.includes(DATASET)) {
      hide();
      clearOwn();
      return;
    }
    if (filters.categories.length && !filters.categories.includes(CATEGORY)) {
      hide();
      say("hidden by category filter");
      return;
    }
    if (!data) {
      if (loading) return;
      loading = true;
      say("loading...");
      try {
        const response = await fetch(`${API_BASE}/layers/isra`);
        if (!response.ok) throw new Error(response.status === 503 ? "not built" : `HTTP ${response.status}`);
        data = await response.json();
        clearOwn();
      } catch (error) {
        say(String(error.message) === "not built" ? "not built yet" : "failed to load");
        // Untick the row so the box does not claim a layer that is not there.
        setFilters({ datasets: getFilters().datasets.filter((id) => id !== DATASET) });
        return;
      } finally {
        loading = false;
      }
      update(); // the state may have changed while loading
      return;
    }
    const target = await layerFor(filters);
    if (token !== updates) return;
    if (shown && shown !== target.layer && map.hasLayer(shown)) map.removeLayer(shown);
    if (!map.hasLayer(target.layer)) target.layer.addTo(map);
    shown = target.layer;
    if (target.count === 0) say("no areas match the country or name filter");
    else clearOwn();
    announce({ on: target.count > 0, count: target.count });
  }

  subscribe(update);
  update();
}
