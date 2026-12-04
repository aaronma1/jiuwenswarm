---
id: F_20261205_0112_html-exhibit-sqlite
title: Persist HTML exhibits in SQLite and group changes by prompt
type: F
author: Arshia Zakeri Rad
author_email: zrr.arshia@gmail.com
modules:
  - jiuwenswarm/common/exhibit
  - jiuwenswarm/agents/harness/common
  - jiuwenswarm/channels/web/frontend/src/features/exhibits
files:
  - jiuwenswarm/common/exhibit/store/store_local.py
  - jiuwenswarm/agents/harness/common/tools/exhibit_tool.py
  - jiuwenswarm/agents/harness/common/rails/exhibit_format_rail.py
  - jiuwenswarm/channels/web/frontend/src/features/exhibits/galleryModel.ts
designs: [D-20261202-0506-exhibit-native]
---

# Persist HTML exhibits in SQLite and group changes by prompt

The user requested a branch from the HTML workflow in develop at `2ded23fde`. The existing native exhibit design supplies the tool, validation and viewer. This branch implements the storage and versioning change described in [the store contract](../specs/jiuwenswarm/common/exhibit/S_01_html-exhibit-store.md).

The local store imports existing exhibits in one transaction. Keeping the HTML as authored preserves interactive pages, existing links, and historical exports. A unique database constraint associates each prompt with at most one version per exhibit. The format rail retains prompt identity across the existing preset dialog. Each successful show still returns a usable chat card. Cached gallery pictures account for refinements with the same version number.

The exhibit Python suites exercise the tool, prompt rail, store, gateway, browser checks and exports. Regression coverage includes one creation followed by several refinements, a subsequent edit, a steering message, stale writes, both import layouts, rollback and reopening the database. The frontend exhibit viewer tests cover the thumbnail cache key. The opt-in real-model scenarios also assert one version for creation and one for the next edit. External model execution is outside the verification recorded here.

## Final-only publication

The development branch now starts directly in SQLite. The earlier filesystem import was removed at the user's request before deployment. The initial per-show gallery update has also been superseded. Checked candidates stay private until explicit publication. A failed refinement invalidates earlier draft tokens. The regression suites exercise retries through the format rail, publication replay and stale concurrent edits. The authoring tool reports unsupported browser storage calls with the exhibit persistence API needed to correct the page.

## Draft cleanup and publication retries

Deletion now cleans up every prompt’s draft for the exhibit, and staging an edit verifies its parent still exists under the same write lock. New exhibits can still be staged before their first publication. Publication uses the stored exhibit ID for replay and cleanup, including when the agent supplies a short code. The rail distinguishes a missing draft ID from a supplied one. The HTML check recognizes quoted browser-storage properties in scripts and event handlers while preserving examples in comments and strings.

Regression cases cover a draft checked concurrently with deletion, short-code publication and replay, an agent correcting a missing draft ID after three failures, and bracket access to browser storage.
