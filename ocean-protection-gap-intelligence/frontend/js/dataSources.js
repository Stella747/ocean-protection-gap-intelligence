// Data sources (#data-sources): one row per dataset id in docs/contracts.md.
// Green badge "N regions" when the dataset has records, red badge "not available"
// when it has none. Counts come from GET /stats/summary (WDPA, EBSA, IMMA). For a
// dataset the summary does not cover, the same fact is read from GET /regions
// (matched === 0 means no data), the route the map itself uses. Read only: the
// response shapes of both routes are not changed. If a request fails the badge
// stays grey ("not in the summary"), never red, so "not available" is only shown
// after a zero was actually seen. All text goes in with textContent.
import { API_BASE } from "./config.js";
import { whenRegionsSettled } from "./regions.js";

// Second half of the "Data sources" card in the Data tab (30 Nov): the card's heading is
// sourcesPanel.js's "Data sources", so this list is titled by what it shows.
const TITLE = "What is loaded now";
const UNAVAILABLE = "Data sources not available.";
const NOTE =
  "Counts are the records loaded by the last data build, from /stats/summary. A dataset marked 'not in the summary' may or may not be loaded.";

// Ids and names follow docs/contracts.md section 2. `planned` is the planned
// release date from the weekly release plan in that file (text only).
const SOURCES = [
  { id: "WDPA", name: "WDPA: protected areas and OECMs", counts: [["wdpa_polygons", "polygons"], ["wdpa_points", "points"]] },
  { id: "MPATLAS", name: "MPAtlas: protection levels", counts: [] },
  { id: "EBSA", name: "EBSA: ecologically or biologically significant areas", counts: [["ebsa", "regions"]], showBreakdown: false },
  { id: "IMMA", name: "IMMA: important marine mammal areas", counts: [["imma", "regions"]], showBreakdown: false },
  { id: "KBA", name: "KBA: key biodiversity areas", counts: [], planned: "21 Nov 2026" },
  { id: "ISRA", name: "ISRA: important shark and ray areas", counts: [], planned: "28 Nov 2026" },
  // GFW: fishing effort fetched with the user's API token (scripts/build_pressure.py, 30 Nov).
  { id: "GFW", name: "GFW: Global Fishing Watch (pressure)", counts: [], planned: "5 Dec 2026" },
];

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function isCount(value) {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

// Values from the summary for one source, or null when any is missing or odd.
function summaryValues(source, summarySources) {
  if (!source.counts.length || !summarySources) return null;
  const values = [];
  for (const [key] of source.counts) {
    const value = summarySources[key];
    if (!isCount(value)) return null;
    values.push(value);
  }
  return values;
}

function regionsText(count) {
  return `${count.toLocaleString("en")} ${count === 1 ? "region" : "regions"}`;
}

// Sets the badge: "loaded" (green, N regions), "missing" (red, not available) or
// anything else (grey, not in the summary).
function setBadge(badge, kind, count) {
  if (kind === "loaded") {
    badge.className = "source-badge";
    badge.textContent = regionsText(count);
  } else if (kind === "missing") {
    badge.className = "source-badge source-badge-missing";
    badge.textContent = "not available";
  } else {
    badge.className = "source-badge source-badge-none";
    badge.textContent = "not in the summary";
  }
}

function sourceRow(source, summarySources) {
  const values = summaryValues(source, summarySources);
  const li = el("li", "source-row");
  li.dataset.sourceId = source.id;
  const head = el("div", "source-head");
  const badge = el("span");
  if (values) {
    // Several counts (WDPA polygons and points) are one record total.
    setBadge(badge, values.some((v) => v > 0) ? "loaded" : "missing", values.reduce((a, b) => a + b, 0));
  } else {
    setBadge(badge, "unknown", 0);
  }
  head.append(el("span", "source-name", source.name), badge);
  li.appendChild(head);
  let detail = null;
  if (values && source.showBreakdown !== false) {
    detail = source.counts.map(([, unit], i) => `${values[i].toLocaleString("en")} ${unit}`).join(", ");
  } else if (!values && source.planned) {
    detail = `Planned release: ${source.planned}`;
  }
  if (detail) li.appendChild(el("span", "source-detail", detail));
  return { li, badge, hasCount: values !== null };
}

// For rows the summary does not cover: ask /regions how many records the dataset
// has in the newest snapshot. Zero turns the badge red; more than zero turns it
// green. Any failure leaves the badge grey.
async function checkWithRegions(rows) {
  const pending = rows.filter((row) => !row.hasCount);
  if (!pending.length) return;
  try {
    const releases = await fetch(`${API_BASE}/releases`);
    if (!releases.ok) return;
    const week = (await releases.json()).latest;
    if (!Number.isInteger(week) || week < 1 || week > 6) return;
    await Promise.all(
      pending.map(async ({ id, badge }) => {
        try {
          if (id === "MPATLAS") {
            // MPAtlas is not in the snapshots; its map layer (GET /layers/mpatlas, 26 Nov) holds the zones.
            const layer = await fetch(`${API_BASE}/layers/mpatlas`);
            if (!layer.ok) return;
            const features = (await layer.json()).features;
            if (Array.isArray(features)) setBadge(badge, features.length === 0 ? "missing" : "loaded", features.length);
            return;
          }
          if (id === "ISRA") {
            // ISRA is not in the snapshots; its map layer (GET /layers/isra, 7 Dec) holds the areas.
            const layer = await fetch(`${API_BASE}/layers/isra`);
            if (layer.status === 503) {
              setBadge(badge, "missing", 0);
              return;
            }
            if (!layer.ok) return;
            const features = (await layer.json()).features;
            if (Array.isArray(features)) setBadge(badge, features.length === 0 ? "missing" : "loaded", features.length);
            return;
          }
          if (id === "GFW") {
            // Fishing effort is a grid, not regions (GET /layers/fishing, 30 Nov; 503 = not built).
            const layer = await fetch(`${API_BASE}/layers/fishing?zoom=2`);
            if (layer.status === 503) {
              setBadge(badge, "missing", 0);
              return;
            }
            if (!layer.ok) return;
            const body = await layer.json();
            if (!isCount(body.total)) return;
            setBadge(badge, body.total === 0 ? "missing" : "loaded", body.total);
            if (body.total > 0) {
              badge.textContent = `${body.total.toLocaleString("en")} pressured cells`;
              const row = badge.closest(".source-row");
              const detail = row && row.querySelector(".source-detail");
              if (detail) detail.textContent = `AIS apparent fishing effort, ${body.year}, 1 degree cells above the median`;
            }
            return;
          }
          const response = await fetch(
            `${API_BASE}/regions?week=${week}&datasets=${encodeURIComponent(id)}&limit=1`,
          );
          if (!response.ok) return;
          const matched = (await response.json()).matched;
          if (!isCount(matched)) return;
          setBadge(badge, matched === 0 ? "missing" : "loaded", matched);
        } catch (error) {
          // Leave this badge grey.
        }
      }),
    );
  } catch (error) {
    // Leave every grey badge as it is.
  }
}

function render(mount, summary) {
  const summarySources = summary && typeof summary.sources === "object" ? summary.sources : null;
  const list = el("ul", "source-list");
  const rows = [];
  for (const source of SOURCES) {
    const row = sourceRow(source, summarySources);
    list.appendChild(row.li);
    rows.push({ id: source.id, badge: row.badge, hasCount: row.hasCount });
  }
  mount.replaceChildren(el("h2", "", TITLE), list, el("p", "hint", NOTE));
  return rows;
}

function renderUnavailable(mount) {
  mount.replaceChildren(el("h2", "", TITLE), el("p", "hint", UNAVAILABLE));
}

export async function initDataSources() {
  const mount = document.getElementById("data-sources");
  if (!mount) return;
  try {
    const response = await fetch(`${API_BASE}/stats/summary`);
    if (!response.ok) {
      renderUnavailable(mount);
      return;
    }
    const summary = await response.json();
    if (!summary || typeof summary !== "object") {
      renderUnavailable(mount);
      return;
    }
    const rows = render(mount, summary);
    // Wait until the map's first refresh has finished (even if it drew nothing), so
    // these extra requests do not compete with it.
    whenRegionsSettled().then(() => checkWithRegions(rows));
  } catch (error) {
    renderUnavailable(mount);
  }
}
