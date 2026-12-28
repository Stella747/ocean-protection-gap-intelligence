// Country index from GET /stats/countries (docs/contracts.md section 3).
// Pure data module, no DOM. Loads once, never throws into the caller.
import { API_BASE } from "./config.js";

let promise = null;
let records = [];
let byIso3 = new Map();
let info = { reason: null, week: null, generated_at: null };

// Fetches and caches the index. Resolves to
// { countries, reason, week, generated_at }; reason is null on success,
// else "not_built" (503), "unreachable" (network) or "error".
export function loadCountries() {
  if (!promise) promise = fetchCountries();
  return promise;
}

async function fetchCountries() {
  let res;
  try {
    res = await fetch(`${API_BASE}/stats/countries`);
  } catch (err) {
    return fail("unreachable");
  }
  if (!res.ok) return fail(res.status === 503 ? "not_built" : "error");
  let body;
  try {
    body = await res.json();
  } catch (err) {
    return fail("error");
  }
  const list = body && Array.isArray(body.countries) ? body.countries : null;
  if (!list) return fail("error");
  records = list
    .filter((c) => c && typeof c.iso3 === "string" && typeof c.name === "string")
    .sort((a, b) => a.name.localeCompare(b.name));
  byIso3 = new Map(records.map((c) => [c.iso3.toUpperCase(), c]));
  info = { reason: null, week: body.week ?? null, generated_at: body.generated_at ?? null };
  return snapshot();
}

function fail(reason) {
  records = [];
  byIso3 = new Map();
  info = { reason, week: null, generated_at: null };
  return snapshot();
}

function snapshot() {
  return { countries: records.slice(), ...info };
}

// All countries sorted by name (empty before load or after a failure).
export function listCountries() {
  return records.slice();
}

// Record for an ISO3 code (case-insensitive) or null.
export function resolveCountry(iso3) {
  if (typeof iso3 !== "string") return null;
  return byIso3.get(iso3.trim().toUpperCase()) || null;
}

// Case-insensitive "name contains" search, sorted by name.
// An empty query returns all countries.
export function searchCountries(query) {
  const q = String(query || "").trim().toLowerCase();
  if (!q) return records.slice();
  return records.filter((c) => c.name.toLowerCase().includes(q));
}

// Why the list is empty: null, "not_built", "unreachable" or "error".
export function getCountriesReason() {
  return info.reason;
}

// Snapshot metadata of the loaded data.
export function getCountriesMeta() {
  return { week: info.week, generated_at: info.generated_at };
}
