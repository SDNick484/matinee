# Tactile redesign: plan

Spec: `docs/superpowers/specs/2026-12-23-tactile-redesign-design.md`. One branch, one PR.

1. **API.** Tests first: `copies`, `runtime`, `certification` on `/titles`; `copy_counts` on `/facets`; no private field.
2. **Shell.** `index.html`, `router.js`, `shell.js`: the rail and menu as one element, places, the docked button, two panels.
3. **Menus.** `core.js`: popovers in the top layer, placed beside their button or as a sheet.
4. **Collection.** `grid.js`: rows and posters from one markup, the list's own query, the split view.
5. **Title page.** `detail.js`: the new order, Undo, the More menu, the app's confirm dialog.
6. **Skin.** `style.css`: surface steps from the existing tokens, one weight, hairlines; the other pages take it too.
7. **Tests.** Update the browser tests for moved controls, add `tests/test_tactile_ui.py`, check every page at 360, 412, 768, 1100, and 1440 px.
8. **Docs.** README and `docs/tokens.html`.
