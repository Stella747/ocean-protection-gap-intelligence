// Status line under the page title (#build-status): "Status: Week 1-N requirements
// implemented" and a progress bar filled N of 6. The facts come only from
// frontend/requirements-status.json, which the team keeps up to date (a week counts
// as implemented only when it is published and every requirement in it is done;
// "Week 1-N" needs weeks 1 to N all done). Nothing is guessed here: if the file
// cannot be read, the line says the status is not available and no bar is drawn.
// All text goes in with textContent.
const STATUS_URL = "requirements-status.json";
const UNAVAILABLE = "Status: not available";

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Returns the checked list of weeks, or null when the file is not usable.
function readWeeks(data) {
  if (!data || typeof data !== "object") return null;
  const total = data.total_weeks;
  if (!Number.isInteger(total) || total < 1 || !Array.isArray(data.weeks)) return null;
  const byWeek = new Map();
  for (const entry of data.weeks) {
    if (!entry || !Number.isInteger(entry.week) || entry.week < 1 || entry.week > total) return null;
    if (typeof entry.published !== "boolean" || !Array.isArray(entry.requirements)) return null;
    if (entry.requirements.some((r) => !r || typeof r.done !== "boolean")) return null;
    byWeek.set(entry.week, entry);
  }
  return { total, byWeek };
}

// Largest N such that weeks 1..N are all published and fully done.
function weeksImplemented({ total, byWeek }) {
  let through = 0;
  for (let week = 1; week <= total; week++) {
    const entry = byWeek.get(week);
    if (!entry || !entry.published || !entry.requirements.every((r) => r.done)) break;
    through = week;
  }
  return through;
}

function statusText(through) {
  if (through === 0) return "Status: no week fully implemented yet";
  if (through === 1) return "Status: Week 1 requirements implemented";
  return `Status: Week 1-${through} requirements implemented`;
}

// One line about the first week that is not finished yet.
function nextText({ total, byWeek }, through) {
  const week = through + 1;
  if (week > total) return null;
  const entry = byWeek.get(week);
  if (!entry || !entry.published) return `Week ${week}: requirements not published yet`;
  const open = entry.requirements.filter((r) => !r.done).length;
  return `Week ${week}: ${open} of ${entry.requirements.length} requirements still open`;
}

function buildBar(through, total) {
  const bar = el("div", "build-progress");
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-label", "Weeks with all requirements implemented");
  bar.setAttribute("aria-valuemin", "0");
  bar.setAttribute("aria-valuemax", String(total));
  bar.setAttribute("aria-valuenow", String(through));
  bar.setAttribute("aria-valuetext", `${through} of ${total} weeks`);
  const fill = el("div", "build-progress-fill");
  fill.style.width = `${Math.round((through / total) * 100)}%`;
  bar.appendChild(fill);
  return bar;
}

function renderUnavailable(mount) {
  mount.replaceChildren(el("p", "subtitle", UNAVAILABLE));
}

export async function initProgress() {
  const mount = document.getElementById("build-status");
  if (!mount) return;
  try {
    const response = await fetch(STATUS_URL, { cache: "no-store" });
    if (!response.ok) {
      renderUnavailable(mount);
      return;
    }
    const weeks = readWeeks(await response.json());
    if (!weeks) {
      renderUnavailable(mount);
      return;
    }
    const through = weeksImplemented(weeks);
    const row = el("div", "build-progress-row");
    row.append(buildBar(through, weeks.total), el("span", "build-progress-label", `${through} of ${weeks.total} weeks`));
    const parts = [el("p", "subtitle", statusText(through)), row];
    const next = nextText(weeks, through);
    if (next) parts.push(el("p", "build-progress-next", next));
    mount.replaceChildren(...parts);
  } catch (error) {
    renderUnavailable(mount);
  }
}
