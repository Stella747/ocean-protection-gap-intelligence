// Overlap view (#overlap-panel and an overlap layer), 26 Nov. Optional requirements of the 21 Nov
// list: "compare/see where several types of important areas converge/overlap" and "display only
// the overlap between filtered categories (in addition to the default of layering them)".
//
// Three choices, kept as `overlap` in the filter state (state.js):
//   off        - the default: every ticked layer drawn on top of the others;
//   types      - where the ticked important-area datasets (EBSA, IMMA, KBA, ISRA) overlap, 2 or more;
//   categories - only where the ticked categories overlap: protected areas (MPA, OECM, MPAtlas) and
//                important areas (pressure is a grid layer, fishingLayer.js, not cut into overlaps).
// While it is not off, regions.js and wdpaFull.js draw nothing and this module draws GET /overlaps
// for the current view (asked again after the map has been still, like regions.js). Overlaps are
// computed from zoom 4 (the server's limit); before that the panel asks the user to zoom in.
// Tells the legend what is drawn: window "overlapsresult", detail {on, counts, datasets}.
// All text goes in with textContent (tooltips get a DOM element, never an HTML string).
import { API_BASE } from "./config.js";
import { map } from "./map.js";
import { getFilters, setFilters, subscribe } from "./state.js";

export const IMPORTANT = ["EBSA", "IMMA", "KBA", "ISRA"];
export const PROTECTED = ["MPA", "OECM", "MPATLAS"];
export const MIN_ZOOM = 4; // GET /overlaps answers from this zoom (backend/api/routes/overlaps.py)
// Where the view goes when overlaps are switched on at world zoom with no country selected.
export const SAMPLE_VIEW = { center: [-18, 148], zoom: 5 };
const MOVE_DEBOUNCE_MS = 400;
const TIMEOUT_MS = 30000;
// Yellow fill, darker with more groups, and a dark brown outline (13:1 on OSM water #aad3df), so the
// overlaps stand out from every dataset colour and from the gap magenta.
export const OVERLAP_OUTLINE = "#3e2723";
export const OVERLAP_FILL = "#fdd835";
export const FILL_BY_COUNT = { 2: 0.4, 3: 0.6, 4: 0.8 };

const CHOICES = [
  { value: "off", label: "Off: draw the ticked layers on top of each other" },
  { value: "types", label: "Where the ticked important-area types overlap (2 or more)" },
  { value: "categories", label: "Only where the ticked categories overlap (protected and important)" },
];

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function ticked(list, datasets) {
  return list.filter((id) => datasets.length === 0 || datasets.includes(id));
}

// The request for a filter state: { groups, min } or { problem } (a sentence for the panel).
export function overlapRequest(filters) {
  if (filters.overlap === "types") {
    const types = ticked(IMPORTANT, filters.datasets);
    if (types.length < 2) return { problem: "Tick at least two important-area datasets (EBSA, IMMA, KBA, ISRA)." };
    return { groups: types.join(";"), min: 2 };
  }
  if (filters.overlap === "categories") {
    const cats = filters.categories.length ? filters.categories : ["protected_area", "important_area"];
    if (!(cats.includes("protected_area") && cats.includes("important_area"))) {
      return { problem: "Tick both \"Already protected\" and \"Should be protected\" (pressure is shown as its own layer)." };
    }
    const prot = ticked(PROTECTED, filters.datasets);
    const imp = ticked(IMPORTANT, filters.datasets);
    if (!prot.length || !imp.length) return { problem: "Tick at least one protected and one important-area dataset." };
    return { groups: `${prot.join(",")};${imp.join(",")}`, min: null };
  }
  return null;
}

export function overlapUrl(request, view, zoom, country) {
  const box = [view.getWest(), view.getSouth(), view.getEast(), view.getNorth()].map((v) => v.toFixed(4)).join(",");
  let url = `${API_BASE}/overlaps?groups=${encodeURIComponent(request.groups)}&bbox=${box}&zoom=${zoom}`;
  if (request.min) url += `&min=${request.min}`;
  if (country) url += `&iso3=${encodeURIComponent(country)}`;
  return url;
}

