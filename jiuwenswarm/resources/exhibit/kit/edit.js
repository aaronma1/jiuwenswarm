// The viewer's edit layer (PowerPoint-style hand edits). Injected first in <head> of a stamped page
// (exhibit.page with edit), so its keydown handler runs before slides.js's. Every editable element of the
// stored page carries data-ex-id (the ordinal of its start tag in the stored source); elements whose
// content is only inline markup also carry data-ex-text. Edits are reported to the viewer as operations
// by id over the "exhibit-edit" channel; the viewer saves them and answers with renumbering shifts.
(() => {
  if (parent === window || window.__exhibitEdit) return;
  window.__exhibitEdit = true;
  const CH = "exhibit-edit";
  const CONTROL = "button, input, select, textarea, label, a, [onclick], [role=button]";
  const ACCENT = "#ff8821";
  const root = document.documentElement;
  let on = false, sel = [], texting = null, seen = 0, gesture = null, swallow = false, hoverEl = null;
  const drawnOf = new WeakMap();
  const post = (m) => parent.postMessage(Object.assign({ channel: CH }, m), "*");
  const idOf = (el) => Number(el.getAttribute("data-ex-id"));
  const byId = (id) => document.querySelector('[data-ex-id="' + Number(id) + '"]');
  // The Document view splits a paragraph over two pages as a copy carrying the same stamp: the first one
  // in the page is the element itself.
  const canonical = (el) => (el.hasAttribute("data-ex-id") && byId(el.getAttribute("data-ex-id"))) || el;
  const preOf = (wrap) => [...document.querySelectorAll("pre.exhibit-diagram")].find((p) => p.exhibitWrap === wrap) || null;
  // What shows an element: a diagram's <pre> is hidden and drawn in its wrap.
  const visualOf = (el) => (el.matches("pre.exhibit-diagram") && el.exhibitWrap && el.exhibitWrap.isConnected ? el.exhibitWrap : el);
  const isOurs = (n) => !!(n && n.closest && n.closest("[data-exhibit-edit], [data-exhibit-rail]"));
  const isChart = (el) => !!(window.__exhibitChartInfo && window.__exhibitChartInfo.has(el));
  const SKIP = /^(HTML|BODY|HEAD|MAIN)$/;

  // The stamped elements around a node, nearest first (a diagram's wrap stands for its <pre>).
  const chain = (node) => {
    const out = [];
    for (let n = node && node.nodeType === 1 ? node : node && node.parentElement; n && n !== root; n = n.parentElement) {
      if (SKIP.test(n.tagName)) break;
      let el = null;
      if (n.classList.contains("exhibit-diagram-wrap")) { const pre = preOf(n); if (pre && pre.hasAttribute("data-ex-id")) el = pre; }
      else if (n.hasAttribute("data-ex-id") && !n.matches(".sheet")) el = canonical(n);
      if (el && !out.includes(el)) out.push(el);
    }
    return out;
  };
  const inline = (el) => getComputedStyle(visualOf(el)).display === "inline";
  // Whether what was clicked is the page's own drawing rather than stored markup.
  const drawnFor = (el, hit) => {
    if (/^(canvas|svg)$/i.test(el.tagName) || el.matches("pre.exhibit-diagram") || isChart(el)) return true;
    if (!hit || hit === el || hit.nodeType !== 1) return false;
    if (hit.hasAttribute("data-ex-id") || el.hasAttribute("data-ex-text")) return false;
    // Something without a stamp inside a stamped element: built by a script (or a kit).
    return !!(hit.closest("svg, canvas") || !hit.closest("[data-ex-id]") || hit.closest("[data-ex-id]") === el);
  };
  // First click: the nearest block (or the control); a click inside the selection drills one level in.
  const firstPick = (c) => c.find((el) => !inline(el)) || c[c.length - 1];
  const pick = (c) => {
    const at = c.findIndex((el) => sel.includes(el));
    if (at > 0) return c[at - 1];
    if (at === 0) return c[0];
    return firstPick(c);
  };
  const topLevel = (list) => list.filter((el) => !list.some((o) => o !== el && o.contains(el)));

  // ---------------------------------------------------------------- overlay
  const host = document.createElement("div");
  host.setAttribute("data-exhibit-edit", "");
  host.setAttribute("data-exhibit-rail", "");  // left out of thumbnails like the item rail
  host.style.cssText = "position:fixed;inset:0;margin:0;padding:0;border:0;z-index:2147483647;pointer-events:none;";
  const shadow = host.attachShadow({ mode: "open" });
  shadow.innerHTML = "<style>"
    + ":host{all:initial}@media print{:host{display:none!important}}"
    + ".box{position:fixed;box-sizing:border-box;border:1.5px solid " + ACCENT + ";pointer-events:none}"
    + ".box.text{border-style:dashed}"
    + ".hover{position:fixed;box-sizing:border-box;border:1px dashed rgba(255,136,33,.75);pointer-events:none}"
    + ".h{position:absolute;width:9px;height:9px;margin:-5px 0 0 -5px;box-sizing:border-box;background:#fff;"
    + "border:1.5px solid " + ACCENT + ";border-radius:2px;pointer-events:auto;touch-action:none}"
    + "</style>";
  const layer = document.createElement("div");
  shadow.appendChild(layer);
  const HANDLES = { nw: [0, 0], n: [0.5, 0], ne: [1, 0], e: [1, 0.5], se: [1, 1], s: [0.5, 1], sw: [0, 1], w: [0, 0.5] };
  const CURSORS = { nw: "nwse", se: "nwse", ne: "nesw", sw: "nesw", n: "ns", s: "ns", e: "ew", w: "ew" };
  let boxes = [], hoverBox = null;
  const place = (div, r) => { div.style.left = r.left + "px"; div.style.top = r.top + "px"; div.style.width = r.width + "px"; div.style.height = r.height + "px"; };
  const draw = () => {
    if (!host.isConnected) root.appendChild(host);
    while (boxes.length > sel.length) boxes.pop().remove();
    sel.forEach((el, i) => {
      let b = boxes[i];
      const handles = sel.length === 1 && !texting && !(gesture && gesture.kind === "move");
      if (!b) {
        b = document.createElement("div");
        b.className = "box";
        for (const [dir, [x, y]] of Object.entries(HANDLES)) {
          const h = document.createElement("div");
          h.className = "h"; h.dataset.dir = dir;
          h.style.left = (x * 100) + "%"; h.style.top = (y * 100) + "%"; h.style.cursor = CURSORS[dir] + "-resize";
          h.addEventListener("pointerdown", (e) => startResize(e, dir));
          b.appendChild(h);
        }
        layer.appendChild(b);
        boxes.push(b);
      }
      b.classList.toggle("text", !!(texting && texting.el === el));
      b.querySelectorAll(".h").forEach((h) => { h.style.display = handles ? "" : "none"; });
      place(b, visualOf(el).getBoundingClientRect());
    });
    const hv = !gesture && hoverEl && !sel.includes(hoverEl) && hoverEl.isConnected ? hoverEl : null;
    if (hv) {
      if (!hoverBox) { hoverBox = document.createElement("div"); hoverBox.className = "hover"; layer.appendChild(hoverBox); }
      place(hoverBox, visualOf(hv).getBoundingClientRect());
    } else if (hoverBox) { hoverBox.remove(); hoverBox = null; }
  };
  // Boxes follow their elements while anything is selected (charts drawing late, pages laid out again).
  let frame = 0;
  const loop = () => {
    frame = 0;
    sel = sel.filter((el) => el.isConnected);
    draw();
    if (sel.length || hoverBox) frame = requestAnimationFrame(loop);
  };
  const redraw = () => { if (!frame) frame = requestAnimationFrame(loop); };

  // ---------------------------------------------------------------- selection
  const info = (el) => {
    const v = visualOf(el), r = v.getBoundingClientRect();
    const drawn = drawnOf.has(el) ? drawnOf.get(el) : drawnFor(el, null);
    return { id: idOf(el), tag: el.tagName.toLowerCase(), drawn,
      text: String(v.innerText || el.textContent || "").replace(/\s+/g, " ").trim().slice(0, 80),
      rect: { left: r.left, top: r.top, width: r.width, height: r.height },
      where: window.__exhibitWhere ? window.__exhibitWhere(v) : null };
  };
  const report = () => post({ type: "selection", items: sel.filter((el) => el.isConnected).map(info), texting: !!texting, seen });
  const setSel = (list) => {
    sel = [...new Set(list.filter(Boolean))];
    root.classList.toggle("exhibit-editing", !!(sel.length || texting));
    redraw();
    report();
  };
  const selectIds = (ids) => setSel((ids || []).map(byId).filter(Boolean).map(canonical));

  // ---------------------------------------------------------------- operations
  const send = (ops) => { if (ops.length) post({ type: "ops", ops, seen }); };
  const px = (n) => Math.round(n) + "px";
  const translateOf = (v) => {
    const parts = String(v.style.translate || "").trim().split(/\s+/);
    return { x: parseFloat(parts[0]) || 0, y: parseFloat(parts[1]) || 0 };
  };
  const translateText = (t) => (Math.round(t.x) || Math.round(t.y) ? px(t.x) + " " + px(t.y) : null);
  const setTranslate = (v, t) => { const text = translateText(t); v.style.translate = text || ""; return text; };
  // Where an element can be moved to. On a slide, as in Google Slides: anywhere, even partly off the slide (the
  // editor shows what hangs off it; the slide cuts it when shown elsewhere: export, gallery picture), as long as
  // KEEP_VISIBLE px of it stay in the window, so it can be grabbed again. Elsewhere: the nearest box that clips it
  // (a document page's sheet, a card the page made), else the page; dragged out of that, an element is hidden
  // and can't be clicked again (2026-12-04), so moves stop at its edges.
  const KEEP_VISIBLE = 40;
  const frameOf = (v) => {
    if (v.closest(".exhibit-slide")) return { left: 0, top: 0, right: innerWidth, bottom: innerHeight, loose: true };
    for (let p = v.parentElement; p && p !== document.body && p !== root; p = p.parentElement) {
      const cs = getComputedStyle(p);
      if (cs.overflowX !== "visible" || cs.overflowY !== "visible") {
        const r = p.getBoundingClientRect();
        return { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
      }
    }
    return { left: -scrollX, top: -scrollY, right: root.clientWidth - scrollX, bottom: root.scrollHeight - scrollY };
  };
  // The offset t (in v's own px, k screen px each) moved back just enough to keep v inside frame f (a loose
  // frame: to keep KEEP_VISIBLE px of v in it); an element larger than f leaves no gap at either side.
  const keepIn = (v, t, k, f) => {
    const r = v.getBoundingClientRect();
    const fix = f.loose
      ? (lo, hi, a, b) => (b < lo + KEEP_VISIBLE ? lo + KEEP_VISIBLE - b : a > hi - KEEP_VISIBLE ? hi - KEEP_VISIBLE - a : 0)
      : (lo, hi, a, b) => (b - a > hi - lo ? (a > lo ? lo - a : b < hi ? hi - b : 0)
        : a < lo ? lo - a : b > hi ? hi - b : 0);
    const dx = fix(f.left, f.right, r.left, r.right), dy = fix(f.top, f.bottom, r.top, r.bottom);
    return dx || dy ? { x: t.x + dx / k, y: t.y + dy / k } : t;
  };
  const moveWithin = (v, t, k, f) => {
    const frame = f || frameOf(v);  // before the move: the element's own overflow would widen the page's
    setTranslate(v, t);
    const kept = keepIn(v, t, k, frame);
    if (kept !== t) setTranslate(v, kept);
  };
  const scaleOf = (v) => { const r = v.getBoundingClientRect(); return v.offsetWidth ? (r.width / v.offsetWidth) || 1 : 1; };
  const refitDiagram = (v) => {
    const layout = window.__exhibitDiagramLayout;
    if (layout && layout.refit && v.classList.contains("exhibit-diagram-wrap")) layout.refit(v);
  };
  const styleOp = (el, set) => ({ op: "style", id: idOf(el), set });
  const removeSel = () => {
    const list = topLevel(sel);
    if (!list.length) return;
    list.forEach((el) => { visualOf(el).style.display = "none"; });
    send([{ op: "delete", ids: list.map(idOf) }]);
    setSel([]);
  };
  let nudge = null;
  const nudgeBy = (dx, dy) => {
    const list = topLevel(sel);
    if (!nudge) nudge = { els: list, timer: 0 };
    list.forEach((el) => { const v = visualOf(el), t = translateOf(v); moveWithin(v, { x: t.x + dx, y: t.y + dy }, scaleOf(v)); });
    redraw();
    clearTimeout(nudge.timer);
    nudge.timer = setTimeout(() => {
      const done = nudge; nudge = null;
      send(done.els.filter((el) => el.isConnected).map((el) => styleOp(el, { translate: translateText(translateOf(visualOf(el))) })));
    }, 400);
  };
  // Block formatting: toggles read from what the element looks like now.
  const blockStyle = (cmd, value) => {
    const list = texting ? [texting.el] : topLevel(sel);
    const ops = [];
    for (const el of list) {
      const v = visualOf(el), cs = getComputedStyle(v);
      let prop, next;
      if (cmd === "bold") { prop = "font-weight"; next = (parseInt(cs.fontWeight, 10) || 400) >= 600 ? "normal" : "bold"; }
      else if (cmd === "italic") { prop = "font-style"; next = cs.fontStyle === "italic" ? "normal" : "italic"; }
      else if (cmd === "size") { prop = "font-size"; next = String(value || ""); }
      else if (cmd === "color") { prop = "color"; next = String(value || ""); }
      else if (cmd === "align") { prop = "text-align"; next = String(value || ""); }
      else return;
      if (!next) continue;
      v.style.setProperty(prop, next);
      ops.push(styleOp(el, { [prop]: next }));
    }
    send(ops);
    redraw();
  };

  // ---------------------------------------------------------------- text editing
  const cleanHtml = (el) => {
    const copy = el.cloneNode(true);
    copy.querySelectorAll("*").forEach((n) => { n.removeAttribute("data-ex-id"); n.removeAttribute("data-ex-text"); n.removeAttribute("contenteditable"); });
    return copy.innerHTML;
  };
  // Text being typed is saved when the element loses the focus (one typing session, one undo step). Until then it
  // is reported to the shell as it changes, so the shell can show it as unsaved and save it if the viewer closes
  // first (the frame is gone by then).
  const onTextInput = () => {
    const t = texting;
    if (!t) return;
    post({ type: "pending", ops: [{ op: "text", id: idOf(t.el), html: cleanHtml(t.el) }], seen });
  };
  const commitText = () => {
    const t = texting;
    if (!t) return;
    const html = cleanHtml(t.el);
    if (html === t.last) { post({ type: "pending", ops: [], seen }); return; } // typed back to what is saved
    t.last = html;
    // The stamps inside the edited text no longer match the stored page until it loads again.
    t.el.querySelectorAll("[data-ex-id]").forEach((n) => n.removeAttribute("data-ex-id"));
    send([{ op: "text", id: idOf(t.el), html }]);
  };
  const startText = (el) => {
    el = canonical(el);
    if (!el.hasAttribute("data-ex-text") || (texting && texting.el === el)) return;
    if (texting) endText();
    if (window.__exhibitEditWhole) { try { window.__exhibitEditWhole(el); } catch (err) {} }
    texting = { el, last: cleanHtml(el), range: null };
    el.setAttribute("contenteditable", "true");
    el.setAttribute("data-ex-texting", "");
    el.addEventListener("blur", commitText);
    el.addEventListener("input", onTextInput);
    el.addEventListener("paste", pastePlain);
    try { el.focus({ preventScroll: true }); } catch (err) {}
    setSel([el]);
  };
  const endText = () => {
    const t = texting;
    if (!t) return;
    commitText();
    texting = null;
    t.el.removeAttribute("contenteditable");
    t.el.removeAttribute("data-ex-texting");
    t.el.removeEventListener("blur", commitText);
    t.el.removeEventListener("input", onTextInput);
    t.el.removeEventListener("paste", pastePlain);
    if (window.__exhibitEditWhole) { try { window.__exhibitEditWhole(null); } catch (err) {} }
    setSel(sel);
  };
  function pastePlain(e) {
    e.preventDefault();
    const text = (e.clipboardData && e.clipboardData.getData("text/plain")) || "";
    if (text) document.execCommand("insertText", false, text);
  }
  // The words highlighted while typing, kept so that a toolbar click in the viewer (which takes the focus
  // away) still formats them.
  document.addEventListener("selectionchange", () => {
    if (!texting) return;
    const s = getSelection();
    if (s && s.rangeCount && texting.el.contains(s.getRangeAt(0).commonAncestorContainer)) texting.range = s.getRangeAt(0).cloneRange();
  });
  const wrapRange = (range, make) => {
    const span = make();
    span.appendChild(range.extractContents());
    range.insertNode(span);
    const s = getSelection();
    s.removeAllRanges();
    const r = document.createRange(); r.selectNodeContents(span); s.addRange(r);
    texting.range = r.cloneRange();
  };
  const inlineFormat = (cmd, value) => {
    const range = texting.range;
    if (!range || range.collapsed || !texting.el.contains(range.commonAncestorContainer)) return false;
    const s = getSelection();
    s.removeAllRanges();
    s.addRange(range);
    if (cmd === "bold" || cmd === "italic") {
      let done = false;
      try { document.execCommand("styleWithCSS", false, false); done = document.execCommand(cmd, false, null); } catch (err) {}
      if (!done) wrapRange(range, () => document.createElement(cmd === "bold" ? "b" : "i"));
    } else if (cmd === "size" || cmd === "color") {
      if (!value) return true;
      wrapRange(range, () => { const span = document.createElement("span"); span.style.setProperty(cmd === "size" ? "font-size" : "color", String(value)); return span; });
    } else return false;
    commitText();
    return true;
  };

  // ---------------------------------------------------------------- slides and sections
  // A block is a stamped element of the page's column: its nearest stamped ancestor (if any) holds headings, so it
  // is a container such as the page's wrapper, not a part of another block. Clones the layouts make of an element
  // (a paragraph split over two pages, a heading repeated on a "continued" slide) don't count; the original does.
  // A slide of a Slides exhibit (<section class="ex-slide">) is a container even once its title has moved out of it.
  const isContainer = (el) => el.matches("section.ex-slide")
    || (!/^H[1-6]$/.test(el.tagName) && !!el.querySelector("h1, h2, h3, h4, h5, h6"));
  const original = (el) => byId(el.getAttribute("data-ex-id")) === el;
  const outerStamped = (el) => (el.parentElement ? el.parentElement.closest("[data-ex-id]") : null);
  const isBlock = (el) => {
    if (!original(el) || isContainer(el) || el.matches("[data-exhibit-edit] *")) return false;
    const up = outerStamped(el);
    return !up || isContainer(up);
  };
  const blocks = (scope) => [...(scope || document).querySelectorAll("[data-ex-id]")].filter(isBlock);
  // The block a selected element belongs to (a word in a paragraph: the paragraph; an item: its list).
  const blockOf = (el) => {
    let at = el;
    for (let up = outerStamped(at); up && !isContainer(up); up = outerStamped(at)) at = up;
    return at;
  };
  const activeSlide = () => document.querySelector(".exhibit-page.active") || null;
  const notice = (key) => post({ type: "notice", key });
  const section = (anchor, v) => (anchor ? { op: "insert", after: idOf(anchor), tag: "section",
    text: String(v.heading || "").slice(0, 500) || "-", body: String(v.text || "").slice(0, 2000) || "-" } : null);
  // The slide shown, as the page wrote it: its <section class="ex-slide"> (the slides layout keeps that element as the
  // slide's body), or null for a slide the page's script drew.
  const sourceSlide = () => {
    const slide = activeSlide();
    const body = slide ? slide.querySelector("section.ex-slide[data-ex-id]") : null;
    return body && original(body) ? body : null;
  };
  // Add slide and Delete slide are done in place once saved (the viewer answers with "applied" and live), not by
  // loading the page again: the new slide is built here as the layout would build it, or the slide is taken out.
  const liveJobs = [];
  const sendLive = (ops, job) => { liveJobs.push(job); post({ type: "ops", ops, seen, live: true }); };
  const addSlide = (v) => {
    const anchor = sourceSlide() || [...document.querySelectorAll("section.ex-slide[data-ex-id]")].filter(original).pop();
    if (!anchor) { notice("slideNotEditable"); return; }
    const heading = String(v.heading || "").slice(0, 500) || "-", text = String(v.text || "").slice(0, 2000) || "-";
    sendLive([{ op: "insert", after: idOf(anchor), tag: "slide", text: heading, body: text }],
             { kind: "add", page: anchor.closest(".exhibit-page"), heading, text });
  };
  const deleteSlide = () => {
    const slide = sourceSlide();
    if (!slide) { notice("slideNotEditable"); return; }
    setSel([]);
    const page = slide.closest(".exhibit-page");
    const op = { op: "delete", ids: [idOf(slide)] };
    // The last slide left: the page is loaded again (there is no slide to show in its place).
    if (page && document.querySelectorAll(".exhibit-page").length > 1) sendLive([op], { kind: "delete", page });
    else send([op]);
  };
  const plainText = (s) => s.replace(/\s+/g, " ").trim();  // as the server writes it (source._plain)
  const runLive = (job, newIds) => {
    if (!job || !job.page || !job.page.isConnected) return false;
    const pages = () => [...document.querySelectorAll(".exhibit-page")];
    let show;
    if (job.kind === "add") {
      const headingId = newIds && newIds[0];
      if (!Number.isInteger(headingId)) return false;
      const make = (tag, cls, id, text) => {
        const el = document.createElement(tag);
        if (cls) el.className = cls;
        if (id !== null) el.setAttribute("data-ex-id", String(id));
        if (text !== undefined) { el.setAttribute("data-ex-text", ""); el.textContent = plainText(text); }
        return el;
      };
      show = make("div", "exhibit-page", null);
      const slide = make("section", "exhibit-slide plain", null);
      const body = make("section", "ex-slide exhibit-slide-body", headingId - 1);
      body.append(make("p", "", headingId + 1, job.text));
      slide.append(make("h2", "exhibit-slide-title", headingId, job.heading), body);
      show.append(slide);
      job.page.after(show);
    } else {
      const list = pages(), at = list.indexOf(job.page);
      show = list[at + 1] || list[at - 1];
      job.page.remove();
    }
    document.querySelectorAll(".exhibit-slide").forEach((s, n) => { s.dataset.n = n + 1; });
    pages().forEach((p) => p.classList.toggle("active", p === show));
    dispatchEvent(new Event("exhibit-slides-ready"));  // slides.js counts the slides again and reports them
    if (job.kind === "add") selectIds(newIds);
    return true;
  };
  const addSection = (v) => {
    const picked = topLevel(sel).map(blockOf).filter(isBlock);
    const op = section(picked.pop() || blocks().pop() || null, v);
    if (op) send([op]);
  };

  const format = (cmd, value) => {
    if (cmd === "delete") { if (texting) endText(); removeSel(); return; }
    if (cmd === "addSlide" || cmd === "deleteSlide" || cmd === "addSection") {
      if (texting) endText();
      const v = value && typeof value === "object" ? value : {};
      if (cmd === "addSlide") addSlide(v); else if (cmd === "deleteSlide") deleteSlide(); else addSection(v);
      return;
    }
    if (cmd === "duplicate") {
      if (texting) endText();
      const list = topLevel(sel);
      if (list.length) send([{ op: "duplicate", ids: list.map(idOf) }]);
      return;
    }
    if (cmd === "insert") {
      if (texting) endText();
      const last = topLevel(sel).pop();
      const v = value && typeof value === "object" ? value : {};
      if (last && /^(h2|h3|p)$/.test(v.tag)) send([{ op: "insert", after: idOf(last), tag: v.tag, text: String(v.text || "") }]);
      return;
    }
    if (texting && cmd !== "align" && inlineFormat(cmd, value)) return;
    blockStyle(cmd, value);
  };

  // ---------------------------------------------------------------- gestures
  const startResize = (e, dir) => {
    if (!on || e.button !== 0 || sel.length !== 1) return;
    e.preventDefault(); e.stopPropagation();
    const el = sel[0], v = visualOf(el), r = v.getBoundingClientRect(), k = scaleOf(v);
    gesture = { kind: "resize", el, v, dir, x: e.clientX, y: e.clientY, k, w: r.width / k, h: r.height / k, t: translateOf(v),
      style: { width: v.style.width, height: v.style.height, translate: v.style.translate, maxWidth: v.style.maxWidth } };
    root.classList.add("exhibit-edit-dragging");
    try { e.target.setPointerCapture(e.pointerId); } catch (err) {}
  };
  const resizeTo = (g, e) => {
    const dx = (e.clientX - g.x) / g.k, dy = (e.clientY - g.y) / g.k;
    const set = {};
    if (/[ew]/.test(g.dir)) {
      const w = Math.max(16, g.w + (g.dir.includes("e") ? dx : -dx));
      g.v.style.width = px(w); g.v.style.maxWidth = "none"; set.width = px(w);
      if (g.dir.includes("w")) set.tx = g.t.x + (g.w - w);
    }
    if (/[ns]/.test(g.dir)) {
      const h = Math.max(16, g.h + (g.dir.includes("s") ? dy : -dy));
      g.v.style.height = px(h); set.height = px(h);
      if (g.dir.includes("n")) set.ty = g.t.y + (g.h - h);
    }
    const t = { x: set.tx === undefined ? g.t.x : set.tx, y: set.ty === undefined ? g.t.y : set.ty };
    if (set.tx !== undefined || set.ty !== undefined) set.translate = setTranslate(g.v, t);
    g.set = set;
    clearTimeout(g.refit); g.refit = setTimeout(() => refitDiagram(g.v), 60);
    redraw();
  };
  const endResize = (g) => {
    if (!g.set) return;
    const set = {};
    if (g.set.width) set.width = g.set.width;
    if (g.set.height) set.height = g.set.height;
    if ("translate" in g.set) set.translate = g.set.translate;
    refitDiagram(g.v);
    send([styleOp(g.el, set)]);
  };
  const moveTo = (g, e) => {
    const dx = e.clientX - g.x, dy = e.clientY - g.y;
    if (!g.moving) {
      if (Math.hypot(dx, dy) < 4) return;
      g.moving = true;
      swallow = true;
      root.classList.add("exhibit-edit-dragging");
      const s = getSelection(); if (s) s.removeAllRanges();
    }
    g.vs.forEach((v, i) => moveWithin(v, { x: g.ts[i].x + dx / g.ks[i], y: g.ts[i].y + dy / g.ks[i] }, g.ks[i], g.frames[i]));
    redraw();
  };
  const endMove = (g) => {
    if (!g.moving) {
      // A click inside the selection, not a drag: drill one level in.
      if (g.drill && g.drill !== sel[0]) setSel([g.drill]);
      return;
    }
    // Dragging only offsets: the element keeps its place in the page, so the Slides and Document layouts,
    // which are cut from the page's order, stay as they were.
    send(g.els.map((el, i) => styleOp(el, { translate: translateText(translateOf(g.vs[i])) })));
  };
  addEventListener("pointermove", (e) => {
    if (!on) return;
    if (gesture) {
      if (gesture.kind === "resize") resizeTo(gesture, e); else moveTo(gesture, e);
      return;
    }
    if (e.pointerType !== "mouse" || texting) return;
    const c = isOurs(e.target) ? [] : chain(e.target);
    const next = c.length ? firstPick(c) : null;
    if (next !== hoverEl) { hoverEl = next; redraw(); }
  }, true);
  const finish = (e) => {
    const g = gesture;
    if (!g) return;
    gesture = null;
    root.classList.remove("exhibit-edit-dragging");
    if (e.type === "pointercancel") {
      if (g.kind === "resize") Object.assign(g.v.style, g.style);
      else g.vs.forEach((v, i) => setTranslate(v, g.ts[i]));
    } else if (g.kind === "resize") endResize(g);
    else endMove(g);
    redraw();
  };
  addEventListener("pointerup", finish, true);
  addEventListener("pointercancel", finish, true);
  addEventListener("pointerdown", (e) => {
    swallow = false;
    if (!on || e.button !== 0) return;
    const t = e.target;
    if (isOurs(t)) return;
    if (texting) {
      if (texting.el.contains(t)) return;
      endText();
    }
    if (e.ctrlKey || e.metaKey) return;  // uses the page as it is
    const c = chain(t);
    if (!c.length) { setSel([]); return; }
    const ctl = t.closest && t.closest(CONTROL);
    if (ctl) {
      const owner = chain(ctl)[0];
      if (owner && sel.includes(owner)) return;  // the selected control: it works
      if (owner) {
        // First click on a control selects it, and the control doesn't see it.
        e.preventDefault();
        swallow = true;
        drawnOf.set(owner, drawnFor(owner, t));
        setSel(e.shiftKey ? (sel.includes(owner) ? sel.filter((x) => x !== owner) : sel.concat(owner)) : [owner]);
        return;
      }
    }
    if (e.shiftKey) {
      const el = firstPick(c);
      drawnOf.set(el, drawnFor(el, t));
      setSel(sel.includes(el) ? sel.filter((x) => x !== el) : sel.concat(el));
      return;
    }
    const inside = sel.some((el) => c.includes(el));
    const next = pick(c);
    drawnOf.set(next, drawnFor(next, t));
    if (!inside) { setSel([next]); return; }
    // Pressing inside the selection: a drag moves it, a click drills in (decided on release).
    e.preventDefault();
    const els = topLevel(sel), vs = els.map(visualOf);
    gesture = { kind: "move", x: e.clientX, y: e.clientY, els, vs, ts: vs.map(translateOf), ks: vs.map(scaleOf), frames: vs.map(frameOf), drill: next };
  }, true);
  addEventListener("click", (e) => {
    if (!swallow) return;
    swallow = false;
    e.preventDefault();
    e.stopImmediatePropagation();
  }, true);
  addEventListener("dblclick", (e) => {
    if (!on || isOurs(e.target) || e.ctrlKey || e.metaKey) return;
    let el = e.target.closest && e.target.closest("[data-ex-text]");
    while (el && el.parentElement && el.parentElement.closest("[data-ex-text]")) el = el.parentElement.closest("[data-ex-text]");
    if (!el || el.closest(CONTROL)) return;
    startText(el);
    // The caret goes where the double-click was.
    const at = document.caretRangeFromPoint && document.caretRangeFromPoint(e.clientX, e.clientY);
    if (texting && at && texting.el.contains(at.startContainer)) { const s = getSelection(); s.removeAllRanges(); s.addRange(at); }
  }, true);

  // ---------------------------------------------------------------- keys
  // Registered before slides.js's capture handler (this script comes first), so arrows move the selection
  // instead of paging while something is selected.
  const ARROWS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
  addEventListener("keydown", (e) => {
    if (!on) return;
    const stop = () => { e.preventDefault(); e.stopImmediatePropagation(); };
    const mod = e.ctrlKey || e.metaKey, key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    if (texting) {
      if (e.key === "Escape") { stop(); const el = texting.el; endText(); setSel([el]); }
      else if (e.key === "Enter" && !e.isComposing) { stop(); document.execCommand("insertLineBreak"); }
      return;
    }
    const t = e.target;
    if (t && t.closest && t.closest("input, textarea, select, [contenteditable]")) return;  // the page's own fields
    if (mod && !e.altKey && (key === "z" || key === "y")) { stop(); post({ type: "key", name: key === "y" || e.shiftKey ? "redo" : "undo" }); return; }
    if (mod && key === "v") { stop(); post({ type: "key", name: "paste" }); return; }
    if (!sel.length) return;
    if (ARROWS[e.key] && !mod && !e.altKey) {
      stop();
      const step = e.shiftKey ? 10 : 1;
      nudgeBy(ARROWS[e.key][0] * step, ARROWS[e.key][1] * step);
      return;
    }
    if (e.key === "Delete" || e.key === "Backspace") { stop(); removeSel(); return; }
    if (e.key === "Escape") { stop(); setSel([]); return; }
    if ((e.key === "Enter" || e.key === "F2") && sel.length === 1 && sel[0].hasAttribute("data-ex-text")) { stop(); startText(sel[0]); return; }
    if (!mod || e.altKey) return;
    if (key === "c") {
      const s = getSelection();
      if (s && !s.isCollapsed && String(s).trim()) return;  // copying highlighted words: the browser does it
      stop(); post({ type: "key", name: "copy" });
    } else if (key === "d") { stop(); format("duplicate"); }
    else if (key === "b") { stop(); format("bold"); }
    else if (key === "i") { stop(); format("italic"); }
  }, true);

  // ---------------------------------------------------------------- the viewer
  const renumber = (shifts) => {
    if (!Array.isArray(shifts) || !shifts.length) return;
    const all = [...document.querySelectorAll("[data-ex-id]")];
    for (const s of shifts) {
      if (!Number.isInteger(s.from) || !Number.isInteger(s.by)) continue;
      for (const el of all) { const id = idOf(el); if (id >= s.from) el.setAttribute("data-ex-id", String(id + s.by)); }
    }
  };
  addEventListener("message", (e) => {
    if (e.source !== parent) return;
    const m = e.data;
    if (!m || m.channel !== CH) return;
    if (m.type === "enable") {
      on = !!m.on;
      root.classList.toggle("exhibit-edit-on", on);
      if (!on) { if (texting) endText(); hoverEl = null; setSel([]); }
      else if (Array.isArray(m.select) && m.select.length) selectIds(m.select);
    } else if (m.type === "format" && on) format(m.cmd, m.value);
    else if (m.type === "applied") {
      seen++;
      renumber(m.shifts);
      if (m.live) {
        const job = liveJobs.shift();
        if (!runLive(job, m.new_ids)) post({ type: "reload" });  // couldn't do it in place: load the page again
      }
      report();
    }
    else if (m.type === "select" && on) selectIds(m.ids);
  });
  root.addEventListener("pointerleave", () => { if (hoverEl) { hoverEl = null; redraw(); } });
  addEventListener("scroll", () => { if (sel.length || hoverBox) redraw(); }, { capture: true, passive: true });
  addEventListener("resize", redraw);
  const ready = () => post({ type: "ready" });
  if (document.readyState === "loading") addEventListener("DOMContentLoaded", ready); else ready();
})();
