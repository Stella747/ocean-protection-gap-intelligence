// "Draw an area" card (#draw-panel), 26 Nov. Optional requirement: "user can draw their own custom area
// directly on the map".
//
// Mouse: "Start drawing", click the map to add corners, then "Finish" (or double-click). "Undo last
// corner", "Cancel". Keyboard or exact corners: type them in the text box, one "longitude, latitude" per
// line, then "Use these corners". While drawing, clicks go only to the drawing (map shapes ignore the
// pointer) and double-click zoom is off. The finished area stays on the map (dashed) and its figures
// come from POST /area/stats. Not in the filter state or share links. All text goes in with textContent.
import { API_BASE } from "./config.js";
import { map } from "./map.js";
import { IMMA_CITATION } from "./citations.js";

const DRAW_COLOR = "#0d47a1"; // dark blue dashed outline, no fill, so the map below stays readable
const TIMEOUT_MS = 30000;
const MIN_CORNERS = 3;
export const MAX_CORNERS = 500;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(text, className = "report-btn") {
  const b = el("button", className, text);
  b.type = "button";
  return b;
}

// "lon, lat" lines -> [[lon, lat], ...] or { error }. Exported for tests.
export function parseCorners(text) {
  const corners = [];
  const lines = String(text || "").split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  for (const [i, line] of lines.entries()) {
    const parts = line.split(/[\s,;]+/).filter(Boolean).map(Number);
    if (parts.length !== 2 || !parts.every(Number.isFinite)) return { error: `Line ${i + 1} is not "longitude, latitude".` };
    const [lon, lat] = parts;
    if (Math.abs(lat) > 90 || Math.abs(lon) > 540) return { error: `Line ${i + 1} is outside the map.` };
    corners.push([lon, lat]);
  }
  if (corners.length < MIN_CORNERS) return { error: `Give at least ${MIN_CORNERS} corners.` };
  if (corners.length > MAX_CORNERS) return { error: `Give at most ${MAX_CORNERS} corners.` };
  return { corners };
}

// Corners -> a closed GeoJSON Polygon. Longitudes are moved by whole turns so the area starts inside
// -180..180 and stays in one piece (the server splits it at the 180th meridian).
export function toPolygon(corners) {
  const shift = Math.round(corners[0][0] / 360) * 360;
  const ring = corners.map(([lon, lat]) => [lon - shift, lat]);
  ring.push(ring[0].slice());
  return { type: "Polygon", coordinates: [ring] };
}

function fmt(value, unit) {
  if (value === null || value === undefined) return "not available";
  return unit === "%" ? `${Number(value).toLocaleString("en-GB", { maximumFractionDigits: 2 })}%` : `${Number(value).toLocaleString("en-GB", { maximumFractionDigits: 0 })} km2`;
}