function label(groups) {
  return groups.map((g) => g.split("+").join(", ")).join(" and ");
}

export function initOverlaps() {
  const root = document.getElementById("overlap-panel");
  if (!root) return;
  const title = el("h2", "", "Overlaps");
  title.id = "overlap-panel-title";
  root.setAttribute("aria-labelledby", title.id);
  const fieldset = el("fieldset", "filter-group");
  fieldset.appendChild(el("legend", "", "Show"));
  for (const choice of CHOICES) {
    const wrap = el("div", "filter-option");
    const radio = el("input");
    radio.type = "radio";
    radio.name = "overlap-mode";
    radio.id = `overlap-${choice.value}`;
    radio.value = choice.value;
    const text = el("label", "", choice.label);
    text.htmlFor = radio.id;
    wrap.append(radio, text);
    fieldset.appendChild(wrap);
  }
  const status = el("p", "hint");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  const note = el("p", "hint", "Each group's areas are joined first; areas are approximate (shapes are simplified to the map's detail).");
  // Shown only while an overlap view is on but the map is zoomed out too far (a view restored from a
  // link or an earlier visit does not move the map by itself; user check 4 Dec).
  const actions = el("div", "report-actions overlap-actions");
  actions.hidden = true;
  const zoomHere = el("button", "report-btn report-secondary", `Zoom in here (zoom ${MIN_ZOOM})`);
  zoomHere.type = "button";
  zoomHere.id = "overlap-zoom-here";
  const example = el("button", "report-btn report-secondary", "Show an example (north-east Australia)");
  example.type = "button";
  example.id = "overlap-example";
  actions.append(zoomHere, example);
  root.replaceChildren(title, fieldset, status, actions, note);
  fieldset.addEventListener("change", () => {
    const picked = fieldset.querySelector("input:checked");
    if (picked) setFilters({ overlap: picked.value });
  });

  map.createPane("overlapPane").style.zIndex = 410; // above regions (400), below gaps (420)
  let layer = null;
  let counter = 0;
  let timer = null;
  let lastKey = "";

  const say = (text) => {
    status.textContent = text;
  };
  const announce = (on, counts = [], datasets = []) =>
    window.dispatchEvent(new CustomEvent("overlapsresult", { detail: { on, counts, datasets } }));
  const clear = () => {
    if (layer) map.removeLayer(layer);
    layer = null;
  };

  function draw(geojson) {
    clear();
    layer = L.geoJSON(geojson, {
      pane: "overlapPane",
      style: (feature) => ({
        color: OVERLAP_OUTLINE,
        weight: 2,
        fillColor: OVERLAP_FILL,
        fillOpacity: FILL_BY_COUNT[(feature.properties || {}).count] || 0.4,
      }),
      onEachFeature: (feature, leafletLayer) => {
        const p = feature.properties || {};
        const tip = el("span", "", `${label(p.groups || [])} overlap: about ${Number(p.area_km2 || 0).toLocaleString("en-GB")} km2`);
        leafletLayer.bindTooltip(tip, { sticky: true });
      },
    }).addTo(map);
  }

  // Switching the view on at world zoom used to stop at "Zoom in to see overlaps" (3 Dec evaluation:
  // the choices were seen in all trials but no overlap was ever shown). Now the map moves once to a
  // view where overlaps are computed: into the selected country, or else to north-east Australia
  // (Great Barrier Reef, Coral Sea), where EBSA, IMMA and KBA overlap. The next result says so.
  let movedNote = "";

  zoomHere.addEventListener("click", () => {
    movedNote = `Zoomed in to zoom ${MIN_ZOOM}, where overlaps are shown. `;
    map.setZoom(MIN_ZOOM);
  });
  example.addEventListener("click", () => moveToOverlaps({}));

  function moveToOverlaps(filters) {
    if (filters.country) {
      movedNote = `Zoomed in to zoom ${MIN_ZOOM}, where overlaps are shown. `;
      map.setZoom(MIN_ZOOM);
    } else {
      movedNote = "Moved to north-east Australia to show overlaps; pan or zoom to look elsewhere. ";
      map.setView(SAMPLE_VIEW.center, SAMPLE_VIEW.zoom);
    }
  }

  async function refresh(autoMove = false) {
    const id = ++counter;
    const filters = getFilters();
    actions.hidden = true;
    for (const input of fieldset.querySelectorAll("input")) input.checked = input.value === filters.overlap;
    const request = overlapRequest(filters);
    if (!request) {
      clear();
      say("");
      announce(false);
      return;
    }
    if (request.problem) {
      clear();
      say(request.problem);
      announce(false);
      return;
    }
    const zoom = Math.floor(map.getZoom());
    if (zoom < MIN_ZOOM) {
      clear();
      announce(false);
      if (autoMove) {
        say("Moving the map to where overlaps can be shown...");
        moveToOverlaps(filters); // its "moveend" asks for the overlaps
        return;
      }
      movedNote = "";
      say(`Zoom in to see overlaps (zoom ${MIN_ZOOM} or closer; now ${zoom}). Use a button below, or zoom the map.`);
      actions.hidden = false;
      return;
    }
    say("Finding overlaps...");
    const controller = new AbortController();
    const abortTimer = setTimeout(() => controller.abort(), TIMEOUT_MS);
    let geojson = null;
    let problem = null;
    try {
      const response = await fetch(overlapUrl(request, map.getBounds(), zoom, filters.country), { signal: controller.signal });
      if (response.ok) geojson = await response.json();
      else problem = response.status === 503 ? "The map server is busy or the data is not built. Try again in a moment." : "Overlaps could not be loaded.";
    } catch (err) {
      problem = "Could not reach the server.";
    } finally {
      clearTimeout(abortTimer);
    }
    if (id !== counter) return; // a newer view or filter took over
    if (!geojson) {
      clear();
      say(problem);
      announce(false);
      return;
    }
    const features = geojson.features || [];
    const lead = movedNote;
    movedNote = "";
    if (!features.length) {
      clear();
      const more = IMPORTANT.filter((id) => id !== "ISRA" && !request.groups.split(/[;,]/).includes(id));
      say(`${lead}No overlaps in this view. Move the map${more.length ? `, or tick more important-area types (for example ${more[0]})` : ""}.`);
      announce(true, [], datasetsOf(request));
      return;
    }
    draw(geojson);
    const counts = Array.from(new Set(features.map((f) => (f.properties || {}).count))).sort();
    say(`${lead}${features.length} overlap${features.length === 1 ? "" : "s"} in this view${geojson.capped ? " (largest areas only)" : ""}. Other layers are hidden while overlaps are shown.`);
    announce(true, counts, datasetsOf(request));
  }

  function datasetsOf(request) {
    return request.groups.split(/[;,]/);
  }

  let lastMode = "off";
  function onState(filters) {
    const key = `${filters.overlap}|${filters.datasets.join(",")}|${filters.categories.join(",")}|${filters.country}`;
    if (key === lastKey) return;
    lastKey = key;
    const turnedOn = filters.overlap !== "off" && filters.overlap !== lastMode;
    lastMode = filters.overlap || "off";
    refresh(turnedOn);
  }

  map.on("moveend", () => {
    if (getFilters().overlap === "off") return;
    clearTimeout(timer);
    timer = setTimeout(refresh, MOVE_DEBOUNCE_MS);
  });
  subscribe(onState);
  lastMode = getFilters().overlap || "off"; // a share link with overlaps on keeps its own view
  onState(getFilters());
}
