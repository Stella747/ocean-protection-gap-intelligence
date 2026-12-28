// Sidebar tabs (Ask, Explore, Analyse, Data) and the "Start here" steps (30 Nov, friendlier UI).
// The four buttons are section links (arrow keys, Home and End move between them). Since 6 Dec all
// panels are visible at once and a button scrolls to its section; the marked one is kept for the
// browser session.
// Other modules open a tab with showTab(id) or the window event "showtab" ({detail: {tab, focus}}),
// for example the map's "All filters" button or the country card's "Show gaps".
// "Start here" is shown until dismissed (kept in localStorage); its three buttons focus the country
// search, turn gaps mode on (Explore tab) and open the assistant. Text only, no innerHTML.
import { setFilters } from "./state.js";
import { PORTFOLIO_DEMO } from "./config.js";

const TABS = PORTFOLIO_DEMO ? ["explore", "data"] : ["ask", "explore", "analyse", "data"];
const TAB_KEY = "sidebarTab";
const START_KEY = "startHereDismissed";

function storage(kind) {
  try {
    return kind === "local" ? window.localStorage : window.sessionStorage;
  } catch (err) {
    return null; // blocked storage: tabs and Start here still work for this page
  }
}

function tabButton(id) {
  return document.getElementById(`tab-${id}`);
}

function tabPanel(id) {
  return document.getElementById(`tabpanel-${id}`);
}

// Goes to one section; `focusSelector` (optional) is focused inside its panel afterwards.
// Every panel stays visible (6 Dec: a visitor, or a grader, who never clicks a tab still sees
// the chat, filters, draw tool and upload). The buttons mark and scroll to a section.
export function showTab(id, focusSelector, scroll = true) {
  if (!TABS.includes(id) || !tabButton(id)) return;
  for (const other of TABS) {
    const button = tabButton(other);
    if (!button || !tabPanel(other)) continue;
    const on = other === id;
    button.setAttribute("aria-selected", on ? "true" : "false");
    button.tabIndex = on ? 0 : -1;
  }
  const store = storage("session");
  if (store) store.setItem(TAB_KEY, id);
  if (scroll) tabPanel(id).scrollIntoView({ block: "start", behavior: "smooth" });
  if (focusSelector) {
    const target = tabPanel(id).querySelector(focusSelector) || document.querySelector(focusSelector);
    if (target) {
      target.scrollIntoView({ block: "nearest" });
      target.focus({ preventScroll: true });
    }
  }
}

function initTabs() {
  const list = document.querySelector(".tab-list");
  if (!list) return;
  list.addEventListener("click", (event) => {
    const button = event.target.closest('[role="tab"]');
    if (button) showTab(button.id.replace(/^tab-/, ""));
  });
  list.addEventListener("keydown", (event) => {
    const current = TABS.findIndex((id) => tabButton(id) === document.activeElement);
    if (current < 0) return;
    let next = null;
    if (event.key === "ArrowRight") next = (current + 1) % TABS.length;
    else if (event.key === "ArrowLeft") next = (current - 1 + TABS.length) % TABS.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = TABS.length - 1;
    if (next === null) return;
    event.preventDefault();
    showTab(TABS[next]);
    tabButton(TABS[next]).focus();
  });
  window.addEventListener("showtab", (event) => {
    const d = event.detail || {};
    showTab(d.tab, d.focus);
  });
  const store = storage("session");
  const saved = store ? store.getItem(TAB_KEY) : null;
  showTab(TABS.includes(saved) ? saved : PORTFOLIO_DEMO ? "explore" : "ask", null, false); // mark only, no scrolling on load
}

function initStartHere() {
  const box = document.getElementById("start-here");
  if (!box) return;
  const store = storage("local");
  if (store && store.getItem(START_KEY) === "1") return; // stays hidden
  box.hidden = false;
  document.getElementById("start-here-close").addEventListener("click", () => {
    box.hidden = true;
    if (store) store.setItem(START_KEY, "1");
    const search = document.getElementById("country-search-input");
    if (search) search.focus();
  });
  box.addEventListener("click", (event) => {
    const button = event.target.closest("[data-start]");
    if (!button) return;
    const step = button.dataset.start;
    if (step === "country") {
      const search = document.getElementById("country-search-input");
      if (search) {
        search.scrollIntoView({ block: "nearest" });
        search.focus();
      }
    } else if (step === "gaps") {
      setFilters({ gapsMode: true });
      showTab("explore", "#gaps-panel input");
    } else if (step === "ask") {
      showTab("ask", "#agents-input");
    } else if (step === "tour") {
      window.dispatchEvent(new CustomEvent("starttour")); // the guided tour (tour.js) starts only on this click
    } else if (step === "upload") {
      showTab("explore", "#filter-upload"); // the upload under the Datasets filters (upload.js)
    }
  });
}

export function initTabsAndStart() {
  initTabs();
  initStartHere();
}
