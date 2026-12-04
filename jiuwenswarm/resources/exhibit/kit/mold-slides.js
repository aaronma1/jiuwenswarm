(() => {
  const MIN_FIT = 0.6;  // our slides preset's smallest text
  const PICTURE_GIVE = 0.15;  // how much of its size a slide's picture gives up to keep the text around it
  const isHeading = (el) => /^H[1-6]$/.test(el.tagName);
  const level = (h) => Number(h.tagName[1]);
  const ready = () => new Promise((resolve) => {
    const started = Date.now();
    const check = () => {
      const pending = [...document.querySelectorAll(".exhibit-diagram-wrap")].some((w) => !w.dataset.state);
      if (pending && Date.now() - started < 6000) return setTimeout(check, 50);
      Promise.resolve(document.fonts && document.fonts.ready).then(() => setTimeout(resolve, 200));
    };
    check();
  });
  const make = (tag, cls) => { const el = document.createElement(tag); if (cls) el.className = cls; return el; };
  const mold = async () => {
    // Colours of the page, for the slides' background, accent and muted text.
    const cs = getComputedStyle(document.body), root = getComputedStyle(document.documentElement);
    const bg = [cs.backgroundColor, root.backgroundColor].find((c) => c && !/rgba\([^)]*,\s*0\)$/.test(c) && c !== "transparent") || "#fff";
    document.documentElement.style.setProperty("--exhibit-slide-bg", bg);
    const accent = root.getPropertyValue("--accent").trim();
    if (accent) document.documentElement.style.setProperty("--exhibit-slide-accent", accent);
    const muted = root.getPropertyValue("--muted").trim();
    if (muted) document.documentElement.style.setProperty("--exhibit-slide-muted", muted);
    const blocks = window.__exhibitMoldBlocks();
    if (!blocks.length) return;
    // Each block keeps (at most) the width it had on the page, so nothing reflows into a shape the page
    // wasn't made for (a drawing sized from its box outgrowing a fixed-height frame).
    for (const b of blocks) {
      const w = b.getBoundingClientRect().width;
      if (w > 0 && !/^H[1-6]$/.test(b.tagName)) b.style.setProperty("max-width", Math.ceil(w) + "px");
    }
    // Pandoc's title block: the page's first <h1> when it comes first, and a paragraph right after it as
    // the subtitle. Anything else before the first slide heading goes on a slide of its own.
    let start = 0, titleHeading = null, subtitle = null;
    if (isHeading(blocks[0]) && level(blocks[0]) === 1) {
      titleHeading = blocks[0]; start = 1;
      if (blocks[1] && blocks[1].tagName === "P") { subtitle = blocks[1]; start = 2; }
    }
    const rest = blocks.slice(start);
    // Pandoc's slide level.
    let slideLevel = 7;
    rest.forEach((b, i) => { if (isHeading(b) && rest[i + 1] && !isHeading(rest[i + 1]) && rest[i + 1].tagName !== "HR") slideLevel = Math.min(slideLevel, level(b)); });
    const deck = make("div", "exhibit-deck");
    const slides = [];
    const newSlide = (kind, heading) => {
      const page = make("div", "exhibit-page"), slide = make("section", "exhibit-slide " + kind), body = make("div", "exhibit-slide-body");
      if (heading) { heading.classList.add("exhibit-slide-title"); slide.append(heading); }
      slide.append(body); page.append(slide); deck.append(page);
      const s = { page, slide, body, kind, title: heading ? heading.textContent.trim() : "" };
      slides.push(s);
      return s;
    };
    let current = newSlide(titleHeading ? "title" : "plain", titleHeading);
    if (subtitle) current.body.append(subtitle);
    if (titleHeading) current = newSlide("plain", null);
    for (const b of rest) {
      if (b.tagName === "HR") { current = newSlide("plain", null); continue; }
      if (isHeading(b) && level(b) < slideLevel) { newSlide("section", b); current = newSlide("plain", null); continue; }
      if (isHeading(b) && level(b) === slideLevel) { current = newSlide("plain", b); continue; }
      current.body.append(b);
    }
    document.body.append(deck);
    document.documentElement.classList.add("exhibit-molded");
    // Drop empty slides (a section title already shown, a trailing <hr>).
    for (const s of [...slides]) {
      if (!s.body.children.length && s.kind === "plain" && !s.slide.querySelector(".exhibit-slide-title")) { s.page.remove(); slides.splice(slides.indexOf(s), 1); }
    }
    // A slide's one picture (a kit chart or diagram) takes the room the rest of the slide leaves, as
    // reveal.js's r-stretch does, before anything shrinks or moves to another slide: a chart redraws at that
    // height, a diagram is drawn at the size that fits it (growing up to larger labels, never below
    // readable ones unless it's alone and must). Slides with several pictures keep them as they are.
    const layout = window.__exhibitDiagramLayout;
    // A kit chart's height is the slide's to set: boxes the page put around it give up their own heights (a
    // wrapper with min-height:400px kept a squeezed chart's slide overflowing, 2026-12-04).
    if (window.__exhibitChartInfo) {
      for (const el of window.__exhibitChartInfo.keys()) {
        const body = el.closest(".exhibit-slide-body");
        for (let box = el.parentElement; body && box && box !== body; box = box.parentElement) {
          box.style.setProperty("min-height", "0", "important");
          box.style.setProperty("height", "auto", "important");
        }
      }
    }
    const picture = (body) => {
      const diagrams = layout ? [...body.querySelectorAll(".exhibit-diagram-wrap")].filter((w) => w.querySelector(".exhibit-diagram-box svg")) : [];
      const charts = window.__exhibitChartInfo ? [...window.__exhibitChartInfo.keys()].filter((el) => body.contains(el)) : [];
      if (diagrams.length + charts.length !== 1) return null;
      return diagrams.length ? { kind: "diagram", el: diagrams[0], box: diagrams[0].querySelector(".exhibit-diagram-box") }
                             : { kind: "chart", el: charts[0] };
    };
    // The room a picture has: the body's height less what the rest of it takes, with the body at its content's
    // own height while it is measured, as reveal.js's getRemainingHeight sets the parent's height to auto for
    // r-stretch. (body.scrollHeight never goes below the body's own height, so a picture shorter than its room
    // read its own height as its room and never grew: a chart squeezed beside text and then moved to a slide of
    // its own stayed squeezed, 2026-12-04.)
    const roomFor = (body, el) => {
      const room = body.clientHeight;
      const kept = ["flex", "height"].map((p) => [p, body.style.getPropertyValue(p), body.style.getPropertyPriority(p)]);
      body.style.setProperty("flex", "none");
      body.style.setProperty("height", "auto", "important");
      const rest = body.scrollHeight - el.getBoundingClientRect().height;
      for (const [p, value, priority] of kept) {
        if (value) body.style.setProperty(p, value, priority); else body.style.removeProperty(p);
      }
      return room - rest - 2;
    };
    const stretch = (s, force) => {
      const pic = picture(s.body);
      if (!pic) return false;
      if (pic.kind === "chart") {
        const h = roomFor(s.body, pic.el);
        if (h < 220 && !force) return false;
        pic.el.style.setProperty("height", Math.max(220, Math.floor(h)) + "px", "important");
        return true;
      }
      return layout.fit(pic.el, pic.box.clientWidth, roomFor(s.body, pic.box.querySelector("svg")), { grow: true, force });
    };
    // First, a diagram is drawn in the direction that suits its slide (a tall flowchart on a wide slide
    // goes left to right).
    if (layout) {
      await layout.ready();
      for (const s of slides) {
        const pic = picture(s.body);
        if (pic && pic.kind === "diagram") {
          await layout.orient(pic.el, pic.box.clientWidth, roomFor(s.body, pic.box.querySelector("svg")), { grow: true });
        }
      }
    }
    // Fit: shrink to fit down to MIN_FIT; past that, continue on another slide, breaking between
    // blocks and never right after a heading. A single block too tall even alone is scaled to fit.
    // Shrinking is a transform on a body laid out 1/k as large, as reveal.js scales its slides, not CSS
    // zoom: under zoom, charts and other canvases read the mouse at k times its real position (ECharts
    // hovered the wrong bar, 2026-11-17), while transforms are mapped back by the browser.
    const unshrink = (body) => {
      for (const p of ["transform", "transform-origin", "flex", "width", "height"]) body.style.removeProperty(p);
    };
    const shrink = (body, k) => {
      const w = body.clientWidth, h = body.clientHeight;  // the room, before shrinking
      body.style.flex = "none";
      body.style.width = (w / k) + "px";
      body.style.height = (h / k) + "px";
      body.style.transformOrigin = "0 0";
      body.style.transform = "scale(" + k + ")";
    };
    const fit = (s) => {
      const body = s.body;
      unshrink(body);
      const pic = picture(body);
      if (pic && !stretch(s, false)) {
        // The picture comes first, as on a hand-made slide (one visual per slide): when what follows it
        // costs it more than PICTURE_GIVE of the size it would have with only what comes before it (its
        // heading, a lead-in), what follows goes on to a "(continued)" slide. Then it takes the room it
        // has, readable or not (the page check warns about diagrams no view can show readably).
        const kids = [...body.children], at = kids.findIndex((k) => k.contains(pic.el));
        if (at >= 0 && at < kids.length - 1) {
          const inner = pic.kind === "diagram" ? pic.box.querySelector("svg") : pic.el;
          const picH = inner.getBoundingClientRect().height;
          const after = body.scrollHeight - (kids[at + 1].getBoundingClientRect().top - body.getBoundingClientRect().top);
          const here = roomFor(body, inner), without = here + after;
          const size = (h) => pic.kind === "diagram" ? layout.textAt(pic.el, pic.box.clientWidth, h, { grow: true }) : Math.min(h, 420);
          if (size(here) < size(without) * (1 - PICTURE_GIVE) && picH > 0) {
            moveOn(s, kids.slice(at + 1));
            return;
          }
        }
        // Likewise when the text before it squeezes it: it moves on, with its lead-in (a short paragraph
        // right before it), unless only headings come before it.
        if (at > 0 && pic.kind === "diagram") {
          let from = at;
          const lead = kids[at - 1];
          if (lead.tagName === "P" && lead.getBoundingClientRect().height < 80) from = at - 1;
          const before = kids.slice(0, from);
          if (before.some((k) => !isHeading(k))) {
            const inner = pic.box.querySelector("svg");
            const top = kids[from].getBoundingClientRect().top - body.getBoundingClientRect().top;
            const here = roomFor(body, inner), alone = here + top;
            if (layout.textAt(pic.el, pic.box.clientWidth, here, { grow: true })
                < layout.textAt(pic.el, pic.box.clientWidth, alone, { grow: true }) * (1 - PICTURE_GIVE)) {
              moveOn(s, kids.slice(from));
              return;
            }
          }
        }
        stretch(s, true);
      }
      const room = body.clientHeight, need = body.scrollHeight;
      if (need <= room + 1) return;
      if (need * MIN_FIT <= room) { shrink(body, Math.floor(room / need * 1000) / 1000); return; }
      const kids = [...body.children];
      const top = body.getBoundingClientRect().top;
      let cut = kids.findIndex((k, i) => i > 0 && k.getBoundingClientRect().bottom - top > room / MIN_FIT);
      if (cut === -1) cut = kids.length > 1 ? kids.length - 1 : 0;
      while (cut > 1 && isHeading(kids[cut - 1])) cut--;
      if (cut <= 0) {
        // One block too tall even alone: like reveal.js's r-stretch, its biggest picture (svg, canvas,
        // img, video) shrinks to the room left, keeping its shape; then the text shrinks if it must.
        // A kit chart redraws at any size, so it gets a shorter box instead (its text stays readable).
        // A slide's one kit picture fills what's left, even below readable text (the page check warns).
        const fitted = stretch(s, true);
        const charts = fitted || !window.__exhibitChartInfo ? [] : [...window.__exhibitChartInfo.keys()].filter((el) => kids[0].contains(el));
        const chart = charts.sort((a, b) => b.getBoundingClientRect().height - a.getBoundingClientRect().height)[0];
        const media = chart || fitted ? null : [kids[0], ...kids[0].querySelectorAll("svg, canvas, img, video")]
          .filter((m) => m.matches("svg, canvas, img, video") && !m.closest("svg svg"))
          .sort((a, b) => b.getBoundingClientRect().height - a.getBoundingClientRect().height)[0];
        if (chart) {
          const h = chart.getBoundingClientRect().height - (need - room) - 2;
          chart.style.setProperty("height", Math.max(220, h) + "px", "important");
        } else if (media) {
          const r = media.getBoundingClientRect(), h = r.height - (need - room) - 2;
          if (h >= r.height * 0.3) {
            media.style.setProperty("height", h + "px", "important");
            media.style.setProperty("width", Math.round(r.width * h / r.height) + "px", "important");
            media.style.setProperty("max-width", "100%", "important");
          }
        }
        const left = body.scrollHeight;
        if (left > room + 1) shrink(body, Math.max(0.25, Math.floor(room / left * 1000) / 1000));
        return;
      }
      moveOn(s, kids.slice(cut));
    };
    // Blocks that don't fit go on to a new "(continued)" slide after this one; both are fitted again.
    const moveOn = (s, blocks) => {
      const heading = s.title ? make("h2") : null;
      if (heading) heading.textContent = s.title.replace(/\s*\(continued\)$/, "") + " (continued)";
      const next = newSlide(s.kind === "title" ? "plain" : s.kind, heading);
      s.page.after(next.page);
      blocks.forEach((k) => next.body.append(k));
      fit(s);
      fit(next);
    };
    [...slides].forEach(fit);
    // Pages and kits redraw for their new width (charts, a page's own SVG sized from its box), which can
    // change heights: fit once more after that, then scale the slides up to the page.
    dispatchEvent(new Event("resize"));
    // Charts redraw for their new boxes now, not on the next frame: a printed PDF may not get one.
    const redrawCharts = () => {
      if (!window.echarts || !window.__exhibitChartInfo) return;
      for (const el of window.__exhibitChartInfo.keys()) { try { const c = window.echarts.getInstanceByDom(el); if (c) c.resize(); } catch (e) {} }
    };
    redrawCharts();
    return new Promise((resolve) => setTimeout(resolve, 250)).then(() => {
      [...slides].forEach(fit);
      redrawCharts();
      // Numbered here, not with a CSS counter: counters skip the slides the Slides view hides.
      deck.querySelectorAll(".exhibit-slide").forEach((s, n) => { s.dataset.n = n + 1; });
      deck.classList.add("scaled");
      if (window.__exhibitMoldView) {
        // The Slides view: fit the slides to the window (leaving room at the sides for the viewer's item
        // rail), show one at a time, and hand them to the deck navigation slide decks use (the viewer's
        // slide control, keys, swipes, the remembered slide).
        const fitWindow = () => document.documentElement.style.setProperty("--exhibit-scale",
          String(Math.max(0.2, Math.min((innerWidth - 120) / 960, (innerHeight - 40) / 540))));
        fitWindow();
        addEventListener("resize", fitWindow);
        document.documentElement.classList.add("exhibit-slides-view");
        window.__exhibitSlideSelector = ".exhibit-page";
        dispatchEvent(new Event("exhibit-slides-ready"));
      }
    });
  };
  const run = () => ready().then(mold).catch((err) => console.error("exhibit mold:", err));
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", run); else run();
})();