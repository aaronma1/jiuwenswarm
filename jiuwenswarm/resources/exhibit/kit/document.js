(() => {
  const standalone = parent === window;
  const W = 816, H = 1056, MT = 96, MS = 96, MB = 96;  // Letter in CSS px; 1 in margins, Word's and Google Docs' default
  window.__exhibitPageRoom = H - MT - MB;  // the height content can have on one page (the document mold sizes diagrams to it)
  let sheet = null, stage = null, total = 0, current = -1, scale = 1, extras = [];
  const css = (rules) => { const s = document.createElement("style"); s.textContent = rules; document.head.appendChild(s); return s; };
  const paperRules = () => {
    // Print rules everywhere, and screen-only rules (narrow-window layouts) nowhere.
    let copied = "";
    for (const sheetRules of [...document.styleSheets]) {
      // The plugin's kits (diagrams) keep their print rules for paper: on screen their controls stay.
      const owner = sheetRules.ownerNode;
      if (owner && owner.hasAttribute && owner.hasAttribute("data-exhibit-kit")) continue;
      let rules;
      try { rules = [...sheetRules.cssRules]; } catch (err) { continue; }
      for (const rule of rules) {
        if (!(rule instanceof CSSMediaRule)) continue;
        const media = rule.media.mediaText.toLowerCase();
        if (media.includes("print") && !media.includes("not print")) {
          for (const inner of rule.cssRules) copied += inner.cssText + "\n";
        } else if (media.includes("screen")) {
          rule.media.mediaText = "not all";
        }
      }
    }
    return copied;
  };
  // Where a block sits on the sheet and how tall it looks, in page px. From its box on screen, not
  // offsetTop: an inline <svg> has none, and a block shrunk to fit (below) is shorter than its layout.
  const zoomOf = () => sheet.getBoundingClientRect().width / sheet.offsetWidth || 1;
  const place = (el) => {
    const z = zoomOf(), r = el.getBoundingClientRect();
    return { top: (r.top - sheet.getBoundingClientRect().top) / z, height: r.height / z, width: r.width / z };
  };
  const relTop = (el) => place(el).top;
  const isContainer = (el) => {
    const s = getComputedStyle(el);
    if (s.display !== "block" || !el.children.length) return false;
    if (s.breakInside === "avoid" || s.breakInside === "avoid-page") return false;
    if (parseFloat(s.borderTopWidth) || parseFloat(s.borderBottomWidth)) return false;
    if (parseFloat(s.paddingTop) || parseFloat(s.paddingBottom)) return false;
    if (s.backgroundColor !== "rgba(0, 0, 0, 0)" && s.backgroundColor !== "transparent") return false;
    return true;
  };
  // A styled box (a card: padding, border, background) or a block marked to stay whole is still broken
  // between its children when it's taller than a page and they sit one under another, as Word and
  // browsers' print layout break a box that can't fit (its background then runs onto the next page).
  // Pictures, charts, diagrams, tables, code and figures aren't: they're shrunk to fit instead (below).
  const ATOMIC = /^(IMG|SVG|CANVAS|VIDEO|IFRAME|OBJECT|EMBED|PICTURE|TABLE|FIGURE|PRE)$/i;
  const breakable = (el) => {
    if (ATOMIC.test(el.tagName) || el.matches(".exhibit-diagram-wrap, .exhibit-chart, [data-chart]")) return false;
    if (!(el instanceof HTMLElement) || el.offsetHeight <= H - MT - MB) return false;
    const kids = [...el.children].filter((k) => k.getBoundingClientRect().height);
    if (kids.length < 2) return false;
    for (let i = 1; i < kids.length; i++) {  // side by side (a grid, columns): not one under another
      const a = kids[i - 1].getBoundingClientRect(), b = kids[i].getBoundingClientRect();
      if (b.top < a.bottom - 2) return false;
    }
    return true;
  };
  // A picture: media, a diagram, a chart, or a block that is mostly one of them. Text is never shrunk
  // just to save space, only when it couldn't fit otherwise.
  const MEDIA = "img, svg, canvas, video, iframe, object, embed, picture";
  const picture = (el) => {
    if (el.matches(MEDIA + ", .exhibit-diagram-wrap") || (window.__exhibitChartInfo && window.__exhibitChartInfo.has(el))) return true;
    const big = el.querySelector(MEDIA), h = el.getBoundingClientRect().height;
    return !!big && h > 0 && big.getBoundingClientRect().height >= 0.7 * h;
  };
  const blocks = (el, out) => {
    for (const child of el.children) {
      if (child.classList.contains("exhibit-page-extra")) continue;
      const s = getComputedStyle(child);
      if (s.display === "none" || s.position === "absolute" || s.position === "fixed") continue;
      if (child.tagName === "SCRIPT" || child.tagName === "STYLE") continue;
      if (isContainer(child) || breakable(child)) blocks(child, out); else out.push(child);
    }
    return out;
  };
  // A block wider than the text column, or taller than the room left on its page, is shrunk to fit,
  // keeping its shape: as Pandoc's LaTeX output caps every picture at the line width and the text
  // height (\maxwidth, \maxheight, keepaspectratio) and Word scales a picture down to the margins.
  // A transform, so the page's own code (a chart's hover) still sees true positions; the layout height
  // it no longer uses is given back with a negative bottom margin.
  let shrunk = [];
  const SHRINK = ["transform", "transform-origin", "margin-bottom", "margin-left", "overflow", "zoom"];
  const unshrinkAll = () => {
    for (const [el, saved] of shrunk) {
      SHRINK.forEach((p, i) => {
        if (saved[i]) el.style.setProperty(p, saved[i][0], saved[i][1]); else el.style.removeProperty(p);
      });
      delete el.dataset.exhibitScale;
    }
    shrunk = [];
  };
  const scaleOf = (el) => parseFloat(el.dataset && el.dataset.exhibitScale) || 1;
  const shrinkTo = (el, k, center) => {
    const before = place(el), column = W - 2 * MS;
    let entry = shrunk.find((x) => x[0] === el);
    if (!entry) {
      entry = [el, SHRINK.map((p) => el.style.getPropertyValue(p)
        ? [el.style.getPropertyValue(p), el.style.getPropertyPriority(p)] : null),
        parseFloat(getComputedStyle(el).marginBottom) || 0, el.offsetHeight !== undefined ? el.offsetHeight : before.height];
      shrunk.push(entry);
    }
    const mb = entry[2], layoutH = entry[3];
    const dx = center ? Math.max(0, (column - before.width / scaleOf(el) * k) / 2) : 0;
    el.style.setProperty("overflow", "visible", "important");
    if (document.documentElement.classList.contains("exhibit-paper")) {
      // On paper, zoom: printing breaks pages by layout boxes, which a transform doesn't shrink.
      el.style.setProperty("zoom", String(k), "important");
      el.style.setProperty("margin-left", (dx / k) + "px", "important");
      el.dataset.exhibitScale = k;
      return;
    }
    el.dataset.exhibitScale = k;
    el.style.setProperty("transform-origin", "0 0", "important");
    el.style.setProperty("transform", "translateX(" + dx + "px) scale(" + k + ")", "important");
    el.style.setProperty("margin-bottom", (mb - layoutH * (1 - k)) + "px", "important");
  };
  const fitWidth = (list) => {
    const column = W - 2 * MS;
    for (const el of list) {
      if (el.tagName === "PRE") continue;  // code wraps on the page instead (the mold's style)
      const sheetLeft = sheet.getBoundingClientRect().left, z = zoomOf();
      const left = (el.getBoundingClientRect().left - sheetLeft) / z - MS;
      const wide = Math.max(el.scrollWidth || 0, place(el).width) + Math.max(0, left);
      if (wide > column + 1) shrinkTo(el, column / wide, false);
    }
  };
  // Splitting a paragraph across pages, as Paged.js does: its text after the last line that fits moves to a
  // copy of the paragraph placed after it, keeping the lines its orphans and widows ask for on each side
  // (2 by default, as in Word). Only plain paragraphs of text and inline formatting, without ids. Undone
  // (the text moved back) before each layout.
  const INLINE = /^(A|ABBR|B|BDI|BDO|BR|CITE|CODE|DATA|DFN|EM|I|KBD|MARK|Q|S|SAMP|SMALL|SPAN|STRONG|SUB|SUP|TIME|U|VAR|DEL|INS)$/;
  let splits = [];
  // A paragraph being typed in by hand (the viewer's edit layer, edit.js) is kept whole: split, its text
  // would be in two elements carrying the same stamp.
  let whole = null;
  window.__exhibitEditWhole = (el) => { whole = el || null; if (stage) paginate(); };
  const plainText = (el) => el !== whole && el.tagName === "P" && !el.id && el instanceof HTMLElement
    && [...el.querySelectorAll("*")].every((d) => INLINE.test(d.tagName) && !d.id);
  const leadIn = (el) => {
    if (el.tagName !== "P") return false;
    const lh = parseFloat(getComputedStyle(el).lineHeight) || parseFloat(getComputedStyle(el).fontSize) * 1.4;
    return el.offsetHeight <= lh * 3.5;
  };
  const split = (el, limit) => {
    if (!plainText(el)) return null;
    const texts = [], walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let n; (n = walker.nextNode());) if (n.length) texts.push(n);
    const total = texts.reduce((s, n) => s + n.length, 0);
    if (total < 2) return null;
    const at = (g) => { for (const n of texts) { if (g < n.length) return [n, g]; g -= n.length; } return null; };
    const sheetTop = sheet.getBoundingClientRect().top, z = zoomOf();
    const box = (g) => {  // the character's box on the sheet, in page px
      const [n, o] = at(g), r = document.createRange();
      r.setStart(n, o); r.setEnd(n, o + 1);
      const rect = [...r.getClientRects()].pop() || r.getBoundingClientRect();
      return { top: (rect.top - sheetTop) / z, bottom: (rect.bottom - sheetTop) / z };
    };
    let lo = -1, hi = total - 1;  // last character whose line ends above the limit
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (box(mid).bottom <= limit) lo = mid; else hi = mid - 1; }
    if (lo < 0) return null;
    const lineTop = box(lo).top;
    let j = lo + 1, end = total;  // first character of the next line
    while (j < end) { const mid = (j + end) >> 1; if (box(mid).top > lineTop + 2) end = mid; else j = mid + 1; }
    if (j >= total) return null;
    const s = getComputedStyle(el), first = box(0), lh = Math.max(1, first.bottom - first.top);
    const p = place(el), before = Math.round((box(lo).bottom - p.top) / lh), after = Math.round((p.top + p.height - box(j).top) / lh);
    const orphans = parseInt(s.orphans) || 2, widows = parseInt(s.widows) || 2;
    // Too few lines left for the next page: move lines over to it, if enough stay on this one.
    if (after < widows && before - (widows - after) >= orphans) return split(el, box(lo).bottom - (widows - after) * lh + 1);
    if (before < orphans || after < widows) return null;
    const [n, o] = at(j), r = document.createRange();
    r.setStart(n, o); r.setEnd(el, el.childNodes.length);
    const rest = el.cloneNode(false);
    rest.append(r.extractContents());
    rest.classList.add("exhibit-page-rest");
    const saved = el.getAttribute("style");
    el.style.setProperty("margin-bottom", "0", "important");
    el.style.setProperty("text-align-last", s.textAlign === "justify" ? "justify" : "auto");
    rest.style.setProperty("margin-top", "0", "important");
    rest.style.setProperty("text-indent", "0", "important");
    el.after(rest);
    splits.push([el, rest, saved]);
    return rest;
  };
  const unsplitAll = () => {
    // Elements the split cut in two (a <b> across the break) are joined again.
    const join = (a, b) => {
      if (!a || !b || a.nodeType !== 1 || b.nodeType !== 1 || !a.cloneNode(false).isEqualNode(b.cloneNode(false))) return;
      const seam = a.lastChild;
      while (b.firstChild) a.append(b.firstChild);
      b.remove();
      if (seam) join(seam, seam.nextSibling);
    };
    for (const [el, rest, saved] of splits.reverse()) {
      const seam = el.lastChild;
      while (rest.firstChild) el.append(rest.firstChild);
      rest.remove();
      if (seam) join(seam, seam.nextSibling);
      el.normalize();
      if (saved === null) el.removeAttribute("style"); else el.setAttribute("style", saved);
    }
    splits = [];
  };
  const clear = () => {
    extras.forEach((e) => e.remove());
    extras = [];
    unshrinkAll();
    unsplitAll();
    if (sheet) sheet.style.height = "";
  };
  const spacer = (before, target) => {
    const gap = document.createElement("div");
    gap.className = "exhibit-page-extra exhibit-page-gap";
    gap.style.height = "0px";
    before.parentNode.insertBefore(gap, before);
    extras.push(gap);
    for (let i = 0; i < 3; i++) {  // margins collapse differently once the gap has height, so settle it
      const off = target - relTop(before);
      if (Math.abs(off) < 0.5) break;
      gap.style.height = Math.max(0, parseFloat(gap.style.height) + off) + "px";
    }
  };
  // Page breaks follow the content: when any block changes height after the pages were laid out (a
  // diagram or chart that draws late, a diagram's zoom or step controls, a section the page's own code
  // opens), they're laid out again. The spacers sit between blocks, so they don't trigger this.
  let watcher = null, pending = 0;
  const watch = (list) => {
    if (!window.ResizeObserver) return;
    if (watcher) watcher.disconnect();
    const heights = new Map();
    watcher = new ResizeObserver((entries) => {
      let changed = false;
      entries.forEach((e) => {
        const h = Math.round(e.contentRect.height);
        if (heights.has(e.target) && Math.abs(heights.get(e.target) - h) > 1) changed = true;
        heights.set(e.target, h);
      });
      if (changed) { clearTimeout(pending); pending = setTimeout(() => { if (stage) paginate(); }, 150); }
    });
    list.forEach((el) => watcher.observe(el));
  };
  const layOut = () => {
    clear();
    const list = blocks(sheet, []);
    watch(list);
    fitWidth(list);
    const ROOM = H - MT - MB, MIN_SHRINK = 0.5, FIT_HERE = 2 / 3;
    // Shrinks a block to the room left on its page, unless that would make it under half size (a
    // table, or something far taller than a page, then runs on instead: nothing in it is lost).
    const shrinkToPage = (el) => {
      if (el.tagName === "TABLE" || el.tagName === "PRE") return false;
      const at = place(el), bottom = (Math.floor(at.top / H) + 1) * H - MB;
      const k = (bottom - at.top) / at.height * (1 - 1e-3);
      if (k >= 1 || scaleOf(el) * k < MIN_SHRINK) return false;
      shrinkTo(el, scaleOf(el) * k, true);
      return true;
    };
    for (let i = 0; i < list.length; i++) {
      const el = list[i];
      const at = place(el), top = at.top, height = at.height;
      const page = Math.floor(top / H);
      const forced = getComputedStyle(el).breakBefore === "page" && top > page * H + MT + 1;
      const crosses = top + height > (page + 1) * H - MB + 0.5;
      if (!forced && !crosses) continue;
      let anchor = el, k = i;  // keep headings (break-after: avoid) with the block that follows
      while (!forced && k > 0 && getComputedStyle(list[k - 1]).breakAfter === "avoid"
             && Math.floor(relTop(list[k - 1]) / H) === page && i - k < 3) { k--; anchor = list[k]; }
      const atTop = relTop(anchor) <= page * H + MT + 1;
      // A paragraph is split at a line, so pages end at the bottom margin rather than a paragraph early
      // (its heading stays above it when its first lines fit: the paragraph's orphans). First, so that a
      // paragraph longer than a page runs on over pages rather than being shrunk onto one.
      if (!forced) {
        const rest = split(el, (page + 1) * H - MB);
        if (rest) { list.splice(i + 1, 0, rest); continue; }
      }
      if (!forced && (atTop || height > ROOM)) {
        // Too tall for any page (or for one with its heading): fit it where it is when at least two
        // thirds of it fit there, else start a page and fit it there.
        if (!atTop && (page + 1) * H - MB - top < height * FIT_HERE) spacer(anchor, (page + 1) * H + MT);
        shrinkToPage(el);
        continue;
      }
      // A picture that two thirds of fits here is shrunk where it is, rather than leave a page mostly empty.
      if (!forced && anchor === el && picture(el) && (page + 1) * H - MB - top >= height * FIT_HERE && shrinkToPage(el)) continue;
      // A heading and the short lead-in under it go with the picture they introduce.
      if (!forced && anchor === el && i > 1 && picture(el) && leadIn(list[i - 1])
          && getComputedStyle(list[i - 2]).breakAfter === "avoid" && Math.floor(relTop(list[i - 2]) / H) === page
          && relTop(list[i - 2]) > page * H + MT + 1) anchor = list[i - 2];
      spacer(anchor, (page + 1) * H + MT);
      if (place(el).top + place(el).height > (page + 2) * H - MB + 0.5) shrinkToPage(el);  // still too tall with its heading
    }
    total = Math.max(1, Math.ceil((sheet.scrollHeight - 1) / H));
    sheet.style.height = (total * H - 2) + "px";
    for (let p = 0; p < total; p++) {
      const card = document.createElement("div");
      card.className = "exhibit-page-extra exhibit-page-card";
      card.style.top = (p * H + 6) + "px";
      sheet.prepend(card);
      const number = document.createElement("div");
      number.className = "exhibit-page-extra exhibit-page-number";
      number.style.top = ((p + 1) * H - 44) + "px";
      number.textContent = (p + 1) + " / " + total;
      sheet.append(number);
      extras.push(card, number);
    }
    fitToWindow();
    current = -1;
    report();
  };
  // Pages are laid out without hand offsets (an inline `translate` from the viewer's edit layer): a block
  // dragged down would otherwise push the page breaks after it (see mold-blocks.js).
  const paginate = () => {
    const root = document.documentElement;
    root.classList.add("exhibit-unmoved");
    try { layOut(); } finally { root.classList.remove("exhibit-unmoved"); }
  };
  const fitToWindow = () => {
    // The body's width, not the window's: the item rail may keep a gutter at the right (data-exhibit-rail-room).
    const room = (document.body && document.body.clientWidth) || document.documentElement.clientWidth;
    scale = Math.min(1, (room - 32) / W);
    sheet.style.transform = "scale(" + scale + ")";
    stage.style.width = (W * scale) + "px";
    stage.style.height = (total * H * scale) + "px";
  };
  const pageInView = () => {
    const y = scrollY + innerHeight * 0.35 - stage.offsetTop;
    return Math.max(0, Math.min(total - 1, Math.floor(y / (H * scale))));
  };
  const report = (force) => {
    if (!total) return;
    const now = pageInView();
    if (now === current && !force) return;
    current = now;
    if (!standalone) parent.postMessage({ channel: "exhibit-pages", current, total }, "*");
  };
  const go = (n) => {
    if (!total) return;
    const page = Math.max(0, Math.min(total - 1, n));
    scrollTo({ top: stage.offsetTop + page * H * scale - 12, behavior: "instant" });
    current = -1;
    report();
  };
  addEventListener("message", (e) => {
    if (standalone || e.source !== parent) return;
    const m = e.data;
    if (!m || m.channel !== "exhibit-pages") return;
    if (m.op === "next") go(pageInView() + 1);
    else if (m.op === "prev") go(pageInView() - 1);
    else if (m.op === "goto" && Number.isInteger(m.page)) go(m.page);
    else if (m.op === "hello") report(true);
  });
  const start = () => {
    sheet = document.querySelector(".sheet");
    if (!sheet || stage) return;
    document.documentElement.classList.add("exhibit-paged");
    css(paperRules()
      + "html.exhibit-paged,html.exhibit-paged body{background:#e9e8e4!important}"
      + "@media (prefers-color-scheme: dark){html.exhibit-paged,html.exhibit-paged body{background:#1b1b1a!important}}"
      + "html.exhibit-paged body{margin:0;padding:16px 0 24px}"
      + ".exhibit-page-stage{margin:0 auto;position:relative}"
      + "html.exhibit-paged .sheet{position:absolute;top:0;left:0;isolation:isolate;transform-origin:0 0;"
      + "width:" + W + "px!important;max-width:none!important;margin:0!important;"
      + "padding:" + MT + "px " + MS + "px " + MB + "px!important;border:0!important;border-radius:0!important;"
      + "box-shadow:none!important;background:transparent!important;overflow:hidden}"
      + ".exhibit-page-card{position:absolute;left:0;width:" + W + "px;height:" + (H - 12) + "px;z-index:-1;"
      + "background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.12),0 8px 24px rgba(0,0,0,.08)}"
      + ".exhibit-page-number{position:absolute;right:" + MS + "px;font:8pt/1 system-ui,sans-serif;color:#888}"
      + ".exhibit-page-gap{display:block!important;margin:0!important;padding:0!important;border:0!important}"
      + "@page{size:8.5in 11in;margin:0}"
      + "html.exhibit-unmoved [style*=translate]{translate:none!important}"
      + "@media print{html.exhibit-paged,html.exhibit-paged body{background:none!important;padding:0!important}"
      + ".exhibit-page-stage{width:auto!important;height:auto!important;margin:0!important}"
      + "html.exhibit-paged .sheet{position:relative;transform:none!important}"
      + ".exhibit-page-card{display:none}}");
    stage = document.createElement("div");
    stage.className = "exhibit-page-stage";
    sheet.parentNode.insertBefore(stage, sheet);
    stage.appendChild(sheet);
    paginate();
    addEventListener("scroll", () => report(), { passive: true });
    addEventListener("resize", () => { fitToWindow(); report(true); });
    // Printing from the browser: lay the pages out in their paper form first (see html.exhibit-paper).
    const paper = (on) => { if (document.documentElement.classList.contains("exhibit-paper") !== on) {
      document.documentElement.classList.toggle("exhibit-paper", on); paginate(); } };
    addEventListener("beforeprint", () => paper(true));
    addEventListener("afterprint", () => paper(false));
  };
  const again = () => { if (stage) paginate(); };
  if (document.readyState === "loading") addEventListener("DOMContentLoaded", start); else start();
  addEventListener("load", () => { start(); again(); setTimeout(again, 600); });
  if (document.fonts) document.fonts.ready.then(again);
})();