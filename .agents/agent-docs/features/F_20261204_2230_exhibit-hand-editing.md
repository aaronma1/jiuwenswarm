---
id: F_20261204_2230_exhibit-hand-editing
title: Hand editing of exhibits in the viewer
type: F
author: aaron
author_email: aaronma230@gmail.com
modules: [jiuwenswarm/common/exhibit, jiuwenswarm/extensions/exhibit, jiuwenswarm/agents/harness/common/tools, jiuwenswarm/resources/exhibit, jiuwenswarm/channels/web/frontend]
files: [jiuwenswarm/common/exhibit/source.py, jiuwenswarm/common/exhibit/exhibits.py, jiuwenswarm/common/exhibit/store/store.py, jiuwenswarm/common/exhibit/store/store_local.py, jiuwenswarm/common/exhibit/store/store_remote.py, jiuwenswarm/common/exhibit/kit.py, jiuwenswarm/extensions/exhibit/extension.py, jiuwenswarm/agents/harness/common/tools/exhibit_tool.py, jiuwenswarm/resources/exhibit/kit/edit.js, jiuwenswarm/resources/exhibit/kit/edit.css, jiuwenswarm/channels/web/frontend/src/features/exhibits/ExhibitViewer.tsx, jiuwenswarm/channels/web/frontend/src/features/exhibits/exhibitEdit.ts]
designs: [D-20261202-0506-exhibit-native]
---

# Hand editing of exhibits in the viewer

## Scope

Users edit an exhibit directly in the viewer, following PowerPoint's model, for quick fixes: a typo, a sentence, removing a section, a bigger chart, a nudge. Editing is always on (no Edit mode) in the Page, Slides and Document views, both in the chat's right-hand pane and on the Exhibits page. Not in scope: snapping, alignment guides, grouping, and editing parts that the page's own script draws.

## Interaction

- Click selects the nearest editable element; a second click inside the selection selects the child under it; Shift-click adds to the selection. Selected elements get a box with 8 resize handles.
- Buttons, inputs, links and other controls: the first click selects; a click on the already-selected control, or Ctrl/Cmd-click, uses it.
- Drag moves an element within the box that would clip it: the slide's content area, a document page, or a card that hides its overflow; otherwise the page. Arrow keys stop at the same edges. Before this limit (added 2026-12-04), an element dragged off its slide was hidden and could not be clicked again. The offset is stored as the CSS `translate` property, so it stays with the element's section in every view. Dragging never reorders the page: the Slides and Document views are cut from the page's order, and a drop-to-reorder (in the first version) broke the slides, so it was removed on 2026-12-04.
- Resize sets `width`/`height`. Charts re-lay out through their ResizeObserver; diagrams copy the size onto their wrapper.
- Double-click on a text block makes it editable. Paste is plain text only; the edit is saved on blur or Esc.
- Keys: Delete, Esc, arrows (1 px; 10 px with Shift), Ctrl+C/V/D/B/I, Ctrl+Z/Y.
- The toolbar appears when something is selected: bold, italic, size, colour, alignment, insert heading/paragraph, duplicate, delete, undo, redo. While typing, it formats the highlighted words; otherwise, the selected blocks.
- Clicking a part the page's script draws selects its nearest editable container, and the toolbar offers "Ask the agent". That puts a reference to the part into the chat box.

## Toolbar (revised 2026-12-04)

The edit bar is always shown under the header. It never appears or disappears, so the page doesn't jump. Buttons carry a word next to the icon; B and I stay as letters. A button that can't be used right now is greyed out.

- **Slides:** Undo, Redo | Add slide, Delete slide | B, I.
- **Document and Page:** Undo, Redo | Add section, Delete | B, I.
- **Add slide** inserts a new slide after the current one: a `<section class="ex-slide">` with a heading and a paragraph (`insert` with `tag: "slide"`), then shows it.
- **Add section** inserts the same pair after the block holding the selection, or at the end of the page.
- **Delete slide** deletes the current slide's `<section class="ex-slide">`. A "Slide deleted" message offers Undo.
- Undo and Redo are greyed out according to `can_undo` / `can_redo` in the edit results.

