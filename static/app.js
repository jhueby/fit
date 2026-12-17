"use strict";
/* Fit dashboard - vanilla JS + SVG, no build step. All untrusted text goes in via textContent. */

const $ = (id) => document.getElementById(id);
const SVGNS = "http://www.w3.org/2000/svg";
const DAY = 86400000;
const state = { days: 90, view: "charts", rows: [], workouts: [], status: null, hover: null,
  ins: null, tags: null, tagDay: null, tagEdit: false };
const charts = [];   // small-multiple registry for the synced crosshair

function el(tag, attrs = {}, kids = []) {
  const n = tag.startsWith("svg:") ? document.createElementNS(SVGNS, tag.slice(4)) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null) continue;
    if (k === "text") n.textContent = v;
    else if (k === "class") n.setAttribute("class", v);
    else if (k === "style" && typeof v === "object") Object.assign(n.style, v);
    else n.setAttribute(k, v);
  }
  for (const k of [].concat(kids)) if (k != null) n.append(k.nodeType ? k : document.createTextNode(k));
  return n;
}
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/* ---------------- formatting ---------------- */
const fmtN = (v, d = 0) => v == null || isNaN(v) ? "–" : Number(v).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });
const parseDay = (s) => new Date(s + "T12:00:00");
const isoDay = (d) => d.toISOString().slice(0, 10);
function fmtDate(s, long) {
  const d = parseDay(s);
  return d.toLocaleDateString(undefined, long ? { weekday: "short", month: "short", day: "numeric", year: "numeric" } : { month: "short", day: "numeric" });
}
function fmtDur(ms) {
  if (ms == null) return "–";
  const m = Math.round(ms / 60000);
  return Math.floor(m / 60) + "h " + String(m % 60).padStart(2, "0") + "m";
}
function ago(iso) {
  if (!iso) return "never";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 90) return "just now";
  if (s < 5400) return Math.round(s / 60) + " min ago";
  if (s < 129600) return Math.round(s / 3600) + " h ago";
  return Math.round(s / 86400) + " days ago";
}

/* ---------------- metrics ---------------- */
const METRICS = [
  { key: "recovery", label: "Recovery", unit: "%", d: 0, good: "up" },
  { key: "hrv", label: "Heart rate variability", short: "HRV", unit: "ms", d: 0, good: "up" },
  { key: "rhr", label: "Resting heart rate", short: "Resting HR", unit: "bpm", d: 0, good: "down" },
  { key: "sleepH", label: "Sleep", unit: "h", d: 1, good: "up" },
  { key: "strain", label: "Strain", unit: "", d: 1, good: null },
  { key: "resp_rate", label: "Respiratory rate", short: "Resp. rate", unit: "rpm", d: 1, good: "down" },
  { key: "skin_temp", label: "Skin temperature", short: "Skin temp", unit: "°C", d: 1, good: null, bad: "up" },
  { key: "spo2", label: "Blood oxygen", short: "SpO₂", unit: "%", d: 1, good: "up" },
];
const SIGNALS = [
  { key: "rhr", bad: "up" }, { key: "hrv", bad: "down" }, { key: "resp_rate", bad: "up" },
  { key: "skin_temp", bad: "up" }, { key: "spo2", bad: "down" },
];
const metric = (k) => METRICS.find((m) => m.key === k);

function enrich(rows) {
  for (const r of rows) {
    r.sleepH = r.light_ms == null ? null : (r.light_ms + r.deep_ms + r.rem_ms) / 3600000;
  }
  // rolling baseline: mean/sd of the 30 calendar days BEFORE each day (needs >= 7 values)
  const byDay = new Map(rows.map((r) => [r.day, r]));
  for (const m of METRICS) {
    for (const r of rows) {
      const t = parseDay(r.day).getTime();
      const vals = [];
      for (let i = 1; i <= 30; i++) {
        const p = byDay.get(isoDay(new Date(t - i * DAY)));
        if (p && p[m.key] != null) vals.push(p[m.key]);
      }
      if (vals.length >= 7) {
        const mean = vals.reduce((a, b) => a + b, 0) / vals.length;
        const sd = Math.sqrt(vals.reduce((a, b) => a + (b - mean) ** 2, 0) / (vals.length - 1)) || 0;
        r["_b_" + m.key] = { mean, sd, n: vals.length };
      }
    }
  }
  return rows;
}

