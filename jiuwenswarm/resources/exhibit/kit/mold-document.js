(() => {
  // Before the document preset's paginator starts (it lays out the page's .sheet at DOMContentLoaded),
  // the freeform page's content goes into one .sheet, and its blocks (the same blocks the slides mold
  // uses) are marked to stay whole, like the preset's callouts and figures. The paginator keeps headings
  // with what follows (break-after: avoid) and lets a block taller than a page run on.
  const wrap = () => {
    if (document.querySelector(".exhibit-mold-sheet")) return;
    const sheet = document.createElement("div");
    sheet.className = "sheet exhibit-mold-sheet";
    for (const node of [...document.body.childNodes]) {
      if (node.nodeType === 1 && /^(SCRIPT|STYLE|TEMPLATE|NOSCRIPT)$/.test(node.tagName)) continue;
      sheet.append(node);
    }
    document.body.append(sheet);
    // The page's own outer wrappers (an element holding all of the content, like the skill's centred
    // column or a card around the whole page) give way to the page's margins, as the body's own width
    // and padding do: every exhibit gets the same 1 in margins. Their background becomes the page's.
    const wrappers = [];
    const shown = (el) => [...el.children].filter((k) => !/^(SCRIPT|STYLE|TEMPLATE|NOSCRIPT|LINK|META)$/.test(k.tagName)
      && getComputedStyle(k).display !== "none" && !["absolute", "fixed"].includes(getComputedStyle(k).position));
    for (let el = sheet, kids = shown(el); kids.length === 1 && wrappers.length < 4; kids = shown(el)) {
      el = kids[0];
      const s = getComputedStyle(el);
      if (/^H[1-6]$/.test(el.tagName) || s.display !== "block" || !el.children.length
          || el.matches(".exhibit-diagram-wrap") || /(^|\s)ex-/.test(el.className)) break;
      wrappers.push([el, getComputedStyle(el).backgroundColor]);
    }
    const unset = "padding:0!important;margin:0!important;max-width:none!important;width:auto!important;"
      + "border:0!important;border-radius:0!important;box-shadow:none!important;background:transparent!important;";
    wrappers.forEach(([el]) => { el.style.cssText += ";" + unset; });
    // The first line of text starts at the top margin.
    for (let el = shown(sheet)[0], d = 0; el && d < 6; el = shown(el)[0], d++) el.style.setProperty("margin-top", "0", "important");
    const bg = [...wrappers.map((w) => w[1]).reverse(), getComputedStyle(document.body).backgroundColor, getComputedStyle(document.documentElement).backgroundColor]
      .find((c) => c && c !== "transparent" && !/rgba\([^)]*,\s*0\)$/.test(c));
    if (bg) document.documentElement.style.setProperty("--exhibit-sheet-bg", bg);
    const info = window.__exhibitChartInfo;
    if (info) for (const el of info.keys()) el.classList.add("exhibit-mold-keep");
    if (window.__exhibitMoldBlocks) for (const b of window.__exhibitMoldBlocks()) {
      if (!/^H[1-6]$/.test(b.tagName)) b.classList.add("exhibit-mold-keep");
    }
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", wrap); else wrap();
  // Each diagram is drawn for the page: in the direction that suits the text column and a page's height
  // (a long left-to-right chain goes top to bottom), then whole on the page, no wider than the column and
  // no taller than a page, never larger than its natural size. The pages are laid out again as it changes.
  const layDiagrams = async () => {
    const layout = window.__exhibitDiagramLayout;
    if (!layout) return;
    await layout.ready();
    for (const w of document.querySelectorAll(".exhibit-mold-sheet .exhibit-diagram-wrap")) {
      // Layout sizes (offsetHeight), not on-screen ones: the pages are scaled to the window.
      const box = w.querySelector(".exhibit-diagram-box");
      const room = () => (window.__exhibitPageRoom || 900) - (w.offsetHeight - box.offsetHeight) - 8;
      if (!box || !box.querySelector("svg")) continue;
      await layout.orient(w, box.clientWidth, room());
      layout.fit(w, box.clientWidth, room(), { force: true });
    }
  };
  addEventListener("load", () => { layDiagrams().catch((err) => console.error("exhibit mold:", err)); });
})();