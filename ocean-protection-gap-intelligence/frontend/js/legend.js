// Map legend (#legend): a row for each map outline that is shown (country borders,
// EEZ; window event "outlinestoggled" from filtersPanel.js), one row per dataset
// drawn by the regions layer, the gap
// row while gaps mode is on, a fixed "pressured areas" row, the gap note and the
// IMMA citation. Reads state and two window events ("regionsdrawn" from
// regions.js, "gapsresult" from gaps.js); writes nothing. All text goes in with
// textContent. Swatches are decorative (aria-hidden); every row has text.
import { getFilters, subscribe } from "./state.js";
import { DATASET_STYLES, REGION_TYPE_COLORS, styleForFeature } from "./layerStyles.js";
import { GAP_STYLE } from "./gaps.js";
import { IMMA_CITATION } from "./citations.js";
import { isProtectedDimmed } from "./layerStyles.js";
import { COUNTRY_STYLE, EEZ_STYLE } from "./boundaries.js";
import { FILL_BY_COUNT, OVERLAP_FILL, OVERLAP_OUTLINE } from "./overlaps.js";
import { LEVEL_FILL, LEVEL_LABEL } from "./mpatlasLayer.js";
import { WELL_STYLE } from "./wellProtected.js";
import { ISRA_CITATION, ISRA_LINK, MPATLAS_CITATION, MPATLAS_LINK } from "./citations.js";
import { LEVEL_FILL as FISHING_FILL, LEVEL_LABEL as FISHING_LABEL } from "./fishingLayer.js";
import { UPLOAD_LAYER_COLOR } from "./upload.js";
import { M49_CITATION } from "./continentalRegions.js";

const WELL_LABEL = "Well protected important area (half or more in full or high MPAtlas protection)";
const WELL_SWATCH = { ...WELL_STYLE };

const SVG_NS = "http://www.w3.org/2000/svg";
// One source of truth for the gap look: the style gaps.js draws with.
const GAP_COLOR = GAP_STYLE.color;
const GAP_WEIGHT = GAP_STYLE.weight;
const HATCH_ID = "legend-gap-hatch";
const GAP_LABEL = "Gap: important area with no protection found";
// Shown while the fishing pressure layer (fishingLayer.js) is off.
const PRESSURE_LABEL = "Pressured areas: tick GFW or the Pressure category to show fishing pressure";
const GFW_CITATION = "Fishing pressure: Global Fishing Watch, AIS apparent fishing effort, www.globalfishingwatch.org " +
  "(CC BY-NC 4.0). Indicative: AIS under-represents small-scale fisheries; high seas not included.";
const GAP_NOTE =
  "A gap means no protection was found in the source data; it is not a judgement that the area should be protected.";
const DIM_NOTE = "Protected areas are dimmed while gaps are shown.";
// Required by the KBA terms of use (KBA_metadata_March2026.docx), text as given there.
const KBA_CITATION =
  "BirdLife International (2026). Digital boundaries of Key Biodiversity Areas from the World " +
  "Database of Key Biodiversity Areas. Developed by the KBA Partnership: BirdLife International, " +
  "International Union for the Conservation of Nature, American Bird Conservancy, Amphibian " +
  "Survival Alliance, Conservation International, Critical Ecosystem Partnership Fund, Global " +
  "Environment Facility, Re:Wild, NatureServe, Rainforest Trust, Royal Society for the " +
  "Protection of Birds, Wildlife Conservation Society and World Wildlife Fund. March 2026 " +
  "Version. Available at http://www.keybiodiversityareas.org/kba-data/request.";

