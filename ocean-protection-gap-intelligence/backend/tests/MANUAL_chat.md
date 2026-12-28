# Manual checklist: chat panel

**Status: NOT AUTOMATED. RUN by the user on 24 Nov 2026: overall verdict "pass".** A person
runs this in a browser and fills in `pass` or `fail` (with a note) in the Result column.

Spec: `.kiro/specs/chat` (task 3.1). Requirements: 1.1, 2.1, 3.1, 4.1, 5.1, 7.1, 7.2.

## Prerequisites

- Start the server yourself from `c:\dev\sharkydefense-poc\solution` (the server on
  port 8000 may be running older code without the chat; use a fresh port):

```powershell
.venv\Scripts\python.exe -m uvicorn backend.api.main:app --port 8011
```

- Open http://localhost:8011/ in a current Edge or Chrome with DevTools (Console open).
- Reload the page (Ctrl+F5) before starting. Use the "Ask the map" card in the sidebar.

## Steps

| # | Type this | Expected | Result |
|---|---|---|---|
| 1 | (just look) | "Ask the map" card is near the top of the sidebar, with a greeting, a labelled "Your question" box and a Send button. | |
| 2 | `How protected is Fiji?` | Reply names Fiji with % protected, % highly protected, % of important areas protected and km2 unprotected (about 0.9%, 0.0%, 1.8%, 327,244 km2), ending "Week 3 data, indicative only." | |
| 3 | `Compare Fiji and Tonga` | Reply plus a table with a caption and 5 columns; differences stated in points. | |
| 4 | `Which 5 countries are least protected?` | Table of 5 rows with caption and header cells; summary line. | |
| 5 | `Which countries are below 10% protected?` | "109 countries match ... Showing 5." with a table. | |
| 6 | `IMMA gaps in Australia over 90% unprotected` | Table of 4 gap features and a "Show on map" button; the map does NOT change yet. | |
| 7 | Click "Show on map" | Australia is selected and the gaps layer turns on (IMMA only); the Gaps panel checkboxes agree. | |
| 8 | `Show only EBSA and IMMA` | Reply "Showing EBSA and IMMA only."; the dataset checkboxes in Filters follow; map redraws. | |
| 9 | `turn on KBA` | Reply says KBA has no data yet (newest release is week 3); the KBA checkbox is on. | |
| 10 | `search reef` | Name box in Filters shows "reef"; regions narrow. | |
| 11 | `Clear the filters` | All filters, country and gaps mode reset. | |
| 12 | `Zoom to Australia` | Map flies to Australia and the reply says "Zoomed to Australia." | |
| 13 | `Zoom to Fiji` | Map goes to Fiji (it crosses the 180 line; note if the view looks wrong). | |
| 14 | `zoom out`, `zoom in`, `move north`, `pan left` | Each moves the map as asked. | |
| 15 | `show the whole world` | Map shows the whole world. | |
| 16 | Select a country on the map, then `how protected is it` | Reply says "(the selected country)" with that country's figures. | |
| 17 | `tell me about Congo` | Asks which country: lists the DR Congo and Republic of the Congo. | |
| 18 | `How protected is Fijii` | "I could not find ... Did you mean: Fiji (FJI)?" | |
| 19 | `blah blah` | "I did not understand" and 4 example questions. | |
| 20 | `help` | List of what the chat can do, with examples. | |
| 21 | `pressure overview` | Says pressure data is not available until Global Fishing Watch data is loaded. | |
| 22 | Type 600 characters (paste) | The box stops at 500 characters. | |
| 23 | Send an empty box | Nothing is sent; focus stays in the box. | |
| 24 | Keyboard only | Tab reaches the log, the box, Send (and "Show on map" after step 6); Enter sends; focus is back in the box after sending; focus outlines are visible. | |
| 25 | Screen reader (if available) | Each reply is announced once; "Thinking..." is announced while waiting. | |
| 26 | Stop the server, then send a question | Line "Could not reach the server."; Send works again after restarting. | |
| 27 | Console | No errors beyond the known notices. | |

## Result

Fill in: date, browser and version, steps failed (with notes).

- 24 Nov 2026, run by the user on a local server, week 4 data: overall verdict "pass". The
  per-step results, browser version and whether the optional steps (25, screen reader; 26,
  server stopped) were run were not recorded, so they count as passing, not as individually
  confirmed.
- That first run was on a stale local server started 23 Nov (older code). The user rechecked the
  chat on a fresh server with the current code later on 24 Nov: "chat is working".
- The expected texts in steps 2, 5 and 9 were written for week 3 data. On week 4 the reply ends
  "Week 4 data, indicative only.", the counts can differ, and KBA has data (step 9 no longer
  says "no data yet").
