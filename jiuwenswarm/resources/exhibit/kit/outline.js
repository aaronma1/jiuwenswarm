(() => {
  const clean = (t) => String(t || "").replace(/\s+/g, " ").trim();
  const short = (t, n) => { t = clean(t); return t.length > n ? t.slice(0, n - 1).replace(/\s+\S*$/, "") + " …" : t; };
  const words = (t) => (clean(t).match(/\S+/g) || []).length;
  const SKIP = "script, style, template, noscript, [data-exhibit-kit], [data-exhibit-rail], .exhibit-slide-nav, "
    + ".exhibit-page-extra, pre.exhibit-diagram, .exhibit-diagram-steps, .exhibit-diagram-tools, .exhibit-diagram-print";
  // Charts and diagrams by the names the item rail gives them; tables and images by their caption or alt text.
  const things = () => {
    const out = (window.__exhibitItems ? window.__exhibitItems() : []).map((it) => ({ el: it.el, label: it.kind + ": " + it.name }));
    const inItem = (el) => out.some((o) => o.el.contains(el));
    document.querySelectorAll("table").forEach((t) => {
      if (t.closest(SKIP) || inItem(t)) return;
      const cap = t.querySelector("caption"), head = [...t.querySelectorAll("th")].slice(0, 3).map((x) => clean(x.textContent)).filter(Boolean);
      out.push({ el: t, label: "table: " + (cap ? short(cap.textContent, 50) : (head.join(", ") || "") ) + " (" + t.querySelectorAll("tr").length + " rows)" });
    });
    document.querySelectorAll("img, figure").forEach((el) => {
      // A figure holding a chart, diagram or drawing is already listed by that item's name.
      if (el.closest(SKIP) || inItem(el) || (el.tagName === "IMG" && el.closest("figure")) || out.some((o) => el.contains(o.el))) return;
      const cap = el.tagName === "FIGURE" ? el.querySelector("figcaption") : null;
      const img = el.tagName === "IMG" ? el : el.querySelector("img, svg, canvas");
      if (!img) return;
      out.push({ el, label: "image: " + short((cap && cap.textContent) || img.getAttribute("alt") || img.getAttribute("aria-label") || "", 50) });
    });
    return out;
  };
  // The text of a part of the page, without its title, kits' controls and the inside of charts and diagrams.
  // Text nodes are joined with a space between elements, so a stat's number and label stay two words.
  const textOf = (root, without) => {
    const out = [], walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const el = n.parentElement;
      if (!el || el.closest(SKIP + ", svg, canvas") || without.some((w) => w.contains(el))) continue;
      out.push(n.textContent);
    }
    return clean(out.join(" ").replace(/ +([.,;:!?)])/g, "$1"));
  };
  const slides = () => {
    const pages = [...document.querySelectorAll(".exhibit-deck .exhibit-page")];
    const list = pages.length ? pages.map((p) => p.querySelector(".exhibit-slide") || p) : [...document.querySelectorAll("section.slide")];
    if (!list.length) return null;
    const all = things();
    return list.map((s, i) => {
      const title = s.querySelector(".exhibit-slide-title") || s.querySelector("h1, h2, h3");
      const has = all.filter((t) => s.contains(t.el)).map((t) => t.label);
      const text = textOf(s, [title, ...all.map((t) => t.el)].filter(Boolean));
      const entry = { slide: i + 1, title: title ? short(title.textContent, 90) : "" };
      const kind = ["title", "section"].find((k) => s.classList.contains(k));
      if (kind) entry.kind = kind;
      if (has.length) entry.has = has;
      if (text) { entry.text = short(text, 110); entry.words = words(text); }
      // A crowded slide is shrunk to fit (_MOLD_SLIDES_SCRIPT's shrink): the agent sees how far.
      const body = s.querySelector(".exhibit-slide-body"), k = body && (body.style.transform.match(/scale\(([\d.]+)\)/) || [])[1];
      if (k && Number(k) < 0.95) entry.shrunk_to = Math.round(Number(k) * 100) + "%";
      return entry;
    });
  };
  const pages = () => {
    const sheet = document.querySelector(".exhibit-page-stage > .sheet");
    const total = document.querySelectorAll(".exhibit-page-card").length;
    if (!sheet || !total) return null;
    // Each block's page as a quote from it would name it (_QUOTE_SCRIPT's __exhibitWhere).
    const pageOf = (el) => { const at = window.__exhibitWhere(el); return Math.max(0, Math.min(total - 1, ((at && at.n) || 1) - 1)); };
    const out = Array.from({ length: total }, (_, i) => ({ page: i + 1, headings: [], has: [], text: "", words: 0, first: null }));
    const all = things();
    all.forEach((t) => { if (sheet.contains(t.el)) out[pageOf(t.el)].has.push(t.label); });
    const items = all.map((t) => t.el);
    // Text: headings, and the innermost blocks of text (a paragraph split across pages is two blocks).
    const blocks = [...sheet.querySelectorAll("h1, h2, h3, h4, h5, h6, p, li, blockquote, pre, dt, dd, td, th, figcaption, .ex-callout, .ex-panel")]
      .filter((el) => !el.closest(SKIP) && !items.some((x) => x.contains(el))
        && (/^H[1-6]$/.test(el.tagName) || !el.querySelector("p, li, blockquote, pre, dt, dd, td, th")));
    let section = "";
    blocks.forEach((el) => {
      const r = el.getBoundingClientRect();
      if (!r.height) return;
      const p = out[pageOf(el)], t = textOf(el, items);
      if (!t) return;
      if (/^H[1-6]$/.test(el.tagName)) {
        if (Number(el.tagName[1]) <= 3) p.headings.push(short(t, 90));
        if (!p.first) p.first = "heading";
        section = short(t, 90);
        return;
      }
      if (!p.first) { p.first = "text"; if (section) p.continues = section; }
      if (p.text.length < 120) p.text = clean(p.text + " " + t);
      p.words += words(t);
    });
    return out.map((p) => {
      const entry = { page: p.page };
      if (p.continues) entry.continues = p.continues;
      if (p.headings.length) entry.headings = p.headings;
      if (p.has.length) entry.has = p.has;
      if (p.text) entry.text = short(p.text, 110);
      if (p.words) entry.words = p.words;
      return entry;
    });
  };
  const ready = () => {
    if ([...document.querySelectorAll(".exhibit-diagram-wrap")].some((w) => !w.dataset.state)) return false;
    return document.querySelector(".exhibit-deck.scaled, section.slide, .exhibit-page-card") !== null;
  };
  const write = () => {
    if (!ready()) return;
    let result;
    try { result = { slides: slides(), pages: pages() }; } catch (err) { result = { error: String(err && err.message || err) }; }
    let el = document.getElementById("exhibit-outline");
    if (!el) {
      el = document.createElement("script");
      el.id = "exhibit-outline";
      el.type = "application/json";
      document.documentElement.appendChild(el);
    }
    el.textContent = JSON.stringify(result).replace(/</g, "\\u003c");
  };
  // The views lay out after the page loads, and again when diagrams and fonts are in: the last write wins.
  addEventListener("load", () => { [1500, 3000, 4500, 6500].forEach((t) => setTimeout(write, t)); });
})();