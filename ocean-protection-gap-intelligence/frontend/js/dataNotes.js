// Data notes (#data-notes): shows the data-quality counts from GET /quality/report
// (read only; the response shape of that endpoint is graded and is not changed).
// All text goes in with textContent. A missing or odd number is shown as
// "not available", never as 0. The counts describe the last data build; they say
// nothing about how important an area is.
import { API_BASE } from "./config.js";

const TITLE = "Data notes";
const UNAVAILABLE = "Data quality report not available.";
const SCOPE_NOTE =
  "Repeated record IDs only checks the ID column. It does not look for duplicate or overlapping shapes.";
const MEANING_NOTE =
  "These counts describe data quality from the last data build. They do not say how important an area is.";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// A count must be a finite whole number >= 0, otherwise it is not available.
function formatCount(value) {
  if (typeof value !== "number" || !Number.isInteger(value) || value < 0) return "not available";
  return value.toLocaleString("en");
}

// "2026-11-18T22:38:57+00:00" -> "2026-11-18"; anything else -> null.
function buildDate(value) {
  if (typeof value !== "string") return null;
  const day = value.slice(0, 10);
  return /^\d{4}-\d{2}-\d{2}$/.test(day) ? day : null;
}

function render(mount, report) {
  const list = el("ul", "breakdown-list");
  const lines = [
    `Records loaded: ${formatCount(report.expected_record_count)}`,
    `Repeated record IDs: ${formatCount(report.duplicate_record_count)}`,
    `Shapes flagged invalid by the build: ${formatCount(report.invalid_geometry_count)}`,
    `Records missing a required field: ${formatCount(report.missing_required_field_count)}`,
  ];
  for (const line of lines) list.appendChild(el("li", "", line));
  const day = buildDate(report.generated_at);
  const parts = [el("h2", "", TITLE), list, el("p", "hint", SCOPE_NOTE)];
  parts.push(el("p", "hint", day ? `${MEANING_NOTE} Data build: ${day}.` : MEANING_NOTE));
  mount.replaceChildren(...parts);
}

function renderUnavailable(mount) {
  mount.replaceChildren(el("h2", "", TITLE), el("p", "hint", UNAVAILABLE));
}

export async function initDataNotes() {
  const mount = document.getElementById("data-notes");
  if (!mount) return;
  try {
    const response = await fetch(`${API_BASE}/quality/report`);
    if (!response.ok) {
      renderUnavailable(mount);
      return;
    }
    const report = await response.json();
    if (!report || typeof report !== "object") {
      renderUnavailable(mount);
      return;
    }
    render(mount, report);
  } catch (error) {
    renderUnavailable(mount);
  }
}
