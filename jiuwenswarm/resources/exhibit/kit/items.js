(() => {
  // Button labels in the viewer's language (kit.py fills them in).
  const L = __LABELS__;
  const fill = (text, vars) => String(text).replace(/\{(\w+)\}/g, (_, k) => (vars[k] === undefined ? "" : vars[k]));
  const heading = (el) => {
    let found = null;
    for (const h of document.querySelectorAll("h1,h2,h3,h4")) {
      if (h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) found = h; else break;
    }
    return found ? found.textContent.replace(/\s+/g, " ").trim().slice(0, 80) : "";
  };
  const human = (id) => { const s = String(id || "").replace(/[-_]+/g, " ").trim(); return s ? s[0].toUpperCase() + s.slice(1) : ""; };
  window.__exhibitItems = () => {
    const list = [];
    const info = window.__exhibitChartInfo;
    if (info) for (const [el, c] of info) {
      if (!el.isConnected) continue;
      list.push({ el, kind: "chart", id: "chart:" + c.ref, key: c.key, title: c.title || "",
        fallback: /^chart-\d+$/.test(c.ref) ? "" : human(c.ref) });
    }
    document.querySelectorAll("pre.exhibit-diagram").forEach((pre, i) => {
      const wrap = pre.exhibitWrap || pre.nextElementSibling;
      if (!wrap || !wrap.classList.contains("exhibit-diagram-wrap")) return;
      list.push({ el: wrap, kind: "diagram", id: "diagram:" + (pre.id || i + 1),
        title: pre.dataset.name || pre.getAttribute("title") || "", fallback: human(pre.id) });
    });
    // Drawings (0.4.3): the page's own SVG and canvas (a map, a simulation, a chart drawn by hand) get
    // Export and Reference too, so every visual has its tools, whichever way it was made. Numbered among
    // all the page's own SVG and canvas, drawn or not yet, so a drawing keeps its id while others appear
    // (a hidden tab, a game's end screen) and in an export of it alone. Icons and small marks don't count.
    const kitParts = list.map((it) => it.el);
    let own = 0;
    document.querySelectorAll("svg, canvas").forEach((el) => {
      if (el.tagName.toLowerCase() === "svg" && el.parentElement && el.parentElement.closest("svg")) return;
      if (el.closest("[data-exhibit-kit], [data-exhibit-rail], .exhibit-diagram-wrap, button, a")) return;
      if (kitParts.some((k) => k.contains(el))) return;
      const n = ++own;
      const r = el.getBoundingClientRect();
      if (r.width < 160 || r.height < 100) return;
      list.push({ el, kind: "drawing", id: "drawing:" + (el.id || n),
        title: el.getAttribute("aria-label") || el.getAttribute("data-name") || "", fallback: human(el.id) });
    });
    list.sort((a, b) => (a.el.compareDocumentPosition(b.el) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
    const counts = {}, word = L.numbered;
    for (const it of list) {
      const n = counts[it.kind] = (counts[it.kind] || 0) + 1;
      it.name = it.title || heading(it.el) || it.fallback || fill(word[it.kind], { n });
    }
    return list;
  };
  if (parent === window || window.__exhibitCalm) return;
  let last = "", queued = false;
  // Text items (0.4.1): callouts, panels and code blocks get a Copy button. Their text is copied plain,
  // with list items as "- " or "1. " lines, so it pastes cleanly into a chat or a note.
  const TEXT_KINDS = L.kinds;
  const clean = (t) => String(t || "").replace(/[ \t]+/g, " ").replace(/\s*\n\s*/g, " ").trim();
  const plain = (el) => {
    if (el.tagName === "PRE") return el.textContent.replace(/\n+$/, "");
    const loose = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    if (loose || !el.children.length) return clean(el.innerText);
    const out = [];
    const walk = (node) => { for (const ch of node.children) {
      if (ch.tagName === "UL" || ch.tagName === "OL")
        [...ch.children].forEach((li, i) => out.push((ch.tagName === "OL" ? (i + 1) + ". " : "- ") + clean(li.innerText)));
      else if ((ch.tagName === "DIV" || ch.tagName === "SECTION") && ch.children.length) walk(ch);
      else { const t = clean(/^H[1-6]$/.test(ch.tagName) ? ch.textContent : ch.innerText); if (t) out.push(t); }  // headings as written, not as styled (uppercase)
    } };
    walk(el);
    return out.join("\n");
  };
  const textItems = () => {
    const list = [], counts = {};
    document.querySelectorAll(".ex-callout, .ex-panel, pre").forEach((el) => {
      if (el.closest("[data-exhibit-kit], [data-exhibit-rail], .exhibit-diagram-wrap") || el.matches("pre.exhibit-diagram")) return;
      if (list.some((o) => o.el.contains(el))) return;
      const kind = el.tagName === "PRE" ? "code" : el.classList.contains("ex-panel") ? "panel" : "callout";
      counts[kind] = (counts[kind] || 0) + 1;
      const h = el.querySelector("h1,h2,h3,h4,h5,h6");
      const name = kind === "code" ? "" : clean(h ? h.textContent : el.innerText).slice(0, 40);
      list.push({ el, kind, text: true, id: kind + ":" + counts[kind], name });
    });
    return list;
  };
  // The right edge of the page's content column: for each item, its outermost container that's
  // narrower than the window (a centred body or wrapper), else the item itself. The rail sits just
  // right of it.
  const contentRight = (list) => {
    const width = document.documentElement.clientWidth;
    let right = 0;
    for (const it of list) {
      let edge = it.el.getBoundingClientRect().right;
      for (let up = it.el.parentElement; up && up !== document.documentElement; up = up.parentElement) {
        const r = up.getBoundingClientRect();
        if (r.width > 0 && r.width < width - 1) edge = r.right;
      }
      right = Math.max(right, edge);
    }
    return Math.round(right);
  };
  // The rail is drawn here, in the page, so it scrolls with it natively, but inside a closed shadow root,
  // so nothing the page styles or queries reaches it. Each item gets a column from its top to its bottom,
  // right of the content column; the group of buttons in it is sticky, so it stays in view while its item
  // is partly scrolled away, and leaves with the item's bottom. The viewer does what the buttons ask for.
  const ICONS = __ICONS__;
  const host = document.createElement("div");
  host.setAttribute("data-exhibit-rail", "");
  host.style.cssText = "position:absolute;top:0;left:0;width:0;height:0;margin:0;padding:0;border:0;z-index:2147483646;pointer-events:none;";
  const shadow = host.attachShadow({ mode: "closed" });
  shadow.innerHTML = "<style>"
    + ":host{all:initial}@media print{:host{display:none!important}}"
    + ".col{position:absolute;width:42px;pointer-events:none}"
    // The line at its left is an inset shadow, not a border, so the buttons sit centred in the shape.
    + ".grp{position:sticky;top:6px;box-sizing:border-box;width:38px;padding:2px 3px;display:flex;flex-direction:column;"
    + "align-items:center;gap:2px;box-shadow:inset 2px 0 0 var(--line);background:var(--bg);border-radius:0 8px 8px 0;"
    + "pointer-events:auto;transition:box-shadow .15s}"
    + ".grp.on{box-shadow:inset 2px 0 0 #ff8821}"
    + "button{all:unset;box-sizing:border-box;width:32px;height:32px;display:flex;align-items:center;justify-content:center;"
    + "border-radius:8px;color:var(--ink2);cursor:pointer}"
    + "button:hover,button[aria-pressed=true],button[aria-expanded=true]{background:var(--hover);color:var(--ink)}"
    + "button:focus-visible{outline:2px solid #ff8821;outline-offset:-2px}"
    + "button[hidden]{display:none}svg{width:17px;height:17px}"
    + "</style>";
  const layer = document.createElement("div");
  shadow.appendChild(layer);
  // The rail's gutter: NEED is the rail's own width with its gap, GUTTER the room the page gives it.
  const GUTTER = 56, NEED = 54;
  const gutter = document.createElement("style");
  gutter.setAttribute("data-exhibit-kit", "rail");
  gutter.textContent = "html[data-exhibit-rail-room]{padding-right:" + GUTTER + "px!important}"
    + "@media print{html[data-exhibit-rail-room]{padding-right:0!important}}";
  (document.head || document.documentElement).appendChild(gutter);
  const cols = new Map();
  let editing = null, hinted = null;
  const outline = (it) => {
    if (hinted) { hinted.el.style.outline = hinted.outline; hinted.el.style.outlineOffset = hinted.offset; hinted = null; }
    if (!it) return;
    hinted = { el: it.el, outline: it.el.style.outline, offset: it.el.style.outlineOffset };
    it.el.style.outline = "2px solid #ff8821";
    // Inside a slide or a document page the box clips at its edges: draw the outline just inside.
    it.el.style.outlineOffset = it.el.closest(".exhibit-slide-body, .exhibit-mold-sheet") ? "-2px" : "4px";
  };
  const ask = (action, it, button) => {
    const r = button.getBoundingClientRect();
    parent.postMessage({ channel: "exhibit-item-action", action, rect: { left: r.left, top: r.top, width: r.width, height: r.height },
      item: { id: it.id, kind: it.kind, key: it.key || "", name: it.name }, text: action === "copy" ? plain(it.el) : undefined,
      where: window.__exhibitWhere ? window.__exhibitWhere(it.el) : null }, "*");
  };
  const button = (icon, label, run) => {
    const b = document.createElement("button");
    b.type = "button"; b.innerHTML = icon; b.title = label; b.setAttribute("aria-label", label);
    b.addEventListener("click", (e) => { e.stopPropagation(); run(b); });
    return b;
  };
  const column = (id) => {
    const c = { col: document.createElement("div"), grp: document.createElement("div"), it: null };
    c.col.className = "col"; c.grp.className = "grp";
    c.exp = button(ICONS.export, L.export, (b) => ask("export", c.it, b));
    c.edit = button(ICONS.edit, L.edit, (b) => ask("edit", c.it, b));
    c.ref = button(ICONS.ref, L.ref, (b) => ask("ref", c.it, b));
    c.copy = button(ICONS.copy, L.copy, (b) => ask("copy", c.it, b));
    c.grp.append(c.exp, c.edit, c.ref, c.copy);
    const on = (yes) => { c.grp.classList.toggle("on", yes); outline(yes ? c.it : null); };
    c.grp.addEventListener("pointerenter", () => on(true));
    c.grp.addEventListener("pointerleave", () => on(false));
    c.grp.addEventListener("focusin", () => on(true));
    c.grp.addEventListener("focusout", () => on(false));
    c.col.appendChild(c.grp);
    layer.appendChild(c.col);
    return c;
  };
  // Colours from the page's own background: light or dark ink to match it.
  const paint = () => {
    let bg = "";
    for (const el of [document.body, document.documentElement]) {
      const c = el && getComputedStyle(el).backgroundColor;
      if (c && c !== "transparent" && !/rgba\([^)]*,\s*0\)$/.test(c)) { bg = c; break; }
    }
    const rgb = String(bg || "rgb(255,255,255)").match(/^rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/);
    const dark = (0.2126 * rgb[1] + 0.7152 * rgb[2] + 0.0722 * rgb[3]) / 255 < 0.55;
    const doc = document.querySelector(".exhibit-mold-sheet") ? getComputedStyle(document.documentElement).getPropertyValue("--exhibit-sheet-bg").trim() : "";
    layer.style.cssText = "--bg:" + (doc || bg || "#fff") + ";" + (dark
      ? "--ink:#ececec;--ink2:#b4b4b8;--hover:rgba(255,255,255,.1);--line:rgba(255,255,255,.22)"
      : "--ink:#191919;--ink2:#595959;--hover:rgba(0,0,0,.06);--line:rgba(0,0,0,.16)");
  };
  const layout = () => {
    queued = false;
    if (!host.isConnected) document.documentElement.appendChild(host);
    paint();
    const list = window.__exhibitItems().concat(textItems());
    const width = document.documentElement.clientWidth;
    let right = contentRight(list);
    // No room right of the content (a narrow window: the content runs to its edge): the page makes room, a
    // gutter at its right that the content gives way to, as a document editor's comment margin does, instead
    // of the buttons being drawn over the content (0.4.3). Only while it's needed: it goes once the content,
    // without the gutter, would leave room again (it widens by at most the gutter, hence the margin).
    // Not in the Slides view: the slides keep room at their sides, and a gutter would narrow the page the
    // slides are laid out from (6 slides became 7).
    const room = document.documentElement.hasAttribute("data-exhibit-rail-room");
    if (list.length && !window.__exhibitMoldView && (room ? right + GUTTER + NEED <= width : right + NEED > width)) {
      document.documentElement.toggleAttribute("data-exhibit-rail-room", !room);
      dispatchEvent(new Event("resize"));  // views that fit to the window (document pages) fit again
      right = contentRight(list);
    }
    const left = Math.max(0, Math.min(right + 12, width - 44)) + scrollX;
    const seen = new Set();
    let floor = -Infinity;  // groups of items side by side stack, with a gap, never on top of each other
    const shown = list.map((it) => ({ it, r: it.el.getBoundingClientRect() }))
      .filter(({ it, r }) => r.height > 0 && r.right > 0 && getComputedStyle(it.el).visibility !== "hidden")
      .sort((a, b) => a.r.top - b.r.top);
    for (const { it, r } of shown) {
      seen.add(it.id);
      const c = cols.get(it.id) || cols.set(it.id, column(it.id)).get(it.id);
      c.it = it;
      c.exp.hidden = c.ref.hidden = !!it.text;
      c.copy.hidden = !it.text;
      if (it.text) {
        c.edit.hidden = true;
        c.copy.title = fill(it.name ? L.copyNamed : L.copyItem, { kind: TEXT_KINDS[it.kind], name: it.name });
      } else {
      const info = window.__exhibitChartInfo && it.kind === "chart" ? window.__exhibitChartInfo.get(it.el) : null;
      c.edit.hidden = !(info && info.editable);
      c.edit.setAttribute("aria-pressed", String(!!editing && editing === it.key));
      const vars = { kind: L.kinds[it.kind] || it.kind, name: it.name };
      c.exp.title = fill(L.exportItem, vars);
      c.edit.title = fill(L.editItem, vars);
      c.ref.title = fill(L.refItem, vars);
      }
      const h = c.grp.offsetHeight || 100;
      const top = Math.max(floor, r.top + scrollY), bottom = r.bottom + scrollY;
      c.col.style.left = left + "px";
      c.col.style.top = top + "px";
      c.col.style.height = Math.max(h, bottom - top) + "px";
      floor = top + h + 20;
    }
    for (const [id, c] of cols) if (!seen.has(id)) { c.col.remove(); cols.delete(id); }
  };
  const soon = () => { if (!queued) { queued = true; requestAnimationFrame(layout); } };
  // The document scrolls the rail with it; a page that scrolls an inner box instead gets laid out again.
  addEventListener("scroll", (e) => { if (e.target !== document && e.target !== document.documentElement) soon(); }, { capture: true, passive: true });
  addEventListener("resize", soon);
  addEventListener("load", soon);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", soon); else soon();
  try { new ResizeObserver(soon).observe(document.documentElement); } catch (e) {}
  setInterval(soon, 600);  // charts and diagrams appear and change size after load
  addEventListener("message", (event) => {
    if (event.source !== parent) return;
    const m = event.data;
    if (!m) return;
    if (m.channel === "exhibit-rail-state") { editing = typeof m.editing === "string" ? m.editing : null; soon(); }
  });
  // In the Slides view the slide changes without a resize: lay out again when a slide is shown.
  try { new MutationObserver(soon).observe(document.documentElement, { attributes: true, subtree: true, attributeFilter: ["class"] }); } catch (e) {}
})();