Text size, colour, alignment, the insert menu and duplicate were removed from the bar because they were hard to understand. The keyboard shortcuts stay.

Known limits:
- Slides are the page's own `<section class="ex-slide">` elements (since 2026-12-04; the Slides view no longer cuts a page at its headings or carries a section on to a "(continued)" slide, so Slides exhibits made before then show nothing until rewritten). A slide is a fixed box. Dragging on a slide follows Google Slides: an element can go anywhere, even partly off the slide, as long as 40 px of it stay in the viewer window. The viewer shows what hangs off the slide (`edit.css` lifts the clipping of the shown slide while editing); export and the gallery picture still cut at the slide edge.
- Right after the page reloads (after Add slide, for example), keyboard focus is outside the viewer, so Ctrl+Z needs a click in the viewer first. The Undo button always works.

## Design

The live DOM can't be saved back. The Slides and Document layouts move nodes into wrappers and write inline sizes, the Document view splits paragraphs, and charts and diagrams add generated markup. Instead:

1. `exhibit.page` with `edit: true` stamps the stored HTML (`source.stamp`). Each element whose end tag is explicit, plus void elements, gets `data-ex-id`: the ordinal of its start tag. Elements whose content is only allowlisted inline markup also get `data-ex-text`. Nothing is stamped in `head`, `template`, `noscript`, `textarea` or `title`, nor inside `svg` or `math`. `kit/edit.js` and `kit/edit.css` are injected first in `<head>`.
2. `edit.js` reports operations by id over the `exhibit-edit` postMessage channel. The ops are `style`, `text`, `delete`, `move`, `duplicate`, `paste` and `insert`.
3. The `exhibit.edit` RPC validates the ops and applies them to the stored text by span (`source.apply_ops`). Every byte outside the touched spans stays unchanged, so the agent's `{old, new}` edits keep matching. The validation allowlists the style properties, checks values with regexes (no `url(`), sanitises the inline HTML, and allows at most 50 ops per call.
4. A request carries `base_rev`, the sha1 of the version's text. A mismatch is refused as `stale` and the viewer reloads.
5. Ops that add or remove tags return `shifts`, and the frame renumbers its stamps. Structural ops, undo and redo reload the frame instead.

The frame runs untrusted script and could forge ops. Forged ops can only change this exhibit, which that script could already change, and the backend validation still applies.

## Versions and the agent

- **One version per viewer visit, kept as a draft until the visit ends.** Since the storage moved to the Exhibit plugin's store contract (PR #4), a version is created once and never replaced. So a visit's changes go to the exhibit's draft instead: a record (`edit_session`, `since`, `heartbeat`, the current page and the undo and redo lists) and its pages, kept through six functions added to the store contract (`load_exhibit_draft`, `save_exhibit_draft`, `delete_exhibit_draft`, `load_draft_page`, `save_new_draft_page`, `delete_draft_page`; the local backend keeps them in the `hand_edits` and `hand_edit_pages` tables of the exhibit SQLite database, removed with the exhibit; the remote one is not written yet, like the rest of it). These are not the agent's per-prompt drafts from PR #6 (`find_draft`, `stage_version`, `publish_draft`). Each draft page is written once; undo and redo only move which one is current. While the draft has changes, `exhibit.get` lists it as the next version (`draft: true`) and `exhibit.page` serves it under that number, so the viewer edits it like a version. It becomes one new version with `author: "user"` and the visit's `edit_session` when the visit ends (release), when another visit edits the exhibit, or when the visit goes back to an older version; a draft whose changes were all undone saves nothing. Editing from an older version builds the draft from that version.
- **The user wins.** The draft's heartbeat (a change, or every 30 s) is the hold. While it is under 90 s old, the agent's `show` is refused with `user_editing` (checked before the page check and again before the version is saved), and so is `publish` of a staged agent draft; once the user's draft becomes a version, publishing a draft staged on the older page fails with `version_conflict`, so the agent shows its change again on top of the user's version. The tool tells the model to tell the user and wait. The hold lifts, and the draft becomes a version, when the user sends a chat message (`InputArea` releases the holds of exhibits open in that chat) or the viewer closes. A tab that died leaves a draft whose heartbeat runs out: it becomes a version the next time the agent shows or reads the exhibit, before the agent's own change.
- **What the agent is told.** `show` and `read` results say when the latest version was edited by hand. Nothing is added to the next chat message.
- **Gallery pictures.** Nothing changes for them: a version's page never changes after it is saved, and a draft is not pictured.

