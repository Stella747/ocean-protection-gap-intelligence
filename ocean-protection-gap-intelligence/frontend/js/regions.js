// Regions layer: draws GET /regions for the part of the world and the zoom level in view
// (spec regions-coverage). The server keeps the regions that are big enough to see at the zoom,
// inside the box, largest first when capped. This module asks again only when the view leaves
// the box it loaded, the zoom level changes, or the filters change, draws with canvas, and says
// in the status line what is on the map and what is too small to see yet.
//
// Merged with the KBA line (integrate/kba-merge): the map draws only the datasets that are ticked
// (nothing ticked draws nothing: a team decision of 23 Nov), and WDPA is drawn in full by
// wdpaFull.js, so this module does not ask /regions for it (FULL_LAYER_DATASET below).
import { API_BASE } from "./config.js";
import { map } from "./map.js";
import { showNothingHere, showRegionDetails } from "./details.js";
import { getFilters, subscribe } from "./state.js";
import { styleForFeature } from "./layerStyles.js";

// WDPA is drawn in full by wdpaFull.js (GET /layers/wdpa), so this module never asks /regions for
// it. To draw WDPA from /regions by view instead (clickable, country and name filters apply, much
// smaller download), set this to null AND remove initWdpaFull() from app.js, or WDPA is drawn twice.
const FULL_LAYER_DATASET = "WDPA";
// The map layers drawn by wdpaFull.js (WDPA split by site type), also never asked from /regions.
// MPATLAS: mpatlasLayer.js (26 Nov); GFW: fishingLayer.js (30 Nov, fishing pressure cells, not /regions);
// ISRA: israLayer.js (7 Dec, GET /layers/isra); UPLOADED: upload.js (30 Nov, the user's own GeoJSON, filtered in the browser)
const FULL_LAYER_IDS = [FULL_LAYER_DATASET, "MPA", "OECM", "MPATLAS", "ISRA", "GFW", "UPLOADED"];
const NEWEST_WEEK = 6; // the API accepts weeks 1 to 6
const ROW_MARK = "regionsRow"; // data attribute on rows owned by this module
const PAD = 0.25; // the loaded box is the view plus this fraction on each side
const MOVE_DEBOUNCE_MS = 300; // wait until the map has been still this long before asking
const POINT_RADIUS = 5; // point sites are drawn as small circles
const LAT_LIMIT = 90;

let layer = null; // current regions layer
let renderer = null; // one canvas renderer, created on first draw
let requestCounter = 0; // only the latest request may update the map
let weekPromise = null; // cached result of the week probe
let loaded = null; // { key, box } of the last successful request
let moveTimer = null;
let inflight = null; // AbortController of the request on its way
let busyRetries = 0; // consecutive "busy" answers (503 with the server's busy sentence)
const BUSY_RETRIES = 3;
const BUSY_RETRY_MS = 1500; // waits 1.5 s, 3 s, 4.5 s
const BUSY_DETAIL = "The map server is busy. Try again in a moment."; // routes/regions.py BUSY_DETAIL

// True when a 503 is the server's "busy" answer (and not, for example, "snapshot not built").
async function busyAnswer(response) {
  try {
    const body = await response.json();
    return !!body && body.detail === BUSY_DETAIL;
  } catch (err) {
    return false;
  }
}

// Week rule: the newest week holds the most datasets. On the first call, ask
// GET /releases once and use its "latest". If it reports no snapshots
// ("latest" null), return null. If /releases is not OK (older backend) or its
// JSON is unusable, fall back to probing /regions for weeks 6 down to 1 with
// limit=1 and keep the first that answers 200 (a 503 means "no snapshot").
// Resolves to { week, datasets } (datasets: the ids the manifest lists for that week, or null when
// unknown) or null if every week is unavailable; throws on network failure. The result is cached.
function resolveWeek() {
  if (!weekPromise) {
    weekPromise = (async () => {
      const releases = await fetch(`${API_BASE}/releases`);
      if (releases.ok) {
        try {
          const body = await releases.json();
          if (typeof body.latest === "number") {
            const entry = (body.weeks || []).find((w) => w.week === body.latest);
            const datasets = entry && Array.isArray(entry.datasets) ? entry.datasets : null;
            return { week: body.latest, datasets };
          }
          if (body.latest === null) return null;
        } catch (err) {
          // unusable JSON: fall through to the probe
        }
      }
      for (let week = NEWEST_WEEK; week >= 1; week--) {
        const response = await fetch(`${API_BASE}/regions?week=${week}&limit=1`);
        if (response.ok) return { week, datasets: null };
      }
      return null;
    })();
    // Do not cache a network failure: the next request probes again.
    weekPromise.catch(() => {
      weekPromise = null;
    });
  }
  return weekPromise;
}

