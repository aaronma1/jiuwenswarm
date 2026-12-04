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
  - jiuwenswarm/common/exhibit/store/migrate_files.py
  - jiuwenswarm/common/exhibit/exhibits.py
  - jiuwenswarm/agents/harness/common/rails/exhibit_format_rail.py
  - jiuwenswarm/agents/harness/common/tools/exhibit_tool.py
---

# HTML exhibit storage and prompt versioning

The workspace owns `exhibits/exhibits.sqlite3`. On first access the store reads the original flat-file layout and the later per-version folder layout. The schema and import commit together. The original files stay in place. Subsequent opens read SQLite, including after an imported exhibit is deleted.

A version stores the authored HTML, including its scripts and styles, plus its record and optional layout. Each exhibit has shared page data, a selected view and version, and gallery thumbnails. The gallery retains pin order. The viewer and HTML-based exports address an exhibit by its existing ID and version number.

The agent supplies HTML, a local HTML file, or patches to the latest page. The host identifies the user prompt. The first accepted change creates a version. Subsequent accepted changes to that exhibit in the same prompt refine that version, invalidate its cached layout and pictures, and preserve its creation timestamp. Reads, unchanged submissions and failed checks add no version. A later prompt that changes the page creates the next number. A late write from a prompt that already owns a historical version is refused. A direct store save outside a chat prompt appends a version.

A page commit saves HTML, metadata, layout and prompt association in one SQLite transaction. A stale patch must be reapplied to the current page. Concurrent saved-data operations update keys within write transactions.