let mount = null;
let drawn = []; // dataset ids in the regions layer now
let wdpaLayers = []; // the parts of the full WDPA layer drawn now (wdpaFull.js): "MPA", "OECM"
let overlap = { on: false, counts: [], datasets: [] }; // overlaps.js, window "overlapsresult"
let mpatlasLevels = []; // mpatlasLayer.js, window "mpatlaslayer": levels drawn now
let isra = { on: false }; // israLayer.js, window "isralayer"
let well = { on: false, datasets: [] }; // wellProtected.js, window "wellprotectedresult"
let fishing = { on: false, year: null, resolution: null }; // fishingLayer.js, window "fishinglayer"
let upload = { on: false, shown: 0, total: 0 }; // upload.js, window "uploadlayer"
let continents = { on: false, groups: [] }; // continentalRegions.js, window "continentsresult"
// Map outlines, in the order they are listed. Both are shown at start (their
// boxes in the filters panel start ticked).
const OUTLINES = [
  { id: "countries", label: "Country borders", style: COUNTRY_STYLE },
  { id: "eez", label: "Exclusive Economic Zones (EEZ)", style: EEZ_STYLE },
];
const outlineOn = { countries: true, eez: true };
let gapsStatus = null; // latest /gaps status for the current gap filters
let gapsSummary = {}; // latest /gaps summary
let lastKey = null; // gapsMode|gapTypes|country, to drop stale gap results

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function svgEl(tag, attrs) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  return node;
}

function newSwatch() {
  const svg = svgEl("svg", { width: 28, height: 14, viewBox: "0 0 28 14", "aria-hidden": "true", focusable: "false" });
  svg.classList.add("legend-swatch");
  return svg;
}

// Swatch from a Leaflet style: translucent fill, stroke colour, width, dashes.
function datasetSwatch(style) {
  const svg = newSwatch();
  const rect = svgEl("rect", {
    x: 1.5, y: 2.5, width: 25, height: 9,
    fill: style.color, "fill-opacity": style.fillOpacity,
    stroke: style.color, "stroke-width": style.weight,
  });
  if (style.dashArray) rect.setAttribute("stroke-dasharray", style.dashArray);
  svg.appendChild(rect);
  return svg;
}

function gapSwatch() {
  const svg = newSwatch();
  const defs = svgEl("defs", {});
  const pattern = svgEl("pattern", {
    id: HATCH_ID, patternUnits: "userSpaceOnUse", width: 6, height: 6, patternTransform: "rotate(45)",
  });
  pattern.appendChild(svgEl("line", { x1: 0, y1: 0, x2: 0, y2: 6, stroke: GAP_COLOR, "stroke-width": 2 }));
  defs.appendChild(pattern);
  svg.appendChild(defs);
  svg.appendChild(svgEl("rect", {
    x: 1.5, y: 1.5, width: 25, height: 11,
    fill: `url(#${HATCH_ID})`, stroke: GAP_COLOR, "stroke-width": GAP_WEIGHT,
  }));
  return svg;
}

// Neutral dashed outline, no fill: shown while the fishing pressure layer is off.
function pressureSwatch() {
  const svg = newSwatch();
  svg.appendChild(svgEl("rect", {
    x: 1.5, y: 2.5, width: 25, height: 9,
    fill: "none", stroke: "#667", "stroke-width": 1, "stroke-dasharray": "2 3",
  }));
  return svg;
}

// Swatch from a boundary style: its own fill colour and opacity, stroke and dashes.
function outlineSwatch(style) {
  const svg = newSwatch();
  const rect = svgEl("rect", {
    x: 1.5, y: 2.5, width: 25, height: 9,
    fill: style.fillColor, "fill-opacity": style.fillOpacity,
    stroke: style.color, "stroke-width": style.weight,
  });
  if (style.dashArray) rect.setAttribute("stroke-dasharray", style.dashArray);
  svg.appendChild(rect);
  return svg;
}

function row(swatch, text) {
  const li = el("li", "legend-row");
  li.append(swatch, el("span", "legend-text", text));
  return li;
}

// Known datasets in DATASET_STYLES order, then unknown ones in arrival order.
function orderedDrawn() {
  const shown = drawn.concat(wdpaLayers.filter((id) => !drawn.includes(id)));
  const known = Object.keys(DATASET_STYLES).filter((id) => shown.includes(id));
  const other = shown.filter((id) => !(id in DATASET_STYLES));
  return known.concat(other);
}

function datasetRow(id) {
  if (id in DATASET_STYLES) {
    const style = styleForFeature({ dataset: id });
    return row(datasetSwatch(style), `${DATASET_STYLES[id].label} (${id})`);
  }
  // Unknown id (for example UPLOADED): region_type colour, id as label.
  const color = REGION_TYPE_COLORS.important_area;
  return row(datasetSwatch({ color, weight: 1, fillOpacity: 0.3 }), id);
}