const clampLat = (v) => Math.max(-LAT_LIMIT, Math.min(LAT_LIMIT, v));
const round4 = (v) => Math.round(v * 10000) / 10000;
const fmt = (n) => Number(n).toLocaleString("en-GB");

// The map's bounds as plain numbers. Leaflet keeps counting longitude past +-180 when the user pans
// across the date line; the server accepts -540 to 540 and wraps.
function currentView() {
  const b = map.getBounds();
  return { west: b.getWest(), south: b.getSouth(), east: b.getEast(), north: b.getNorth() };
}

// The view plus PAD on each side. A box 360 degrees wide or more is the whole world.
export function paddedBox(view) {
  const dx = (view.east - view.west) * PAD;
  const dy = (view.north - view.south) * PAD;
  const south = clampLat(view.south - dy);
  const north = clampLat(view.north + dy);
  const west = view.west - dx;
  const east = view.east + dx;
  if (east - west >= 360) return { west: -180, south, east: 180, north, world: true };
  return { west, south, east, north, world: false };
}

// True when `view` lies inside the loaded box (longitude is not checked for a whole-world box).
export function covers(box, view) {
  if (!box) return false;
  if (view.south < box.south || view.north > box.north) return false;
  return box.world || (view.west >= box.west && view.east <= box.east);
}

// Datasets this module draws from /regions: only the ticked ones, without the dataset that has its
// own full layer. Nothing ticked means nothing is drawn: the state's `datasets: []` still means
// "all" for the /regions API, but the map shows a dataset only when its box is ticked.
export function sampledDatasets(filters) {
  return filters.datasets.filter((id) => !FULL_LAYER_IDS.includes(id));
}

// Query string from the filter state, the zoom level and the box. `sampled` is never empty here.
export function buildQuery(week, filters, zoom, box, sampled) {
  const params = [`week=${week}`, `zoom=${zoom}`, `bbox=${[box.west, box.south, box.east, box.north].map(round4).join(",")}`];
  params.push(`datasets=${sampled.map(encodeURIComponent).join(",")}`);
  if (filters.categories.length) {
    params.push(`category=${filters.categories.map(encodeURIComponent).join(",")}`);
  }
  if (filters.country) params.push(`iso3=${encodeURIComponent(filters.country)}`);
  if (filters.nameQuery) params.push(`q=${encodeURIComponent(filters.nameQuery)}`);
  return params.join("&");
}

// Same request for the same week, zoom level and filters (the box is checked separately).
function requestKey(week, zoom, filters, sampled) {
  return JSON.stringify([week, zoom, sampled, filters.categories, filters.country, filters.nameQuery]);
}

// The status line lives above the dataset list; created on first use.
function statusElement() {
  let el = document.getElementById("regions-status");
  if (!el) {
    el = document.createElement("p");
    el.id = "regions-status";
    el.className = "hint";
    el.setAttribute("role", "status");
    el.setAttribute("aria-live", "polite");
    const list = document.getElementById("dataset-breakdown");
    list.parentNode.insertBefore(el, list);
  }
  return el;
}

// Replaces only the rows this module wrote. Rows added by upload.js (the
// "UPLOADED" row) are kept, so uploads and filters can coexist.
function renderBreakdown(counts) {
  const list = document.getElementById("dataset-breakdown");
  for (const row of Array.from(list.querySelectorAll(`li[data-regions-row]`))) {
    row.remove();
  }
  const rows = Object.entries(counts).map(([dataset, count]) => {
    const li = document.createElement("li");
    li.dataset[ROW_MARK] = "1";
    const name = document.createElement("span");
    name.textContent = dataset;
    const value = document.createElement("span");
    value.textContent = String(count);
    li.append(name, value);
    return li;
  });
  list.prepend(...rows);
}

