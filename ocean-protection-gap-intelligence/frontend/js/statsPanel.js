// Country panel: protection statistics for the selected country. Follows the
// shared state (`country`) and renders into #country-panel, which is an
// aria-live region. Everything from the API goes in through textContent.
import { API_BASE } from "./config.js";
import { getFilters, subscribe } from "./state.js";
import { getNationalViewInfo } from "./nationalView.js";

const MSG_NOT_BUILT = "Statistics have not been built, so figures are unavailable.";
const MSG_UNREACHABLE = "Could not reach the server.";
const MSG_FAILED = "Statistics could not be loaded.";

const NOTE_LAND = "No land outline in the boundary data for this country; showing its waters only.";
const NOTE_EEZ = "No EEZ outline in the boundary data for this country; showing land only.";
const NOTE_BOTH = "No outlines found for this country.";

let mount = null;
let sequence = 0; // latest stats request; older responses are dropped
let selected = null; // ISO3 shown in the panel, upper case
let missing = []; // missing outlines reported for `selected`
let noteEl = null;
let definitions = null; // cached success only

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// One decimal and "%", or "No data" when the value is not a number. Rounds
// half up on the decimal value (toFixed would show 2.55 as 2.5).
function percent(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "No data";
  return `${(Math.round(value * 10) / 10).toFixed(1)}%`;
}

function isNumber(value) {
  return typeof value === "number" && Number.isFinite(value);
}

// Unprotected important area inside the country's EEZ, from the stats response:
// important_km2 - important_protected_km2 (the overlay already merged overlaps).
// Not a sum of /gaps gap_km2, which double counts overlaps and includes water
// outside the EEZ (spec map-layers-and-gaps, requirement 8.3).
function unprotectedImportant(stats) {
  const total = stats.important_km2;
  const prot = stats.important_protected_km2;
  if (!isNumber(total) || !isNumber(prot)) return "No data";
  const gap = Math.max(0, total - prot); // rounding can make prot a hair above total
  const km2 = `${Math.round(gap).toLocaleString("en-US")} km\u00b2`;
  return total > 0 ? `${km2} (${percent((gap / total) * 100)} of important area)` : `${km2} (no important areas)`;
}

