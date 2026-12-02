(() => {
  // Stat tiles: {"label", "chart", "value", "series"?, "show"?, "prefix"?, "suffix"?, "decimals"?, "note"?},
  // worked out from a chart's current data, so they follow the user's edits (onChange runs at load,
  // after every edit and after Reset).
  const css = ".exhibit-stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:14px;margin:0 0 20px}"
    + ".exhibit-stat{background:var(--card,transparent);border:1px solid var(--line,rgba(128,128,128,.3));border-radius:12px;padding:14px 16px;min-width:0}"
    + ".exhibit-stat .k{font-size:12px;letter-spacing:.04em;text-transform:uppercase;color:var(--muted,inherit);opacity:.95}"
    + ".exhibit-stat .v{font-size:24px;font-weight:700;line-height:1.25;margin-top:4px;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}"
    + ".exhibit-stat .n{font-size:12.5px;color:var(--muted,inherit);margin-top:2px}"
    + "@media print{.exhibit-stat{break-inside:avoid}}";
  const rowsOf = (data, series) => {  // [{label, value}] from a chart's plain data
    if (!data || typeof data !== "object") return null;
    if (Array.isArray(data.x) && data.series && typeof data.series === "object") {
      const names = series ? [series] : Object.keys(data.series);
      if (series && !Array.isArray(data.series[series])) return [];
      return data.x.map((label, i) => {
        const values = names.map((n) => (data.series[n] || [])[i]).filter((v) => typeof v === "number" && isFinite(v));
        return { label, value: values.length ? values.reduce((a, b) => a + b, 0) : null };
      });
    }
    const entries = Object.entries(data);
    if (entries.every(([, v]) => v === null || typeof v === "number")) return entries.map(([label, value]) => ({ label, value }));
    return null;  // scatter: no stats
  };
  const compute = (stat, data) => {
    const rows = (rowsOf(data, stat.series) || []).filter((r) => typeof r.value === "number" && isFinite(r.value));
    if (!rows.length) return null;
    const values = rows.map((r) => r.value), sum = values.reduce((a, b) => a + b, 0);
    const first = rows[0], last = rows[rows.length - 1];
    switch (stat.value) {
      case "sum": return { value: sum };
      case "average": return { value: sum / values.length };
      case "count": return { value: values.length, plain: true };
      case "max": { const r = rows.reduce((a, b) => (b.value > a.value ? b : a)); return { value: r.value, label: r.label }; }
      case "min": { const r = rows.reduce((a, b) => (b.value < a.value ? b : a)); return { value: r.value, label: r.label }; }
      case "first": return { value: first.value, label: first.label };
      case "last": return { value: last.value, label: last.label };
      case "change": return { value: last.value - first.value, signed: true };
      case "growth": return first.value ? { value: (last.value - first.value) / Math.abs(first.value) * 100, signed: true, percent: true } : null;
      default: return null;
    }
  };
  const format = (stat, spec, r) => {
    if (!r) return "\u2013";
    const decimals = stat.decimals !== undefined ? stat.decimals
      : r.percent ? 1 : spec.decimals !== undefined ? spec.decimals : Number.isInteger(r.value) ? 0 : (stat.value === "average" ? 1 : 2);
    let text = Math.abs(r.value).toLocaleString(undefined, { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
    if (r.percent) text += "%";
    else if (!r.plain) text = (stat.prefix !== undefined ? stat.prefix : spec.prefix || "") + text + (stat.suffix !== undefined ? stat.suffix : spec.suffix || "");
    const sign = r.value < 0 ? "\u2212" : r.signed && r.value > 0 ? "+" : "";
    text = sign + text;
    if (stat.show === "label" && r.label !== undefined) return String(r.label);
    if (stat.show === "both" && r.label !== undefined) return r.label + " (" + text + ")";
    return text;
  };
  const draw = () => {
    const block = document.getElementById("exhibit-charts");
    const box = document.getElementById("charts") || document.querySelector("main") || document.body;
    if (!block) return;
    let config;
    try { config = JSON.parse(block.textContent); } catch (err) {
      box.insertAdjacentHTML("beforeend", '<p class="charts-error">The charts can\u2019t be drawn: their data isn\u2019t valid JSON.</p>');
      return;
    }
    const specs = (Array.isArray(config.charts) ? config.charts : []).filter((c) => c && typeof c === "object")
      .map((c, i) => ({ ...c, id: String(c.id || "chart-" + (i + 1)) }));
    const byId = Object.fromEntries(specs.map((c) => [c.id, c]));
    const stats = (Array.isArray(config.stats) ? config.stats : []).filter((t) => t && typeof t === "object" && byId[t.chart]);
    const latest = {}, tiles = [];
    if (stats.length) {
      const style = document.createElement("style");
      style.textContent = css;
      document.head.appendChild(style);
      const row = document.createElement("div");
      row.className = "exhibit-stats";
      stats.forEach((stat) => {
        const tile = document.createElement("div");
        tile.className = "exhibit-stat";
        const k = document.createElement("div"); k.className = "k"; k.textContent = String(stat.label || "");
        const v = document.createElement("div"); v.className = "v"; v.textContent = "\u2013";
        tile.append(k, v);
        if (stat.note) { const n = document.createElement("div"); n.className = "n"; n.textContent = String(stat.note); tile.appendChild(n); }
        row.appendChild(tile);
        tiles.push({ stat, v });
      });
      box.parentNode.insertBefore(row, box);
    }
    const refresh = (id) => tiles.forEach(({ stat, v }) => {
      if (stat.chart === id) v.textContent = format(stat, byId[id], compute(stat, latest[id]));
    });
    specs.forEach((spec) => {
      const { caption, width, ...chart } = spec;
      const card = document.createElement("figure");
      card.className = "chart-card" + (width === "half" ? " half" : "");
      const el = document.createElement("div");
      el.id = spec.id;
      card.appendChild(el);
      if (caption) { const text = document.createElement("figcaption"); text.textContent = caption; card.appendChild(text); }
      box.appendChild(card);
      exhibit.chart(el, { ...chart, onChange: (data) => { latest[spec.id] = data; refresh(spec.id); } });
    });
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", draw); else draw();
})();