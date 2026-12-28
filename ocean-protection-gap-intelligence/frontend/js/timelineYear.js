// The protection timeline's year, shared by the timeline panel and the map layers that have
// designation years (wdpaFull.js, mpatlasLayer.js). Not part of the filter state: it is not
// saved, not in share links, and null means "all years" (the normal view).
//
// A layer shows a site in year Y when its designation year (status_yr) is known and not later
// than Y. A site with no recorded year is never placed on the timeline, so it is hidden while a
// year is chosen and shown again when the timeline is off. Only the sites whose visibility
// changes are restyled, so moving the slider by one step touches a few hundred shapes, not all.

export const HIDDEN_STYLE = { opacity: 0, fillOpacity: 0, weight: 0 };
export const YEAR_EVENT = "timelineyear";
export const MAP_EVENT = "timelinemap";

let current = null;

export function getTimelineYear() {
  return current;
}

// year: a whole year, or null for all years. Tells the layers through window "timelineyear".
export function setTimelineYear(year) {
  const next = Number.isInteger(year) ? year : null;
  if (next === current) return;
  current = next;
  window.dispatchEvent(new CustomEvent(YEAR_EVENT, { detail: { year: current } }));
}

// Pure rule: is a site designated in `siteYear` shown while the timeline is at `filterYear`?
export function visibleInYear(siteYear, filterYear) {
  if (filterYear === null || filterYear === undefined) return true;
  return Number.isInteger(siteYear) && siteYear <= filterYear;
}

// True when the loaded features carry the year field at all (layers built before 7 Dec do not).
export function featuresHaveYears(features) {
  const first = (features || []).find((f) => f && f.properties);
  return Boolean(first) && Object.prototype.hasOwnProperty.call(first.properties, "status_yr");
}

// Shows or hides the shapes of one L.geoJSON layer for `filterYear`. styleFor(feature) gives the
// shape's normal style. Returns { visible, total }.
export function applyYear(layer, filterYear, styleFor) {
  const active = filterYear !== null && filterYear !== undefined;
  let visible = 0;
  let total = 0;
  layer.eachLayer((shape) => {
    total += 1;
    const props = shape.feature && shape.feature.properties;
    const show = visibleInYear(props && props.status_yr, filterYear);
    if (show) visible += 1;
    const wasShown = shape._timelineShown !== false; // untouched shapes are shown
    const wasActive = shape._timelineActive === true;
    if (wasShown === show && wasActive === active) return;
    shape._timelineShown = show;
    shape._timelineActive = active;
    // styleFor(feature, active): while a year is applied the sites are drawn bolder, so the change is
    // visible from far out, where one site is about a pixel wide.
    shape.setStyle(show ? styleFor(shape.feature, active) : HIDDEN_STYLE);
  });
  return { visible, total };
}

// The bolder look of a site while a year is applied (same colour, heavier outline, stronger fill).
// keepFill: leave the fill alone (the MPAtlas layer shows its protection level by fill).
export function boosted(style, keepFill = false) {
  const heavier = { ...style, weight: Math.max(Number(style.weight) || 1, 1.5) + 0.5 };
  return keepFill ? heavier : { ...heavier, fillOpacity: Math.max(Number(style.fillOpacity) || 0, 0.5) };
}

// Tells the timeline panel what a map layer shows now: window "timelinemap", detail
// { layer, visible, total, hasYears }.
export function reportMapLayer(layerName, counts, hasYears) {
  window.dispatchEvent(new CustomEvent(MAP_EVENT, { detail: { layer: layerName, hasYears, ...counts } }));
}
