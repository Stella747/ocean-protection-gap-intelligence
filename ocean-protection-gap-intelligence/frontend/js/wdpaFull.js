// The full WDPA layer, shown as two map layers (26 Nov): "MPA: marine protected areas" and
// "OECM: other effective area-based conservation measures", two rows in the Datasets group of the
// filters panel (the filter state, so chat commands work too). While MPA or OECM is in the state's
// datasets, GET /layers/wdpa (about 16 MB, built by scripts/build_wdpa_layer.py) is loaded once and
// every WDPA polygon that counts as protected is drawn, MPA and OECM each in their own style.
// The layer file has no site type, so GET /layers/wdpa/site-types (the OECM region_ids of the
// newest snapshot, a few hundred) is loaded with it; every other feature is an MPA. If that list
// cannot be loaded, MPAs and OECMs cannot be told apart: everything is drawn as MPA and the OECM row
// says so. regions.js never asks /regions for WDPA, MPA or OECM, so this is the only way they
// appear on the map.
// Limits, on purpose: the layer is outline only (not clickable, so clicks still reach the layers
// below). The country and name filters apply to it (24 Nov), with the same rules as GET /regions: a
// country matches its own ISO3 and its territory codes (from the EEZ layer, ISO_TER1 under that
// ISO_SOV1), and the name search is a case-insensitive substring. They are applied in the browser on
// the data already loaded: no new request. The category filter applies too: the layer is hidden
// unless "Already protected" is among the ticked categories (or none is ticked). Nothing ticked means
// "all" for the other datasets, but MPA and OECM are only drawn when ticked, because of the size.
// All text goes in with textContent.
import { API_BASE } from "./config.js";
import { map } from "./map.js";
import { getFilters, setFilters, subscribe, WDPA_LAYERS } from "./state.js";
import { styleForFeature } from "./layerStyles.js";
import { getCountryLayers, whenBoundariesLoaded } from "./boundaries.js";
import { applyYear, boosted, featuresHaveYears, getTimelineYear, reportMapLayer, YEAR_EVENT } from "./timelineYear.js";

const PANE = "wdpaFullPane";
const CATEGORY = "protected_area";
const LOADING = "loading...";
const NO_MATCH = "no areas match the country or name filter";
const NO_SPLIT = "cannot be told apart from MPAs right now";
const OWN_TEXTS = [LOADING, "hidden by category filter", NO_MATCH, NO_SPLIT];

// Codes a country filter matches: the code itself and its territory codes (ISO_TER1 of the EEZ
// pieces indexed under that sovereign), the same rule GET /regions uses with eez.parquet.
export function countryCodes(country) {
  const code = String(country || "").trim().toUpperCase();
  if (!code) return null;
  const codes = new Set([code]);
  for (const layer of getCountryLayers(code).eez) {
    const ter = layer.feature && layer.feature.properties && layer.feature.properties.ISO_TER1;
    if (typeof ter === "string" && /^[A-Za-z]{3}$/.test(ter.trim())) codes.add(ter.trim().toUpperCase());
  }
  return codes;
}

// True when a feature passes the country and name filters (semicolon-separated iso3, as in /regions).
export function featureMatches(props, codes, query) {
  if (codes) {
    const tokens = String((props && props.iso3) || "").split(";").map((t) => t.trim().toUpperCase());
    if (!tokens.some((t) => codes.has(t))) return false;
  }
  if (query) {
    if (!String((props && props.name) || "").toLowerCase().includes(query)) return false;
  }
  return true;
}

// "OECM" when the feature's region_id is in the OECM list, else "MPA".
export function siteLayer(props, oecmIds) {
  return oecmIds && props && oecmIds.has(props.region_id) ? "OECM" : "MPA";
}

// Tells the legend which of the layers are on: window "wdpafull", detail {on, layers}.
function announce(layers) {
  window.dispatchEvent(new CustomEvent("wdpafull", { detail: { on: layers.length > 0, layers } }));
}

