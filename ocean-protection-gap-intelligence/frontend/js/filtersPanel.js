// Dataset and category filters. Writes only through setFilters; follows the
// state with subscribe so changes made elsewhere (chat, commands) show here.
import { getFilters, setFilters, subscribe, WDPA_LAYERS } from "./state.js";
import { API_BASE } from "./config.js";
import { map } from "./map.js";
import { DATASET_STYLES } from "./layerStyles.js";
import { COUNTRY_STYLE, EEZ_STYLE } from "./boundaries.js";
import { whenRegionsSettled } from "./regions.js";
import { continentsShown, GROUP_COLORS, setContinentsShown } from "./continentalRegions.js";
import { buildFilterUpload } from "./upload.js";
import { listCountries, loadCountries } from "./countries.js";

// Static list of dataset ids (docs/contracts.md section 2, design OPEN C).
// WDPA is two rows, MPA and OECM (both drawn by wdpaFull.js from the same layer file).
const DATASETS = [
  { id: "MPA", label: "MPA: marine protected areas (WDPA)" },
  { id: "OECM", label: "OECM: other effective area-based conservation measures (WD-OECM)" },
  { id: "EBSA", label: "EBSA: ecologically or biologically significant areas" },
  { id: "IMMA", label: "IMMA: important marine mammal areas" },
  { id: "KBA", label: "KBA: key biodiversity areas" },
  { id: "ISRA", label: "ISRA: important shark and ray areas" },
  { id: "GFW", label: "GFW: Global Fishing Watch" },
  { id: "MPATLAS", label: "MPATLAS: MPAtlas zones" },
  // Your own GeoJSON (upload card below). upload.js draws it and applies these filters to it (30 Nov).
  { id: "UPLOADED", label: "UPLOADED: your uploaded data", color: "#8e44ad" },
];

// Labels shown to the user; the state stores the region_type value.
const CATEGORIES = [
  { id: "protected_area", label: "Already protected" },
  { id: "important_area", label: "Should be protected" },
  { id: "pressure", label: "Pressure" },
];

// Builds one fieldset with a legend and one labelled checkbox per item.
// A small colour square for a row. Decorative only: the label says what it is.
function buildSwatch(color) {
  const swatch = document.createElement("span");
  swatch.className = "filter-swatch";
  swatch.setAttribute("aria-hidden", "true");
  swatch.style.backgroundColor = color;
  return swatch;
}
function buildGroup(legend, items, prefix, stateKey) {
  const fieldset = document.createElement("fieldset");
  fieldset.className = "filter-group";
  const title = document.createElement("legend");
  title.textContent = legend;
  fieldset.appendChild(title);
  for (const item of items) {
    const row = document.createElement("div");
    row.className = "filter-option";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.id = `${prefix}-${item.id}`;
    input.name = prefix;
    input.value = item.id;
    const label = document.createElement("label");
    label.htmlFor = input.id;
    label.textContent = item.label;
    // Empty until markEmptyDatasets finds the dataset has no data.
    const status = document.createElement("span");
    status.className = "filter-status";
    row.append(input);
    if (item.color) row.append(buildSwatch(item.color));
    row.append(label, status);
    fieldset.appendChild(row);
  }
  // One listener per group; values are read in list order, so the state
  // does not depend on click order.
  fieldset.addEventListener("change", () => {
    const checked = Array.from(fieldset.querySelectorAll("input"))
      .filter((input) => input.checked)
      .map((input) => input.value);
    setFilters({ [stateKey]: checked });
  });
  return fieldset;
}

// Ticks the boxes of one group to match the state. Setting .checked in code
// does not fire change events, so this cannot loop back into setFilters.
function syncGroup(fieldset, values) {
  for (const input of fieldset.querySelectorAll("input")) {
    input.checked = values.includes(input.value);
  }
}

