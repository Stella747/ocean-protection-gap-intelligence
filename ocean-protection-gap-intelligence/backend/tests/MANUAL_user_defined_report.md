# Manual test report: custom region, draw an area, MPAtlas extras (26 Nov 2026)

Tester run. No production code was changed. Nothing was committed or pushed. No AWS commands.

## How it was checked
- Local app only: `uvicorn backend.api.main:app --port 8012`, `CHAT_AGENT_ENABLED=false` (rule-based chat), week 4 data.
  The new features are not deployed, so the deployed app was not looked at.
- Browser: headless Microsoft Edge (fresh `--user-data-dir`, stderr redirected) driven through the DevTools protocol.
  Clicks, double-clicks and hover are real `Input.dispatchMouseEvent` events at pixel positions computed from map
  coordinates. Chat messages were put into the real `#chat-input` and sent with `form.requestSubmit()` (not a key press).
  I read the filter state by importing `/js/state.js` in the page (`window.__filterState` is an empty object, not the state).
  No temporary page was needed.
- Label: figures below are what the app showed; I did not recompute them independently (I only compared the UI with the same
  API call by curl for one area).

## Summary
| Feature | Pass | Fail | Not checked |
|---|---|---|---|
| A Custom region from chat | 9 | 3 | 0 |
| B Draw an area | 20 | 0 | 2 |
| C MPAtlas features | 11 | 0 | 1 |
| D Accessibility basics | 6 | 0 | 4 |

Full suite: **749 passed, 5 failed, 8 skipped** (101.95 s). The 5 failures are the known route-registration ones
(`test_chat_api::test_route_is_post_only_and_registered`, `test_glossary::test_route_is_registered`,
`test_regions_coverage_route::...is_the_registered_route`, `test_reports_route::test_route_is_get_only_and_registered_once`,
`test_sources_route::test_graded_routes_still_registered`). No new failures.

## Bugs found

### BUG 1 (annoying, A): "zoom to the Pacific region" does not move the map
- Owner: Backend (`backend/services/chat/responder.py`, `_show_region`, about lines 536 to 539) and/or Frontend (`frontend/js/nationalView.js`).
- Steps: type "The Pacific region covers the EEZs of Fiji, Papua New Guinea and the Solomon Islands". The map frames the three
  countries (centre -11.6, 159.6, zoom 5). Pan or zoom the map away (for example to 20, 0 zoom 2). Type "zoom to the Pacific region" (also "zoom to Pacific region").
- Expected: the map frames the three countries again (the reply says "Showing Pacific region on the map.").
- Actual: reply is shown, the map stays at 20, 0 zoom 2 (checked after 2, 4 and 6 s, and for both phrasings).
- Cause (read in code and seen): `_show_region` sends `setFilters` with the same `countries`, `country`, `regionName`. The state does not
  change, so nothing tells the national view to fit the countries. It works only the first time (when the selection changes).

### BUG 2 (annoying, A): unknown country in a region list is dropped silently, or the sentence falls through to a name search
- Owner: Backend, `backend/services/chat/rules.py` (about lines 194 to 197: needs 2+ known countries; unknown ones are ignored).
- Steps and what I saw:
  - "The Fantasy region covers the EEZs of Fiji, Narnia and Tonga" -> "Defined Fantasy region as Fiji and Tonga." Narnia is not mentioned.
  - "define a region called Solo with Fiji, Narnia" and "define a region called Atlantis Zone with Narnia, Mordor and Gondor" -> reply
    `Searching for regions named "solo with fiji narnia".` (a name search for a long odd string), no region, no warning.
  - "The Fantasy region covers the EEZs of Narnia and Mordor" (after a region exists) -> reply is the summary of the OLD region (Fiji and Tonga), not a message about Narnia.
- Expected (your brief): a clear message that a country was not recognised, so the user can fix the list.
- Actual: no message about the unknown name. The region is defined with fewer countries than the user listed, so a user may think all were included.
- Severity: annoying (the reply does list the countries that were used, so it is visible if the user reads it).

