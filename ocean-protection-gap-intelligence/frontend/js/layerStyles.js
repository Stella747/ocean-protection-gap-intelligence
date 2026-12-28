// Per-dataset styles for the regions layer, with the region_type fallback.
//
// Each dataset differs from the others by colour AND by outline pattern, so
// colour is never the only signal.
//
// Colours (changed 23 Nov at the user's request): every dataset and both map
// outlines get a clearly different hue, so no two can be mistaken for each other
// (before, WDPA and MPATLAS were both green and EBSA, IMMA and the EEZ were all
// blue). This replaces the earlier "green protected, blue important" families.
// Chosen by a search that maximised the smallest CIEDE2000 difference between any
// two of these colours and the reserved ones below (about 20 or more is clearly
// different; the old set had pairs at 5 to 6). Closest pairs now: GFW vs the
// national view's #d35400 (17.5), ISRA vs upload #8e44ad (18.7), MPATLAS vs GFW
// (19.8).
//
// Contrast of each outline colour (WCAG 2.x) against the standard OSM Carto
// tile colours as assumed here: water #aad3df, land #f2efe9. Required: >= 3:1
// against water.
//   WDPA     #007a3d green       water 3.40  land 4.75
//   MPATLAS  #7a4a1e brown       water 4.63  land 6.48
//   EBSA     #1565c0 blue        water 3.58  land 5.01
//   IMMA     #6a6a00 olive       water 3.56  land 4.98
//   KBA      #111111 black       water 11.77 land 16.45
//   ISRA     #311b92 indigo      water 7.69  land 10.75
//   GFW      #b71c1c red         water 4.10  land 5.72
//   (boundaries.js) country borders #7f8c8d grey, EEZ #006d77 dark teal
// Reserved for other layers (not used here): gaps #a3157f (gaps.js), national
// view highlight #e67e22 / #d35400 (nationalView.js), upload #8e44ad (upload.js).
//
// Outline per dataset, all different from each other and from the EEZ "6 4"
// (Requirement 1.6: never colour alone):
//   WDPA solid 1 (as before) | GFW solid 2.5 (heavier) | MPATLAS dotted "1 4"
//   EBSA short dash "3 3" | IMMA dash-dot "10 3 2 3" | KBA long dash "14 4"
//   ISRA dash-dot-dot "8 3 1 3 1 3"

export const REGION_TYPE_COLORS = {
  protected_area: "#007a3d",
  important_area: "#1565c0",
  pressure: "#b71c1c",
};

const FALLBACK_COLOR = "#555";
const FILL_OPACITY = 0.3;

// Reveal the gaps (spec insights, Decision 3): while gaps are shown, protected
// areas keep their outline and only their fill drops to this opacity. Any
// outline opacity below 1 fails 3:1 against OSM water, so outlines never change.
export const PROTECTED_DIM_FILL = 0.1;
let protectedDimmed = false;

export function setProtectedDimmed(on) {
  protectedDimmed = !!on;
}

export function isProtectedDimmed() {
  return protectedDimmed;
}

const PROTECTED_IDS = ["WDPA", "MPA", "OECM", "MPATLAS"];

function isProtected(props) {
  const known = DATASET_STYLES[props.dataset];
  if (known) return PROTECTED_IDS.includes(props.dataset);
  return props.region_type === "protected_area";
}

// MPA and OECM (26 Nov) are the two map layers of WDPA. MPA keeps the WDPA look. OECM #500018
// maroon, dash "6 2 2 2": chosen by the same CIEDE2000 search; closest colour GFW at 23.8 (more
// than any existing pair), contrast water 9.67, land 13.51. WDPA stays for /regions features.
export const DATASET_STYLES = {
  MPA: { label: "Marine protected areas", color: "#007a3d", weight: 1, dashArray: null, fillOpacity: FILL_OPACITY },
  OECM: { label: "Other effective area-based conservation measures", color: "#500018", weight: 1.5, dashArray: "6 2 2 2", fillOpacity: FILL_OPACITY },
  WDPA: { label: "WDPA protected areas", color: "#007a3d", weight: 1, dashArray: null, fillOpacity: FILL_OPACITY },
  MPATLAS: { label: "MPAtlas protected areas", color: "#7a4a1e", weight: 1.5, dashArray: "1 4", fillOpacity: FILL_OPACITY },
  EBSA: { label: "EBSA important areas", color: "#1565c0", weight: 1.5, dashArray: "3 3", fillOpacity: FILL_OPACITY },
  IMMA: { label: "IMMA important areas", color: "#6a6a00", weight: 1.5, dashArray: "10 3 2 3", fillOpacity: FILL_OPACITY },
  KBA: { label: "KBA important areas", color: "#111111", weight: 1.5, dashArray: "14 4", fillOpacity: FILL_OPACITY },
  ISRA: { label: "ISRA important areas", color: "#311b92", weight: 1.5, dashArray: "8 3 1 3 1 3", fillOpacity: FILL_OPACITY },
  GFW: { label: "GFW pressured areas", color: "#b71c1c", weight: 2.5, dashArray: null, fillOpacity: FILL_OPACITY },
};

// Leaflet path style for a region's properties. Unknown datasets (UPLOADED,
// others) get the region_type colour, solid, as before.
export function styleForFeature(properties) {
  const props = properties ?? {};
  const known = DATASET_STYLES[props.dataset];
  let style;
  if (known) {
    const { label, ...rest } = known;
    if (rest.dashArray === null) delete rest.dashArray;
    style = rest;
  } else {
    style = {
      color: REGION_TYPE_COLORS[props.region_type] ?? FALLBACK_COLOR,
      weight: 1,
      fillOpacity: FILL_OPACITY,
    };
  }
  if (protectedDimmed && isProtected(props)) style.fillOpacity = PROTECTED_DIM_FILL;
  return style;
}