// Reference outlines (not filters): show or hide the country and EEZ layers
// that boundaries.js draws. They are hidden by switching their map pane off, so
// the layers and their country index stay as they are. Does not touch the state.
const REFERENCE_LAYERS = [
  { id: "countries", pane: "countriesPane", label: "Country borders", color: COUNTRY_STYLE.color },
  { id: "eez", pane: "eezPane", label: "Exclusive Economic Zones", color: EEZ_STYLE.color },
];
function buildReferenceLayers() {
  const fieldset = document.createElement("fieldset");
  fieldset.className = "filter-group";
  const title = document.createElement("legend");
  title.textContent = "Map outlines";
  fieldset.appendChild(title);
  for (const layer of REFERENCE_LAYERS) {
    const row = document.createElement("div");
    row.className = "filter-option";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.id = `outline-${layer.id}`;
    input.checked = true;
    const label = document.createElement("label");
    label.htmlFor = input.id;
    label.textContent = layer.label;
    input.addEventListener("change", () => {
      const pane = map.getPane(layer.pane);
      if (pane) pane.style.display = input.checked ? "" : "none";
      // legend.js lists the outlines that are shown: window "outlinestoggled", detail {id, on}.
      window.dispatchEvent(new CustomEvent("outlinestoggled", { detail: { id: layer.id, on: input.checked } }));
    });
    row.append(input, buildSwatch(layer.color), label);
    fieldset.appendChild(row);
  }
  // Continental regions (continentalRegions.js): off at start, loaded the first time.
  const row = document.createElement("div");
  row.className = "filter-option";
  const input = document.createElement("input");
  input.type = "checkbox";
  input.id = "outline-continents";
  input.checked = continentsShown();
  const label = document.createElement("label");
  label.htmlFor = input.id;
  label.textContent = "Continental regions (UN M49: Africa, Latin America, Asia, ...)";
  const status = document.createElement("span");
  status.className = "filter-status";
  status.setAttribute("role", "status");
  input.addEventListener("change", () => setContinentsShown(input.checked));
  window.addEventListener("continentstoggled", (event) => {
    const d = event.detail || {};
    input.checked = !!d.on;
    status.textContent = d.error || "";
  });
  row.append(input, buildSwatch(GROUP_COLORS.latin_america), label, status);
  fieldset.appendChild(row);
  return fieldset;
}
// Marks a dataset row "no data yet": grey text, and the box cannot be ticked
// (unless it is already ticked, for example by a chat command).
function markEmpty(fieldset, id) {
  const input = fieldset.querySelector(`input[value="${id}"]`);
  if (!input) return;
  const row = input.closest(".filter-option");
  row.classList.add("is-empty");
  row.querySelector(".filter-status").textContent = "no data yet";
  input.disabled = !input.checked;
}
// Asks the same route the map uses (GET /regions) how many records each dataset
// has in the newest snapshot. matched === 0 means no data yet. If anything fails
// (no snapshot, network, odd answer) nothing is marked, so we never claim "no
// data yet" without having seen a zero.
async function markEmptyDatasets(fieldset) {
  try {
    const releases = await fetch(`${API_BASE}/releases`);
    if (!releases.ok) return;
    const week = (await releases.json()).latest;
    if (!Number.isInteger(week) || week < 1 || week > 6) return;
    await Promise.all(
      // MPA, OECM, MPATLAS, ISRA, GFW and UPLOADED are not /regions datasets; wdpaFull.js, mpatlasLayer.js, israLayer.js,
      // fishingLayer.js and upload.js report their own state.
      DATASETS.filter(({ id }) => !WDPA_LAYERS.includes(id) && !["MPATLAS", "ISRA", "GFW", "UPLOADED"].includes(id)).map(async ({ id }) => {
        try {
          const response = await fetch(
            `${API_BASE}/regions?week=${week}&datasets=${encodeURIComponent(id)}&limit=1`,
          );
          if (!response.ok) return;
          const body = await response.json();
          if (body && body.matched === 0) markEmpty(fieldset, id);
        } catch (err) {
          // Leave this row unmarked.
        }
      }),
    );
  } catch (err) {
    // Leave every row unmarked.
  }
}
const NAME_DEBOUNCE_MS = 300; // Requirement 9.3

// Name search: label, search input and a clear button. Typing is written to
// the state after a pause; clear and Escape write at once. Returns the block
// and a sync function that shows the state value in the input.
// Datasets the "Try: reef" example makes sure are ticked (they have regions named "... Reef ...").
const TRY_DATASETS = ["MPA", "OECM", "EBSA", "IMMA", "KBA"];

// The country whose name is exactly `text` (case-insensitive), or null (also before the list loads).
function countryNamed(text) {
  const q = String(text || "").trim().toLowerCase();
  if (q.length < 3) return null;
  return listCountries().find((c) => c.name.toLowerCase() === q) || null;
}