### BUG 3 (small, B): the Draw card shows IMMA-derived figures without the IMMA citation or non-commercial note
- Owner: Frontend, `frontend/js/drawArea.js` (results block, about lines 160 to 170); the API already sends `imma_derived: true`.
- Steps: draw or type corners `-161,20 / -154,20 / -154,25 / -161,25` (north-west Hawaii). `POST /area/stats` returns `imma_derived: true`
  and `regions_by_dataset` with IMMA: 2. The card text has the notes and "Week 4 data." but no IMMA sentence (the Compare card has one).
- Expected: the usual IMMA note ("derived in part from IUCN-IMMA data, non-commercial use only; cite the source", `docs/contracts.md` decision 15) when `imma_derived` is true.
- Actual: not in the card. The IMMA citation is in the legend while IMMA is ticked (default), so the figure is not totally uncited, but the card itself does not carry it.
- Severity: small, but it is a licence rule.

### Small notes (not against the criteria)
- After a typed-corner error (for example "abc") the old results and the old dashed area stay on screen next to the error message. The status line says what is wrong; the old figures can be taken for the new ones.
- The corner box needs one corner per line. "176 -20; 182 -20; ..." on one line gives "Line 1 is not "longitude, latitude"." (the message is clear; it matches the label text).
- Compare card status after a plain click ends a region reads "Figures for 3 countries loaded." next to "Add one more country to compare." (stale line from the earlier region).
- "Important areas protected 100%" is shown for the Great Barrier Reef box (`-18..-14 x 147..150`) although "In important areas" is 0%. The API says important_km2 is 1.9 km2 and all of it protected, so the 100% is a share of a tiny area. The number is correct, but it reads oddly with 0%.
- `frontend/js/upload.js` line 29 still uses `innerHTML` (fixed string and a number); not a new module.

## A. Custom region defined in chat
| Acceptance point | Result | Evidence |
|---|---|---|
| Reply to "The Pacific region covers the EEZs of Fiji, Papua New Guinea and the Solomon Islands" | PASS | "Defined Pacific region as Fiji, Papua New Guinea and Solomon Islands. They are highlighted on the map, and the Compare countries card shows their combined figures. Ask "How protected is Pacific region?" for the totals." |
| Filter state | PASS | `countries` [FJI, PNG, SLB], `country` SLB, `regionName` "Pacific region". |
| National view highlights all three, map frames them | PASS | Highlight styles (`#e67e22` land, `#d35400` EEZ): 3 land layers and 4 EEZ layers (PNG and others have more than one EEZ piece; I did not check which four). View centre -11.6, 159.6, zoom 5. |
| `#compare-panel` label "Pacific region: its countries" and combined figures | PASS | Label as quoted. Together: Protected 0.33%, Highly or fully 0%, Important areas protected 0.47%, Unprotected important 1,558,640 km2, EEZ 5,300,330 km2; one row per country (FJI 0.93%, PNG 0.16%, SLB 0.09%); IMMA note and "Week 4 data." present. |
| "How protected is the Pacific region?" | PASS | "Pacific region (3 countries: Fiji, Papua New Guinea and Solomon Islands): 0.3% of their combined EEZs is protected and 0.0% highly protected; 0.5% of their important areas are protected. ... Week 4 data, indicative only." Matches the card (0.33%, 0.47%). |
| "zoom to the Pacific region" | **FAIL** | Reply "Showing Pacific region on the map." but the map did not move. Bug 1. |
| "define a region called Coral Triangle with Indonesia, Philippines and Malaysia" | PASS | Reply "Defined Coral Triangle as Indonesia, Philippines and Malaysia."; card label "Coral Triangle: its countries"; Protected 4.78%, Highly 0.09%, Important protected 8.9%, EEZ 8,501,666 km2. |
| A plain click on another country ends the region | PASS | Real click on Brazil: `countries` [], `country` BRA, `regionName` "". Card showed "Brazil (BRA)" only. Afterwards "How protected is the Pacific region?" gives "I could not find a country called 'pacific'..." (region gone, as intended). |
| Unknown country in the list gives a clear message | **FAIL** | Bug 2. |
| Name given with HTML (`<b>X</b>`) is shown as text | PASS | Reply and card label show the literal `<b>X</b>`; 0 `<b>` elements in the compare card. |
| Redefining a region with a name that already exists | PASS | "define a region called Pacific region with Samoa and Tonga" gave countries [WSM, TON] and the new name. |
| One country only ("The Atlantic region covers the EEZs of Fiji") | PASS (by design) | Answered as a plain Fiji summary, no region (needs 2 or more). |

