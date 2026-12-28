// Data sources panel (#sources-panel). Fetches GET /sources once and renders the
// catalogue into #sources-panel-body: build line, "Available now", "Not
// available yet", "Other data used" and a count note. Reads no shared state.
// Everything from the API goes in through textContent or text nodes; links are
// built as DOM nodes for http(s):// text only. Wording follows design.md
// "States and copy".
import { API_BASE } from "./config.js";
import { CITATIONS_BY_ID, EEZ_CITATION, EEZ_LICENCE } from "./citations.js";

const MSG_LOADING = "Loading data sources...";
const MSG_EMPTY = "No data sources are loaded yet";
const MSG_503 = "Data source information is not available yet";
const MSG_FAILED = "Data source information could not be loaded";
const COUNT_NOTE = "Counts are regions in the latest build. The map may draw fewer when many regions match.";
const NO_WEEK_NOTE = "Used for statistics, not drawn on the map.";
const LICENCE_MISSING = "Licence not recorded";
const EEZ_LABEL = "Exclusive Economic Zone boundaries";
const SEP = " \u00b7 ";

// Same text as CATEGORIES in filtersPanel.js; keep the two equal.
const CATEGORY_LABELS = {
  protected_area: "Already protected",
  important_area: "Should be protected",
  pressure: "Pressure",
};
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const NOT_AVAILABLE_TEXT = {
  announced: "Announced",
  awaiting: "Release date reached, data not loaded yet",
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Text nodes and <a> for http:// and https:// runs. Trailing . , ) stay outside.
export function linkify(text) {
  const nodes = [];
  const source = String(text);
  const re = /https?:\/\/\S+/g;
  let last = 0;
  let match;
  while ((match = re.exec(source)) !== null) {
    let url = match[0];
    while (url.length && ".,)".includes(url[url.length - 1])) url = url.slice(0, -1);
    if (!/^https?:\/\/./.test(url)) continue;
    if (match.index > last) nodes.push(document.createTextNode(source.slice(last, match.index)));
    const a = document.createElement("a");
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = url;
    nodes.push(a);
    last = match.index + url.length;
    re.lastIndex = last;
  }
  if (last < source.length) nodes.push(document.createTextNode(source.slice(last)));
  return nodes;
}

// "2025-01-31 12:30 UTC"; the raw text if it is not a date (as statsPanel.js).
function buildLine(builtAt) {
  const d = new Date(builtAt);
  const when = Number.isNaN(d.getTime())
    ? String(builtAt)
    : `${d.toISOString().slice(0, 16).replace("T", " ")} UTC`;
  return `Data last built ${when}.`;
}

// "2026-11-21" -> "21 Nov 2026" from a fixed month table; null if not that shape.
function formatDate(text) {
  const m = typeof text === "string" ? /^(\d{4})-(\d{2})-(\d{2})/.exec(text) : null;
  if (!m) return null;
  const month = MONTHS[Number(m[2]) - 1];
  if (!month) return null;
  return `${Number(m[3])} ${month} ${m[1]}`;
}

function formatCount(n) {
  return Number.isFinite(n) ? n.toLocaleString("en-US") : null;
}

function isText(value) {
  return typeof value === "string" && value !== "";
}

function metaLine(entry) {
  const parts = [String(entry.id)];
  const available = entry.state === "available";
  if (Number.isInteger(entry.release_week)) {
    parts.push(`Week ${entry.release_week}`);
  } else if (available) {
    parts.push("Supplementary, no release week");
  }
  if (available) {
    const count = formatCount(entry.record_count);
    if (count !== null) parts.push(`${count} regions`);
    const category = CATEGORY_LABELS[entry.region_type];
    if (category) parts.push(category);
  } else {
    const date = formatDate(entry.release_date);
    if (date) parts.push(`Release date ${date}`);
    parts.push(NOT_AVAILABLE_TEXT[entry.state]);
  }
  return parts.join(SEP);
}

function citationLine(citation) {
  const p = el("p");
  p.append("Cite as: ", ...linkify(citation));
  return p;
}

function availableItem(entry) {
  const li = el("li", "sources-item");
  li.appendChild(el("p", "sources-label", String(entry.label ?? entry.id)));
  li.appendChild(el("p", "", metaLine(entry)));
  li.appendChild(el("p", "", isText(entry.licence) ? `Licence: ${entry.licence}` : LICENCE_MISSING));
  const citation = CITATIONS_BY_ID[entry.id] ?? entry.citation;
  if (isText(citation)) li.appendChild(citationLine(citation));
  if (!Number.isInteger(entry.release_week)) {
    li.appendChild(el("p", "sources-secondary", NO_WEEK_NOTE));
  }
  return li;
}

function notAvailableItem(entry) {
  const li = el("li", "sources-item");
  li.appendChild(el("p", "sources-label", String(entry.label ?? entry.id)));
  li.appendChild(el("p", "", metaLine(entry)));
  return li;
}

function eezItem() {
  const li = el("li", "sources-item");
  li.appendChild(el("p", "sources-label", EEZ_LABEL));
  li.appendChild(el("p", "", `Licence: ${EEZ_LICENCE}`));
  li.appendChild(citationLine(EEZ_CITATION));
  return li;
}

function group(title, items) {
  const wrap = document.createDocumentFragment();
  wrap.appendChild(el("h3", "sources-group-heading", title));
  const ul = el("ul", "sources-list");
  ul.append(...items);
  wrap.appendChild(ul);
  return wrap;
}

// The status element is created and attached first, then its text is set, so
// assistive technology announces the change.
function showMessage(body, text) {
  const p = el("p");
  p.setAttribute("role", "status");
  body.replaceChildren(p);
  p.textContent = text;
}

function isCatalogue(data) {
  return !!data && typeof data === "object" && Array.isArray(data.sources);
}

function renderCatalogue(body, data) {
  const entries = data.sources.filter((s) => s && typeof s === "object");
  const available = entries.filter((s) => s.state === "available");
  const pending = entries.filter((s) => s.state === "announced" || s.state === "awaiting");
  const parts = [];

  if (typeof data.built_at === "string") parts.push(el("p", "", buildLine(data.built_at)));
  if (available.length) {
    parts.push(group("Available now", available.map(availableItem)));
  } else {
    const p = el("p");
    p.setAttribute("role", "status");
    parts.push(p);
  }
  if (pending.length) parts.push(group("Not available yet", pending.map(notAvailableItem)));
  parts.push(group("Other data used", [eezItem()]));
  if (available.length) parts.push(el("p", "sources-secondary", COUNT_NOTE));

  body.replaceChildren(...parts);
  if (!available.length) body.querySelector("[role='status']").textContent = MSG_EMPTY;
}

export async function initSourcesPanel() {
  const panel = document.getElementById("sources-panel");
  if (!panel) return;
  const body = document.getElementById("sources-panel-body") || panel;
  try {
    showMessage(body, MSG_LOADING);
    let res;
    try {
      res = await fetch(`${API_BASE}/sources`);
    } catch {
      showMessage(body, MSG_FAILED);
      return;
    }
    if (res.status === 503) {
      showMessage(body, MSG_503);
      return;
    }
    if (!res.ok) {
      showMessage(body, MSG_FAILED);
      return;
    }
    let data = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    if (!isCatalogue(data)) {
      showMessage(body, MSG_FAILED);
      return;
    }
    renderCatalogue(body, data);
  } catch {
    try {
      showMessage(body, MSG_FAILED);
    } catch {
      // Never throw into app.js.
    }
  }
}
