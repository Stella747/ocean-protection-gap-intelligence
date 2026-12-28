# Ocean Protection Gap Intelligence

## Our journey from fragmented marine data to grounded, interactive decision support

![Ocean Protection Gap Intelligence](../demo_video/reference_style/slides/title.png)

**Project showcase report · Global Data Science Challenge · December 2026**

> We built more than an ocean map. We built a traceable path from source data to country evidence, protection-gap analysis, natural-language answers, and responsible interpretation.

---

## Executive summary

Ocean-conservation evidence is rich but fragmented. Protected-area records, ecologically important areas, marine-mammal habitats, shark and ray areas, fishing-pressure indicators, and national marine boundaries are maintained in different sources and formats. Analysts can spend more time assembling the evidence than interpreting it.

We built the **Ocean Protection Gap Intelligence Tool** to bring those signals together in one interactive experience. A user can search for a country, inspect its Exclusive Economic Zone, compare reported protection with important marine areas, reveal indicative protection gaps, examine fishing pressure, and ask natural-language questions while keeping the supporting figures and map visible.

The project evolved rapidly from an initial starter application on **5 November 2026** to a live AWS deployment with a modular data pipeline, FastAPI backend, browser-based geospatial interface, rule-based analytical tools, Amazon Bedrock integration, grounding checks, privacy controls, guardrails, reports, and repeatable CI/CD. Repository release records show more than **1,000 automated tests** passing at later milestones, along with API smoke checks, ontology validation, guardrail validation, browser interaction checks, and live post-deployment verification.

Our strongest achievement is the combination of breadth and discipline: broad analytical capability, explicit data contracts, transparent caveats, deterministic fallback when AI is unavailable, and measured engineering responses to real constraints such as a **512 MB ECS task limit**.

## At a glance

| Area | What we achieved |
|---|---|
| Product | Interactive country, EEZ, protection, biodiversity, pressure, gap, comparison, overlap, region, and report workflows |
| Data | A cumulative, registry-driven pipeline covering WDPA/OECM, EBSA, IMMA, KBA, ISRA, MPAtlas, fishing pressure, and EEZ context |
| Scale | A recorded week-four snapshot of **34,875 rows**, including **17,994 WDPA** and **16,222 KBA** records |
| Geospatial analysis | Country statistics, gap geometry, overlap analysis, drawn-area summaries, priority scoring, and zoom-aware map delivery |
| AI | Hybrid deterministic rules and Amazon Bedrock, with tool-grounded figures, output checks, budget controls, and graceful fallback |
| Quality | Later release records report **1,000+ passing tests**, 104/104 requirement-derived chat cases on both chat endpoints, and repeated smoke/browser checks |
| Delivery | Processed data in S3, container builds in CodeBuild, images in ECR, deployment to ECS, and a public load-balanced application |
| Demonstration | A live application plus short and long-form Full HD narrated demo videos |

## The challenge we set out to solve

The global ambition to protect 30% of the ocean by 2030 is easy to state. The difficult work is understanding where protection is reported, where ecologically important areas occur, what pressure those areas face, how complete the evidence is, and where an analyst should investigate next.

The source material does not arrive as one clean, uniform database. Each dataset has its own vocabulary, geometry, licence, update cycle, and analytical meaning. A robust solution therefore needed to solve several problems together:

- standardise heterogeneous marine datasets without erasing their provenance;
- calculate country-level figures without double-counting overlapping polygons;
- display large geospatial layers within a small cloud-memory budget;
- expose gaps and priorities without presenting them as policy recommendations;
- allow natural-language interaction without allowing a model to invent statistics;
- keep restricted or non-commercial data out of inappropriate storage and exports;
- support weekly challenge releases without hard-coding the application to one week.

## Our journey

### Phase 1 — Build the foundation

The project started as a basic application on **5 November**. By mid-November, we had established the core repository structure, country and EEZ layers, a modular frontend, documented endpoint contracts, a dataset registry, dataset-specific loaders, country statistics, filters, and compatibility with graded endpoints.

The critical design decision was to separate **dataset ingestion** from **runtime delivery**. Raw data is transformed offline into cumulative processed artifacts. The application reads those artifacts rather than performing every expensive spatial operation during a web request. This made later additions possible without destabilising the original API contracts.

