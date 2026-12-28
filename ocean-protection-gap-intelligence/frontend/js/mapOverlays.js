// Map overlays (30 Nov, friendlier UI): three Leaflet controls on the map.
//   top right    - quick layer buttons: Protected, Important, Gaps, Fishing, and "All filters"
//                  (opens the Explore tab). They change the shared state with setFilters, like the
//                  filters panel and the chat, and show the state with aria-pressed.
//   bottom right - the legend (#legend, still rendered by legend.js), foldable; the fold is kept.
//   bottom left  - the country card: #country-panel (statsPanel.js) and #selected-region
//                  (details.js), shown while a country is selected or a region was clicked, with a
//                  close button and "Show gaps" / "Download report (CSV)" for the country.
// Controls stop clicks and scrolling from reaching the map. Text only, no innerHTML.
import { API_BASE } from "./config.js";
import { listCountries, resolveCountry } from "./countries.js";
import { map } from "./map.js";
import { getFilters, selectMode, setFilters, subscribe } from "./state.js";
import { showTab } from "./tabs.js";
import { continentsShown, setContinentsShown } from "./continentalRegions.js";
import { copyLink, currentLink } from "./shareLink.js";
import { showAllButton } from "./upload.js";

// Datasets drawn as regions or own layers ("nothing ticked means all" in the filters panel).
export const ALL_DATASETS = ["MPA", "OECM", "EBSA", "IMMA", "KBA", "ISRA", "MPATLAS", "UPLOADED"];
// The important-area types gaps are computed for (the map's "Gap types" row).
const GAP_TYPES = ["EBSA", "IMMA", "KBA", "ISRA"];
export const GROUPS = {
  protected: ["MPA", "OECM"],
  important: ["EBSA", "IMMA", "KBA", "ISRA"],
};
const LEGEND_KEY = "legendFolded";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function storage() {
  try {
    return window.localStorage;
  } catch (err) {
    return null;
  }
}

function keepOffMap(container) {
  L.DomEvent.disableClickPropagation(container);
  L.DomEvent.disableScrollPropagation(container);
}

// The datasets that count as shown: an empty list means all.
function shownDatasets(filters) {
  return filters.datasets.length ? filters.datasets : ALL_DATASETS;
}

export function groupOn(filters, group) {
  const shown = shownDatasets(filters);
  return GROUPS[group].some((id) => shown.includes(id));
}

export function fishingOn(filters) {
  return filters.datasets.includes("GFW") || filters.categories.includes("pressure");
}

// New datasets list after pressing a group button: all of the group off when any is on, else all on.
// Turning the last group off must not leave [] (that means "all"), so UPLOADED alone is kept.
export function toggledDatasets(filters, group) {
  const shown = shownDatasets(filters);
  const ids = GROUPS[group];
  if (groupOn(filters, group)) {
    const rest = shown.filter((id) => !ids.includes(id));
    return rest.length ? rest : ["UPLOADED"];
  }
  return [...shown.filter((id) => !ids.includes(id)), ...ids];
}

// ---- quick layer buttons -------------------------------------------------------------------

