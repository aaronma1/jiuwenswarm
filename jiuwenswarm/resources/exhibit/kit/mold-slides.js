(() => {
  const MIN_SHRINK = 0.25;  // a slide that holds too much is shrunk this far at most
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
    // The slides the page wrote: each <section class="ex-slide"> (not one inside another) is a slide, in order. A
    // heading that starts it is the slide's title: an <h1> makes a title slide, a heading with nothing after it a
    // section slide. The section itself becomes the slide's body, so the edit layer still finds it (Add slide goes
    // after it, Delete slide removes it). What the page has outside its slides isn't shown.
    const written = [...document.querySelectorAll("section.ex-slide")].filter((s) => !s.parentElement.closest("section.ex-slide"));
    if (!written.length) return;
    // Each block keeps (at most) the width it had on the page, so nothing reflows into a shape the page
    // wasn't made for (a drawing sized from its box outgrowing a fixed-height frame).
    for (const s of written) {
      for (const b of s.children) {
        const w = b.getBoundingClientRect().width;
        if (w > 0 && !isHeading(b)) b.style.setProperty("max-width", Math.ceil(w) + "px");
      }
    }
    const deck = make("div", "exhibit-deck");
    const slides = [];
    for (const body of written) {
      const first = body.firstElementChild;
      const heading = first && isHeading(first) ? first : null;
      const empty = [...body.children].every((c) => c === heading);
      const kind = heading && level(heading) === 1 ? "title" : heading && empty ? "section" : "plain";
      const page = make("div", "exhibit-page"), slide = make("section", "exhibit-slide " + kind);
      body.classList.add("exhibit-slide-body");
      if (heading) { heading.classList.add("exhibit-slide-title"); slide.append(heading); }
      slide.append(body); page.append(slide); deck.append(page);
      slides.push({ page, slide, body, kind, title: heading ? heading.textContent.trim() : "" });
    }
    document.body.append(deck);
    document.documentElement.classList.add("exhibit-molded");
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
    // A chart or diagram given a height by hand (the viewer's edit layer) keeps it: it is no slide picture
    // to stretch. A chart's height the chart kit chose itself doesn't count.
    const auto = window.__exhibitAutoHeight;
    const sized = (el) => el.classList.contains("exhibit-diagram-wrap") ? el.hasAttribute("data-sized")
      : !!el.style.height && !(auto && auto.has(el));
    const handSized = new Set([...document.querySelectorAll(".exhibit-diagram-wrap"),
      ...(window.__exhibitChartInfo ? window.__exhibitChartInfo.keys() : [])].filter(sized));
    const picture = (body) => {
      const diagrams = layout ? [...body.querySelectorAll(".exhibit-diagram-wrap")].filter((w) => w.querySelector(".exhibit-diagram-box svg") && !handSized.has(w)) : [];
      const charts = window.__exhibitChartInfo ? [...window.__exhibitChartInfo.keys()].filter((el) => body.contains(el) && !handSized.has(el)) : [];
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
    // Fit: a slide that holds too much is shrunk until it fits; it never carries on to another slide (the
    // slides are the page's: splitting one is the agent's job, and the outline reports shrunk_to). A slide's one
    // kit picture takes the room the rest leaves first.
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
      if (picture(body) && !stretch(s, false)) stretch(s, true);
      const room = body.clientHeight, need = body.scrollHeight;
      if (need <= room + 1) return;
      shrink(body, Math.max(MIN_SHRINK, Math.floor(room / need * 1000) / 1000));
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
  // Laid out without hand offsets (see mold-blocks.js): one moved off its slide would otherwise count as
  // overflow and shrink the slide.
  const unmoved = (on) => document.documentElement.classList.toggle("exhibit-unmoved", on);
  const run = () => ready().then(() => { unmoved(true); return mold(); })
    .catch((err) => console.error("exhibit mold:", err)).finally(() => unmoved(false));
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", run); else run();
})();