// Tells the legend which datasets are drawn: window "regionsdrawn", detail {datasets}.
function announceDrawn(datasets) {
  window.dispatchEvent(new CustomEvent("regionsdrawn", { detail: { datasets } }));
}

function removeLayer() {
  if (layer) {
    map.removeLayer(layer);
    layer = null;
  }
  window.__demoRegionsLayer = null;
  announceDrawn([]);
}

function ensureRenderer() {
  if (!renderer) renderer = L.canvas({ padding: 0.5 });
  return renderer;
}

// Draws the new layer first and removes the old one after, so the map never blinks empty.
function drawLayer(geojson) {
  const old = layer;
  const canvas = ensureRenderer();
  layer = L.geoJSON(geojson, {
    renderer: canvas,
    style: (feature) => styleForFeature(feature.properties),
    pointToLayer: (feature, latlng) =>
      L.circleMarker(latlng, { ...styleForFeature(feature.properties), radius: POINT_RADIUS, weight: 2, renderer: canvas }),
    onEachFeature: (feature, leafletLayer) => {
      leafletLayer.on("click", (e) => {
        regionClickedAt = e.originalEvent || null; // the click-through leaves this click alone
        showRegionDetails(feature.properties);
      });
    },
  }).addTo(map);
  if (old) map.removeLayer(old);
  window.__demoRegionsLayer = layer;
  const ids = new Set();
  for (const feature of geojson.features ?? []) {
    if (feature.properties && feature.properties.dataset) ids.add(feature.properties.dataset);
  }
  announceDrawn(Array.from(ids));
}

// Click-through. A canvas covers the whole map, so the country and EEZ layers drawn below it
// (SVG paths in panes 250 and 260, clickable, boundaries.js) would never get the mouse: the user
// would see the grab cursor over a country and clicks would do nothing. When no region is under the
// pointer, look for the element below the canvases and give it the click, and show the pointer
// cursor when that element is clickable. A click on a region is handled by the region only, as it
// was with SVG. Any canvas in the map is passed through the same way (wdpaFull.js draws on one too).
let regionClickedAt = null; // the DOM event a region already handled

function elementBelowCanvases(event) {
  const hidden = [];
  let sawCanvas = false;
  let el = document.elementFromPoint(event.clientX, event.clientY);
  // Steps past canvases and past the map's overlay controls (the legend, mapOverlays.js, passes a
  // click on its text down to the map; at that point the legend is on top again, 5 Dec).
  while (el && el.closest("#map") && hidden.length < 8) {
    const control = el.closest(".leaflet-control");
    const target = el.tagName === "CANVAS" ? el : control;
    if (!target) break;
    if (el.tagName === "CANVAS") sawCanvas = true;
    hidden.push([target, target.style.pointerEvents]);
    target.style.pointerEvents = "none";
    el = document.elementFromPoint(event.clientX, event.clientY);
  }
  for (const [hiddenEl, value] of hidden) hiddenEl.style.pointerEvents = value;
  return sawCanvas ? el : null; // null: no canvas was on top, nothing to pass on
}

function clickableBelow(el) {
  return !!(el && el.tagName === "path" && el.classList.contains("leaflet-interactive"));
}

export function installClickThrough() {
  map.on("click", (e) => {
    const event = e.originalEvent;
    if (!event || event === regionClickedAt || !(event.target && event.target.tagName === "CANVAS")) return;
    const below = elementBelowCanvases(event);
    if (!clickableBelow(below)) {
      // Open ocean: nothing to select there. Not while drawing an area (clicks add corners), and not
      // when another click handler opened a popup for this click (continental regions run after this).
      if (map.getContainer().classList.contains("is-drawing")) return;
      setTimeout(() => {
        if (!map.getContainer().querySelector(".leaflet-popup")) showNothingHere(e.latlng);
      }, 0);
      return;
    }
    below.dispatchEvent(new MouseEvent("click", {
      bubbles: true, cancelable: true, view: window, clientX: event.clientX, clientY: event.clientY,
      screenX: event.screenX, screenY: event.screenY, button: event.button, buttons: event.buttons,
      // Keep the modifier keys: ctrl-click or cmd-click on a country adds it to the selection
      // (boundaries.js). Without them the country below only ever saw a plain click (Tester, 26 Nov).
      ctrlKey: event.ctrlKey, metaKey: event.metaKey, shiftKey: event.shiftKey, altKey: event.altKey,
    }));
  });
  map.on("mousemove", (e) => {
    const event = e.originalEvent;
    const target = event && event.target;
    if (!target || target.tagName !== "CANVAS") return;
    // Leaflet adds "leaflet-interactive" (pointer cursor) to the canvas while a region is under the mouse.
    const overRegion = target.classList.contains("leaflet-interactive");
    target.style.cursor = !overRegion && clickableBelow(elementBelowCanvases(event)) ? "pointer" : "";
  });
}

