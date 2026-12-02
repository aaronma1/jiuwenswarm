(() => {
  const errors = [];
  const add = (text) => {
    text = String(text || "").replace(/\s+/g, " ").trim().slice(0, 300);
    if (text && errors.length < 10 && !errors.includes(text)) errors.push(text);
  };
  const say = (v) => (v && v.message ? v.message : typeof v === "object" ? (() => { try { return JSON.stringify(v); } catch (e) { return String(v); } })() : String(v));
  addEventListener("error", (e) => {
    const t = e.target;
    // A library the kits load: a missing local copy (a fresh install, while it downloads) falls back to the
    // CDN, so its error isn't one; if both fail, the chart or diagram says so itself.
    if (t && t !== window && t.hasAttribute && t.hasAttribute("data-exhibit-lib")) return;
    if (t && t !== window && (t.tagName === "SCRIPT" || t.tagName === "LINK")) add("Couldn't load " + (t.src || t.href));
    else if (e.message) add(e.message + (e.lineno ? " (line " + e.lineno + ")" : ""));
  }, true);
  addEventListener("unhandledrejection", (e) => add("Unhandled promise rejection: " + say(e.reason)));
  const original = console.error;
  console.error = function (...args) {
    // The diagram kit logs each failed diagram too; those are reported from the diagram itself.
    if (!/^exhibit-diagram:/.test(String(args[0]))) add(args.map(say).join(" "));
    return original.apply(this, args);
  };
  // Page rules (0.4.0, after the JWMemory capstone): read-only tables of numbers, navigation the page
  // builds for itself, emojis in headings and labels, and prose put in boxes. Exhibit's own parts
  // (classes starting "exhibit-", the kits' elements, ECharts containers) are skipped.
  const layout = () => {
    const kit = (el) => el.closest('[class*="exhibit-"], [data-exhibit-kit], [_echarts_instance_]');
    const seen = (el) => {
      const r = el.getBoundingClientRect(), s = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && parseFloat(s.opacity) > 0;
    };
    const clip = (t, n) => String(t || "").replace(/\s+/g, " ").trim().slice(0, n || 50);
    // Tables whose cells are mostly numbers and can't be edited (hidden ones count: a closed section is still on the page).
    const NUM = /^[~≈<>±+\-−$€£¥]?\s*\d[\d,.\s]*\s*(%|k|m|bn|s|ms|min|h|x|×)?$/i;
    const tables = [...document.querySelectorAll("table")].filter((t) => !kit(t)).map((t) => {
      const cells = [...t.querySelectorAll("td")];
      const numeric = cells.filter((c) => NUM.test(c.textContent.trim())).length;
      const editable = cells.some((c) => c.isContentEditable ||
        c.querySelector('input:not([type="checkbox"]):not([type="radio"]), select, textarea, [contenteditable=""], [contenteditable="true"]'));
      return { numeric, editable, start: clip([...t.querySelectorAll("th, td")].map((c) => c.textContent.trim()).join(" "), 60) };
    }).filter((t) => t.numeric >= 4 && !t.editable).map((t) => t.start);
    // Navigation: a bar or rail that stays on screen with links or buttons (not a full-screen app or game),
    // and menus of 3 or more links that jump to places in the page.
    const nav = new Set();
    document.querySelectorAll("body *").forEach((el) => {
      if (kit(el) || !seen(el)) return;
      const pos = getComputedStyle(el).position;
      if (pos !== "fixed" && pos !== "sticky") return;
      const r = el.getBoundingClientRect();
      if (r.width > innerWidth * 0.6 && r.height > innerHeight * 0.6) return;
      if (el.querySelectorAll("a, button").length >= 2 && ![...nav].some((n) => n.contains(el))) nav.add(el);
    });
    const menus = new Map();
    document.querySelectorAll('a[href^="#"]').forEach((a) => {
      const id = decodeURIComponent((a.getAttribute("href") || "").slice(1));
      if (!id || kit(a) || !document.getElementById(id)) return;
      const box = a.closest("nav, ul, ol") || (a.parentElement && a.parentElement.parentElement) || a.parentElement;
      if (box) menus.set(box, (menus.get(box) || 0) + 1);
    });
    menus.forEach((count, box) => { if (count >= 3 && ![...nav].some((n) => n.contains(box) || box.contains(n))) nav.add(box); });
    // Emojis (characters drawn as emoji by default, or forced with U+FE0F) in headings, buttons and labels.
    // Media symbols (play, pause, fast-forward) are fine on buttons.
    const EMOJI = /\p{Emoji_Presentation}|\p{Extended_Pictographic}️/u;
    const MEDIA = /[⏩-⏺]️?/gu;
    const emoji = [...document.querySelectorAll('h1, h2, h3, h4, h5, h6, button, label, th, summary, legend, [role="tab"], nav a')]
      .filter((el) => !kit(el)).map((el) => clip(el.textContent, 40)).filter((t) => EMOJI.test(t.replace(MEDIA, "")));
    // Prose in a box: a bordered or shaded block of paragraphs with nothing to use or look at inside.
    // Section-level containers (with an h1 or h2) are the page's layout, not boxes.
    const bodyBg = document.body ? getComputedStyle(document.body).backgroundColor : "";
    const boxes = [];
    document.querySelectorAll("div, section, article, aside, details").forEach((el) => {
      // Exhibit's page parts (ex-callout, ex-panel, ...) are boxes on purpose, restyled or not.
      if (kit(el) || !seen(el) || el.closest('[class^="ex-"], [class*=" ex-"]') || boxes.some((b) => b.contains(el))) return;
      const s = getComputedStyle(el);
      const sides = ["Top", "Right", "Bottom", "Left"].filter((k) => parseFloat(s["border" + k + "Width"]) > 0 && s["border" + k + "Style"] !== "none").length;
      const bg = s.backgroundColor;
      const shaded = bg && bg !== "transparent" && !/rgba\(.*,\s*0\)$/.test(bg) && bg !== bodyBg;
      if (sides < 3 && !shaded) return;
      if (el.querySelector("h1, h2, input, button, select, textarea, canvas, svg, table, pre, img, video, [_echarts_instance_]")) return;
      if (!el.querySelector("p, li") || el.innerText.trim().length < 160) return;
      boxes.push(el);
    });
    // Charts (from the chart kit's records): a heading just above that repeats the chart's own title.
    // (Notes on charts all of one type and on text reciting a chart's numbers were tried and dropped on
    // 2026-11-12: the agent switched chart types, but the charts it changed came out worse.)
    const info = window.__exhibitChartInfo;
    const charts = info && info.forEach ? [...info.entries()].filter(([el]) => el.isConnected) : [];
    const words = (s) => new Set(String(s).toLowerCase().match(/[a-z0-9]{3,}/g) || []);
    const same = (a, b) => { const x = words(a), y = words(b); if (x.size < 2 || y.size < 2) return false; let n = 0; x.forEach((w) => { if (y.has(w)) n++; }); return n / Math.min(x.size, y.size) >= 0.6; };
    const titles = [];
    charts.forEach(([el, c]) => {
      if (!c.title) return;
      let node = el, prev = null;
      for (let k = 0; k < 3 && node && !prev; k++) { prev = node.previousElementSibling; node = node.parentElement; }
      // Only a heading counts (2026-11-26): a paragraph just above the chart that shared two of its title's words
      // ("2024", "month") was reported as a heading repeating it, four times in a row, until the agent deleted
      // the chart's title.
      if (prev && !/^H[1-6]$/.test(prev.tagName) && prev.getAttribute("role") !== "heading") prev = null;
      const text = prev ? clip(prev.innerText, 120) : "";
      if (text && text.length < 160 && same(text, c.title)) titles.push(clip(c.title, 50));
    });
    // Value axes with no name (so no unit), and score bars standing alone: a score bar compares items on
    // one scale, so it comes in a group of two or more (2026-11-12, the user's call).
    const unnamed = charts.filter(([, c]) => c.unnamed).map(([el, c]) => clip(c.title || el.id || "a chart", 50));
    const lone = [...document.querySelectorAll(".ex-score")].filter((s) => s.parentElement &&
      [...s.parentElement.children].filter((c) => c.classList && c.classList.contains("ex-score")).length < 2).map((s) => clip(s.innerText, 50));
    // The page's own CSS for Exhibit's parts (2026-11-12: an agent rewrote every part's style, so the look
    // wasn't Exhibit's), and reference items that number themselves inside a list that already does.
    const restyled = new Set();
    const scan = (rules) => { for (const r of rules || []) {
      if (r.selectorText) (r.selectorText.match(/\.ex-[a-z-]+/g) || []).forEach((c) => restyled.add(c));
      if (r.cssRules) scan(r.cssRules);
    } };
    for (const sheet of document.styleSheets) {
      if (sheet.ownerNode && sheet.ownerNode.hasAttribute && sheet.ownerNode.hasAttribute("data-exhibit-kit")) continue;
      try { scan(sheet.cssRules); } catch (e) {}
    }
    const selfNumbered = [...document.querySelectorAll(".ex-refs > li")].filter((li) => /^\s*\[?\d+[.)\]]\s/.test(li.textContent)).map((li) => clip(li.textContent, 40));
    // Page width (2026-11-13): the content column, the narrowest box that still holds 80% of the page's
    // text. Recent freeform pages kept to 800-1150 px, but some ran the full window. Pages with little
    // text (apps, games) are left alone.
    const total = (document.body && document.body.innerText || "").length;
    let column = 0;
    if (total >= 600) {
      column = document.documentElement.clientWidth;
      for (const el of document.querySelectorAll("body, body *")) {
        if (kit(el)) continue;
        const s = getComputedStyle(el), w = el.getBoundingClientRect().width - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight);
        if (w >= 300 && w < column && (el.innerText || "").length >= total * 0.8) column = w;
      }
      column = Math.round(column);
    }
    return { tables, nav: [...nav].map((el) => clip(el.innerText, 60)), emoji, boxes: boxes.map((el) => clip(el.innerText, 50)), titles, unnamed, lone,
      restyled: [...restyled].slice(0, 8), selfNumbered, column, window: document.documentElement.clientWidth };
  };
  const write = () => {
    const diagrams = [...document.querySelectorAll(".exhibit-diagram-wrap")].map((w) => {
      const error = w.querySelector(".exhibit-diagram-error");
      if (error) return { state: "failed", error: error.textContent.replace(/^This diagram couldn't be drawn:\s*/, "").slice(0, 400) };
      return { state: w.querySelector("svg") ? "drawn" : "empty" };
    });
    // Drawings whose text is too small to read at this window size: kit diagrams and the page's own SVGs.
    const wraps = [...document.querySelectorAll(".exhibit-diagram-wrap")];  // numbered as in "diagrams"
    const small = [];
    let own = 0;
    document.querySelectorAll("svg").forEach((svg) => {
      if (svg.parentElement && svg.parentElement.closest("svg")) return;
      const r = svg.getBoundingClientRect();
      const sizes = [];
      svg.querySelectorAll("text, foreignObject").forEach((el) => {
        const leaf = el.tagName.toLowerCase() === "foreignobject"  // HTML labels: the innermost elements with text
          ? [...el.querySelectorAll("*")].filter((x) => !x.children.length && x.textContent.trim())
          : (el.textContent.trim() ? [el] : []);
        const ctm = el.getScreenCTM && el.getScreenCTM();  // how much the drawing is scaled on screen
        if (!ctm || !leaf.length) return;
        const scale = Math.hypot(ctm.a, ctm.b);
        leaf.forEach((x) => { const b = x.getBoundingClientRect(); if (b.width && b.height) sizes.push(parseFloat(getComputedStyle(x).fontSize) * scale); });
      });
      if (!r.width || !r.height || sizes.length < 2) return;
      const k = wraps.findIndex((w) => w.contains(svg));
      if (k < 0) own += 1;
      sizes.sort((x, y) => x - y);
      const px = sizes[sizes.length >> 1];
      if (px < 10) small.push({ name: k >= 0 ? "Diagram " + (k + 1) : "Drawing " + own + " (it starts “" + [...svg.querySelectorAll("text, foreignObject")].map((x) => x.textContent.trim()).filter(Boolean).join(" ").slice(0, 40) + "”)", px: Math.round(px * 10) / 10 });
    });
    const report = { errors, diagrams, small, views, layout: layout(), text: document.body ? document.body.innerText : "" };
    let el = document.getElementById("exhibit-check");
    if (!el) {
      el = document.createElement("script");
      el.id = "exhibit-check";
      el.type = "application/json";
      document.documentElement.appendChild(el);
    }
    el.textContent = JSON.stringify(report).replace(/</g, "\\u003c");
  };
  // Diagrams no view can show readably (0.4.2): the Slides and Document views fit each diagram to a slide's
  // body (826 x 357 px, less its step controls) or a Letter page's text column (624 x 864 px), turning it
  // the other way when that's larger. A diagram whose labels stay under 8 px both ways is too big for that
  // view (the views themselves aim for 11 px; 8 px flags only the ones no layout can rescue: a 20-step chain,
  // a 15-message sequence, while a 6-message sequence at 8.6 px passes).
  let views = [];
  const checkViews = async () => {
    const layout = window.__exhibitDiagramLayout;
    if (!layout) return;
    await layout.ready();
    const found = [];
    for (const [i, w] of [...document.querySelectorAll(".exhibit-diagram-wrap")].entries()) {
      const box = w.querySelector(".exhibit-diagram-box");
      if (!box || !box.querySelector("svg")) continue;
      const extra = w.offsetHeight - box.offsetHeight;  // step controls and captions
      const slides = await layout.textIn(w, Math.min(826, box.clientWidth), 357 - extra, { grow: true });
      const page = await layout.textIn(w, Math.min(624, box.clientWidth), 864 - extra);
      if ((slides !== null && slides < 8) || (page !== null && page < 8)) found.push({ name: "Diagram " + (i + 1), slides, document: page });
    }
    views = found;
    write();
  };
  addEventListener("load", () => { write(); checkViews().catch(() => {}); setTimeout(write, 2000); setTimeout(write, 4500); });
})();