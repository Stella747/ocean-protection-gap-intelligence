# Manual checklist: standing banner and reveal the gaps

**Status: NOT AUTOMATED and NOT YET RUN.** Every Result below is `not run`. A person
runs this in a browser and fills in `pass` or `fail` (with a note).

Spec: `.kiro/specs/insights` (task 4.2). Requirements: 3.4, 4.6, 6.2, 6.5, 8.4 and
the banner and reveal behaviour of Requirements 1, 4, 5 and 6.

## Prerequisites

- From the solution root (`c:\dev\sharkydefense-poc\solution`), start the server yourself:

```powershell
.venv\Scripts\python.exe -m uvicorn backend.api.main:app --reload --port 8000
```

- Open http://localhost:8000/ in a current Chrome, Edge or Firefox with DevTools.
- Gap data is built (`data/processed/gaps/week3.parquet` exists).

### Gap data safety (step 9)

Rename and restore; never delete:
`Rename-Item data\processed\gaps data\processed\gaps.moved`, then after the step
`Rename-Item data\processed\gaps.moved gaps`, and restart the server (gap files are
cached on first read).

## Steps

| # | Item | Action | Expected | Result |
|---|---|---|---|---|
| 1 | Banner on load (1.1, 1.7) | Load the page. Repeat with JavaScript disabled in DevTools. | The banner reads `Indicative findings only. An area with no protection status may still be ecologically important, and nothing on this map is a recommendation to protect an area.` above the sidebar and map, in both cases. | not run |
| 2 | Banner at 360 px (3.4) | DevTools device mode, 360 px wide. | The banner wraps to several lines and stays fully visible. The page has no vertical scrollbar caused by the banner, and the map's bottom edge is inside the window. The fixed 320 px sidebar squeezing the map is a known, separate issue. | not run |
| 3 | Banner at 200% text (3.4) | Browser zoom 200% (or text size 200%) on a desktop width. | Same as step 2: banner fully visible, nothing hidden or overlapped. | not run |
| 4 | Banner and screen reader (3.1, 3.2) | Screen reader landmarks list; then change filters. | A banner landmark named "About these findings" is listed and read before the sidebar heading. It is not re-announced when filters change. | not run |
| 5 | Reveal on (4.1, 4.5, 5.1) | Tick "Show gaps". | The note `A gap means no protection was found in the source data. It is indicative, not a recommendation to protect the area.` appears under the toggle at once. When the gaps arrive, WDPA fills fade lighter and their outlines stay as strong as before. The magenta hatched gaps fade in. The legend adds `Protected areas are dimmed while gaps are shown.` The banner is still visible. | not run |
| 6 | Note announced once (5.4) | With a screen reader, tick "Show gaps", then change a gap type checkbox and the country. | The note is announced once when gaps turn on, and not again on the later changes. | not run |
| 7 | Redraw stays dimmed (4.4) | With gaps on, change the dataset filter or pick a country. | Redrawn protected areas are dimmed straight away. There is no flash back to full fill. | not run |
| 8 | Reveal off (4.3, 5.2) | Untick "Show gaps". | Protected fills fade back to normal. The note and the legend dim line disappear. Gaps are removed. | not run |
| 9 | No dim without gaps (4.6) | (a) Gap data renamed away (see safety rules), reload, try gaps. (b) Stop the server with the page open, then toggle gaps. (c) Pick filters with no gaps (for example a gap type with no data). | Protected areas are never dimmed. The existing messages show: `Gap data has not been built yet.` (toggle disabled), `Could not reach the server.`, or `No unprotected important areas for these filters`. | not run |
| 10 | Reduced motion (6.2) | DevTools Rendering: emulate `prefers-reduced-motion: reduce`. Repeat steps 5 and 8. | The end states appear instantly, with no fade. | not run |
| 11 | Map stays responsive (6.5) | Pan and zoom during the fade in step 5. | Panning and zooming respond with no stutter. | not run |
| 12 | No long task (8.4) | DevTools Performance: record while toggling "Show gaps" on and off with week 3 data. | No long task over 100 ms caused by the restyle. Record the longest task seen. | not run |
| 13 | Fade support | In step 5, watch the protected fills closely. | Either a short fade (expected in current Chrome, Edge, Firefox) or an instant change. Record which, per browser. Both are acceptable. | not run |
| 14 | Not colour alone (7.1, 7.2) | DevTools Rendering: emulate achromatopsia with gaps on. | Gaps stay distinguishable from protected areas by their hatch and heavier outline, and the legend names both in text. | not run |

## Sign-off

| Field | Value |
|---|---|
| Tester | |
| Date | |
| Browsers and versions | |
| Screen reader | |
| Gap data restored (step 9) | not run |
| Overall | not run |