function windowRows() {
  if (!state.days) return state.rows;
  const cut = isoDay(new Date(Date.now() - state.days * DAY));
  return state.rows.filter((r) => r.day >= cut);
}
function latestWith(key) {
  for (let i = state.rows.length - 1; i >= 0; i--) if (state.rows[i][key] != null) return state.rows[i];
  return null;
}

/* ---------------- today ---------------- */
function recoveryStatus(v) {
  if (v == null) return null;
  if (v >= 67) return { label: "High", color: css("--good") };
  if (v >= 34) return { label: "Medium", color: css("--warning") };
  return { label: "Low", color: css("--critical") };
}

function renderToday() {
  const hero = $("hero"), tiles = $("tiles");
  hero.replaceChildren(); tiles.replaceChildren();
  const r = latestWith("recovery");
  if (!r) { hero.append(el("div", { class: "label", text: "No scored recovery yet" })); }
  else {
    const st = recoveryStatus(r.recovery);
    const R = 52, C = 2 * Math.PI * R;
    const arc = el("svg:circle", { class: "arc", cx: 60, cy: 60, r: R, stroke: st.color, "stroke-dasharray": C, "stroke-dashoffset": C });
    const ring = el("div", { class: "ring", role: "img", "aria-label": `Recovery ${fmtN(r.recovery)} percent, ${st.label.toLowerCase()}` }, [
      el("svg:svg", { viewBox: "0 0 120 120" }, [el("svg:circle", { class: "track", cx: 60, cy: 60, r: R, stroke: st.color }), arc]),
      el("div", { class: "num", "aria-hidden": "true" }, [el("span", {}, [fmtN(r.recovery), el("small", { text: "%" })])]),
    ]);
    hero.append(ring, el("div", { class: "meta" }, [
      el("div", { class: "label", text: "Recovery · " + fmtDate(r.day, true) }),
      el("div", { class: "pill" }, [el("i", { style: { background: st.color } }), st.label + " recovery" + (r.calibrating ? " (calibrating)" : "")]),
      r.provisional ? el("div", { class: "muted small", text: "WHOOP is still scoring this day" }) : null,
    ]));
    requestAnimationFrame(() => requestAnimationFrame(() => arc.setAttribute("stroke-dashoffset", String(C * (1 - Math.max(0, Math.min(100, r.recovery)) / 100)))));
  }
  const sleepRow = latestWith("sleepH");
  const strainRow = latestWith("strain");
  const items = [
    ["hrv", r], ["rhr", r], ["sleepH", sleepRow], ["strain", strainRow], ["resp_rate", sleepRow],
    ["skin_temp", r], ["spo2", r],
  ];
  for (const [k, row] of items) {
    if (!row || row[k] == null) continue;
    const m = metric(k);
    const tile = el("div", { class: "tile" }, [
      el("div", { class: "label", text: m.short || m.label }),
      el("div", { class: "value" }, [fmtN(row[k], m.d), m.unit ? el("small", { text: " " + m.unit }) : null]),
    ]);
    const b = row["_b_" + k];
    if (b) {
      const diff = row[k] - b.mean;
      const up = diff >= 0;
      let cls = "";
      if (m.good) cls = (up === (m.good === "up")) ? "good" : "bad";
      if (Math.abs(diff) < Math.max(b.sd * 0.25, Math.pow(10, -m.d))) cls = "";
      tile.append(el("div", { class: "delta" }, [
        el("b", { class: cls, text: (up ? "▲ +" : "▼ −") + fmtN(Math.abs(diff), m.d) + (m.unit ? " " + m.unit : "") }),
        " vs 30-day avg",
      ]));
    } else if (k === "sleepH" && row.performance != null) {
      tile.append(el("div", { class: "delta", text: fmtN(row.performance) + "% of sleep need" }));
    }
    if (k === "sleepH" && row.performance != null && b) {
      tile.append(el("div", { class: "delta", text: fmtN(row.performance) + "% of sleep need" }));
    }
    tiles.append(tile);
  }
}

