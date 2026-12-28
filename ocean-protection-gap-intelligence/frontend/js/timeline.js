// Protection timeline card (#timeline-panel). A year slider with play and pause, a chart of how much of
// a country's waters were protected by each year, and (when ticked) the same year on the map: only
// protected sites designated up to that year are drawn (wdpaFull.js and mpatlasLayer.js listen to
// timelineYear.js). The figures come from GET /stats/timeline, built by scripts/build_timeline.py; nothing
// is computed here. The country is the one selected on the map, else all national waters.
//
// Said on screen, always: a designation year is not the year protection began to be enforced; the map
// shows today's boundaries filtered by year, not a historical map; sites with no recorded year are
// not on the timeline (their area is shown as its own figure); only national waters are counted.
// All text goes in with textContent (the chart is built with createElementNS, no markup strings).
import { API_BASE } from "./config.js";
import { map } from "./map.js";
import { getFilters, setFilters, subscribe, WDPA_LAYERS } from "./state.js";
import { MAP_EVENT, setTimelineYear } from "./timelineYear.js";

const STEP_MS = 700;
const SVG_NS = "http://www.w3.org/2000/svg";
const CHART = { width: 300, height: 120, left: 30, right: 8, top: 10, bottom: 22 };
const LAYER_NAMES = { wdpa: "MPA and OECM layer", mpatlas: "MPAtlas layer" };
// Where the first use goes when the map is zoomed out: single sites are about a pixel wide at world zoom, so the
// change is invisible there. Eastern Australia has the Great Barrier Reef (1975) and many later sites.
export const EXAMPLE_VIEW = { name: "Australia", center: [-27, 140], zoom: 4, maxZoom: 3 };

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function svg(tag, attrs, text) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, String(value));
  if (text !== undefined) node.textContent = text;
  return node;
}

// "1950 and earlier" for the first checkpoint (it holds every older site), else the year.
export function yearLabel(years, index) {
  if (!years || index < 0 || index >= years.length) return "";
  return index === 0 ? `${years[0]} and earlier` : String(years[index]);
}

// The checkpoint that holds `year`: the last one not after it (the first one for earlier years).
export function indexForYear(years, year) {
  let best = 0;
  for (let i = 0; i < years.length; i += 1) if (years[i] <= year) best = i;
  return best;
}

// The step after `index`, or null at the end.
export function nextIndex(index, count) {
  return index + 1 < count ? index + 1 : null;
}

export function formatPct(value) {
  return value === null || value === undefined ? "no figure" : `${Number(value).toLocaleString(undefined, { maximumFractionDigits: 1 })}%`;
}

export function formatKm2(value) {
  return `${Math.round(Number(value) || 0).toLocaleString()} km\u00b2`;
}

// Round the chart's top value up to something readable (5, 10, 20, 50, 100 ...).
export function niceMax(value) {
  const v = Number(value) > 1 ? Number(value) : 1;
  const steps = [1, 2, 5, 10, 20, 25, 50, 100];
  return steps.find((s) => s >= v) || 100;
}

// Chart points [{x, y}] for a series on the chart's plot area; a null value is skipped.
export function chartPoints(values, top) {
  const plotW = CHART.width - CHART.left - CHART.right;
  const plotH = CHART.height - CHART.top - CHART.bottom;
  const last = Math.max(values.length - 1, 1);
  return values
    .map((v, i) => (v === null || v === undefined ? null : {
      x: CHART.left + (plotW * i) / last,
      y: CHART.top + plotH - (plotH * Math.min(Number(v), top)) / top,
    }))
    .filter(Boolean);
}

// What other modules (the guided tour) may do with the card, once initTimeline has run. Every call goes
// through the card's own controls, so the slider, the tick box and the map never disagree.
export const timelineControl = {
  ready: false,
  setYear: () => false, // (year) true when the card has figures to show
  play: () => false,
  stop: () => {},
  off: () => {}, // stop and take the year off the map
};

