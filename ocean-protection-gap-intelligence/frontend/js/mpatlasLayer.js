// The MPAtlas layer (26 Nov): the "MPATLAS: MPAtlas zones" row of the filters panel. While MPATLAS
// is in the state's datasets, GET /layers/mpatlas (about 2 MB, built by
// scripts/build_mpatlas_layer.py) is loaded once and every designated or implemented MPAtlas zone is
// drawn, shaded by its MPA Guide protection level: the darker the fill, the stronger the protection
// (full and high count as highly protected in metrics.json). The outline is the MPATLAS style of
// layerStyles.js; levels differ by fill and are named in the legend, so colour is not the only signal.
// Like the WDPA layer: outline only, not clickable, the country and name filters and the category
// filter apply, and the overlap view hides it. regions.js never asks /regions for MPATLAS.
// Tells the legend which levels are drawn: window "mpatlaslayer", detail {on, levels}.
// All text goes in with textContent.
import { API_BASE } from "./config.js";
import { map } from "./map.js";
import { getFilters, setFilters, subscribe } from "./state.js";
import { styleForFeature } from "./layerStyles.js";
import { whenBoundariesLoaded } from "./boundaries.js";
import { countryCodes, featureMatches } from "./wdpaFull.js";
import { applyYear, boosted, featuresHaveYears, getTimelineYear, reportMapLayer, YEAR_EVENT } from "./timelineYear.js";

const DATASET = "MPATLAS";
const CATEGORY = "protected_area";
const PANE = "mpatlasPane";
export const LEVELS = ["full", "high", "light", "minimal", "incompatible", "unknown"];
// Fill opacity by level: strongest protection darkest; "unknown" has no fill, only the outline.
export const LEVEL_FILL = { full: 0.6, high: 0.45, light: 0.25, minimal: 0.15, incompatible: 0.06, unknown: 0 };
export const LEVEL_LABEL = {
  full: "Full protection", high: "High protection", light: "Light protection", minimal: "Minimal protection",
  incompatible: "Incompatible with conservation", unknown: "Level unknown",
};
const OWN = ["loading...", "hidden by category filter", "no zones match the country or name filter"];

function announce(levels) {
  window.dispatchEvent(new CustomEvent("mpatlaslayer", { detail: { on: levels.length > 0, levels } }));
}

export function levelOf(props) {
  const level = props && props.level;
  return LEVELS.includes(level) ? level : "unknown";
}

