// Same-origin in production (frontend and API served by the same backend
// container). Falls back to the separate dev backend port only when this
// page itself is being served from the `npx serve frontend -l 3000` dev
// server.
export const API_BASE = window.location.port === "3000" ? "http://localhost:8000" : "";

// This public repository intentionally runs with synthetic polygons and no
// restricted competition data or private AWS services.
export const PORTFOLIO_DEMO = true;