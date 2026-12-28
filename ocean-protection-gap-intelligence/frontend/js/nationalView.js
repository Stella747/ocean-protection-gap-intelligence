import { map } from "./map.js";
import { getFilters, subscribe } from "./state.js";
import { getCountryLayers, whenBoundariesLoaded, COUNTRY_STYLE, EEZ_STYLE } from "./boundaries.js";

// National view: highlights the selected sovereign's land and EEZ outlines
// and fits the map to them. Reacts to the `country` filter only, so clicks,
// the filters panel and chat commands share one path. Zoom and pan are never
// locked. Renders no text; the outcome goes out as the window event
// "nationalview" and getNationalViewInfo().

const WORLD_CENTER = [20, 0];
const WORLD_ZOOM = 2;
const FIT_OPTIONS = { padding: [20, 20], maxZoom: 8 };
// Latitude limit for fitting the view. Web Mercator stretches the poles: Canada's and Russia's EEZs
// reach 85-86 degrees north, which alone made their extent too tall for zoom 3, so both opened at
// zoom 2 with the whole world in view. The highlight still covers the whole country; only the view
// stops at 82 degrees (the far north of the Arctic islands can sit at the screen edge).
const MAX_VIEW_LAT = 82;
const NEAR_WORLD_ZOOM = 2; // a padded fit at this zoom or less shows the whole world, not the country

const LAND_HIGHLIGHT = { color: "#e67e22", weight: 3, fillColor: "#e67e22", fillOpacity: 0.25 };
const EEZ_HIGHLIGHT = {
  color: "#d35400",
  weight: 3,
  dashArray: null,
  fillColor: "#e67e22",
  fillOpacity: 0.12,
};

let highlighted = []; // [{ layer, base }]
let info = null;
let sequence = 0;
let lastCountry = "|"; // key "<country>|<countries>" of the last view shown; "|" is none

// Outer rings of a polygon layer, one per polygon part. Working per part
// keeps shapes that straddle the antimeridian from spanning the world.
function outerRings(layer) {
  if (!layer || typeof layer.getLatLngs !== "function") return [];
  const ll = layer.getLatLngs();
  if (!Array.isArray(ll) || ll.length === 0) return [];
  if (ll[0] && ll[0][0] && typeof ll[0][0].lat === "number") return [ll[0]]; // Polygon
  return ll.map((poly) => poly && poly[0]).filter((ring) => Array.isArray(ring) && ring.length); // MultiPolygon
}

function partBounds(layer) {
  return outerRings(layer).map((ring) => L.latLngBounds(ring));
}

function boundsArea(b) {
  return (b.getEast() - b.getWest()) * (b.getNorth() - b.getSouth());
}

function largest(boundsList) {
  let best = null;
  for (const b of boundsList) if (!best || boundsArea(b) > boundsArea(best)) best = b;
  return best;
}

// Degrees between two boxes (0 when they touch or overlap).
function gap(a, b) {
  const dx = Math.max(0, a.getWest() - b.getEast(), b.getWest() - a.getEast());
  const dy = Math.max(0, a.getSouth() - b.getNorth(), b.getSouth() - a.getNorth());
  return Math.hypot(dx, dy);
}

function pieceArea(layer) {
  const props = (layer.feature && layer.feature.properties) || {};
  const area = Number(props.AREA_KM2);
  return Number.isFinite(area) ? area : 0;
}

// Extent rule (design.md, "Country identity"): the land outline (its largest
// part per land feature) plus the one EEZ piece nearest to it, using that
// piece's part nearest to the land. Without land: the largest EEZ piece by
// AREA_KM2 (bounds area as tie-break), its largest part. Never all pieces,
// so distant territories do not force a world view.
function computeExtent(landLayers, eezLayers) {
  const landParts = landLayers.map((l) => largest(partBounds(l))).filter(Boolean);
  let anchor = null;
  for (const b of landParts) anchor = anchor ? anchor.extend(b) : L.latLngBounds(b.getSouthWest(), b.getNorthEast());
  // Land features of one sovereign are close together; a union wider than
  // half the world means an antimeridian mix, so keep the largest part only.
  if (anchor && anchor.getEast() - anchor.getWest() > 180) anchor = largest(landParts);

  let eezPart = null;
  if (anchor) {
    let bestGap = Infinity;
    let bestArea = -1;
    for (const layer of eezLayers) {
      for (const b of partBounds(layer)) {
        const g = gap(anchor, b);
        const a = boundsArea(b);
        if (g < bestGap || (g === bestGap && a > bestArea)) {
          bestGap = g;
          bestArea = a;
          eezPart = b;
        }
      }
    }
  } else if (eezLayers.length) {
    const piece = eezLayers.slice().sort((x, y) => {
      const d = pieceArea(y) - pieceArea(x);
      if (d !== 0) return d;
      return (largest(partBounds(y)) ? boundsArea(largest(partBounds(y))) : 0) -
        (largest(partBounds(x)) ? boundsArea(largest(partBounds(x))) : 0);
    })[0];
    eezPart = largest(partBounds(piece));
  }

  let result = anchor;
  if (eezPart) {
    if (!result) result = eezPart;
    else {
      const union = L.latLngBounds(result.getSouthWest(), result.getNorthEast()).extend(eezPart);
      result = union.getEast() - union.getWest() > 180 ? result : union;
    }
  }
  return result;
}

