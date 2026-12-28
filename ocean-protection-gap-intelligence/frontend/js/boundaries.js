import { API_BASE } from "./config.js";
import { map } from "./map.js";
import { selectMode, setFilters, toggleCountry } from "./state.js";

// ---- Countries + EEZ context layers ----
// Jurisdictional context only (not protected areas), so they use styles that
// differ from the region colors and the upload layer. Dedicated panes sit
// above the base tiles (z 200) but below the region overlays (z 400), so
// region clicks keep working: the browser hands the click to the topmost
// pane, and nothing here stops propagation. No fitBounds: the map keeps its
// world view.
map.createPane("countriesPane").style.zIndex = 250;
map.createPane("eezPane").style.zIndex = 260;

export const COUNTRY_STYLE = { color: "#7f8c8d", weight: 1, fillColor: "#bdc3c7", fillOpacity: 0.1 };
export const EEZ_STYLE = {
  color: "#006d77", // dark teal; was #0077be, too close to the EBSA blue
  weight: 1.5,
  dashArray: "6 4",
  fillColor: "#5fb3b3",
  fillOpacity: 0.05,
};

// Per-feature layers by sovereign ISO3 (upper case). One sovereign can have
// several EEZ pieces, so both sides are lists.
const index = new Map();
window.__demoCountryIndex = index;

let markLoaded;
const loaded = new Promise((resolve) => {
  markLoaded = resolve;
});

// Resolves (never rejects) once loadEezAndCountries has finished, even when
// a layer failed to load.
export function whenBoundariesLoaded() {
  return loaded;
}

// Normalizes a code; "" for missing or the Natural Earth placeholder "-99".
function cleanCode(value) {
  if (typeof value !== "string") return "";
  const code = value.trim().toUpperCase();
  return code === "-99" ? "" : code;
}

// Land: indexed under ADM0_A3 and ISO_A3 (both when valid and distinct), so
// features such as W. Sahara (SAH / ESH) are found by either code. Empty
// list means the feature cannot be indexed.
function landCodes(props) {
  const codes = [cleanCode(props.ADM0_A3), cleanCode(props.ISO_A3)].filter(Boolean);
  return Array.from(new Set(codes));
}

function eezCodes(props) {
  const code = cleanCode(props.ISO_SOV1);
  return code ? [code] : [];
}

function addToIndex(iso3, kind, layer) {
  let entry = index.get(iso3);
  if (!entry) {
    entry = { land: [], eez: [] };
    index.set(iso3, entry);
  }
  entry[kind].push(layer);
}

// Code a click selects: the first code that also has an EEZ (the one the
// statistics use), else the first code.
function clickCode(codes) {
  const withEez = codes.find((c) => {
    const entry = index.get(c);
    return entry && entry.eez.length > 0;
  });
  return withEez || codes[0];
}

// Returns { land: Layer[], eez: Layer[] } for a sovereign code
// (case-insensitive). Empty arrays when unknown.
export function getCountryLayers(iso3) {
  const entry = index.get(cleanCode(iso3));
  return {
    land: entry ? entry.land.slice() : [],
    eez: entry ? entry.eez.slice() : [],
  };
}

// Sovereign codes that have at least one layer (land or EEZ).
export function listIndexedCodes() {
  return Array.from(index.keys());
}

function makeOnEachFeature(kind, codesOf) {
  return (feature, layer) => {
    const codes = codesOf(feature.properties || {});
    if (codes.length === 0) return;
    for (const code of codes) addToIndex(code, kind, layer);
    // Ctrl-click (Cmd-click on a Mac) adds the country to, or removes it from, the selection of
    // several countries (countryCompare.js); a plain click selects only this country.
    layer.on("click", (event) => {
      const dom = event && event.originalEvent;
      if (selectMode.on || (dom && (dom.ctrlKey || dom.metaKey))) toggleCountry(clickCode(codes));
      else setFilters({ country: clickCode(codes) });
    });
    layer.on("mouseover", () => {
      const el = layer.getElement && layer.getElement();
      if (el) el.style.cursor = "pointer";
    });
  };
}

async function loadBoundaryLayer(path, pane, style, kind, codesOf) {
  try {
    const response = await fetch(`${API_BASE}${path}`);
    if (!response.ok) {
      return null;
    }
    const geojson = await response.json();
    return L.geoJSON(geojson, {
      pane,
      style: () => style,
      interactive: true,
      onEachFeature: makeOnEachFeature(kind, codesOf),
    }).addTo(map);
  } catch (err) {
    // Network/parse failure: the map still works without this layer.
    return null;
  }
}

export async function loadEezAndCountries() {
  try {
    window.__demoCountriesLayer = await loadBoundaryLayer(
      "/country-boundaries",
      "countriesPane",
      COUNTRY_STYLE,
      "land",
      landCodes,
    );
    window.__demoEezLayer = await loadBoundaryLayer("/eez", "eezPane", EEZ_STYLE, "eez", eezCodes);
  } finally {
    markLoaded();
  }
}