## B. Draw an area (`#draw-panel`)
All with real mouse events at Great Barrier Reef view (-16, 148, zoom 6) unless stated.
| Acceptance point | Result | Evidence |
|---|---|---|
| Start drawing | PASS | Status "Drawing: click the map to add corners."; map container gets `is-drawing`; double-click zoom turned off. Buttons: Start, Use these corners disabled; Cancel enabled; Finish and Undo disabled until 3 corners and 1 corner. |
| Clicking 4 points: dashed preview and corner count | PASS | Statuses "1 corner.", "2 corners.", "3 corners. Click Finish when done.", "4 corners. Click Finish when done."; one dashed polyline in `drawPane`. |
| Undo last corner | PASS | 4 -> "3 corners."; adding a point again -> "4 corners." |
| While drawing, clicks do not select a country | PASS | Clicked Australia at zoom 4 while drawing: `country` stayed null, status "1 corner." (the click became a corner). |
| While drawing, region shapes do not open details | PASS | Clicked inside an EBSA/IMMA area (30, -60) while drawing: `#selected-region` still "Click a region on the map for details."; status "2 corners." |
| Finish measures via POST /area/stats and shows the figures | PASS | Box 147..150 E, -18..-14 N: Area 142,263 km2; Protected 100%; Highly or fully protected 1.59%; In important areas 0%; Important areas protected 100%; Unprotected important area 0 km2; Regions touching the area "KBA: 1, MPATLAS: 8, WDPA: 7"; four notes (approximate, definition of protected, definition of important, indicative only); "Week 4 data." Status "Figures for the drawn area are below." (aria-live). (A curl of a similar hand-made box gave 142,103 km2; the polygons differ slightly, so I did not use it to check the arithmetic.) |
| After finishing, drawing mode is off, clicks and double-click zoom work | PASS | `is-drawing` removed, double-click zoom enabled again; a click on Australia set `country` AUS; a real double-click took zoom 4 to 5. |
| Double-click finishes | PASS | Three clicks plus a double-click: figures appeared, buttons back to normal (Clear area enabled). |
| Escape cancels | PASS | While drawing with 2 corners: Escape gave "Drawing cancelled.", preview gone, buttons reset. |
| Clear area | PASS | "Area cleared."; results empty; the shape removed from `drawPane`. |
| Keyboard path: corners in `#draw-corners` + "Use these corners" | PASS | Area 398,680 km2 near Hawaii (-161..-154 x 20..25): Protected 0.91%, Highly 0.05%, In important 12.02%, Important protected 7.33%, Unprotected important 44,410 km2, regions "IMMA: 2, KBA: 13, MPATLAS: 17, WDPA: 58". |
| Bad input messages | PASS | "abc": `Line 1 is not "longitude, latitude".`; 2 corners: "Give at least 3 corners."; latitude 95: "Line 2 is outside the map."; "x" in a line: Line 2 message; empty: "Give at least 3 corners."; `<b>1</b>, 2`: Line 1 message (text, no markup). |
| Too large (-60..60 x -40..40) | PASS | "The area is too large (more than 5,000,000 km2). Draw a smaller one." (the 422 sentence from the server). Same for a big triangle. |
| Across the 180th meridian (176..182 x -20..-15) | PASS | Area 352,498 km2; Protected 3.49%; Highly 0%; In important areas 40.68%; Important protected 4.31%; Unprotected important 137,209 km2; regions "EBSA: 4, IMMA: 1, KBA: 49, WDPA: 104". The shape is drawn as one piece 176 to 182 E on the map. |
| API error handling (not a polygon, bad JSON) | PASS | By curl: Point gives 422 "The area must be a GeoJSON Polygon or MultiPolygon."; broken JSON gives 422. |
| IMMA citation in the card | **FAIL (small)** | Bug 3. |
| Results not left stale after an input error | note | See small notes. |
| Real keyboard Enter/Space on the buttons | NOT CHECKED | A synthetic key event on a focused button did not click it in headless Edge; native buttons do this in a normal browser, I could not confirm it here. |
| Drawing on a touch screen / 360 px | NOT CHECKED | Only checked that the card is 287 px wide in a 360 px viewport (no sideways scroll, `scrollWidth` 360); touch drawing not tried. |