function quickBar() {
  const control = L.control({ position: "topright" });
  control.onAdd = () => {
    const box = el("div", "leaflet-control map-quickbar");
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", "Quick layers");
    box.append(el("span", "map-quickbar-label", "Layers:"));
    const buttons = {};
    const make = (key, text, title, onPress) => {
      const b = el("button", `map-chip map-chip-${key}`, text);
      b.type = "button";
      b.title = title;
      b.setAttribute("aria-pressed", "false");
      b.addEventListener("click", onPress);
      box.append(b);
      buttons[key] = b;
    };
    make("protected", "Protected", "MPAs and OECMs (already protected)",
      () => setFilters({ datasets: toggledDatasets(getFilters(), "protected") }));
    make("important", "Important", "EBSA, IMMA, KBA and ISRA important areas",
      () => setFilters({ datasets: toggledDatasets(getFilters(), "important") }));
    make("gaps", "Gaps", "Important areas with no protection found",
      () => setFilters({ gapsMode: !getFilters().gapsMode }));
    make("fishing", "Fishing", "Fishing pressure (Global Fishing Watch)", () => {
      const f = getFilters();
      if (fishingOn(f)) {
        setFilters({
          datasets: f.datasets.filter((id) => id !== "GFW"),
          categories: f.categories.filter((c) => c !== "pressure"),
        });
      } else {
        setFilters({ datasets: [...(f.datasets.length ? f.datasets : ALL_DATASETS), "GFW"] });
      }
    });
    // Continental regions (continentalRegions.js): a separate on/off, not part of the filter state.
    const regionsBtn = el("button", "map-chip map-chip-regions", "Regions");
    regionsBtn.type = "button";
    regionsBtn.title = "Continental regions: Africa, Latin America and the Caribbean, Northern America, Asia, Europe, Oceania (UN M49)";
    regionsBtn.setAttribute("aria-pressed", String(continentsShown()));
    regionsBtn.addEventListener("click", () => setContinentsShown(!continentsShown()));
    window.addEventListener("continentstoggled", (event) => {
      regionsBtn.setAttribute("aria-pressed", String(!!(event.detail && event.detail.on)));
    });
    box.append(regionsBtn);
    const all = el("button", "map-chip map-chip-all", "All filters");
    all.type = "button";
    all.addEventListener("click", () => showTab("explore", "#filters-panel input"));
    box.append(all);

    // While gaps are on: which important-area types the gap analysis uses, right on the map (5 Dec
    // evaluation: the same checkboxes far down the Explore tab were not reached in two trials). Same
    // state as the sidebar (gapTypes; nothing ticked means all types).
    const gapRow = el("fieldset", "map-gap-types");
    gapRow.hidden = true;
    gapRow.append(el("legend", "", "Gap types (none ticked = all):"));
    const gapBoxes = GAP_TYPES.map((id) => {
      const wrap = el("label", "map-gap-type");
      const cb = el("input");
      cb.type = "checkbox";
      cb.id = `map-gaptype-${id}`;
      cb.value = id;
      cb.addEventListener("change", () => {
        setFilters({ gapTypes: gapBoxes.filter((b) => b.checked).map((b) => b.value) });
      });
      wrap.append(cb, document.createTextNode(` ${id}`));
      gapRow.append(wrap);
      return cb;
    });
    box.append(gapRow);

    const sync = (filters) => {
      buttons.protected.setAttribute("aria-pressed", String(groupOn(filters, "protected")));
      buttons.important.setAttribute("aria-pressed", String(groupOn(filters, "important")));
      buttons.gaps.setAttribute("aria-pressed", String(!!filters.gapsMode));
      buttons.fishing.setAttribute("aria-pressed", String(fishingOn(filters)));
      gapRow.hidden = !filters.gapsMode;
      const types = filters.gapTypes || [];
      for (const b of gapBoxes) b.checked = types.includes(b.value);
    };
    sync(getFilters());
    subscribe(sync);
    keepOffMap(box);
    return box;
  };
  return control;
}

// ---- map tools (6 Dec) ------------------------------------------------------------------------
// Three labelled buttons under the zoom buttons, so these features can be found on the map itself:
//   Draw area       - starts and cancels the drawing in drawArea.js (figures show in the Explore tab)
//   Select several  - while on, a plain click on a country adds it to the selection (state.js)
//   Overlaps        - shows where two or more important-area types overlap (needs zoom 4 or closer)

export function overlapsOn(filters) {
  return filters.overlap === "types";
}

// Datasets for the overlap view: at least two important-area types must be ticked.
export function datasetsForOverlap(filters) {
  const shown = shownDatasets(filters);
  const types = shown.filter((id) => GROUPS.important.includes(id));
  if (types.length >= 2) return filters.datasets;
  return [...shown.filter((id) => !GROUPS.important.includes(id)), ...GROUPS.important];
}

