// "Where it matters most" card (#priority-panel). Three views of GET /stats/story (built by
// scripts/build_story.py, which only reorders figures already in the country statistics and the
// protection timeline):
//   Priority  countries ranked by important area with no protection found, for one fishing-pressure tier
//   Movers    fastest growers since 2010 and countries stalled at low protection
//   Quadrant  high pressure with low protection, and low pressure with high protection
// A country name is a button: it selects the country on the map (the same command the chat uses), so
// the country card and the Protection over time card follow. Nothing is computed here, and nothing
// changes a filter except that selection.
// Said on screen, always: pressure is AIS fishing hours for one year, ranked in thirds across
// countries, small-scale fishing is under-represented; large seas give large areas, so the share
// is next to the area. All text goes in with textContent.
import { API_BASE } from "./config.js";
import { executeCommand } from "./commands.js";
import { formatKm2, formatPct } from "./timeline.js";

export const VIEWS = [["priority", "Priority"], ["movers", "Movers"], ["quadrant", "Quadrant"]];
export const TIER_LABEL = { high: "High", medium: "Medium", low: "Low" };
const SHOWN = 10;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// A change that came mostly from one year is one big designation, not steady growth.
export function oneDesignation(row) {
  return row.biggest_jump_year !== null && row.biggest_jump_year !== undefined &&
    row.change_points >= 5 && row.biggest_jump_points >= 0.6 * row.change_points;
}

// Tables for one view as plain data, so the same rows can be tested without a page.
// Each table: { id, caption, columns: [text], rows: [{ iso3, name, cells: [text] }] }
export function tablesFor(story, view, tier) {
  if (!story) return [];
  if (view === "priority") {
    const rows = (story.priority && story.priority[tier]) || [];
    return [{
      id: "priority",
      caption: `${rows.length} countries with ${tier} fishing pressure have important areas with no protection found. Largest first.`,
      columns: ["Country", "Waters protected", "Important area not covered"],
      rows: rows.map((r) => ({
        iso3: r.iso3, name: r.name,
        cells: [formatPct(r.pct_protected), `${formatKm2(r.uncovered_important_km2)} (${formatPct(r.pct_important_uncovered)} of its important area)`],
      })),
    }];
  }
  if (view === "movers") {
    const m = story.movers || {};
    const row = (r) => ({
      iso3: r.iso3, name: r.name,
      cells: [`${formatPct(r.from_pct)} to ${formatPct(r.to_pct)}`,
        `${r.change_points >= 0 ? "+" : ""}${Number(r.change_points).toFixed(1)} points${oneDesignation(r) ? `, mostly one designation in ${r.biggest_jump_year}` : ""}`],
    });
    return [
      { id: "fastest", caption: `Fastest growers, ${m.from_year} to ${m.to_year}`, columns: ["Country", "Waters protected", "Change"], rows: (m.fastest || []).map(row) },
      {
        id: "stalled",
        caption: `Stalled: under ${m.stalled_below_pct}% protected and less than ${m.stalled_change_under_points} point of change since ${m.from_year} (${m.stalled_count} countries)`,
        columns: ["Country", "Waters protected", "Change"], rows: (m.stalled || []).map(row),
      },
    ];
  }
  const q = story.quadrants || {};
  return [
    {
      id: "high-low",
      caption: `High fishing pressure and under ${q.low_protection_below_pct}% of waters protected (${(q.high_pressure_low_protection || []).length} countries)`,
      columns: ["Country", "Waters protected", "Important area not covered"],
      rows: (q.high_pressure_low_protection || []).map((r) => ({ iso3: r.iso3, name: r.name, cells: [formatPct(r.pct_protected), formatKm2(r.uncovered_important_km2)] })),
    },
    {
      id: "low-high",
      caption: `Low fishing pressure and ${q.high_protection_from_pct}% or more protected (${(q.low_pressure_high_protection || []).length} countries)`,
      columns: ["Country", "Waters protected", "Important area not covered"],
      rows: (q.low_pressure_high_protection || []).map((r) => ({ iso3: r.iso3, name: r.name, cells: [formatPct(r.pct_protected), formatKm2(r.uncovered_important_km2)] })),
    },
  ];
}

