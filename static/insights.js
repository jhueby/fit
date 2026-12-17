"use strict";
/* Fit P0 features: morning verdict + HRV band, sleep debt & regularity, day tags & journal, data health.
   Numbers come from /api/insights (server/analytics.py) so the page and Home Assistant always agree.
   Uses helpers from app.js (el, $, css, fmtN, fmtDate, fmtDur, ago, niceTicks, dateTicks, dateLabel, placeTip, state). */

const LEVEL_LABEL = { push: "Good to push", normal: "Train as normal", easy: "Keep it easy", rest: "Rest day" };
const STATUS_ICON = { good: "✓", warning: "!", serious: "!!", critical: "!!" };
const TONE_VAR = { good: "--good", warn: "--warning", bad: "--critical" };
const pad2 = (n) => String(n).padStart(2, "0");
const localIso = (d) => d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate());
const shiftDay = (s, n) => { const d = parseDay(s); d.setDate(d.getDate() + n); return localIso(d); };

async function postFit(url, body, ctype = "application/json") {
  const r = await fetch(url, {
    method: "POST", credentials: "same-origin",
    headers: { "X-Fit": "1", "Content-Type": ctype },
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
  if (!r.ok) throw new Error(url + " " + r.status);
  return r.json();
}

/* ---------------- mini line chart (own tooltip; used for HRV band + sleep debt) ---------------- */
function miniChart(box, pts, opt) {
  const W = Math.max(260, box.clientWidth || 300), H = opt.height || 130, ml = 34, mr = 10, mt = 8, mb = 22;
  const pw = W - ml - mr, ph = H - mt - mb;
  let lo = opt.zero ? 0 : Infinity, hi = -Infinity;
  for (const p of pts) for (const k of ["y", "lo", "hi", "dot"]) if (p[k] != null) { lo = Math.min(lo, p[k]); hi = Math.max(hi, p[k]); }
  if (!isFinite(hi)) return;
  const ticks = niceTicks(lo, hi, 3), y0 = ticks[0], y1 = ticks[ticks.length - 1];
  const x = (i) => ml + (pts.length <= 1 ? pw / 2 : (i * pw) / (pts.length - 1));
  const y = (v) => mt + ph - ((v - y0) / (y1 - y0 || 1)) * ph;
  const svg = el("svg:svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": opt.label });
  for (const t of ticks) {
    svg.append(el("svg:line", { x1: ml, x2: W - mr, y1: y(t), y2: y(t), stroke: css("--grid"), "stroke-width": 1 }));
    svg.append(el("svg:text", { x: ml - 6, y: y(t) + 3.5, "text-anchor": "end", text: fmtN(t, opt.d && t % 1 ? 1 : 0) }));
  }
  const days = pts.map((p) => p.day);
  for (const i of dateTicks(days, pw)) {
    svg.append(el("svg:text", { x: x(i), y: H - 6, "text-anchor": i === 0 ? "start" : i === days.length - 1 ? "end" : "middle", text: dateLabel(days[i], days.length) }));
  }
  // band
  let seg = [];
  const flush = () => {
    if (seg.length > 1) {
      const top = seg.map((i) => `${x(i)},${y(pts[i].hi)}`).join(" L");
      const bot = seg.slice().reverse().map((i) => `${x(i)},${y(pts[i].lo)}`).join(" L");
      svg.append(el("svg:path", { d: `M${top} L${bot} Z`, fill: css("--band") }));
    }
    seg = [];
  };
  pts.forEach((p, i) => { if (p.lo != null && p.hi != null) seg.push(i); else flush(); });
  flush();
  // nightly dots (secondary)
  pts.forEach((p, i) => { if (p.dot != null) svg.append(el("svg:circle", { cx: x(i), cy: y(p.dot), r: 2, fill: css("--ink-2"), opacity: 0.45 })); });
  // main line
  let d = "", run = 0;
  pts.forEach((p, i) => { if (p.y == null) { run = 0; return; } d += (run ? " L" : " M") + x(i) + "," + y(p.y); run++; });
  svg.append(el("svg:path", { d, fill: "none", stroke: css("--s1"), "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
  const li = pts.map((p, i) => (p.y == null ? -1 : i)).filter((i) => i >= 0).pop();
  if (li != null) svg.append(el("svg:circle", { cx: x(li), cy: y(pts[li].y), r: 4, fill: css("--s1"), stroke: css("--surface"), "stroke-width": 2 }));
  const hair = el("svg:line", { y1: mt, y2: mt + ph, stroke: css("--axis"), "stroke-width": 1, visibility: "hidden" });
  const dot = el("svg:circle", { r: 4, fill: css("--s1"), stroke: css("--surface"), "stroke-width": 2, visibility: "hidden" });
  const hit = el("svg:rect", { x: ml, y: mt, width: pw, height: ph, fill: "transparent" });
  svg.append(hair, dot, hit);
  const wrap = el("div", { class: "chart mini" }, svg);
  box.append(wrap);
  const tip = $("tip");
  const show = (e) => {
    const r = svg.getBoundingClientRect();
    const i = Math.max(0, Math.min(pts.length - 1, Math.round((((e.clientX - r.left) / r.width) * W - ml) / pw * (pts.length - 1))));
    const p = pts[i];
    hair.setAttribute("x1", x(i)); hair.setAttribute("x2", x(i)); hair.setAttribute("visibility", "visible");
    if (p.y != null) { dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(p.y)); dot.setAttribute("visibility", "visible"); }
    else dot.setAttribute("visibility", "hidden");
    tip.replaceChildren(el("div", { class: "d", text: fmtDate(p.day, true) }));
    for (const [k, name] of opt.rows) {
      const v = k === "band" ? (p.lo == null ? null : fmtN(p.lo, opt.d) + "–" + fmtN(p.hi, opt.d)) : (p[k] == null ? null : fmtN(p[k], opt.d));
      tip.append(el("div", { class: "row" }, [el("span", { class: "k", text: name }), el("b", { text: v == null ? "–" : v + " " + opt.unit })]));
    }
    placeTip(tip, e.clientX, e.clientY, e.pointerType);
  };
  const hide = () => { hair.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); tip.style.display = "none"; };
  hit.addEventListener("pointerdown", show);
  hit.addEventListener("pointermove", show);
  hit.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") hide(); });
}

/* ---------------- 1. morning verdict + HRV band ---------------- */
function renderVerdict() {
  const card = $("verdictCard");
  const v = state.ins && state.ins.verdict;
  card.classList.toggle("hidden", !v);
  if (!v) return;
  const when = v.stale ? "from " + fmtDate(v.day, true) + " · today isn't scored yet" : fmtDate(v.day, true);
  $("verdictHead").replaceChildren(
    el("span", { class: "vicon", style: { background: css("--" + v.status) }, "aria-hidden": "true", text: STATUS_ICON[v.status] }),
    el("div", {}, [
      el("div", { class: "vlabel", text: LEVEL_LABEL[v.level] + " · " + when }),
      el("div", { class: "vline", text: v.headline }),
    ]));
  $("verdictWhy").replaceChildren(...v.why.map((w) => el("li", {}, [el("i", { style: { background: css(TONE_VAR[w.tone]) }, "aria-hidden": "true" }), w.text])));
  $("verdictRules").replaceChildren(...v.rules.map((t) => el("li", { text: t })));
  const box = $("hrvLine");
  box.replaceChildren();
  const h = state.ins.hrv;
  if (!h || h.state === "unknown") { box.append(el("p", { class: "sub", text: "The HRV band needs about 10 weeks of nightly HRV." })); return; }
  const lab = { below: ["warning", "Below your normal: favour easy sessions"], in: ["good", "In your normal range"], above: ["good", "Above your normal range"] }[h.state];
  box.append(el("div", { class: "hrvhead" }, [
    el("span", { class: "vicon sm", style: { background: css("--" + lab[0]) }, "aria-hidden": "true", text: STATUS_ICON[lab[0]] }),
    el("span", {}, [el("b", { text: "HRV 7-day avg " + fmtN(h.m7_ms) + " ms" }), " · normal " + fmtN(h.lo_ms) + "–" + fmtN(h.hi_ms) + " ms · " + lab[1]
      + (h.cv_high ? " · unusually jumpy week" : "")]),
  ]));
  box.append(el("div", { class: "legend" }, [
    el("span", {}, [el("i", { class: "k-line" }), "7-day average"]),
    el("span", {}, [el("i", { class: "k-band" }), "Your normal band"]),
    el("span", {}, [el("i", { class: "k-dot" }), "Nightly HRV"]),
  ]));
  miniChart(box, h.series.map((p) => ({ day: p.day, y: p.m7, lo: p.lo, hi: p.hi, dot: p.hrv })),
    { label: "HRV 7-day average against your normal band, last 90 days", unit: "ms", d: 0,
      rows: [["y", "7-day avg"], ["band", "Normal"], ["dot", "That night"]] });
}

/* ---------------- 2. sleep debt & regularity ---------------- */
const NEED_BINS = [[0.85, "under 85%"], [0.95, "85–95%"], [1.05, "95–105%"], [Infinity, "over 105%"]];
const BED_BINS = [[15, "within 15 min"], [45, "15–45 min"], [90, "45–90 min"], [Infinity, "over 90 min"]];
const binOf = (bins, v) => bins.findIndex((b) => v < b[0]);

function renderLedger() {
  const s = state.ins && state.ins.sleep;
  $("ledgerCard").classList.toggle("hidden", !s);
  if (!s) return;
  const stat = (label, value, sub) => el("div", { class: "tile" }, [el("div", { class: "label", text: label }), el("div", { class: "value", text: value }), sub ? el("div", { class: "delta", text: sub }) : null]);
  const debtSub = s.debt_7d_ago_h == null ? "weighted over 14 nights" : "was " + fmtN(s.debt_7d_ago_h, 1) + " h a week ago";
  $("ledgerStats").replaceChildren(
    stat("Sleep debt", s.debt_h == null ? "–" : fmtN(s.debt_h, 1) + " h", debtSub),
    stat("Bedtime tonight", s.bedtime_target || "–", s.median_bed ? "usually " + s.median_bed + ", up " + s.median_wake : null),
    stat("Regularity (SRI)", s.sri == null ? "–" : fmtN(s.sri), "100 = same sleep times daily"),
    stat("Bedtime spread", s.bed_sd_min == null ? "–" : "±" + fmtN(s.bed_sd_min) + " min", s.wake_sd_min == null ? null : "wake-up ±" + fmtN(s.wake_sd_min) + " min"),
    stat("Weekend shift", s.social_jetlag_min == null ? "–" : (s.social_jetlag_min >= 0 ? "+" : "−") + fmtN(Math.abs(s.social_jetlag_min)) + " min", "sleep midpoint vs weekdays"),
  );
  const chart = $("debtChart");
  chart.replaceChildren(el("h3", {}, [el("span", { text: "Sleep debt (h), last 12 weeks" })]));
  miniChart(chart, s.series.map((p) => ({ day: p.day, y: p.debt_h })), { label: "Sleep debt in hours, last 12 weeks", unit: "h", d: 1, zero: true, height: 120, rows: [["y", "Debt"]] });
  const strip = $("strip");
  strip.replaceChildren();
  heatmap(strip, s.series, "Sleep vs need", "--q", NEED_BINS, (p) => p.ratio, (p) => p.ratio == null ? "no data" : fmtN(p.ratio * 100) + "% of need");
  heatmap(strip, s.series, "Bedtime vs your usual", "--o", BED_BINS, (p) => p.bed_dev == null ? null : Math.abs(p.bed_dev),
    (p) => p.bed_dev == null ? "no data" : "bed " + p.bed + " (" + (p.bed_dev >= 0 ? "+" : "−") + fmtN(Math.abs(p.bed_dev)) + " min vs usual)");
}

function heatmap(box, series, title, ramp, bins, valueOf, describe) {
  const first = parseDay(series[0].day);
  const lead = (first.getDay() + 6) % 7;               // Monday = row 0
  const weeks = Math.ceil((lead + series.length) / 7);
  const cs = Math.max(12, Math.min(20, Math.floor((Math.min(box.clientWidth || 320, 420) - 34) / weeks) - 2));
  const W = 34 + weeks * (cs + 2), H = 7 * (cs + 2) + 2;
  const svg = el("svg:svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img", "aria-label": title + ", last 12 weeks" });
  ["Mon", "", "Wed", "", "Fri", "", "Sun"].forEach((t, r) => t && svg.append(el("svg:text", { x: 0, y: r * (cs + 2) + cs * 0.75, text: t })));
  const tip = $("tip");
  series.forEach((p, i) => {
    const k = lead + i, col = Math.floor(k / 7), row = k % 7, v = valueOf(p);
    const b = v == null ? -1 : binOf(bins, v);
    const cell = el("svg:rect", {
      x: 34 + col * (cs + 2), y: row * (cs + 2), width: cs, height: cs, rx: 3,
      fill: b < 0 ? "transparent" : css(ramp + (b + 1)), stroke: b < 0 ? css("--grid") : "none",
    });
    cell.append(el("svg:title", { text: fmtDate(p.day, true) + ": " + describe(p) }));
    const show = (e) => {
      tip.replaceChildren(el("div", { class: "d", text: fmtDate(p.day, true) }), el("div", { class: "row", text: describe(p) }));
      placeTip(tip, e.clientX, e.clientY, e.pointerType);
    };
    cell.addEventListener("pointerdown", show);
    cell.addEventListener("pointermove", show);
    cell.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") tip.style.display = "none"; });
    svg.append(cell);
  });
  const legend = el("div", { class: "legend" }, bins.map((b, i) => el("span", {}, [el("i", { class: "k-rect", style: { background: css(ramp + (i + 1)) } }), b[1]])));
  legend.append(el("span", {}, [el("i", { class: "k-rect empty" }), "no data"]));
  box.append(el("div", { class: "heat" }, [el("h3", { text: title }), el("div", { class: "heat-svg" }, svg), legend]));
}

/* ---------------- 3. day tags & journal ---------------- */
function defaultTagDay() {
  const now = new Date();
  const d = new Date(now);
  if (now.getHours() < 12) d.setDate(d.getDate() - 1);   // mornings: log yesterday
  return localIso(d);
}

function renderTags() {
  const t = state.tags;
  const card = $("tagsCard");
  card.classList.toggle("hidden", !t);
  if (!t) return;
  if (!state.tagDay) state.tagDay = defaultTagDay();
  const day = state.tagDay, today = localIso(new Date());
  const rel = day === today ? " (today)" : day === shiftDay(today, -1) ? " (yesterday)" : "";
  $("tagDay").textContent = fmtDate(day, true) + rel;
  $("tagNext").disabled = day >= today;
  const entry = t.days[day] || { tags: {}, note: null, reviewed: 0 };
  const chips = $("tagChips");
  chips.replaceChildren();
  for (const d of t.defs) {
    if (d.archived && !state.tagEdit) continue;
    const on = entry.tags[d.key] === 1;
    const b = el("button", {
      class: "chip" + (state.tagEdit ? " edit" : "") + (d.archived ? " archived" : ""),
      "aria-pressed": state.tagEdit ? null : String(on), "data-key": d.key,
      title: state.tagEdit ? (d.archived ? "Show this tag again" : "Hide this tag") : "",
      text: state.tagEdit ? (d.archived ? "↺ " : "× ") + d.label : d.label,
    });
    chips.append(b);
  }
  const note = $("tagNote");
  if (document.activeElement !== note) note.value = entry.note || "";
  $("tagEditBtn").textContent = state.tagEdit ? "Done" : "Edit tags";
  // last 14 days: which ones are logged
  const recent = $("tagRecent");
  recent.replaceChildren(el("span", { class: "muted", text: "Last 14 days: " }));
  for (let i = 13; i >= 0; i--) {
    const d = shiftDay(today, -i), e = t.days[d];
    const logged = e && (e.reviewed || Object.values(e.tags).some((v) => v === 1));
    recent.append(el("button", {
      class: "dot" + (logged ? " on" : "") + (d === day ? " cur" : ""), "data-day": d,
      "aria-label": fmtDate(d, true) + (logged ? ", logged" : ", not logged"), title: fmtDate(d, true),
    }));
  }
}

function tagEntry(day) {
  state.tags.days[day] = state.tags.days[day] || { tags: {}, note: null, reviewed: 0 };
  return state.tags.days[day];
}
function flashSaved(text) {
  const s = $("tagSaved");
  s.textContent = text;
  clearTimeout(flashSaved.t);
  flashSaved.t = setTimeout(() => { s.textContent = ""; }, 2500);
}

async function loadTags() {
  try { state.tags = await getJSON("/api/tags?days=400"); } catch (e) { state.tags = null; }
  renderTags();
}

function initTags() {
  $("tagPrev").addEventListener("click", () => { state.tagDay = shiftDay(state.tagDay, -1); renderTags(); });
  $("tagNext").addEventListener("click", () => { state.tagDay = shiftDay(state.tagDay, 1); renderTags(); });
  $("tagRecent").addEventListener("click", (e) => { const b = e.target.closest("button[data-day]"); if (b) { state.tagDay = b.dataset.day; renderTags(); } });
  $("tagChips").addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-key]");
    if (!b) return;
    const key = b.dataset.key;
    if (state.tagEdit) {
      const d = state.tags.defs.find((x) => x.key === key);
      d.archived = d.archived ? 0 : 1;
      renderTags();
      try { await postFit("/api/tagdef", { key, archived: !!d.archived }); } catch (err) { flashSaved("Couldn't save"); }
      return;
    }
    const entry = tagEntry(state.tagDay);
    const val = entry.tags[key] === 1 ? 0 : 1;
    entry.tags[key] = val; entry.reviewed = 1;
    renderTags();
    try { await postFit("/api/tag", { day: state.tagDay, key, value: val }); flashSaved("Saved"); }
    catch (err) { flashSaved("Couldn't save - check your connection"); }
  });
  $("tagNote").addEventListener("change", async (e) => {
    const entry = tagEntry(state.tagDay);
    entry.note = e.target.value; entry.reviewed = 1;
    try { await postFit("/api/note", { day: state.tagDay, note: e.target.value }); flashSaved("Note saved"); renderTags(); }
    catch (err) { flashSaved("Couldn't save the note"); }
  });
  $("tagEditBtn").addEventListener("click", () => { state.tagEdit = !state.tagEdit; renderTags(); });
  $("tagAddBtn").addEventListener("click", () => { $("tagAdd").classList.toggle("hidden"); $("tagNew").focus(); });
  $("tagAdd").addEventListener("submit", async (e) => {
    e.preventDefault();
    const label = $("tagNew").value.trim();
    if (!label) return;
    try {
      await postFit("/api/tagdef", { label });
      $("tagNew").value = ""; $("tagAdd").classList.add("hidden");
      await loadTags();
      flashSaved("Tag added");
    } catch (err) { flashSaved("Couldn't add the tag"); }
  });
  $("journalFile").addEventListener("change", async (e) => {
    const f = e.target.files && e.target.files[0];
    if (!f) return;
    if (f.size > 2 * 1024 * 1024) { flashSaved("That file is too big for a journal export"); return; }
    try {
      const res = await postFit("/api/journal/import", await f.text(), "text/csv");
      if (!res.ok) { flashSaved(res.error || "Import failed"); return; }
      await loadTags();
      $("tagSaved").textContent = `Imported ${res.answers} journal answers on ${res.days} days` + (res.new_tags.length ? " · new tags: " + res.new_tags.join(", ") : "");
    } catch (err) { flashSaved("Import failed"); }
    e.target.value = "";
  });
}