/* ---------------- body signals ---------------- */
function renderSignals() {
  const box = $("signals");
  box.replaceChildren();
  const r = latestWith("recovery");
  if (!r) { box.append(el("p", { class: "muted", text: "Waiting for scored data." })); return; }
  const items = [];
  for (const s of SIGNALS) {
    const v = r[s.key], b = r["_b_" + s.key];
    if (v == null || !b || !b.sd) continue;
    const z = (v - b.mean) / b.sd;
    const off = s.bad === "up" ? z >= 1.5 : z <= -1.5;
    items.push({ ...s, v, b, z, off });
  }
  if (!items.length) { box.append(el("p", { class: "muted", text: "Need at least 7 days of history to know your normal range." })); return; }
  const nOff = items.filter((i) => i.off).length;
  let icon, color, title, note;
  if (nOff <= 1) {
    icon = "✓"; color = css("--good");
    title = nOff ? "1 signal outside your normal range" : "Everything within your normal range";
    note = nOff ? "One signal on its own is usually noise." : "Nothing unusual last night.";
  } else if (nOff === 2) {
    icon = "!"; color = css("--warning"); title = "Watch: 2 signals off";
    note = "Worth taking it easier today and checking again tomorrow.";
  } else {
    icon = "!!"; color = css("--serious"); title = nOff + " signals off at once";
    note = "Your body is under extra load - illness, hard training, alcohol or poor sleep. Consider a rest day.";
  }
  box.append(el("div", { class: "verdict" }, [
    el("span", { class: "icon", style: { background: color }, text: icon, "aria-hidden": "true" }),
    el("div", {}, [el("strong", { text: title }), el("div", { class: "muted", text: note + " (" + fmtDate(r.day, true) + ")" })]),
  ]));
  const grid = el("div", { class: "signals" });
  for (const it of items) {
    const m = metric(it.key);
    const lo = it.b.mean - 4 * it.b.sd, hi = it.b.mean + 4 * it.b.sd;
    const pos = (x) => Math.max(0, Math.min(100, ((x - lo) / (hi - lo)) * 100));
    const nLo = it.b.mean - 1.5 * it.b.sd, nHi = it.b.mean + 1.5 * it.b.sd;
    grid.append(el("div", { class: "signal" + (it.off ? " off" : ""), "aria-label": `${m.label} ${fmtN(it.v, m.d)} ${m.unit}, normal ${fmtN(nLo, m.d)} to ${fmtN(nHi, m.d)}${it.off ? ", outside normal" : ""}` }, [
      el("div", { class: "name" }, [el("span", { text: m.label }), el("span", { text: it.off ? "Outside normal" : "Normal" })]),
      el("div", { class: "v" }, [fmtN(it.v, m.d) + " " + m.unit, el("span", { class: "muted", style: { fontSize: "12px", fontWeight: 400 }, text: `  normal ${fmtN(nLo, m.d)}–${fmtN(nHi, m.d)}` })]),
      el("div", { class: "meter" }, [
        el("span", { class: "nrm", style: { left: pos(nLo) + "%", width: (pos(nHi) - pos(nLo)) + "%" } }),
        el("span", { class: "dot", style: { left: pos(it.v) + "%" } }),
      ]),
    ]));
  }
  box.append(grid);
}

