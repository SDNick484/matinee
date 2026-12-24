# Tactile redesign: the collection and the title page

Status: chosen by the owner on 2026-12-23 from a blind comparison of 14 designs. The prototype is the reference for
the look; this file says how it lands in the real app and where the app differs from it.

## Intent

The collection answers "what should we watch tonight, and where is it?" first, and "do we already own this, and in
which format?" second. Today the grid shows a poster and format chips, and the shelf is one more tap away.

- Every row ends in a format chip and a place: `4K UHD` then `Shelf 1 · Family Room`, or `Digital 4K` then
  `Movies Anywhere`.
- The house is the navigation: a rail of places filters the list.
- A title opens beside the list on a wide screen, and as a page on a phone.
- On the title page the copies come right after the title, and "+ Watched Today" is always in the first view.

## Unchanged

Colors, format chips, and Figtree; every existing action; the hash routes and query parameters; the public and editor
split; per-copy tracking with no box sets; one rating per title. No schema change, no new setting, no dependency.

## Layout

| Width | Shell | Collection | Title page |
|---|---|---|---|
| under 768 px | top bar, menu, one button docked at the foot | rows, menus as bottom sheets | a page, "+ Watched Today" docked |
| 768 to 1099 px | the same bar and menu | a table with Where, Rating, and Last watched | a page, docked button |
| 1100 to 1239 px | a 256 px rail and one raised panel | the same table | replaces the table |
| 1240 px and up | the rail and two panels | narrows to 348 px beside an open title | beside the list |

- **Rail** (`#nav-actions`): Movie Night, the places, then the pages. Under 1100 px the same element is the menu
  behind the top bar's button, without the places (the Where filter has them).
- **Places** come from `/facets`: Everywhere, each location with the copies in it and under it, and Digital. They set
  `location_id`, or `medium=streaming` for Digital, and keep the other filters.
- **Rows or Posters** is a toggle, remembered on the device (`matinee.look`). Rows is the default.
- **Beside an open title** the list keeps its own filters and scroll position. A filter or search there changes the
  list and the address "Collection" goes back to, not the open title. A write on the title refreshes its row.
- **Menus** use the browser's top layer (`popover="manual"`), so no scroller or panel can clip them.

## Title page, in order

Title, year, runtime, certification, genres, and series; Play (editors, when a copy can play); outside scores; lists;
"+ Watched Today" with who watched; Where it is (the copies); Household rating; Overview; Watch history with Log a
watch; Wanted. Refresh from TMDB, Change cover, Use TMDB poster, and Delete title are in a More menu.

- Logging a watch offers Undo, which deletes that watch. Home Assistant has already been told by then.
- Deleting a copy, a watch, a title, or a cover asks in the app's own dialog, which names what goes and what stays.
- Who watched is one choice shown twice (beside "+ Watched Today" and in Log a watch). Both always agree.

## Where the app differs from the prototype

The prototype was drawn from an older checkout. These came later or were not in it, and keep working:

- **Play on TV**: the ▶ is at the end of a row and on a poster; the title page shows every way it can play.
- **Offline**: the offline line stays under the top bar, and an editor's controls outside the page are disabled too.
- **Prices, calendar, settings, and Ask** keep their markup and take the new surfaces, type, and controls.
- The blurred backdrop behind the title is gone, as in the prototype.
- "Personal Rating" becomes "Household rating", which is what it has always been.

## API

Public and editor `/titles` rows gain `copies` (`kind`, `format`, `service`, `location_path`), `runtime`, and
`certification` (the override when there is one). All of these are already public on `/api/titles/<id>`. No editor-only
copy field is added: `tests/test_privacy.py` covers it. Copies are read in one query for the whole list. `/facets`
gains `copy_counts` (`total`, `digital`). MCP already returns copies and locations, so it does not change.

## Approaches considered

1. **Restyle and restructure the existing modules (chosen).** Keeps ids, handlers, races, focus, and offline rules
   that the browser tests cover.
2. Port the prototype's own script. Closer to the picture, but it has none of the app's error handling, stale-answer
   guards, or later features.
3. CSS only. Cannot give the rows a place, the split view, or the new order of the title page.

## Tests

- API: the shape of a row for a visitor and an editor, the override, and the order of copies.
- Browser, 412 px: rows show format and place; menus are sheets; "+ Watched Today" is in the first view; Undo.
- Browser, 1440 px: the title opens beside the list, a filter there keeps the title, places filter, no side scroll.
- Privacy: a visitor sees no Ask, no who watched, no notes, and no trace of either.