## C. MPAtlas features
| Acceptance point | Result | Evidence |
|---|---|---|
| MPATLAS row in the filters panel with a label | PASS | "MPATLAS: MPAtlas zones", checkbox has 1 label. |
| Ticking it draws zones | PASS | Real click on the checkbox: datasets gain MPATLAS; 1,569 layers drawn in `mpatlasPane` (Hawaii view, zoom 4). Status text empty (loaded). |
| Legend rows | PASS | "MPAtlas: Full protection", "High protection", "Light protection", "Minimal protection", "Incompatible with conservation", "Level unknown". |
| MPAtlas citation and link | PASS | "Marine Conservation Institute (2026). MPAtlas [On-line], September 2026 release. Glen Ellen, CA. Available at: https://mpatlas.org. MPAtlas builds on WDPA records: ..." Two links to https://mpatlas.org/ with `rel="noopener noreferrer"` and `target="_blank"`, visible. |
| "Well protected" card: label and note | PASS | Checkbox `well-protected-toggle` labelled "Show important areas that are already well protected"; note explains the half-in-full-or-high rule and says indicative only. |
| Checkbox gives 77 areas | PASS | World view: status "77 well protected important areas."; layers drawn in `wellPane`. |
| Fewer with a country | PASS | Australia: "8 well protected important areas in or near AUS."; Fiji: "No well protected important areas for this country." |
| Legend row | PASS | "Well protected important area (half or more in full or high MPAtlas protection)"; the KBA citation was added to the legend with it. |
| Tooltip text | PASS | Real hover over Cordillera Malpelo: "Cordillera Malpelo (EBSA): 65.8% in full or high protection". |
| Unticking removes layer and legend row | PASS | Status empty, legend row gone. |
| Legend at Fiji (country selected) lost the EBSA and MPAtlas rows | note | Rows follow what is drawn, so this is probably right (not confirmed that Fiji has no EBSA or MPAtlas zones). |
| Checkbox toggled by keyboard | NOT CHECKED | Synthetic Space key did not toggle in headless Edge (see B). |

## D. Accessibility basics (Draw, Well protected, MPAtlas row)
| Check | Result | Evidence |
|---|---|---|
| Labels on inputs | PASS | `#draw-corners` has a label ("Corners (one "longitude, latitude" per line)"); well-protected checkbox and MPATLAS checkbox have labels. |
| Cards named | PASS | `#draw-panel` has `aria-labelledby="draw-panel-title"`; same pattern in the code for the well-protected card. |
| aria-live status | PASS | Draw status `role="status"` `aria-live="polite"`; the well-protected status too (code and page). |
| Buttons focusable, sensible disabled states | PASS | All 6 draw controls are native `button`/`textarea`, `tabIndex` 0; Finish, Undo, Cancel and Clear area are disabled when they would do nothing, and Start and Use these corners are disabled while drawing. |
| No `innerHTML` in the new modules | PASS | Grep over `frontend/js`: none in `drawArea.js`, `wellProtected.js` or `mpatlasLayer.js`; the only matches are `upload.js` (fixed string) and a comment in `details.js`. Tooltip is built from a DOM element. |
| Keyboard-only way to measure an area | PASS | The corners box and "Use these corners" work without a mouse (see B). |
| Real Tab order, focus visibility, screen reader announcements | NOT CHECKED | Needs a person with assistive technology. |
| Contrast of the new dashed outline and the well-protected colours | NOT CHECKED | Not measured (the code comment gives ratios; I did not verify them). |
| Drawing with the keyboard only on the map itself (no arrow-key drawing) | NOT CHECKED / note | Mouse drawing is mouse only; the text box is the keyboard alternative. |
| Mobile (360 px) layout of the cards | NOT CHECKED (partial) | Only the width check above. |