// The view for an extent: latitudes limited to MAX_VIEW_LAT, then fitted with the usual padding. When
// the padding alone costs a whole zoom level (Russia is 153 degrees wide; zoom 3 shows about 155 on an
// 880-pixel map, 148 once 20 pixels are kept free on each side), fit edge to edge instead.
export function viewForExtent(extent) {
  const south = Math.max(extent.getSouth(), -MAX_VIEW_LAT);
  const north = Math.min(extent.getNorth(), MAX_VIEW_LAT);
  const bounds = south < north
    ? L.latLngBounds([south, extent.getWest()], [north, extent.getEast()])
    : extent;
  const pad = L.point(FIT_OPTIONS.padding[0] * 2, FIT_OPTIONS.padding[1] * 2);
  const padded = Math.min(map.getBoundsZoom(bounds, false, pad), FIT_OPTIONS.maxZoom);
  const tight = Math.min(map.getBoundsZoom(bounds, false, L.point(0, 0)), FIT_OPTIONS.maxZoom);
  // Only when the padded fit would be a whole-world view (zoom 2 or less): other countries keep their
  // margin, so their outline does not sit on the screen edge.
  const useTight = tight > padded && padded <= NEAR_WORLD_ZOOM;
  return { bounds, zoom: useTight ? tight : padded, tight: useTight };
}

// The next country selection highlights the country but leaves the map where it is: used by
// "zoom to New Caledonia", which frames the territory itself (commands.js keepView). 5 Dec
// evaluation: waiting for the country's fit and then framing the territory lost the race once
// on a slow machine and ended on metropolitan France.
let keepViewNext = false;
export function keepViewOnce() {
  keepViewNext = true;
}

function fitExtent(extent) {
  const view = viewForExtent(extent);
  if (view.tight) map.setView(view.bounds.getCenter(), view.zoom);
  else map.fitBounds(view.bounds, FIT_OPTIONS);
}

function setHighlight(layers, style, base) {
  for (const layer of layers) {
    highlighted.push({ layer, base });
    layer.setStyle(style);
    if (typeof layer.bringToFront === "function") layer.bringToFront();
  }
}

function clearHighlight() {
  for (const { layer, base } of highlighted) layer.setStyle(base);
  highlighted = [];
}

function publish(detail) {
  info = detail.iso3 ? detail : null;
  window.dispatchEvent(new CustomEvent("nationalview", { detail }));
}

// Same object as the last "nationalview" event detail; null when no country.
export function getNationalViewInfo() {
  return info ? { ...info, missing: info.missing.slice() } : null;
}

async function show(country, countries) {
  const token = ++sequence;
  const keep = keepViewNext; // read and cleared at once: a later selection never inherits it
  keepViewNext = false;
  await whenBoundariesLoaded();
  if (token !== sequence) return; // a newer selection superseded this one
  clearHighlight();

  if (!country) {
    map.setView(WORLD_CENTER, WORLD_ZOOM);
    publish({ iso3: null, hasLand: false, hasEez: false, missing: [] });
    return;
  }

  const { land, eez } = getCountryLayers(country);
  const missing = [];
  if (land.length === 0) missing.push("land");
  if (eez.length === 0) missing.push("eez");

  // Several countries selected (countryCompare.js): highlight all of them and frame them together
  // (each country's own extent, joined; when that spans more than half the world, the focused
  // country alone is framed).
  const others = (countries || []).filter((c) => c !== String(country).trim().toUpperCase());
  let extent = computeExtent(land, eez);
  for (const code of others) {
    const parts = getCountryLayers(code);
    setHighlight(parts.eez, EEZ_HIGHLIGHT, EEZ_STYLE);
    setHighlight(parts.land, LAND_HIGHLIGHT, COUNTRY_STYLE);
    const own = computeExtent(parts.land, parts.eez);
    if (own && own.isValid() && extent && extent.isValid()) {
      const joined = L.latLngBounds(extent.getSouthWest(), extent.getNorthEast()).extend(own);
      if (joined.getEast() - joined.getWest() <= 180) extent = joined;
    }
  }
  setHighlight(eez, EEZ_HIGHLIGHT, EEZ_STYLE);
  setHighlight(land, LAND_HIGHLIGHT, COUNTRY_STYLE);

  if (extent && extent.isValid() && !keep) fitExtent(extent);

  publish({
    iso3: String(country).trim().toUpperCase(),
    hasLand: land.length > 0,
    hasEez: eez.length > 0,
    missing,
  });
}

function onCountryChange(country, countries = []) {
  const key = `${country || ""}|${countries.join(",")}`;
  if (key === lastCountry) return;
  lastCountry = key;
  show(country, countries).catch((err) => console.error("national view failed", err));
}

export function initNationalView() {
  subscribe((filters) => onCountryChange(filters.country, filters.countries));
  const current = getFilters();
  if (current.country) onCountryChange(current.country, current.countries);
  // "zoom to the Pacific region" sends the selection that is already set, so the state does not
  // change; commands.js then asks for the view again with window "refitselection" (Tester, 26 Nov).
  window.addEventListener("refitselection", () => {
    const f = getFilters();
    if (!f.country) return;
    lastCountry = `${f.country}|${f.countries.join(",")}`;
    show(f.country, f.countries).catch((err) => console.error("national view failed", err));
  });
}