function gapsShown(filters) {
  return filters.gapsMode && (gapsStatus === "ok" || gapsStatus === "empty");
}

// True when a dataset is on the map, or feeds the gaps that are on the map.
function datasetInView(id, filters) {
  if (drawn.includes(id)) return true;
  if (overlap.on && overlap.datasets.includes(id)) return true; // the overlaps are cut from this dataset
  if (well.on && well.datasets.includes(id)) return true; // well protected areas of this dataset are drawn
  if (!filters.gapsMode) return false;
  if (filters.gapTypes.length) return filters.gapTypes.includes(id);
  return !!(gapsSummary && id in gapsSummary);
}

function render() {
  if (!mount) return;
  const filters = getFilters();
  const list = el("ul", "legend-list");
  for (const outline of OUTLINES) {
    if (outlineOn[outline.id]) list.appendChild(row(outlineSwatch(outline.style), outline.label));
  }
  if (continents.on) {
    for (const g of continents.groups) {
      list.appendChild(row(outlineSwatch({ color: g.color, weight: 2, fillColor: g.color, fillOpacity: 0.1, dashArray: "6 3" }),
        `Continental region: ${g.name}`));
    }
  }
  for (const id of orderedDrawn()) list.appendChild(datasetRow(id));
  const mpatlasStyle = styleForFeature({ dataset: "MPATLAS" });
  for (const level of mpatlasLevels) {
    list.appendChild(row(datasetSwatch({ ...mpatlasStyle, fillOpacity: LEVEL_FILL[level] }), `MPAtlas: ${LEVEL_LABEL[level]}`));
  }
  if (isra.on) list.appendChild(row(datasetSwatch(styleForFeature({ dataset: "ISRA" })), "ISRA: important shark and ray areas"));
  if (well.on) list.appendChild(row(datasetSwatch(WELL_SWATCH), WELL_LABEL));
  if (gapsShown(filters)) list.appendChild(row(gapSwatch(), GAP_LABEL));
  if (overlap.on) {
    for (const count of overlap.counts.length ? overlap.counts : [2]) {
      const swatch = datasetSwatch({ color: OVERLAP_OUTLINE, weight: 2, fillOpacity: FILL_BY_COUNT[count] || 0.4 });
      swatch.querySelector("rect").setAttribute("fill", OVERLAP_FILL);
      list.appendChild(row(swatch, `Overlap of ${count} groups`));
    }
  }
  if (upload.on) {
    list.appendChild(row(datasetSwatch({ color: UPLOAD_LAYER_COLOR, weight: 2, fillOpacity: 0.4 }),
      upload.shown === upload.total ? `Your uploaded data (UPLOADED), ${upload.total}`
        : `Your uploaded data (UPLOADED), ${upload.shown} of ${upload.total} shown by the filters`));
  }
  if (fishing.on) {
    const gfwStyle = styleForFeature({ dataset: "GFW" });
    for (const level of ["high", "medium"]) {
      list.appendChild(row(datasetSwatch({ ...gfwStyle, weight: level === "high" ? 1 : 0, fillOpacity: FISHING_FILL[level] }),
        `${FISHING_LABEL[level]}, ${fishing.resolution} degree cells, ${fishing.year}`));
    }
  } else {
    list.appendChild(row(pressureSwatch(), PRESSURE_LABEL));
  }

  const parts = [el("h2", "", "Legend"), list];
  if (continents.on) parts.push(el("p", "hint legend-citation", `${M49_CITATION} Click inside a region for its figures.`));
  if (fishing.on) parts.push(el("p", "hint legend-citation", GFW_CITATION));
  if (filters.gapsMode) parts.push(el("p", "hint legend-note", GAP_NOTE));
  if (isProtectedDimmed()) parts.push(el("p", "hint legend-note", DIM_NOTE));
  if (datasetInView("IMMA", filters)) parts.push(el("p", "hint legend-citation", IMMA_CITATION));
  if (datasetInView("KBA", filters)) parts.push(el("p", "hint legend-citation", KBA_CITATION));
  // MPAtlas terms: visible attribution, release month and year, and a clear link to mpatlas.org.
  if (mpatlasLevels.length || well.on) {
    const cite = el("p", "hint legend-citation", `${MPATLAS_CITATION} `);
    const link = el("a", "", "mpatlas.org");
    link.href = MPATLAS_LINK;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    cite.appendChild(link);
    parts.push(cite);
  }
  // ISRA User Agreement: acknowledgement wherever the data is shown, and a link to the source (the e-atlas).
  if (isra.on) {
    const cite = el("p", "hint legend-citation", `${ISRA_CITATION} `);
    const link = el("a", "", "ISRA e-atlas");
    link.href = ISRA_LINK;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    cite.appendChild(link);
    parts.push(cite);
  }
  mount.replaceChildren(...parts);
}