/* ---------------- chart helpers ---------------- */
function niceTicks(lo, hi, count = 4) {
  if (lo === hi) { lo -= 1; hi += 1; }
  const span = hi - lo, step0 = span / count, mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const step = [1, 2, 2.5, 5, 10].map((s) => s * mag).find((s) => span / s <= count) || 10 * mag;
  const t0 = Math.floor(lo / step) * step, out = [];
  for (let t = t0; t <= hi + step * 0.001; t += step) out.push(+t.toFixed(10));
  if (out[out.length - 1] < hi) out.push(out[out.length - 1] + step);
  return out;
}
function dateTicks(dates, width) {
  const n = Math.max(2, Math.min(6, Math.floor(width / 80)));
  if (dates.length <= n) return dates.map((_, i) => i);
  const out = [];
  for (let i = 0; i < n; i++) out.push(Math.round((i * (dates.length - 1)) / (n - 1)));
  return out;
}
function dateLabel(s, spanDays) {
  const d = parseDay(s);
  if (spanDays > 400) return d.toLocaleDateString(undefined, { month: "short", year: "2-digit" });
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
function dateAxis(rows) {
  // continuous calendar from first to last row (gaps stay gaps)
  if (!rows.length) return [];
  const out = [], t1 = parseDay(rows[rows.length - 1].day).getTime();
  for (let t = parseDay(rows[0].day).getTime(); t <= t1; t += DAY) out.push(isoDay(new Date(t)));
  return out;
}

/* ---------------- small multiples ---------------- */
function renderMultiples() {
  const box = $("multiples");
  box.replaceChildren();
  charts.length = 0;
  const rows = windowRows();
  const dates = dateAxis(rows);
  const byDay = new Map(rows.map((r) => [r.day, r]));
  for (const m of METRICS) {
    if (!rows.some((r) => r[m.key] != null)) continue;
    const wrap = el("div", { class: "chart", tabindex: "0", "aria-label": m.label + " trend; arrow keys move between days" });
    const last = [...rows].reverse().find((r) => r[m.key] != null);
    wrap.append(el("h3", {}, [el("span", { text: m.label + (m.unit ? " (" + m.unit + ")" : "") }),
      el("span", { class: "last", text: last ? "latest " + fmtN(last[m.key], m.d) : "" })]));
    box.append(wrap);
    charts.push(drawLine(wrap, m, dates, byDay));
  }
}

function drawLine(wrap, m, dates, byDay) {
  const W = Math.max(260, wrap.clientWidth), H = 150, ml = 38, mr = 10, mt = 10, mb = 22;
  const pw = W - ml - mr, ph = H - mt - mb;
  const vals = [], band = [];
  dates.forEach((d) => {
    const r = byDay.get(d);
    const v = r ? r[m.key] : null;
    const b = r ? r["_b_" + m.key] : null;
    vals.push(v);
    band.push(b && b.sd ? [b.mean - b.sd, b.mean + b.sd] : null);
  });
  let lo = Infinity, hi = -Infinity;
  vals.forEach((v) => { if (v != null) { lo = Math.min(lo, v); hi = Math.max(hi, v); } });
  band.forEach((b) => { if (b) { lo = Math.min(lo, b[0]); hi = Math.max(hi, b[1]); } });
  const ticks = niceTicks(lo, hi, 3);
  const y0 = ticks[0], y1 = ticks[ticks.length - 1];
  const x = (i) => ml + (dates.length <= 1 ? pw / 2 : (i * pw) / (dates.length - 1));
  const y = (v) => mt + ph - ((v - y0) / (y1 - y0 || 1)) * ph;

  const svg = el("svg:svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": m.label });
  for (const t of ticks) {
    svg.append(el("svg:line", { x1: ml, x2: W - mr, y1: y(t), y2: y(t), stroke: css("--grid"), "stroke-width": 1 }));
    svg.append(el("svg:text", { x: ml - 6, y: y(t) + 3.5, "text-anchor": "end", text: fmtN(t, Math.abs(t) < 10 && t % 1 ? 1 : 0) }));
  }
  const span = dates.length;
  for (const i of dateTicks(dates, pw)) {
    svg.append(el("svg:text", { x: x(i), y: H - 6, "text-anchor": i === 0 ? "start" : i === dates.length - 1 ? "end" : "middle", text: dateLabel(dates[i], span) }));
  }
  // normal band (breaks on gaps)
  let seg = [];
  const flushBand = () => {
    if (seg.length > 1) {
      const top = seg.map(([i, b]) => `${x(i)},${y(b[1])}`).join(" L");
      const bot = seg.slice().reverse().map(([i, b]) => `${x(i)},${y(b[0])}`).join(" L");
      svg.append(el("svg:path", { d: `M${top} L${bot} Z`, fill: css("--band") }));
    }
    seg = [];
  };
  band.forEach((b, i) => { if (b) seg.push([i, b]); else flushBand(); });
  flushBand();
  // daily line (breaks on gaps; isolated points get a dot)
  let d = "", run = 0;
  vals.forEach((v, i) => {
    if (v == null) { run = 0; return; }
    d += (run ? " L" : " M") + x(i) + "," + y(v); run++;
    const prevNull = i === 0 || vals[i - 1] == null, nextNull = i === vals.length - 1 || vals[i + 1] == null;
    if (prevNull && nextNull) svg.append(el("svg:circle", { cx: x(i), cy: y(v), r: 2.5, fill: css("--s1") }));
  });
  svg.append(el("svg:path", { d, fill: "none", stroke: css("--s1"), "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
  // end dot with surface ring
  const li = vals.map((v, i) => (v == null ? -1 : i)).filter((i) => i >= 0).pop();
  if (li != null) svg.append(el("svg:circle", { cx: x(li), cy: y(vals[li]), r: 4, fill: css("--s1"), stroke: css("--surface"), "stroke-width": 2 }));
  // crosshair layer
  const hair = el("svg:line", { y1: mt, y2: mt + ph, stroke: css("--axis"), "stroke-width": 1, visibility: "hidden" });
  const dot = el("svg:circle", { r: 4, fill: css("--s1"), stroke: css("--surface"), "stroke-width": 2, visibility: "hidden" });
  const hit = el("svg:rect", { x: ml, y: mt, width: pw, height: ph, fill: "transparent" });
  svg.append(hair, dot, hit);
  wrap.append(svg);

  const idxAt = (clientX) => {
    const rect = svg.getBoundingClientRect();
    const px = ((clientX - rect.left) / rect.width) * W;
    return Math.max(0, Math.min(dates.length - 1, Math.round(((px - ml) / pw) * (dates.length - 1))));
  };
  // mouse: hover; finger: tap or drag sideways to scrub (touch-action: pan-y keeps vertical scrolling)
  const onPoint = (e) => setHover(idxAt(e.clientX), e.clientX, e.clientY, e.pointerType);
  hit.addEventListener("pointerdown", onPoint);
  hit.addEventListener("pointermove", onPoint);
  hit.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") setHover(null); });
  wrap.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    const cur = state.hover == null ? dates.length - 1 : state.hover + (e.key === "ArrowLeft" ? -1 : 1);
    const i = Math.max(0, Math.min(dates.length - 1, cur));
    const r = svg.getBoundingClientRect();
    setHover(i, r.left + (x(i) / W) * r.width, r.top + 20);
  });
  wrap.addEventListener("blur", () => setHover(null));
  return {
    dates,
    show(i) {
      if (i == null) { hair.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); return; }
      hair.setAttribute("x1", x(i)); hair.setAttribute("x2", x(i)); hair.setAttribute("visibility", "visible");
      if (vals[i] != null) { dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(vals[i])); dot.setAttribute("visibility", "visible"); }
      else dot.setAttribute("visibility", "hidden");
    },
  };
}

