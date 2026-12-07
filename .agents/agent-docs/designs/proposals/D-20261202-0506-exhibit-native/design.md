---
id: D-20261202-0506-exhibit-native
title: Built-in Exhibits design
slug: exhibit-native
status: draft
stage: proposals
author: aaron
author_email: aaronma230@gmail.com
reviewers: []
created: 2026-12-02
updated: 2026-12-02
domain: tooling
modules: [jiuwenswarm/agents/harness/common, jiuwenswarm/server/runtime, jiuwenswarm/extensions, jiuwenswarm/channels/web/frontend, jiuwenswarm/resources, jiuwenswarm/common]
tags: [exhibit, artifacts, generative-ui, application-plugin, sandbox]
scope: Move the external Exhibit plugin 0.4.4 (tool, rail, skill, local HTTP server) into JiuwenSwarm as a built-in feature. Data moves into the profile data directory, exhibits show in the chat and in a side panel, and the gallery becomes a built-in sidebar page. MCP Apps is not changed, and IM and TUI channels do not display exhibits.
related: []
type: D
files: []
---

# Built-in Exhibits design

## 1. Purpose and how to read this document

Exhibit is currently an agent plugin (0.4.4) installed through Extensions. The agent writes one HTML page (a report, explainer, dashboard, calculator, tracker and so on); the plugin keeps its versions, opens it in the system browser, saves what the user enters, and exports it. This document proposes moving it into JiuwenSwarm as a built-in feature, so exhibits show inside the app.

Suggested order: the scenario table in chapter 2, the main flow diagram in 4.1 and the decisions in 4.2, then the questions in chapter 3 that need review. Chapter 5 is the detailed design and chapter 6 the phased work items. This is a pre-development design and has not been reviewed.

## 2. Background, goals and scope

### 2.1 Background

What the plugin has today (plugin repository jwswarm-plugin-exhibit, 0.4.4):

| Part | Today |
| --- | --- |
| Tool `exhibit` | Actions show / preset / list / gallery / read / open / delete / stop. Python standard library only. About 6,300 lines, most of it the embedded chart, diagram and page-part scripts (the "page kit" below) |
| Rail `ExhibitAskRail` | Asks how a new exhibit should open (Document / Slides / Freeform / None of the above, answer in chat), confirms deletes, makes the agent read the skill first, stops an identical failing call after 3 tries in a turn |
| Skill | When to make an exhibit and how to write one; about 260 lines |
| Local server | `http.server` inside the agent process, `127.0.0.1`, random port, random token in every URL. Serves the gallery, the viewer shell, the data API and export |
| Storage | `~/.exhibit/exhibits/<id>/`: `v1.html`, `v2.html`, …, `meta.json`, `data.json` |
| External dependencies | ECharts 5.5.1, Mermaid 12.3.0, html-to-image 1.11.11, downloaded from jsDelivr on first use and checked against SHA-256 hashes. PDF export and the page check use headless Edge or Chrome |

Verified problems:

- Exhibits only open in the system browser; the way back to the chat is the link or the gallery. The plugin runs its own server because a plugin cannot change the frontend.
- The server listens on a new port inside the agent process. In the enterprise edition the user's browser cannot reach that port. In the personal edition old links stop working after every restart.
- Storage is in `~/.exhibit`, outside the data root. The per-tenant `profile/` isolation of the enterprise edition does not apply to it, which breaks the AGENTS.md rule that user data goes through `get_profile_data_dir()`.
- The format-question rail must run just before the permission rail and delete its answer after reading it; otherwise the permission rail denies the resumed call. This depends on internal ordering and is fragile.
- Page text is English only, which does not meet this repo's zh+en rule.

What the host already has (verified in develop):

- **MCP Apps** (merged 2026-10-31): an `mcp_app` block in a tool result is rendered in the chat as a sandboxed iframe (`McpAppView.tsx`) and survives a session reload. It only supports inline display (`availableDisplayModes: ['inline']`, height clamped to 120–900 px), with no side panel or full screen. Every `tools/call` an app makes needs user approval. The `mcp_app` block is only produced by the patched `MCPTool.invoke`, and the RPCs only resolve real MCP clients (`jiuwenswarm/server/runtime/mcp/apps.py`).
- **The file preview allows scripts** (2026-11-04): `HTML_PREVIEW_SANDBOX` includes `allow-scripts` and not `allow-same-origin`.
- **Application plugins**: a built-in plugin can add a sidebar page (`extensions/*/frontend/index.tsx`, compiled into the main bundle) and register WebSocket RPCs with `channel.register_method` (see `extensions/video_duplex`). The SDK and the gateway live in the separate agent-gateway repository (pinned to commit e59a7ee in `pyproject.toml`).
- **Processes**: tools run in the AgentServer process; the gateway (web channel, application plugins, HTTP) is another process (`jiuwenswarm/app.py`). The only thing they share is the profile directory on disk.

### 2.2 Goals and key scenarios

