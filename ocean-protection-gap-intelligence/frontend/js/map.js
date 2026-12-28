// Shared Leaflet map (whole-world initial view) and OpenStreetMap base tiles.
// Other modules import `map` and add their layers to it.
// Zoom buttons: Leaflet's default zoom-out label is a Unicode minus sign, so a tool or person
// looking for "-" did not find the button (3 Dec evaluation, map-zoom: "click by text" on "-"
// timed out). Same control with a plain "-" and explicit titles (also the accessible names).
export const map = L.map("map", { zoomControl: false }).setView([20, 0], 2);
L.control.zoom({ zoomInText: "+", zoomInTitle: "Zoom in", zoomOutText: "-", zoomOutTitle: "Zoom out" }).addTo(map);
L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  attribution: "&copy; OpenStreetMap contributors",
  maxZoom: 18,
}).addTo(map);