function setHover(i, cx, cy, ptr) {
  state.hover = i;
  charts.forEach((c) => c.show(i));
  const tip = $("tip");
  if (i == null || !charts.length) { tip.style.display = "none"; return; }
  const day = charts[0].dates[i];
  const r = state.rows.find((x) => x.day === day);
  tip.replaceChildren(el("div", { class: "d", text: fmtDate(day, true) + (r && r.provisional ? " · provisional" : "") }));
  for (const m of METRICS) {
    if (!state.rows.some((x) => x[m.key] != null)) continue;
    const v = r ? r[m.key] : null;
    tip.append(el("div", { class: "row" }, [el("span", { class: "k", text: m.short || m.label }),
      el("b", { text: v == null ? "–" : fmtN(v, m.d) + (m.unit ? " " + m.unit : "") })]));
  }
  placeTip(tip, cx, cy, ptr);
}
function placeTip(tip, cx, cy, ptr) {
  tip.style.display = "block";
  const w = tip.offsetWidth, h = tip.offsetHeight;
  let left, top;
  if (ptr === "touch" || ptr === "pen") {          // keep it clear of the finger: centred above the touch point
    left = cx - w / 2;
    top = cy - h - 28;
    if (top < 8) top = cy + 36;
  } else {
    left = cx + 16; top = cy + 12;
    if (left + w > window.innerWidth - 8) left = cx - w - 16;
  }
  if (left + w > window.innerWidth - 8) left = window.innerWidth - w - 8;
  if (top + h > window.innerHeight - 8) top = window.innerHeight - h - 8;
  tip.style.left = Math.max(8, left) + "px";
  tip.style.top = Math.max(8, top) + "px";
}
// a tap outside any chart dismisses a touch tooltip
document.addEventListener("pointerdown", (e) => {
  if (!e.target.closest || e.target.closest(".chart, #sleepChart")) return;
  if (state.hover != null) setHover(null);
  $("tip").style.display = "none";
  document.querySelectorAll("#sleepChart g").forEach((g) => g.setAttribute("opacity", 1));
});

