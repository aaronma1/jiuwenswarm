(() => {
  const LOOK = "__LOOK__", LAYOUT = "__LAYOUT__", DIAGRAM_PALETTE = __PALETTE__;
  const host = window.exhibit || (window.exhibit = {});
  const PARTS = ".ex-part";  // every element the kit recognised as a part, link or group (marked when the model is built)
  // The Mermaid text is never shown, whatever the page's own CSS gives its block (Kit round 2: a
  // min-height left a 280 px gap), so it's taken out of the layout entirely.
  // Paper: what printed copies look like (no controls, the whole diagram at the page width, the listed
  // steps under it). It applies when printing, and to pages laid out as paper on screen: a Document's
  // PDF export sets html.exhibit-paper, so its page breaks are measured on the paper layout. The
  // Document page doesn't copy these onto the screen (the style is marked data-exhibit-kit), so a
  // diagram in a document keeps its controls.
  const PAPER = ".exhibit-diagram-tools,.exhibit-diagram-steps,.exhibit-diagram-detail{display:none!important}"
    + ".exhibit-diagram-box.zoomed{overflow:visible;max-height:none}.exhibit-diagram-box svg{max-width:100%!important;width:auto!important}"
    + ".exhibit-diagram-box svg.ex-dim :is(" + PARTS + "){opacity:1!important}"
    + ".exhibit-diagram-print{display:block;text-align:left;font-size:.92em;margin:.6em 0 0}";
  const asPaper = (rules) => rules.replace(/(^|\})([^{}]+)\{/g, (m, end, selectors) =>
    end + selectors.split(/,(?![^(]*\))/).map((s) => "html.exhibit-paper " + s.trim()).join(",") + "{");
  const css = "pre.exhibit-diagram{display:none!important}"
    + ".exhibit-diagram-wrap{position:relative;margin:1.2em 0;break-inside:avoid}"
    + ".exhibit-diagram-box{position:relative;width:100%;text-align:center}"
    + ".exhibit-diagram-box svg{max-width:100%;height:auto}"
    + ".exhibit-diagram-box.zoomed{overflow:auto;cursor:grab;text-align:left;max-height:80vh}"
    + ".exhibit-diagram-box.zoomed svg{max-width:none}"
    + ".exhibit-diagram-box.panning{cursor:grabbing;user-select:none}"
    + ".exhibit-diagram-error{font-size:13px;color:#b42318;border:1px dashed currentColor;border-radius:8px;padding:10px 12px;text-align:left;white-space:pre-wrap}"
    // Focus: everything else fades; what's in focus (hover, click, the current step) stays, and earlier steps stay half.
    + ".exhibit-diagram-box svg :is(" + PARTS + "){transition:opacity .2s}"
    + ".exhibit-diagram-box svg.ex-dim :is(" + PARTS + "){opacity:.18}"
    + ".exhibit-diagram-box svg.ex-dim :is(" + PARTS + ").ex-done{opacity:.5}"
    + ".exhibit-diagram-box svg.ex-dim :is(" + PARTS + ").ex-on{opacity:1}"
    // Only while stepping or focusing (ex-dim): Mermaid's own rules are more specific, hence !important.
    + ".exhibit-diagram-box svg.ex-dim :is(path,line).ex-link.ex-on{stroke:var(--ex-accent)!important;stroke-width:2.5px!important}"
    + ".exhibit-diagram-box svg.ex-dim :is(rect,circle,ellipse,polygon).ex-node.ex-on,"
    + ".exhibit-diagram-box svg.ex-dim g.ex-node.ex-on > :is(rect,circle,ellipse,polygon,path),"
    + ".exhibit-diagram-box svg.ex-dim g.ex-node.ex-on > g > :is(rect,circle,ellipse,polygon,path)"
    + "{stroke:var(--ex-accent)!important;stroke-width:2.5px!important}"
    + ".exhibit-diagram-box svg .ex-hit{cursor:pointer}"
    + ".exhibit-diagram-tools{position:absolute;top:4px;right:4px;display:flex;gap:2px;opacity:0;transition:opacity .15s;z-index:2}"
    + ".exhibit-diagram-wrap:hover .exhibit-diagram-tools, .exhibit-diagram-tools:focus-within{opacity:1}"
    + ".exhibit-diagram-wrap button{font:13px/1 system-ui,sans-serif;color:var(--fg,inherit);background:var(--card,Canvas);"
    + "border:1px solid var(--line,rgba(128,128,128,.4));border-radius:7px;padding:6px 10px;cursor:pointer}"
    + ".exhibit-diagram-wrap button:hover{border-color:var(--ex-accent)}"
    + ".exhibit-diagram-wrap button:disabled{opacity:.45;cursor:default}"
    + ".exhibit-diagram-tools button{padding:4px 8px;min-width:28px}"
    + ".exhibit-diagram-steps{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:10px;text-align:left}"
    + ".exhibit-diagram-steps .count{font-size:12.5px;color:var(--muted,inherit);min-width:84px}"
    + ".exhibit-diagram-steps .caption{flex:1 1 100%;margin:2px 0 0;font-size:14.5px;min-height:1.4em}"
    + ".exhibit-diagram-detail{margin-top:10px;text-align:left;border:1px solid var(--line,rgba(128,128,128,.4));border-left:3px solid var(--ex-accent);"
    + "border-radius:8px;padding:10px 12px;background:var(--card,transparent)}"
    + ".exhibit-diagram-detail b{display:block;margin-bottom:3px}"
    + ".exhibit-diagram-detail p{margin:0;white-space:pre-wrap}"
    + ".exhibit-diagram-print{display:none}"
    + "@media print{" + PAPER + "}" + asPaper(PAPER)
    + "@media (prefers-reduced-motion: reduce){.exhibit-diagram-box svg :is(" + PARTS + "){transition:none}}";
  const hex = (color) => {  // any CSS colour -> #rrggbb (Mermaid only takes hex)
    const probe = document.createElement("i");
    probe.style.color = color;
    document.body.appendChild(probe);
    const m = (getComputedStyle(probe).color.match(/[\d.]+/g) || [0, 0, 0]).slice(0, 3).map(Number);
    probe.remove();
    return "#" + m.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("");
  };
  const light = (color) => { const c = hex(color); const n = parseInt(c.slice(1), 16);
    return ((n >> 16) * 299 + ((n >> 8) & 255) * 587 + (n & 255) * 114) / 1000 > 140; };
  const backdrop = (el) => {
    for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
      const c = getComputedStyle(node).backgroundColor;
      if (c && !/transparent|rgba\([^)]*,\s*0\)/.test(c)) return c;
    }
    return matchMedia("(prefers-color-scheme: dark)").matches ? "#1c1c1a" : "#ffffff";
  };
  const theme = (el) => {
    const root = getComputedStyle(document.documentElement), body = getComputedStyle(document.body);
    const v = (name) => root.getPropertyValue(name).trim();
    const bg = hex(backdrop(el)), dark = !light(bg);
    const fg = hex(v("--fg") || body.color || (dark ? "#ecece8" : "#1d1d1b"));
    const muted = hex(v("--muted") || fg), line = hex(v("--line") || muted);
    const accent = hex(v("--accent") || (dark ? "#8ab0ff" : "#2b59c3"));
    const soft = hex(v("--accent-soft") || (dark ? "#1e2a45" : "#eaf0fc"));
    const card = hex(v("--card") || v("--paper") || bg);
    // Colour sets: Mermaid derives every multi-colour type (mind map branches, timeline and journey sections,
    // gitGraph branches, Venn sets, pie slices) from primary, secondary and tertiary by turning the hue, so
    // with a white secondary and tertiary half of them came out white or grey. They get the chart kit's
    // palette instead (the page's accent first), as tints with the page's text colour on them.
    const mix = (a, b, k) => { const p = (c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16));
      const x = p(a), y = p(b); return "#" + x.map((xi, i) => Math.round(xi + (y[i] - xi) * k).toString(16).padStart(2, "0")).join(""); };
    const near = (a, b) => { const x = parseInt(a.slice(1), 16), y = parseInt(b.slice(1), 16);
      return Math.hypot((x >> 16) - (y >> 16), ((x >> 8) & 255) - ((y >> 8) & 255), (x & 255) - (y & 255)) < 90; };
    const palette = [accent, ...DIAGRAM_PALETTE.filter((c) => !near(c, accent))];
    const tint = (c) => mix(bg, c, dark ? 0.3 : 0.22), solid = (c) => (dark ? mix(c, "#ffffff", 0.15) : c);
    const sets = {};
    for (let i = 0; i < 12; i++) {
      const c = palette[i % palette.length];
      Object.assign(sets, { ["cScale" + i]: tint(c), ["cScaleLabel" + i]: fg, ["cScaleInv" + i]: solid(c), ["cScalePeer" + i]: solid(c),
                            ["pie" + (i + 1)]: solid(c) });
      if (i < 8) Object.assign(sets, { ["git" + i]: solid(c), ["gitInv" + i]: bg, ["gitBranchLabel" + i]: dark ? bg : "#ffffff",
                                       ["venn" + (i + 1)]: solid(c), ["fillType" + i]: tint(c) });
    }
    // What the theme variables don't reach: mind map and timeline boxes take the plain node colour whatever
    // their branch or period (those colours are only read in Mermaid's redux-color theme), journey actor dots are drawn
    // in colours fixed when Mermaid loads, and Venn labels are 24 px whatever their room, so the names of
    // overlaps ran into each other. Mermaid scopes these rules to the diagram.
    // A mind map's branch n and a timeline's period n + 1 are section n, drawn in colour n + 1 (their lines are
    // cScale n + 1; the root and the first period are section -1, colour 0).
    // C4 draws relations and boundary labels in a fixed dark grey, unreadable on a dark page.
    // Venn labels: Mermaid sizes them all at 48/1600 of the diagram's width; sets keep 5/6 of that and the
    // overlaps' names 5/8, so they fit their region.
    const vennWidth = (((window.mermaid || {}).mermaidAPI || {}).defaultConfig || {}).venn?.width || 800;
    let css = ".venn-circle text{font-size:" + Math.round(vennWidth * 0.025) + "px!important}"
      + ".venn-intersection text{font-size:" + Math.round(vennWidth * 0.01875) + "px!important}"
      + "[fill='#444444']{fill:" + muted + "}[stroke='#444444']{stroke:" + muted + "}";
    palette.slice(0, 12).forEach((c, i) => {
      const s = "g[data-look].section-" + (i - 1);
      css += s + " rect," + s + " circle," + s + " path," + s + " polygon{fill:" + tint(c) + "!important;stroke:" + solid(c) + "!important}";
      css += "circle.actor-" + i + "{fill:" + solid(c) + ";stroke:" + bg + "}";
    });
    return {
      accent, css, palette: palette.map(solid), tints: palette.map(tint), fg, muted, bg, vars: {
        darkMode: dark, background: bg, fontFamily: body.fontFamily, fontSize: "14px",
        primaryColor: soft, primaryTextColor: fg, primaryBorderColor: accent, lineColor: muted,
        secondaryColor: card, tertiaryColor: card, textColor: fg, noteBkgColor: card, noteTextColor: fg,
        noteBorderColor: line, actorBkg: soft, actorBorder: accent, actorTextColor: fg, signalColor: fg,
        signalTextColor: fg, labelBoxBkgColor: card, labelBoxBorderColor: line, labelTextColor: fg,
        clusterBkg: card, clusterBorder: line, edgeLabelBackground: bg, titleColor: fg,
        // The neo look draws borders as a gradient from primaryBorderColor to secondaryBorderColor, which
        // came from the white secondary colour, so borders faded out along the box.
        secondaryBorderColor: accent, tertiaryBorderColor: line,
        ...sets, gitBranchLabel0: dark ? bg : "#ffffff", commitLabelColor: fg, commitLabelBackground: card, commitLabelFontSize: "12px",
        // Gantt rows: Mermaid's alternate row colour was a light grey band on a dark page.
        sectionBkgColor: mix(bg, fg, 0.04), altSectionBkgColor: bg, sectionBkgColor2: mix(bg, fg, 0.04),
        tagLabelColor: fg, tagLabelBackground: soft, tagLabelBorder: accent, tagLabelFontSize: "12px",
        vennTitleTextColor: fg, vennSetTextColor: fg, pieStrokeColor: bg, pieOuterStrokeColor: line, pieOpacity: "1",
        pieTitleTextColor: fg, pieSectionTextColor: fg, pieLegendTextColor: fg,
      },
    };
  };
  const dedent = (text) => {
    const lines = text.replace(/\t/g, "  ").split("\n");
    while (lines.length && !lines[0].trim()) lines.shift();
    while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
    const indent = Math.min(...lines.filter((l) => l.trim()).map((l) => l.match(/^ */)[0].length));
    return lines.map((l) => l.slice(indent)).join("\n");
  };
  const sourceOf = (pre) => {  // the Mermaid text, keeping <br> line breaks in labels
    const copy = pre.cloneNode(true);
    copy.querySelectorAll("br").forEach((br) => br.replaceWith("<br>"));
    return dedent(copy.textContent);
  };
  // Steps and details live in the diagram as Mermaid comments, which Mermaid ignores:
  //   %% step A, A->B: caption      (flowcharts, state, class and ER diagrams: the boxes and arrows of one step)
  //   %% step: caption              (sequence diagrams and timelines: captions for the automatic steps, in order)
  //   %% detail A: text             (shown when the user clicks box A)
  //   %% steps: off                 (no step-through)
  const extrasOf = (source) => {
    const out = { steps: [], captions: [], details: {}, off: false };
    for (const line of source.split("\n")) {
      const m = line.match(/^\s*%%\s*(steps?|detail)\b\s*([^:]*?)\s*:\s*(.*?)\s*$/i);
      if (!m) continue;
      const kind = m[1].toLowerCase(), target = m[2], text = m[3];
      if (kind === "steps" && /^off$/i.test(text)) out.off = true;
      else if (kind === "detail" && target) out.details[target] = text;
      else if (kind === "step" && target) out.steps.push({ targets: target.split(",").map((t) => t.trim()).filter(Boolean), caption: text });
      else if (kind === "step") out.captions.push(text);
    }
    return out;
  };
  // The parts of a drawn diagram, for every Mermaid type: named parts (boxes, commits, tasks, fields...), links
  // between them (arrows, lines), groups that contain parts (subgraphs, lanes, columns, branches), and an
  // automatic step order for types that have one. Read from Mermaid's own classes and ids (Mermaid 12.3);
  // see notes/mermaid-map.md. Anything unrecognised falls back to "each group with a shape and a label".
  const at = (el, x, y) => { const m = el.getScreenCTM(); return { x: x * m.a + y * m.c + m.e, y: x * m.b + y * m.d + m.f }; };
  const endsOf = (el) => {
    try {
      if (el.tagName === "line") return [at(el, el.x1.baseVal.value, el.y1.baseVal.value), at(el, el.x2.baseVal.value, el.y2.baseVal.value)];
      const len = el.getTotalLength(), a = el.getPointAtLength(0), b = el.getPointAtLength(len);
      return [at(el, a.x, a.y), at(el, b.x, b.y)];
    } catch (e) { return null; }
  };
  const distance = (pt, r) => Math.hypot(Math.max(r.left - pt.x, 0, pt.x - r.right), Math.max(r.top - pt.y, 0, pt.y - r.bottom));
  const centre = (r) => ({ x: r.left + r.width / 2, y: r.top + r.height / 2 });
  const inside = (pt, r) => pt.x >= r.left && pt.x <= r.right && pt.y >= r.top && pt.y <= r.bottom;
  const words = (el) => ((el && el.textContent) || "").replace(/\s+/g, " ").trim();
  const ORDERED = { sequence: 1, timeline: 1, gantt: 1, journey: 1, gitgraph: 1, eventmodeling: 1 };

  const modelOf = (d) => {
    if (d.model) return d.model;
    const svg = d.box.querySelector("svg");
    if (!svg || !svg.getBoundingClientRect().width) return null;  // not on screen yet (a hidden slide)
    const role = (svg.getAttribute("aria-roledescription") || "").toLowerCase();
    const model = { svg, role, nodes: new Map(), edges: [], groups: [], auto: null, children: new Map(), owner: new WeakMap() };
    const $ = (sel, root) => [...(root || svg).querySelectorAll(sel)];
    const mark = (el, cls) => { el.classList.add("ex-part", cls); };
    const add = (name, els, label) => {
      els = els.filter(Boolean);
      if (!name || !els.length) return null;
      name = String(name);
      if (!model.nodes.has(name)) model.nodes.set(name, { name, els: [], label: "" });
      const n = model.nodes.get(name);
      els.forEach((el, i) => { n.els.push(el); model.owner.set(el, { node: name }); mark(el, i ? "ex-label" : "ex-node"); el.classList.add("ex-hit"); });
      if (!n.label) n.label = label || words(els.find((el) => words(el)) || els[0]);
      return n;
    };
    const group = (name, els, label) => { const g = add(name, els, label); if (g && !g.group) { g.group = true; model.groups.push(g); } return g; };
    const link = (els, from, to) => {
      els = els.filter(Boolean);
      const edge = { from, to, els };
      model.edges.push(edge);
      els.forEach((el, i) => { model.owner.set(el, { edge }); mark(el, i ? "ex-label" : "ex-link"); el.classList.add("ex-hit"); });
      return edge;
    };
    const rectOf = (n) => n.els[0].getBoundingClientRect();
    // Lines and arrows: each end goes to the nearest part that isn't a group.
    const linkByPosition = (els) => {
      const boxes = [...model.nodes.values()].filter((n) => !n.group).map((n) => ({ name: n.name, rect: rectOf(n) }));
      const near = (pt) => boxes.reduce((best, b) => { const dist = distance(pt, b.rect); return dist < best.dist ? { name: b.name, dist } : best; },
        { name: null, dist: Infinity }).name;
      els.forEach((el) => {
        const extra = Array.isArray(el) ? el.slice(1) : [];
        const main = Array.isArray(el) ? el[0] : el;
        const e = endsOf(main);
        link([main, ...extra], e ? near(e[0]) : null, e ? near(e[1]) : null);
      });
    };
    // Groups hold the parts whose centre is inside them (subgraphs, lanes, columns, domains).
    const fillGroups = () => model.groups.forEach((g) => {
      if (g.contains) return;
      const r = rectOf(g);
      g.contains = [...model.nodes.values()].filter((n) => !n.group && n !== g && inside(centre(rectOf(n)), r)).map((n) => n.name);
    });
    const order = (names, caption) => { model.auto = names.map((name) => ({ focus: { nodes: [name] }, caption: caption(model.nodes.get(name)) })); };
    const byX = (names) => names.sort((a, b) => rectOf(model.nodes.get(a)).left - rectOf(model.nodes.get(b)).left);

    if (role.startsWith("sequence")) {
      $('[data-et="participant"][data-id], [data-et="life-line"][data-id]').forEach((el) => add(el.dataset.id, [el]));
      // The bottom row of participant boxes is a loose rect and label: match them to participants by label.
      const byLabel = new Map([...model.nodes.values()].map((n) => [n.label, n.name]));
      $("text.actor").forEach((text) => {
        if (text.closest('[data-et="participant"]')) return;
        const name = byLabel.get(words(text));
        const rect = text.previousElementSibling;
        if (name) add(name, [text].concat(rect && rect.classList.contains("actor") ? [rect] : []));
      });
      const texts = $(".messageText");
      $('[data-et="message"]').forEach((line, i) => { const e = link([line, texts[i]], line.dataset.from, line.dataset.to); e.text = words(texts[i]); });
      model.auto = model.edges.map((e) => ({ focus: { nodes: [e.from, e.to], edges: [e] }, caption: e.from + " → " + e.to + ": " + e.text }));
    } else if (role === "timeline") {
      // One step per event, shown with its period: stepping by period hid the milestones when an agent
      // grouped several under a period of its own (Kit round 1, prompt S: 6 milestones in 4 quarters).
      const periods = [];
      let current = null, key = null;
      $("g.timeline-node").forEach((g) => {
        const k = ((g.getAttribute("class") || "").match(/section-(-?\d+)/) || [])[1];
        if (!current || key !== k) { key = k; current = add(words(g), [g]); if (current) { current.events = []; periods.push(current); } }
        else if (current) { const ev = add(current.name + " · " + words(g), [g], words(g)); if (ev) current.events.push(ev); }
      });
      model.auto = periods.flatMap((p) => p.events.length
        ? p.events.map((ev) => ({ focus: { nodes: [p.name, ev.name] }, caption: p.label + ": " + ev.label }))
        : [{ focus: { nodes: [p.name] }, caption: p.label }]);
    } else if (role === "gantt") {
      $("rect.task[id]").forEach((r) => {
        const id = r.id.startsWith(d.renderId + "-") ? r.id.slice(d.renderId.length + 1) : r.id;
        add(id, [r, svg.getElementById(r.id + "-text")]);
      });
      order(byX([...model.nodes.keys()]), (n) => n.label);
    } else if (role === "journey") {
      const sections = [];
      const once = (s) => (s.length % 2 === 0 && s.slice(0, s.length / 2) === s.slice(s.length / 2) ? s.slice(0, s.length / 2) : s);
      $("rect.journey-section").forEach((r) => { const t = r.nextElementSibling, name = once(words(t)); sections.push(group("section: " + name, [r, t], name)); });
      let task = null;
      $("line.task-line, circle.face, path.mouth, rect.task, circle[class^=actor], text.task").forEach((el) => {
        if (el.matches("line.task-line")) { task = [el]; return; }
        if (!task) return;  // the legend's actor dots come before the first task
        task.push(el);
        if (el.matches("text.task")) {
          const name = once(words(el));
          add(name, [task.find((t) => t.matches("rect.task")) || el, ...task.filter((t) => !t.matches("rect.task"))], name);
          task = null;
        }
      });
      const tasks = [...model.nodes.values()].filter((n) => !n.group);
      sections.filter(Boolean).forEach((s) => {
        const r = rectOf(s);
        s.contains = tasks.filter((t) => { const c = centre(rectOf(t)); return c.x >= r.left && c.x <= r.right; }).map((t) => t.name);
      });
      order(tasks.map((t) => t.name), (n) => { const s = sections.find((g) => g && g.contains.includes(n.name)); return (s ? s.label + ": " : "") + n.label; });
    } else if (role === "gitgraph") {
      const branchName = {};
      $("g.branchLabel").forEach((g) => {
        const label = g.querySelector('[class*="branch-label"]');
        const i = (((label && label.getAttribute("class")) || "").match(/branch-label(\d+)/) || [])[1];
        if (i === undefined) return;
        branchName[i] = words(g);
        group("branch: " + words(g), [$("line.branch.branch" + i)[0], g, $("rect.branchLabelBkg.label" + i)[0]], words(g));
      });
      // Commits: each circle in drawing order (a merge draws a second, inner circle: it joins its commit),
      // with the label nearest to it. Custom commit ids end up in the circle's class, so names come from labels.
      const labels = $("text.commit-label").map((t) => ({ t, c: centre(t.getBoundingClientRect()), used: false }));
      const commits = [];
      let last = null;
      $("circle.commit").forEach((c, i) => {
        if (c.classList.contains("commit-merge") && last) { add(last, [c]); return; }
        const p = centre(c.getBoundingClientRect());
        const near = labels.filter((l) => !l.used).reduce((best, l) => { const dist = Math.hypot(l.c.x - p.x, l.c.y - p.y); return dist < best.dist ? { l, dist } : best; },
          { l: null, dist: 90 }).l;
        if (near) near.used = true;
        const text = near && near.t;
        const label = text ? words(text) : "commit " + (commits.length + 1);
        const name = model.nodes.has(label) ? label + " (" + (commits.length + 1) + ")" : label;
        const bkg = text && text.previousElementSibling && text.previousElementSibling.matches("rect.commit-label-bkg") ? text.previousElementSibling : null;
        const n = add(name, [c, text, bkg], label);
        n.branch = [...c.classList].map((k) => (k.match(/^commit(\d+)$/) || [])[1]).filter((x) => x !== undefined).pop();
        commits.push(name);
        last = name;
      });
      model.groups.forEach((g) => { const i = Object.keys(branchName).find((k) => "branch: " + branchName[k] === g.name); g.contains = commits.filter((t) => model.nodes.get(t).branch === i); });
      linkByPosition($("path.arrow"));
      order(commits, (n) => "Commit " + n.label + (branchName[n.branch] ? " on " + branchName[n.branch] : ""));
    } else if (role === "architecture") {
      $("g.architecture-service[id]").forEach((g) => add(g.id.replace(d.renderId + "-", "").replace(/^service-/, ""), [g]));
      $("[id*=group-]").filter((el) => el.matches("rect, g")).forEach((r) => group(r.id.replace(d.renderId + "-", "").replace(/^group-/, ""), [r]));
      linkByPosition($("g.architecture-edges path"));
    } else if (role === "packet") {
      $("rect.packetBlock").forEach((r) => {
        const els = [r];
        for (let el = r.nextElementSibling; el && !el.matches("rect.packetBlock"); el = el.nextElementSibling) if (el.matches("text.packetLabel, text.packetByte")) els.push(el);
        add(words(els.find((el) => el.matches(".packetLabel"))) || "field", els);
      });
    } else if (role === "treeview") {
      const items = $("text.treeView-node-label").map((t) => add(words(t), [t]));
      items.forEach((n, i) => {  // a folder holds the items indented under it
        if (!n) return;
        const x = rectOf(n).left, kids = [];
        for (let j = i + 1; j < items.length && items[j] && rectOf(items[j]).left > x + 2; j++) kids.push(items[j].name);
        if (kids.length) model.children.set(n.name, kids);
      });
    } else if (role === "venn") {
      $("g.venn-area").forEach((g) => add(words(g.querySelector("text")) || words(g), [g]));
    } else if (role === "ishikawa") {
      const head = $("g.ishikawa-head-group")[0];
      if (head) add(words(head), [head]);
      $("g.ishikawa-pair").forEach((pair) => {
        const cat = pair.querySelector("g.ishikawa-label-group");
        const causes = [...pair.querySelectorAll("g.ishikawa-sub-group")].map((g) => add(words(g), [g]));
        const g = cat && group(words(cat), [cat, pair.querySelector("line.ishikawa-branch")]);
        if (g) g.contains = causes.filter(Boolean).map((c) => c.name);
      });
    } else if (role === "wardley") {
      $("g.wardley-node").forEach((g) => add(words(g), [g]));
      linkByPosition($("line.wardley-link, line.wardley-trend"));
    } else if (role === "eventmodeling") {
      $("g.em-box").forEach((g) => add(words(g), [g]));
      $("g.em-swimlane").forEach((g) => group("lane: " + words(g), [g], words(g)));
      linkByPosition($("path.em-relation"));
      fillGroups();
      order(byX([...model.nodes.values()].filter((n) => !n.group).map((n) => n.name)), (n) => n.label);
    } else if (role === "cynefin") {
      $("rect.cynefinItem").forEach((r) => add(words(r.nextElementSibling), [r, r.nextElementSibling]));
      const labels = $("text.cynefinDomainLabel");
      $("rect.cynefinDomain").forEach((r) => {
        const box = r.getBoundingClientRect();
        const label = labels.find((t) => inside(centre(t.getBoundingClientRect()), box));
        group(words(label) || "domain", [r, label]);
      });
    } else if (role.startsWith("railroad")) {
      $("g.railroad-terminal, g.railroad-nonterminal").forEach((g) => add(words(g), [g]));
      $("g.railroad-rule").forEach((g) => group(words(g.querySelector(".railroad-rule-name")) || "rule", [g]));
    } else if (svg.querySelector("g.node, g.architecture-service")) {
      // Flowchart, state, class, ER, requirement, mind map, block, kanban, swimlane, use case, agentflow, C4.
      const prefix = d.renderId + "-";
      $("g.node[id], g.cluster[id]").forEach((g) => {
        const id = (g.id.startsWith(prefix) ? g.id.slice(prefix.length) : g.id).replace(/^(flowchart|state|classId|entity|usecase|agentflow)-/, "").replace(/-\d+$/, "");
        if (g.classList.contains("cluster")) group(id, [g]); else add(id, [g]);
      });
      const mind = role === "mindmap";
      $("path[data-edge]").forEach((path) => {
        const id = path.dataset.id || "";
        const inner = id ? svg.querySelector('.edgeLabel [data-id="' + CSS.escape(id) + '"]') : null;
        const els = [path, inner && inner.closest(".edgeLabel")];
        const tree = mind && id.match(/^edge_(\d+)_(\d+)$/);  // a mind map's branches: parent -> child
        if (tree) link(els, "node_" + tree[1], "node_" + tree[2]);
        else linkByPosition([els]);
      });
      if (mind) model.edges.forEach((e) => model.children.set(e.from, (model.children.get(e.from) || []).concat(e.to)));
      if (role === "c4") linkByPosition($("line, path").filter((el) => !el.closest("g.node, defs, marker") && !el.classList.contains("ex-part")));
    } else {
      // Anything else: each innermost group with both a shape and a label is a part, in drawing order.
      const leaves = $("g").filter((g) => g.querySelector("rect, circle, ellipse, polygon, path") && words(g)
        && ![...g.querySelectorAll("g")].some((inner) => inner.querySelector("rect, circle, ellipse, polygon, path") && words(inner)));
      leaves.forEach((g) => add(words(g), [g]));
    }
    fillGroups();
    d.model = model;
    return model;
  };

  // Highlighting: a set of parts and links; the rest fades.
  const partsOf = (model, focus) => {
    const els = [];
    (focus.nodes || []).forEach((name) => { const n = model.nodes.get(name); if (n) els.push(...n.els); });
    (focus.edges || []).forEach((e) => els.push(...e.els));
    return els;
  };
  const paint = (d, on, done) => {
    const model = modelOf(d);
    if (!model) return;
    model.svg.querySelectorAll(".ex-on, .ex-done").forEach((el) => el.classList.remove("ex-on", "ex-done"));
    if (!on) { model.svg.classList.remove("ex-dim"); return; }
    model.svg.classList.add("ex-dim");
    (done || []).forEach((el) => el.classList.add("ex-done"));
    on.forEach((el) => { el.classList.remove("ex-done"); el.classList.add("ex-on"); });
  };
  const descendants = (model, name, seen = new Set()) => {
    (model.children.get(name) || []).forEach((k) => { if (!seen.has(k)) { seen.add(k); descendants(model, k, seen); } });
    return [...seen];
  };
  const around = (model, owner) => {  // what lights up for a hovered or clicked part
    if (owner.edge) return { nodes: [owner.edge.from, owner.edge.to], edges: [owner.edge] };
    if (!owner.node) return {};
    const n = model.nodes.get(owner.node);
    if (n && n.group) {  // a group: everything in it, and the links between those parts
      const names = new Set([n.name, ...(n.contains || [])]);
      return { nodes: [...names], edges: model.edges.filter((e) => names.has(e.from) && names.has(e.to)) };
    }
    const below = descendants(model, owner.node);
    if (below.length) {  // a branch of a tree (mind map, folder): it and everything under it
      const names = new Set([owner.node, ...below]);
      return { nodes: [...names], edges: model.edges.filter((e) => names.has(e.from) && names.has(e.to)) };
    }
    const edges = model.edges.filter((e) => e.from === owner.node || e.to === owner.node);
    return { nodes: [owner.node, ...edges.flatMap((e) => [e.from, e.to])], edges };
  };
  // Targets in a step or in highlight(): a part's id or its label (any case), and arrows written A->B.
  const nameOf = (model, t) => {
    if (model.nodes.has(t)) return t;
    const want = t.toLowerCase();
    for (const n of model.nodes.values()) if (n.label.toLowerCase() === want || n.name.toLowerCase() === want) return n.name;
    return t;
  };
  const resolve = (model, targets) => {
    const focus = { nodes: [], edges: [] };
    for (const t of targets) {
      const arrow = t.split(/\s*-+>?\s*|\s*<-+\s*/).filter(Boolean);
      if (arrow.length === 2 && /-/.test(t) && !model.nodes.has(t)) {
        const [a, b] = arrow.map((x) => nameOf(model, x));
        model.edges.filter((e) => (e.from === a && e.to === b) || (e.from === b && e.to === a))
          .forEach((e) => { focus.edges.push(e); focus.nodes.push(a, b); });
      } else focus.nodes.push(nameOf(model, t));
    }
    return focus;
  };

  // Steps: listed in the diagram, or automatic for types with a natural order (sequence, timeline, Gantt,
  // journey, gitGraph, event modeling). On those, %% step: caption lines only replace the captions.
  const stepsOf = (d) => {
    const model = modelOf(d);
    if (!model || d.extras.off || d.pre.dataset.steps === "off") return [];
    const ordered = model.auto && model.auto.length >= 2 && ORDERED[model.role.replace(/^sequence.*/, "sequence")];
    if (d.extras.steps.length && !ordered)
      return d.extras.steps.map((s) => ({ focus: resolve(model, s.targets), caption: s.caption }));
    // On ordered types every step line is a caption, in order, however the agent wrote it
    // ("%% step: text", "%% step 1: text", "%% step A->B: text"); Kit round 2 lost "%% step 1:" captions.
    const captions = d.extras.captions.length ? d.extras.captions : d.extras.steps.map((s) => s.caption);
    if (ordered) return model.auto.map((s, i) => ({ focus: s.focus, caption: captions[i] || s.caption }));
    return [];
  };
  // Bring what a step lights up into view, with the step controls too when both fit (Kit round 3: on a
  // tall diagram the lit box was above the screen while the user was at the controls below it). A
  // stand-in box over that area is scrolled into view, so the window and any scrolling slide or zoomed
  // diagram around it all move as needed.
  const areaOf = (parts) => {
    const rects = parts.map((el) => el.getBoundingClientRect()).filter((r) => r.width || r.height);
    return rects.length ? { top: Math.min(...rects.map((r) => r.top)), bottom: Math.max(...rects.map((r) => r.bottom)),
                            left: Math.min(...rects.map((r) => r.left)), right: Math.max(...rects.map((r) => r.right)) } : null;
  };
  const reveal = (d, parts) => {
    let area = areaOf(parts);
    if (!area) return;
    if (d.box.classList.contains("zoomed")) {  // first inside the diagram's own scroll area, centring the lit parts
      const b = d.box.getBoundingClientRect();
      if (area.left < b.left || area.right > b.right) d.box.scrollLeft += (area.left + area.right - b.left - b.right) / 2;
      if (area.top < b.top || area.bottom > b.bottom) d.box.scrollTop += (area.top + area.bottom - b.top - b.bottom) / 2;
      area = areaOf(parts);
    }
    const controls = d.stepUi && d.stepUi.root.getBoundingClientRect();
    const view = window.innerHeight || document.documentElement.clientHeight;
    const withControls = controls && Math.max(area.bottom, controls.bottom) - area.top <= view * 0.9;
    const bottom = withControls ? Math.max(area.bottom, controls.bottom) : area.bottom;
    const w = d.wrap.getBoundingClientRect();
    const mark = document.createElement("div");
    mark.style.cssText = "position:absolute;pointer-events:none;visibility:hidden;left:0;width:1px;"
      + "top:" + (area.top - w.top) + "px;height:" + Math.max(1, bottom - area.top) + "px";
    d.wrap.appendChild(mark);
    const still = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
    mark.scrollIntoView({ block: "nearest", inline: "nearest", behavior: still ? "auto" : "smooth" });
    setTimeout(() => mark.remove(), 1500);  // kept until a smooth scroll has finished
  };
  const showStep = (d, index, show) => {
    const steps = d.steps || [];
    if (index > 0) { d.pinned = null; if (d.detail) { d.detail.remove(); d.detail = null; } }
    d.step = Math.max(0, Math.min(index, steps.length));
    const ui = d.stepUi;
    if (d.step === 0) paint(d, null);
    else {
      const model = modelOf(d);
      const done = steps.slice(0, d.step - 1).flatMap((s) => partsOf(model, s.focus));
      const on = partsOf(model, steps[d.step - 1].focus);
      paint(d, on, done);
      if (show) reveal(d, on);
    }
    if (ui) {
      ui.count.textContent = d.step ? "Step " + d.step + " of " + steps.length : steps.length + " steps";
      ui.caption.textContent = d.step ? steps[d.step - 1].caption : "Press Next or Play to go through it step by step.";
      ui.back.disabled = d.step === 0;
      ui.next.disabled = d.step === steps.length;
    }
    emit(d, "step", d.step);
  };
  const stopPlay = (d) => { clearInterval(d.timer); d.timer = 0; if (d.stepUi) d.stepUi.play.textContent = "▶ Play"; };
  const buildSteps = (d) => {
    if (d.stepUi) { d.stepUi.root.remove(); d.stepUi = null; }
    if (d.printList) { d.printList.remove(); d.printList = null; }
    stopPlay(d);
    d.steps = stepsOf(d);
    if (!d.steps.length) return;
    const root = document.createElement("div");
    root.className = "exhibit-diagram-steps";
    const button = (text, label, fn) => { const b = document.createElement("button"); b.type = "button"; b.textContent = text;
      b.setAttribute("aria-label", label); b.addEventListener("click", fn); root.appendChild(b); return b; };
    const ui = { root };
    ui.back = button("‹ Back", "Previous step", () => { stopPlay(d); showStep(d, d.step - 1, true); });
    ui.play = button("▶ Play", "Play the steps", () => {
      if (d.timer) { stopPlay(d); return; }
      if (d.step >= d.steps.length) showStep(d, 0);
      ui.play.textContent = "⏸ Pause";
      showStep(d, d.step + 1, true);
      d.timer = setInterval(() => { if (d.step >= d.steps.length) stopPlay(d); else showStep(d, d.step + 1, true); }, 2200);
    });
    ui.next = button("Next ›", "Next step", () => { stopPlay(d); showStep(d, d.step + 1, true); });
    ui.count = document.createElement("span"); ui.count.className = "count"; root.appendChild(ui.count);
    ui.caption = document.createElement("p"); ui.caption.className = "caption"; ui.caption.setAttribute("aria-live", "polite"); root.appendChild(ui.caption);
    d.stepUi = ui;
    d.wrap.appendChild(root);
    if (d.extras.steps.length) {  // printed and PDF copies list the steps under the diagram
      const list = document.createElement("ol");
      list.className = "exhibit-diagram-print";
      d.steps.forEach((s) => { const li = document.createElement("li"); li.textContent = s.caption; list.appendChild(li); });
      d.wrap.appendChild(list);
      d.printList = list;
    }
    showStep(d, Math.min(d.step || 0, d.steps.length));
  };

  // Details on click.
  const showDetail = (d, name) => {
    if (d.detail) { d.detail.remove(); d.detail = null; }
    const text = name && d.extras.details[name];
    if (!text) return;
    const n = modelOf(d) && modelOf(d).nodes.get(name);
    const panel = document.createElement("div");
    panel.className = "exhibit-diagram-detail";
    panel.setAttribute("role", "note");
    const title = document.createElement("b"); title.textContent = (n && n.label) || name;
    const body = document.createElement("p"); body.textContent = text;
    panel.append(title, body);
    d.wrap.insertBefore(panel, d.stepUi ? d.stepUi.root : null);
    d.detail = panel;
  };

  // Zoom: only offered when the diagram is drawn noticeably smaller than its natural size.
  // A wide diagram is never shrunk until its text is unreadable (Kit round 3: a timeline fitted to the
  // column drew 14 px labels at 7.5 px). It starts at the smallest size whose text is MIN_TEXT px and
  // scrolls sideways; Zoom out still fits the whole width. Printed copies always fit the width.
  const MIN_TEXT = 11;
  const textSize = (svg) => {  // the diagram's usual label size, in its own units
    const sizes = [...svg.querySelectorAll("text, foreignObject span, foreignObject div")]
      .filter((el) => el.textContent.trim() && !el.querySelector("span, div"))
      .map((el) => parseFloat(getComputedStyle(el).fontSize)).filter((v) => v > 0).sort((a, b) => a - b);
    return sizes.length ? sizes[sizes.length >> 1] : 0;
  };
  const buildZoom = (d) => {
    const svg = d.box.querySelector("svg");
    if (d.tools) { d.tools.remove(); d.tools = null; }
    d.box.classList.remove("zoomed");
    if (!svg) return;
    svg.style.width = "";
    const natural = (svg.viewBox && svg.viewBox.baseVal && svg.viewBox.baseVal.width) || parseFloat(svg.style.maxWidth) || 0;
    const room = d.box.clientWidth;
    if (!natural || !room || natural <= room * 1.15) return;
    const fit = room / natural, font = textSize(svg);
    const readable = font ? Math.min(1, MIN_TEXT / font) : 0;
    // 0 = fit the width; a readable size in between when fitting would make the text too small.
    const levels = [0, ...(readable > fit * 1.05 && readable < 1 ? [readable] : []), 1, 1.5, 2];
    let level = readable > fit * 1.05 ? 1 : 0;
    const apply = () => {
      d.box.classList.toggle("zoomed", level > 0);
      svg.style.width = level ? Math.round(natural * levels[level]) + "px" : "";
      out.disabled = level === 0; inn.disabled = level === levels.length - 1;
    };
    const tools = document.createElement("div");
    tools.className = "exhibit-diagram-tools";
    const mk = (text, label, fn) => { const b = document.createElement("button"); b.type = "button"; b.textContent = text;
      b.setAttribute("aria-label", label); b.title = label; b.addEventListener("click", fn); tools.appendChild(b); return b; };
    const out = mk("−", "Zoom out", () => { level = Math.max(0, level - 1); apply(); });
    const inn = mk("+", "Zoom in", () => { level = Math.min(levels.length - 1, level + 1); apply(); });
    d.wrap.insertBefore(tools, d.box);
    d.wrap.style.position = "relative";
    d.tools = tools;
    apply();
  };

  // Events for exhibit.diagram(...).on(...)
  const emit = (d, event, value) => (d.listeners[event] || []).forEach((fn) => { try { fn(value); } catch (err) { console.error("exhibit.diagram:", err); } });

  const wire = (d) => {
    const svg = d.box.querySelector("svg");
    if (!svg) return;
    const ownerOf = (target) => {
      const model = modelOf(d);
      if (!model) return null;
      for (let el = target; el && el !== svg; el = el.parentNode) { const o = model.owner.get(el); if (o) return o; }
      return null;
    };
    svg.addEventListener("pointerover", (e) => {
      if (d.pinned || d.step || d.panning) return;
      const o = ownerOf(e.target);
      const model = modelOf(d);
      if (o && model) paint(d, partsOf(model, around(model, o)));
    });
    svg.addEventListener("pointerleave", () => { if (!d.pinned && !d.step) paint(d, null); });
    svg.addEventListener("click", (e) => {
      if (d.moved) return;
      const o = ownerOf(e.target);
      const model = modelOf(d);
      if (!o || !model) { d.pinned = null; showDetail(d, null); if (d.step) showStep(d, d.step); else paint(d, null); return; }
      if (d.step) { stopPlay(d); d.step = 0; showStep(d, 0); }
      const key = o.node || o.edge;
      d.pinned = d.pinned === key ? null : key;
      paint(d, d.pinned ? partsOf(model, around(model, o)) : null);
      showDetail(d, d.pinned && o.node);
      if (o.node) emit(d, "click", o.node);
    });
    // Drag to move around a zoomed-in diagram.
    d.box.addEventListener("pointerdown", (e) => {
      if (!d.box.classList.contains("zoomed") || e.button !== 0) return;
      const start = { x: e.clientX, y: e.clientY, left: d.box.scrollLeft, top: d.box.scrollTop };
      d.moved = false;
      const move = (ev) => {
        const dx = ev.clientX - start.x, dy = ev.clientY - start.y;
        if (!d.panning && Math.hypot(dx, dy) < 4) return;
        d.panning = d.moved = true;
        d.box.classList.add("panning");
        d.box.scrollLeft = start.left - dx; d.box.scrollTop = start.top - dy;
      };
      const up = () => {
        removeEventListener("pointermove", move); removeEventListener("pointerup", up);
        d.box.classList.remove("panning");
        setTimeout(() => { d.panning = false; d.moved = false; }, 0);
      };
      addEventListener("pointermove", move); addEventListener("pointerup", up);
    });
  };

  let diagrams = null, renders = 0, mermaidReady = null;
  const collect = () => {
    if (diagrams) return diagrams;
    const style = document.createElement("style");
    style.setAttribute("data-exhibit-kit", "diagram");  // a Document page leaves its print rules for paper
    style.textContent = css;
    document.head.appendChild(style);
    diagrams = [...document.querySelectorAll("pre.exhibit-diagram")].map((pre, i) => {
      const wrap = document.createElement("div");
      wrap.className = "exhibit-diagram-wrap";
      const box = document.createElement("div");
      box.className = "exhibit-diagram-box";
      box.setAttribute("role", "img");
      box.setAttribute("aria-label", pre.dataset.name || pre.getAttribute("title") || "Diagram " + (i + 1));
      wrap.appendChild(box);
      pre.after(wrap);
      // A size or offset given to the diagram by hand (the viewer's edit layer writes it on the <pre>, the
      // stored element) shows on the drawing.
      for (const p of ["width", "height", "translate"]) { const v = pre.style.getPropertyValue(p); if (v) wrap.style.setProperty(p, v); }
      if (pre.style.height) wrap.dataset.sized = "";
      pre.exhibitWrap = wrap;  // the Slides view moves the drawing onto a slide and leaves the hidden source behind
      const source = sourceOf(pre);
      const d = { pre, wrap, box, source, extras: extrasOf(source), listeners: {}, step: 0 };
      d.ready = new Promise((resolve) => { d.resolveReady = resolve; });
      return d;
    });
    return diagrams;
  };
  const fail = (d, text) => {
    d.wrap.dataset.state = "failed";  // read by show's render check
    d.box.innerHTML = "";
    const note = document.createElement("div");
    note.className = "exhibit-diagram-error";
    note.textContent = text;
    d.box.appendChild(note);
  };
  const setup = async (list) => {
    const mermaid = await window.__exhibitLoad("mermaid", () => window.mermaid);
    try { if (document.fonts && document.fonts.ready) await document.fonts.ready; } catch (e) {}
    const t = theme(list[0].box);
    mermaid.initialize({
      startOnLoad: false, securityLevel: "strict", suppressErrorRendering: true, deterministicIds: true,
      // Mermaid 12 already lays out with ELK where it can; forcing it breaks mind maps, so neo leaves it unset.
      theme: "base", look: LOOK, ...(LAYOUT === "elk" ? {} : { layout: LAYOUT }), themeVariables: t.vars, fontFamily: t.vars.fontFamily, themeCSS: t.css,
      // The tree view takes its colours from its own settings, not the theme (Mermaid's are black, so a
      // dark page drew black lines and labels).
      treeView: { labelColor: t.fg, lineColor: t.muted, iconColor: t.muted, descriptionColor: t.muted },
      // C4 names its own fonts ("Open Sans", which falls back to bold Arial), not the page's.
      c4: Object.fromEntries(Object.keys(((mermaid.mermaidAPI || {}).defaultConfig || {}).c4 || {})
        .filter((k) => /FontFamily$/.test(k)).map((k) => [k, t.vars.fontFamily])),
      // Blocks are drawn touching, so an arrow between two neighbours had no room to show.
      block: { padding: 24 },
      // A diagram's own settings can't change the look, so every exhibit stays the same.
      secure: ["secure", "securityLevel", "startOnLoad", "maxTextSize", "suppressErrorRendering", "maxEdges",
               "theme", "themeVariables", "themeCSS", "look", "layout", "fontFamily", "darkMode"],
    });
    list.forEach((d) => d.wrap.style.setProperty("--ex-accent", t.accent));
    return mermaid;
  };
  // Mermaid measures labels in a scratch element, by default at the end of <body>. The Slides view hides
  // everything in <body> but its deck, so labels measured 0 and redrawn diagrams came out empty: measure
  // inside the diagram's own wrap instead (mermaid.render's svgContainingElement).
  const drawIn = async (d, mermaid, id, source) => {
    const scratch = document.createElement("div");
    scratch.style.cssText = "position:absolute;left:0;top:0;width:100%;visibility:hidden;pointer-events:none";
    d.wrap.appendChild(scratch);
    try { return await mermaid.render(id, source, scratch); } finally { scratch.remove(); }
  };
  // After drawing: empty space around the drawing is cut off (a C4 diagram kept 150 px for a title it didn't
  // have; a Venn diagram is a fixed 800 × 450 whatever its circles), keeping the drawing's scale, and a title
  // written in quotes loses them (some types keep the quotes: title "Who can do what").
  const tidy = (svg) => {
    svg.querySelectorAll("text[class*=title], text[class*=Title]").forEach((t) => {
      const m = t.textContent.match(/^\s*"(.*)"\s*$/);
      if (m && !t.children.length) t.textContent = m[1];
    });
    const vb = svg.viewBox && svg.viewBox.baseVal;
    let b = null;
    try { b = svg.getBBox(); } catch (e) {}
    if (!vb || !vb.width || !b || !b.width || !b.height) return;  // not on screen yet (a hidden slide)
    const PAD = 8, x = Math.max(vb.x, b.x - PAD), y = Math.max(vb.y, b.y - PAD);
    const w = Math.min(vb.x + vb.width, b.x + b.width + PAD) - x, h = Math.min(vb.y + vb.height, b.y + b.height + PAD) - y;
    if (vb.width - w < 24 && vb.height - h < 24) return;
    // Positions in % are of the drawing area, so they're turned into numbers first (a Venn title is at x="50%").
    // Only at the top level: inside a moved or scaled group the number would be in the group's units, so a
    // drawing with one of those keeps its space.
    const percent = [...svg.querySelectorAll("[x$='%'], [y$='%']")];
    const moved = (el) => { for (let n = el.parentElement; n && n !== svg; n = n.parentElement) if (n.getAttribute("transform")) return true; return false; };
    if (percent.some(moved)) return;
    percent.forEach((el) => {
      if (/%$/.test(el.getAttribute("x") || "")) el.setAttribute("x", vb.x + vb.width * parseFloat(el.getAttribute("x")) / 100);
      if (/%$/.test(el.getAttribute("y") || "")) el.setAttribute("y", vb.y + vb.height * parseFloat(el.getAttribute("y")) / 100);
    });
    svg.setAttribute("viewBox", [x, y, w, h].join(" "));
    if (svg.style.maxWidth) svg.style.maxWidth = w + "px";
    if (svg.getAttribute("height") && !/%/.test(svg.getAttribute("height"))) svg.setAttribute("height", h);
    if (svg.getAttribute("width") && !/%/.test(svg.getAttribute("width"))) svg.setAttribute("width", w);
  };
  const render = async (mermaid, d) => {
    d.model = null; d.pinned = null;
    if (d.detail) { d.detail.remove(); d.detail = null; }
    try {
      d.renderId = "exhibit-diagram-" + (++renders);
      const { svg } = await drawIn(d, mermaid, d.renderId, d.source);
      d.box.innerHTML = svg;
      d.wrap.dataset.state = "drawn";
      const el = d.box.querySelector("svg");
      if (el) { el.setAttribute("aria-hidden", "true"); tidy(el); }  // the box carries the name
      wire(d);
      buildZoom(d);
      buildSteps(d);
      if (d.fitArgs) window.__exhibitDiagramLayout.fit(d.wrap, ...d.fitArgs);  // a view's size survives a redraw (light/dark)
      else if (d.wrap.style.height) window.__exhibitDiagramLayout.refit(d.wrap);
      // A diagram that isn't on screen yet (a later slide) can't be measured: finish when it shows.
      if (!modelOf(d) && window.IntersectionObserver) {
        const watch = new IntersectionObserver((entries) => {
          if (!entries.some((e) => e.isIntersecting) || !modelOf(d)) return;
          watch.disconnect();
          tidy(d.box.querySelector("svg")); buildZoom(d); buildSteps(d);
        });
        watch.observe(d.box);
      }
    } catch (err) {
      if (d.stepUi) { d.stepUi.root.remove(); d.stepUi = null; }
      const message = String((err && err.message) || err).split("\n").slice(0, 4).join("\n");
      fail(d, "This diagram couldn't be drawn:\n" + message);
      console.error("exhibit-diagram:", err);
    }
    d.resolveReady();
  };
  const draw = async () => {
    const list = collect();
    if (!list.length) return;
    let mermaid;
    try { mermaid = await (mermaidReady = setup(list)); }
    catch (err) { list.forEach((d) => { fail(d, "This diagram couldn't be drawn: Mermaid couldn't be downloaded."); d.resolveReady(); }); return; }
    for (const d of list) await render(mermaid, d);
  };

  // exhibit.diagram("#id") -> a handle for the page's own controls (sliders, quizzes, custom steppers).
  host.diagram = (target) => {
    const el = typeof target === "string" ? document.querySelector(target) : target;
    const d = (diagrams || collect()).find((x) => x.pre === el || x.wrap === el || x.box === el);
    if (!d) { console.error("exhibit.diagram: no exhibit-diagram block matches " + target); return Promise.resolve(null); }
    return d.ready.then(() => ({
      get nodes() { const m = modelOf(d); return m ? [...m.nodes.keys()] : []; },
      get steps() { return (d.steps || []).length; },
      get step() { return d.step || 0; },
      highlight(targets, caption) {
        const m = modelOf(d);
        if (!m) return;
        stopPlay(d);
        d.step = 0;
        const list = Array.isArray(targets) ? targets : [targets];
        paint(d, list.length ? partsOf(m, resolve(m, list)) : null);
        d.pinned = list.length ? "api" : null;
        if (caption !== undefined && d.stepUi) d.stepUi.caption.textContent = caption;
      },
      clear() { d.pinned = null; showDetail(d, null); showStep(d, 0); },
      goTo(n) { stopPlay(d); d.pinned = null; showStep(d, n, true); },
      on(event, fn) { (d.listeners[event] = d.listeners[event] || []).push(fn); return this; },
      redraw(text) {
        d.source = dedent(String(text));
        d.extras = extrasOf(d.source);
        d.step = 0;
        return (mermaidReady || Promise.reject(new Error("Mermaid isn't loaded"))).then((m) => render(m, d));
      },
    }));
  };

  // Views lay a diagram out for their own box (0.4.2): a slide is landscape and short, a document page
  // portrait and tall, so a diagram that suits the page can be squeezed to unreadable text in another view.
  // window.__exhibitDiagramLayout, used by the Slides and Document views:
  //   fit(wrap, width, height, {grow, force}): the drawing at the largest size that fits the box (reveal.js's
  //     r-stretch), up to MAX_TEXT labels when grow, else at most its natural size. Returns false and changes
  //     nothing when its text would be under MIN_TEXT, unless force.
  //   orient(wrap, width, height, {grow}): for types with a direction (flowchart, state, class and ER
  //     diagrams), redraws it in the other direction when that fits the box at a clearly larger size, as
  //     Graphviz's ratio and ELK's aspectRatio fit a layout to a page. A promise.
  const MAX_TEXT = 20;
  const naturalOf = (svg) => { const vb = svg && svg.viewBox && svg.viewBox.baseVal; return vb && vb.width && vb.height ? [vb.width, vb.height] : null; };
  const scaleFor = ([w, h], font, width, height, grow) =>
    Math.min(width / w, height / h, grow ? MAX_TEXT / (font || 14) : 1);
  const byWrap = (wrap) => (diagrams || []).find((d) => d.wrap === wrap);
  // The other direction, for the types that have one; null for the rest. Only the diagram's own direction
  // changes, not a subgraph's or a composite state's.
  const flipped = (source) => {
    const lines = source.split("\n");
    const head = lines.findIndex((l) => l.trim() && !/^\s*%%/.test(l));
    if (head < 0) return null;
    const flip = (dir) => (/^(LR|RL)$/i.test(dir) ? "TB" : "LR");
    const flow = lines[head].match(/^(\s*(?:flowchart|graph))(?:\s+(TB|TD|BT|LR|RL))?(.*)$/i);
    if (flow) { lines[head] = flow[1] + " " + flip(flow[2] || "TB") + flow[3]; return lines.join("\n"); }
    if (!/^\s*(stateDiagram(-v2)?|classDiagram(-v2)?|erDiagram)\b/i.test(lines[head])) return null;
    let depth = 0;
    for (let i = head + 1; i < lines.length; i++) {
      const m = depth === 0 && lines[i].match(/^(\s*direction\s+)(TB|TD|BT|LR|RL)\s*$/i);
      if (m) { lines[i] = m[1] + flip(m[2]); return lines.join("\n"); }
      depth += (lines[i].match(/\{/g) || []).length - (lines[i].match(/\}/g) || []).length;
    }
    lines.splice(head + 1, 0, "  direction LR");  // these types default to top to bottom
    return lines.join("\n");
  };
  window.__exhibitDiagramLayout = {
    ready: () => Promise.all(collect().map((d) => d.ready)),
    readable(wrap, width, height, opts = {}) {  // would fit() at this box keep its text readable?
      const d = byWrap(wrap), svg = d && d.box.querySelector("svg"), size = naturalOf(svg);
      if (!size) return false;
      const font = textSize(svg) || 14;
      return font * scaleFor(size, font, width, height, opts.grow) >= MIN_TEXT;
    },
    fit(wrap, width, height, opts = {}) {
      const d = byWrap(wrap), svg = d && d.box.querySelector("svg"), size = naturalOf(svg);
      if (!size || width <= 0 || height <= 0) return false;
      const font = textSize(svg) || 14, scale = scaleFor(size, font, width, height, opts.grow);
      if (font * scale < MIN_TEXT && !opts.force) return false;
      d.fitArgs = [width, height, opts];
      if (d.tools) { d.tools.remove(); d.tools = null; }
      d.box.classList.remove("zoomed");
      svg.style.setProperty("width", Math.floor(size[0] * scale) + "px", "important");
      svg.style.setProperty("height", Math.floor(size[1] * scale) + "px", "important");
      svg.style.setProperty("max-width", "none", "important");
      return true;
    },
    async orient(wrap, width, height, opts = {}) {
      const d = byWrap(wrap), svg = d && d.box.querySelector("svg"), size = naturalOf(svg);
      if (!size || width <= 0 || height <= 0) return false;
      const other = await flippedSize(d);
      if (!other) return false;
      const font = textSize(svg) || 14;
      // Clearly better only: a flip that barely helps isn't worth a layout the author didn't choose.
      if (scaleFor(other.size, font, width, height, opts.grow) < scaleFor(size, font, width, height, opts.grow) * 1.15) return false;
      d.source = other.source;
      await render(await mermaidReady, d);
      return true;
    },
    // A wrap given a height by hand: the drawing fits the room it leaves (an explicit width alone just
    // narrows the column the drawing fits). Called again by the edit layer while the user resizes it.
    refit(wrap) {
      const d = byWrap(wrap), svg = d && d.box.querySelector("svg");
      if (!svg) return false;
      if (!wrap.style.height) {
        if (!d.fitArgs) return false;
        d.fitArgs = null;
        for (const p of ["width", "height", "max-width"]) svg.style.removeProperty(p);
        buildZoom(d);
        return true;
      }
      wrap.style.overflow = "hidden";
      const others = [...wrap.children].filter((k) => k !== d.box && getComputedStyle(k).position !== "absolute")
        .reduce((sum, k) => sum + k.offsetHeight, 0);
      return this.fit(wrap, d.box.clientWidth, Math.max(16, wrap.clientHeight - others - 2), { grow: true, force: true });
    },
    // The label size (px) fit() would give the diagram in this box, as drawn now.
    textAt(wrap, width, height, opts = {}) {
      const d = byWrap(wrap), svg = d && d.box.querySelector("svg"), size = naturalOf(svg);
      if (!size || width <= 0 || height <= 0) return 0;
      const font = textSize(svg) || 14;
      return font * scaleFor(size, font, width, height, opts.grow);
    },
    // The label size (px) the diagram would get in this box, in the better of its two directions; for show's
    // page check, which warns about diagrams no view can show readably. Changes nothing.
    async textIn(wrap, width, height, opts = {}) {
      const d = byWrap(wrap), svg = d && d.box.querySelector("svg"), size = naturalOf(svg);
      if (!size || width <= 0 || height <= 0) return null;
      const font = textSize(svg) || 14, other = await flippedSize(d);
      const best = Math.max(scaleFor(size, font, width, height, opts.grow), other ? scaleFor(other.size, font, width, height, opts.grow) : 0);
      return Math.round(font * best * 10) / 10;
    },
  };
  // The size the diagram would have drawn the other way (drawn off screen and thrown away), or null.
  const flippedSize = async (d) => {
    const other = flipped(d.source);
    if (!other || !mermaidReady) return null;
    try {
      const { svg: text } = await drawIn(d, await mermaidReady, "exhibit-diagram-probe-" + (++renders), other);
      const [, , w, h] = ((text.match(/viewBox="([^"]+)"/) || [])[1] || "").split(/[\s,]+/).map(Number);
      return w > 0 && h > 0 ? { source: other, size: [w, h] } : null;
    } catch (err) { return null; }
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", draw); else draw();
  // Light/dark switches redraw in the new colours, keeping the current step.
  try {
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", async () => {
      if (!diagrams || !diagrams.length || !mermaidReady) return;
      const mermaid = await (mermaidReady = setup(diagrams));
      for (const d of diagrams) { const step = d.step; await render(mermaid, d); if (step) showStep(d, step); }
    });
  } catch (e) {}
})();