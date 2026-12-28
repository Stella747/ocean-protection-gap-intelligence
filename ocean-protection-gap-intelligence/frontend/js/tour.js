// Guided tour: six steps that move the map and say one thing each, from the figures in GET /stats/story
// (scripts/build_story.py; "tour" facts) and the protection timeline. It starts only when asked: the
// "Take the 2-minute tour" line in Start here, or the button on the Where it matters most card (both
// send the window event "starttour"). Nothing is typed in: every number in a caption is looked up.
//
// The tour drives the page through the controls that already exist: map commands (the ones the chat
// uses), the filter state, and the Protection over time card (timelineControl). It does not restore the
// filters when it ends, except that the year is taken off the map so no site stays hidden. Esc or Exit
// closes it from any step; focus goes back to where it was.
// All text goes in with textContent.
import { API_BASE } from "./config.js";
import { map } from "./map.js";
import { executeCommand } from "./commands.js";
import { getFilters, setFilters } from "./state.js";
import { formatKm2, formatPct, timelineControl } from "./timeline.js";

export const STEP_COUNT = 6;
const NOT_BUILT = "The tour needs the story tables, which have not been built yet.";
const FAILED = "The tour could not load its figures. Please try again later.";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const have = (value) => value !== null && value !== undefined;

// The words of each step, from the story facts. Plain data, so the captions can be tested without a page.
// Returns [{ id, title, text, note }]; a fact that is missing gives a shorter sentence, never a made-up one.
export function buildSteps(story) {
  const t = (story && story.tour) || {};
  const q = (story && story.quadrants) || {};
  const gap = t.biggest_gap_country;
  const top = t.top_pressure_gap_country;
  const steps = [];

  steps.push({
    id: "growth",
    title: "Protection has grown quickly",
    text: have(t.world_from_pct) && have(t.world_to_pct)
      ? `In ${t.world_from_year}, ${formatPct(t.world_from_pct)} of the world's national waters were protected. By ${t.world_to_year}, ${formatPct(t.world_to_pct)}. Watch the protected areas fill in.`
      : "Protected areas have been designated year by year. Watch them fill in.",
    note: "Years are designation years, not the years protection began to be enforced. The map shows today's boundaries.",
  });

  steps.push({
    id: "gap",
    title: "Even so, large important areas are not covered",
    text: gap
      ? `${gap.name} has the largest important area with no protection found: ${formatKm2(gap.uncovered_important_km2)}${have(gap.pct_important_uncovered) ? ` (${formatPct(gap.pct_important_uncovered)} of its important area)` : ""}. Orange shows where.`
      : "Gaps mode shows important areas with no protection found, in orange.",
    note: "Important areas are EBSA, IMMA and KBA sites. Large seas give large areas.",
  });

  steps.push({
    id: "pressure",
    title: "Pressure and protection do not line up",
    text: have(t.high_pressure_low_protection_count) && have(q.low_protection_below_pct)
      ? `${t.high_pressure_low_protection_count} countries have high fishing pressure and under ${q.low_protection_below_pct}% of their waters protected. The dark cells show where fishing is heaviest.`
      : "The dark cells show where fishing is heaviest.",
    note: `Fishing pressure is AIS fishing hours for ${story && story.pressure_year ? story.pressure_year : "one year"} only. Small-scale fishing is under-represented.`,
  });

  steps.push({
    id: "spotlight",
    title: top ? `A closer look: ${top.name}` : "A closer look",
    text: top
      ? `${top.name} has ${top.pressure_level} fishing pressure and ${formatPct(top.pct_protected)} of its waters protected. ${formatKm2(top.uncovered_important_km2)} of its important area (${formatPct(top.pct_important_uncovered)}) has no protection found.`
      : "Click any country to see its figures.",
    note: "This is the high-pressure country with the largest uncovered important area. It is a starting point, not a recommendation.",
  });

  steps.push({
    id: "care",
    title: "Read the figures with care",
    text: have(t.world_undated_km2)
      ? `Pressure is one year, ranked in thirds across countries. About ${formatKm2(t.world_undated_km2)} of protected waters come from sites with no recorded year, so they are not on the timeline.`
      : "Pressure is one year, ranked in thirds across countries.",
    note: "Indicative findings only. Nothing here is a recommendation to protect an area.",
  });

  steps.push({
    id: "explore",
    title: "Explore on your own",
    text: "Open Where it matters most for the ranked lists, move the Protection over time slider, or ask the chat, for example: \"How has protection changed in Fiji since 2000?\"",
    note: "",
  });
  return steps;
}

function addDatasets(ids) {
  const current = getFilters().datasets;
  setFilters({ datasets: [...new Set([...current, ...ids])], overlap: "off" });
}

