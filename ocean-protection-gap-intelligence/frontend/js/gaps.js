// Gap layer ("Opportunities and gaps" mode): the unprotected part of important
// areas, from GET /gaps. Follows the shared filter state (gapsMode, gapTypes,
// country) and reacts to nothing else. Writes no state.
import { API_BASE } from "./config.js";
import { map } from "./map.js";
import { showGapDetails } from "./details.js";
import { getFilters, subscribe } from "./state.js";

const LIMIT = 1000; // design default: week 3 has 659 important features
// Deep magenta: 4.41:1 against OSM water #aad3df, 6.16:1 against land #f2efe9.
// Not the national view's orange (#d35400 / #e67e22), which highlights the
// selected country's EEZ with the same weight 3 solid outline, and not the
// upload purple #8e44ad.
const GAP_COLOR = "#a3157f";
const HATCH_ID = "gap-hatch";
const SVG_NS = "http://www.w3.org/2000/svg";

// Above regions (overlay pane, 400) so gaps stay visible and clickable. Only
// the gap shapes take clicks; the pane has no full-map overlay, so regions
// stay clickable wherever no gap covers them.
const pane = map.createPane("gapsPane");
pane.style.zIndex = 420;
pane.classList.add("gaps-pane"); // fade hook for reveal.js (spec insights)

// Gap style: heavier outline (weight 3, solid) and a diagonal hatch fill. The
// hatch is an SVG pattern (see ensureHatch); GAP_STYLE uses it by reference.
export const GAP_STYLE = {
  color: GAP_COLOR,
  weight: 3,
  fillColor: `url(#${HATCH_ID})`,
  fillOpacity: 0.9,
};
// Used if the pattern cannot be defined: solid translucent fill.
export const GAP_STYLE_FALLBACK = {
  color: GAP_COLOR,
  weight: 3,
  fillColor: GAP_COLOR,
  fillOpacity: 0.35,
};

let renderer = null; // SVG renderer dedicated to gapsPane
let style = GAP_STYLE;
let layer = null;
let requestCounter = 0; // only the latest request may update the map
let last = null; // last seen { gapsMode, gapTypes, country }

// One SVG renderer for the pane, with a <pattern> in its <defs>. Leaflet
// writes fill="url(#gap-hatch)" on each path from fillColor; a pattern
// defined in the same SVG document resolves. If anything fails, fall back to
// a solid translucent fill.
function ensureRenderer() {
  if (renderer) return renderer;
  renderer = L.svg({ pane: "gapsPane" });
  try {
    renderer.addTo(map);
    const svg = renderer._container; // Leaflet-private, hence the try
    const defs = document.createElementNS(SVG_NS, "defs");
    const pattern = document.createElementNS(SVG_NS, "pattern");
    pattern.setAttribute("id", HATCH_ID);
    pattern.setAttribute("patternUnits", "userSpaceOnUse");
    pattern.setAttribute("width", "8");
    pattern.setAttribute("height", "8");
    pattern.setAttribute("patternTransform", "rotate(45)");
    const stripe = document.createElementNS(SVG_NS, "line");
    stripe.setAttribute("x1", "0");
    stripe.setAttribute("y1", "0");
    stripe.setAttribute("x2", "0");
    stripe.setAttribute("y2", "8");
    stripe.setAttribute("stroke", GAP_COLOR);
    stripe.setAttribute("stroke-width", "3");
    pattern.appendChild(stripe);
    defs.appendChild(pattern);
    svg.insertBefore(defs, svg.firstChild);
    style = GAP_STYLE;
  } catch (err) {
    style = GAP_STYLE_FALLBACK;
  }
  return renderer;
}

