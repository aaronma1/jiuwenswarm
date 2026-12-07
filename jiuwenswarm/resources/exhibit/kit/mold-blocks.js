(() => {
  // Hand offsets (the viewer's edit layer stores a drag as an inline `translate`) don't count while the
  // views measure and lay out the page: a paragraph dragged far down-right overlapped the next heading's
  // row, so its container looked side by side and every slide collapsed into one (2026-12-04).
  const unmovedStyle = document.createElement("style");
  unmovedStyle.setAttribute("data-exhibit-kit", "");
  unmovedStyle.textContent = "html.exhibit-unmoved [style*=translate]{translate:none!important}";
  (document.head || document.documentElement).appendChild(unmovedStyle);
  window.__exhibitUnmoved = (fn) => {
    const root = document.documentElement, had = root.classList.contains("exhibit-unmoved");
    root.classList.add("exhibit-unmoved");
    try { return fn(); } finally { if (!had) root.classList.remove("exhibit-unmoved"); }
  };
  const isHeading = (el) => /^H[1-6]$/.test(el.tagName);
  const skip = (el) => /^(SCRIPT|STYLE|LINK|META|TEMPLATE|NOSCRIPT|NAV)$/.test(el.tagName) || el.hidden
    || getComputedStyle(el).display === "none" || ["fixed", "sticky"].includes(getComputedStyle(el).position);
  const sideBySide = (el) => {
    const kids = [...el.children].filter((k) => !skip(k));
    for (let i = 1; i < kids.length; i++) {
      const a = kids[i - 1].getBoundingClientRect(), b = kids[i].getBoundingClientRect();
      if (a.height && b.height && b.top < a.bottom - 2 && Math.abs(b.left - a.left) > 2) return true;
    }
    return false;
  };
  window.__exhibitMoldBlocks = () => window.__exhibitUnmoved(() => {
    const blocks = [];
    const walk = (parent) => {
      for (const el of [...parent.children]) {
        if (skip(el)) continue;
        if (isHeading(el) || el.tagName === "HR") blocks.push(el);
        else if (el.querySelector("h1,h2,h3,h4,h5,h6") && !sideBySide(el) && !/(^|\s)ex-/.test(el.className)) walk(el);
        else blocks.push(el);
      }
    };
    walk(document.body);
    return blocks;
  });
})();