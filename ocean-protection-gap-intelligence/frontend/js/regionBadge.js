// Region badge on the map (8 Dec). When a custom region has been defined (the chat's "the Pacific region
// covers the EEZs of Fiji, Papua New Guinea and the Solomon Islands" sets `regionName` and 2 or more
// `countries` in the filter state), a short label on the map names it and lists its countries, with a
// button to its combined figures (the Compare countries card).
//
// Why: the 8 Dec evaluation (map-user-defined-region) saw only the popup of the last country (the card for
// `country`) and no sign on the map that a named region existed; the combined figures are in another tab.
// The badge changes no filter and draws nothing on the map. All text goes in with textContent.
import { map } from "./map.js";
import { getFilters, subscribe } from "./state.js";
import { resolveCountry } from "./countries.js";

const MAX_NAMES = 6;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// The badge text for a filter state, or null when no custom region is defined.
export function badgeText(filters, nameOf = (code) => (resolveCountry(code) || {}).name || code) {
  const codes = Array.isArray(filters.countries) ? filters.countries : [];
  const name = String(filters.regionName || "").trim();
  if (!name || codes.length < 2) return null;
  const names = codes.map((c) => nameOf(c));
  const shown = names.slice(0, MAX_NAMES).join(", ");
  const more = names.length > MAX_NAMES ? ` and ${names.length - MAX_NAMES} more` : "";
  return `${name}: ${names.length} countries (${shown}${more})`;
}

export function initRegionBadge() {
  const badge = el("div", "region-badge");
  badge.setAttribute("role", "status");
  badge.hidden = true;
  const text = el("span", "region-badge-text");
  const figures = el("button", "link-button region-badge-figures", "Combined figures");
  figures.type = "button";
  figures.addEventListener("click", () => {
    window.dispatchEvent(new CustomEvent("showtab", { detail: { tab: "analyse", focus: "#compare-panel" } }));
  });
  badge.append(text, figures);
  map.getContainer().append(badge);
  if (window.L && L.DomEvent) {
    L.DomEvent.disableClickPropagation(badge);
    L.DomEvent.disableScrollPropagation(badge);
  }

  const render = (filters) => {
    const label = badgeText(filters);
    badge.hidden = label === null;
    text.textContent = label || "";
  };
  subscribe(render);
  render(getFilters());
}
