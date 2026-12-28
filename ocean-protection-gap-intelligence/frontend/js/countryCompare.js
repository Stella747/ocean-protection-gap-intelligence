// "Compare countries" card (#compare-panel): several countries selected at once and their figures
// together (week 2 to 4 optional "select several regions at once"; decision B option a, 26 Nov).
//
// The selection is `countries` in the filter state (state.js): ctrl-click or cmd-click countries on
// the map (boundaries.js), or add them here with the keyboard. With two or more countries the card
// asks GET /api/report?format=json&gaps=false (the report the Reports panel downloads) and shows its
// `totals`: sums of the countries' areas and shares of those sums, never averages, plus one row
// per country. Countries left out of a total for missing figures are named. The banner and, when
// the figures use IMMA, the IMMA note come from the report's notices. Reads and writes the state
// only through state.js; all text goes in with textContent.
import { API_BASE } from "./config.js";
import { listCountries, loadCountries, resolveCountry, searchCountries } from "./countries.js";
import { getFilters, setSelection, subscribe, MAX_SELECTED } from "./state.js";
import { km2, pct } from "./reportView.js";

const TIMEOUT_MS = 30000;
const HINT = "Ctrl-click (Cmd-click on a Mac) countries on the map, or add them here, to see their figures together.";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function compareUrl(codes) {
  return `${API_BASE}/api/report?countries=${codes.map(encodeURIComponent).join(",")}&format=json&gaps=false`;
}

// The current selection as a list: `countries`, or the single `country`, or nothing.
export function selectionOf(filters) {
  if (filters.countries && filters.countries.length) return filters.countries.slice();
  return filters.country ? [filters.country] : [];
}

function dlRow(list, term, value) {
  list.append(el("dt", "", term), el("dd", "", value));
}

function nameOf(iso3) {
  const record = resolveCountry(iso3);
  return record ? record.name : iso3;
}

// The combined figures of a report: totals, a row per country, notes. Exported for tests.
export function buildComparison(report) {
  const frag = document.createDocumentFragment();
  const totals = report.totals || {};
  const list = el("dl", "stat-rows");
  dlRow(list, "Countries", String(totals.countries ?? (report.countries || []).length));
  dlRow(list, "Protected", pct(totals.pct_protected));
  dlRow(list, "Highly or fully protected", pct(totals.pct_highly_protected));
  dlRow(list, "Important areas protected", pct(totals.pct_important_protected));
  dlRow(list, "Unprotected important area", km2(totals.unprotected_important_km2));
  dlRow(list, "Total EEZ area", km2(totals.eez_km2));
  frag.append(el("h3", "", "Together"), list);

  const table = el("table", "compare-table");
  table.append(el("caption", "", "Each country"));
  const head = el("tr");
  for (const text of ["Country", "Protected", "Highly or fully", "Important areas protected"]) {
    const th = el("th", "", text);
    th.scope = "col";
    head.append(th);
  }
  table.append(el("thead"), el("tbody"));
  table.tHead.append(head);
  for (const c of report.countries || []) {
    const tr = el("tr");
    const th = el("th", "", `${c.name} (${c.iso3})`);
    th.scope = "row";
    tr.append(th, el("td", "", pct(c.pct_protected)), el("td", "", pct(c.pct_highly_protected)),
      el("td", "", pct(c.pct_important_protected)));
    table.tBodies[0].append(tr);
  }
  frag.append(table);

  const notes = [];
  const left = totals.left_out || {};
  const labels = { eez: "the EEZ total", protected: "the protected total", highly_protected: "the highly protected total", important: "the important-area total" };
  for (const [key, label] of Object.entries(labels)) {
    if (Array.isArray(left[key]) && left[key].length) notes.push(`Left out of ${label} (figure missing): ${left[key].join(", ")}.`);
  }
  if (Array.isArray(totals.no_important_area) && totals.no_important_area.length) {
    notes.push(`No important areas recorded in the waters of: ${totals.no_important_area.join(", ")}.`);
  }
  notes.push("Totals add up the countries' areas; percentages are shares of those sums, not averages.");
  const n = report.notices || {};
  if (n.banner) notes.push(n.banner);
  if (n.imma_derived && n.imma_note) notes.push(n.imma_note);
  const week = report.metadata && report.metadata.data_week;
  if (week !== undefined && week !== null) notes.push(`Week ${week} data.`);
  for (const text of notes) frag.append(el("p", "hint", text));
  return frag;
}