export function initTimeline() {
  const root = document.getElementById("timeline-panel");
  if (!root) return;

  const title = el("h2", "", "Protection over time");
  title.id = "timeline-title";
  root.setAttribute("aria-labelledby", title.id);
  const intro = el("p", "hint", "How much of the sea was protected as each year passed. Move the slider or press Play.");

  const scope = el("p", "timeline-scope");
  scope.setAttribute("role", "status");

  const sliderLabel = el("label", "", "Year");
  sliderLabel.htmlFor = "timeline-year";
  const slider = el("input", "timeline-slider");
  slider.type = "range";
  slider.id = "timeline-year";
  slider.min = "0";
  slider.max = "0";
  slider.value = "0";
  slider.step = "1";
  slider.disabled = true;
  const yearOut = el("output", "timeline-year-out", "");
  yearOut.htmlFor = slider.id;
  const play = el("button", "report-btn", "Play");
  play.type = "button";
  play.setAttribute("aria-pressed", "false");
  play.disabled = true;
  const controls = el("div", "timeline-controls");
  controls.append(play, yearOut);

  const chartBox = el("div", "timeline-chart");
  const readout = el("p", "timeline-readout");
  readout.setAttribute("role", "status");
  readout.setAttribute("aria-live", "polite");
  const gap = el("p", "timeline-gap");

  const mapRow = el("label", "filter-option");
  const mapBox = el("input");
  mapBox.type = "checkbox";
  mapBox.id = "timeline-on-map";
  mapRow.append(mapBox, el("span", "", "Show this year on the map"));
  const mapNote = el("p", "hint timeline-map-note");
  mapNote.setAttribute("role", "status");
  const showLayers = el("button", "link-button", "Show the MPA and OECM layers on the map");
  showLayers.type = "button";
  showLayers.hidden = true;

  // A short line on the map itself, so moving the slider has a visible effect there (aria-hidden: the note in this card is the accessible one).
  const badge = el("div", "timeline-badge");
  badge.setAttribute("aria-hidden", "true");
  badge.hidden = true;
  map.getContainer().append(badge);
  let exampleNote = "";
  let zoomedForExample = false;

  const notes = el("ul", "timeline-notes hint");
  const notIn = el("p", "hint timeline-undated");

  root.replaceChildren(title, intro, scope, sliderLabel, slider, controls, readout, chartBox, gap, notIn, mapRow, mapNote, showLayers, notes);

  let data = null;
  let code = ""; // "" = all national waters
  let index = 0;
  let timer = null;
  const layers = {}; // what the map layers last reported (timelineYear.js)
  let requests = 0;

  const say = (text) => {
    scope.textContent = text;
  };

  function drawChart() {
    chartBox.replaceChildren();
    if (!data) return;
    const values = data.pct_protected;
    const top = niceMax(Math.max(0, ...values.filter((v) => v !== null)));
    const chart = svg("svg", { viewBox: `0 0 ${CHART.width} ${CHART.height}`, class: "timeline-svg", role: "img" });
    const first = values.find((v) => v !== null);
    const lastValue = values[values.length - 1];
    chart.setAttribute(
      "aria-label",
      `${data.name}: share of national waters protected, ${formatPct(first)} in ${yearLabel(data.years, 0)} to ${formatPct(lastValue)} in ${data.years[data.years.length - 1]}`,
    );
    const baseY = CHART.height - CHART.bottom;
    chart.append(
      svg("line", { x1: CHART.left, y1: baseY, x2: CHART.width - CHART.right, y2: baseY, class: "timeline-axis" }),
      svg("line", { x1: CHART.left, y1: CHART.top, x2: CHART.left, y2: baseY, class: "timeline-axis" }),
      svg("text", { x: CHART.left - 4, y: CHART.top + 4, class: "timeline-tick", "text-anchor": "end" }, `${top}%`),
      svg("text", { x: CHART.left - 4, y: baseY, class: "timeline-tick", "text-anchor": "end" }, "0%"),
      svg("text", { x: CHART.left, y: CHART.height - 6, class: "timeline-tick" }, String(data.years[0])),
      svg("text", { x: CHART.width - CHART.right, y: CHART.height - 6, class: "timeline-tick", "text-anchor": "end" }, String(data.years[data.years.length - 1])),
    );
    const points = chartPoints(values, top);
    if (points.length) {
      chart.append(svg("polyline", { points: points.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" "), class: "timeline-line" }));
    }
    const here = chartPoints(values.map((v, i) => (i === index ? v : null)), top)[0];
    if (here) chart.append(svg("circle", { cx: here.x.toFixed(1), cy: here.y.toFixed(1), r: 4, class: "timeline-marker" }));
    chartBox.append(chart);
  }

  function describe() {
    if (!data) return;
    const label = yearLabel(data.years, index);
    slider.setAttribute("aria-valuetext", label);
    yearOut.textContent = label;
    readout.textContent =
      `${data.name}, ${label}: ${formatPct(data.pct_protected[index])} of national waters protected ` +
      `(${formatKm2(data.protected_km2[index])}).`;
    if (data.important_km2 > 0) {
      const covered = data.pct_important_protected[index];
      gap.textContent =
        `Important areas not yet covered: ${formatKm2(data.unprotected_important_km2[index])}` +
        (covered === null ? "." : ` (${formatPct(100 - covered)} of ${formatKm2(data.important_km2)}).`);
    } else {
      gap.textContent = "No important areas are mapped in these waters.";
    }
    notIn.textContent = data.undated_km2 > 0
      ? `Not on the timeline: sites with no recorded year add another ${formatKm2(data.undated_km2)} of protected waters. They are drawn on the map only when the year is not applied.`
      : "Every protected site in these waters has a recorded year.";
    drawChart();
  }

  function updateBadge() {
    const shownLayer = layers.wdpa && layers.wdpa.hasYears && layers.wdpa.total > 0 ? layers.wdpa : null;
    if (!mapBox.checked || !data) {
      badge.hidden = true;
      return;
    }
    const label = yearLabel(data.years, index);
    badge.textContent = shownLayer
      ? `Protected by ${label}: ${shownLayer.visible.toLocaleString()} of ${shownLayer.total.toLocaleString()} sites`
      : `Protection up to ${label}`;
    badge.hidden = false;
  }

  // First use with the map zoomed out: go to an example where the change can be seen (once).
  function showExampleOnce() {
    if (zoomedForExample || map.getZoom() > EXAMPLE_VIEW.maxZoom || getFilters().country) return;
    zoomedForExample = true;
    map.setView(EXAMPLE_VIEW.center, EXAMPLE_VIEW.zoom);
    exampleNote = ` Zoomed to ${EXAMPLE_VIEW.name}, where the change is easy to see. Zoom out for the world: single sites are tiny from there.`;
  }

  function mapText() {
    updateBadge();
    if (!mapBox.checked) {
      exampleNote = "";
      zoomedForExample = false;
      mapNote.textContent = "Ticked, the map shows only the protected sites designated up to this year.";
      showLayers.hidden = true;
      return;
    }
    const reported = Object.entries(layers).filter(([, v]) => v.total > 0 || v.hasYears);
    const parts = [];
    for (const [name, v] of reported) {
      if (!v.hasYears) parts.push(`the ${LAYER_NAMES[name] || name} has no years yet and is shown in full`);
      else parts.push(`${LAYER_NAMES[name] || name}: ${v.visible.toLocaleString()} of ${v.total.toLocaleString()} sites shown`);
    }
    const none = reported.length === 0;
    showLayers.hidden = !none;
    mapNote.textContent = none
      ? "No protected-area layer is on the map, so there is nothing to filter."
      : `${parts.join("; ")}. Today's boundaries, not a historical map.${exampleNote}`;
  }

  function applyToMap() {
    setTimelineYear(mapBox.checked && data ? data.years[index] : null);
    mapText();
  }

  function setIndex(next, fromUser) {
    index = Math.max(0, Math.min(next, slider.max ? Number(slider.max) : 0));
    slider.value = String(index);
    if (fromUser) mapBox.checked = true; // moving the slider or pressing Play means "show it on the map"
    describe();
    applyToMap();
  }

  function stop() {
    if (timer) clearInterval(timer);
    timer = null;
    play.textContent = "Play";
    play.setAttribute("aria-pressed", "false");
  }

  function start() {
    if (!data) return;
    if (index >= data.years.length - 1) setIndex(0, true);
    else mapBox.checked = true;
    play.textContent = "Pause";
    play.setAttribute("aria-pressed", "true");
    timer = setInterval(() => {
      const next = nextIndex(index, data.years.length);
      if (next === null) {
        stop();
        return;
      }
      setIndex(next, true);
    }, STEP_MS);
  }

  timelineControl.ready = true;
  timelineControl.setYear = (year) => {
    if (!data) return false;
    stop();
    setIndex(indexForYear(data.years, year), true);
    return true;
  };
  timelineControl.play = () => {
    if (!data) return false;
    if (!timer) start();
    return true;
  };
  timelineControl.stop = stop;
  timelineControl.off = () => {
    stop();
    if (mapBox.checked) {
      mapBox.checked = false;
      applyToMap();
    }
  };

  play.addEventListener("click", () => {
    if (timer) {
      stop();
      return;
    }
    showExampleOnce(); // a person pressed Play (the tour calls timelineControl.play and sets its own view)
    start();
  });
  slider.addEventListener("input", () => {
    stop();
    showExampleOnce();
    setIndex(Number(slider.value), true);
  });
  mapBox.addEventListener("change", applyToMap);
  showLayers.addEventListener("click", () => {
    const datasets = getFilters().datasets;
    setFilters({ datasets: [...new Set([...datasets, ...WDPA_LAYERS])], overlap: "off" });
  });
  window.addEventListener(MAP_EVENT, (event) => {
    const detail = event.detail || {};
    if (detail.layer) layers[detail.layer] = detail;
    mapText();
  });

  async function load(nextCode) {
    const token = ++requests;
    code = nextCode;
    stop();
    try {
      const response = await fetch(`${API_BASE}/stats/timeline${code ? `?country=${encodeURIComponent(code)}` : ""}`);
      if (token !== requests) return;
      if (!response.ok) {
        data = null;
        slider.disabled = true;
        play.disabled = true;
        chartBox.replaceChildren();
        readout.textContent = "";
        gap.textContent = "";
        notIn.textContent = "";
        yearOut.textContent = "";
        say(
          response.status === 503
            ? "The protection timeline has not been built yet."
            : response.status === 404
              ? "There are no timeline figures for this country. Showing nothing here."
              : "The protection timeline could not be loaded.",
        );
        applyToMap();
        return;
      }
      const body = await response.json();
      if (token !== requests) return;
      data = body;
      const keep = Math.min(index, body.years.length - 1);
      slider.max = String(body.years.length - 1);
      slider.disabled = false;
      play.disabled = false;
      notes.replaceChildren(...(body.notes || []).map((text) => el("li", "", text)));
      say(code ? `Showing ${body.name}.` : "Showing all national waters (the high seas are not included).");
      // Keep the chosen year when the country changes; start at the latest year the first time.
      setIndex(requests === 1 ? body.years.length - 1 : keep, false);
    } catch (error) {
      if (token !== requests) return;
      data = null;
      say("The protection timeline could not be loaded.");
    }
  }

  const wanted = () => {
    const f = getFilters();
    return (f.countries && f.countries.length === 1 ? f.countries[0] : f.country) || "";
  };
  subscribe(() => {
    const next = String(wanted()).toUpperCase();
    if (next !== code) load(next);
  });
  mapText();
  load(String(wanted()).toUpperCase());
}
