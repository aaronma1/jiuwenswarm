(() => {
  if (parent === window) return;
  let timer = 0;
  addEventListener("scroll", () => {
    clearTimeout(timer);
    timer = setTimeout(() => parent.postMessage({ channel: "exhibit-scroll", y: scrollY }, "*"), 150);
  }, { passive: true });
  addEventListener("message", (event) => {
    if (event.source !== parent) return;
    const m = event.data;
    if (!m || m.channel !== "exhibit-scroll-to" || typeof m.y !== "number") return;
    scrollTo({ top: m.y, behavior: "instant" });
    parent.postMessage({ channel: "exhibit-scrolled", y: scrollY }, "*");
  });
})();