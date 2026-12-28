# Requirements - Map Visibility

## Introduction

This spec covers the **Map visibility** must-have requirement category for the
WWF GDSC hackathon milestone dated **2026-11-07**, as returned by the
`solution-mcp` challenge server (`requirements_for_milestone` /
`current_requirements`). The requirements below are taken only from that
source; nothing is inferred or added.

For the "Map visibility" category, the challenge server lists exactly two
must-have criteria (verbatim):

1. The world map is large, clearly visible, and is the visual centerpiece of
   the page.
2. Countries and their Exclusive Economic Zones (EEZs, i.e. the waters under
   each country's jurisdiction) are displayed on the map. WWF clarified their
   original "regions" wording meant this, not broad groupings like
   "Arctic"/"Latin America".

No other Map visibility criteria are provided by the server. All other
requirement categories (Map interaction, Map navigation, Map layers, Filters,
Data ingestion, Insights) are separate categories in the server response and
are out of scope for this spec.

## Requirements

### Requirement 1 - World map is large and the visual centerpiece

Source: Map visibility criterion 1 (verbatim) - "The world map is large,
clearly visible, and is the visual centerpiece of the page."

**User Story:** As a user opening the tool, I want a large, clearly visible
world map as the centerpiece of the page.

#### Acceptance Criteria

1. The page SHALL display a world map.
2. The world map SHALL be large and clearly visible.
3. The world map SHALL be the visual centerpiece of the page.

### Requirement 2 - Countries and their EEZs are displayed on the map

Source: Map visibility criterion 2 (verbatim) - "Countries and their Exclusive
Economic Zones (EEZs, i.e. the waters under each country's jurisdiction) are
displayed on the map."

**User Story:** As a user, I want countries and their Exclusive Economic Zones
(the waters under each country's jurisdiction) shown on the map.

#### Acceptance Criteria

1. The map SHALL display countries.
2. The map SHALL display each country's Exclusive Economic Zone (EEZ) - the
   waters under that country's jurisdiction.
3. "EEZ" SHALL be understood as the challenge server clarified: the waters
   under a country's jurisdiction, NOT broad geographic groupings such as
   "Arctic" or "Latin America".

## Out of scope

Only the two Map visibility criteria above are in scope. The following are
separate categories in the challenge server response and are not addressed
here: Map interaction, Map navigation, Map layers, Filters, Data ingestion,
Insights.