| Scenario | Today (plugin) | Target |
| --- | --- | --- |
| User asks for a report, deck or small tool without naming a format | Format dialog, then a new tab in the system browser | Same dialog first; the reply contains an exhibit card that opens in the right-hand panel, without leaving the app |
| User asks to change an existing exhibit | New version, refreshed in the browser | New version; the chat card and any open panel show it, older versions can be picked |
| User ticks boxes or fills in inputs in an exhibit | Saved to `data.json`, the agent can read it back | Same, but no longer through a local port, and no approval per save |
| User opens the Exhibits sidebar page | Does not exist; the gallery is in the browser | An "Exhibits" page in the sidebar: search, previews, pin, rename, delete |
| Session reloaded or reopened | Old links are dead (port and token changed) | Cards still open |
| Enterprise edition | Browser cannot reach the agent process port; data not isolated per tenant | Data under the tenant's profile; all access through the gateway |
| Export PDF / PNG / HTML | Local server drives a headless browser | Same capability, started from the panel |
| Chinese UI | Page text in English | Viewer, gallery and page-part text in zh+en |
| Users with the old plugin installed | — | Old exhibits imported on first enable; the plugin is no longer needed (see chapter 7) |

### 2.3 Scope and non-goals

- In scope: built-in tool, rail and skill; storage under the profile; chat card, right-hand viewer panel and Exhibits sidebar page; saved data; versions; views (Page / Slides / Document); export; page check; zh+en text; import of old plugin data; a feature switch.
- Out of scope:
  - Extending MCP Apps to built-in tools (see R-01; a separate design).
  - Showing exhibits in IM channels (Feishu, DingTalk, WeLink) and the TUI; those get the title and a text description.
  - Web images, collaborative editing, share links.
  - New page kit features. The migration targets 0.4.4 behaviour.

### 2.4 Terms