export function initPriorityPanel() {
  const root = document.getElementById("priority-panel");
  if (!root) return;

  const title = el("h2", "", "Where it matters most");
  title.id = "priority-title";
  root.setAttribute("aria-labelledby", title.id);
  const intro = el("p", "hint", "Where protection is thin and fishing pressure is high, and which countries are moving.");

  const tour = el("button", "link-button priority-tour", "Take the 2-minute tour");
  tour.type = "button";
  tour.addEventListener("click", () => window.dispatchEvent(new CustomEvent("starttour")));

  const viewGroup = el("div", "priority-views");
  viewGroup.setAttribute("role", "group");
  viewGroup.setAttribute("aria-label", "View");
  const viewButtons = {};
  for (const [id, label] of VIEWS) {
    const button = el("button", "priority-view", label);
    button.type = "button";
    button.setAttribute("aria-pressed", "false");
    viewButtons[id] = button;
    viewGroup.append(button);
  }

  const tierSet = el("fieldset", "filter-group priority-tier");
  tierSet.appendChild(el("legend", "", "Fishing pressure (2024)"));
  const tierInputs = {};
  for (const tier of ["high", "medium", "low"]) {
    const wrap = el("label", "filter-option");
    const radio = el("input");
    radio.type = "radio";
    radio.name = "priority-tier";
    radio.value = tier;
    radio.checked = tier === "high";
    tierInputs[tier] = radio;
    wrap.append(radio, el("span", "", TIER_LABEL[tier]));
    tierSet.appendChild(wrap);
  }

  const status = el("p", "priority-status");
  status.setAttribute("role", "status");
  const body = el("div", "priority-body");
  const caveat = el("div", "priority-caveat");
  caveat.setAttribute("role", "note");

  root.replaceChildren(title, intro, tour, viewGroup, tierSet, status, body, caveat);

  let story = null;
  let view = "priority";
  const expanded = new Set(); // table ids shown in full

  function drawTable(table) {
    const wrap = el("div", "priority-table-wrap");
    const caption = el("p", "priority-caption", table.caption);
    caption.id = `priority-caption-${table.id}`;
    wrap.append(caption);
    if (!table.rows.length) {
      wrap.append(el("p", "hint", "No countries match."));
      return wrap;
    }
    const grid = el("table", "priority-table");
    grid.setAttribute("aria-labelledby", caption.id);
    const head = el("tr");
    for (const text of ["#", ...table.columns]) {
      const th = el("th", "", text);
      th.scope = "col";
      head.append(th);
    }
    const thead = el("thead");
    thead.append(head);
    grid.append(thead);
    const tbody = el("tbody");
    const shown = expanded.has(table.id) ? table.rows : table.rows.slice(0, SHOWN);
    shown.forEach((r, i) => {
      const tr = el("tr");
      tr.append(el("td", "priority-rank", String(i + 1)));
      const first = el("td");
      const open = el("button", "link-button", r.name || r.iso3);
      open.type = "button";
      open.setAttribute("aria-label", `Select ${r.name || r.iso3} on the map`);
      open.addEventListener("click", () => {
        executeCommand({ action: "selectCountry", country: r.iso3 });
        status.textContent = `${r.name || r.iso3} selected on the map.`;
      });
      first.append(open);
      tr.append(first);
      for (const text of r.cells) tr.append(el("td", "", text));
      tbody.append(tr);
    });
    grid.append(tbody);
    wrap.append(grid);
    if (table.rows.length > SHOWN) {
      const more = el("button", "link-button", expanded.has(table.id) ? "Show fewer" : `Show all ${table.rows.length}`);
      more.type = "button";
      more.setAttribute("aria-expanded", String(expanded.has(table.id)));
      more.addEventListener("click", () => {
        if (expanded.has(table.id)) expanded.delete(table.id);
        else expanded.add(table.id);
        render();
      });
      wrap.append(more);
    }
    return wrap;
  }

  function render() {
    for (const [id, button] of Object.entries(viewButtons)) button.setAttribute("aria-pressed", String(id === view));
    tierSet.hidden = view !== "priority";
    body.replaceChildren();
    caveat.replaceChildren();
    if (!story) return;
    const tier = Object.keys(tierInputs).find((t) => tierInputs[t].checked) || "high";
    for (const table of tablesFor(story, view, tier)) body.append(drawTable(table));
    const heading = el("p", "priority-caveat-title", "How to read this");
    const list = el("ul", "hint");
    for (const note of story.notes || []) list.append(el("li", "", note));
    caveat.append(heading, list);
  }

  for (const [id, button] of Object.entries(viewButtons)) {
    button.addEventListener("click", () => {
      view = id;
      render();
    });
  }
  tierSet.addEventListener("change", render);

  status.textContent = "Loading...";
  fetch(`${API_BASE}/stats/story`)
    .then(async (response) => {
      if (!response.ok) {
        status.textContent = response.status === 503 ? "The story tables have not been built yet." : "The story tables could not be loaded.";
        return;
      }
      story = await response.json();
      status.textContent = "";
      render();
    })
    .catch(() => {
      status.textContent = "The story tables could not be loaded.";
    });
  render();
}