## Frame reloads

Every page load mounts a new frame. Previously the same HTML again (after Undo, or switching back to the version the frame was opened on) did not reload a frame whose page had been changed live. That frame never reported back: no slide counter, a 10-second loading cover, and a stale layout.

## Versions and the viewer

The viewer sends `from_version` only when the user picked an older version, or opened one from an earlier card. Otherwise the edit goes to the latest version with `base_rev`. A page the agent replaced in the meantime is then refused as `stale`, and the viewer reloads the latest version. Found by the browser test suite: before this fix, an edit made after the agent's save was built on the old page, and the agent's change was silently dropped from the latest version.

## Hand offsets and the Slides and Document views

A drag is stored as an inline `translate`, so it moves the element on screen but not in the page's layout. The Slides and Document views measure on-screen boxes, so a moved element misled them. A paragraph dragged far down and to the right overlapped the next heading's row. Its container then looked like side-by-side columns, stayed one block, and every slide collapsed into one when the edited version was opened again. A block dragged down also counted as overflow: it shrank its slide or added empty document pages.

Fix (2026-12-04): while these views lay out the page, the class `exhibit-unmoved` on `<html>` switches off inline `translate` values. `mold-blocks.js` (block splitting), `mold-slides.js` (the whole slide layout) and `document.js` (each pagination pass) set it. The offsets come back once layout is done, so a moved element shows where the user put it, clipped at its slide's or page's edge.

Checked by loading `kit.prepare_page` output in headless Chromium. The drag limit was checked the same way, with the edit layer turned on from a parent page: drags and 80 Shift+Arrow presses stopped at the slide body's edges in the Slides view and at the page's edges in the Page view. Before the fix, a paragraph moved by `800px 600px` gave 1 slide instead of 4, and one moved by `40px 2000px` gave 3 document pages instead of 1. After the fix, both give the same layout as an unmoved page.

## Verification (2026-12-04)

- `uv run pytest tests/unit_tests/common/exhibit tests/unit_tests/agents/test_exhibit_tool.py jiuwenswarm/extensions/exhibit/tests/backend tests/unit_tests/agentserver/test_exhibit_block_plumbing.py tests/unit_tests/agentserver/test_exhibit_format_rail.py --no-cov`: all passed.
- Frontend: `npm run test:exhibit-viewer` (including the new `tests/exhibitEdit.test.mjs`), `npm run test:i18n-locales` and `npm run build`: passed.
- Real app (`make start-debug`), driven by headless Chromium through Python Playwright, on the Exhibits page. Checked:
  - select; drag (saved as `translate`); text edit; select-then-click on a button; delete; chart resize (the chart re-lays out); undo and redo (store and frame); arrow nudge in the Slides view.
  - One "edited by you" version per visit, and the stored HTML changed only at the edited elements.
- Browser test suite (Python Playwright, run on 2026-12-04 after both fixes): 38 checks pass.
  - Selection, Shift-click, Esc, the two-click rule for controls, drag, arrow nudge, text editing, Bold and alignment on blocks, Italic on highlighted words, duplicate, copy/paste, insert, delete, undo, redo, Ctrl+Z.
  - Ask the agent on drawn parts, resize, the Slides and Document views.
  - The edit hold, which is released when the viewer closes or a chat message is sent from the chat pane.
  - One version per visit, editing an older version, the stale refusal, and an offset-only drag in the Slides view.