### Phase 2 — Turn layers into analysis

On **19 November**, the product moved beyond displaying data. We introduced offline gap computation, gap APIs, a map layer and legend, and an early rule-based chat design. By **21 November**, a shared ontology and registry-based Query Engine supported multiple analytical and map tools.

This phase established a principle that remained central throughout the project: the assistant should call deterministic tools for facts and map actions. Language generation could improve accessibility, but calculations and figures had to remain traceable to application data.

### Phase 3 — Scale the map under real constraints

As KBA, WDPA, regional views, reports, and shareable states were added, the application encountered its most serious infrastructure constraint. Loading the complete week-four geometry exceeded **525 MB**, causing ECS tasks to terminate with exit code 137 under the 512 MB task limit.

We redesigned the path rather than simply increasing infrastructure. Attribute data was cached separately from geometry. Sampling occurred before geometry reads. Bounding boxes, zoom-dependent simplification, fair dataset sampling, request cancellation, and concurrency control reduced measured peaks to approximately:

- **275 MB** for the default request;
- **320 MB** with regions and gaps;
- **416 MB** at a 5,000-feature limit.

The result was a more efficient architecture and a clear understanding of where memory was consumed.

### Phase 4 — Add grounded intelligence

The assistant evolved from rules to a hybrid of deterministic tools and Amazon Bedrock. A live comparison between candidate models recorded correct tool selection on 10 of 10 questions for both models. Claude Haiku 4.5 was selected for cleaner responses.

The comparison also exposed why grounding mattered. One candidate transformed **0.93 into 93%**. The grounding layer caught the error. We then refined the checker to continue rejecting unsupported figures while accepting legitimate rounding and scale words.

The Bedrock path was designed to fail safely. If the model is disabled, unavailable, throttled, over budget, blocked by guardrails, or insufficiently grounded, deterministic rules answer instead. The main automated test suite forces model calls off, avoiding cost and nondeterminism.

### Phase 5 — Improve usability through evaluation

By **1 December**, the interface had been reorganised into **Ask, Explore, Analyse, and Data** sections. We added Start Here guidance, quick layers, a consolidated country evidence card, legends, reports, examples, and clearer navigation.

The team repeatedly used release evidence and requirement-derived evaluation to find gaps. Recorded chat evaluation improved from **23/31 criteria and 14/104 failed cases** to **31/31 and 104/104 cases** on both chat endpoints. We treat that figure carefully because repeated tuning against known cases can overstate generalisation. The lesson was to combine fixed regression cases with new phrasing and live checks.

### Phase 6 — Harden and extend

Later work added fishing pressure, “Where to act next”, release history, private uploads, protection-over-time views, country stories, guided tours, priority-country questions, custom regions, and local-only ISRA processing.

Licensing shaped several of these choices. Restricted originals were kept outside shared storage or the repository where required. Reports focused on derived statistics. Citations and caveats became product features rather than documentation afterthoughts.

## What we built

![Application architecture](assets/architecture.svg)

### Data and processing layer

A registry and common schema let each dataset retain its identity while participating in shared workflows. Offline builders create weekly snapshots, manifests, quality results, country statistics, gap products, map layers, and ground-truth artifacts.

Methodology is configuration-driven. Definitions such as excluded WDPA statuses, highly protected MPAtlas levels, and the threshold used for “well protected” analysis live in configuration rather than being hidden inside route logic.

Important methodological choices include:

- merging protected features before intersecting them with EEZ pieces to prevent overlapping polygons from being counted twice;
- calculating gaps as important-area geometry not covered by configured protection;
- keeping gap findings indicative because source gaps are not equivalent to conservation recommendations;
- using equal-area calculations for relevant area statistics;
- applying a documented marine-intersection rule for KBA analysis while preserving official source counts;
- retaining source, method, and licence information throughout the user experience.

### API and analytical services

FastAPI serves the API and static frontend from the same container and origin. The route set covers health, countries, regions, summaries, quality, uploads, gaps, sources, reports, layers, glossary, overlap analysis, drawn areas, fishing, release history, priorities, and assistant workflows.

The Query Engine provides deterministic access to figures and map actions. Optional background warming prepares agent data and spatial indexes, but is disabled by default because those caches compete with map requests in the constrained task.

### User experience

