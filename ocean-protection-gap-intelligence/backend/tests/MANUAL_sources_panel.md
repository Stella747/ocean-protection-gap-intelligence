# Manual checklist: Data sources panel

**Status: NOT AUTOMATED and NOT YET RUN.** Every Result below is `not run`. The author (QA agent) cannot drive a browser. The user or QA runs this against the real API and fills in the Result column with `pass` or `fail` (plus a note on failure).

Spec: `.kiro/specs/data-ingestion` (task 6.3). Requirements covered: 1.1, 2.5, 6.1, 6.2, 6.3, 6.6, 9.2, 9.3, 9.4, 9.6. Copy comes from design.md "States and copy" and `frontend/js/sourcesPanel.js`.

## Prerequisites

- Run from the solution root (`c:\dev\sharkydefense-poc\solution`).
- The Python venv exists and `data/processed/manifest.json` is present (a normal build has run).
- A desktop browser with DevTools, plus a screen reader (NVDA, JAWS or Narrator).
- Start the server yourself (agents do not start it):

```powershell
.venv\Scripts\python.exe -m uvicorn backend.api.main:app --reload --port 8000
```

- Open http://localhost:8000/ and find the "Data sources" card in the side panel.

### Manifest safety rules (steps 3, 4, 13)

1. BEFORE touching the manifest, make a backup copy:
   ```powershell
   Copy-Item data\processed\manifest.json data\processed\manifest.json.bak
   ```
2. Prefer rename and restore over editing in place (step 4 renames; step 3 needs an edit, so edit only after the backup exists).
3. AFTER the step, restore the original and confirm it:
   ```powershell
   Copy-Item data\processed\manifest.json.bak data\processed\manifest.json -Force
   ```
   (If you renamed it: `Rename-Item data\processed\manifest.moved.json manifest.json`.)
4. Never leave the real manifest changed. Delete `manifest.json.bak` only after the restore is confirmed.

## Steps

| # | Item | Action | Expected | Result |
|---|---|---|---|---|
| 1 | Loading (6.1) | In DevTools, Network tab, set throttling to "Slow 3G" (or block the `/sources` request with a delay). Hard reload. | While the request is in flight the card shows `Loading data sources...` under the heading `Data sources`. The text is in a `p` with `role="status"` (check in Elements). | not run |
| 2 | Success (1.1, 2.5) | Remove throttling. Reload. | Heading `Data sources`. A line `Data last built YYYY-MM-DD HH:MM UTC.` Group `Available now` with one item per available source: label, then `<id> · Week <n> · <count> regions · <category>` (counts with thousands separators; categories `Already protected`, `Should be protected`, `Pressure`). Licence line `Licence: ...` or `Licence not recorded`. `Cite as: ...` where a citation exists. If any source is announced or awaiting: group `Not available yet`, with `<id> · Week <n> · Release date <d Mon yyyy> · Announced` or `... · Release date reached, data not loaded yet`. Group `Other data used` with `Exclusive Economic Zone boundaries`, `Licence: CC-BY 4.0`, `Cite as: Flanders Marine Institute (2024). The intersect of the Exclusive Economic Zones and IHO sea areas, version 5. https://doi.org/10.14284/699` (URL is a link). Last line `Counts are regions in the latest build. The map may draw fewer when many regions match.` Compare counts with `GET http://localhost:8000/sources` in a new tab. | not run |
| 3 | Empty (6.2) | Make the backup (see rules). Edit `data/processed/manifest.json` so every source entry has `"status": "no data"`. Reload the page. Restore the manifest afterwards. | `No data sources are loaded yet` in a `role="status"` `p`. No `Available now` group and no count note. `Not available yet` (if any announced or awaiting) and `Other data used` are still shown. Manifest restored and a reload shows step 2 again. | not run |
| 4 | 503 (6.3) | Make the backup. Rename: `Rename-Item data\processed\manifest.json manifest.moved.json`. Reload the page. Restore: `Rename-Item data\processed\manifest.moved.json manifest.json`. | `Data source information is not available yet` in a `role="status"` `p`. No lists, no EEZ item. After the restore, a reload shows step 2. | not run |
| 5 | Unreachable (6.3) | Stop the uvicorn server (Ctrl+C) while the page stays open. Reload the page from cache, or use DevTools Network "Offline" and reload the app. Restart the server afterwards. | `Data source information could not be loaded` in a `role="status"` `p`. The rest of the app does not break (no uncaught error in the console from the sources panel). | not run |
| 6 | Long label and URL at 360 px (6.6, 9.4) | DevTools device mode, width 360 px. Use a source with a long label (temporarily via a backed-up manifest, or an existing long label such as `EBSA: ecologically or biologically significant areas`) and check the long DOI URL in the EEZ citation. | Long label and the `https://doi.org/10.14284/699` URL wrap inside the card. No horizontal scrollbar caused by the sources card, no clipped text. **Known, out of scope:** the page as a whole may still show a layout issue at 360 px because the sidebar is a fixed 320 px (design.md, Risks). Record that separately and do not fail this step for it. | not run |
| 7 | Keyboard order, links only (9.2) | Click the page background, then press Tab repeatedly until focus reaches the Data sources card. | Inside the card the only tab stops are links (citation URLs, for example the DOI link), in reading order. No other element in the card takes focus. A visible focus indicator shows on each link. | not run |
| 8 | Screen reader announcement (9.3) | With a screen reader on, reload the page. Repeat for steps 3, 4 and 5. | The `role="status"` message is announced: `Loading data sources...`, then the result message in the empty, 503 and unreachable cases. On success the catalogue is readable with headings `Data sources`, `Available now`, `Not available yet`, `Other data used`. | not run |
| 9 | Text-only state, grayscale (9.4) | Enable grayscale (OS colour filter, or DevTools Rendering "Emulate vision deficiencies: Achromatopsia"). View success and one message state. | Every state is understood from text alone: `Announced` and `Release date reached, data not loaded yet` are written out, category names are words, and no meaning depends on colour. | not run |
| 10 | Link opens in a new tab (9.6) | Click the DOI link in the `Other data used` item. Inspect it in Elements. | Opens in a new tab and the app tab stays as it was. The anchor has `target="_blank"` and `rel="noopener noreferrer"`. | not run |
| 11 | IMMA licence line (3.2) | In success state, read the IMMA item. | Line `Licence: CC BY-NC-SA 4.0 (non-commercial use only)`, plus `Cite as: IUCN MMPATF (2025) Global Dataset of Important Marine Mammal Areas (IUCN-IMMA).` | not run |
| 12 | MPAtlas note (6.6) | In success state, read the MPATLAS item (and any other available source with no release week). | The note `Used for statistics, not drawn on the map.` shows for any available source without a release week, and the meta line reads `<id> · Supplementary, no release week · <count> regions · <category>`. Sources with a release week do not show the note. | not run |
| 13 | Reload after a rebuild (2.5) | With the server running (no restart), run the normal data rebuild, or after the backup change one `record_count` in `data/processed/manifest.json`. Reload the page. Restore the manifest if you edited it. | The panel shows the new build line and the new counts after a plain reload, with no server restart. | not run |

## Sign-off

| Field | Value |
|---|---|
| Tester | |
| Date | |
| Browser and version | |
| Screen reader | |
| Manifest restored and `.bak` removed | not run |
| Overall | not run |