- Not run end to end: the agent being refused while the user edits and resuming after a chat message. It needs a live model turn; unit tests cover the store, the RPC and the tool. Also not run in a browser: the chat-pane viewer, the Document view, copy/paste and the format toolbar.

## Known limits

- In interactive exhibits, a control needs two clicks; this is the chosen trade-off.
- An edit followed by leaving the viewer open without chatting keeps the agent blocked on that exhibit until the viewer closes, a message is sent, or the heartbeat lapses.
- Moved blocks can overlap their neighbours. An element moved off its slide before the drag limit was added stays hidden; Undo, or picking the version before the move, brings it back. After a live delete in the Slides view, an empty slide stays until the next reload.
- `edit.js` has no automated browser test.

## Revisions 2026-12-07: red-team round 2 fixes

Five testers attacked the feature after the rebase onto the SQLite store (scripts in `~/Projects/exhibits/exhibit-editing-redteam/round2/`). These changes followed; the store contract (`store.py` FUNCTIONS) is unchanged.

- **Crash-safe write order.** Each draft function is its own SQLite transaction, so `exhibits.py` orders them: new draft pages first, then the draft record (the one write that changes what the draft is), then deleting pages it no longer lists. A call that fails part-way leaves the draft as it was or saved, plus at most unlisted pages, which later edits skip (page numbers only grow). Saving a draft as a version resumes a half-finished save (version written, exhibit record not) instead of leaving the viewer on the old version. A record whose current page is missing is treated as no draft rather than failing every call. The hand-edit tables are created by the first write only, so a read never waits for the write lock.
- **Only the visit itself, or a valid edit, ends a live draft.** `save_user_edit` checks the page, `base_rev`, the operations and the size before writing anything: a refused call, or one that changes nothing, leaves every draft alone and starts no hold. A valid edit from another visit still takes over (the other visit's draft becomes a version first). A heartbeat only refreshes the caller's own draft and answers `{holding}`; when it is false the viewer stops heartbeating, clears Undo/Redo, says so and reloads. `release` from the viewer passes its `edit_session` and ends only that visit's draft (or an expired one); a chat message still releases the open exhibit's visit. Edit session ids and revs with a trailing newline are refused.
- **Text being typed is not lost when the viewer closes.** Typed text is still saved when the text loses the focus (clicking elsewhere in the page, on the toolbar or outside the viewer), so one typing session stays one undo step and one stored page; a save after each pause was considered and dropped for that reason. While text is unsaved the frame reports it (`pending`) and the status reads "Unsaved changes" (back to its previous state if the text is typed back to what is saved). When the viewer closes, it saves any pending text after the saves already on their way, and only then releases the hold. A browser reload or a closed tab still loses unsaved typing.
- **Agent drafts and hand edits.** `publish` waits for the user only while the prompt still has a draft to publish, so a replay returns its version; a refused `publish` carries the same wait-don't-loop guidance as `show`; a conflict caused by the user's version says the staged changes were discarded. A second `show` in a prompt whose staged page was built on an older page (the user's edits became a version in between) is applied to the latest version instead, with a note that the earlier staged changes were dropped.
- **Header bar.** "Ask the agent" and the save status sit outside the scrolling edit buttons, so a narrow pane wraps the bar instead of hiding them; below 1100 px "Ask the agent" shows its icon only.

Verification: the exhibit Python suites (643 tests), the viewer tests (51), `tsc` and eslint pass; the round-2 repros for these findings were re-run against the restarted app (crash cases, refused and late calls, newline ids, closing with typed text, two tabs, publish replay and conflicts, status visibility from 340 to 1400 px). Still open: round-1 bugs 4, 5, 8-11, the unlocked page/rev read (bug 7), export and picture of the draft number, keyboard focus after undo, dropped rapid clicks, the bar's height changes.