export function initDrawArea() {
  const root = document.getElementById("draw-panel");
  if (!root) return;
  const title = el("h2", "", "Draw an area");
  title.id = "draw-panel-title";
  root.setAttribute("aria-labelledby", title.id);
  const hint = el("p", "hint", "Click \"Start drawing\", click the map to add corners, then \"Finish\". Or type the corners below.");
  const start = button("Start drawing");
  const finish = button("Finish", "report-btn report-secondary");
  const undo = button("Undo last corner", "report-btn report-secondary");
  const cancel = button("Cancel", "report-btn report-secondary");
  const clearBtn = button("Clear area", "report-btn report-secondary");
  const row = el("div", "report-actions");
  row.append(start, finish, undo, cancel, clearBtn);
  const label = el("label", "", "Corners (one \"longitude, latitude\" per line)");
  label.htmlFor = "draw-corners";
  const text = el("textarea");
  text.id = "draw-corners";
  text.rows = 4;
  text.placeholder = "176, -20\n182, -20\n182, -15\n176, -15";
  const useCorners = button("Use these corners", "report-btn report-secondary");
  const status = el("p", "report-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  const results = el("div", "draw-results");
  root.replaceChildren(title, hint, row, label, text, useCorners, status, results);

  const pane = map.createPane("drawPane");
  pane.style.zIndex = 430; // above gaps (420)
  const container = map.getContainer();
  let drawing = false;
  let corners = []; // [[lon, lat], ...] while drawing
  let preview = null; // polyline while drawing
  let shape = null; // the finished area
  let counter = 0;
  let dblWasOn = true;

  const say = (msg) => {
    status.textContent = msg;
  };
  function sync() {
    start.disabled = drawing;
    finish.disabled = !drawing || corners.length < MIN_CORNERS;
    undo.disabled = !drawing || corners.length === 0;
    cancel.disabled = !drawing;
    clearBtn.disabled = drawing || !shape;
    useCorners.disabled = drawing;
  }
  function redrawPreview() {
    if (preview) preview.remove();
    preview = corners.length
      ? L.polyline(corners.map(([lon, lat]) => [lat, lon]), { pane: "drawPane", color: DRAW_COLOR, weight: 2, dashArray: "4 4", interactive: false }).addTo(map)
      : null;
  }
  function stopDrawing() {
    drawing = false;
    container.classList.remove("is-drawing");
    if (dblWasOn) map.doubleClickZoom.enable();
    corners = [];
    redrawPreview();
    sync();
  }
  function onMapClick(e) {
    if (!drawing) return;
    if (corners.length >= MAX_CORNERS) {
      say(`At most ${MAX_CORNERS} corners.`);
      return;
    }
    corners.push([e.latlng.lng, e.latlng.lat]);
    redrawPreview();
    say(`${corners.length} corner${corners.length === 1 ? "" : "s"}.${corners.length >= MIN_CORNERS ? " Click Finish when done." : ""}`);
    sync();
    announceState();
  }

  async function measure(cornerList) {
    const id = ++counter;
    const polygon = toPolygon(cornerList);
    if (shape) shape.remove();
    shape = L.polygon(polygon.coordinates[0].slice(0, -1).map(([lon, lat]) => [lat, lon]), {
      pane: "drawPane", color: DRAW_COLOR, weight: 3, dashArray: "6 4", fill: false, interactive: false,
    }).addTo(map);
    sync();
    say("Measuring the area...");
    results.replaceChildren();
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
    let body = null;
    let problem = null;
    try {
      const response = await fetch(`${API_BASE}/area/stats`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ geometry: polygon }), signal: controller.signal,
      });
      if (response.ok) body = await response.json();
      else {
        let detail = "";
        try {
          const err = await response.json();
          if (err && typeof err.detail === "string") detail = err.detail;
        } catch (e) {
          detail = "";
        }
        problem = response.status === 422 && detail ? detail : response.status === 503 ? "The map server is busy or the data is not built. Try again in a moment." : "The area could not be measured.";
      }
    } catch (err) {
      problem = "Could not reach the server.";
    } finally {
      clearTimeout(timer);
    }
    if (id !== counter) return;
    if (!body) {
      say(problem);
      return;
    }
    const list = el("dl", "stat-rows");
    const add = (term, value) => list.append(el("dt", "", term), el("dd", "", value));
    add("Area", fmt(body.area_km2));
    add("Protected", fmt(body.pct_protected, "%"));
    add("Highly or fully protected", fmt(body.pct_highly_protected, "%"));
    add("In important areas", fmt(body.pct_important, "%"));
    add("Important areas protected", fmt(body.pct_important_protected, "%"));
    add("Unprotected important area", fmt(body.unprotected_important_km2));
    const counts = Object.entries(body.regions_by_dataset || {}).map(([k, v]) => `${k}: ${v}`).join(", ");
    add("Regions touching the area", counts || "none");
    const notes = (body.notes || []).map((n) => el("p", "hint", String(n)));
    // IMMA licence (docs/contracts.md decision 15): figures derived from IMMA carry its citation.
    if (body.imma_derived) notes.push(el("p", "hint legend-citation", `Important-area figures use IUCN-IMMA data (non-commercial use only). ${IMMA_CITATION}`));
    results.replaceChildren(list, ...notes, el("p", "hint", `Week ${body.week} data.`));
    say("Figures for the drawn area are below.");
    window.dispatchEvent(new CustomEvent("areameasured", {
      detail: { area: fmt(body.area_km2), protected: fmt(body.pct_protected, "%"), important: fmt(body.pct_important, "%") },
    }));
  }

  // The map's "Draw area" button (mapOverlays.js) starts and cancels drawing through this event, and
  // is told when drawing starts or ends or a corner is added ("drawareastate", detail {drawing, corners,
  // canFinish}) and when figures are in ("areameasured"). Its Finish and Undo buttons (3 Dec evaluation:
  // Finish was only in the Explore tab and was never reached) send "drawareafinish" and "drawareaundo".
  window.addEventListener("drawareatoggle", () => (drawing ? cancel : start).click());
  window.addEventListener("drawareafinish", () => finish.click());
  window.addEventListener("drawareaundo", () => {
    if (!undo.disabled) undo.click();
  });
  function announceState() {
    window.dispatchEvent(new CustomEvent("drawareastate", {
      detail: { drawing, corners: corners.length, canFinish: drawing && corners.length >= MIN_CORNERS },
    }));
  }
  new MutationObserver(announceState).observe(container, { attributes: true, attributeFilter: ["class"] });

  start.addEventListener("click", () => {
    drawing = true;
    corners = [];
    container.classList.add("is-drawing");
    dblWasOn = map.doubleClickZoom.enabled();
    map.doubleClickZoom.disable();
    redrawPreview();
    say("Drawing: click the map to add corners.");
    sync();
  });
  finish.addEventListener("click", () => {
    if (corners.length < MIN_CORNERS) return;
    const done = corners.slice();
    stopDrawing();
    measure(done);
  });
  undo.addEventListener("click", () => {
    corners.pop();
    redrawPreview();
    say(`${corners.length} corner${corners.length === 1 ? "" : "s"}.`);
    sync();
    announceState();
  });
  cancel.addEventListener("click", () => {
    stopDrawing();
    say("Drawing cancelled.");
  });
  clearBtn.addEventListener("click", () => {
    counter++;
    if (shape) shape.remove();
    shape = null;
    results.replaceChildren();
    say("Area cleared.");
    sync();
  });
  useCorners.addEventListener("click", () => {
    const parsed = parseCorners(text.value);
    if (parsed.error) {
      results.replaceChildren(); // old figures would belong to a different area (Tester, 26 Nov)
      say(parsed.error);
      text.focus();
      return;
    }
    measure(parsed.corners);
  });
  map.on("click", onMapClick);
  map.on("dblclick", () => {
    if (drawing && corners.length >= MIN_CORNERS) finish.click();
  });
  document.addEventListener("keydown", (event) => {
    if (drawing && event.key === "Escape") cancel.click();
    // Enter finishes, unless focus is in a text field (the corners box takes new lines).
    const typing = event.target && /^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName);
    if (drawing && event.key === "Enter" && !typing && corners.length >= MIN_CORNERS) {
      event.preventDefault();
      finish.click();
    }
  });
  sync();
}