/* ---------------- sleep stages (stacked columns) ---------------- */
const STAGES = [ // bottom -> top, fixed categorical order (validated adjacent pairs)
  { key: "deep_ms", label: "Deep (slow wave)", color: "--s1" },
  { key: "rem_ms", label: "REM", color: "--s2" },
  { key: "light_ms", label: "Light", color: "--s3" },
  { key: "awake_ms", label: "Awake", color: "--s4" },
];
function renderSleep() {
  const legend = $("sleepLegend");
  legend.replaceChildren(...STAGES.map((s) => el("span", {}, [el("i", { class: "k-rect", style: { background: css(s.color) } }), s.label])));
  const wrap = $("sleepChart");
  wrap.replaceChildren();
  const rows = windowRows();
  const dates = dateAxis(rows);
  const byDay = new Map(rows.map((r) => [r.day, r]));
  const W = Math.max(280, wrap.clientWidth), H = 200, ml = 38, mr = 10, mt = 10, mb = 22;
  const pw = W - ml - mr, ph = H - mt - mb;
  let max = 0;
  rows.forEach((r) => { if (r.in_bed_ms) max = Math.max(max, STAGES.reduce((a, s) => a + (r[s.key] || 0), 0) / 3600000); });
  const ticks = niceTicks(0, Math.max(max, 1), 4), ymax = ticks[ticks.length - 1];
  const y = (h) => mt + ph - (h / ymax) * ph;
  const band = pw / Math.max(1, dates.length);
  const barW = Math.min(24, band >= 4 ? band - 2 : band);
  const gap = barW >= 4 ? 2 : 0;
  const svg = el("svg:svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": "Sleep stages per night" });
  for (const t of ticks) {
    svg.append(el("svg:line", { x1: ml, x2: W - mr, y1: y(t), y2: y(t), stroke: css("--grid"), "stroke-width": 1 }));
    svg.append(el("svg:text", { x: ml - 6, y: y(t) + 3.5, "text-anchor": "end", text: t + "h" }));
  }
  for (const i of dateTicks(dates, pw)) {
    svg.append(el("svg:text", { x: ml + band * (i + 0.5), y: H - 6, "text-anchor": i === 0 ? "start" : i === dates.length - 1 ? "end" : "middle", text: dateLabel(dates[i], dates.length) }));
  }
  const cols = [];
  dates.forEach((d, i) => {
    const r = byDay.get(d);
    if (!r || r.in_bed_ms == null) return;
    const g = el("svg:g", {});
    const cx = ml + band * i + (band - barW) / 2;
    let acc = 0;
    const segs = STAGES.map((s) => ({ s, h: (r[s.key] || 0) / 3600000 })).filter((p) => p.h > 0);
    segs.forEach((p, j) => {
      const yTop = y(acc + p.h), yBot = y(acc) - (j > 0 ? gap : 0);
      const hgt = Math.max(0, yBot - yTop);
      acc += p.h;
      if (hgt <= 0) return;
      const fill = css(p.s.color);
      if (j === segs.length - 1) {   // rounded data-end, square at the baseline
        const rr = Math.min(4, barW / 2, hgt);
        g.append(el("svg:path", { fill, d: `M${cx},${yBot} V${yTop + rr} Q${cx},${yTop} ${cx + rr},${yTop} H${cx + barW - rr} Q${cx + barW},${yTop} ${cx + barW},${yTop + rr} V${yBot} Z` }));
      } else {
        g.append(el("svg:rect", { x: cx, y: yTop, width: barW, height: hgt, fill }));
      }
    });
    const hit = el("svg:rect", { x: ml + band * i, y: mt, width: band, height: ph, fill: "transparent" });
    const onPoint = (e) => sleepTip(i, e.clientX, e.clientY, e.pointerType);
    hit.addEventListener("pointerdown", onPoint);
    hit.addEventListener("pointermove", onPoint);
    hit.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") sleepTip(null); });
    g.append(hit);
    svg.append(g);
    cols.push({ i, g, r });
  });
  wrap.append(svg);
  let cur = null;
  function sleepTip(i, cx, cy, ptr) {
    cur = i;
    cols.forEach((c) => c.g.setAttribute("opacity", i == null || c.i === i ? 1 : 0.45));
    const tip = $("tip");
    const c = cols.find((k) => k.i === i);
    if (!c) { tip.style.display = "none"; return; }
    const r = c.r;
    tip.replaceChildren(el("div", { class: "d", text: fmtDate(r.day, true) }));
    for (const s of [...STAGES].reverse()) {
      tip.append(el("div", { class: "row" }, [el("span", { class: "k" }, [el("i", { style: { background: css(s.color) } }), s.label]), el("b", { text: fmtDur(r[s.key]) })]));
    }
    tip.append(el("div", { class: "row" }, [el("span", { class: "k", text: "Asleep" }), el("b", { text: fmtDur(r.light_ms + r.deep_ms + r.rem_ms) })]));
    if (r.performance != null) tip.append(el("div", { class: "row" }, [el("span", { class: "k", text: "Of sleep need" }), el("b", { text: fmtN(r.performance) + "%" })]));
    placeTip(tip, cx, cy, ptr);
  }
  wrap.onkeydown = (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight" || !cols.length) return;
    e.preventDefault();
    let k = cols.findIndex((c) => c.i === cur);
    k = k < 0 ? cols.length - 1 : Math.max(0, Math.min(cols.length - 1, k + (e.key === "ArrowLeft" ? -1 : 1)));
    const rect = svg.getBoundingClientRect();
    sleepTip(cols[k].i, rect.left + ((ml + band * (cols[k].i + 0.5)) / W) * rect.width, rect.top + 20);
  };
  wrap.onblur = () => sleepTip(null);
}

