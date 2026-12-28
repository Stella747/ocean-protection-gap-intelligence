// "Reveal the gaps" (spec insights): while gaps mode is on and /gaps has drawn
// at least one gap, protected areas drop their fill (outline unchanged) and the
// gap pane fades in. Reads the filter state and the "gapsresult" event from
// gaps.js; writes no state and makes no request. Never throws.
//
// Rule: active exactly when gapsMode is on and the latest gapsresult for the
// current gapsMode|gapTypes|country key has status "ok". While a new result is
// pending, the previous dim is kept (no flicker on a filter change); turning
// gaps mode off clears it at once.
import { map } from "./map.js";
import { getFilters, subscribe } from "./state.js";
import { setProtectedDimmed } from "./layerStyles.js";
import { restyleRegions } from "./regions.js";

const PENDING_CLASS = "reveal-pending";

let lastKey = null;
let status = null; // null = no result yet for lastKey
let active = false;

function keyOf(filters) {
  return `${filters.gapsMode}|${filters.gapTypes.join(",")}|${filters.country}`;
}

function setPending(on) {
  const pane = map.getPane("gapsPane");
  if (pane) pane.classList.toggle(PENDING_CLASS, on);
}

function update() {
  try {
    const filters = getFilters();
    let next;
    if (!filters.gapsMode) {
      next = false;
      setPending(false);
    } else if (status === null) {
      next = active; // carry over while the new result is pending
      setPending(true);
    } else {
      next = status === "ok";
      setPending(false);
    }
    if (next === active) return;
    active = next;
    setProtectedDimmed(active);
    restyleRegions();
    window.dispatchEvent(new CustomEvent("revealchange", { detail: { active } }));
  } catch (err) {
    // The reveal is decoration: a failure must never break the map.
  }
}

function onState(filters) {
  const key = keyOf(filters);
  if (key !== lastKey) {
    lastKey = key;
    status = null;
  }
  update();
}

function onResult(event) {
  const detail = (event && event.detail) || {};
  status = typeof detail.status === "string" ? detail.status : "error";
  update();
}

export function initReveal() {
  try {
    lastKey = keyOf(getFilters());
    window.addEventListener("gapsresult", onResult);
    subscribe(onState);
    update();
  } catch (err) {
    // See update(): never throw into app.js.
  }
}
