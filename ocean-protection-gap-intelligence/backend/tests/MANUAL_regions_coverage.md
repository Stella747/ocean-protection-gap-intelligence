# Manual checklist: regions coverage (view-based map)

**Status: NOT AUTOMATED. RUN by the user on 24 Nov 2026 against http://localhost:8017/.**
Steps 1 to 6 reported working one by one. Step 7 FAILED at first (countries and EEZs not clickable,
grab cursor over them; fixed in commit 7c2e4a8, see the regions-coverage task notes); after the fix
the user re-ran and reported "all tasks look good" for the rest. Not recorded: the browser and
version, the redraw time asked for in step 6 (so requirement 5.4 rests on the user's judgement that
redraws are fine, not on a number), and whether the optional step 17 (WDPA from the view-based path)
was run. The Result column below is therefore blank.

Spec: `.kiro/specs/regions-coverage` (task 3.1). Requirements: 1.1 to 1.5, 2.1 to 2.6, 3.x,
5.4, 6.1 to 6.4, 9.

This is the only place the things that headless Edge cannot show are checked: how fast the map
draws, how clicks feel on the canvas layer, and whether the point sites appear.

## Prerequisites

- Start the server yourself from `c:\dev\sharkydefense-poc\solution` on a fresh port (older
  servers do not have `bbox` and `zoom`):

```powershell
.venv\Scripts\python.exe -m uvicorn backend.api.main:app --port 8017
```

- Open http://localhost:8017/ in a current Edge or Chrome with DevTools, **Network** tab open
  (filter "regions"), Console open. Press Ctrl+F5.
- This machine has no `data/processed/layers/wdpa.geojson`, so WDPA shows "not built yet" and
  unticks itself. That is expected here. To look at WDPA drawn from the view-based path instead,
  see step 17.
- The local snapshot is week 3 (EBSA and IMMA; no KBA), so KBA stays empty.

## Steps

| # | Do this | Expected | Result |
|---|---|---|---|
| 1 | Load the page | The map stays on the whole world (it no longer zooms itself). `#regions-status` reads like "Showing 348 of 659 regions in this area. 311 are too small to see at this zoom: zoom in to see them." One `/regions?...zoom=2&bbox=-180,-90,180,90&datasets=EBSA,IMMA` request. | |
| 2 | Zoom into the Caribbean with the + button or the wheel, to zoom 6 | After you stop, one request with `zoom=6` and a `bbox`; more regions appear (hundreds). The status line numbers change once, not during the zoom. | |
| 3 | Pan a little inside the area | **No** new request (Network tab stays quiet). | |
| 4 | Pan far (to Europe) | One new request after you stop; the shapes fill in. No blank map in between (the old layer stays until the new one is ready). | |
| 5 | Drag the map quickly for a few seconds, then stop | At most one request after you stop. | |
| 6 | Zoom out to the world and in again several times | Smooth; the map never freezes for more than a moment. **Write down how long a redraw takes at the biggest view** (for example Europe at zoom 5): ______ s. Target: 1.5 s for about 2,000 features (requirement 5.4). | |
| 7 | Click a region (any shape) | The "Selected region" panel shows its name, dataset, category, countries and area. Try a thin shape and a big one: clicks land where you expect. | |
| 8 | Click the empty sea / a country | The country is selected as before (national view still works). | |
| 9 | Tick only IMMA (untick EBSA) | The map shows IMMA only; "By dataset" lists IMMA only; the status line follows. | |
| 10 | Type `reef` in the name search | Only regions with "reef" in the name; status says how many. Clear it: they come back. | |
| 11 | Select Fiji (country search) | The map goes to Fiji and loads its regions; the Pacific across the 180th meridian shows regions on both sides of the date line. | |
| 12 | Untick every dataset | The map draws nothing and says "Tick a dataset to show it on the map". Tick IMMA again. | |
| 13 | Tick KBA (no data in this snapshot) | The status says "No data loaded for KBA" (and no error in the console). | |
| 14 | Turn on "Show gaps" | The protected areas dim (as before) and the gaps appear; turning gaps off restores them. | |
| 15 | Look at the legend | Rows for the drawn datasets, the IMMA citation; no duplicated rows. | |
| 16 | Point sites | They exist in WDPA only (480 points). See step 17 to see them. | |
| 17 | Optional, to see WDPA from the view-based path: in `frontend/js/regions.js` set `FULL_LAYER_DATASET = null` and in `frontend/app.js` comment out `initWdpaFull();`, reload, tick WDPA, zoom into the Caribbean | Hundreds of WDPA shapes appear as you zoom (about 400 at zoom 6 instead of 100); WDPA points appear as small circles from zoom 6 only. **Undo both edits afterwards** (`git checkout frontend/js/regions.js frontend/app.js`). | |
| 18 | Stop the server, then pan the map | "Could not reach the server." in the status line; the shapes already drawn stay on the map. Restart the server: the next move loads again. | |
| 19 | Keyboard and screen reader | The status line is announced once per load (not while you drag). | |
| 20 | Console | No errors beyond the known notices. | |

## Result

Fill in: date, browser and version, the redraw time of step 6, steps failed (with notes).