/* ---------------- tables ---------------- */
function renderDayTable() {
  const t = $("dayTable");
  const cols = [["day", "Date", (r) => fmtDate(r.day, true) + (r.provisional ? " *" : "")], ["recovery", "Recovery %", (r) => fmtN(r.recovery)],
    ["hrv", "HRV ms", (r) => fmtN(r.hrv)], ["rhr", "RHR bpm", (r) => fmtN(r.rhr)],
    ["sleepH", "Asleep", (r) => r.sleepH == null ? "–" : fmtDur(r.sleepH * 3600000)],
    ["performance", "Sleep need %", (r) => fmtN(r.performance)], ["deep_ms", "Deep", (r) => fmtDur(r.deep_ms)],
    ["rem_ms", "REM", (r) => fmtDur(r.rem_ms)], ["strain", "Strain", (r) => fmtN(r.strain, 1)],
    ["resp_rate", "Resp rpm", (r) => fmtN(r.resp_rate, 1)], ["skin_temp", "Skin °C", (r) => fmtN(r.skin_temp, 1)],
    ["spo2", "SpO₂ %", (r) => fmtN(r.spo2, 1)], ["workouts", "Workouts", (r) => fmtN(r.workouts)]];
  t.replaceChildren(el("thead", {}, el("tr", {}, cols.map((c) => el("th", { text: c[1] })))));
  const tb = el("tbody");
  [...windowRows()].reverse().forEach((r) => tb.append(el("tr", {}, cols.map((c) => el("td", { text: c[2](r) })))));
  t.append(tb);
  if (!$("tableNote")) t.parentNode.after(el("p", { class: "sub", id: "tableNote", text: "* provisional: WHOOP hasn't finished scoring that day." }));
}
function renderWorkouts() {
  const t = $("workoutTable");
  const cut = state.days ? isoDay(new Date(Date.now() - state.days * DAY)) : "";
  const list = state.workouts.filter((w) => w.day >= cut);
  t.replaceChildren(el("thead", {}, el("tr", {}, ["Date", "Activity", "Duration", "Strain", "Avg HR", "Max HR", "Distance", "Heart-rate zones"].map((h, i) => el("th", { class: i < 2 || i === 7 ? "l" : null, text: h })))));
  const tb = el("tbody");
  if (!list.length) tb.append(el("tr", {}, el("td", { colspan: 8, class: "l muted", text: "No workouts in this range." })));
  for (const w of list) {
    const dur = new Date(w.end) - new Date(w.start);
    const z = [w.z0, w.z1, w.z2, w.z3, w.z4, w.z5].map((v) => v || 0);
    const tot = z.reduce((a, b) => a + b, 0);
    const zones = el("div", { class: "zones", role: "img", "aria-label": z.map((v, i) => `zone ${i} ${Math.round(v / 60000)} min`).join(", ") });
    if (tot) z.forEach((v, i) => { if (v > 0) zones.append(el("i", { style: { flex: String(v / tot), background: css("--z" + i) }, title: `Zone ${i}: ${Math.round(v / 60000)} min` })); });
    tb.append(el("tr", {}, [
      el("td", { text: fmtDate(w.day, true) }), el("td", { class: "l", text: w.sport || "–" }), el("td", { text: fmtDur(dur) }),
      el("td", { text: fmtN(w.strain, 1) }), el("td", { text: fmtN(w.avg_hr) }), el("td", { text: fmtN(w.max_hr) }),
      el("td", { text: w.distance_m ? fmtN(w.distance_m / 1609.344, 2) + " mi" : "–" }), el("td", { class: "l" }, zones),
    ]));
  }
  t.append(tb);
}

/* ---------------- banner ---------------- */
function renderBanner() {
  const h = new Date().getHours();
  const part = h < 5 ? "Good night" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
  const name = state.status && state.status.profile && state.status.profile.first_name;
  $("greet").textContent = part + (name ? ", " + name : "");
  const r = latestWith("recovery"), s = latestWith("sleepH");
  const bits = [];
  if (r) bits.push("Recovery " + fmtN(r.recovery) + "% (" + recoveryStatus(r.recovery).label.toLowerCase() + ")");
  if (r && r.hrv != null) bits.push("HRV " + fmtN(r.hrv) + " ms");
  if (s) bits.push(fmtDur(s.sleepH * 3600000) + " asleep");
  $("summary").textContent = bits.length ? bits.join(" · ") : "Waiting for your first scored night.";
}