function onState(filters) {
  const key = `${filters.gapsMode}|${filters.gapTypes.join(",")}|${filters.country}`;
  if (key !== lastKey) {
    // The gap result belongs to the old filters until gaps.js reports again.
    lastKey = key;
    gapsStatus = null;
    gapsSummary = {};
  }
  render();
}

export function initLegend() {
  mount = document.getElementById("legend");
  if (!mount) return;
  const filters = getFilters();
  lastKey = `${filters.gapsMode}|${filters.gapTypes.join(",")}|${filters.country}`;
  window.addEventListener("regionsdrawn", (event) => {
    const list = event.detail && event.detail.datasets;
    drawn = Array.isArray(list) ? list.filter((id) => typeof id === "string") : [];
    render();
  });
  window.addEventListener("continentsresult", (event) => {
    const d = event.detail || {};
    continents = { on: !!d.on, groups: Array.isArray(d.groups) ? d.groups : [] };
    render();
  });
  window.addEventListener("outlinestoggled", (event) => {
    const detail = event.detail || {};
    if (detail.id in outlineOn) {
      outlineOn[detail.id] = !!detail.on;
      render();
    }
  });
  window.addEventListener("wdpafull", (event) => {
    const layers = event.detail && event.detail.layers;
    wdpaLayers = Array.isArray(layers) ? layers.filter((id) => id === "MPA" || id === "OECM") : [];
    render();
  });
  window.addEventListener("gapsresult", (event) => {
    const detail = event.detail || {};
    gapsStatus = detail.status || null;
    gapsSummary = detail.summary && typeof detail.summary === "object" ? detail.summary : {};
    render();
  });
  window.addEventListener("revealchange", render); // reveal.js: dim line and dimmed swatches
  window.addEventListener("mpatlaslayer", (event) => {
    const levels = event.detail && event.detail.levels;
    mpatlasLevels = Array.isArray(levels) ? levels.filter((lv) => lv in LEVEL_LABEL) : [];
    render();
  });
  window.addEventListener("isralayer", (event) => {
    isra = { on: !!(event.detail && event.detail.on) };
    render();
  });
  window.addEventListener("uploadlayer", (event) => {
    const d = event.detail || {};
    const n = (v) => (Number.isInteger(v) && v >= 0 ? v : 0);
    upload = { on: !!d.on, shown: n(d.shown), total: n(d.total) };
    render();
  });
  window.addEventListener("fishinglayer", (event) => {
    const d = event.detail || {};
    fishing = { on: !!d.on, year: Number.isInteger(d.year) ? d.year : null,
      resolution: typeof d.resolution === "number" ? d.resolution : null };
    render();
  });
  window.addEventListener("wellprotectedresult", (event) => {
    const d = event.detail || {};
    well = { on: !!d.on, datasets: Array.isArray(d.datasets) ? d.datasets.filter((x) => typeof x === "string") : [] };
    render();
  });
  window.addEventListener("overlapsresult", (event) => {
    const d = event.detail || {};
    overlap = {
      on: !!d.on,
      counts: Array.isArray(d.counts) ? d.counts.filter((c) => Number.isInteger(c)) : [],
      datasets: Array.isArray(d.datasets) ? d.datasets.filter((x) => typeof x === "string") : [],
    };
    render();
  });
  subscribe(onState);
  render();
}