function mapTools() {
  const control = L.control({ position: "topleft" });
  control.onAdd = () => {
    const box = el("div", "leaflet-control map-tools");
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", "Map tools");
    const status = el("p", "map-tools-status");
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    const make = (id, text, title) => {
      const b = el("button", "map-chip map-tool", text);
      b.type = "button";
      b.id = id;
      b.title = title;
      b.setAttribute("aria-pressed", "false");
      box.append(b);
      return b;
    };
    const draw = make("map-tool-draw", "Draw area", "Draw your own area on the map and see its protection figures");
    const several = make("map-tool-select", "Select several", "Click countries to add or remove them from a selection");
    const overlaps = make("map-tool-overlaps", "Overlaps", "Show only where important-area types overlap (zoom in to 4 or closer)");
    // The link to this view, shown on the map and copied (5 Dec evaluation, session-shareable-link
    // failed 3 of 3: the tool read an old address; the link here is always the current view).
    const share = make("map-tool-share", "Share link", "Copy a link that opens this view (map position, filters, country, gaps)");
    share.removeAttribute("aria-pressed");
    const shareBox = el("div", "map-share");
    shareBox.hidden = true;
    const shareLabel = el("label", "", "Link to this view");
    shareLabel.htmlFor = "map-share-link";
    const shareInput = el("input");
    shareInput.id = "map-share-link";
    shareInput.type = "text";
    shareInput.readOnly = true;
    shareInput.addEventListener("focus", () => shareInput.select());
    shareBox.append(shareLabel, shareInput);
    const refreshShare = () => {
      if (!shareBox.hidden) shareInput.value = window.location.href;
    };
    share.addEventListener("click", async () => {
      const link = currentLink();
      shareInput.value = link;
      shareBox.hidden = false;
      const ok = await copyLink(link);
      status.textContent = ok ? "Link copied. It opens this view: " + link : "Copy the link below; it opens this view.";
    });
    subscribe(() => setTimeout(refreshShare, 200));
    map.on("moveend", () => setTimeout(refreshShare, 200));
    // Upload data (upload.js): opens the file chooser of the Data tab's upload field, so the upload is
    // found on the map itself. Its result and the filter counts show under the buttons.
    const upload = el("button", "map-chip map-tool", "Upload data");
    upload.type = "button";
    upload.id = "map-tool-upload";
    upload.title = "Add your own GeoJSON file to the map (GeoJSON only)";
    box.append(upload);
    // While drawing: Finish, Undo and Cancel right here (3 Dec evaluation: Finish was only in the
    // Explore tab, so the drawing was never completed).
    const drawRow = el("div", "map-draw-actions");
    drawRow.setAttribute("role", "group");
    drawRow.setAttribute("aria-label", "Drawing");
    drawRow.hidden = true;
    const drawAction = (id, text, title, eventName) => {
      const b = el("button", "map-chip map-draw-action", text);
      b.type = "button";
      b.id = id;
      b.title = title;
      b.addEventListener("click", () => window.dispatchEvent(new CustomEvent(eventName)));
      drawRow.append(b);
      return b;
    };
    const finishBtn = drawAction("map-draw-finish", "Finish", "Finish the area and measure it (or double-click, or press Enter)", "drawareafinish");
    const undoBtn = drawAction("map-draw-undo", "Undo", "Remove the last corner", "drawareaundo");
    drawAction("map-draw-cancel", "Cancel", "Stop drawing (or press Esc)", "drawareatoggle");
    box.append(drawRow, status, shareBox);
    const uploadNote = el("p", "map-tools-status");
    uploadNote.setAttribute("role", "status");
    uploadNote.setAttribute("aria-live", "polite");
    box.append(uploadNote);
    box.append(showAllButton());
    upload.addEventListener("click", () => {
      const input = document.getElementById("dataset-upload");
      if (input) input.click();
    });
    window.addEventListener("uploadstatus", (event) => {
      const d = event.detail || {};
      uploadNote.textContent = d.message || "";
    });
    window.addEventListener("uploadlayer", (event) => {
      const d = event.detail || {};
      if (!d.total) return;
      uploadNote.textContent = d.shown === d.total
        ? `Your uploaded data: all ${d.total} shown. The filters apply to it.`
        : `Your uploaded data: ${d.shown} of ${d.total} shown by the current filters.`;
    });

    draw.addEventListener("click", () => window.dispatchEvent(new CustomEvent("drawareatoggle")));
    window.addEventListener("drawareastate", (event) => {
      const d = event.detail || {};
      const on = !!d.drawing;
      draw.setAttribute("aria-pressed", String(on));
      drawRow.hidden = !on;
      finishBtn.disabled = !d.canFinish;
      undoBtn.disabled = !d.corners;
      if (on) {
        const n = d.corners || 0;
        status.textContent = d.canFinish
          ? `Drawing: ${n} corners. Press Finish (or double-click, or Enter) to measure the area. Esc cancels.`
          : `Drawing: click the map to add corners (${n} of at least 3). Esc cancels.`;
      } else if (status.textContent.startsWith("Drawing")) status.textContent = "";
    });
    window.addEventListener("areameasured", (event) => {
      const d = event.detail || {};
      status.textContent = d.area
        ? `Area drawn: ${d.area}, ${d.protected} protected, ${d.important} in important areas. All figures are in the Explore tab.`
        : "Area measured. The figures are in the Explore tab.";
      showTab("explore", "#draw-panel .draw-results");
    });

    several.addEventListener("click", () => {
      selectMode.on = !selectMode.on;
      several.setAttribute("aria-pressed", String(selectMode.on));
      status.textContent = selectMode.on
        ? "Select several is on: click countries to add or remove them."
        : "Select several is off.";
    });

    overlaps.addEventListener("click", () => {
      const f = getFilters();
      if (overlapsOn(f)) setFilters({ overlap: "off" });
      else {
        setFilters({ overlap: "types", datasets: datasetsForOverlap(f) });
        // overlaps.js moves a world view to where overlaps are computed and gives the count.
        status.textContent = "Showing where important-area types overlap. The count is in the Overlaps card (Explore tab).";
      }
    });
    const sync = (f) => {
      overlaps.setAttribute("aria-pressed", String(overlapsOn(f)));
      // The overlap view was switched off elsewhere (the Overlaps card, the MPAtlas button): drop its message.
      if (!overlapsOn(f) && status.textContent.startsWith("Showing where important-area types overlap")) status.textContent = "";
    };
    sync(getFilters());
    subscribe(sync);
    keepOffMap(box);
    return box;
  };
  return control;
}

