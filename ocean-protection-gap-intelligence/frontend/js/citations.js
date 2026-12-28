// Shared source citations and licences. One definition, used by the legend
// (legend.js) and the data sources panel (sourcesPanel.js). Plain strings only;
// callers put them in the page with textContent.
export const IMMA_CITATION = "IUCN MMPATF (2025) Global Dataset of Important Marine Mammal Areas (IUCN-IMMA).";
export const EEZ_CITATION = "Flanders Marine Institute (2024). The intersect of the Exclusive Economic Zones and IHO sea areas, version 5. https://doi.org/10.14284/699";
export const EEZ_LICENCE = "CC-BY 4.0";
// The same text as MPATLAS in backend/config/sources.json (a test keeps them equal). MPAtlas terms:
// visible attribution, the release month and year, and a clear link to mpatlas.org.
export const MPATLAS_CITATION = "Marine Conservation Institute (2026). MPAtlas [On-line], September 2026 release. Glen Ellen, CA. Available at: https://mpatlas.org. MPAtlas builds on WDPA records: UNEP-WCMC and IUCN, Protected Planet: The World Database on Protected Areas (WDPA) [via MPAtlas, 09-2026], Cambridge, UK: UNEP-WCMC and IUCN. Available at: https://www.protectedplanet.net";
export const MPATLAS_LINK = "https://mpatlas.org";
// The same text as ISRA in backend/config/sources.json (a test keeps them equal). The ISRA User Agreement (Feb 2026)
// asks for this acknowledgement (multiple polygons form) wherever the data is used; the ISRA logo is never used.
export const ISRA_CITATION = "IUCN SSC Shark Specialist Group. 2026. Dataset of Important Shark and Rays Areas (IUCN SSC SSG-ISRA). Made available under a User License Agreement by the IUCN SSC Shark Specialist Group and accessible via the ISRA e-atlas. Available at: https://sharkrayareas.org/e-atlas/ Accessed February 2026.";
export const ISRA_LINK = "https://sharkrayareas.org/e-atlas/";
// Dataset id -> citation that overrides the one in GET /sources (Requirement 3.7).
export const CITATIONS_BY_ID = { IMMA: IMMA_CITATION };
