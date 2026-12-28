# Technical case study

## From fragmented marine evidence to grounded decision support

The project began as a map and evolved into a full-stack geospatial application combining offline spatial processing, interactive analysis, grounded natural-language workflows, cloud deployment, and layered quality controls.

## The engineering journey

### Establish a stable foundation

The first milestone created a modular repository, common geospatial schema, dataset registry, source-specific loaders, stable API contracts, and country/EEZ map interactions. Separating ingestion from runtime delivery made later weekly expansion possible without rewriting the application.

### Turn source layers into analysis

The application moved beyond display by calculating protection gaps, overlaps, country statistics, drawn-area summaries and priority indicators. Deterministic analytical tools became the shared layer used by APIs, map actions and natural-language answers.

### Operate under a 512 MB limit

Loading a complete geometry snapshot exceeded 525 MB and terminated cloud tasks. The response was architectural: cache attributes separately, sample before geometry reads, use view bounding boxes, simplify according to zoom, cancel stale requests and limit concurrent heavy work. Recorded request peaks fell to approximately 275–416 MB depending on layer and limit.

### Add AI without surrendering factual control

The assistant began with deterministic rules and later used Amazon Bedrock for clearer language. Tool results remained authoritative. Input guardrails, numerical grounding, output checks, allow-listed map actions, token budgets and rules fallback reduced model and operational risk.

A model comparison exposed a concrete failure when 0.93 became 93%. The grounding layer rejected it. Grounding was then refined to accept legitimate scale words and rounding without allowing unsupported figures.

### Improve through evaluation

The interface was reorganised around Ask, Explore, Analyse and Data. Guided onboarding, legends, consolidated evidence cards, reports and example questions reduced the distance between data and interpretation. Automated regression cases were combined with API smoke tests, ontology checks, guardrail checks, browser interactions and live release verification.

## Production architecture

1. Source-specific loaders mapped heterogeneous records into a common GeoParquet schema.
2. Offline builders produced cumulative releases, manifests, quality evidence, gaps, country statistics and map layers.
3. FastAPI served analytical APIs and the static frontend from one container.
4. Deterministic query tools supplied figures and map actions.
5. Amazon Bedrock optionally converted tool output into clearer prose.
6. Grounding and guardrails determined whether generated output could be returned.
7. S3, CodeBuild, ECR and ECS provided the deployment path.

## Selected achievements

| Area | Recorded result |
|---|---:|
| Complete weekly snapshot | 34,875 records |
| Protected-area records | 17,994 |
| KBA source records | 16,222 |
| Duplicate records | 0 |
| Missing required fields | 0 |
| Geometries flagged invalid | 93 |
| Later automated-test milestones | More than 1,000 passing |
| Requirement-derived chat cases | 104/104 on two endpoints |
| ECS task budget | 512 MB |
| Measured optimised request peaks | Approximately 275–416 MB |

These figures describe the full learning project and come from its release records. This public repository runs on six fabricated polygons and makes no claim to reproduce those source datasets.

## Challenges and responses

| Challenge | Response |
|---|---|
| Heterogeneous source schemas | Registry, canonical schema, loader boundary and configuration-driven definitions |
| Polygon overlap and double counting | Union protected geometry before area intersection; document remaining approximation boundaries |
| Cloud memory failure | Separate attributes and geometry, sample earlier, simplify by zoom and control concurrency |
| Model hallucination | Tool-owned facts, numerical grounding, output checks and deterministic fallback |
| Missing application task credentials | Preserve service with rules fallback; distinguish ECS execution and task roles |
| Browser-only defects | Add rendered interaction and computed-style checks alongside unit tests |
| Conflicting data terms | Keep source records out of the public export and distribute fabricated geometry only |

## Why the public edition is synthetic

A portfolio should demonstrate engineering without redistributing data that belongs to another organisation or depends on specific terms. `scripts/build_portfolio_demo.py` converts two transparent toy GeoJSON files into the same canonical release, protected-layer and gap artifacts used by the application. The resulting runtime exercises the real API and map architecture without pretending that fabricated records are genuine marine evidence.

## What I would do next

- Add authenticated user accounts and durable upload storage.
- Split heavy spatial jobs from the web service and scale them independently.
- Add blinded natural-language evaluations and stronger citation retrieval.
- Expand screen-reader, mobile, multi-browser and concurrency testing.
- Add formal data-impact checks for repaired or invalid geometries.
- Apply HTTPS, restrictive CORS, rate limits and abuse controls before public cloud hosting.