// ---- legend ----------------------------------------------------------------------------------

function legendControl(legend) {
  const control = L.control({ position: "bottomright" });
  control.onAdd = () => {
    const box = el("div", "leaflet-control map-legend-box");
    const toggle = el("button", "map-legend-toggle", "Legend");
    toggle.type = "button";
    toggle.id = "map-legend-toggle";
    const body = el("div", "map-legend-body");
    body.id = "map-legend-body";
    toggle.setAttribute("aria-controls", body.id);
    legend.classList.remove("panel-card");
    body.append(legend, el("p", "hint map-legend-tip", "Click a country or a region for its details. Ctrl or Cmd click, or Select several, adds more countries."));
    const store = storage();
    const setFolded = (folded) => {
      body.hidden = folded;
      toggle.setAttribute("aria-expanded", String(!folded));
      box.classList.toggle("is-folded", folded);
      if (store) store.setItem(LEGEND_KEY, folded ? "1" : "0");
    };
    toggle.addEventListener("click", () => setFolded(!body.hidden));
    // Folded by default on small screens, so the map stays usable.
    const saved = store ? store.getItem(LEGEND_KEY) : null;
    setFolded(saved === null ? window.innerWidth < 700 : saved === "1");
    box.append(toggle, body);
    keepOffMap(box);
    // At the world view the legend covers Australia and New Zealand (5 Dec evaluation,
    // map-region-clickable failed twice: clicks on Australia landed on legend text). A click on the
    // legend's plain text is passed to whatever lies under it on the map; its button, links and
    // scrolling still work as usual.
    box.addEventListener("click", (event) => {
      if (event.target.closest("a, button, input, select, label, summary, textarea")) return;
      const below = mapElementBelow(box, event.clientX, event.clientY);
      if (!below) return;
      below.dispatchEvent(new MouseEvent("click", {
        bubbles: true, cancelable: true, view: window, clientX: event.clientX, clientY: event.clientY,
        ctrlKey: event.ctrlKey, metaKey: event.metaKey, shiftKey: event.shiftKey, button: 0,
      }));
    });
    return box;
  };
  return control;
}