// "2025-01-31 12:30 UTC"; the raw text if it is not a date.
function formatDate(text) {
  const d = new Date(text);
  if (!text || Number.isNaN(d.getTime())) return text ? String(text) : "unknown time";
  return `${d.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

function row(list, label, value) {
  const wrap = el("div", "stat-row");
  wrap.append(el("dt", "stat-row-label", label), el("dd", "stat-row-value", value));
  list.append(wrap);
}

// Shows the missing-outline note for the selected country, if any.
function updateNote() {
  if (!noteEl) return;
  const noLand = missing.includes("land");
  const noEez = missing.includes("eez");
  noteEl.textContent = noLand && noEez ? NOTE_BOTH : noLand ? NOTE_LAND : noEez ? NOTE_EEZ : "";
  noteEl.hidden = noteEl.textContent === "";
}

function onNationalView(detail) {
  if (!selected || !detail || String(detail.iso3 || "").toUpperCase() !== selected) return;
  missing = Array.isArray(detail.missing) ? detail.missing.slice() : [];
  updateNote();
}

// Definitions from GET /stats/definitions; null on any failure (not cached).
async function loadDefinitions() {
  if (definitions) return definitions;
  try {
    const res = await fetch(`${API_BASE}/stats/definitions`);
    if (!res.ok) return null;
    const data = await res.json();
    if (!data || typeof data !== "object") return null;
    definitions = data;
    return data;
  } catch (err) {
    return null;
  }
}

function definitionsText(defs) {
  const parts = [];
  const high = defs && defs.highly_protected;
  if (high && Array.isArray(high.levels) && high.levels.length) {
    const source = high.source_dataset ? `${high.source_dataset} ` : "";
    parts.push(`Highly or fully protected means ${source}protection levels: ${high.levels.join(", ")}.`);
  }
  const prot = defs && defs.protected;
  if (prot && Array.isArray(prot.exclude_statuses) && prot.exclude_statuses.length) {
    parts.push(`Protected excludes statuses: ${prot.exclude_statuses.join(", ")}.`);
  }
  return parts.join(" ");
}

// Folded by default (30 Nov): the panel is a card on the map now, so the figures come first.
function methodology(defs) {
  const box = el("details", "stat-method");
  box.append(el("summary", "", "How to read these figures"));
  const list = el("ul", "stat-method-list");
  [
    "Percentages are shares of the sovereign's EEZ (important areas protected is a share of the important-area extent).",
    "\"Protected\" includes multi-use areas such as WDPA's, which is why highly or fully protected is shown separately.",
    "WDPA point sites and high-seas areas are not counted.",
    "Figures are indicative.",
  ].forEach((text) => list.append(el("li", "", text)));
  box.append(list);
  const line = defs ? definitionsText(defs) : "";
  if (line) box.append(el("p", "stat-method-defs", line));
  return box;
}

function renderStats(stats, defs, iso3) {
  const name = stats.name ? String(stats.name) : iso3;
  const frag = document.createDocumentFragment();
  frag.append(el("p", "visually-hidden", `Statistics for ${name} loaded.`));
  frag.append(el("h2", "", `${name} (${String(stats.iso3 || iso3).toUpperCase()})`));

  const list = el("dl", "stat-rows");
  const ds = stats.datasets && typeof stats.datasets === "object" ? stats.datasets : {};
  const ids = Object.keys(ds).sort();
  row(list, "Datasets in its waters", ids.length ? ids.map((id) => `${id}: ${ds[id]}`).join(", ") : "none");
  row(list, "Protected", percent(stats.pct_protected));
  row(list, "Highly or fully protected", percent(stats.pct_highly_protected));
  row(list, "Important areas protected", percent(stats.pct_important_protected));
  row(list, "Unprotected important area", unprotectedImportant(stats));
  const pressure = stats.pressure_level;
  row(list, "Pressure level", pressure === null || pressure === undefined ? "Not available yet" : String(pressure));
  frag.append(list);

  frag.append(el("p", "hint", `Week ${stats.week}, calculated ${formatDate(stats.generated_at)}`));
  frag.append(methodology(defs));
  return frag;
}

// Replaces the panel content: a status body plus the outline note.
function setBody(content, isError) {
  const body = el("div", isError ? "stat-body stat-error" : "stat-body");
  body.append(content);
  noteEl = el("p", "stat-note");
  mount.replaceChildren(body, noteEl);
  updateNote();
}

async function fetchStats(iso3) {
  const res = await fetch(`${API_BASE}/stats/country/${encodeURIComponent(iso3)}`);
  if (res.status === 404) return { error: `No statistics exist for ${iso3}.` };
  if (res.status === 503) return { error: MSG_NOT_BUILT };
  if (!res.ok) return { error: MSG_FAILED };
  try {
    return { stats: await res.json() };
  } catch (err) {
    return { error: MSG_FAILED };
  }
}

async function show(iso3) {
  const token = ++sequence;
  selected = iso3;
  missing = [];
  const info = getNationalViewInfo();
  if (info && String(info.iso3).toUpperCase() === iso3) missing = info.missing.slice();
  setBody(el("p", "hint", "Loading statistics..."), false);

  let result;
  try {
    result = await fetchStats(iso3);
  } catch (err) {
    result = { error: MSG_UNREACHABLE };
  }
  if (token !== sequence) return;

  if (result.error) {
    const p = el("p", "", result.error);
    p.setAttribute("role", "status");
    setBody(p, true);
    return;
  }
  const defs = await loadDefinitions();
  if (token !== sequence) return;
  setBody(renderStats(result.stats, defs, iso3), false);
}

function onCountry(country) {
  const iso3 = country ? String(country).trim().toUpperCase() : null;
  if (iso3 === selected) return;
  if (!iso3) {
    sequence++; // drop anything in flight
    selected = null;
    missing = [];
    noteEl = null;
    mount.replaceChildren(); // empty, so the panel hides
    return;
  }
  show(iso3).catch((err) => {
    console.error("country panel failed", err);
  });
}

export function initStatsPanel() {
  mount = document.getElementById("country-panel");
  if (!mount) return;
  window.addEventListener("nationalview", (event) => onNationalView(event.detail));
  subscribe((filters) => onCountry(filters.country));
  const current = getFilters().country;
  if (current) onCountry(current);
}
