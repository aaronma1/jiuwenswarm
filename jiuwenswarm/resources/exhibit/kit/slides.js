(() => {
  const standalone = parent === window, thumbnail = __THUMB__;
  let slides = [], current = 0, nav = null;
  const style = document.createElement("style");
  style.textContent = ".edge,.controls{display:none!important}"
    // Speaker notes were removed; decks made before that may still have them, so they stay hidden.
    + "#notes-panel,.notes-panel,.slide .notes{display:none!important}"
    + ".exhibit-slide-nav{position:fixed;top:12px;right:12px;z-index:50;display:flex;align-items:center;gap:2px;"
    + "padding:3px;border:1px solid rgba(0,0,0,.12);border-radius:10px;background:rgba(255,255,255,.94);"
    + "color:#2a2a28;font:500 12px/1 system-ui,sans-serif;box-shadow:0 2px 10px rgba(0,0,0,.12)}"
    + ".exhibit-slide-nav button{width:28px;height:26px;border:0;border-radius:7px;background:transparent;"
    + "color:inherit;font:16px/1 system-ui,sans-serif;cursor:pointer}"
    + ".exhibit-slide-nav button:hover:not(:disabled){background:rgba(0,0,0,.07)}"
    + ".exhibit-slide-nav button:disabled{opacity:.35;cursor:default}"
    + ".exhibit-slide-nav span{min-width:46px;text-align:center;font-variant-numeric:tabular-nums}"
    + "@media (prefers-color-scheme: dark){.exhibit-slide-nav{background:rgba(32,32,30,.94);color:#ececec;"
    + "border-color:rgba(255,255,255,.14)}.exhibit-slide-nav button:hover:not(:disabled){background:rgba(255,255,255,.1)}}"
    + "@media print{.exhibit-slide-nav{display:none!important}}"
    // Locked geometry, whatever the deck's own CSS says: 16:9 slides on screen (except the phone
    // layout, which stacks them), and one 13.333 x 7.5 in page per slide on paper and in the PDF.
    + "@media screen and (min-width:641px),screen and (orientation:landscape){.slide{aspect-ratio:16/9!important}}"
    + "@page{size:13.333in 7.5in!important;margin:0!important}"
    + "@media print{.slide{width:13.333in!important;height:7.5in!important;aspect-ratio:auto!important;"
    + "break-after:page!important;break-inside:avoid!important}.slide:last-child{break-after:auto!important}}";
  (document.head || document.documentElement).appendChild(style);
  const report = () => {
    if (!slides.length) return;
    if (!standalone) parent.postMessage({ channel: "exhibit-pages", current, total: slides.length }, "*");
    if (nav) {
      nav.querySelector("span").textContent = (current + 1) + " / " + slides.length;
      nav.firstChild.disabled = current === 0;
      nav.lastChild.disabled = current === slides.length - 1;
    }
  };
  const go = (n, save) => {
    if (!slides.length) return;
    current = Math.max(0, Math.min(slides.length - 1, n));
    slides.forEach((s, k) => s.classList.toggle("active", k === current));
    report();
    const bridge = window.__exhibitMoldView ? null : window.exhibit;  // a freeform page's Slides view: the viewer remembers the slide
    if (save && !thumbnail && bridge) { try { bridge.set("slide", current).catch(() => {}); } catch (err) {} }
  };
  const NEXT = ["ArrowRight", "ArrowDown", "PageDown", " ", "Enter"];
  const PREV = ["ArrowLeft", "ArrowUp", "PageUp", "Backspace"];
  const key = (k) => {
    if (NEXT.includes(k)) go(current + 1, true);
    else if (PREV.includes(k)) go(current - 1, true);
    else if (k === "Home") go(0, true);
    else if (k === "End") go(slides.length - 1, true);
    else return false;
    return true;
  };
  addEventListener("keydown", (e) => {
    const t = e.target;
    if (!slides.length || e.altKey || e.ctrlKey || e.metaKey) return;
    if (t && t.closest && t.closest("input, textarea, select, [contenteditable]")) return;
    if ((e.key === " " || e.key === "Enter") && t && t.closest && t.closest("button, a")) return;
    if (key(e.key)) { e.preventDefault(); e.stopImmediatePropagation(); }
  }, true);
  let startX = null;
  addEventListener("pointerdown", (e) => { startX = e.pointerType === "mouse" ? null : e.clientX; }, true);
  addEventListener("pointerup", (e) => {
    if (startX === null) return;
    const dx = e.clientX - startX;
    startX = null;
    if (Math.abs(dx) > 50) { go(current + (dx < 0 ? 1 : -1), true); e.stopImmediatePropagation(); }
  }, true);
  addEventListener("message", (e) => {
    if (standalone || e.source !== parent) return;
    const m = e.data;
    if (!m || m.channel !== "exhibit-pages") return;
    if (m.op === "next") go(current + 1, true);
    else if (m.op === "prev") go(current - 1, true);
    else if (m.op === "goto" && Number.isInteger(m.page)) go(m.page, true);
    else if (m.op === "key") key(m.key);
    else if (m.op === "hello") report();
  });
  // A freeform page in the Slides view (the slides mold) builds its slides after load, as .exhibit-page,
  // and says when they're ready.
  addEventListener("exhibit-slides-ready", () => start());
  const start = () => {
    slides = [...document.querySelectorAll(window.__exhibitSlideSelector || ".slide")];
    if (!slides.length) return;
    const shown = slides.findIndex((s) => s.classList.contains("active"));
    go(shown >= 0 ? shown : 0, false);
    if (standalone && !thumbnail) {
      nav = document.createElement("div");
      nav.className = "exhibit-slide-nav";
      nav.innerHTML = '<button type="button" aria-label="Previous slide">&#8249;</button><span></span>'
        + '<button type="button" aria-label="Next slide">&#8250;</button>';
      nav.firstChild.addEventListener("click", () => go(current - 1, true));
      nav.lastChild.addEventListener("click", () => go(current + 1, true));
      document.body.appendChild(nav);
      report();
    }
    const bridge = window.__exhibitMoldView ? null : window.exhibit;  // a freeform page's Slides view: the viewer remembers the slide
    if (!thumbnail && bridge) {
      Promise.resolve().then(() => bridge.get("slide"))
        .then((saved) => { if (Number.isInteger(saved)) go(saved, false); }).catch(() => {});
    }
  };
  if (document.readyState === "loading") addEventListener("DOMContentLoaded", start); else start();
})();