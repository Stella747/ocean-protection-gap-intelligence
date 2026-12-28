// Entry point. Feature code lives in frontend/js/ as ES modules; this file
// only wires them together. To add a feature, create a module in js/ and add
// one import and one call here.
import { loadRegions } from "./js/regions.js";
import { PORTFOLIO_DEMO } from "./js/config.js";
import { loadEezAndCountries } from "./js/boundaries.js";
import { initUpload } from "./js/upload.js";
import "./js/state.js";
import { initFiltersPanel } from "./js/filtersPanel.js";
import { initNationalView } from "./js/nationalView.js";
import { initCountrySearch } from "./js/countrySearch.js";
import { initStatsPanel } from "./js/statsPanel.js";
import { initDataSources } from "./js/dataSources.js";
import { initProgress } from "./js/progress.js";
import { initWdpaFull } from "./js/wdpaFull.js";
import "./js/commands.js";
import { initGaps } from "./js/gaps.js";
import { initGapsPanel } from "./js/gapsPanel.js";
import { initLegend } from "./js/legend.js";
import { initSourcesPanel } from "./js/sourcesPanel.js";
import { initReveal } from "./js/reveal.js";
// The "Ask the map" chat panel (js/chatPanel.js, POST /api/chat) is no longer shown:
// the multi-agent assistant below is the one chat on the page (decision 30 Nov).
// chatPanel.js stays: the assistant reuses its runCommands().
import { initAgentsPanel } from "./js/agentsPanel.js";
import { initReportPanel } from "./js/reportPanel.js";
import { initCountryCompare } from "./js/countryCompare.js";
import { initOverlaps } from "./js/overlaps.js";
import { initMpatlasLayer } from "./js/mpatlasLayer.js";
import { initIsraLayer } from "./js/israLayer.js";
import { initFishingLayer } from "./js/fishingLayer.js";
import { initWellProtected } from "./js/wellProtected.js";
import { initTimeline } from "./js/timeline.js";
import { initPriorityPanel } from "./js/priorityPanel.js";
import { initTour } from "./js/tour.js";
import { initRegionBadge } from "./js/regionBadge.js";
import { initDrawArea } from "./js/drawArea.js";
import { initDataNotes } from "./js/dataNotes.js";
import { initGlossary } from "./js/glossary.js";
import { applyLinkState, initShareLink } from "./js/shareLink.js";
import { initTabsAndStart } from "./js/tabs.js";
import { initMapOverlays } from "./js/mapOverlays.js";
import { initDisplay } from "./js/display.js";
import { initContinentalRegions } from "./js/continentalRegions.js";

applyLinkState(); // first: a shared link sets the filters before the panels and layers start
initDisplay();
if (PORTFOLIO_DEMO) document.body.classList.add("portfolio-demo");

loadRegions();
initUpload();
initFiltersPanel();
initDataSources();
initProgress();
initWdpaFull();
initGaps();
initReveal();
initGapsPanel();
initLegend();
initOverlaps();
initDrawArea();
initDataNotes();
initGlossary();
initShareLink();

// Production-only modules depend on country, EEZ, agent, pressure, timeline or
// restricted-source artifacts that are deliberately absent from the public demo.
if (!PORTFOLIO_DEMO) {
  loadEezAndCountries();
  initNationalView();
  initCountrySearch();
  initStatsPanel();
  initAgentsPanel();
  initReportPanel();
  initCountryCompare();
  initMpatlasLayer();
  initIsraLayer();
  initFishingLayer();
  initWellProtected();
  initTimeline();
  initPriorityPanel();
  initTour();
  initRegionBadge();
  initContinentalRegions();
  initSourcesPanel();
}

// Layout last: every enabled panel above has found its mount by now.
initTabsAndStart();
initMapOverlays();