function rgba(hex, alpha) {
  const n = parseInt(String(hex).replace("#", ""), 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

// The six protection levels as a key with the map's fills, shown all the time (3 Dec evaluation:
// the levels were only named in the legend once the layer was on, and no trial turned it on), plus
// one button that shows or hides the levels on the map. Used under the MPATLAS filter row and in
// the Well protected card. Text only (textContent); the swatches are decorative, the names say it.
export function buildLevelKey(idSuffix) {
  const base = styleForFeature({ dataset: DATASET });
  const box = document.createElement("div");
  box.className = "mpatlas-key";
  const intro = document.createElement("p");
  intro.className = "hint";
  intro.textContent = "MPAtlas protection levels (MPA Guide), darkest fill = strongest protection:";
  const list = document.createElement("ul");
  list.className = "mpatlas-key-list";
  for (const level of LEVELS) {
    const li = document.createElement("li");
    const swatch = document.createElement("span");
    swatch.className = "mpatlas-key-swatch";
    swatch.setAttribute("aria-hidden", "true");
    swatch.style.borderColor = base.color;
    swatch.style.background = rgba(base.color, LEVEL_FILL[level]);
    li.append(swatch, document.createTextNode(LEVEL_LABEL[level]));
    list.append(li);
  }
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "link-button mpatlas-key-toggle";
  toggle.id = `mpatlas-key-toggle-${idSuffix}`;
  const sync = (filters) => {
    const on = filters.datasets.includes(DATASET);
    toggle.textContent = on ? "Hide the MPAtlas levels on the map" : "Show the MPAtlas levels on the map";
    toggle.setAttribute("aria-pressed", String(on));
  };
  const note = document.createElement("p");
  note.className = "hint mpatlas-key-note";
  note.setAttribute("role", "status");
  toggle.addEventListener("click", () => {
    const filters = getFilters();
    if (filters.datasets.includes(DATASET)) {
      setFilters({ datasets: filters.datasets.filter((id) => id !== DATASET) });
      note.textContent = "";
      return;
    }
    // The overlap view hides every other layer, MPAtlas too, so it is switched off; and the zones
    // are too small to see from far out, so a zoomed-out map goes to an example with all six levels
    // (user check 4 Dec: the button seemed to do nothing).
    setFilters({ datasets: [...filters.datasets, DATASET], overlap: "off" });
    if (map.getZoom() < EXAMPLE_VIEW.minZoom) {
      map.setView(EXAMPLE_VIEW.center, EXAMPLE_VIEW.zoom);
      note.textContent = `Showing ${EXAMPLE_VIEW.name}, where all six levels occur (brown zones, darker = stronger protection). Pan or zoom to look elsewhere.`;
    } else {
      note.textContent = "MPAtlas zones are shaded brown in this view, darker = stronger protection. Zoom in if they are small.";
    }
  });
  sync(getFilters());
  subscribe(sync);
  box.append(intro, list, toggle, note);
  return box;
}

// Where "Show the MPAtlas levels" goes from a zoomed-out map: the California coast has 140 zones
// at all six levels in the week 4 layer (counted 4 Dec).
export const EXAMPLE_VIEW = { name: "the California coast", center: [35, -120.5], zoom: 6, minZoom: 5 };

export function initMpatlasLayer() {
  const input = document.getElementById(`filter-dataset-${DATASET}`);
  if (!input) return;
  const row = input.closest(".filter-option");
  const status = row.querySelector(".filter-status");
  if (!document.getElementById("mpatlas-key-toggle-filters")) row.after(buildLevelKey("filters"));
  map.createPane(PANE).style.zIndex = 305; // just above the WDPA layer (300), below region overlays (400)
  const base = styleForFeature({ dataset: DATASET });
  const renderer = L.canvas({ pane: PANE });
  let data = null;
  let built = null; // { key, layer, levels }
  let shown = null;
  let loading = false;
  let updates = 0;

  const say = (text) => {
    status.textContent = text;
  };
  const clearOwn = () => {
    if (OWN.includes(status.textContent)) say("");
  };
  const options = () => ({
    pane: PANE,
    renderer,
    interactive: false,
    style: (feature) => ({
      color: base.color,
      weight: base.weight,
      dashArray: base.dashArray,
      fillColor: base.color,
      fillOpacity: LEVEL_FILL[levelOf(feature && feature.properties)],
    }),
  });

  function hide() {
    if (shown && map.hasLayer(shown)) map.removeLayer(shown);
    shown = null;
    announce([]);
    reportMapLayer("mpatlas", { visible: 0, total: 0 }, false);
  }

  // Protection timeline (timeline.js): while a year is chosen, only zones designated up to that year
  // are drawn; zones with no recorded year are hidden then and drawn again when the timeline is off.
  function showYear() {
    if (!shown) return;
    const hasYears = featuresHaveYears(data && data.features); // a layer built before the years: unchanged
    const base = options().style;
    const counts = applyYear(shown, hasYears ? getTimelineYear() : null, (feature, active) => (active ? boosted(base(feature), true) : base(feature)));
    reportMapLayer("mpatlas", counts, hasYears);
  }

  window.addEventListener(YEAR_EVENT, showYear);

  async function layerFor(filters) {
    const query = String(filters.nameQuery || "").trim().toLowerCase();
    const key = `${filters.country || ""}|${query}`;
    if (!built || built.key !== key) {
      if (filters.country) await whenBoundariesLoaded();
      const codes = countryCodes(filters.country);
      const features = (data.features || []).filter((f) => featureMatches(f.properties, codes, query));
      if (built && built.layer !== shown) built.layer.remove();
      const levels = LEVELS.filter((lv) => features.some((f) => levelOf(f.properties) === lv));
      built = { key, layer: L.geoJSON({ type: "FeatureCollection", features }, options()), levels, count: features.length };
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
        const response = await fetch(`${API_BASE}/layers/mpatlas`);
        if (!response.ok) throw new Error(response.status === 503 ? "not built" : `HTTP ${response.status}`);
        data = await response.json();
        clearOwn();
      } catch (error) {
        say(String(error.message) === "not built" ? "not built yet" : "failed to load");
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
    showYear();
    if (target.count === 0) say("no zones match the country or name filter");
    else clearOwn();
    announce(target.count === 0 ? [] : target.levels);
  }

  subscribe(update);
  update();
}