function buildNameSearch() {
  const block = document.createElement("div");
  block.className = "filter-name";
  const label = document.createElement("label");
  label.htmlFor = "filter-name";
  label.textContent = "Search region name";
  const row = document.createElement("div");
  row.className = "filter-name-row";
  const input = document.createElement("input");
  input.type = "search";
  input.id = "filter-name";
  input.name = "filter-name";
  input.autocomplete = "off";
  input.placeholder = "e.g. reef";
  const clear = document.createElement("button");
  clear.type = "button";
  clear.className = "filter-name-clear";
  clear.textContent = "Clear";
  clear.setAttribute("aria-label", "Clear name search");
  row.append(input, clear);
  // One-click example (3 Dec evaluation: the field was seen but never tried in any trial).
  const tryRow = document.createElement("p");
  tryRow.className = "hint filter-name-try";
  const tryBtn = document.createElement("button");
  tryBtn.type = "button";
  tryBtn.className = "link-button";
  tryBtn.id = "filter-name-try";
  tryBtn.textContent = "Try: reef";
  tryBtn.setAttribute("aria-label", "Try a name search: reef");
  tryRow.append(tryBtn, " shows only regions whose name contains \"reef\".");
  // The result of the name search, right under the field (regions.js fills it; user check 5 Dec:
  // the main count line sits in the "By dataset" card further down and was not seen).
  const result = document.createElement("p");
  result.className = "hint filter-name-count";
  result.id = "filter-name-count";
  result.setAttribute("role", "status");
  result.setAttribute("aria-live", "polite");
  // Said when a country name typed here is used as the country filter instead (see applyName).
  const note = document.createElement("p");
  note.className = "hint filter-name-note";
  note.id = "filter-name-note";
  note.setAttribute("role", "status");
  note.setAttribute("aria-live", "polite");
  block.append(label, row, tryRow, result, note);

  let timer = null;
  const cancelPending = () => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  };
  // The clear button is enabled only while the field has text.
  const updateClear = () => {
    clear.disabled = input.value === "";
  };
  const clearNow = () => {
    cancelPending();
    input.value = "";
    updateClear();
    note.textContent = "";
    setFilters({ nameQuery: "" });
  };
  loadCountries(); // cached (countrySearch.js asks too); countryNamed needs the list

  // A country name typed here ("France", "Australia") selects that country instead: region names
  // rarely contain a country name, and the country filter shows its figures (5 Dec evaluation:
  // filter-by-country and filter-by-name were tested in this field and found "No regions match").
  const applyName = (text) => {
    const value = text.trim();
    const country = countryNamed(value);
    if (country) {
      input.value = "";
      updateClear();
      setFilters({ nameQuery: "", country: country.iso3 });
      note.textContent = `"${country.name}" is a country, so it is used as the country filter: ${country.name} is selected and its figures are shown on the map. Search region names with words such as "reef" or "sea".`;
      return;
    }
    note.textContent = "";
    setFilters({ nameQuery: value });
  };

  input.addEventListener("input", () => {
    updateClear();
    cancelPending();
    timer = setTimeout(() => {
      timer = null;
      applyName(input.value);
    }, NAME_DEBOUNCE_MS);
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && input.value !== "") {
      event.preventDefault(); // also stops the browser's own search reset
      clearNow();
    }
  });
  clear.addEventListener("click", () => {
    clearNow();
    input.focus(); // the disabled button would otherwise drop focus
  });
  tryBtn.addEventListener("click", () => {
    cancelPending();
    input.value = "reef";
    updateClear();
    note.textContent = "";
    // The example must find something, whatever earlier steps left on (5 Dec evaluation: a chat zoom
    // had left the datasets at MPA only, so "reef" found no regions): no country, category or
    // overlap view, and the important-area datasets ticked.
    const datasets = getFilters().datasets;
    const withImportant = datasets.length ? Array.from(new Set([...datasets, ...TRY_DATASETS])) : datasets;
    setFilters({ nameQuery: "reef", country: null, countries: [], categories: [], overlap: "off", datasets: withImportant });
  });

  // Follows the state. Leaves the text alone when its trimmed value already
  // equals the state, so typing (even with spaces) is not overwritten.
  const sync = (value) => {
    if (input.value.trim() !== value) {
      cancelPending();
      input.value = value;
    }
    updateClear();
  };
  updateClear();
  return { block, sync };
}

export function initFiltersPanel() {
  const mount = document.getElementById("filters-panel");
  if (!mount) return;
  const heading = document.createElement("h2");
  heading.textContent = "Filters";
  const hint = document.createElement("p");
  hint.className = "hint";
  hint.textContent = "Nothing checked means all.";
  const datasetItems = DATASETS.map((item) => ({
    ...item,
    color: DATASET_STYLES[item.id] ? DATASET_STYLES[item.id].color : item.color || null,
  }));
  const datasets = buildGroup("Datasets", datasetItems, "filter-dataset", "datasets");
  const categories = buildGroup("Categories", CATEGORIES, "filter-category", "categories");
  const name = buildNameSearch();
  // The upload control sits right under the Datasets group (its last row is UPLOADED), outside the
  // fieldset so the group's change listener only ever sees its checkboxes.
  mount.replaceChildren(heading, hint, name.block, buildReferenceLayers(), datasets, buildFilterUpload(), categories);
  // Wait until the map's first refresh has finished (even if it drew nothing), so
  // these extra requests do not compete with it.
  whenRegionsSettled().then(() => markEmptyDatasets(datasets));

  const render = (filters) => {
    name.sync(filters.nameQuery);
    syncGroup(datasets, filters.datasets);
    syncGroup(categories, filters.categories);
  };
  render(getFilters());
  subscribe(render);
}
