(() => {
  const host = window.exhibit || (window.exhibit = {});
  const charts = new Set();
  const live = new WeakMap();  // element -> its latest call, so calling exhibit.chart again on it replaces the chart
  const numbers = new WeakMap();  // element -> its number, so an element without an id keeps its saved-data key
  const loadEcharts = () => window.__exhibitLoad("echarts", () => window.echarts)
    .catch(() => { throw new Error("ECharts couldn't be downloaded"); });
  const esc = (v) => String(v).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const PALETTE = __PALETTE__;
  const rgb = (color) => {  // any CSS colour -> [r, g, b], via the browser
    const probe = document.createElement("i");
    probe.style.color = color;
    document.body.appendChild(probe);
    const m = getComputedStyle(probe).color.match(/[\d.]+/g) || [0, 0, 0];
    probe.remove();
    return m.slice(0, 3).map(Number);
  };
  const near = (a, b) => { const x = rgb(a), y = rgb(b); return Math.hypot(x[0] - y[0], x[1] - y[1], x[2] - y[2]) < 90; };
  const backdrop = (el) => {  // the colour actually behind the chart (a card, a slide, the page)
    for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
      const c = getComputedStyle(node).backgroundColor;
      if (c && !/transparent|rgba\([^)]*,\s*0\)/.test(c)) return c;
    }
    return "#fff";
  };
  const theme = (el) => {
    const css = getComputedStyle(document.documentElement), body = getComputedStyle(document.body);
    const v = (name) => css.getPropertyValue(name).trim();
    const fg = v("--fg") || body.color || "#1d1d1b";
    const accent = v("--accent");
    const bg = backdrop(el);
    return {
      fg, muted: v("--muted") || fg, line: v("--line") || "rgba(128,128,128,.25)",
      card: v("--card") || v("--paper") || bg, bg, font: body.fontFamily.replace(/"/g, "'"),  // single quotes: the font ends up in SVG attributes (PNG export)
      // the page's accent first, then the kit's colours minus any that look like it
      palette: accent ? [accent, ...PALETTE.filter((c) => !near(c, accent))] : PALETTE,
    };
  };
  const number = (value, spec, compact) => {
    if (value === null || value === undefined || value === "" || isNaN(value)) return value === null ? "–" : String(value);
    const n = Number(value), d = spec.decimals;
    let text;
    if (compact && Math.abs(n) >= 1e9) text = (n / 1e9).toLocaleString(undefined, { maximumFractionDigits: 1 }) + "B";
    else if (compact && Math.abs(n) >= 1e6) text = (n / 1e6).toLocaleString(undefined, { maximumFractionDigits: 1 }) + "M";
    else if (compact && Math.abs(n) >= 1e4) text = (n / 1e3).toLocaleString(undefined, { maximumFractionDigits: 1 }) + "k";
    else text = n.toLocaleString(undefined, d === undefined ? { maximumFractionDigits: 2 } : { minimumFractionDigits: d, maximumFractionDigits: d });
    return (spec.prefix || "") + text + (spec.suffix || "");
  };
  const seriesOf = (spec) => {
    const raw = spec.series !== undefined ? spec.series : spec.data;
    if (Array.isArray(raw) && raw.length && (typeof raw[0] === "number" || Array.isArray(raw[0]) && spec.type !== "scatter"))
      return [{ name: spec.name || spec.title || "Value", data: raw }];
    if (Array.isArray(raw)) return raw.map((s, i) => ({ name: s.name !== undefined ? String(s.name) : "Series " + (i + 1), data: s.data || s.values || [] }));
    if (raw && typeof raw === "object") return Object.entries(raw).map(([name, data]) => ({ name, data }));
    return [];
  };
  const sliceData = (spec) => {  // pie / donut: [{name, value}]
    const raw = spec.data !== undefined ? spec.data : spec.series;
    if (raw && !Array.isArray(raw) && typeof raw === "object") {
      const entries = Object.entries(raw);
      if (entries.every(([, v]) => typeof v === "number")) return entries.map(([name, value]) => ({ name, value }));
      if (entries.length === 1 && Array.isArray(entries[0][1]) && spec.x) return spec.x.map((name, i) => ({ name: String(name), value: entries[0][1][i] }));
    }
    if (Array.isArray(raw) && raw.length && typeof raw[0] === "object" && "value" in raw[0]) return raw.map((d) => ({ name: String(d.name), value: d.value }));
    if (Array.isArray(raw) && spec.x) return spec.x.map((name, i) => ({ name: String(name), value: raw[i] }));
    return [];
  };
  // 0.4.0, after the capstone rerun: six types left the agent with bars or a table for data that was
  // really a distribution, a gap between two values, a grid or a flow. These follow the questions in
  // the FT's Visual Vocabulary. Each one's data is one of four table shapes, so Edit data, onChange and
  // saved edits work the same: grid (labels x series), slices (label: value, with shares), pairs
  // (label: value, no shares) and values (a series' raw numbers, one per row).
  const TYPES = ["line", "area", "bar", "pie", "donut", "scatter", "histogram", "boxplot", "dot", "heatmap",
    "calendar", "waterfall", "funnel", "treemap", "sunburst", "sankey", "radar", "candlestick"];
  const SHAPE = { pie: "slices", donut: "slices", funnel: "slices", treemap: "slices", sunburst: "slices",
    sankey: "pairs", calendar: "pairs", scatter: "points", histogram: "values", boxplot: "values" };
  const shapeOf = (type) => SHAPE[type] || "grid";
  const nums = (list) => (Array.isArray(list) ? list : []).filter((v) => v !== null && v !== "" && isFinite(v)).map(Number);
  const mix = (a, b, p) => { const x = rgb(a), y = rgb(b); return "rgb(" + x.map((v, i) => Math.round(v + (y[i] - v) * p)).join(",") + ")"; };
  const quantile = (sorted, q) => { const pos = (sorted.length - 1) * q, lo = Math.floor(pos), hi = Math.ceil(pos); return sorted[lo] + (sorted[hi] - sorted[lo]) * (pos - lo); };
  const linkOf = (label) => { const p = String(label).split(/\s*(?:→|->)\s*/); return p.length === 2 && p[0] && p[1] ? { source: p[0], target: p[1] } : null; };
  // "Group / Item": value pairs as a tree, for treemap and sunburst; plain labels are top-level items.
  const treeOf = (pairs) => {
    const root = [];
    pairs.forEach(({ name, value }) => {
      const path = String(name).split(/\s+\/\s+/);
      let level = root;
      path.forEach((part, i) => {
        let node = level.find((n) => n.name === part);
        if (!node) { node = { name: part }; level.push(node); }
        if (i === path.length - 1) node.value = value;
        else level = node.children || (node.children = []);
      });
    });
    return root;
  };
  const heatColors = (t) => [mix(t.bg, t.palette[0], 0.06), mix(t.bg, t.palette[0], 0.45), t.palette[0]];
  // A calendar's layout, shared by its height and its drawing: square day cells as wide as the weeks allow
  // (10 to 24 px, as GitHub's contribution grid keeps its days square), one block per year, each running from
  // the first to the last month with data, and the year named beside a block only when there are several.
  const calendarPlan = (spec, width) => {
    const days = sliceData(spec).filter((d) => /^\d{4}-\d{2}-\d{2}$/.test(String(d.name)));
    if (!days.length) return null;
    const years = [...new Set(days.map((d) => d.name.slice(0, 4)))].sort();
    const dates = days.map((d) => d.name).sort(), first = dates[0].slice(0, 7) + "-01", last = dates[dates.length - 1];
    const end = (() => { const d = new Date(last.slice(0, 7) + "-01T00:00:00Z"); d.setUTCMonth(d.getUTCMonth() + 1); d.setUTCDate(0); return d.toISOString().slice(0, 10); })();
    const range = (y) => [y + "-01-01" < first ? first : y + "-01-01", y + "-12-31" > end ? end : y + "-12-31"];
    const weeks = Math.max(...years.map((y) => { const [a, b] = range(y); return Math.ceil(((Date.parse(b) - Date.parse(a)) / 864e5 + 7) / 7) + 1; }));
    const left = years.length > 1 ? 56 : 30, right = 8;
    const cell = Math.max(10, Math.min(24, Math.floor((width - left - right) / weeks)));
    // Centred when the days don't fill the width (their labels stay on the left of the grid).
    return { days, years, range, cell, left: Math.max(left, Math.floor((width - weeks * cell) / 2)), block: 7 * cell + 26 };
  };
  // Charts whose rows run down the page get as tall as their rows need (the given height is a minimum).
  const heightFor = (spec, el) => {
    const type = spec.type || "line", title = spec.title ? 52 : 0;
    let n = 0;
    try { n = seriesOf(spec).length; } catch (e) {}
    const x = Array.isArray(spec.x) ? spec.x.length : 0;
    if (type === "bar" && lying(spec, el)) {
      // Each row needs room for its bar(s) and a label; the legend and axis names come on top of that.
      const groups = spec.stack ? 1 : Math.min(4, n || 1);
      return x * (groups * 14 + 22) + title + 34 + (n > 1 ? 28 : 0) + (spec.yLabel ? 24 : 0) + (spec.xLabel ? 18 : 0);
    }
    if (type === "dot") return x * 30 + title + (n > 1 ? 28 : 0) + 50;
    if (type === "heatmap") return n * 32 + title + 90;
    if (type === "boxplot" && lying({ type: "bar", x: seriesOf(spec).map((s) => s.name), horizontal: spec.horizontal }, el)) return n * 48 + title + 60;
    if (type === "calendar") {
      const plan = calendarPlan(spec, el.clientWidth || 640);
      return plan ? title + 24 + plan.years.length * (plan.block + 12) + 44 : 0;
    }
    if (type === "sankey") return Math.max(360, new Set(sliceData(spec).flatMap((d) => { const l = linkOf(d.name); return l ? [l.source, l.target] : []; })).size * 26);
    return 0;
  };
  // The new types' chart options. base: title and colours; tip: the tooltip look; top: space for the title.
  const special = (type, spec, t, el, base, tip, top) => {
    const legend = (show) => ({ show, type: "scroll", top: spec.title ? 36 : 0, textStyle: { color: t.fg }, pageTextStyle: { color: t.muted }, icon: "circle", itemGap: 16 });
    const axisLine = { lineStyle: { color: t.line } };
    const value = (extra) => ({ type: "value", splitLine: { lineStyle: { color: t.line, type: "dashed" } }, axisLabel: { color: t.muted, formatter: (v) => number(v, spec, true) }, nameTextStyle: { color: t.muted }, ...extra });
    const category = (data, extra) => ({ type: "category", data, axisLine, axisTick: { show: false }, axisLabel: { color: t.muted }, nameTextStyle: { color: t.muted }, ...extra });
    const fmt = (v) => esc(number(v, spec));
    // Candlestick (0.4.3): a price's open, close, low and high per period, as four series, so Edit data is the
    // usual table (a row per period, a column each). Any other series (a moving average) is a line over it.
    // Up green and down red by default; colors: {up, down} swaps them (red for up in China, Japan, Korea).
    if (type === "candlestick") {
      const all = seriesOf(spec);
      const pick = (re) => all.find((s) => re.test(String(s.name).trim()));
      const o = pick(/^(open|o|开盘价?)$/i), c = pick(/^(close|c|收盘价?)$/i), l = pick(/^(low|l|最低价?)$/i), h = pick(/^(high|h|最高价?)$/i);
      if (!o || !c || !l || !h) throw new Error('A candlestick chart needs four series named Open, Close, Low and High, e.g. {x: ["Mon", "Tue"], series: {Open: [10, 11], Close: [11, 10.5], Low: [9.8, 10.2], High: [11.2, 11.4]}}');
      const lines = all.filter((s) => ![o, c, l, h].includes(s));
      const x = spec.x || o.data.map((_, i) => i + 1);
      const bars = x.map((_, i) => [o.data[i], c.data[i], l.data[i], h.data[i]].map((v) => (v === null || v === undefined || v === "" ? null : Number(v))));
      const colors = spec.colors && !Array.isArray(spec.colors) ? spec.colors : {};
      const up = colors.up || "#16a34a", down = colors.down || "#dc2626";
      const zoom = spec.zoom === undefined ? x.length > 40 : !!spec.zoom;
      const name = spec.name || spec.title || "Price";
      // The lines take the theme's colours, minus any that could pass for up or down.
      const rest = t.palette.filter((p) => !near(p, up) && !near(p, down) && !near(p, "#ef4444") && !near(p, "#22c55e"));
      const tint = (k) => (rest.length ? rest[k % rest.length] : t.fg);
      return {
        ...base, color: lines.map((_, k) => tint(k)),
        legend: { ...legend(lines.length > 0), data: lines.map((s) => s.name) },
        tooltip: { ...tip, trigger: "axis", axisPointer: { type: "cross", lineStyle: { color: t.muted } }, formatter: (ps) => {
          const i = ps[0] ? ps[0].dataIndex : 0, b = bars[i] || [];
          return "<b>" + esc(x[i]) + "</b><br>" + ["Open", "Close", "Low", "High"].map((k, j) => k + ": <b>" + fmt(b[j]) + "</b>").join("<br>")
            + lines.map((s) => "<br>" + esc(s.name) + ": <b>" + fmt(s.data[i]) + "</b>").join("");
        } },
        grid: { left: 4, right: 18, top: top + (lines.length ? 28 : 8), bottom: zoom ? 44 : 4, containLabel: true },
        xAxis: category(x, { boundaryGap: true, name: spec.xLabel, axisLabel: { color: t.muted, hideOverlap: true } }),
        yAxis: value({ scale: true, name: spec.yLabel }),
        dataZoom: zoom ? [{ type: "inside" }, { type: "slider", height: 18, bottom: 8, borderColor: t.line, textStyle: { color: t.muted }, brushSelect: false }] : [],
        series: [
          { type: "candlestick", name, data: bars, barMaxWidth: 18,
            itemStyle: { color: up, color0: down, borderColor: up, borderColor0: down } },
          ...lines.map((s, k) => ({ type: "line", name: s.name, data: s.data, smooth: spec.smooth !== false, showSymbol: false,
            color: tint(k), lineStyle: { width: 1.8, color: tint(k) },
            emphasis: { focus: "series" } })),
        ],
      };
    }
    if (type === "histogram" || type === "boxplot") {
      const series = seriesOf(spec).map((s) => ({ name: s.name, data: nums(s.data) })).filter((s) => s.data.length);
      if (!series.length) throw new Error("A " + type + ' chart needs each series\' raw values, e.g. series: {"Response time": [1.2, 3.4, 2.2, ...]}; the kit works out the ' + (type === "histogram" ? "bins" : "quartiles"));
      base.color = colorsFor(spec, t, series.map((s) => s.name));
      if (type === "histogram") {
        const all = series.flatMap((s) => s.data), lo = Math.min(...all), hi = Math.max(...all);
        const want = spec.bins || Math.min(30, Math.max(5, Math.ceil(Math.log2(all.length) + 1)));
        const rough = (hi - lo) / want || 1, mag = Math.pow(10, Math.floor(Math.log10(rough)));
        const width = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((w) => w >= rough * 0.999);
        const start = Math.floor(lo / width) * width, bins = Math.max(1, Math.floor((hi - start) / width) + 1);
        const labels = Array.from({ length: bins }, (_, i) => number(start + i * width, { ...spec, suffix: "" }, true) + "–" + number(start + (i + 1) * width, { ...spec, prefix: "" }, true));
        return {
          ...base, legend: legend(series.length > 1),
          tooltip: { ...tip, trigger: "axis", axisPointer: { type: "shadow" } },
          grid: { left: 4, right: 18, top: top + (series.length > 1 ? 28 : 8), bottom: 4, containLabel: true },
          xAxis: category(labels, { name: spec.xLabel, axisLabel: { color: t.muted, hideOverlap: true } }),
          yAxis: value({ name: spec.yLabel || "Count", minInterval: 1, axisLabel: { color: t.muted } }),
          series: series.map((s) => {
            const counts = new Array(bins).fill(0);
            s.data.forEach((v) => { counts[Math.min(bins - 1, Math.floor((v - start) / width + 1e-9))] += 1; });
            return { name: s.name, type: "bar", data: counts, barCategoryGap: series.length > 1 ? "20%" : "3%", itemStyle: { borderRadius: [3, 3, 0, 0] } };
          }),
        };
      }
      const names = series.map((s) => s.name), side = lying({ type: "bar", x: names, horizontal: spec.horizontal }, el);
      const boxes = [], outliers = [];
      series.forEach((s, i) => {
        const v = [...s.data].sort((a, b) => a - b), q1 = quantile(v, 0.25), q3 = quantile(v, 0.75), iqr = q3 - q1;
        const inside = v.filter((x) => x >= q1 - 1.5 * iqr && x <= q3 + 1.5 * iqr);
        boxes.push({ value: [inside[0], q1, quantile(v, 0.5), q3, inside[inside.length - 1]], count: v.length, itemStyle: { color: mix(t.bg, base.color[i % base.color.length], 0.25), borderColor: base.color[i % base.color.length], borderWidth: 1.5 } });
        v.filter((x) => !inside.includes(x)).forEach((x) => outliers.push(side ? [x, i] : [i, x]));
      });
      const at = category(names, side ? { inverse: true } : { axisLabel: { color: t.muted, hideOverlap: true } });
      return {
        ...base,
        tooltip: { ...tip, trigger: "item", formatter: (p) => { if (p.seriesType !== "boxplot") return "Outlier: <b>" + fmt(side ? p.value[0] : p.value[1]) + "</b>";
          const b = boxes[p.dataIndex], v = b.value;
          return "<b>" + esc(names[p.dataIndex]) + "</b> (" + b.count + " values)<br>Highest (no outliers): " + fmt(v[4]) + "<br>Upper quartile: " + fmt(v[3]) + "<br>Median: <b>" + fmt(v[2]) + "</b><br>Lower quartile: " + fmt(v[1]) + "<br>Lowest (no outliers): " + fmt(v[0]); } },
        grid: { left: 4, right: 18, top: top + 8, bottom: 4, containLabel: true },
        xAxis: side ? value({ name: spec.yLabel, scale: true }) : at,
        yAxis: side ? at : value({ name: spec.yLabel, scale: true }),
        series: [{ type: "boxplot", data: boxes, boxWidth: [12, 40] }, { type: "scatter", name: "Outliers", data: outliers, symbolSize: 6, itemStyle: { color: t.muted } }],
      };
    }
    if (type === "funnel" || type === "treemap" || type === "sunburst" || type === "sankey" || type === "calendar") {
      const pairs = sliceData(spec);
      if (!pairs.length) throw new Error({
        funnel: 'A funnel needs data in stage order, e.g. {"Visited": 1200, "Signed up": 300, "Paid": 45}',
        treemap: 'A treemap needs data, e.g. {"Rent": 1500, "Food / Groceries": 400, "Food / Eating out": 200} ("Group / Item" nests)',
        sunburst: 'A sunburst needs data, e.g. {"Food / Groceries": 400, "Food / Eating out": 200, "Rent": 1500} ("Group / Item" nests)',
        sankey: 'A sankey needs links, e.g. {"Visitors → Sign-up": 300, "Sign-up → Paid": 45}',
        calendar: 'A calendar needs dates, e.g. {"2026-03-01": 4, "2026-03-02": 7}',
      }[type]);
      if (type === "funnel") {
        base.color = colorsFor(spec, t, pairs.map((d) => d.name));
        // Each stage shows its count and, as Plotly's and Amplitude's funnels do, how many of the stage before
        // made it (the drop-off is a funnel's point). A label goes beside its stage, with a leader line, when
        // the stage is too narrow for it (ECharts would spill white text over the page).
        const most = Math.max(...pairs.map((d) => Number(d.value) || 0)) || 1;
        const lines = (d, i) => [d.name, number(d.value, spec) + (i && Number(pairs[i - 1].value) > 0
          ? "  ·  " + Math.round(d.value / pairs[i - 1].value * 100) + "% of previous" : "")];
        const narrowAt = (share) => pairs.map((d, i) => Math.max(0.08, (Number(d.value) || 0) / most) * (el.clientWidth || 640) * share - 24 < Math.max(...lines(d, i).map(textWidth)));
        // Labels beside the funnel need room on its right: it narrows (and moves left) when any has one.
        const beside = narrowAt(0.84).some(Boolean), share = beside ? 0.6 : 0.84, narrow = narrowAt(share);
        const data = pairs.map((d, i) => ({ ...d, label: narrow[i] ? { position: "right", color: t.fg } : { position: "inside", color: "#fff" },
          labelLine: { show: narrow[i], lineStyle: { color: t.line } } }));
        return {
          ...base,
          tooltip: { ...tip, trigger: "item", formatter: (p) => p.marker + esc(p.name) + "<br><b>" + fmt(p.value) + "</b>" + (p.dataIndex ? " &nbsp;" + Math.round(p.value / pairs[0].value * 100) + "% of the first" : "") },
          series: [{ type: "funnel", data, sort: "none", top: top + 8, bottom: 8, left: beside ? "4%" : "8%", width: share * 100 + "%", minSize: "8%", gap: 3,
            label: { show: true, lineHeight: 17, formatter: (p) => lines(p.data, p.dataIndex).join("\n") },
            itemStyle: { borderColor: t.bg, borderWidth: 1 } }],
        };
      }
      if (type === "treemap" || type === "sunburst") {
        const tree = treeOf(pairs), colors = colorsFor(spec, t, tree.map((n) => n.name));
        const paint = (node, color, depth, k) => {
          node.itemStyle = { color: depth ? mix(color, t.bg, Math.min(0.45, 0.12 * depth + 0.06 * (k % 3))) : color };
          (node.children || []).forEach((c, j) => paint(c, color, depth + 1, j));
        };
        tree.forEach((n, i) => paint(n, colors[i % colors.length], 0, 0));
        const total = pairs.reduce((s, d) => s + (Number(d.value) || 0), 0);
        const tooltip = { ...tip, trigger: "item", formatter: (p) => { const v = Number(p.value) || 0; return esc((p.treePathInfo || []).slice(1).map((x) => x.name).join(" / ") || p.name) + "<br><b>" + fmt(v) + "</b>" + (total ? " &nbsp;" + (v / total * 100).toFixed(1) + "%" : ""); } };
        // Clicking into a group (with ECharts' path bar to come back) only when there are too many boxes to
        // read at once; otherwise the bar just echoes the hovered box's path under the chart.
        const leaves = pairs.length, zooms = tree.some((n) => n.children) && leaves > 40;
        const sum = pairs.reduce((s, d) => s + Math.max(0, Number(d.value) || 0), 0) || 1;
        const smallText = (node) => { if (node.children) node.children.forEach(smallText); else if ((Number(node.value) || 0) / sum < 0.04) node.label = { fontSize: 11 }; };
        if (type === "treemap") tree.forEach(smallText);
        if (type === "treemap") return {
          ...base, tooltip,
          series: [{ type: "treemap", data: tree, top: top + 8, left: 2, right: 2, bottom: zooms ? 30 : 2, roam: false, nodeClick: zooms ? "zoomToNode" : false,
            breadcrumb: { show: zooms, bottom: 2, itemStyle: { color: t.card, borderColor: t.line, textStyle: { color: t.fg } } },
            // Small boxes get smaller text before their names are cut short.
            label: { show: true, color: "#fff", fontSize: 12, formatter: (p) => p.name + "\n" + number(p.value, spec, true), overflow: "truncate" },
            itemStyle: { borderColor: t.bg, borderWidth: 2, gapWidth: 2 },
            // levels[0] is the hidden root; groups (level 1) get their name in a strip along the top.
            levels: [{ itemStyle: { borderColor: t.bg, borderWidth: 0, gapWidth: 3 } },
              { itemStyle: { borderColor: t.bg, borderWidth: 3, gapWidth: 1 }, upperLabel: { show: tree.some((n) => n.children), height: 22, color: t.fg, fontWeight: 600, backgroundColor: t.bg } },
              { itemStyle: { borderColor: t.bg, borderWidth: 1, gapWidth: 1 } }] }],
        };
        return {
          ...base, tooltip,
          series: [{ type: "sunburst", data: tree, center: ["50%", (top + (el.clientHeight - top) / 2) / Math.max(1, el.clientHeight) * 100 + "%"], radius: ["14%", "88%"], sort: undefined,
            itemStyle: { borderColor: t.bg, borderWidth: 2 }, label: { color: "#fff", minAngle: 8, overflow: "truncate", width: 90 },
            emphasis: { focus: "ancestor" } }],
        };
      }
      if (type === "sankey") {
        const links = pairs.map((d) => { const l = linkOf(d.name); if (!l) throw new Error('Each sankey link is written "From → To": value; "' + d.name + '" has no arrow'); return { ...l, value: d.value }; });
        const names = [...new Set(links.flatMap((l) => [l.source, l.target]))], colors = colorsFor(spec, t, names);
        return {
          ...base,
          tooltip: { ...tip, trigger: "item", formatter: (p) => p.dataType === "edge" ? esc(p.data.source) + " → " + esc(p.data.target) + "<br><b>" + fmt(p.value) + "</b>" : esc(p.name) + "<br><b>" + fmt(p.value) + "</b>" },
          series: [{ type: "sankey", top: top + 8, bottom: 8, left: 4, right: Math.min(160, Math.max(...names.map(textWidth)) + 16), nodeGap: 12, nodeWidth: 14, draggable: false, nodeAlign: "left",
            data: names.map((n, i) => ({ name: n, itemStyle: { color: colors[i % colors.length], borderWidth: 0 } })), links,
            label: { color: t.fg }, lineStyle: { color: "gradient", opacity: 0.35, curveness: 0.5 }, emphasis: { focus: "adjacency", lineStyle: { opacity: 0.6 } } }],
        };
      }
      // calendar
      const plan = calendarPlan(spec, el.clientWidth || 640);
      if (!plan) throw new Error('A calendar needs dates written YYYY-MM-DD, e.g. {"2026-03-01": 4}');
      const { days, years, range, cell, block } = plan, vals = nums(days.map((d) => d.value));
      const lo = Math.min(0, ...vals), hi = Math.max(...vals), at = (k) => top + 24 + k * (block + 12);
      return {
        ...base,
        tooltip: { ...tip, trigger: "item", formatter: (p) => esc(p.value[0]) + "<br><b>" + fmt(p.value[1]) + "</b>" },
        // The colour key sits right under the last year, named by the value it shows.
        visualMap: { min: lo, max: hi, orient: "horizontal", left: "center", top: at(years.length) - 8, itemHeight: 120, itemWidth: 12, calculable: false,
          text: [number(hi, spec, true), number(lo, spec, true) + (spec.yLabel ? "  " + spec.yLabel : "")], inRange: { color: heatColors(t) }, textStyle: { color: t.muted } },
        calendar: years.map((y, k) => ({ range: range(y), top: at(k), left: plan.left, cellSize: cell,
          itemStyle: { color: mix(t.bg, t.fg, 0.04), borderColor: t.bg, borderWidth: 2 }, splitLine: { show: false },
          dayLabel: { color: t.muted, firstDay: 1, nameMap: ["S", "M", "T", "W", "T", "F", "S"] }, monthLabel: { color: t.muted },
          yearLabel: { show: years.length > 1, color: t.muted } })),
        series: years.map((y, k) => ({ type: "heatmap", coordinateSystem: "calendar", calendarIndex: k, data: days.filter((d) => d.name.startsWith(y)).map((d) => [d.name, d.value]) })),
      };
    }
    // grid types: x labels with one value per series
    const series = seriesOf(spec);
    if (!series.length) throw new Error("A " + type + ' chart needs series, e.g. {"North": [42, 45, ...]} with x labels');
    const n = Math.max(...series.map((s) => s.data.length));
    const x = (spec.x || Array.from({ length: n }, (_, i) => i + 1)).map(String);
    base.color = colorsFor(spec, t, series.map((s) => s.name));
    if (type === "heatmap") {
      const cells = [], vals = [];
      series.forEach((s, r) => x.forEach((_, c) => { const v = s.data[c]; if (v !== null && v !== undefined && v !== "" && isFinite(v)) { cells.push([c, r, Number(v)]); vals.push(Number(v)); } }));
      const column = (el.clientWidth || 640) * 0.7 / Math.max(1, x.length), roomy = column > 34;
      const lo = spec.min !== undefined ? spec.min : Math.min(...vals), hi = spec.max !== undefined ? spec.max : Math.max(...vals);
      return {
        ...base,
        tooltip: { ...tip, trigger: "item", formatter: (p) => esc(series[p.value[1]].name) + " · " + esc(x[p.value[0]]) + "<br><b>" + fmt(p.value[2]) + "</b>" },
        grid: { left: 4, right: 8, top: top + 8, bottom: 44, containLabel: true },
        // Column labels wrap under each other when there's room, and slant when columns are narrow (phones).
        xAxis: category(x, { position: "top", axisLabel: column >= 64 ? { color: t.muted, interval: 0, overflow: "break", width: column - 6 } : { color: t.muted, interval: 0, rotate: 40, overflow: "truncate", width: 110 }, splitArea: { show: false } }),
        yAxis: category(series.map((s) => s.name), { inverse: true }),
        visualMap: { min: lo, max: hi, orient: "horizontal", left: "center", bottom: 0, itemHeight: 120, calculable: false, text: [number(hi, spec, true), number(lo, spec, true)],
          inRange: { color: heatColors(t) }, textStyle: { color: t.muted } },
        series: [{ type: "heatmap", data: cells, itemStyle: { borderColor: t.bg, borderWidth: 2, borderRadius: 3 },
          label: { show: roomy, formatter: (p) => number(p.value[2], spec, true), color: t.fg, fontSize: 11 }, emphasis: { itemStyle: { borderColor: t.fg, borderWidth: 1 } } }],
      };
    }
    if (type === "radar") {
      const top3 = (i) => Math.max(...series.map((s) => Number(s.data[i]) || 0));
      // The web sits in the space under the title and legend, with room for the axis names around it.
      const h = el.clientHeight || 360, w = el.clientWidth || 640, above = top + (series.length > 1 ? 28 : 8) + 18;
      // The axis names sit about 30 px outside the web: room for the one at the bottom too.
      const room = Math.max(60, (Math.min(h - above - 36, w * 0.7)) / 2);
      // With one scale for every axis (max), the rings are labelled up the top axis, as Excel's radar charts
      // are; with a scale per axis, a single set of ring values would be wrong, so they're left to the tooltip.
      const rings = 5, shared = spec.max !== undefined;
      const scale = shared ? Array.from({ length: rings }, (_, k) => ({ type: "text", silent: true, left: (w / 2) + 4, top: above + room - room * (k + 1) / rings - 6,
        style: { text: number(spec.max * (k + 1) / rings, spec, true), fill: t.muted, font: "10px " + t.font } })) : [];
      return {
        ...base, legend: legend(series.length > 1), graphic: scale,
        tooltip: { ...tip, trigger: "item", formatter: (p) => p.marker + esc(p.name) + "<br>" + x.map((name, i) => esc(name) + ": <b>" + fmt(p.value[i]) + "</b>").join("<br>") },
        radar: { indicator: x.map((name, i) => ({ name, max: shared ? spec.max : (top3(i) || 1) * 1.1 })), center: ["50%", above + room], radius: room, splitNumber: rings,
          axisName: { color: t.fg }, splitLine: { lineStyle: { color: t.line } }, splitArea: { show: false }, axisLine: { lineStyle: { color: t.line } } },
        series: [{ type: "radar", symbolSize: 5, data: series.map((s) => ({ name: s.name, value: s.data.map((v) => (v === null || v === undefined ? 0 : v)), areaStyle: { opacity: 0.12 }, lineStyle: { width: 2 } })),
          emphasis: { focus: "series" } }],
      };
    }
    if (type === "dot") {
      // One row per item, a dot per series, joined from the lowest to the highest: the gap between them.
      const spans = x.map((_, i) => { const v = nums(series.map((s) => s.data[i])); return v.length ? [Math.min(...v), Math.max(...v), i] : null; }).filter(Boolean);
      return {
        ...base, legend: legend(series.length > 1),
        tooltip: { ...tip, trigger: "axis", axisPointer: { type: "line", lineStyle: { color: t.line } }, formatter: (ps) => { const i = ps[0] && (ps[0].seriesType === "custom" ? ps[0].value[2] : ps[0].value[1]); return "<b>" + esc(x[i]) + "</b><br>" + series.map((s, k) => '<span style="color:' + base.color[k % base.color.length] + '">●</span> ' + esc(s.name) + ": <b>" + (s.data[i] === null || s.data[i] === undefined ? "–" : fmt(s.data[i])) + "</b>").join("<br>"); } },
        grid: { left: 4, right: 18, top: top + (series.length > 1 ? 28 : 8), bottom: 4, containLabel: true },
        xAxis: value({ name: spec.yLabel, scale: spec.min === undefined, min: spec.min, max: spec.max }),
        yAxis: category(x, { inverse: true, axisLabel: { color: t.muted, width: Math.max(90, (el.clientWidth || 640) * 0.32), overflow: "break" }, axisPointer: { type: "shadow" } }),
        series: [
          { type: "custom", silent: true, z: 1, data: spans, encode: { x: [0, 1], y: 2 }, tooltip: { show: false },
            renderItem: (params, api) => { const a = api.coord([api.value(0), api.value(2)]), b = api.coord([api.value(1), api.value(2)]); return { type: "line", shape: { x1: a[0], y1: a[1], x2: b[0], y2: b[1] }, style: { stroke: t.line, lineWidth: 3 } }; } },
          ...series.map((s, k) => ({ name: s.name, type: "scatter", z: 2, symbolSize: 11, color: base.color[k % base.color.length], data: x.map((_, i) => (s.data[i] === null || s.data[i] === undefined || s.data[i] === "" ? null : [Number(s.data[i]), i])).filter(Boolean),
            itemStyle: { borderColor: t.bg, borderWidth: 1.5 }, emphasis: { focus: "series" } })),
        ],
      };
    }
    // waterfall: each value is a change; the last bar is the running total unless total: false. With
    // start: true the first value is where it starts (a total bar, like the end). As waterfalls are drawn in
    // Excel and think-cell: every bar shows its value (changes signed, totals plain), and a dashed connector
    // carries each running total across to the next bar, so the bars read as steps from start to end.
    const changes = series[0].data.map((v) => Number(v) || 0), labels = [...x], steps = [];
    let run = 0;
    changes.forEach((c, i) => {  // 5 values each: x, from, to, the change, and 1 for a total bar
      steps.push(i === 0 && spec.start ? [i, 0, c, c, 1] : [i, run, run + c, c, 0]); run += c;
    });
    if (spec.total !== false) { labels.push(spec.totalLabel || "Total"); steps.push([steps.length, 0, run, run, 1]); }
    const up = spec.colors && spec.colors.up || "#27ae60", down = spec.colors && spec.colors.down || "#eb5757", sum = spec.colors && spec.colors.total || t.palette[0];
    const signed = (v, total) => (total ? "" : v > 0 ? "+" : v < 0 ? "−" : "") + number(total ? v : Math.abs(v), spec);
    return {
      ...base,
      tooltip: { ...tip, trigger: "item", formatter: (p) => "<b>" + esc(labels[p.value[0]]) + "</b><br>" + (p.value[4] ? "Total: <b>" + fmt(p.value[3]) + "</b>" : (p.value[3] >= 0 ? "+" : "") + fmt(p.value[3]) + " &nbsp;→ " + fmt(p.value[2])) },
      grid: { left: 4, right: 18, top: top + 26, bottom: 4, containLabel: true },
      xAxis: category(labels, { axisLabel: { color: t.muted, interval: 0, overflow: "break", width: Math.max(50, (el.clientWidth || 640) * 0.9 / labels.length) } }),
      yAxis: value({ name: spec.yLabel }),
      series: [{ type: "custom", data: steps, encode: { x: 0, y: [1, 2] }, clip: false,
        renderItem: (params, api) => {
          const i = api.value(0), from = api.value(1), to = api.value(2), change = api.value(3), total = api.value(4) === 1;
          const lo = api.coord([i, Math.min(from, to)]), hi = api.coord([i, Math.max(from, to)]);
          const band = api.size([1, 0])[0], w = band * 0.62, falls = !total && change < 0;
          const children = [{ type: "rect", shape: { x: lo[0] - w / 2, y: hi[1], width: w, height: Math.max(1, lo[1] - hi[1]), r: 3 },
            style: { fill: total ? sum : change >= 0 ? up : down } }];
          if (w >= 22) children.push({ type: "text", silent: true, style: { text: signed(change, total), x: lo[0], y: falls ? lo[1] + 4 : hi[1] - 4,
            align: "center", verticalAlign: falls ? "top" : "bottom", fill: t.fg, font: (total ? "600 " : "") + "12px " + t.font } });
          if (i < steps.length - 1) {  // the running total after this bar, across to the next one
            const y = api.coord([i, to])[1];
            children.push({ type: "line", silent: true, shape: { x1: lo[0] + w / 2, y1: y, x2: lo[0] + band - w / 2, y2: y },
              style: { stroke: t.muted, lineWidth: 1, lineDash: [3, 3] } });
          }
          return { type: "group", children };
        } }],
    };
  };
  // colors: a list, one color, or colors by series (or slice) name; anything not given takes the theme's.
  const colorsFor = (spec, t, names) => {
    const c = spec.colors, valid = (v) => typeof v === "string" && v.trim() !== "";
    if (valid(c)) return [c, ...t.palette];
    if (Array.isArray(c)) return [...c.filter(valid), ...t.palette];
    if (c && typeof c === "object") {
      const spare = t.palette.filter((p) => !Object.values(c).includes(p));
      let k = 0;
      return names.map((n) => (valid(c[n]) ? c[n] : spare[k++ % spare.length]));
    }
    return t.palette;
  };
  // Bar orientation (0.4.0, JWMemory capstone rerun: every bar chart stood up, even 9 long labels under
  // 9 bars). Unless the spec says, bars lie down with the labels on the left when the labels are long or
  // there are many named categories (the usual charting advice): a label that doesn't fit under its bar,
  // 7+ categories with labels past about 9 characters, or any label past about 16. Short labels in an
  // order (months, years, quarters) keep standing bars.
  let measurer = null;
  const textWidth = (text) => {
    measurer = measurer || document.createElement("canvas").getContext("2d");
    measurer.font = "12px " + (getComputedStyle(document.body || document.documentElement).fontFamily || "sans-serif");
    return measurer.measureText(String(text)).width;
  };
  const lying = (spec, el) => {
    if ((spec.type || "line") !== "bar") return false;
    if (spec.horizontal !== undefined) return !!spec.horizontal;
    // Stacked bars (one bar split into segments) always lie down: segments compare more easily along a
    // row, and the segment labels and totals have room (the user's call, 2026-11-12).
    try { if (spec.stack && seriesOf(spec).length > 1) return true; } catch (e) {}
    const x = spec.x;
    if (!Array.isArray(x) || !x.length) return false;
    const per = (el.clientWidth || 640) / x.length, longest = Math.max(...x.map(textWidth));
    // A label "fits" only with room to spare: ECharts hides labels that come closer than that.
    return longest + 24 > per || (x.length >= 7 && longest > 60) || longest > 100;
  };
  // Axis names stay inside the chart (2026-11-12: a y-axis name was cut at the left edge, and on sideways
  // bars the value axis name ran off the right end). The bottom axis's name sits centred under its labels,
  // a side axis's name sits above the axis, running right from it; the grid makes room for both.
  const placeNames = (option) => {
    if (!option || !option.grid) return option;
    const x = option.xAxis, y = option.yAxis;
    if (x && !Array.isArray(x) && x.name) {
      Object.assign(x, { nameLocation: "middle", nameGap: 28 });
      option.grid.bottom = (option.grid.bottom || 0) + 24;
    }
    if (y && !Array.isArray(y) && y.name) {
      Object.assign(y, { nameLocation: y.inverse ? "start" : "end", nameGap: 12, nameTextStyle: { ...(y.nameTextStyle || {}), align: "left" } });
      option.grid.top = (option.grid.top || 0) + 18;
    }
    return option;
  };
  // Which way is good (2026-11-12, the user's call): better: "higher" or "lower" adds that to the value
  // axis's name, with an arrow pointing the good way ("Facts found (of 72) · ↑ higher is better").
  const direction = (option, spec) => {
    const better = String(spec.better || "").toLowerCase();
    if (!option || !option.grid || (better !== "higher" && better !== "lower")) return option;
    const axis = [option.yAxis, option.xAxis].find((a) => a && !Array.isArray(a) && a.type === "value");
    if (!axis) return option;
    const up = axis === option.yAxis, arrow = better === "higher" ? (up ? "↑" : "→") : (up ? "↓" : "←");
    axis.name = (axis.name ? axis.name + "  ·  " : "") + arrow + " " + better + " is better";
    return option;
  };
  // Charts with a value axis: the render check asks for its name (with units) when there is none.
  const VALUE_AXIS = ["line", "area", "bar", "scatter", "boxplot", "dot", "waterfall", "candlestick"];
  const build = (spec, t, el) => placeNames(direction(buildOption(spec, t, el), spec));
  const buildOption = (spec, t, el) => {
    const type = spec.type || "line";
    if (!TYPES.includes(type)) throw new Error('type must be one of: ' + TYPES.join(", ") + ' (got "' + type + '")');
    const calm = !!window.__exhibitCalm;
    const tip = { backgroundColor: t.card, borderColor: t.line, textStyle: { color: t.fg }, confine: true, extraCssText: "box-shadow:0 4px 16px rgba(0,0,0,.15);border-radius:8px;" };
    // Titles are centred, with room to breathe: title, a gap, the legend, a gap, then the chart (2026-11-12).
    const top = spec.title ? 48 : 4;
    const base = {
      animation: !calm, animationDuration: 600, color: t.palette, aria: { enabled: true },
      textStyle: { color: t.muted, fontFamily: t.font },
      title: spec.title ? { text: spec.title, left: "center", top: 2, textStyle: { color: t.fg, fontSize: 15, fontWeight: 600 } } : undefined,
    };
    if (TYPES.indexOf(type) > 5) return special(type, spec, t, el, base, tip, top);
    if (type === "pie" || type === "donut") {
      const data = sliceData(spec);
      if (!data.length) throw new Error("A " + type + " chart needs data, e.g. {Rent: 96000, Travel: 31000} or x + one series");
      base.color = colorsFor(spec, t, data.map((d) => d.name));
      const wide = el.clientWidth >= 560;
      return {
        ...base,
        tooltip: { ...tip, trigger: "item", formatter: (p) => p.marker + esc(p.name) + "<br><b>" + esc(number(p.value, spec)) + "</b> &nbsp;" + p.percent + "%" },
        legend: { type: "scroll", textStyle: { color: t.fg }, pageTextStyle: { color: t.muted }, icon: "circle",
          ...(wide ? { orient: "vertical", right: 0, top: "middle" } : { bottom: 0 }) },
        series: [{
          type: "pie", name: spec.name || spec.title || "", data,
          radius: type === "donut" ? ["46%", "72%"] : ["0%", "72%"], center: wide ? ["40%", "54%"] : ["50%", "48%"],
          avoidLabelOverlap: true, minAngle: 2,
          itemStyle: { borderColor: t.bg, borderWidth: 2, borderRadius: type === "donut" ? 6 : 2 },
          label: { show: el.clientWidth >= 420, color: t.fg, formatter: "{b}\n{d}%" }, labelLine: { lineStyle: { color: t.line } },  // narrow: legend and tooltip only
          emphasis: { scale: true, scaleSize: 9, focus: "self", label: { fontWeight: "bold" } },
          blur: { itemStyle: { opacity: 0.35 } },
        }],
      };
    }
    const series = seriesOf(spec);
    if (!series.length) throw new Error("A " + type + " chart needs series, e.g. {North: [42, 45, ...]}");
    base.color = colorsFor(spec, t, series.map((s) => s.name));
    const x = spec.x || (type === "scatter" ? null : series[0].data.map((_, i) => i + 1));
    const horizontal = lying(spec, el);
    const many = x ? x.length : Math.max(...series.map((s) => s.data.length));
    const zoom = spec.zoom === undefined ? many > 24 && !horizontal : !!spec.zoom;
    const category = { type: "category", data: x, boundaryGap: type === "bar", axisLine: { lineStyle: { color: t.line } }, axisTick: { show: false },
      // Upright bars wrap their labels under each bar rather than hiding the ones that overlap
      // (2026-11-12: a page forced horizontal: false on long labels, and half of them disappeared).
      axisLabel: horizontal ? { color: t.muted, width: Math.max(90, (el.clientWidth || 640) * 0.32), overflow: "break" }
        : type === "bar" && x && (el.clientWidth || 640) * 0.9 / x.length >= 44
          ? { color: t.muted, interval: 0, width: (el.clientWidth || 640) * 0.9 / x.length - 8, overflow: "break" }
          : { color: t.muted, hideOverlap: true },
      name: spec.xLabel, nameTextStyle: { color: t.muted } };
    const value = { type: "value", scale: type === "scatter", splitLine: { lineStyle: { color: t.line, type: "dashed" } }, axisLabel: { color: t.muted, formatter: (v) => number(v, spec, true) }, name: spec.yLabel, nameTextStyle: { color: t.muted } };
    // For each bar, the last series with a value above zero: its segment is the bar's outer end.
    const outer = (x || []).map((_, i) => { let last = -1; series.forEach((s, k) => { if (Number(s.data[i]) > 0) last = k; }); return last; });
    return {
      ...base,
      legend: { show: series.length > 1, type: "scroll", top: spec.title ? 36 : 0, textStyle: { color: t.fg }, pageTextStyle: { color: t.muted }, icon: "circle", itemGap: 16 },
      tooltip: type === "scatter"
        ? { ...tip, trigger: "item", formatter: (p) => {  // both coordinates, named after the axes
            const [px, py] = Array.isArray(p.value) ? p.value : [p.dataIndex, p.value];
            return p.marker + esc(p.seriesName) + "<br>" + esc(spec.xLabel || "x") + ": <b>" + esc(number(px, spec)) + "</b><br>"
              + esc(spec.yLabel || "y") + ": <b>" + esc(number(py, spec)) + "</b>";
          } }
        : { ...tip, trigger: "axis", axisPointer: { type: type === "bar" ? "shadow" : "line", lineStyle: { color: t.muted } }, valueFormatter: (v) => number(v, spec) },
      grid: { left: 4, right: 18, top: top + (series.length > 1 ? 28 : 8), bottom: zoom ? 44 : 4, containLabel: true },
      xAxis: type === "scatter" ? { ...value, name: spec.xLabel } : (horizontal ? value : category),
      yAxis: horizontal ? { ...category, inverse: true } : value,
      dataZoom: zoom ? [{ type: "inside" }, { type: "slider", height: 18, bottom: 8, borderColor: t.line, textStyle: { color: t.muted }, brushSelect: false }] : [],
      series: series.map((s, k) => ({
        // A single bar series with values below zero: those bars take a second colour (above vs below).
        // Stacked bars: only the outermost segment of each bar is rounded. Rounding every segment left a
        // notch wherever one segment sat on the next (the user's screenshot, 2026-11-12).
        name: s.name, type: type === "area" ? "line" : type,
        data: type === "bar" && spec.stack && series.length > 1
          ? s.data.map((v, i) => ({ value: v, itemStyle: { borderRadius: k === outer[i] ? (horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]) : 0 } }))
          : type === "bar" && series.length === 1 && s.data.some((v) => Number(v) < 0)
          ? s.data.map((v) => (Number(v) < 0 ? { value: v, itemStyle: { color: base.color[1], borderRadius: horizontal ? [4, 0, 0, 4] : [0, 0, 4, 4] } } : v)) : s.data,
        smooth: (type === "line" || type === "area") ? spec.smooth !== false : undefined,
        symbol: "circle", symbolSize: type === "scatter" ? 9 : 6, showSymbol: type === "scatter" || many <= 24,
        lineStyle: { width: 2.5 }, areaStyle: type === "area" ? { opacity: 0.15 } : undefined,
        stack: spec.stack ? "total" : undefined, barMaxWidth: 36,
        itemStyle: type === "bar" ? { borderRadius: horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0] } : undefined,
        emphasis: { focus: "series", blurScope: "coordinateSystem" },
        blur: { lineStyle: { opacity: 0.15 }, itemStyle: { opacity: 0.2 }, areaStyle: { opacity: 0.04 } },
      })),
    };
  };
  // After spec.options are merged: if they moved the legend (2026-11-12: a page set legend.top to 30 on
  // charts with no title, so the legend sat on the plot), the plot starts below it, or ends above it.
  const settle = (option) => {
    const legend = option && option.legend, grid = option && option.grid;
    if (!legend || Array.isArray(legend) || legend.show === false || !grid || Array.isArray(grid)) return option;
    const px = (v) => (typeof v === "number" ? v : typeof v === "string" && /^\d+(px)?$/.test(v.trim()) ? parseFloat(v) : null);
    const top = px(legend.top), bottom = px(legend.bottom);
    if (top !== null) grid.top = Math.max(px(grid.top) || 0, top + 28 + (option.yAxis && option.yAxis.name && option.yAxis.nameLocation === "end" ? 18 : 0));
    else if (bottom !== null) grid.bottom = Math.max(px(grid.bottom) || 0, bottom + 30);
    return option;
  };
  // Reference lines and shaded bands a page adds through options (0.4.3) take the page's colours, light and
  // dark, unless it gives its own: ECharts draws their labels dark with a white outline, a smudge on a dark page.
  const marks = (option, t) => {
    [].concat(option.series || []).forEach((s) => {
      if (!s || typeof s !== "object") return;
      if (s.markLine) s.markLine = merge({ label: { color: t.fg, textBorderWidth: 0 }, lineStyle: { color: t.muted } }, s.markLine);
      if (s.markArea) s.markArea = merge({ label: { color: t.muted, textBorderWidth: 0 }, itemStyle: { color: mix(t.bg, t.fg, 0.07) } }, s.markArea);
    });
    return option;
  };
  // The escape hatch: spec.options merged over the kit's settings. A list of settings objects (series,
  // xAxis, yAxis...) is merged item by item, by position, as ECharts' own setOption merges components: a page's
  // options: {series: [{areaStyle: {}}]} used to replace the kit's series, data and all, and drew an empty
  // chart (Café sales, 2026-11-18). Other lists (colours, data) replace the kit's.
  const plain = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const merge = (a, b) => {
    if (Array.isArray(b) && Array.isArray(a) && b.length && b.every(plain))
      return [...b.map((item, i) => merge(a[i], item)), ...a.slice(b.length)];
    if (Array.isArray(b) || typeof b !== "object" || b === null) return b;
    const out = { ...(a && typeof a === "object" && !Array.isArray(a) ? a : {}) };
    for (const [k, v] of Object.entries(b)) out[k] = merge(out[k], v);
    return out;
  };
  const message = (el, text) => {
    el.innerHTML = '<div style="padding:14px 16px;border:1px dashed currentColor;border-radius:8px;opacity:.75;font:13px/1.5 system-ui,sans-serif">' + esc(text) + "</div>";
  };
  const table = (el, spec) => {  // the data, readable, when ECharts can't be loaded
    let html = '<p style="font:12px system-ui,sans-serif;opacity:.7;margin:0 0 6px">The interactive chart couldn\'t load (no internet?). Here is its data.</p><table style="border-collapse:collapse;font:13px system-ui,sans-serif">';
    try {
      const t = toTable(spec), cell = "padding:3px 12px;text-align:right";
      html += "<tr><th style='padding:3px 12px 3px 0;text-align:left'>" + esc(t.head || "") + "</th>" + t.cols.map((c) => "<th style='" + cell + "'>" + esc(c) + "</th>").join("") + "</tr>";
      html += t.rows.map((r) => "<tr><td style='padding:3px 12px 3px 0'>" + esc(r.label) + "</td>" + r.values.map((v) => "<td style='" + cell + "'>" + esc(number(v, spec)) + "</td>").join("") + "</tr>").join("");
    } catch (e) {}
    el.innerHTML = html + "</table>";
  };
  // A chart's data as a table, for the viewer's Edit data panel: every chart has one, whatever its
  // size (spec.table is ignored). Edits redraw the chart, call spec.onChange(data), and are kept in
  // the exhibit's saved data under "chart-data:<id>".
  const toTable = (spec) => {
    const type = spec.type || "line", shape = shapeOf(type);
    if (shape === "slices" || shape === "pairs")
      return { kind: shape, head: spec.xLabel || { sankey: "Link (From → To)", calendar: "Date", funnel: "Stage" }[type] || "Category",
        cols: [spec.yLabel || "Value"], rows: sliceData(spec).map((d) => ({ label: d.name, values: [d.value] })) };
    const series = seriesOf(spec);
    if (shape === "values")
      return { kind: "values", head: "Series", cols: [spec.yLabel || "Value"],
        rows: series.flatMap((s) => nums(s.data).map((v) => ({ label: s.name, values: [v] }))) };
    if (type === "scatter")
      return { kind: "points", head: "Series", cols: [spec.xLabel || "x", spec.yLabel || "y"],
        rows: series.flatMap((s) => s.data.map((p) => ({ label: s.name, values: Array.isArray(p) ? [p[0], p[1]] : [null, p] }))) };
    const n = Math.max(0, ...series.map((s) => s.data.length));
    const x = spec.x || Array.from({ length: n }, (_, i) => i + 1);
    return { kind: "grid", head: spec.xLabel || "", cols: series.map((s) => s.name),
      rows: x.map((label, i) => ({ label: String(label), values: series.map((s) => (s.data[i] === undefined ? null : s.data[i])) })) };
  };
  const fromTable = (t) => {
    if (t.kind === "slices" || t.kind === "pairs") return { data: t.rows.map((r) => ({ name: r.label, value: r.values[0] })), series: undefined, x: undefined };
    if (t.kind === "values") {
      const groups = new Map();
      t.rows.forEach((r) => { if (!groups.has(r.label)) groups.set(r.label, []); groups.get(r.label).push(r.values[0]); });
      return { series: [...groups].map(([name, data]) => ({ name, data })), data: undefined };
    }
    if (t.kind === "points") {
      const groups = new Map();
      t.rows.forEach((r) => { if (!groups.has(r.label)) groups.set(r.label, []); groups.get(r.label).push([r.values[0], r.values[1]]); });
      return { series: [...groups].map(([name, data]) => ({ name, data })), data: undefined };
    }
    return { x: t.rows.map((r) => r.label), series: t.cols.map((name, j) => ({ name, data: t.rows.map((r) => r.values[j]) })), data: undefined };
  };
  // What onChange and data() give the page: the same shapes the skill teaches for the spec.
  const plainData = (t) => {
    if (t.kind === "slices" || t.kind === "pairs") return Object.fromEntries(t.rows.map((r) => [r.label, r.values[0]]));
    if (t.kind === "values") {
      const out = {};
      t.rows.forEach((r) => { (out[r.label] = out[r.label] || []).push(r.values[0]); });
      return out;
    }
    if (t.kind === "points") {
      const out = {};
      t.rows.forEach((r) => { (out[r.label] = out[r.label] || []).push([r.values[0], r.values[1]]); });
      return out;
    }
    return { x: t.rows.map((r) => r.label), series: Object.fromEntries(t.cols.map((name, j) => [name, t.rows.map((r) => r.values[j])])) };
  };
  // Saved edits remember which data they were made on, so they come back only on that data (not on
  // a filtered view's other data, or on a new version's new data).
  const fingerprint = (spec) => { const s = JSON.stringify(toTable(spec)); let h = 0; for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0; return (h >>> 0).toString(36) + "-" + s.length; };
  let changing = 0;  // > 0 while a page's onChange runs
  const notify = (fn, data) => {
    if (typeof fn !== "function") return;
    changing++;
    try { fn(data); } catch (err) { console.error("exhibit.chart onChange:", err); } finally { changing--; }
  };
  const withTimeout = (promise, ms) => Promise.race([promise, new Promise((resolve) => setTimeout(() => resolve(undefined), ms))]);
  let chartCount = 0;
  // The viewer edits the data: the kit tells it which charts the page has (with their data as a
  // table), and the viewer's Edit data panel sends back edits and resets. Each edit redraws the
  // chart, calls onChange and is saved under the chart's key, as before. Not in thumbnails or in an
  // exported file (no viewer there).
  const inViewer = parent !== window && !window.__exhibitCalm;
  const tell = (message) => { if (inViewer) parent.postMessage(message, "*"); };
  // A chart's name in the panel: its title, else its element id ("sales-chart" -> "Sales chart"), else "Chart 2".
  const chartName = (entry) => {
    if (entry.spec.title) return String(entry.spec.title);
    const id = (entry.el.id || "").replace(/[-_]+/g, " ").trim();
    return id ? id[0].toUpperCase() + id.slice(1) : "Chart " + entry.index;
  };
  const report = () => tell({
    channel: "exhibit-charts",
    charts: [...charts].filter((c) => c.key).map((c) => {
      let colors = [];
      try { colors = c.inst.getOption().color || []; } catch (e) {}
      return { key: c.key, name: chartName(c), table: c.table, pristine: c.pristine, colors, bg: theme(c.el).bg };
    }),
  });
  let reportTimer = 0;
  const reportSoon = () => { clearTimeout(reportTimer); reportTimer = setTimeout(report, 30); };
  const byKey = (key) => [...charts].find((c) => c.key === key);
  addEventListener("message", (event) => {
    if (event.source !== parent) return;
    const m = event.data;
    if (!m || typeof m.channel !== "string") return;
    if (m.channel === "exhibit-charts-request") return report();
    const entry = m.key ? byKey(m.key) : null;
    if (!entry) return;
    if (m.channel === "exhibit-chart-edit" && m.table && Array.isArray(m.table.rows) && Array.isArray(m.table.cols)) {
      entry.table = m.table;
      entry.spec = { ...entry.spec, ...fromTable(m.table) };
      clearTimeout(entry.drawTimer);
      entry.drawTimer = setTimeout(() => {
        try { entry.draw(); } catch (err) { tell({ channel: "exhibit-chart-saved", key: entry.key, note: "Can't draw this: " + err.message }); }
        notify(entry.spec.onChange, plainData(entry.table));
      }, 120);
      clearTimeout(entry.saveTimer);
      entry.saveTimer = setTimeout(() => {
        Promise.resolve().then(() => host.set(entry.key, { ...entry.table, base: entry.base }))
          .then(() => tell({ channel: "exhibit-chart-saved", key: entry.key, note: "Saved" }),
                () => tell({ channel: "exhibit-chart-saved", key: entry.key, note: "Changes show here but can't be saved" }));
      }, 500);
    }
    if (m.channel === "exhibit-chart-reset") {
      clearTimeout(entry.saveTimer); clearTimeout(entry.drawTimer);
      entry.spec = { ...entry.original };
      entry.table = JSON.parse(entry.pristine);
      entry.draw();
      notify(entry.spec.onChange, plainData(entry.table));
      Promise.resolve().then(() => host.remove(entry.key)).catch(() => {});
      report();
      tell({ channel: "exhibit-chart-saved", key: entry.key, note: "Original data restored" });
    }
  });
  host.chart = (target, spec) => {
    const el = typeof target === "string" ? document.querySelector(target) : target;
    if (!el) { console.error("exhibit.chart: no element matches " + target); return Promise.resolve(null); }
    spec = spec || {};
    if (!numbers.has(el)) numbers.set(el, ++chartCount);
    const index = numbers.get(el);
    // A page may call exhibit.chart again on the same element (say, after a filter changes): the new
    // chart replaces the old one, and a slower earlier call that finishes later is dropped.
    const ticket = {};
    const nested = changing > 0;  // called from an onChange: don't call onChange back
    live.set(el, ticket);
    const current = () => live.get(el) === ticket;
    if (!el.style.width) el.style.width = "100%";
    if (!el.style.height && el.clientHeight < 40) {
      let need = 0;
      try { need = heightFor(spec, el); } catch (e) {}
      el.style.height = (spec.height ? Math.max(spec.height, need) : need || 360) + "px";
      (window.__exhibitAutoHeight || (window.__exhibitAutoHeight = new WeakSet())).add(el);  // not a height given by hand (mold-slides.js)
    }
    const original = { ...spec };
    const ref = String(spec.id || el.id || "chart-" + index);
    // What the render check reads: each chart's title (for the note on a heading that repeats it), and
    // what the viewer's item rail reads: the chart's name and the key its data is saved under.
    try {
      const info = window.__exhibitChartInfo || (window.__exhibitChartInfo = new Map());
      info.set(el, { title: spec.title || "", ref, key: "chart-data:" + ref,
        unnamed: VALUE_AXIS.includes(spec.type || "line") && !String(spec.yLabel || "").trim() });
    } catch (e) {}
    let editable = false;
    try { toTable(spec); editable = true; } catch (e) {}  // every chart whose data reads as a table
    const key = "chart-data:" + ref;
    const saved = editable && typeof host.get === "function"
      ? withTimeout(Promise.resolve().then(() => host.get(key)).catch(() => undefined), 1500) : Promise.resolve(undefined);
    return Promise.all([loadEcharts(), saved]).then(([echarts, edits]) => {
      if (!current()) return null;
      charts.forEach((c) => {
        if (c.el !== el) return;
        charts.delete(c);
        try { if (c.observer) c.observer.disconnect(); clearTimeout(c.saveTimer); clearTimeout(c.drawTimer); c.inst.dispose(); } catch (e) {}
      });
      try { const old = echarts.getInstanceByDom(el); if (old) old.dispose(); } catch (e) {}
      let base = null;
      try { base = fingerprint(original); } catch (e) {}
      if (edits && Array.isArray(edits.rows) && Array.isArray(edits.cols) && (!edits.base || edits.base === base)) {
        try { spec = { ...spec, ...fromTable(edits) }; } catch (e) {}
      }
      let option;
      try { option = build(spec, theme(el), el); } catch (err) { message(el, "Chart error: " + err.message); console.error("exhibit.chart:", err); return null; }
      const inst = echarts.init(el, null, { renderer: "svg" });
      const merged = spec.options ? merge(option, spec.options) : option;
      // options that leave a chart with no data draw an empty frame: say so, for show's render check.
      const filled = (o) => [].concat(o.series || []).some((s) => s && (s.data || s.links || s.type === "custom"));
      if (spec.options && filled(option) && !filled(merged))
        console.error("exhibit.chart: its options replaced the chart's data, so it draws nothing (" + (spec.title || el.id || "a chart") + "). Leave series data to the kit.");
      inst.setOption(settle(marks(merged, theme(el))));
      const entry = { el, spec, inst, index };
      entry.draw = () => inst.setOption(settle(marks(merge(build(entry.spec, theme(el), el), entry.spec.options || {}), theme(el))), true);
      charts.add(entry);
      // Pie labels show only on charts at least 420 px wide, so a resize across that width redraws.
      entry.wide = el.clientWidth >= 420;
      const onResize = () => {
        const wide = el.clientWidth >= 420;
        if (wide !== entry.wide && /^(pie|donut)$/.test(entry.spec.type || "")) { entry.wide = wide; try { entry.draw(); } catch (e) {} }
        entry.wide = wide;
        inst.resize();
      };
      if (window.ResizeObserver) { entry.observer = new ResizeObserver(onResize); entry.observer.observe(el); }
      try { window.__exhibitChartInfo.get(el).editable = editable; } catch (e) {}  // the item rail's Edit data
      if (editable) {
        entry.key = key; entry.original = original; entry.base = base;
        entry.pristine = JSON.stringify(toTable(original));
        entry.table = toTable(spec);
      }
      reportSoon();
      const data = () => plainData(entry.table || toTable(entry.spec));
      // onChange runs once after the first draw too, so numbers the page fills in onChange show at load.
      if (!nested) notify(spec.onChange, data());
      return {
        chart: inst,
        data,
        update(next) { entry.spec = { ...entry.spec, ...next }; entry.draw(); if (entry.key) entry.table = toTable(entry.spec); reportSoon(); },
      };
    }, (err) => { if (current()) table(el, spec); console.error("exhibit.chart:", err); return null; });
  };
  // Light/dark switches redraw every chart in the new colours; printing redraws at the paper's width.
  const redraw = () => { charts.forEach((c) => { try { c.draw(); c.inst.resize(); } catch (e) {} }); reportSoon(); };
  try { matchMedia("(prefers-color-scheme: dark)").addEventListener("change", redraw); } catch (e) {}
  addEventListener("beforeprint", () => charts.forEach((c) => c.inst.resize()));
  addEventListener("afterprint", () => charts.forEach((c) => c.inst.resize()));
})();