/* ---------------- shell ---------------- */
function renderAll() {
  renderBanner();
  renderInsights();
  renderTags();
  renderToday();
  renderSignals();
  const table = state.view === "table";
  $("chartsCard").classList.toggle("hidden", table);
  $("sleepCard").classList.toggle("hidden", table);
  $("tableCard").classList.toggle("hidden", !table);
  if (table) renderDayTable(); else { renderMultiples(); renderSleep(); }
  renderWorkouts();
  document.querySelectorAll("#range button").forEach((b) => b.setAttribute("aria-pressed", String(+b.dataset.days === state.days)));
  document.querySelectorAll("#view button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.view === state.view)));
}

async function getJSON(url) {
  const r = await fetch(url, { credentials: "same-origin" });
  if (!r.ok) throw new Error(url + " " + r.status);
  return r.json();
}

async function loadData() {
  const main = $("main");
  main.classList.add("loading");
  try {
    const fetchDays = state.days ? state.days + 31 : 0;   // 31 extra days so the first visible day has a baseline
    const [rows, workouts, ins] = await Promise.all([getJSON("/api/days?days=" + fetchDays),
      getJSON("/api/workouts?days=" + (state.days || 0)), getJSON("/api/insights").catch(() => null)]);
    state.ins = ins;
    state.rows = enrich(rows);
    state.workouts = workouts;
    renderAll();
  } finally {
    main.classList.remove("loading");
  }
}

let statusTimer = null, wasSyncing = false;
async function loadStatus() {
  clearTimeout(statusTimer);
  let s;
  try { s = await getJSON("/api/status"); } catch (e) { $("status").textContent = "Server unreachable"; statusTimer = setTimeout(loadStatus, 30000); return; }
  state.status = s;
  const st = $("status");
  st.replaceChildren();
  if (!s.connected) {
    $("connect").classList.remove("hidden");
    $("main").classList.add("hidden");
    $("syncBtn").classList.add("hidden"); $("exportBtn").classList.add("hidden");
    $("authErr").textContent = s.auth_error ? "Last attempt failed: " + s.auth_error : (s.configured ? "" : "The server has no WHOOP client credentials yet.");
    return;
  }
  $("connect").classList.add("hidden");
  $("main").classList.remove("hidden");
  $("syncBtn").classList.remove("hidden"); $("exportBtn").classList.remove("hidden");
  $("who").textContent = s.profile && s.profile.first_name ? "· " + s.profile.first_name : "";
  const days = s.counts ? s.counts.cycle : 0;
  st.append(s.syncing ? "Syncing… " + fmtN(days) + " days so far" : "Synced " + ago(s.last_sync) + " · " + fmtN(days) + " days");
  if (s.sync_error) st.append(" · ", el("span", { class: "err", text: "last sync failed" , title: s.sync_error }));
  $("syncBtn").disabled = !!s.syncing;
  if (wasSyncing && !s.syncing) loadData();
  if (s.syncing && !state.rows.length && days) loadData();
  wasSyncing = s.syncing;
  statusTimer = setTimeout(loadStatus, s.syncing ? 4000 : 60000);
}

function init() {
  const saved = JSON.parse(localStorage.getItem("fit.prefs") || "{}");
  if (saved.days != null) state.days = saved.days;
  if (saved.view) state.view = saved.view;
  const save = () => localStorage.setItem("fit.prefs", JSON.stringify({ days: state.days, view: state.view }));
  $("range").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; state.days = +b.dataset.days; save(); loadData(); });
  $("view").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; state.view = b.dataset.view; save(); renderAll(); });
  $("syncBtn").addEventListener("click", async () => {
    $("syncBtn").disabled = true;
    await fetch("/api/sync", { method: "POST", headers: { "X-Fit": "1" } });
    wasSyncing = true;
    setTimeout(loadStatus, 800);
  });
  const qs = new URLSearchParams(location.search);
  if (qs.has("auth")) history.replaceState(null, "", "/");
  let t;
  window.addEventListener("resize", () => { clearTimeout(t); t = setTimeout(() => state.rows.length && renderAll(), 150); });
  window.addEventListener("scroll", () => { $("tip").style.display = "none"; }, { passive: true });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => state.rows.length && renderAll());
  initTags();
  loadStatus().then(() => { if (state.status && state.status.connected) { loadData(); loadTags(); } });
}
document.addEventListener("DOMContentLoaded", init);