The interface supports:

- country and EEZ search;
- protected-area, important-area, gap, fishing, and region layers;
- country evidence cards and downloadable derived reports;
- comparisons, overlaps, custom areas, and geographic regions;
- protection levels and timelines;
- source, quality, glossary, and methodology information;
- natural-language questions that can explain figures or update the map;
- themes, colour schemes, share links, and guided onboarding.

Colour distinguishability was measured rather than judged by appearance alone. Repository records show the minimum CIEDE2000 separation among nine map colours improving from **5.1 to 19.8**, while retaining at least 3:1 contrast against the water background.

### Ocean Intelligence

Ocean Intelligence is a hybrid analytical interface, not an unrestricted chatbot.

1. Input guardrails check topic and instruction-override patterns before any model call.
2. Deterministic tools retrieve country statistics, dataset counts, pressure, gaps, comparisons, or map commands.
3. Bedrock can turn those tool results into a clearer answer.
4. Grounding checks compare generated numbers with tool output.
5. Output checks block unsupported links, excessive text, and unapproved map actions.
6. Deterministic rules provide a fallback whenever the AI path cannot be trusted or reached.

This design kept the application functional during the first AWS deployment where the ECS task lacked an application task role and Bedrock returned access denied. The user still received rule-based answers while the IAM distinction between the execution role and task role was corrected.

## Data quality and evidence

Recorded quality evidence for the complete week-four build includes:

| Measure | Recorded result |
|---|---:|
| Total rows | 34,875 |
| WDPA records | 17,994 |
| KBA records | 16,222 |
| EBSA records | 336 |
| IMMA records | 323 |
| Duplicate records | 0 |
| Missing required fields | 0 |
| Geometries flagged invalid | 93 |
| MPAtlas designated/implemented zones | 1,567 |
| Important areas meeting the configured 50% full/high threshold | 77 |

The application exposes source and quality information because data quality is part of the answer. Simplified geometry, invalid source shapes, overlapping important areas, and release timing can all affect interpretation.

## Quality engineering

Validation was layered deliberately:

- unit, integration, route, contract, property-based, and regression tests;
- API smoke tests against temporary and local servers;
- ontology consistency checks;
- guardrail checks that do not contact Bedrock;
- requirement-derived evaluation across both assistant endpoints;
- headless Edge interaction and computed-style checks;
- live post-deployment health, page, API, and representative chat checks.

Recorded milestones include **868 passing tests** before the 1 December interface release, **1,008 passing tests** before a 3 December chat release, and later milestones above **1,050 passing tests**. These counts are taken from repository release records; this showcase generation did not rerun the historical releases.

Testing found issues that code-level checks alone missed. A CSS conflict left a missing brace and conflict markers even though tests passed. A computed-style browser check was added before the corrected release. This reinforced the value of testing the rendered product, not only its Python and JavaScript units.

## AWS delivery

The delivery path is repeatable:

1. CodeBuild runs the build script.
2. Processed artifacts omitted from Git are synchronised from S3.
3. Docker builds the application image and tags it with the commit ID.
4. The image is pushed to ECR.
5. ECS is instructed to roll out the new task.
6. FastAPI serves both the API and frontend behind the load balancer.
7. Health and representative pages are checked after deployment.

A recorded 1 December release completed its CodeBuild run in **57 seconds**, reached a one-of-one ECS steady state, and returned HTTP 200 for health, the home page, a JavaScript module, and a Fiji CSV report.

## What we achieved

### A unified analytical experience

We transformed separate marine datasets into one coherent workflow. Users can move from a national overview to source layers, gap geometry, pressure, comparisons, reports, and grounded questions without leaving the map.

### Explainable AI behaviour

The assistant does not own the facts. Deterministic tools do. The model helps explain, while grounding, output validation, allow-listed actions, and rules fallback reduce hallucination and operational risk.

### Performance within a strict memory budget

The project survived a real production-style failure and emerged with a better design. Instead of hiding the exit-137 incident, we measured it, changed the data-access pattern, and documented the resulting memory profile.

### Responsible treatment of uncertainty

The application repeatedly states that a lack of recorded protection is not itself a recommendation. It exposes method, source, quality, and licensing context so users can distinguish an analytical signal from a policy conclusion.

### A demonstrable, live product