- **Exhibit**: one interactive HTML page with all its versions, metadata and saved data, identified by `exhibit_id`.
- **View**: one of three ways to read the same page. Page = one scrolling column; Slides = cut at headings into 16:9 slides; Document = US Letter pages.
- **Shell**: the trusted UI around the exhibit: title, view switch, versions, export and the data bridge. Generated as HTML by Python in the plugin; a React component in this design.
- **Page kit**: the chart (`exhibit.chart`), diagram, page-part CSS and data API scripts added to exhibit pages.
- **Page check**: during `show`, the page is opened in a headless browser and refused or annotated (script errors, diagrams that didn't draw, text too small, etc.).

## 3. Constraints, assumptions and open questions

Confirmed constraints:

- The gateway and the application plugin SDK live in the agent-gateway repository. This design only uses capabilities it already has (RPC, static assets, bundled pages) and needs no change there.
- All paths are derived through `jiuwenswarm/common/paths.py`; file and process handling must work on Windows, macOS and Linux.
- User-visible text: `react-i18next` in the frontend, `jiuwenswarm.common.i18n.t` in AgentServer, zh and en updated in the same PR. Model-facing tool descriptions and the skill don't need both languages.
- Exhibit HTML is written by the model and is always treated as untrusted.

Key assumptions (to verify before implementation):

- A-1: RPC handlers of a built-in application plugin can read and write files under the profile directory, and see the same directory as AgentServer (true for the personal edition; in the enterprise edition it depends on the shared profile volume).
- A-2: the application plugin's `frontend_asset_root()` can point at `jiuwenswarm/resources/exhibit/`, and an iframe without `allow-same-origin` can load those assets with `<script src>`.
- A-3: a four-option question raised by a `ConfirmInterruptRail` is rendered by the existing `InlineQuestionCard` and resumed through `prepare_nonpermission_resume` without the permission rail denying it.
- A-4: a custom block in a built-in tool's result dict reaches the frontend as `raw_output` and is written to history, the same way the `mcp_app` block is (the path for non-MCP tools has not been traced).

Open questions (for review):

- Q-1: on by default, or behind a config switch first? Decided 2026-12-02 by the author: on by default (`exhibit.enabled: true`).
- Q-2: is adding ECharts acceptable, and should diagrams use the host's Mermaid 11.15.0? Interim answer (D-06): the plugin's exact versions are vendored, so neither the frontend dependencies nor the diagram kit change.
- Q-3: which browser runs PDF export and the page check: the plugin's Edge / Chrome / Playwright Chromium search order, or the browser runtime the host already ships?
- Q-4: how to handle the tool name clash when the old plugin is installed alongside the built-in feature (see chapter 7). Decided 2026-12-02 for phases 1–2: no special handling.
- Q-5: is "展品" the right Chinese name (it is the one the plugin manifest uses)?
- Q-6: in the enterprise edition, do the `exhibit.*` RPCs need `local_only=False`, and how are they authorized per tenant?

## 4. Overall design and trade-offs

### 4.1 Overview

The built-in tool in AgentServer writes exhibits to storage under the profile and adds an `exhibit` block to its result. The frontend shows that block as a card in the tool result; clicking it opens the React shell in the right-hand panel. The shell reads the page and data through RPCs of a built-in application plugin on the gateway, and puts the page in a sandboxed iframe. The Exhibits sidebar page reuses the same shell and RPCs. The agent process no longer listens on any port.

```mermaid
flowchart LR
    subgraph AS[AgentServer process]
        Tool[exhibit tool] --> Store[(ExhibitStore<br/>profile/exhibits)]
        Rail[ExhibitFormatRail] -. interrupt/resume .-> Tool
        Check[Page check<br/>headless browser] --> Tool
    end
    subgraph GW[Gateway process]
        Plugin[extensions/exhibit<br/>application plugin] --> Store
        Plugin --> Assets[resources/exhibit<br/>kit and libraries]
        Export[Export<br/>headless browser] --> Store
        Plugin --> Export
    end
    subgraph FE[Web frontend]
        Card[Chat card] --> Viewer[ExhibitViewer shell]
        Nav[Exhibits sidebar page] --> Viewer
        Viewer --> Frame[Sandboxed iframe<br/>exhibit page]
    end
    Tool -- exhibit block in result --> Card
    Viewer -- exhibit.* RPC --> Plugin
    Frame -- postMessage data bridge --> Viewer
    Frame -- script src --> Assets
```

Solid arrows are calls or data reads and writes; dotted arrows are interrupt and resume.

### 4.2 Key decisions

#### D-01 The shell becomes a host React component; the exhibit page stays in a sandboxed iframe

- Choice and basis: title, views, versions, export and the data bridge are trusted UI and are implemented as frontend components. The exhibit page goes into an iframe via `srcdoc` with `sandbox="allow-scripts"` (no `allow-same-origin`, matching `HTML_PREVIEW_SANDBOX`), with a CSP inserted. The isolation is the same as in the plugin; only the shell moves from a page the plugin server generates to a host component.
- Cost: the gallery and viewer HTML that the plugin generates in Python must be rewritten in React. This is the largest piece of work.
- Where it shows: 5.2 `ExhibitViewer`, `exhibitBridge`; verification V-03, V-04.

#### D-02 Don't display through MCP Apps for now

- Choice and basis: MCP Apps only displays inline, at most 900 px tall, with no side panel. Every data save from the page would be a `tools/call`, which by design needs user approval each time. The shell itself would also sit inside the sandbox. All three conflict with how exhibits are used.
- Cost: exhibits get their own rendering path next to MCP Apps.
- Related candidate: R-01.

#### D-03 Storage moves into the profile, layout unchanged

- Choice and basis: the root is `get_workspace_root_dir() / "exhibits"` (revised 2026-12-02 from `get_profile_data_dir()`: the workspace root follows the bound tenant, while the profile directory is shared across tenants), which gives per-tenant isolation in the enterprise edition. The layout inside stays `v<n>.html`, `meta.json`, `data.json`, so old data imports directly and plugin code can be reused.
- Cost: two processes write the same directory, so it needs locking (5.8).

#### D-04 Remove the local HTTP server

- Choice and basis: the gateway is already the server the frontend can reach. Pages, data and export become `exhibit.*` RPCs, and static assets go through the application plugin's asset route. No new port, no token, no `frame-ancestors` problem, and it works in the enterprise edition.
- Cost: the plugin's roughly 2,200 lines of server code are split up: routes become RPC handlers, and the HTML generation is replaced by D-01.

#### D-05 The format question becomes an interrupt owned by its rail

- Choice and basis: `ExhibitFormatRail(BaseInterruptRail)` with `interrupt_kind = ASK_USER` raises its own interrupt with `tool_names=["exhibit"]` (revised 2026-12-02: `ConfirmInterruptRail` only carries approve/reject answers, so it cannot offer Document / Slides / Freeform). Its questions set `allow_other: False`, a new opt-out in `interrupt_helpers._build_multi_questions`. The answer is read by interrupt owner, and the resume goes through `prepare_nonpermission_resume`, so the "run before the permission rail and delete the answer" workaround is no longer needed.
- Cost: the resumed call skips the permission rail. The exhibit tool only writes its own directory under the profile; there is no internal-write permission scope today, so the tool is classed `internal_readonly` (the `path_*` scopes would ask for approval on every call). Reviewers need to confirm this is acceptable.
- Holds if: A-3.

#### D-06 One source for the page kit and libraries

- Choice and basis: the kit scripts and CSS are taken out of the strings in `exhibit_tool.py` into `jiuwenswarm/resources/exhibit/`. ECharts 5.5.1, Mermaid 12.3.0 and html-to-image 1.11.11 (the plugin's exact versions) are vendored in `resources/exhibit/lib/` with a `LIBS.json` of SHA-256 hashes (no runtime CDN download, no new npm dependency). The frontend loads them through the application plugin's asset route; the page check and export read the same directory on the backend and inline it.
- Cost: about 6.3 MB more in the repository and install package (Mermaid is 5.5 MB); the open source notice is updated.
- Resolves Q-2 for now: no change to the frontend's own ECharts or Mermaid dependencies.

#### D-07 Page check stays in AgentServer, export moves to the gateway

- Choice and basis: the page check is part of `show` and its result goes back to the model, so it runs in the tool's process. Export is started by the user from the panel and runs in the gateway's RPC handler. Both share the browser lookup and rendering code in `jiuwenswarm/common/exhibit/`.
- Related open question: Q-3.

#### D-08 Feature switch and phased delivery

- Choice and basis: the backend setting `exhibit.enabled` controls whether the tool, rail and skill are assembled and what the application plugin's `is_enabled()` returns; when off, the UI entries are hidden. Delivery is in four phases (6.1), each verifiable on its own.
- Related open question: Q-1.

### 4.3 Alternatives

| Candidate | Key difference | Why rejected or deferred | Revisit when |
| --- | --- | --- | --- |
| R-01 / D-02: built-in tool displayed through MCP Apps (a local provider registry in `apps.py` so non-MCP tools can return an `mcp_app` block) | Reuses the existing inline rendering; almost no frontend change | Inline only, no side panel; every data write from the page needs approval; the shell is inside the sandbox, which makes export and version switching awkward | MCP Apps gains fullscreen or side-panel display modes and lets trusted built-in providers call tools without approval |
| R-02: keep the plugin and add an iframe application plugin that embeds the local server (shown to work in the plugin repository's `notes/app-plugins.md`) | No host change | Two installs and a restart; `frame-ancestors` must be relaxed; port and token hand-over; unusable in the enterprise edition | Not considered |
| R-03: write exhibits as workspace HTML files and show them in the file preview panel | Smallest change | No versions, views, saved data or export; the preview has no data bridge | As a fallback when only a static page is needed |
| R-04: keep the local server in the agent process and only embed its pages in the app | Less code change | New port and token; unreachable in the enterprise edition; conflicts with the path rule in D-03 | Not considered |

## 5. Detailed design

### 5.1 Module responsibilities and invariants

| Module | Responsible for | Not responsible for |
| --- | --- | --- |
| `jiuwenswarm/common/exhibit/` (new) | `ExhibitStore` (read/write, locking, versions, data limit), view splitting, kit injection, headless browser lookup and rendering, export | Network serving, UI |
| `jiuwenswarm/agents/harness/common/tools/exhibit_tool.py` (new) | The model-facing tool: save, read back, list, delete; runs the page check; adds the `exhibit` block to its result | Opening a browser |
| `jiuwenswarm/agents/harness/common/rails/exhibit_format_rail.py` (new) | Interrupts for the format question and delete confirmation; requiring the skill to be read first; at most 3 identical failing calls per turn; expanding `@exhibit(...)` references in the chat for the model | Permission decisions |
| `jiuwenswarm/extensions/exhibit/` (new, built-in application plugin) | `exhibit.*` RPCs; static asset root; sidebar page registration; export | Creating exhibits |
| Frontend `src/features/exhibits/` (new) | Chat card, right-hand viewer panel, sidebar page, iframe and data bridge, i18n text | Disk access |
| Built-in skill `workswarm-builtin/references/capabilities/exhibit/` | When to make an exhibit and how to write one; moved from the plugin's skill | — |

Invariants:

- I-1: exhibit pages run in an iframe without `allow-same-origin` and cannot reach the host's cookies, storage or same-origin APIs.
- I-2: a page can only read and write its own exhibit's data. The shell holds the `exhibit_id`; it is never taken from the page's messages.
- I-3: versions are append-only. `meta.json`'s latest version is updated only after the new version is fully written.
- I-4: every exhibit path is under `get_profile_data_dir()/exhibits` and is checked for traversal.

### 5.2 Key classes and functions (target draft)

| Class / function | Change | Responsibility |
| --- | --- | --- |
| `jiuwenswarm.common.exhibit.store.ExhibitStore` | New, internal | `save_version(exhibit_id: str | None, html: str, title: str, view: str | None, session_id: str) -> ExhibitRef`, `read(exhibit_id, version=None)`, `list(query=None)`, `delete(ids)`, `apply_data_op(exhibit_id, op)`, `rename`, `set_view`, `set_pinned`. One file lock per exhibit; writes use a temp file plus `os.replace` |
| `jiuwenswarm.common.exhibit.render` | New | `find_browser() -> str | None`, `check_page(html, view) -> CheckReport`, `export(exhibit_id, version, fmt, item=None) -> tuple[str, bytes]`, `inject_kit(html, mode) -> str` |
| `ExhibitTool` | New | Actions `show`, `preset`, `list`, `read`, `delete`. The plugin's `open` and `gallery` now return a card or point to the sidebar page; `stop` is removed. Declared directly visible so `tool_search` doesn't hide it |
| `ExhibitFormatRail(ConfirmInterruptRail)` | New | `resolve_interrupt`: asks the format for a new exhibit and confirms deletes. "None of the above" rejects the call and tells the model to answer in chat |
| `ExhibitApplicationPlugin(ApplicationPluginExtension)` | New | `bind_web_channel` registers the RPCs; `frontend_contributions` returns `nav_key="app:exhibits"`, `render_mode="bundled"`; `frontend_asset_root` points at `resources/exhibit`; `is_enabled` reads `exhibit.enabled` |
| Frontend `ExhibitCard`, `ExhibitViewer`, `ExhibitGalleryPage`, `exhibitBridge.ts` | New | The card renders in `ToolGroupDisplay` for `result.exhibit` (next to `mcpApp`); the viewer is shared by the right-hand panel's exhibit tab and the sidebar page |

The tool is wired into each harness the way existing tools are: claw/work through `_get_tool_cards_sync` in `interface_deep.py`; code through `_TOOL_BUILD_NAMES` and `resources/config.yaml`; team through `agents/swarm/providers/tools.py`. It also declares `BUILTIN_TOOL_SPECS` for the tool discovery catalog and its permission scope.

### 5.3 Interfaces and messages (draft)

The `exhibit` block in the tool result:

| Field | Type | Meaning |
| --- | --- | --- |
| `exhibit_id` | str | Exhibit ID |
| `version` | int | Version created or read by this call |
| `title` | str | Title |
| `view` | `"page" | "slides" | "document"` | View to open first |
| `notes` | list[str], optional | Page check notes for the user (the feedback for the model is in the text result) |

Like `mcp_app`, this block must be kept by `stream_event_rail._bounded_raw_output`, `wire_truncate` and `history_artifacts._display_metadata`, and parsed by the frontend's `toolEventNormalizer` and `historyRestore`. The block never carries the page HTML.

Gateway RPCs (WebSocket, called with `webRequest`):

| Method | Input | Success | Failure |
| --- | --- | --- | --- |
| `exhibit.list` | `{query?, offset?, limit?}` (limit 1–500, default 100) | `{exhibits, total, offset}`: id, title, summary, kind, created/updated, latest version, selected version, pinned; pinned first (earliest pinned at the top), then newest first | Invalid arguments |
| `exhibit.get` | `{exhibit_id}` | Metadata, version list and `selected` (the version the viewer opens: the one last picked, else the latest) | `exhibit_not_found` |
| `exhibit.page` | `{exhibit_id, version?, view, lib_base, thumbnail?, lang?}` (no version: the selected one) | Page HTML with kit references added, `items` (the page draws its own item buttons) and `exports` (the formats the Export menu offers in this view); `lang` labels the item buttons; `thumbnail: true` gives the gallery's live preview (a calm copy of the page view on a copy of the saved data, keeping nothing it writes) | `exhibit_not_found` |
| `exhibit.picture` | `{exhibit_id, version?, dark?}` | `{version, image, current}`: the gallery picture as a PNG data URL, `image: null` when none can be made (no browser), `current: false` for an older picture shown while a new one is made | `exhibit_not_found`, `version_not_found` |
| `exhibit.data` | `{exhibit_id, op: get|set|remove|all|clear, key?, value?}` | Result value | `data_too_large` (1 MB per exhibit) |
| `exhibit.update` | `{exhibit_id, title?, view?, pinned?, selected?}` (`selected`: the version the viewer shows) | New metadata | Invalid arguments |
| `exhibit.delete` | `{exhibit_ids}` (1–100) | `{deleted, missing}` | Invalid arguments |
| `exhibit.export` | `{exhibit_id, version?, format: html|pdf|md|md-zip, view?, item?, item_name?}` | `{file_name, mime_type, content_base64}`, up to 32 MiB (the download-token route proxies to the AgentServer, which doesn't have the gateway's file). PNG is drawn by the page itself (`exhibit-snapshot`) | `invalid_params`, `exhibit_not_found`, `no_browser` (the viewer falls back to the page's print dialog), `export_timeout`, `export_failed` |

postMessage between page and shell: the page's `window.exhibit.get/set/remove/all/clear` sends `{type: "exhibit:data", id, op, key, value}`. The shell only accepts messages whose `event.source === iframe.contentWindow`, calls `exhibit.data`, and replies with `{type: "exhibit:data:result", id, ok, value | error}`. The shell also sends the page the theme (light/dark) and the language.

### 5.4 Configuration

- Backend: `exhibit.enabled` (boolean, default per Q-1); `exhibit.pdf_browser` (optional browser path override, replacing the plugin's `EXHIBIT_PDF_BROWSER`).
- Frontend: a switch under Settings → Experimental, read and written through an application plugin RPC, as video_duplex does.

### 5.5 Data and ownership

Every read and write goes through one set of storage functions, `jiuwenswarm/common/exhibit/store/store.py`: the same
contract as the Exhibit plugin's store (jwswarm-plugin-exhibit `plugin/exhibit/store/`), over a local backend
(`store_local.py`, files under the tenant's workspace root) or a remote one (`store_remote.py`, the database API, not
written yet; each function names the request it maps to). The rules (ids, titles, version numbers, the page check) stay
in `jiuwenswarm/common/exhibit/exhibits.py`; a backend only reads and writes. The layout below is the local backend's,
and the remote API's paths are the same:

| Data | Authoritative location | Written by |
| --- | --- | --- |
| Exhibit record: title, summary, view (the last one shown), selected version, source session | `exhibits/<id>/meta.json` | Tool; view, rename and selected version by the gateway |
| Page versions, each created once and never replaced | `exhibits/<id>/versions/<n>/page.html` | Tool (AgentServer) |
| Version record: number, created, kind, session | `exhibits/<id>/versions/<n>/meta.json` | Tool |
| Version outline (slides and pages, with the kit build) | `exhibits/<id>/versions/<n>/outline.json` | Tool |
| User's saved data | `exhibits/<id>/data.json` | Gateway; the tool only reads |
| Gallery picture, one per colour scheme, of the selected version | `exhibits/<id>/picture-v<n>-<light|dark>-<kit hash>.png`, rebuildable; removed with the exhibit | Gateway |
| Pins, earliest pinned first | `exhibits/gallery.json` | Gateway |

Exhibits saved by the first built-in release (`v<n>.html`, `outline-v<n>.json`, a versions list in `meta.json`,
`ui.json` per exhibit, pictures under the data root's cache) are converted to this layout the first time a process opens
the root, each copied to `exhibits/.backup-old-layout/<id>/` first; old cache pictures are made again on demand.

### 5.6 Main flow (new exhibit)

```mermaid
sequenceDiagram
    participant M as Model
    participant R as ExhibitFormatRail
    participant T as exhibit tool
    participant U as Frontend
    participant G as Gateway plugin
    M->>T: exhibit(show, html)
    R-->>U: Interrupt: choose how to open
    U-->>R: Document / Slides / Freeform / None of the above
    R->>T: Resume (with the chosen view)
    T->>T: Page check, then save v1
    T-->>M: Text result (with check feedback)
    T-->>U: exhibit block → chat card
    U->>G: exhibit.page (user clicks the card)
    G-->>U: Page HTML
    U->>U: Shell + sandboxed iframe
```

A new version is prepared in memory, checked and laid out in the headless browser, and only written if it passes
(`exhibits.prepare_version`, then `exhibits.commit_version`). When the page check refuses a page (for example a
read-only table of numbers or a navigation menu), nothing is written and the model gets the reason and rewrites it. Edits to an existing exhibit are not asked about and become a new version.

### 5.7 Failures, interrupts and retries

- No browser for the page check: save anyway, say "not checked" in the result, don't block.
- User cancels the interrupt before resuming: the tool doesn't run and no files are written.
- RPC fails or the exhibit was deleted: the card says the exhibit doesn't exist or was deleted; the chat is unaffected.
- From the 4th identical failing call in a turn, the rail rejects it directly (as the plugin does).
- Export timeout: returns `export_timeout` and leaves no temp files.

### 5.8 Concurrency and consistency

AgentServer and the gateway can both write the same exhibit. Every read-change-write holds the store lock
(`store.LOCK`: a thread lock plus a file lock, `exhibits/.locks/store.lock`, shared by both processes); every write uses
a temp file plus `os.replace`. Reads don't lock and only ever see complete files. A version is committed after the page
check: if another version of the exhibit was saved meanwhile, it gets the next number, and changes made to the record
meanwhile (a rename, a view) are kept. A delete first renames the folder to `.deleted-<id>` inside the lock and then
cleans up; an open panel then gets `exhibit_not_found`.

### 5.9 Security

- Page CSP: `default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' <asset origin>; style-src 'unsafe-inline' <asset origin>; img-src data: blob:; font-src data:; connect-src 'none'`. The cdnjs, jsDelivr and unpkg allowances from the plugin are dropped (not needed after D-06). This affects the few old exhibits that load from a CDN themselves; see chapter 7.
- The iframe gets only `allow-scripts` (and `allow-popups`, without escaping the sandbox), matching the file preview.
- The headless browser for export and the page check has network access disabled and only uses inlined assets.
- Enterprise edition: RPCs resolve the profile path from the session's tenant and never accept a path from the client (Q-6).

## 6. Impact and implementation

### 6.1 Work items and order

| Phase | Item | Content | Verification |
| --- | --- | --- | --- |
| 1 | I-01 | `common/exhibit/`: storage, locking, view splitting, kit injection (taken from `exhibit_tool.py`) | Port the storage and view tests from the plugin's 91 tool tests |
| 1 | I-02 | `resources/exhibit/`: kit JS/CSS, the three libraries added at build time; open source notice | V-08 |
| 1 | I-03 | Built-in tool and harness wiring; `BUILTIN_TOOL_SPECS` | V-01 |
| 1 | I-04 | `ExhibitFormatRail` and its registration | Port the plugin's 48 rail tests; V-02 |
| 1 | I-05 | Built-in skill and `catalog.md` | `tests/unit_tests/test_builtin_catalog.py` |
| 1 | I-06 | Keep the `exhibit` block through stream events, truncation and history | V-05 |
| 2 | I-07 | `extensions/exhibit` application plugin and RPCs | V-04 |
| 2 | I-08 | Frontend card, right-hand viewer panel, data bridge, i18n | V-03, V-06 |
| 3 | I-09 | Exhibits sidebar page and thumbnails | V-07 |
| 3 | I-10 | Export and page check (shared browser code) | V-09 |
| 4 | I-11 | Import of old plugin data and clash handling | V-10 |
| 4 | I-12 | User docs in Chinese and English | — |

Phase 1 can be tested before the frontend exists: the tool still returns its text result, and no card is shown yet.

### 6.2 Documentation

- Spec: a new contract for the `exhibit` result block and the `exhibit.*` RPCs.
- User docs: `docs/zh/展品.md`, `docs/en/Exhibits.md`.
- i18n: frontend `zh.json` / `en.json`; `common/i18n/catalog/zh.yaml` / `en.yaml` (the rail's question text).
- Open source notice: ECharts (Apache-2.0).

## 7. Compatibility and migration

- **Old data**: on first enable, if `~/.exhibit/exhibits` (or `EXHIBIT_HOME`) exists, copy it into the profile (no move, no delete) and record that the import ran. Exhibit IDs stay the same, so `@exhibit(Title #id)` references in chats keep working.
- **Old plugin installed at the same time**: both provide a tool named `exhibit`. Suggestion: when the built-in feature is on, skip the same-named tool and rail from the user's plugin, and suggest uninstalling it on the Extensions page (Q-4).
- **Old links**: plugin links of the form `http://127.0.0.1:<port>/<token>/...` already die on every restart and are not kept working.
- **Old exhibits that load from a CDN**: they can't load under the new CSP; the shell shows a notice, and the agent can rewrite them as a new version.
- **Rollback**: turning off `exhibit.enabled` hides every entry and stops assembling the tool; data is kept.

## 8. Verification and pass criteria

| ID | Scenario | Action | Pass criteria | Level |
| --- | --- | --- | --- | --- |
| V-01 | New exhibit | Call `show` | `v1.html` and `meta.json` appear under the profile; the result has an `exhibit` block | Unit |
| V-02 | Format question | A new exhibit triggers the interrupt; answer "Slides" | The resumed call is not denied by the permission rail; `meta.view == "slides"`; answering "None of the above" rejects the call and writes no files | Unit + real session |
| V-03 | Sandbox isolation | Page script reads `parent.document` and `localStorage` and `fetch`es a host API | All fail; host unchanged | Frontend test (like `artifactHtmlPreviewSandbox.test.mjs`) |
| V-04 | Data bridge | Page `set`, then reload; forge another `exhibit_id` | Data kept; the forged ID is ignored; over 1 MB returns `data_too_large` | Unit + frontend test |
| V-05 | History restore | Reload a session with an exhibit; produce a very large tool result | Card still there; the `exhibit` block is not dropped by truncation | Unit |
| V-06 | Chinese and English | Switch the UI language | Shell, card, question and page-part text switch; `npm run test:i18n-locales` passes | Frontend test |
| V-07 | Gallery | 200 exhibits | No iframe per card on open; first screen visible within a few seconds (the plugin measured about 2.3 s cold, as a reference) | Manual measurement |
| V-08 | Offline | Disconnect the network, then create an exhibit with charts and diagrams | Shows correctly; no outside requests | Real environment |
| V-09 | Export | Export each of the three views | PDF page count matches the view; with no browser, returns `no_browser` | Integration |
| V-10 | Migration | First enable with `~/.exhibit` present | All exhibits visible, the old folder unchanged; a second enable doesn't import again | Unit |
| V-11 | Concurrency | The tool writes a new version while the page writes data | Both files complete, no lost writes | Unit (two processes) |
| V-12 | Enterprise | Two tenants | Each sees only its own exhibits | Enterprise environment |

## 9. Risks and known limits

### 9.1 Risks

| Risk | Impact | Mitigation | How to check |
| --- | --- | --- | --- |
| A-3 fails: the existing question card can't show a four-option question owned by a rail | D-05 needs a new question type in the frontend | Try a minimal rail in a real session before implementation | Before phase 1 |
| A-4 fails: a non-MCP tool's result dict doesn't become `raw_output` | The card can't be shown | Trace the tool result path in `stream_event_rail`; wire it the way `mcp_app` is if needed | Phase 1 |
| The agent-gateway SDK changes | The application plugin interface breaks | Only use interfaces video_duplex already uses | Rerun V-04 on dependency upgrades |
| Gallery performance | In the plugin, every live thumbnail iframe re-parses the libraries (about 1 s) | Keep the plugin's approach: static thumbnails made on the backend, live iframes only as a fallback | V-07 |
| ECharts and Mermaid versions differ from the plugin's | Kit behaviour changes | Regression pass with the plugin's chart and diagram samples | Phase 1 |

### 9.2 Known limits

- IM channels and the TUI don't display exhibits, only text.
- Exhibits can't load web images (as in the plugin).
- PDF export and the page check need a Chromium-based browser on the machine.

## 10. Reviews and revisions by date

| Date | Reviewer / approver | Topic | Outcome | Changes and basis |
| --- | --- | --- | --- | --- |
| 2026-12-02 | — | First draft | Awaiting review | Created |
| 2026-12-02 | aaron (author) | Phases 1–2 scope and defaults | Phases 1–2 implemented first; on by default; no special handling for the old plugin | Revised D-03 (workspace root), D-05 (ask_user-kind interrupt, `allow_other`, `internal_readonly` scope), D-06 (vendored libraries), Q-1, Q-2, Q-4 |
| 2026-12-02 | aaron (author) | Phase 3a: Exhibits sidebar page | Implemented | Gallery pictures travel as PNG data URLs over the `exhibit.picture` RPC (no new HTTP route, same auth as the other RPCs); the gallery asks for at most 4 at a time, nearest the middle of a window 1.5× the visible height. Without a browser it shows a live preview from `exhibit.page` with `thumbnail: true`. The last view moved from meta.json to ui.json. An exhibit opens inside the page (Back returns to the list); opening it in the chat's right panel from the gallery is not offered. Revised 5.3 and 5.5 |
| 2026-12-02 | aaron (author) | Phases 3b–3c: export and viewer tools | Implemented | Export as base64 over `exhibit.export` (see 5.3). The viewer gained Export (current view's formats only, as the plugin), Edit data panel, item buttons (labels in the UI language), Quote, mention and copy reference, slide/page thumbnails, a go-to box, more slide keys, a kept place per view, inline rename and delete. Integration beyond the plugin: Quote and mention put the text into the chat's message box (a new `chat-input-append` event on `InputArea`), or start a new chat from the Exhibits page; the frame's `color-scheme` follows the app theme |
| 2026-12-02 | aaron (author) | Where the right-hand viewer lives | Own tab, not the artifacts tab | Exhibits are not files, so the viewer moved out of the artifacts panel into a closable `exhibit` tab of the right-hand panel (single-agent and team), like the app-market preview tab. The open exhibit is kept per conversation in sessionStorage (`features/exhibits/exhibitPanel.ts`). The artifacts panel code is back to `develop`, except the existing fix that counts a preview-registry item so session assets open. The Exhibits page now reads the list again when a tool result reports an exhibit, when the window regains focus, and every 5 s, so new exhibits appear without leaving the page |
| 2026-12-02 | raymond | Storage on the plugin's store contract | Implemented | Storage moved to the Exhibit plugin's store (plugin-data branch): one set of functions over a local or remote backend, for the database port; per-version folders; pins in gallery.json; the last view and the selected version in meta.json (ui.json removed); pictures kept with the exhibit, one per colour scheme. show checks a version before writing it (no undo). The viewer opens the selected version and records the one it shows (`exhibit.update` `selected`); the gallery pictures it. Revised 5.5, 5.6, 5.8 |
| 2026-12-04 | aaron (author) | Hand editing in the viewer | Implemented | PowerPoint-style editing, always on in the viewer (chat pane and Exhibits page) in all three views: click to select (a control needs a second click to work), drag to move (stored as a CSS `translate` from the element's place in the flow; dragging never reorders, so the Slides and Document cuts stay put), handles to resize, Delete, double-click to edit text, copy/paste/duplicate, a format toolbar, insert heading/paragraph, undo/redo. When the viewer loads a page, the stored HTML is stamped with `data-ex-id`; `kit/edit.js` sends operations by id over a new `exhibit-edit` channel, and the new `exhibit.edit` RPC applies them to the stored text (`common/exhibit/source.py`), leaving every other byte unchanged. Autosave: a visit's edits go to the exhibit's draft (the `hand_edits` and `hand_edit_pages` SQLite tables, six draft functions added to the store contract in both backends, since a version is never replaced); the draft is shown as the next version and becomes one version, marked `author: "user"`, when the visit ends (or, for a tab that died, when the agent next shows or reads the exhibit). While the user is editing, the agent's `show` and `publish` are refused (`user_editing`); the hold lifts when the user sends a chat message, closes the viewer, or after 90 s without a heartbeat. The agent learns of hand edits from a note in `show`/`read` results. Parts drawn by the page's script can't be edited; the toolbar offers "Ask the agent". See F_20261204_2230_exhibit-hand-editing |

## 11. References and hand-over

- Plugin source: jwswarm-plugin-exhibit 0.4.4 (README, `notes/app-plugins.md`, `plugin/exhibit/`).
- Host sources: `jiuwenswarm/server/runtime/mcp/apps.py`, `channels/web/frontend/src/components/ChatPanel/McpAppView.tsx`, `components/ArtifactsPanel/filePreviewModel.ts`, `extensions/video_duplex/`, `agents/harness/common/rails/cua_delegation_approval_rail.py`, `server/runtime/agent_adapter/permission_continuation.py`, `docs/zh/application-plugins.md`.
- Hand-over: once review settles the open questions in chapter 3, hand to jw-dev and implement in the phases of 6.1.
- Implementation record: none yet.
