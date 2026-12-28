// Printable report (spec reports task 3.2): builds a readable page from the report JSON in
// a new window, so the browser's "Save as PDF" gives a document. The page is built with DOM
// calls and text nodes only; nothing from the report is parsed as HTML. No request is made.
const NA = "not available";

const PRINT_CSS = `
body { font: 14px/1.45 system-ui, Segoe UI, sans-serif; color: #1b1b1b; margin: 24px auto; max-width: 860px; padding: 0 16px; }
h1 { font-size: 1.5rem; margin: 0 0 8px; }
h2 { font-size: 1.15rem; margin: 24px 0 6px; border-bottom: 2px solid #007a3d; padding-bottom: 2px; }
h3 { font-size: 1rem; margin: 16px 0 4px; }
.banner { background: #fff4d6; color: #5a4600; border: 1px solid #d9c27a; padding: 8px 12px; margin: 8px 0 16px; }
table { border-collapse: collapse; width: 100%; margin: 6px 0 12px; }
caption { text-align: left; font-weight: 600; padding-bottom: 3px; }
th, td { border: 1px solid #c9d1cb; padding: 3px 8px; text-align: left; vertical-align: top; }
th { background: #eef3ef; width: 48%; font-weight: 600; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: 2px 12px; margin: 6px 0; }
dt { font-weight: 600; }
dd { margin: 0; }
.note { color: #3d3d3d; margin: 4px 0; }
.source { margin: 0 0 8px; }
.no-print { margin: 0 0 12px; }
button { font: inherit; padding: 6px 14px; border: 1px solid #007a3d; background: #007a3d; color: #fff; border-radius: 6px; cursor: pointer; }
button:focus-visible { outline: 2px solid #0c2b1f; outline-offset: 2px; }
@media print { .no-print { display: none; } table, .source { break-inside: avoid; } body { margin: 0; max-width: none; } }
`;