// The map element under a point, ignoring `cover` (an overlay control). Null outside the map.
function mapElementBelow(cover, x, y) {
  const before = cover.style.visibility;
  cover.style.visibility = "hidden";
  const below = document.elementFromPoint(x, y);
  cover.style.visibility = before;
  return below && map.getContainer().contains(below) && !cover.contains(below) ? below : null;
}

// ---- country card ----------------------------------------------------------------------------

function countryCard(countryPanel, regionPanel) {
  const control = L.control({ position: "bottomleft" });
  control.onAdd = () => {
    const box = el("div", "leaflet-control map-card");
    box.setAttribute("role", "region");
    box.setAttribute("aria-label", "Selected country and region");
    box.hidden = true;

    const countryPart = el("div", "map-card-part");
    const countryClose = el("button", "map-card-close", "\u00d7");
    countryClose.type = "button";
    countryClose.setAttribute("aria-label", "Close the country card and clear the country");
    countryClose.addEventListener("click", () => setFilters({ country: null }));
    const actions = el("div", "map-card-actions");
    const gaps = el("button", "map-card-action", "Show gaps");
    gaps.type = "button";
    gaps.addEventListener("click", () => setFilters({ gapsMode: true }));
    const report = el("a", "map-card-action map-card-action-secondary", "Download report (CSV)");
    // A country with no marine figures (no EEZ, for example Niger) has no report: the server answers
    // 422 and the browser cancelled the download (5 Dec evaluation). Say so instead of a dead link.
    const noReport = el("p", "hint map-card-note", "No report: there are no marine figures for this country (no EEZ in the data).");
    noReport.hidden = true;
    actions.append(gaps, report, noReport);
    countryPart.append(countryClose, countryPanel, actions);

    const regionPart = el("div", "map-card-part map-card-region");
    const regionClose = el("button", "map-card-close", "\u00d7");
    regionClose.type = "button";
    regionClose.setAttribute("aria-label", "Close the region details");
    regionClose.addEventListener("click", () => {
      regionPanel.replaceChildren();
      update();
    });
    regionPart.append(regionClose, regionPanel);
    box.append(countryPart, regionPart);

    function update() {
      const country = getFilters().country;
      countryPart.hidden = !country;
      if (country) {
        report.href = `${API_BASE}/api/report?countries=${encodeURIComponent(country)}&format=csv`;
        report.setAttribute("download", "");
        // Only once the country list has loaded; before that, keep the link.
        const noFigures = listCountries().length > 0 && !resolveCountry(country);
        report.hidden = noFigures;
        noReport.hidden = !noFigures;
      }
      regionPart.hidden = regionPanel.childElementCount === 0;
      box.hidden = countryPart.hidden && regionPart.hidden;
    }
    // details.js fills #selected-region on a region click; show the card when it does.
    new MutationObserver(update).observe(regionPanel, { childList: true });
    subscribe(update);
    update();
    keepOffMap(box);
    return box;
  };
  return control;
}

export function initMapOverlays() {
  const legend = document.getElementById("legend");
  const countryPanel = document.getElementById("country-panel");
  const regionPanel = document.getElementById("selected-region");
  quickBar().addTo(map);
  mapTools().addTo(map);
  if (legend) legendControl(legend).addTo(map);
  if (countryPanel && regionPanel) countryCard(countryPanel, regionPanel).addTo(map);
  const source = document.querySelector(".map-overlay-source");
  if (source && !source.childElementCount) source.remove();
}