// Status line, created on first use: after #regions-status when it exists,
// else after #dataset-breakdown.
function statusElement() {
  let el = document.getElementById("gaps-status");
  if (!el) {
    el = document.createElement("p");
    el.id = "gaps-status";
    el.className = "hint";
    el.setAttribute("role", "status");
    el.setAttribute("aria-live", "polite");
    const anchor =
      document.getElementById("regions-status") || document.getElementById("dataset-breakdown");
    if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(el, anchor.nextSibling);
    else document.body.appendChild(el);
  }
  return el;
}

// Tells other modules (gapsPanel.js) how the latest /gaps request ended:
// window "gapsresult" with detail {status, matched, summary}; status is
// "ok", "empty", "not_built", "unreachable" or "error". Changes nothing here.
function notify(status, geojson) {
  const features = (geojson && geojson.features) || [];
  window.dispatchEvent(
    new CustomEvent("gapsresult", {
      detail: {
        status,
        matched: geojson ? (geojson.matched ?? features.length) : 0,
        summary: (geojson && geojson.summary) || {},
      },
    })
  );
}

function removeLayer() {
  if (layer) {
    map.removeLayer(layer);
    layer = null;
  }
  window.__demoGapsLayer = null;
}

function setStatus(text) {
  // Do not create the element just to clear it: it would be placed before
  // #regions-status exists and end up after the dataset list.
  if (!text && !document.getElementById("gaps-status")) return;
  statusElement().textContent = text;
}

// Query string from the state: types and iso3 only when set.
export function buildGapsQuery(filters) {
  const params = [];
  if (filters.gapTypes.length) {
    params.push(`types=${filters.gapTypes.map(encodeURIComponent).join(",")}`);
  }
  if (filters.country) params.push(`iso3=${encodeURIComponent(filters.country)}`);
  params.push(`limit=${LIMIT}`);
  return params.join("&");
}

function draw(geojson) {
  removeLayer();
  const r = ensureRenderer();
  layer = L.geoJSON(geojson, {
    pane: "gapsPane",
    renderer: r,
    style: () => style,
    onEachFeature: (feature, leafletLayer) => {
      leafletLayer.on("click", () => showGapDetails(feature.properties || {}));
    },
  }).addTo(map);
  window.__demoGapsLayer = layer;
}

async function refresh() {
  const id = ++requestCounter;
  const filters = getFilters();
  if (!filters.gapsMode) {
    removeLayer();
    setStatus("");
    return; // Requirement 5.3: no /gaps request while the mode is off
  }

  let geojson;
  try {
    const response = await fetch(`${API_BASE}/gaps?${buildGapsQuery(filters)}`);
    if (id !== requestCounter) return;
    if (response.status === 503) {
      removeLayer();
      setStatus("Gap data has not been built yet.");
      notify("not_built");
      return;
    }
    if (!response.ok) {
      removeLayer();
      setStatus("Gap data is unavailable.");
      notify("error");
      return;
    }
    geojson = await response.json();
  } catch (err) {
    if (id === requestCounter) {
      removeLayer();
      setStatus("Could not reach the server.");
      notify("unreachable");
    }
    return;
  }
  if (id !== requestCounter) return;

  const features = geojson.features ?? [];
  if (features.length === 0) {
    removeLayer();
    setStatus("No unprotected important areas for these filters");
    notify("empty", geojson);
    return;
  }
  draw(geojson);
  setStatus(`Showing ${features.length} of ${geojson.matched ?? features.length} gaps`);
  notify("ok", geojson);
}

// Refetch only when gapsMode, gapTypes or country changed.
function onState(filters) {
  const next = {
    gapsMode: filters.gapsMode,
    gapTypes: filters.gapTypes.slice(),
    country: filters.country,
  };
  if (
    last &&
    last.gapsMode === next.gapsMode &&
    last.country === next.country &&
    last.gapTypes.length === next.gapTypes.length &&
    last.gapTypes.every((t, i) => t === next.gapTypes[i])
  ) {
    return;
  }
  last = next;
  refresh();
}

export function initGaps() {
  subscribe(onState);
  onState(getFilters());
}