function el(doc, tag, text, className) {
  const node = doc.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

export function km2(value) {
  return value === null || value === undefined ? NA : `${Number(value).toLocaleString("en-GB", { maximumFractionDigits: 0 })} km2`;
}

export function pct(value) {
  return value === null || value === undefined ? NA : `${Number(value).toLocaleString("en-GB", { maximumFractionDigits: 2 })}%`;
}

export function rankText(r) {
  if (!r || r.rank === null || r.rank === undefined) return NA;
  const tie = r.tied > 1 ? `, tied with ${r.tied - 1} other${r.tied > 2 ? "s" : ""}` : "";
  return `${r.rank} of ${r.of}${tie}`;
}

function table(doc, caption, rows) {
  const t = el(doc, "table");
  t.appendChild(el(doc, "caption", caption));
  const body = el(doc, "tbody");
  for (const [label, value] of rows) {
    const tr = el(doc, "tr");
    const th = el(doc, "th", label);
    th.scope = "row";
    tr.append(th, el(doc, "td", value));
    body.appendChild(tr);
  }
  t.appendChild(body);
  return t;
}

function countrySection(doc, c) {
  const wrap = el(doc, "section");
  wrap.appendChild(el(doc, "h2", `${c.name} (${c.iso3})`));
  const g = c.gaps || {};
  const gapRows = g.available
    ? [
        ["Gap features", String(g.gap_features)],
        ["Fully unprotected gap features", String(g.fully_unprotected)],
        ["Gap data from week", g.week === null || g.week === undefined ? NA : String(g.week)],
      ]
    : [["Gap features", g.note || NA]];
  wrap.appendChild(
    table(doc, `Key statistics: ${c.name}`, [
      ["Exclusive economic zone", km2(c.eez_km2)],
      ["Protected area", `${km2(c.protected_km2)} (${pct(c.pct_protected)})`],
      ["Highly or fully protected area", `${km2(c.highly_protected_km2)} (${pct(c.pct_highly_protected)})`],
      ["Important areas", km2(c.important_km2)],
      ["Important areas protected", `${km2(c.important_protected_km2)} (${pct(c.pct_important_protected)})`],
      ["Important areas not protected", `${km2(c.unprotected_important_km2)} (${pct(c.pct_important_unprotected)})`],
      ["Pressure level", c.pressure_level === null || c.pressure_level === undefined ? NA : String(c.pressure_level)],
      ["Rank by share protected", rankText(c.rank && c.rank.pct_protected)],
      ["Rank by share of important areas protected", rankText(c.rank && c.rank.pct_important_protected)],
      ...gapRows,
    ])
  );
  for (const text of [c.territory_note, c.important_note, g.available ? g.note : null]) {
    if (text) wrap.appendChild(el(doc, "p", text, "note"));
  }
  return wrap;
}

function totalsSection(doc, t) {
  const wrap = el(doc, "section");
  wrap.appendChild(el(doc, "h2", `Totals for ${t.countries} countries`));
  wrap.appendChild(
    table(doc, "Set totals (sums of the countries above; shares are of the sums)", [
      ["Exclusive economic zones", km2(t.eez_km2)],
      ["Protected area", `${km2(t.protected_km2)} (${pct(t.pct_protected)})`],
      ["Highly or fully protected area", `${km2(t.highly_protected_km2)} (${pct(t.pct_highly_protected)})`],
      ["Important areas", km2(t.important_km2)],
      ["Important areas protected", `${km2(t.important_protected_km2)} (${pct(t.pct_important_protected)})`],
      ["Important areas not protected", `${km2(t.unprotected_important_km2)} (${pct(t.pct_important_unprotected)})`],
    ])
  );
  const none = Array.isArray(t.no_important_area) ? t.no_important_area : [];
  if (none.length) {
    wrap.appendChild(el(doc, "p", `No important areas are recorded in the datasets loaded so far for: ${none.join(", ")}. They add nothing to the important-area sums.`, "note"));
  }
  const left = t.left_out || {};
  for (const key of Object.keys(left)) {
    if (Array.isArray(left[key]) && left[key].length) {
      wrap.appendChild(el(doc, "p", `Left out of the ${key.replace("_", " ")} sums because a figure is missing: ${left[key].join(", ")}.`, "note"));
    }
  }
  return wrap;
}

function noticesSection(doc, n) {
  const wrap = el(doc, "section");
  wrap.appendChild(el(doc, "h2", "How to read this report"));
  const methods = Array.isArray(n.method) ? n.method : [];
  const items = [...methods, n.highly_protected_definition, n.pressure, n.gap_note, n.imma_note, n.contains].filter(Boolean);
  const ul = el(doc, "ul");
  for (const text of items) ul.appendChild(el(doc, "li", text));
  wrap.appendChild(ul);
  wrap.appendChild(el(doc, "h3", "Sources and citations"));
  for (const s of Array.isArray(n.sources) ? n.sources : []) {
    const p = el(doc, "p", null, "source");
    p.appendChild(el(doc, "strong", `${s.id}: ${s.label || ""}`));
    p.appendChild(el(doc, "br"));
    p.appendChild(doc.createTextNode(`Licence: ${s.licence || "not recorded"}. `));
    p.appendChild(el(doc, "br"));
    p.appendChild(doc.createTextNode(`Citation: ${s.citation || "not recorded"}`));
    wrap.appendChild(p);
  }
  return wrap;
}

// Builds the report page into `doc` (a Document). Returns nothing.
export function buildReportPage(doc, report) {
  const m = report.metadata || {};
  const n = report.notices || {};
  doc.title = `Ocean protection report, week ${m.data_week}`;
  const style = el(doc, "style", PRINT_CSS);
  doc.head.appendChild(style);

  const toolbar = el(doc, "div", null, "no-print");
  const printButton = el(doc, "button", "Print or save as PDF");
  printButton.type = "button";
  printButton.addEventListener("click", () => doc.defaultView.print());
  toolbar.appendChild(printButton);

  const meta = el(doc, "dl");
  for (const [k, v] of [
    ["Data week", String(m.data_week)],
    ["Statistics built", String(m.statistics_built_at)],
    ["Report generated (UTC)", String(m.generated_at)],
    ["Countries", (m.selection || []).join(", ")],
  ]) {
    meta.append(el(doc, "dt", k), el(doc, "dd", v));
  }

  const banner = el(doc, "p", n.banner || "", "banner");
  banner.setAttribute("role", "note");
  const nodes = [toolbar, el(doc, "h1", "Ocean protection report"), banner, meta];
  for (const c of report.countries || []) nodes.push(countrySection(doc, c));
  if (report.totals) nodes.push(totalsSection(doc, report.totals));
  nodes.push(noticesSection(doc, n));
  doc.body.replaceChildren(...nodes);
}

// Opens an empty report window that says "Preparing report...". Call it straight from the
// click handler, before any await: browsers allow a pop-up only while the click still counts
// as the user's action, and a slow request can use that up. Returns null when blocked.
export function openReportWindow() {
  const w = window.open("", "_blank");
  if (!w) return null;
  w.document.documentElement.lang = "en";
  w.document.title = "Ocean protection report";
  w.document.body.replaceChildren(el(w.document, "p", "Preparing report..."));
  return w;
}

// Fills a window from openReportWindow with the report. Returns false if it was closed meanwhile.
export function fillReportWindow(w, report) {
  if (!w || w.closed) return false;
  buildReportPage(w.document, report);
  w.focus();
  return true;
}

// Opens the report in a new window in one step. Returns false when the browser blocked the pop-up.
export function openReportView(report) {
  return fillReportWindow(openReportWindow(), report);
}