## Not checked
- The deployed app (these features are local only).
- Chat with the AI agent switched on (only the rule-based chat was run); phrases other than those in your brief may route differently.
- Real keyboard activation of buttons and checkboxes (headless limitation), screen reader output, full Tab order, contrast ratios, touch drawing.
- Russia and Kiribati date-line cases for a custom region (Fiji straddles the line and was fine in the Pacific region; Kiribati/Russia not tried here). The known Russia zoom-out issue was not retested.
- Whether the MPAtlas zone count (1,569 layers) matches the build output; I only saw that it drew.

## Cleanup
Server on port 8012 stopped. Headless Edge (profile folder `%TEMP%\zt\prof1`) stopped; the temp folder `%TEMP%\zt` (driver scripts and profile) and `%TEMP%\pt_out.txt` deleted; port 8012 and 9333 have no listeners. No `zz_tester_*` file was created (the pages were driven by importing the modules, no temporary page). Other python processes on this machine (a server on port 8000, `mcp_client.py`) were already running and are not mine; I left them.
This report is the only file I added.

## Handoff
Back to the Frontend/Backend developer: Bug 1 (zoom to region does nothing when the selection is unchanged), Bug 2 (unknown country silently dropped or turned into a name search), Bug 3 (IMMA note missing in the Draw card). Then QA can add tests for each. No `frontend/requirements-status.json` change was made by this run. No blocking bugs.

---

## Retest after fixes (26 Nov)

Same method as above: local server on port 8012 (`CHAT_AGENT_ENABLED=false`, week 4), headless Edge driven over the DevTools protocol.
Chat messages went through the real `#chat-input` form; map clicks were real mouse events at computed pixels; the corner box was filled
and "Use these corners" pressed. No production code changed, no commit, push or AWS command.

**Full suite: 751 passed, 5 failed, 8 skipped (102.75 s).** The 5 failures are the same known route-registration ones
(`test_chat_api`, `test_glossary`, `test_regions_coverage_route`, `test_reports_route`, `test_sources_route`). Before the fixes: 749 passed, so +2 passed, no new failure.

### Bug 1: "zoom to the Pacific region": FIXED
| Check | Result | Evidence |
|---|---|---|
| Define Pacific region (Fiji, PNG, Solomon Islands) | PASS | Map framed at centre -11.6, 159.6, zoom 5; filters `countries` FJI, PNG, SLB, `regionName` "Pacific region". |
| Pan away to Europe (50, 10, zoom 3), then "zoom to the Pacific region" | PASS | Reply "Showing Pacific region on the map."; view back at -11.6, 159.6, zoom 5. |
| Same with the phrase "zoom to Pacific region" | PASS | Same view again. |
| Unrelated change does not re-fit (a filter checkbox ticked and unticked with a real `click()`, with the region still selected) | PASS | View stayed at 50, 10, zoom 3. (A `setFilters` call with unchanged datasets was also a no-op for the view.) |
| Single country select still zooms once | PASS | `setFilters({country:"FJI"})` from the world view: view -17.6, 176.4, zoom 5; after panning away it did not jump back. |
Label: the country select used a state call, not a click on the map; the real map click on a country was checked in the draw regression below (Australia selected after cancel).

