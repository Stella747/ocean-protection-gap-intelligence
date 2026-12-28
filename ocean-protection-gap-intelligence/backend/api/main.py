"""Reference implementation of the backend data-ingestion-quality endpoint
contract (see challenge-platform/09_backend_endpoint_contract.md).

Run with:
    .venv\\Scripts\\python.exe -m uvicorn backend.api.main:app --reload --port 8000

Requires data/processed/ground_truth.json to exist, build it first with
`python scripts/build_ground_truth.py`.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.api.routes import chat as chat_route
from backend.api.routes import glossary as glossary_route
from backend.api.routes import overlaps as overlaps_route
from backend.api.routes import area as area_route
from backend.api.routes import report as report_route
from backend.api.routes import agents as agents_route
from backend.api.routes import fishing as fishing_route
from backend.api.routes import geo_regions as geo_regions_route
from backend.api.routes import timeline as timeline_route
from backend.api.routes import story as story_route
from backend.api.routes import (
    countries, country_stats, eez, gaps, health, layers, quality, regions, sources, stats, upload,
)

app = FastAPI(
    title="WWF GDSC Reference Backend",
    description=(
        "Reference/example implementation of the required data-ingestion-quality "
        "endpoint contract for the GDSC hackathon backend."
    ),
    version="0.1.0",
)

# Demo-only: lets the static frontend demo (served from a different origin,
# e.g. localhost:3000) call this backend (localhost:8000) directly from the
# browser. Real participant submissions decide their own CORS policy.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(countries.router)
app.include_router(stats.router)
app.include_router(quality.router)
app.include_router(regions.router)
app.include_router(upload.router)
app.include_router(eez.router)
app.include_router(country_stats.router)
app.include_router(gaps.router)
app.include_router(sources.router)
app.include_router(chat_route.router)
app.include_router(report_route.router)
app.include_router(layers.router)
app.include_router(glossary_route.router)
app.include_router(overlaps_route.router)
app.include_router(area_route.router)
app.include_router(agents_route.router)       # POST /agents/ask (multi-agent assistant)
app.include_router(fishing_route.router)      # GET /layers/fishing (GFW fishing pressure cells)
app.include_router(geo_regions_route.router)  # /geo-regions (UN regions and sea areas)
app.include_router(timeline_route.router)     # GET /stats/timeline (protection by year)
app.include_router(story_route.router)        # GET /stats/story (priority, movers, tour facts)


@app.on_event("startup")
def _warm_agent_data() -> None:
    """Load the agents' datasets (incl. the ~25 s KBA species workbook) and the
    overlap index in the background, so the first question doesn't pay for
    them. Runs in a thread so startup and the /health check ECS relies on are
    not delayed; missing data is reported by the agents themselves.

    Opt-in (AGENTS_WARM=1): the deployed task has 512 MB (see regions.py), and
    holding the agents' tables from startup would compete with /regions."""
    import os
    import threading

    if os.environ.get("AGENTS_WARM") != "1":
        return

    def _warm() -> None:
        try:
            from backend.agents.data_collection import load_all
            from backend.agents.spatial_analysis import overlap_index

            load_all()
            overlap_index()
        except Exception:  # noqa: BLE001 - best effort; never blocks startup
            pass

    threading.Thread(target=_warm, daemon=True, name="warm-agents").start()

# Serve the static reference frontend (frontend/) from the same origin, so a
# single deployed container can host both API and UI with no CORS/base-URL
# configuration needed. Mounted last so it never shadows the API routes
# above. Only mounted if the directory is actually present (e.g. not during
# unit tests that import this module without the frontend checked out).
FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


class RevalidatingStaticFiles(StaticFiles):
    """StaticFiles with `Cache-Control: no-cache`: the browser keeps its copy but asks the
    server (ETag / Last-Modified, a cheap 304) before every use. Without it, browsers kept
    old ES modules (js/*.js imports) after a release, so new frontend code did not run."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


if FRONTEND_DIR.is_dir():
    app.mount("/", RevalidatingStaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
