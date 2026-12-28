# Ocean Protection Gap Intelligence

![Ocean Protection Gap Intelligence](assets/hero.png)

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.104-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![AWS](https://img.shields.io/badge/AWS-Bedrock%20%7C%20ECS%20%7C%20S3-232F3E?logo=amazonaws)](https://aws.amazon.com/)
[![License: MIT](https://img.shields.io/badge/Code-MIT-0a7e78.svg)](LICENSE)

A recruiter-facing source edition of a geospatial decision-support application for exploring marine protection, ecologically important areas, indicative protection gaps, and grounded natural-language analysis.

> **Public data guarantee:** this repository contains no competition, client, restricted-source, production AWS, or private data. The runnable demo is generated from six fabricated polygons under `tutorials/sample_data`.

## Why I built it

Marine evidence is fragmented across protected-area records, biodiversity layers, fishing-pressure indicators, and national marine boundaries. The original application brought those signals into one map so analysts could inspect evidence, reveal gaps, compare places, produce reports, and ask questions without losing sight of the underlying figures and caveats.

This public edition preserves the engineering architecture and representative analytical workflow while replacing every original runtime dataset with transparent synthetic data.

## What the public demo shows

- A modular FastAPI backend and same-origin JavaScript frontend
- GeoParquet-backed geospatial APIs
- Protected and important-area layers generated from toy GeoJSON
- Computed gap geometry using polygon difference
- Dataset filters, legends, details, overlaps, drawing tools, uploads, and share links
- Explicit synthetic-data and responsible-interpretation notices
- AI and private AWS integrations disabled by default

Features that require country boundaries, fishing pressure, source-specific licensed layers, timelines, or agent precomputes are intentionally not populated in this public demo.

## Architecture

![Application architecture](assets/architecture.svg)

The production version used an offline data pipeline, configuration-driven methodology, FastAPI analytical services, deterministic query tools, optional Amazon Bedrock explanation, numerical grounding, a modular Leaflet interface, and a CodeBuild → ECR → ECS delivery path.

## Technology stack

| Layer | Technology |
|---|---|
| Backend | Python 3.12, FastAPI, Pydantic, Uvicorn |
| Geospatial | GeoPandas, Shapely, PyProj, PyArrow, GeoParquet, GeoJSON |
| Frontend | JavaScript ES modules, Leaflet, HTML, CSS |
| AI design | Deterministic query tools, optional Amazon Bedrock, guardrails, grounding and fallback |
| Cloud design | Docker, Amazon S3, CodeBuild, ECR, ECS |
| Quality | Pytest, API smoke checks, ontology checks, guardrail checks, browser interaction checks |

## Quick start

### Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe scripts\run_portfolio_demo.py
```

### macOS or Linux

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -r backend/requirements.txt
./.venv/bin/python scripts/run_portfolio_demo.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000).

The runner rebuilds `.portfolio-runtime` from the toy files on every start. Nothing under production-style `data/processed` is required or created.

### Useful API checks

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/releases
Invoke-RestMethod "http://127.0.0.1:8000/regions?week=1&limit=20"
Invoke-RestMethod http://127.0.0.1:8000/layers/wdpa
Invoke-RestMethod "http://127.0.0.1:8000/gaps?week=1&limit=20"
Invoke-RestMethod http://127.0.0.1:8000/stats/summary
```

Expected demo totals: six regions, two protected polygons, four important-area polygons, and four computed gap features.

## Docker

```bash
docker build -t ocean-protection-gap-intelligence .
docker run --rm -p 8080:8080 ocean-protection-gap-intelligence
```

Then open [http://127.0.0.1:8080](http://127.0.0.1:8080).

## Engineering highlights from the full project

- Built a cumulative, registry-driven pipeline spanning protected areas, important marine areas, pressure indicators, protection levels, and EEZ context.
- Processed a recorded 34,875-row weekly snapshot while preserving source identity and methodology.
- Reduced a geometry-loading path that exceeded 525 MB to measured request peaks of approximately 275–416 MB, enabling operation within a 512 MB ECS task.
- Designed a hybrid assistant in which deterministic tools own the facts and Bedrock improves explanation; unsupported or unavailable AI responses fall back to rules.
- Added numerical grounding after a model transformed 0.93 into 93%, while retaining support for legitimate rounding.
- Reached later recorded milestones above 1,000 passing automated tests, alongside API, ontology, guardrail, browser and live-deployment checks.

Historical figures above come from project release records and are not recomputed by the six-polygon portfolio demo.

## Key design decisions

### Offline spatial processing

Expensive union, intersection, gap and country-statistic work was moved into repeatable builders. Runtime services read compact processed artifacts rather than recomputing every result during a request.

### Grounded AI rather than free-form AI

Natural-language responses were layered over deterministic tools. Guardrails run before model calls, generated numbers are compared with tool output, map actions are allow-listed, and deterministic rules keep the service useful when the model is unavailable or untrusted.

### Explicit uncertainty

A gap means that no protection was found in the configured source data. It is an analytical signal, not a recommendation to protect an area. The product keeps that caveat visible.

### Data licences shape architecture

The full project used sources with different redistribution terms. This public edition therefore distributes source code and fabricated sample geometry only. See [ATTRIBUTION.md](ATTRIBUTION.md) and [NOTICE.md](NOTICE.md).

## Repository map

```text
backend/                    FastAPI routes, services, analytical tools and tests
frontend/                   Leaflet interface and ES modules
scripts/                    Offline builders, checks and public demo runner
tutorials/sample_data/      Six fabricated GeoJSON polygons
assets/                     Original portfolio graphics
docs/                       Recruiter-facing technical case study
Dockerfile                  Synthetic-demo container
.env.example                Safe local defaults; no credentials
```

## Responsible-use and security notes

This is an educational portfolio application, not an official conservation recommendation system. The public demo:

- uses fabricated data;
- disables Bedrock and production chat agents;
- includes no credentials or cloud resource identifiers;
- is not designed for sensitive uploads or production authentication;
- should be reviewed before any internet-facing deployment.

See [SECURITY.md](SECURITY.md).

## My contribution

I worked across the end-to-end application: data ingestion and schemas, geospatial analysis, FastAPI services, map interactions, grounded-AI behaviour, testing, performance investigation, AWS delivery, and product documentation. The most valuable learning came from resolving real integration failures rather than only implementing the happy path.

## Further reading

- [Technical case study](docs/PROJECT_JOURNEY.md)
- [Data and software notice](NOTICE.md)
- [Attribution](ATTRIBUTION.md)
- [Security policy](SECURITY.md)

## Licence

Original source code in this public portfolio edition is available under the [MIT License](LICENSE). Third-party datasets, services, trademarks and source materials are not covered by that licence and are not redistributed here.
