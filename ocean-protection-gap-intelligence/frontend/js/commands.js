import { map } from "./map.js";
import { getFilters, setFilters } from "./state.js";
import { getCountryLayers, whenBoundariesLoaded } from "./boundaries.js";
import { keepViewOnce } from "./nationalView.js";

// Map commands (docs/contracts.md section 5) for chat and later features.
// executeCommand(cmd) takes one command or an array of commands, never throws
// and returns { ok, action, ... } per command (an array for an array input).
// Actions: selectCountry, setFilters (datasets, categories, country, nameQuery,
// gapsMode, gapTypes), showLayers, zoomTo, setGapMode ({enabled, types?}),
// zoomBy ({delta} -3..3, not 0) and panBy ({direction} north/south/east/west).
// State changes go through setFilters only. No side effects at import time
// except registering window.executeMapCommand.

const FIT_OPTIONS = { padding: [20, 20], maxZoom: 8 };
const ISO3 = /^[A-Za-z]{3}$/;

function fail(action, reason, extra) {
  return { ok: false, action, reason, ...extra };
}

// Normalised ISO3: "FJI", null (clear) or undefined (invalid).
function cleanCountry(value) {
  if (value === null || value === "") return null;
  if (typeof value !== "string") return undefined;
  const code = value.trim();
  if (code === "") return null;
  return ISO3.test(code) ? code.toUpperCase() : undefined;
}

// Array of non-empty strings mapped through fn, or undefined when invalid.
function cleanList(value, fn) {
  if (!Array.isArray(value)) return undefined;
  const out = [];
  for (const item of value) {
    if (typeof item !== "string") return undefined;
    const text = item.trim();
    if (text) out.push(fn(text));
  }
  return out.filter((item, i) => out.indexOf(item) === i);
}

const upper = (s) => s.toUpperCase();
const lower = (s) => s.toLowerCase();

// A new country selection makes nationalView.js fit the map to the whole country, after the
// boundaries load and on the next animation frame. A zoomTo with bounds that follows in the same
// batch ("zoom to New Caledonia": select France, frame New Caledonia) waits for that fit to end,
// or it would be undone (as for share links, shareLink.js). Gives up waiting after a few seconds.
const VIEW_WAIT_MS = 4000;
const FIT_END_WAIT_MS = 1500;
let nationalViewSettled = null;

function waitForNationalView() {
  return new Promise((resolve) => {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      window.removeEventListener("nationalview", onView);
      map.off("moveend", finish);
      resolve();
    };
    const onView = () => {
      window.removeEventListener("nationalview", onView);
      map.once("moveend", finish); // the fit's animation ends
      setTimeout(finish, FIT_END_WAIT_MS); // the fit did not move the map
    };
    window.addEventListener("nationalview", onView);
    setTimeout(finish, VIEW_WAIT_MS);
  });
}

function selectCountry(cmd) {
  const country = cleanCountry(cmd.country);
  if (country === undefined) return fail("selectCountry", "country must be a 3-letter ISO3 code or null");
  if (country && country !== getFilters().country) {
    // keepView: highlight the country without moving the map (a zoomTo before it framed a territory).
    if (cmd.keepView === true) keepViewOnce();
    else nationalViewSettled = waitForNationalView();
  }
  setFilters({ country });
  return { ok: true, action: "selectCountry", country };
}

function applyFilters(cmd) {
  // The contract says "partial filter state": accept it nested under
  // `filters` or as the other keys of the command itself.
  let input = cmd.filters;
  if (input === undefined) {
    input = { ...cmd };
    delete input.action;
  } else if (!input || typeof input !== "object" || Array.isArray(input)) {
    return fail("setFilters", "filters must be an object");
  }
  const partial = {};
  const rejected = [];
  for (const key of Object.keys(input)) {
    const value = input[key];
    let clean;
    if (key === "datasets") clean = cleanList(value, upper);
    else if (key === "categories") clean = cleanList(value, lower);
    else if (key === "country") clean = cleanCountry(value);
    else if (key === "nameQuery") clean = typeof value === "string" ? value : undefined;
    else if (key === "gapsMode") clean = typeof value === "boolean" ? value : undefined;
    else if (key === "gapTypes") clean = cleanList(value, upper);
    // Several countries and a custom region's name (chat "define a region", 26 Nov).
    else if (key === "countries") clean = cleanList(value, upper);
    else if (key === "regionName") clean = typeof value === "string" && value.length <= 60 ? value : undefined;
    else {
      rejected.push({ key, reason: "unknown key" });
      continue;
    }
    if (clean === undefined) rejected.push({ key, reason: "invalid value" });
    else partial[key] = clean;
  }
  const applied = Object.keys(partial);
  if (applied.length) setFilters(partial);
  // A command that sets a selection of countries (a custom region) also frames it, even when the
  // same selection was already set (nationalView.js listens; Tester, 26 Nov).
  if (applied.includes("countries") && partial.countries.length) window.dispatchEvent(new CustomEvent("refitselection"));
  if (!applied.length) return fail("setFilters", "no valid filters", { rejected });
  return { ok: true, action: "setFilters", applied: partial, rejected };
}

function showLayers(cmd) {
  const datasets = cleanList(cmd.datasets, upper);
  if (!datasets) return fail("showLayers", "datasets must be an array of strings");
  setFilters({ datasets });
  return { ok: true, action: "showLayers", datasets };
}