// Re-applies styleForFeature to the drawn regions (used by reveal.js when the
// protected-area dim flag in layerStyles.js changes). No request, no redraw.
export function restyleRegions() {
  if (layer) layer.setStyle((feature) => styleForFeature(feature.properties));
}

// A failed request keeps the layer already drawn (the map does not go blank on a bad connection);
// only an empty map gets an empty breakdown.
function showFailure(message) {
  if (!layer) renderBreakdown({});
  statusElement().textContent = message;
  clearNameCount();
}

// The name-search line under the field only shows a successful count; anything else clears it.
function clearNameCount() {
  const nameCount = document.getElementById("filter-name-count");
  if (nameCount) nameCount.textContent = "";
}

// The sentence for a successful response (Requirement 2). Exported for testing. `filters.datasets`
// is the list this module asked for (without the full-layer dataset).
export function describeCoverage(info, filters, knownDatasets) {
  const { returned, in_view: inView, visible, capped } = info;
  const hasFilters = !!(filters.datasets.length || filters.categories.length || filters.country || filters.nameQuery);
  let message;
  if (inView === 0) {
    message = hasFilters ? "No regions match these filters" : "No regions in this area";
    // A name search with other filters on: say what else narrows it (5 Dec evaluation: "reef" found
    // nothing because a country and an MPA-only dataset list were still set from earlier steps).
    const others = [filters.country && "a country", filters.categories.length && "a category",
      filters.datasets.length === 1 && "a single ticked dataset"].filter(Boolean);
    if (String(filters.nameQuery || "").trim() && others.length) {
      message += ` (the name search is combined with ${others.join(", ")}; clear those or press "Try: reef" to search everywhere)`;
    }
  } else if (returned === 0) {
    message = `No regions in this area are big enough to see at this zoom: ${fmt(inView)} are too small. Zoom in to see them.`;
  } else if (returned === inView) {
    message = `Showing all ${fmt(returned)} regions in this area.`;
  } else {
    message = `Showing ${fmt(returned)} of ${fmt(inView)} regions in this area.`;
    const small = inView - visible;
    if (small > 0) message += ` ${fmt(small)} are too small to see at this zoom: zoom in to see them.`;
    if (capped) {
      message += ` Showing the largest ${fmt(returned)} of the ${fmt(visible)} big enough to see. Zoom in or add a filter to see the rest.`;
    }
  }
  if (Array.isArray(knownDatasets)) {
    const missing = filters.datasets.filter((ds) => !knownDatasets.includes(ds));
    if (missing.length) message = `${message.replace(/\.$/, "")}. No data loaded for ${missing.join(", ")}`;
  }
  // Say which name search the count is for, so its effect is plain (3 Dec evaluation, filter-by-name).
  const name = String(filters.nameQuery || "").trim();
  if (name) message = `Names containing "${name}": ${message}`;
  return message;
}