The application is live and has been exercised through health checks, real pages, API checks, browser interactions, and narrated Full HD demonstrations. The project is not only a design proposal; it is a working end-to-end system.

## Challenges and how we addressed them

| Challenge | Impact | Response |
|---|---|---|
| 512 MB ECS memory ceiling | Full geometry loads killed tasks with exit 137 | Split attributes and geometry, sample earlier, simplify by zoom, add bounding boxes and concurrency control, then measure peaks |
| Heterogeneous geospatial data | Different schemas, releases, geometry quality, and meanings | Dataset registry, loaders, common schema, manifests, configuration-driven methodology, and quality reports |
| Overlapping polygons | Risk of double-counting protected area | Merge protected geometry before EEZ intersection and document where overlap totals remain approximate |
| Model hallucination and false grounding failures | A model changed 0.93 to 93%; valid rounded responses were also rejected | Tool-grounded facts, numerical comparison, rounding/scale handling, output checks, and deterministic fallback |
| Missing ECS task role | Bedrock could not authenticate in the first deployment | Diagnose execution-role versus task-role responsibilities, add required permissions, retain rule-based service continuity |
| Opaque external evaluation | Detailed grader logs were unavailable | Correlate builds and logs, reproduce requirement families, create an internal evaluator, and add regression cases |
| Restricted dataset licences | Redistribution could violate source terms | Keep restricted originals out of Git/shared storage, provide citations, export derived statistics, and document accepted risks |
| Browser-only defects | Tests passed despite a broken CSS merge | Add headless browser interaction and computed-style checks |
| Windows SSO credential limits | Long credentials could not be stored by Credential Manager | Use command-local credential handling without weakening global Git configuration |

## What we learned

- **Contracts enable speed.** Stable APIs, ontology terms, and data definitions made weekly expansion safer.
- **Measure before scaling infrastructure.** Memory profiling produced a better architecture than simply requesting a larger task.
- **AI should explain trusted computation.** Keeping facts in deterministic tools made model fallback and evaluation practical.
- **Caveats belong in the interface.** Method and licensing context must travel with the result.
- **Evaluation should include unfamiliar phrasing.** Perfect scores on known cases are useful regression evidence, not proof of general reasoning.
- **A live browser is part of the test suite.** Layout, colour, CSS, and interaction defects require rendered-product checks.

## Known limitations and next steps

The current system is a strong demonstration, not a finished production platform. Priority next steps are:

1. add authentication, origin restrictions, abuse controls, and durable per-user storage;
2. increase task memory or move heavy analytical workloads to separately scaled services;
3. strengthen screen-reader, mobile, multi-browser, and concurrency testing;
4. validate or repair the 93 flagged geometries and publish quality impact assessments;
5. add novel, blinded assistant evaluations rather than tuning only against known cases;
6. complete a citation-rich knowledge path while preserving deterministic numerical grounding;
7. make mandatory processed-artifact validation fail the deployment when required S3 data is missing;
8. complete legal review for every restricted or non-commercial dataset used in public demonstrations.

## Demo and deliverables

- **Live application:** [Ocean Protection Gap Intelligence Tool](http://hk-core-participant-228395384.eu-west-3.elb.amazonaws.com/)
- **Reference-style narrated demo:** [`demo_video/ocean_protection_gap_reference_style_demo.mp4`](../demo_video/ocean_protection_gap_reference_style_demo.mp4)
- **One-minute narrated demo:** [`demo_video/ocean_protection_gap_demo_with_audio.mp4`](../demo_video/ocean_protection_gap_demo_with_audio.mp4)
- **Storyboard and narration sources:** [`demo_video/reference_style/`](../demo_video/reference_style/)

## Closing perspective

The project began with a map and a growing set of weekly requirements. It became a working decision-support system because the team treated data engineering, geospatial methodology, user experience, AI grounding, cloud delivery, testing, privacy, and licensing as one connected problem.

The result is a credible starting point for marine-conservation investigation: **evidence brought together, insights kept grounded, and action supported without overstating what the data can decide.**

---

### Evidence note

This report is based on repository source, documentation, release records, Git history, and the verified live demonstration. Historical test counts, evaluation scores, deployment durations, and memory measurements are reported as recorded by the project. They were not independently reproduced while generating this document.