// Turns the gap layer on or off. `types` is optional: omitted leaves gapTypes
// unchanged, [] means every type. One setFilters call, nothing changes on error.
function setGapMode(cmd) {
  if (typeof cmd.enabled !== "boolean") return fail("setGapMode", "enabled must be true or false");
  const partial = { gapsMode: cmd.enabled };
  if (cmd.types !== undefined) {
    const types = cleanList(cmd.types, upper);
    if (!types) return fail("setGapMode", "types must be an array of strings");
    partial.gapTypes = types;
  }
  setFilters(partial);
  const out = { ok: true, action: "setGapMode", gapsMode: partial.gapsMode };
  if (partial.gapTypes) out.gapTypes = partial.gapTypes.slice();
  return out;
}

// Zooms in (positive) or out (negative) by a whole number of levels, -3..3,
// not 0. Clamped to the map's min and max zoom; reports the zoom reached.
function zoomBy(cmd) {
  const delta = cmd.delta;
  if (!Number.isInteger(delta) || delta === 0 || Math.abs(delta) > 3) {
    return fail("zoomBy", "delta must be a whole number from -3 to 3, not 0");
  }
  const min = map.getMinZoom();
  const max = map.getMaxZoom();
  const target = Math.min(Number.isFinite(max) ? max : 18, Math.max(Number.isFinite(min) ? min : 0, map.getZoom() + delta));
  map.setZoom(target);
  return { ok: true, action: "zoomBy", delta, zoom: target };
}

// Pans by a third of the map's size in a compass direction.
const PAN_DIRECTIONS = { north: [0, -1], south: [0, 1], east: [1, 0], west: [-1, 0] };

function panBy(cmd) {
  const direction = typeof cmd.direction === "string" ? cmd.direction.trim().toLowerCase() : "";
  const unit = PAN_DIRECTIONS[direction];
  if (!unit) return fail("panBy", "direction must be north, south, east or west");
  const size = map.getSize();
  map.panBy([Math.round(unit[0] * size.x / 3), Math.round(unit[1] * size.y / 3)]);
  return { ok: true, action: "panBy", direction };
}

function isLonLat(w, s, e, n) {
  return [w, s, e, n].every((v) => typeof v === "number" && Number.isFinite(v)) &&
    w < e && s < n && s >= -90 && n <= 90;
}

// Largest outer ring (by box area) of a polygon layer, as Leaflet bounds.
function biggestPart(layer) {
  if (!layer || typeof layer.getLatLngs !== "function") return null;
  const ll = layer.getLatLngs();
  const rings = ll[0] && ll[0][0] && typeof ll[0][0].lat === "number" ? [ll[0]] : ll.map((p) => p && p[0]);
  let best = null;
  let bestArea = -1;
  for (const ring of rings) {
    if (!Array.isArray(ring) || !ring.length) continue;
    const b = L.latLngBounds(ring);
    const area = (b.getEast() - b.getWest()) * (b.getNorth() - b.getSouth());
    if (area > bestArea) {
      best = b;
      bestArea = area;
    }
  }
  return best;
}

// Zoom only (the filter stays as is): largest land part, else the EEZ piece
// with the largest AREA_KM2. The simple rule; nationalView.js adds the
// nearest EEZ piece for selections.
async function zoomToCountry(country) {
  await whenBoundariesLoaded();
  const { land, eez } = getCountryLayers(country);
  let target = null;
  for (const layer of land) {
    const b = biggestPart(layer);
    if (b && (!target || b.getNorth() - b.getSouth() > target.getNorth() - target.getSouth())) target = b;
  }
  if (!target && eez.length) {
    const area = (l) => Number(l.feature && l.feature.properties && l.feature.properties.AREA_KM2) || 0;
    target = biggestPart(eez.slice().sort((a, b) => area(b) - area(a))[0]);
  }
  if (!target || !target.isValid()) return fail("zoomTo", "no outline for country", { country });
  map.fitBounds(target, FIT_OPTIONS);
  return { ok: true, action: "zoomTo", country };
}

async function zoomTo(cmd) {
  if (cmd.bounds !== undefined && cmd.bounds !== null) {
    const b = cmd.bounds;
    if (!Array.isArray(b) || b.length !== 4 || !isLonLat(b[0], b[1], b[2], b[3])) {
      return fail("zoomTo", "bounds must be [west, south, east, north] with west < east, south < north");
    }
    if (nationalViewSettled) {
      const pending = nationalViewSettled;
      nationalViewSettled = null;
      await pending; // let the country's own fit finish first, then frame these bounds
    }
    // Design: bounds are [west, south, east, north]; Leaflet wants [lat, lng].
    map.fitBounds([[b[1], b[0]], [b[3], b[2]]], FIT_OPTIONS);
    return { ok: true, action: "zoomTo", bounds: b.slice() };
  }
  const country = cleanCountry(cmd.country);
  if (!country) return fail("zoomTo", "needs bounds or a country ISO3 code");
  return zoomToCountry(country);
}

const HANDLERS = { selectCountry, setFilters: applyFilters, showLayers, zoomTo, setGapMode, zoomBy, panBy };

async function runOne(cmd) {
  if (!cmd || typeof cmd !== "object" || Array.isArray(cmd)) return fail(undefined, "command must be an object");
  const action = cmd.action;
  if (typeof action !== "string" || !Object.prototype.hasOwnProperty.call(HANDLERS, action)) {
    return fail(typeof action === "string" ? action : undefined, "unknown action");
  }
  try {
    return await HANDLERS[action](cmd);
  } catch (err) {
    console.warn("map command failed", action, err);
    return fail(action, "command failed");
  }
}

export async function executeCommand(command) {
  if (Array.isArray(command)) {
    const results = [];
    for (const cmd of command) results.push(await runOne(cmd));
    return results;
  }
  return runOne(command);
}

window.executeMapCommand = executeCommand;