// Fetches regions for the current view and updates the map and the panel. Does nothing when the
// view is still inside the loaded box at the same zoom level and filters.
async function refresh() {
  const filters = getFilters();
  const overlapOn = filters.overlap && filters.overlap !== "off";
  const sampled = overlapOn ? [] : sampledDatasets(filters);
  if (sampled.length === 0) {
    // Nothing ticked, or only the full-layer dataset: nothing to draw from /regions. A request would
    // also be wrong, because an empty dataset list means "all datasets" for the API.
    requestCounter += 1; // drops any request still in flight
    if (inflight) {
      inflight.abort();
      inflight = null;
    }
    loaded = null;
    removeLayer();
    renderBreakdown({});
    statusElement().textContent = overlapOn
      ? "The overlap view is on, so only the overlaps are drawn"
      : filters.datasets.length
        ? "MPA, OECM, MPAtlas and ISRA are drawn as full layers (fishing pressure and uploaded data as their own layers), so there are no other regions to show"
        : "Tick a dataset to show it on the map";
    clearNameCount();
    return;
  }
  const view = currentView();
  const zoom = Math.floor(map.getZoom());

  let info;
  let geojson;
  let key;
  let box;
  let id;
  try {
    info = await resolveWeek();
    if (info === null) {
      id = ++requestCounter;
      removeLayer();
      renderBreakdown({});
      statusElement().textContent = "Region shapes are unavailable in this deployment.";
      clearNameCount();
      loaded = null;
      return;
    }
    key = requestKey(info.week, zoom, filters, sampled);
    if (loaded && loaded.key === key && covers(loaded.box, view)) return; // nothing new to load
    id = ++requestCounter;
    box = paddedBox(view);
    // Cancel the request still on its way: its answer would be dropped anyway, and the server limits
    // how many requests build geometry at once (busy otherwise), so it should not wait for it.
    if (inflight) inflight.abort();
    const controller = new AbortController();
    inflight = controller;
    const response = await fetch(`${API_BASE}/regions?${buildQuery(info.week, filters, zoom, box, sampled)}`, {
      signal: controller.signal,
    });
    if (id !== requestCounter) return;
    if (!response.ok) {
      loaded = null;
      if (response.status === 503 && (await busyAnswer(response)) && busyRetries < BUSY_RETRIES) {
        busyRetries += 1;
        statusElement().textContent = "The map server is busy. Trying again...";
        clearTimeout(moveTimer);
        moveTimer = setTimeout(refresh, BUSY_RETRY_MS * busyRetries);
        return;
      }
      showFailure(busyRetries ? "The map server is busy. Move the map to try again." : "Region shapes are unavailable in this deployment.");
      busyRetries = 0;
      return;
    }
    geojson = await response.json();
    busyRetries = 0;
    if (inflight === controller) inflight = null;
  } catch (err) {
    if (err && err.name === "AbortError") return; // replaced by a newer request
    if (id === undefined || id === requestCounter) {
      loaded = null;
      showFailure("Could not reach the server.");
    }
    return;
  }
  if (id !== requestCounter) return;

  const features = geojson.features ?? [];
  const counts = {};
  for (const feature of features) {
    const key2 = feature.properties.dataset ?? "unknown";
    counts[key2] = (counts[key2] ?? 0) + 1;
  }
  renderBreakdown(counts);

  if (features.length === 0) removeLayer();
  else drawLayer(geojson);
  loaded = { key, box };
  statusElement().textContent = describeCoverage(
    {
      returned: features.length,
      in_view: geojson.in_view ?? geojson.matched ?? features.length,
      visible: geojson.visible ?? features.length,
      capped: !!geojson.capped,
    },
    { ...filters, datasets: sampled },
    info.datasets
  );
  // The same sentence under the name search field while a name search is on (filtersPanel.js).
  const nameCount = document.getElementById("filter-name-count");
  if (nameCount) nameCount.textContent = String(filters.nameQuery || "").trim() ? statusElement().textContent : "";

  // The map may have moved or zoomed while this request was in flight.
  const now = currentView();
  if (Math.floor(map.getZoom()) !== zoom || !covers(box, now)) scheduleRefresh();
}

function scheduleRefresh() {
  clearTimeout(moveTimer);
  moveTimer = setTimeout(refresh, MOVE_DEBOUNCE_MS);
}

// Resolves (never rejects) once the first refresh has finished, whatever its outcome, so other
// modules (the filters panel, the data sources card) can wait for the server to have loaded the
// data without relying on catching the first "regionsdrawn" event.
let markSettled;
const settled = new Promise((resolve) => {
  markSettled = resolve;
});
export function whenRegionsSettled() {
  return settled;
}

export async function loadRegions() {
  subscribe(() => {
    refresh(); // a filter change asks at once
  });
  map.on("moveend", scheduleRefresh); // pans, zooms and moves by other modules; asked once the map has been still
  installClickThrough();
  try {
    await refresh();
  } finally {
    markSettled();
  }
}
