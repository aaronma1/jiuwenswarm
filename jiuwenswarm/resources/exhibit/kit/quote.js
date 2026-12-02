(() => {
  // Where something is in the Slides or Document view (page awareness, 0.4.2): {kind: "slide" | "page", n}, or
  // null in the Page view. Quotes and the item rail's references carry it, so "this, on slide 4" reaches the
  // agent with its place; show and read's slides and pages (_OUTLINE_SCRIPT, outside a viewer) say what is there.
  window.__exhibitWhere = (el, top) => {
    if (el && el.nodeType !== 1) el = el.parentElement;
    if (!el || !el.closest) return null;
    const index = (sel, found) => [...document.querySelectorAll(sel)].indexOf(found) + 1;
    const deckPage = el.closest(".exhibit-deck .exhibit-page");
    if (deckPage) return { kind: "slide", n: index(".exhibit-deck .exhibit-page", deckPage) };
    const slide = el.closest("section.slide");
    if (slide) return { kind: "slide", n: index("section.slide", slide) };
    const sheet = el.closest(".exhibit-page-stage > .sheet");
    if (!sheet || !document.querySelector(".exhibit-page-card")) return null;
    const box = sheet.getBoundingClientRect(), scale = box.width / sheet.offsetWidth || 1;
    const y = typeof top === "number" ? top : el.getBoundingClientRect().top;
    return { kind: "page", n: Math.max(0, Math.floor((y - box.top) / scale / 1056)) + 1 };
  };
  if (parent === window) return;
  let shown = false, timer = 0;
  function report() {
    const sel = getSelection();
    const text = sel && sel.rangeCount && !sel.isCollapsed ? sel.toString() : "";
    if (!text.trim()) {
      if (shown) parent.postMessage({ channel: "exhibit-quote", text: "" }, "*");
      shown = false;
      return;
    }
    const range = sel.getRangeAt(0);
    const all = range.getBoundingClientRect();
    const rects = range.getClientRects();
    const end = rects.length ? rects[rects.length - 1] : all;
    shown = true;
    const first = rects.length ? rects[0] : all;
    parent.postMessage({ channel: "exhibit-quote", text, top: all.top, x: end.right, y: end.bottom,
      where: window.__exhibitWhere(range.startContainer, first.top) }, "*");
  }
  document.addEventListener("selectionchange", () => { clearTimeout(timer); timer = setTimeout(report, 200); });
  addEventListener("scroll", () => { if (shown) report(); }, { capture: true, passive: true });
})();