(() => {
  const load = () => window.__exhibitLoad("html-to-image", () => window.htmlToImage)
    .catch(() => { throw new Error("the image maker couldn't be downloaded"); });
  const background = () => {
    for (const el of [document.body, document.documentElement]) {
      const c = el && getComputedStyle(el).backgroundColor;
      if (c && c !== "transparent" && !/rgba\([^)]*,\s*0\)$/.test(c)) return c;
    }
    return matchMedia("(prefers-color-scheme: dark)").matches ? "#18181b" : "#ffffff";
  };
  addEventListener("message", (event) => {
    if (event.source !== parent) return;
    const m = event.data;
    if (!m || m.channel !== "exhibit-snapshot") return;
    const answer = (extra) => parent.postMessage({ channel: "exhibit-snapshot", reqId: m.reqId, ...extra }, "*");
    // One chart or diagram (the viewer's item rail), or the whole page.
    if (m.item) {
      const found = (window.__exhibitItems ? window.__exhibitItems() : []).find((it) => it.id === m.item);
      if (!found) return answer({ error: "that chart or diagram isn't on the page any more" });
      const el = found.el;
      const skip = (node) => !(node.classList && (node.classList.contains("exhibit-diagram-tools") || node.classList.contains("exhibit-diagram-detail")));
      return load().then((lib) => lib.toPng(el, { pixelRatio: 2, backgroundColor: background(), skipFonts: true, filter: skip,
        style: { outline: "none", margin: "0" } }))
        .then((url) => answer({ url }), (err) => answer({ error: String((err && err.message) || err) }));
    }
    const root = document.documentElement;
    load().then((lib) => lib.toPng(root, {
      pixelRatio: 2, backgroundColor: background(), skipFonts: true,
      width: root.scrollWidth, height: Math.max(root.scrollHeight, document.body ? document.body.scrollHeight : 0),
    })).then((url) => answer({ url }), (err) => answer({ error: String((err && err.message) || err) }));
  });
})();