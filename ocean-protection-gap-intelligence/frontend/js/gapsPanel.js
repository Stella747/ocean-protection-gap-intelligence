// "Opportunities and gaps" panel: the Show gaps toggle and the important-area
// type checkboxes. Writes only through setFilters (gapsMode, gapTypes) and
// follows the state through subscribe, so changes made elsewhere (for example
// the setGapMode command) show here. The layer itself is drawn by gaps.js.
import { API_BASE } from "./config.js";
import { getFilters, setFilters, subscribe } from "./state.js";

// Used when GET /stats/definitions fails (design: Error Handling).
const FALLBACK_TYPES = ["EBSA", "IMMA", "KBA", "ISRA"];
const MSG_NOT_BUILT = "Gap data has not been built yet.";
const MSG_UNREACHABLE = "Could not reach the server.";
// Spec insights, Requirement 5: shown at once while gaps mode is on, with the
// standing banner's "indicative" and "not a recommendation" message.
const REVEAL_NOTE =
  "A gap means no protection was found in the source data. It is indicative, not a recommendation to protect the area.";

let toggle = null;
let revealNote = null;
let noteShown = false; // the note text is set only on off-to-on, so it is announced once
let fieldset = null;
let statusEl = null;
let types = []; // ids listed as checkboxes, in list order
let availability = "unknown"; // "unknown" | "ok" | "not_built" | "unreachable"
let probeSummary = null; // /gaps summary over every type, from the init probe
let lastSummary = null; // summary of the latest /gaps result from gaps.js

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Type ids from GET /stats/definitions important.datasets, or the fallback.
async function loadTypes() {
  try {
    const res = await fetch(`${API_BASE}/stats/definitions`);
    if (!res.ok) return FALLBACK_TYPES.slice();
    const data = await res.json();
    const list = data && data.important && data.important.datasets;
    if (!Array.isArray(list)) return FALLBACK_TYPES.slice();
    const ids = list.filter((id) => typeof id === "string" && id.trim() !== "").map((id) => id.trim().toUpperCase());
    return ids.length ? ids : FALLBACK_TYPES.slice();
  } catch (err) {
    return FALLBACK_TYPES.slice();
  }
}

function buildTypeGroup() {
  const group = document.createElement("fieldset");
  group.className = "filter-group";
  const legend = document.createElement("legend");
  legend.textContent = "Important-area types";
  group.appendChild(legend);
  for (const id of types) {
    const row = el("div", "filter-option");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.id = `gap-type-${id}`;
    input.name = "gap-type";
    input.value = id;
    const label = document.createElement("label");
    label.htmlFor = input.id;
    label.textContent = id;
    row.append(input, label);
    group.appendChild(row);
  }
  // Values are read in list order, so the state does not depend on click order.
  group.addEventListener("change", () => {
    const checked = Array.from(group.querySelectorAll("input"))
      .filter((input) => input.checked)
      .map((input) => input.value);
    setFilters({ gapTypes: checked });
  });
  return group;
}

// Types with no gap data: listed types (or the checked ones) that are absent
// from the latest /gaps summary and from the all-types probe summary. The
// probe check keeps a country filter that merely narrows the result from
// being reported as "no data loaded".
function missingTypes(filters) {
  if (!lastSummary) return [];
  const wanted = filters.gapTypes.length ? filters.gapTypes : types;
  return wanted.filter((id) => !(id in lastSummary) && !(probeSummary && id in probeSummary));
}

// Ticks and enables the controls to match the state; never fires change.
function renderRevealNote(filters) {
  if (!revealNote || filters.gapsMode === noteShown) return;
  noteShown = filters.gapsMode;
  // Never `hidden`: a live region that is unhidden and filled in one step is
  // often not announced. Empty takes no space (styles.css .reveal-note:empty).
  revealNote.textContent = noteShown ? REVEAL_NOTE : "";
}

function render(filters) {
  if (!toggle) return;
  renderRevealNote(filters);
  const notBuilt = availability === "not_built";
  toggle.checked = filters.gapsMode;
  toggle.disabled = notBuilt;
  if (fieldset) {
    for (const input of fieldset.querySelectorAll("input")) {
      input.checked = filters.gapTypes.includes(input.value);
      input.disabled = !filters.gapsMode || notBuilt;
    }
  }
  let text = "";
  if (notBuilt) text = MSG_NOT_BUILT;
  else if (availability === "unreachable") text = MSG_UNREACHABLE;
  else if (filters.gapsMode) {
    const missing = missingTypes(filters);
    if (missing.length) text = `No data loaded for ${missing.join(", ")}`;
  }
  statusEl.textContent = text;
}

// Result of the latest /gaps request made by gaps.js.
function onGapsResult(event) {
  const detail = event.detail || {};
  if (detail.status === "not_built") availability = "not_built";
  else if (detail.status === "unreachable") availability = "unreachable";
  else if (detail.status === "ok" || detail.status === "empty") {
    availability = "ok";
    lastSummary = detail.summary && typeof detail.summary === "object" ? detail.summary : {};
  }
  render(getFilters());
}

// One request at start-up: is gap data built, and which types have data?
async function probe() {
  try {
    const res = await fetch(`${API_BASE}/gaps?limit=1`);
    if (res.status === 503) availability = "not_built";
    else if (!res.ok) availability = "ok"; // other errors: leave the toggle usable
    else {
      availability = "ok";
      const data = await res.json();
      if (data && data.summary && typeof data.summary === "object") {
        probeSummary = data.summary;
        if (!lastSummary) lastSummary = data.summary;
      }
    }
  } catch (err) {
    availability = "unreachable";
  }
  render(getFilters());
}

export async function initGapsPanel() {
  const mount = document.getElementById("gaps-panel");
  if (!mount) return;
  const heading = el("h2", "", "Opportunities and gaps");
  const hint = el("p", "hint", "Shows the parts of important areas that no protected area covers.");

  const row = el("div", "filter-option gaps-toggle");
  toggle = document.createElement("input");
  toggle.type = "checkbox";
  toggle.id = "gaps-toggle";
  toggle.name = "gaps-toggle";
  const toggleLabel = document.createElement("label");
  toggleLabel.htmlFor = toggle.id;
  toggleLabel.textContent = "Show gaps";
  row.append(toggle, toggleLabel);
  toggle.addEventListener("change", () => setFilters({ gapsMode: toggle.checked }));

  // In the DOM (empty, hidden) before any text is set, so the change is announced.
  revealNote = el("p", "reveal-note");
  revealNote.id = "gaps-reveal-note";
  revealNote.setAttribute("role", "status");
  revealNote.setAttribute("aria-live", "polite");

  const typeHint = el("p", "hint", "Nothing checked means all types.");
  statusEl = el("p", "gaps-panel-status");
  statusEl.id = "gaps-panel-status";
  statusEl.setAttribute("role", "status");
  statusEl.setAttribute("aria-live", "polite");

  mount.replaceChildren(heading, hint, row, revealNote, typeHint, statusEl);
  window.addEventListener("gapsresult", onGapsResult);
  subscribe(render);
  render(getFilters());
  probe();

  types = await loadTypes();
  fieldset = buildTypeGroup();
  mount.insertBefore(fieldset, statusEl);
  render(getFilters());
}