// What the map does on entering each step. Each uses the page's own controls; none draws anything itself.
const ACTIONS = {
  async growth() {
    await executeCommand({ action: "selectCountry", country: null });
    addDatasets(["MPA", "OECM"]);
    setFilters({ gapsMode: false });
    map.setView([20, 0], 2);
    if (!timelineControl.ready || !timelineControl.setYear(1990)) return;
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      timelineControl.setYear(2026); // no animation for people who ask for none
    } else {
      timelineControl.play();
    }
  },
  async gap(story) {
    timelineControl.off();
    const gap = story.tour && story.tour.biggest_gap_country;
    setFilters({ gapsMode: true });
    if (gap) await executeCommand({ action: "selectCountry", country: gap.iso3 });
  },
  async pressure() {
    timelineControl.off();
    await executeCommand({ action: "selectCountry", country: null });
    addDatasets(["GFW"]);
    setFilters({ gapsMode: false });
    map.setView([20, 0], 2);
  },
  async spotlight(story) {
    const top = story.tour && story.tour.top_pressure_gap_country;
    setFilters({ gapsMode: true });
    if (top) await executeCommand({ action: "selectCountry", country: top.iso3 });
  },
  async care() {},
  async explore() {},
};

let active = null; // the open tour, or null

export function closeTour() {
  if (!active) return;
  const { bar, opener, onKey } = active;
  active = null;
  timelineControl.off();
  document.removeEventListener("keydown", onKey, true);
  bar.remove();
  if (opener && document.contains(opener)) opener.focus();
}

export async function startTour() {
  if (active) return;
  const container = map.getContainer();
  const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;

  const bar = el("section", "tour-bar");
  bar.setAttribute("role", "dialog");
  bar.setAttribute("aria-label", "Guided tour");
  const counter = el("p", "tour-counter");
  const strip = el("div", "tour-strip");
  strip.setAttribute("aria-hidden", "true");
  const segments = Array.from({ length: STEP_COUNT }, () => strip.appendChild(el("span", "tour-segment")));
  const title = el("h3", "tour-title");
  title.tabIndex = -1;
  const text = el("p", "tour-text");
  text.setAttribute("role", "status");
  text.setAttribute("aria-live", "polite");
  const note = el("p", "tour-note hint");
  const back = el("button", "report-btn report-secondary", "Back");
  const next = el("button", "report-btn", "Next");
  const exit = el("button", "report-btn report-secondary", "Exit");
  for (const b of [back, next, exit]) b.type = "button";
  const buttons = el("div", "tour-buttons");
  buttons.append(back, next, exit);
  bar.append(counter, strip, title, text, note, buttons);
  container.append(bar);
  if (window.L && L.DomEvent) {
    L.DomEvent.disableClickPropagation(bar);
    L.DomEvent.disableScrollPropagation(bar);
  }

  const onKey = (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      closeTour();
    }
  };
  document.addEventListener("keydown", onKey, true);
  active = { bar, opener, onKey };
  exit.addEventListener("click", closeTour);

  title.textContent = "Loading the tour...";
  let story = null;
  try {
    const response = await fetch(`${API_BASE}/stats/story`);
    if (!response.ok) {
      title.textContent = response.status === 503 ? NOT_BUILT : FAILED;
      next.disabled = back.disabled = true;
      title.focus();
      return;
    }
    story = await response.json();
  } catch (error) {
    title.textContent = FAILED;
    next.disabled = back.disabled = true;
    title.focus();
    return;
  }
  if (!active || active.bar !== bar) return; // closed while loading

  const steps = buildSteps(story);
  let index = 0;
  let token = 0;

  async function show(i) {
    index = i;
    const mine = ++token;
    const step = steps[index];
    counter.textContent = `Guided tour, step ${index + 1} of ${steps.length}`;
    segments.forEach((s, n) => s.classList.toggle("tour-done", n <= index));
    title.textContent = step.title;
    text.textContent = step.text;
    note.textContent = step.note;
    note.hidden = !step.note;
    back.disabled = index === 0;
    next.textContent = index === steps.length - 1 ? "Finish" : "Next";
    title.focus();
    try {
      await ACTIONS[step.id](story);
    } catch (error) {
      console.warn("tour step failed", step.id, error);
    }
    if (mine !== token) return; // a newer step took over
    if (step.id === "explore") {
      const panel = document.getElementById("priority-panel");
      if (panel) panel.scrollIntoView({ block: "start", behavior: "smooth" });
    }
  }

  back.addEventListener("click", () => {
    if (index > 0) show(index - 1);
  });
  next.addEventListener("click", () => {
    if (index < steps.length - 1) show(index + 1);
    else closeTour();
  });
  show(0);
}

export function initTour() {
  window.addEventListener("starttour", () => {
    startTour();
  });
}
