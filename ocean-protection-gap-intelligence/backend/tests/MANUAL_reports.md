# Manual checklist: reports

**Status: NOT AUTOMATED. RUN by the user on 20 Nov 2026: overall verdict "all looking
good". No per-step results, browser, spreadsheet program or failed steps were recorded,
so the Result column below is blank.** A person runs this in a browser and fills in
`pass` or `fail` (with a note) in the Result column.

Spec: `.kiro/specs/reports` (task 4.1). Requirements: 5.3, 6.1, 7.1 to 7.5.

## Prerequisites

- Start the server yourself from `c:\dev\sharkydefense-poc\solution` on a fresh port (older
  servers do not have `/api/report`):

```powershell
.venv\Scripts\python.exe -m uvicorn backend.api.main:app --port 8013
```

- Open http://localhost:8013/ in a current Edge or Chrome with DevTools (Console open) and
  press Ctrl+F5. Use the "Reports" card in the sidebar (below "Ask the map").
- Excel (or another spreadsheet program) is needed for steps 8 and 9.

## Steps

| # | Do this | Expected | Result |
|---|---|---|---|
| 1 | Look at the card | Heading "Reports", a labelled "Add a country" box, "Use selected country", "Chosen countries" with "No countries chosen yet.", a Format choice (CSV selected), Download and "Open printable report" both greyed out. | |
| 2 | Type `Fiji` | Fiji is added at once ("Added Fiji. 1 chosen."); Download and print are enabled. | |
| 3 | Type `Tonga`, press Enter | Tonga is added. Typing `Fiji` again says it is already chosen. | |
| 4 | Type `Con`, press Enter | "2 countries match ... pick one from the list" (nothing added). | |
| 5 | Type `Atlantis`, press Enter | "No country matches". | |
| 6 | Click a country on the map (or use the country search), then "Use selected country" | That country is added; the map and filters do not change because of the Report card. | |
| 7 | Click Remove next to a country | It is removed, focus returns to the Add box, the status says so. | |
| 8 | Choose CSV, click Download | "Preparing report..." then "Report downloaded: ocean-protection-report-week3-<date>.csv"; the browser saves the file. | |
| 9 | Open the CSV in Excel | One table, one row per country, in the order chosen. Accents read correctly. Numbers are numbers (you can sum a column). Missing values are empty cells, not 0 (try a country with no important areas such as Nigeria: `pct_important_protected` empty, `missing_fields` names it, `important_note` explains). The `notice` column holds the "Indicative findings only..." text. No cell runs a formula. | |
| 10 | Choose JSON, click Download, open the file | Valid JSON with `metadata`, `countries`, `totals`, `notices`; the figures equal the CSV; sources and citations present; no geometry. | |
| 11 | Compare one country | Fiji in the file: about 0.93% protected and 327,244 km2 of important area unprotected, the same as the country panel on the page. | |
| 12 | Click "Open printable report" | A new window opens with the banner, a table per country, the totals (two or more countries), "How to read this report" and the sources. If the browser blocks the pop-up, the Reports card says so. | |
| 13 | In that window click "Print or save as PDF" | The print dialog opens; the button does not appear in the print preview; tables are not cut across pages; "Save as PDF" gives a readable document. | |
| 14 | Add 25 countries (type names one after another), then type a 26th | The Add button is disabled; typing a 26th says "You can choose at most 25 countries." Download still works with 25. | |
| 15 | Remove all countries | Download and print are greyed out again. | |
| 16 | Keyboard only | Tab reaches the box, Add, Use selected country, each Remove, the format choice, Download and print; Enter in the box adds; focus outlines are visible. | |
| 17 | Screen reader (if available) | Changes ("Added Fiji. 2 chosen.", "Preparing report...", "Report downloaded: ...") are announced once each. | |
| 18 | Stop the server, add a country, click Download | "Could not reach the server."; the buttons are enabled again; no file is saved. Restart the server afterwards. | |
| 19 | Console | No errors beyond the known notices. | |

## Result

Fill in: date, browser and version, spreadsheet program, steps failed (with notes).
