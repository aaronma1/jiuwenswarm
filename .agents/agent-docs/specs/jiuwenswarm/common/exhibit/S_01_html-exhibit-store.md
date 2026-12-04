---
id: S_01_html-exhibit-store
title: HTML exhibit storage and prompt versioning
type: S
author: Arshia Zakeri Rad
author_email: zrr.arshia@gmail.com
modules:
  - jiuwenswarm/common/exhibit
  - jiuwenswarm/agents/harness/common
files:
  - jiuwenswarm/common/exhibit/store/store_local.py
  - jiuwenswarm/common/exhibit/exhibits.py
  - jiuwenswarm/agents/harness/common/rails/exhibit_format_rail.py
  - jiuwenswarm/agents/harness/common/tools/exhibit_tool.py
---

# HTML exhibit storage and prompt versioning

Each workspace stores its exhibits in `exhibits/exhibits.sqlite3`. The gallery and exports read committed HTML, including inline scripts and styles, by exhibit ID and version. The database also stores per-exhibit interactive data, cached layouts and pictures, selected views and gallery pin order.

Within a chat prompt, `show` checks authored HTML, an HTML file, or patches and stores a private candidate. The host identifies the prompt across format dialogs and resumes. The owning prompt can read and refine its candidate. A same-title retry reuses its exhibit and selected format. Each successful check returns a draft ID. Starting a refinement invalidates the previous draft ID, including when the refinement fails.

The agent calls `publish` with the exhibit ID and latest checked draft ID after completing the requested edits. The store commits the HTML, version metadata, layout and prompt association atomically and removes the draft. Only publication returns a new gallery version and its chat card. Repeating publication for the same prompt and exhibit returns the committed version. If another prompt published an intervening edit, publication rejects the stale candidate and the agent can read the current page and reapply its edits. Abandoned drafts are reclaimed on new draft creation after 30 days.

The viewer persists interactive values through `window.exhibit.get` and `window.exhibit.set`. These operations share data across versions and reloads. Independent data writes run in SQLite write transactions.

A draft can be published by full exhibit ID, six-character code, or exhibit reference. Each form resolves to the same publication on retry. Supplying a missing draft ID allows the agent to retry publication within the same prompt.

Deleting an exhibit removes its private drafts across prompts in the same transaction. An edit still being checked when deletion commits must fail if it later attempts to stage a draft for that exhibit.