export function initWdpaFull() {
  const rows = {};
  for (const id of WDPA_LAYERS) {
    const input = document.getElementById(`filter-dataset-${id}`);
    if (input) rows[id] = input.closest(".filter-option").querySelector(".filter-status");
  }
  if (!Object.keys(rows).length) return;
  // Above the EEZ pane (260), below the region overlays (400), so sampled regions stay on top.
  map.createPane(PANE).style.zIndex = 300;
  const styles = {};
  for (const id of WDPA_LAYERS) styles[id] = styleForFeature({ dataset: id });

  let data = null; // the loaded FeatureCollection
  let oecmIds = null; // Set of OECM region_ids, or null when the list could not be loaded
  let built = null; // { key, layer, count } for the current layers, country and name filter
  let shown = null; // the layer on the map now
  let loading = false;
  // One canvas for every layer built, so filter changes do not leave empty canvases behind
  // (Leaflet keeps a renderer on the map after its last shape is removed).
  const renderer = L.canvas({ pane: PANE }); // thousands of polygons: canvas, not SVG

  const setStatus = (id, text) => {
    if (rows[id]) rows[id].textContent = text;
  };
  const clearOwnStatus = (id) => {
    if (rows[id] && OWN_TEXTS.includes(rows[id].textContent)) setStatus(id, "");
  };

  const options = () => ({
    pane: PANE,
    renderer,
    interactive: false,
    style: (feature) => {
      const style = styles[siteLayer(feature && feature.properties, oecmIds)];
      return {
        color: style.color,
        weight: style.weight,
        dashArray: style.dashArray,
        fillColor: style.color,
        fillOpacity: style.fillOpacity,
      };
    },
  });

  async function loadSiteTypes() {
    try {
      const response = await fetch(`${API_BASE}/layers/wdpa/site-types`);
      if (!response.ok) return null;
      const body = await response.json();
      return Array.isArray(body && body.oecm_ids) ? new Set(body.oecm_ids.filter((x) => typeof x === "string")) : null;
    } catch (err) {
      return null;
    }
  }

  // Designation years by region_id from the weekly snapshot (GET /layers/wdpa/years), or null. Used only
  // when the layer file has no `status_yr` of its own (a layer built before 7 Dec), so the timeline
  // slider works without rebuilding and re-uploading the layer.
  async function loadYears() {
    try {
      const response = await fetch(`${API_BASE}/layers/wdpa/years`);
      if (!response.ok) return null;
      const body = await response.json();
      return body && body.years && typeof body.years === "object" ? body.years : null;
    } catch (err) {
      return null;
    }
  }

  async function load() {
    const types = loadSiteTypes(); // in parallel with the big file
    const years = loadYears();
    const response = await fetch(`${API_BASE}/layers/wdpa`);
    if (!response.ok) {
      throw new Error(response.status === 503 ? "not built" : `HTTP ${response.status}`);
    }
    data = await response.json();
    oecmIds = await types;
    const byId = await years;
    if (byId && !featuresHaveYears(data.features)) {
      for (const f of data.features || []) {
        const year = f.properties ? byId[f.properties.region_id] : undefined;
        if (f.properties) f.properties.status_yr = Number.isInteger(year) ? year : null; // null = year not recorded
      }
    }
  }

  // The layer for the ticked layers and the country and name filters, built once per filter
  // combination and reused until it changes.
  async function layerFor(filters, wanted) {
    const query = String(filters.nameQuery || "").trim().toLowerCase();
    const key = `${wanted.join(",")}|${filters.country || ""}|${query}`;
    if (!built || built.key !== key) {
      if (filters.country) await whenBoundariesLoaded(); // territory codes come from the EEZ layer
      const codes = countryCodes(filters.country);
      const features = (data.features || []).filter(
        (f) => wanted.includes(siteLayer(f.properties, oecmIds)) && featureMatches(f.properties, codes, query),
      );
      if (built && built.layer !== shown) built.layer.remove();
      built = { key, layer: L.geoJSON({ type: "FeatureCollection", features }, options()), count: features.length };
    }
    return built;
  }

  function hide() {
    if (shown && map.hasLayer(shown)) map.removeLayer(shown);
    shown = null;
    announce([]);
    reportMapLayer("wdpa", { visible: 0, total: 0 }, false);
  }

  // Protection timeline (timeline.js): while a year is chosen, only sites designated up to that year
  // are drawn. Sites with no recorded year are hidden then, and drawn again when the timeline is off.
  function showYear() {
    if (!shown) return;
    // A layer file built before the years were added has none: leave it as it is, say so in the panel.
    const hasYears = featuresHaveYears(data && data.features);
    const base = options().style;
    const counts = applyYear(shown, hasYears ? getTimelineYear() : null, (feature, active) => (active ? boosted(base(feature)) : base(feature)));
    reportMapLayer("wdpa", counts, hasYears);
  }

  window.addEventListener(YEAR_EVENT, showYear);

  async function show(filters, wanted, token) {
    const { layer: target, count } = await layerFor(filters, wanted);
    if (token !== updates) return; // a newer filter change took over while this one waited
    if (shown && shown !== target && map.hasLayer(shown)) map.removeLayer(shown);
    if (!map.hasLayer(target)) target.addTo(map);
    shown = target;
    showYear(); // a layer built after the slider moved starts at the slider's year
    for (const id of wanted) {
      if (id === "OECM" && !oecmIds) setStatus(id, NO_SPLIT);
      else if (count === 0) setStatus(id, NO_MATCH);
      else clearOwnStatus(id);
    }
    announce(count === 0 ? [] : wanted);
  }

  let updates = 0; // only the latest update may change the map

  async function update() {
    const token = ++updates;
    const filters = getFilters();
    // While the overlap view is on (overlaps.js) only the overlaps are drawn.
    const overlapOn = filters.overlap && filters.overlap !== "off";
    const wanted = overlapOn ? [] : WDPA_LAYERS.filter((id) => filters.datasets.includes(id));
    for (const id of WDPA_LAYERS) if (!wanted.includes(id)) clearOwnStatus(id);
    if (!wanted.length) {
      hide();
      return;
    }
    if (filters.categories.length && !filters.categories.includes(CATEGORY)) {
      hide();
      for (const id of wanted) setStatus(id, "hidden by category filter");
      return;
    }
    if (data) {
      await show(filters, wanted, token);
      return;
    }
    if (loading) return;
    loading = true;
    for (const id of wanted) setStatus(id, LOADING);
    try {
      await load();
      for (const id of WDPA_LAYERS) clearOwnStatus(id);
      update(); // the state may have changed during the wait; show or hide to match
    } catch (error) {
      const text = String(error.message) === "not built" ? "not built yet" : "failed to load";
      for (const id of WDPA_LAYERS) setStatus(id, text);
      // Untick MPA and OECM so the boxes do not claim a layer that is not there.
      setFilters({ datasets: getFilters().datasets.filter((id) => !WDPA_LAYERS.includes(id)) });
    } finally {
      loading = false;
    }
  }

  subscribe(update);
  update();
}