export function initCountryCompare() {
  const root = document.getElementById("compare-panel");
  if (!root) return;
  const title = el("h2", "", "Compare countries");
  title.id = "compare-panel-title";
  root.setAttribute("aria-labelledby", title.id);
  const hint = el("p", "hint", HINT);

  const label = el("label", "", "Add a country to compare");
  label.htmlFor = "compare-country-input";
  const row = el("div", "filter-name-row");
  const input = el("input");
  input.type = "text";
  input.id = "compare-country-input";
  input.autocomplete = "off";
  input.placeholder = "e.g. Tonga";
  input.setAttribute("list", "compare-country-list");
  const datalist = el("datalist");
  datalist.id = "compare-country-list";
  const addButton = el("button", "report-btn", "Add");
  addButton.type = "button";
  row.append(input, addButton);

  const chosenLabel = el("p", "report-chosen-label", "Selected countries");
  chosenLabel.id = "compare-chosen-label";
  const list = el("ul", "report-chosen");
  list.setAttribute("aria-labelledby", chosenLabel.id);
  const clear = el("button", "report-btn report-secondary", "Clear selection");
  clear.type = "button";
  const status = el("p", "report-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  const results = el("div", "compare-results");
  root.replaceChildren(title, hint, label, row, datalist, chosenLabel, list, clear, status, results);

  let sequence = 0;
  let shownKey = "";
  const say = (text) => {
    status.textContent = text;
  };

  function renderList(codes) {
    list.replaceChildren(
      ...codes.map((iso3) => {
        const li = el("li", "report-item");
        const name = nameOf(iso3);
        li.appendChild(el("span", "", `${name} (${iso3})`));
        const remove = el("button", "report-remove", "Remove");
        remove.type = "button";
        remove.setAttribute("aria-label", `Remove ${name}`);
        remove.addEventListener("click", () => {
          setSelection(selectionOf(getFilters()).filter((c) => c !== iso3));
          say(`Removed ${name}.`);
          input.focus();
        });
        li.appendChild(remove);
        return li;
      }),
    );
    clear.disabled = codes.length === 0;
    addButton.disabled = codes.length >= MAX_SELECTED;
  }

  async function renderResults(codes) {
    const key = codes.join(",");
    if (key === shownKey) return;
    shownKey = key;
    const token = ++sequence;
    if (codes.length < 2) {
      results.replaceChildren(el("p", "hint", codes.length ? "Add one more country to compare." : "No countries selected."));
      return;
    }
    results.replaceChildren(el("p", "hint", "Loading figures..."));
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
    let message = null;
    let report = null;
    try {
      const response = await fetch(compareUrl(codes), { signal: controller.signal });
      if (response.ok) report = await response.json();
      else message = response.status === 503 ? "Statistics have not been built yet." : "The figures could not be loaded.";
    } catch (err) {
      message = "Could not reach the server.";
    } finally {
      clearTimeout(timer);
    }
    if (token !== sequence) return; // a newer selection took over
    if (!report) {
      const p = el("p", "stat-error", message || "The figures could not be loaded.");
      p.setAttribute("role", "status");
      results.replaceChildren(p);
      return;
    }
    results.replaceChildren(buildComparison(report));
    say(`Figures for ${codes.length} countries loaded.`);
  }

  function render(filters) {
    const codes = selectionOf(filters);
    // A custom region defined in chat shows its name (26 Nov).
    chosenLabel.textContent = filters.regionName && codes.length >= 2 ? `${filters.regionName}: its countries` : "Selected countries";
    renderList(codes);
    renderResults(codes).catch((err) => console.error("compare panel failed", err));
  }

  function addFromInput() {
    const text = input.value.trim();
    if (!text) {
      say("Type a country name first.");
      return;
    }
    const lower = text.toLowerCase();
    const exact = listCountries().find((c) => c.name.toLowerCase() === lower || c.iso3.toLowerCase() === lower);
    const found = exact ? [exact] : searchCountries(text);
    if (found.length !== 1) {
      say(found.length > 1 ? `${found.length} countries match "${text}". Keep typing or pick one from the list.` : `No country matches "${text}".`);
      return;
    }
    const codes = selectionOf(getFilters());
    if (codes.includes(found[0].iso3)) {
      say(`${found[0].name} is already selected.`);
      return;
    }
    if (codes.length >= MAX_SELECTED) {
      say(`You can select at most ${MAX_SELECTED} countries.`);
      return;
    }
    setSelection(codes.concat(found[0].iso3));
    input.value = "";
    say(`Added ${found[0].name}.`);
  }

  addButton.addEventListener("click", () => {
    addFromInput();
    input.focus();
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      addFromInput();
    }
  });
  clear.addEventListener("click", () => {
    setSelection([]);
    say("Selection cleared.");
    input.focus();
  });

  render(getFilters());
  subscribe(render);
  loadCountries()
    .then((result) => {
      if (result.reason) return;
      datalist.replaceChildren(
        ...listCountries().map((c) => {
          const option = el("option");
          option.value = c.name;
          return option;
        }),
      );
      renderList(selectionOf(getFilters())); // names are known now
    })
    .catch((err) => console.error("compare panel failed", err));
}
