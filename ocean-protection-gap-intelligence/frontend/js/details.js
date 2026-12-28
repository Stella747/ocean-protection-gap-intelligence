// Region details panel, shared by the regions layer and the upload layer.
// Built with textContent, never innerHTML: names come from the datasets and
// from user uploads, so they must be shown as text, not parsed as HTML.
import { clearSelectedRegion, setSelectedRegion } from "./selection.js";

export function showRegionDetails(props) {
  const panel = document.getElementById("selected-region");
  const heading = document.createElement("h3");
  heading.textContent = props.name ?? "(unnamed region)";

  const list = document.createElement("dl");
  const rows = [
    ["Dataset", props.dataset ?? "-"],
    ["Category", props.region_type ?? "-"],
    ["ISO3", props.iso3 ?? "-"],
    ["Area (km2)", props.area_km2 ? Number(props.area_km2).toLocaleString() : "-"],
  ];
  for (const [label, value] of rows) {
    const term = document.createElement("dt");
    term.textContent = label;
    const detail = document.createElement("dd");
    detail.textContent = String(value);
    list.append(term, detail);
  }
  const nodes = [heading, list];
  // Remember this region for the chat (six public fields; uploads are ignored, see selection.js).
  const chosen = setSelectedRegion(props);
  if (chosen) {
    const note = document.createElement("p");
    note.className = "selected-for-chat";
    note.setAttribute("role", "status");
    const text = document.createElement("span");
    text.textContent = `Selected for chat: ${chosen.name} (${chosen.dataset}).`;
    const clear = document.createElement("button");
    clear.type = "button";
    clear.className = "link-button";
    clear.textContent = "Clear selected region";
    clear.addEventListener("click", () => {
      clearSelectedRegion();
      note.textContent = "Selected region cleared.";
    });
    note.append(text, " ", clear);
    nodes.push(note);
  }
  panel.replaceChildren(...nodes);
}

// A click on the map where nothing is (open ocean outside every EEZ and every drawn region):
// say so instead of doing nothing (5 Dec evaluation, map-region-clickable: "no panel appeared").
export function showNothingHere(latlng) {
  clearSelectedRegion();
  const panel = document.getElementById("selected-region");
  const heading = document.createElement("h3");
  heading.textContent = "Open ocean";
  const text = document.createElement("p");
  text.className = "hint";
  const where = latlng ? ` (${latlng.lat.toFixed(2)}, ${latlng.lng.toFixed(2)})` : "";
  text.textContent = `Nothing here${where}: outside every country's waters (EEZ) and the important areas drawn now. ` +
    "Click a country, its waters or a coloured area for its details.";
  // 7 Dec evaluation, map-region-clickable: two blind clicks both hit open ocean and the run ended there.
  // Offer the way to a country straight from the message.
  const find = document.createElement("button");
  find.type = "button";
  find.className = "link-button";
  find.textContent = "Find a country";
  find.addEventListener("click", () => {
    const input = document.getElementById("country-search-input");
    if (input) input.focus();
  });
  const help = document.createElement("p");
  help.className = "hint";
  help.append("Or type a country name: ", find);
  panel.replaceChildren(heading, text, help);
}

// Gap details (same panel). textContent only, like showRegionDetails.
export function showGapDetails(props) {
  clearSelectedRegion(); // the panel no longer shows the region the chat would talk about
  const panel = document.getElementById("selected-region");
  const heading = document.createElement("h3");
  heading.textContent = props.name ?? "(unnamed area)";

  const number = (value, digits) =>
    value === null || value === undefined || value === "" || Number.isNaN(Number(value))
      ? "-"
      : Number(value).toLocaleString(undefined, { maximumFractionDigits: digits });
  const pct = Number(props.pct_unprotected);
  const rows = [
    ["Dataset", props.dataset ?? "-"],
    ["ISO3", props.iso3 ?? "-"],
    ["Area (km2)", number(props.area_km2, 0)],
    ["Gap (km2)", number(props.gap_km2, 0)],
    ["Unprotected", props.pct_unprotected == null || Number.isNaN(pct) ? "-" : `${pct.toFixed(1)}%`],
  ];
  const list = document.createElement("dl");
  for (const [label, value] of rows) {
    const term = document.createElement("dt");
    term.textContent = label;
    const detail = document.createElement("dd");
    detail.textContent = String(value);
    list.append(term, detail);
  }
  panel.replaceChildren(heading, list);
}
