// Glossary (#glossary-panel): what each dataset, region type, filter and figure means.
// Reads GET /glossary (built from backend/config/ontology.json, the vocabulary the chat
// uses too) once at start. One collapsible group per kind of term, all closed at first,
// and a search box that narrows the terms as you type and opens the groups that match.
// Read only: it changes no filter and no map state. All text goes in with textContent.
import { API_BASE } from "./config.js";

const TITLE = "Glossary";
const INTRO = "What the datasets, filters and figures on this site mean.";
const UNAVAILABLE = "Glossary not available.";
const NO_MATCH = "No terms match.";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Lower case without accents, so "cote" finds "Côte".
export function normalise(text) {
  return String(text).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

// Keeps groups and terms that are well formed; drops anything else.
export function cleanGroups(data) {
  const groups = data && Array.isArray(data.groups) ? data.groups : [];
  return groups
    .filter((g) => g && typeof g.label === "string" && Array.isArray(g.terms))
    .map((g) => ({
      id: String(g.id),
      label: g.label,
      terms: g.terms.filter((t) => t && typeof t.label === "string" && typeof t.definition === "string"),
    }))
    .filter((g) => g.terms.length);
}

function render(mount, groups) {
  const label = el("label", "", "Search the glossary");
  label.htmlFor = "glossary-search";
  const input = el("input");
  input.id = "glossary-search";
  input.type = "search";
  input.autocomplete = "off";
  input.placeholder = "e.g. KBA, highly protected";
  const row = el("div", "filter-name-row");
  row.appendChild(input);
  const status = el("p", "hint glossary-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");

  const sections = groups.map((g) => {
    const details = el("details", "glossary-group");
    details.dataset.group = g.id;
    const summary = el("summary", "", `${g.label} (${g.terms.length})`);
    const list = el("dl", "glossary-list");
    const entries = g.terms.map((t) => {
      const dt = el("dt", "", t.label);
      const dd = el("dd", "", t.definition);
      list.append(dt, dd);
      return { dt, dd, text: normalise(`${t.label} ${t.definition}`) };
    });
    details.append(summary, list);
    return { g, details, summary, entries };
  });

  let searching = false; // true while the box has a query
  function filter() {
    const query = normalise(input.value.trim());
    let shown = 0;
    for (const s of sections) {
      let groupShown = 0;
      for (const e of s.entries) {
        const match = !query || e.text.includes(query);
        e.dt.hidden = !match;
        e.dd.hidden = !match;
        if (match) groupShown += 1;
      }
      s.details.hidden = groupShown === 0;
      s.summary.textContent = query ? `${s.g.label} (${groupShown} of ${s.g.terms.length})` : `${s.g.label} (${s.g.terms.length})`;
      if (query) {
        // When a search starts, remember which groups were open, so clearing the search puts every
        // group back as the user left it (Tester, 26 Nov).
        if (!searching) s.details.dataset.wasOpen = s.details.open ? "1" : "";
        s.details.open = groupShown > 0;
      } else if (searching) {
        s.details.open = s.details.dataset.wasOpen === "1";
        delete s.details.dataset.wasOpen;
      }
      shown += groupShown;
    }
    searching = !!query;
    status.textContent = !query ? "" : shown ? `${shown} term${shown === 1 ? "" : "s"} match.` : NO_MATCH;
  }

  input.addEventListener("input", filter);
  mount.replaceChildren(el("h2", "", TITLE), el("p", "hint", INTRO), label, row, status, ...sections.map((s) => s.details));
}

function renderUnavailable(mount) {
  mount.replaceChildren(el("h2", "", TITLE), el("p", "hint", UNAVAILABLE));
}

export async function initGlossary() {
  const mount = document.getElementById("glossary-panel");
  if (!mount) return;
  try {
    const response = await fetch(`${API_BASE}/glossary`);
    if (!response.ok) {
      renderUnavailable(mount);
      return;
    }
    const groups = cleanGroups(await response.json());
    if (!groups.length) {
      renderUnavailable(mount);
      return;
    }
    render(mount, groups);
  } catch (error) {
    renderUnavailable(mount);
  }
}
