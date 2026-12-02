(() => {
  const wanted = __ITEM__;
  const started = Date.now();
  const isolate = () => {
    const it = (window.__exhibitItems ? window.__exhibitItems() : []).find((x) => x.id === wanted);
    // A diagram is isolated once drawn: Mermaid measures its text in a box it adds to the page, which
    // the rule below would hide.
    const waiting = !it || (it.kind === "diagram" && !it.el.dataset.state);
    if (waiting) { if (Date.now() - started < 8000) setTimeout(isolate, 50); return; }
    // Marked, then hidden by a style rule, so parts the page or a kit adds later stay hidden too.
    const before = it.el.getBoundingClientRect().height;
    it.el.setAttribute("data-exhibit-item", "");
    for (let up = it.el.parentElement; up && up !== document.documentElement; up = up.parentElement) up.setAttribute("data-exhibit-path", "");
    const style = document.createElement("style");
    style.textContent = "[data-exhibit-path]>:not([data-exhibit-path]):not([data-exhibit-item]){display:none!important}"
      + "[data-exhibit-path]:not(body){display:block!important}";
    document.head.appendChild(style);
    // An item sized by its neighbours (a chart stretched to its row in a grid) keeps its size alone.
    if (before >= 40 && it.el.getBoundingClientRect().height < 40) it.el.style.minHeight = before + "px";
    document.documentElement.classList.add("exhibit-item-only");
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", isolate); else isolate();
})();