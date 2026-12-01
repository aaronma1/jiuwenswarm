(() => {
  if (parent === window) return;
  const WIDTH = 240;  // px wide, each thumbnail
  let busy = false, again = false;
  const make = async () => {
    if (busy) { again = true; return; }
    busy = true;
    try {
      const lib = await window.__exhibitLoad("html-to-image", () => window.htmlToImage);
      const skipRail = (n) => !(n.hasAttribute && n.hasAttribute("data-exhibit-rail"));
      const deck = document.querySelector(".exhibit-deck.scaled");
      if (deck) {
        const urls = [];
        for (const page of deck.querySelectorAll(".exhibit-page")) {
          const ratio = WIDTH / page.offsetWidth;
          urls.push(await lib.toPng(page, { pixelRatio: ratio, skipFonts: true, filter: skipRail,
            style: { position: "static", left: "0", top: "0", boxShadow: "none" } }));
        }
        parent.postMessage({ channel: "exhibit-thumbs", urls }, "*");
      } else {
        // The page strip at its own size (the paginator scales it to the window with a transform).
        const sheet = document.querySelector(".exhibit-page-stage > .sheet");
        if (!sheet) return;
        const ratio = WIDTH / 816;
        const url = await lib.toPng(sheet, { pixelRatio: ratio, skipFonts: true, filter: skipRail,
          width: 816, height: sheet.offsetHeight, style: { transform: "none", position: "static" } });
        parent.postMessage({ channel: "exhibit-thumbs", url, width: WIDTH, step: 1056 * ratio,
          pages: document.querySelectorAll(".exhibit-page-card").length }, "*");
      }
    } catch (err) {
      console.warn("exhibit thumbnails:", err);
    } finally {
      busy = false;
      if (again) { again = false; setTimeout(make, 300); }
    }
  };
  addEventListener("message", (event) => {
    if (event.source === parent && event.data && event.data.channel === "exhibit-thumbs-request") make();
  });
})();