### Bug 2: unknown names in a region list: FIXED for the listed cases, with two leftovers
| Message | Result | Reply / state |
|---|---|---|
| "The Pacific region covers Fiji, Narnia and Tonga" | PASS | "Defined Pacific region as Fiji and Tonga. I could not find 'Narnia' as a country. ..."; `countries` FJI, TON. |
| "The Pacific region covers Fiji and Narnia" | PASS | "A region needs at least two countries I can find. I could not find 'Narnia' as a country. Try the full country names."; filters unchanged (still Brazil, no region). |
| "define a region called Solo with Fiji, Narnia" | PASS | Same clear message as above (before: a name search). |
| "The Caribbean group covers Trinidad and Tobago, Jamaica and Barbados" | PASS | 3 countries TTO, JAM, BRB; no "could not find". |
| "The Leeward group covers Antigua and Barbuda, Dominica and Saint Lucia" | PASS | 3 countries ATG, DMA, LCA; no "could not find". |
| "The Gulf group covers Sao Tome and Principe, Gabon and Ghana" | PASS | 3 countries STP, GAB, GHA; no "could not find". |
| "The Balkan region covers Bosnia and Herzegovina, Serbia and Croatia" | PASS (as far as I can say) | BIH and HRV defined; reply names 'Serbia' as not found. "Bosnia and Herzegovina" was not reported. I did not check whether Serbia is in the platform's country list (it has no sea area, so probably not). |
| "The Windward group covers Saint Vincent and the Grenadines, Grenada and Barbados" | **FAIL (small)** | The region is right (VCT, GRD, BRB) but the reply says "I could not find 'Saint Vincent' and 'Grenadines' as countries." That is a false warning: the country was found. The "and the" form is not joined back (`_unknown_list_items`, `backend/services/chat/rules.py`, about lines 148 to 175: the second half "the Grenadines" has its "the" stripped, and the join test does not accept it). |
| "The Fantasy region covers the EEZs of Narnia and Mordor" (no known country at all) | note | Reply is the general "I did not understand that" help list; it does not name Narnia and Mordor and changes nothing. Your brief only asked for the case with fewer than two known countries (one known); with zero known the message is less helpful. Small. |

### Bug 3: IMMA citation in the Draw card: FIXED
| Check | Result | Evidence |
|---|---|---|
| Typed corners -180,18 / -160,18 / -160,30 / -180,30 (touches IMMA) | PASS | Card ends with "Important-area figures use IUCN-IMMA data (non-commercial use only). IUCN MMPATF (2025) Global Dataset of Important Marine Mammal Areas (IUCN-IMMA)." before "Week 4 data." Regions: "EBSA: 1, IMMA: 3, KBA: 3, MPATLAS: 11, WDPA: 19". |
| Open Atlantic -40,10 / -30,10 / -30,20 / -40,20 | PASS | No IMMA line; regions "none"; Important areas protected shows "not available". |
| Same IMMA area again after the Atlantic | PASS | IMMA line back. |
| Typed-corner error after a result ("abc") | PASS | Status `Line 1 is not "longitude, latitude".`; results area empty (old figures gone). |
Not seen: the old dashed area outline after the typed error. The code leaves the shape on the map (only the results are cleared); I did not look at it.

### Quick regression: drawing
| Check | Result | Evidence |
|---|---|---|
| Drawing with real clicks (4 corners, double-click to finish) near the Great Barrier Reef | PASS | Figures appeared: Area 142,263 km2, Protected 100%, Highly 1.59% (same as before the fixes); no IMMA line (no IMMA there). |
| Countries not selected while drawing | PASS | Click on Australia while drawing: `country` stayed null, status "1 corner."; after Cancel the same click selected AUS. |

### New findings from the retest
1. Small: false "could not find 'Saint Vincent' and 'Grenadines'" for "Saint Vincent and the Grenadines" (owner: Backend, rules.py). The other four "and" names work.
2. Small: a region message with no known country gives the generic help text and does not name the unknown names.
Neither blocks the three fixes. Bugs 1 and 3 are closed; Bug 2 is closed for the cases in the brief except Saint Vincent and the Grenadines.

### Not checked in the retest
Deployed app; AI-agent chat; real keyboard activation; touch; Russia/Kiribati; the old dashed outline after a typed-corner error; whether a real map click on a country (not a state call) zooms exactly once (Australia was clicked, its zoom level was not recorded).

### Cleanup
Server on port 8012 stopped, headless Edge stopped, temp folder `%TEMP%\zt2` deleted (checked below in the reply). Files added by this run: this section only.