/* ---------------- 4. data health ---------------- */
function renderHealth() {
  const h = state.ins && state.ins.health;
  $("healthCard").classList.toggle("hidden", !h);
  if (!h) return;
  const st = { ok: "good", warn: "warning", bad: "critical" }[h.level];
  $("healthSummary").replaceChildren(
    el("span", { class: "vicon sm", style: { background: css("--" + st) }, "aria-hidden": "true", text: STATUS_ICON[st] }),
    el("b", { text: "Data health: " + (h.level === "ok" ? "all good" : h.issues[0]) }),
    el("span", { class: "muted", text: " · last sync " + ago(h.last_ok_sync) }));
  const u = h.unscored, rows = [
    ["Syncs in the last 24 h", !h.sync_log ? "tracking starts with the next sync" : `${h.syncs_24h} of ~${h.expected_24h}` + (h.failed_24h ? ` (${h.failed_24h} failed)` : "")],
    ["Days stored", fmtN(h.days)],
    ["Days with no data", h.gaps ? `${h.gaps}` + (h.recent_gaps.length ? " · recent: " + h.recent_gaps.map((d) => fmtDate(d)).join(", ") : "") : "none"],
    ["Not scored by WHOOP yet", `cycles ${u.cycle}, recoveries ${u.recovery}, sleeps ${u.sleep}, workouts ${u.workout}`],
    ["Older days still provisional", h.stale_pending.length ? h.stale_pending.map((d) => fmtDate(d)).join(", ") : "none"],
    ["Time-zone changes", h.tz_seams ? `${h.tz_seams}` + (h.last_tz_seams.length ? " · last: " + h.last_tz_seams.map((d) => fmtDate(d)).join(", ") : "") : "none"],
    ["Days with two WHOOP cycles", h.multi_cycle_days ? `${h.multi_cycle_days} (the later one is shown)` : "none"],
    ["Derived-data version", `v${h.algo_version}` + (h.rebuilt ? ` · rebuilt from raw WHOOP data ${ago(h.rebuilt.at)}` : "")],
  ];
  const body = $("healthBody");
  body.replaceChildren(el("dl", { class: "kv" }, rows.flatMap(([k, v]) => [el("dt", { text: k }), el("dd", { text: v })])));
  if (h.issues.length > 1) body.append(el("ul", { class: "issues" }, h.issues.map((i) => el("li", { text: i }))));
}

/* ---------------- load ---------------- */
async function loadInsights() {
  try { state.ins = await getJSON("/api/insights"); } catch (e) { state.ins = null; }
  renderInsights();
}
function renderInsights() {
  renderVerdict();
  renderLedger();
  renderHealth();
}
