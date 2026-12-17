"""Derived insights for Fit, shared by the web page (/api/insights) and Home Assistant (/api/ha).

Pure stdlib and deterministic: every number here can be traced back to rows in the database, and the
rules are written out in plain language in RULES so the page can show them.
"""
import math
import statistics
from datetime import date, datetime, timedelta, timezone

from store import _offset, _parse

DEBT_DECAY = 0.85        # weight of a night k nights ago = 0.85^k (k = 0..13)
DEBT_NIGHTS = 14
SIGNALS = [  # key, direction that is bad, label, unit, decimals
    ("rhr", "up", "Resting HR", "bpm", 0), ("hrv", "down", "HRV", "ms", 0),
    ("resp_rate", "up", "Resp. rate", "rpm", 1), ("skin_temp", "up", "Skin temp", "°C", 1),
    ("spo2", "down", "SpO₂", "%", 1),
]
RULES = [
    "Rest day: 3+ body signals outside your normal range, or 2+ signals plus a low 7-day HRV.",
    "Keep it easy: 2 body signals off, recovery under 34%, or a 7-day HRV below your normal band together "
    "with recovery under 67% or any signal off.",
    "Good day to push: recovery 67%+, HRV in or above band, no signals off and sleep debt under 2 h.",
    "Otherwise: train as normal.",
    "HRV band (Plews et al.): the 7-day average of ln(rMSSD) vs the 60 days before it, ±0.5 SD.",
    "Sleep debt: WHOOP's baseline need minus sleep incl. naps, summed over 14 nights, older nights "
    "weighted less (×0.85 per night). Surplus nights pay it back; it never goes below zero.",
    "Bedtime: your usual wake time minus (baseline need + a quarter of the debt, max 1 h) ÷ your usual "
    "sleep efficiency, kept between 1 h earlier than your usual bedtime and your usual bedtime.",
]


# ---------------------------------------------------------------- helpers
def _mean(v):
    return sum(v) / len(v) if v else None


def _sd(v):
    return statistics.stdev(v) if len(v) > 1 else 0.0


def _day(s):
    return date.fromisoformat(s)


def _noon_minutes(ts, tz):
    """Local clock time as minutes after 12:00, so evenings and mornings don't wrap (22:30 -> 630)."""
    t = _parse(ts) + _offset(tz)
    return ((t.hour * 60 + t.minute) - 720) % 1440


def _clock(noon_min):
    m = int(round(noon_min / 5.0) * 5 + 720) % 1440
    return "%02d:%02d" % (m // 60, m % 60)


def _r(v, nd=1):
    return None if v is None else round(v, nd)


def _percentile(v, p):
    v = sorted(v)
    if not v:
        return None
    k = (len(v) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


# ---------------------------------------------------------------- per-day prep
def _prep(rows):
    bases = [r["need_base_ms"] for r in rows if r.get("need_base_ms")]
    fallback = statistics.median(bases) if bases else 8 * 3600000
    for r in rows:
        r["asleep_ms"] = None
        if r.get("light_ms") is not None and r.get("sleep_state") == "SCORED":
            r["asleep_ms"] = (r["light_ms"] or 0) + (r["deep_ms"] or 0) + (r["rem_ms"] or 0)
        r["total_ms"] = None if r["asleep_ms"] is None else r["asleep_ms"] + (r.get("nap_ms") or 0)
        r["need_b"] = r.get("need_base_ms") or fallback
        r["deficit_ms"] = None if r["total_ms"] is None else r["need_b"] - r["total_ms"]
        r["bed_n"] = _noon_minutes(r["sleep_start"], r.get("sleep_tz")) if r.get("sleep_start") else None
        r["wake_n"] = _noon_minutes(r["sleep_end"], r.get("sleep_tz")) if r.get("sleep_end") else None
    return rows


def _by_day(rows):
    return {r["day"]: r for r in rows}


# ---------------------------------------------------------------- sleep debt + regularity
def _debt_at(byday, d):
    total, seen = 0.0, 0
    for k in range(DEBT_NIGHTS):
        r = byday.get((d - timedelta(days=k)).isoformat())
        if r and r["deficit_ms"] is not None:
            total += (DEBT_DECAY ** k) * r["deficit_ms"]
            seen += 1
    if seen < 5:
        return None
    return max(0.0, total) / 3600000


def _sri(sleeps, end_utc, days=14):
    """Sleep Regularity Index (Phillips 2017) from sleep intervals at 5-minute resolution:
    200 * P(same asleep/awake state 24 h apart) - 100. 100 = identical every day."""
    step = 300
    t0 = end_utc - timedelta(days=days)
    n = days * 288
    asleep = bytearray(n)
    for s in sleeps:
        a, b = _parse(s["start"]), _parse(s["end"])
        if b <= t0 or a >= end_utc:
            continue
        i0 = max(0, int((a - t0).total_seconds() // step))
        i1 = min(n, int((b - t0).total_seconds() // step))
        for i in range(i0, i1):
            asleep[i] = 1
    same = sum(1 for i in range(n - 288) if asleep[i] == asleep[i + 288])
    return round(200.0 * same / (n - 288) - 100, 1)


def sleep_block(rows, byday, sleeps):
    last = rows[-1]["day"] if rows else None
    if not last:
        return None
    d_last = _day(last)
    series = []
    for k in range(83, -1, -1):
        d = d_last - timedelta(days=k)
        r = byday.get(d.isoformat())
        series.append({
            "day": d.isoformat(), "debt_h": _r(_debt_at(byday, d), 2),
            "ratio": None if not r or r["total_ms"] is None else round(r["total_ms"] / r["need_b"], 3),
            "bed": None if not r or r["bed_n"] is None else _clock(r["bed_n"]),
            "bed_n": None if not r else r["bed_n"],
            "short": None if not r or r["total_ms"] is None else int(r["total_ms"] < r["need_b"] - 3600000),
        })
    beds = [s["bed_n"] for s in series if s["bed_n"] is not None]
    med_bed_84 = statistics.median(beds) if beds else None
    for s in series:
        s["bed_dev"] = None if s["bed_n"] is None or med_bed_84 is None else round(s["bed_n"] - med_bed_84)
        del s["bed_n"]

    recent = [byday[(d_last - timedelta(days=k)).isoformat()] for k in range(14)
              if (d_last - timedelta(days=k)).isoformat() in byday]
    recent = [r for r in recent if r["bed_n"] is not None and r["wake_n"] is not None]
    bed = [r["bed_n"] for r in recent]
    wake = [r["wake_n"] for r in recent]
    effs = [r["efficiency"] for r in recent if r.get("efficiency")]

    # social jet lag: sleep midpoint on free days (waking Sat/Sun) minus work days, last 28 days
    mids_free, mids_work = [], []
    for k in range(28):
        d = d_last - timedelta(days=k)
        r = byday.get(d.isoformat())
        if not r or r["bed_n"] is None or r["wake_n"] is None:
            continue
        mid = (r["bed_n"] + r["wake_n"]) / 2
        (mids_free if d.weekday() >= 5 else mids_work).append(mid)
    sjl = round(_mean(mids_free) - _mean(mids_work)) if len(mids_free) >= 2 and len(mids_work) >= 4 else None

    sri = None
    main = [s for s in sleeps if not s["nap"]]
    if main:
        end_utc = max(_parse(s["end"]) for s in main)
        in_window = [s for s in main if _parse(s["end"]) > end_utc - timedelta(days=14)]
        if len(in_window) >= 12:
            sri = _sri(sleeps, end_utc)

    debt_now = series[-1]["debt_h"]
    last_row = byday.get(last)
    if last_row and last_row["total_ms"] is None:   # tonight's row is still open: use the previous night
        last_row = next((r for r in reversed(rows) if r["total_ms"] is not None), None)
    bedtime = None
    if wake and last_row:
        eff = (statistics.median(effs) / 100.0) if effs else 0.9
        need = last_row["need_b"] + min((debt_now or 0) * 3600000 / 4, 3600000)
        target = statistics.median(wake) - need / eff / 60000
        usual = statistics.median(bed)
        bedtime = _clock(min(max(target, usual - 60), usual))   # between 1 h earlier than usual and usual
    return {
        "debt_h": None if debt_now is None else round(debt_now, 1),
        "debt_7d_ago_h": None if series[-8]["debt_h"] is None else round(series[-8]["debt_h"], 1),
        "last_total_h": None if not last_row or last_row["total_ms"] is None else round(last_row["total_ms"] / 3600000, 2),
        "last_need_h": None if not last_row else round(last_row["need_b"] / 3600000, 2),
        "median_bed": _clock(statistics.median(bed)) if bed else None,
        "median_wake": _clock(statistics.median(wake)) if wake else None,
        "bed_sd_min": round(_sd(bed)) if len(bed) >= 5 else None,
        "wake_sd_min": round(_sd(wake)) if len(wake) >= 5 else None,
        "social_jetlag_min": sjl,
        "sri": sri,
        "bedtime_target": bedtime,
        "nights": len(recent),
        "series": series,
    }


# ---------------------------------------------------------------- HRV band
def _hrv_at(lnh, d):
    w = [lnh[x] for x in ((d - timedelta(days=k)).isoformat() for k in range(7)) if x in lnh]
    base = [lnh[x] for x in ((d - timedelta(days=k)).isoformat() for k in range(7, 67)) if x in lnh]
    if len(w) < 4 or len(base) < 20:
        return None
    m7, bm, bsd = _mean(w), _mean(base), _sd(base)
    cv = (_sd(w) / m7 * 100) if m7 else None
    return {"m7": m7, "lo": bm - 0.5 * bsd, "hi": bm + 0.5 * bsd, "cv": cv}


def hrv_block(rows):
    lnh = {r["day"]: math.log(r["hrv"]) for r in rows
           if r.get("hrv") and r.get("recovery_state") == "SCORED"}
    if not lnh:
        return None
    last = _day(max(lnh))
    now = _hrv_at(lnh, last)
    if not now:
        return {"state": "unknown", "day": last.isoformat(), "series": []}
    state = "below" if now["m7"] < now["lo"] else "above" if now["m7"] > now["hi"] else "in"
    # how unusual is this week's day-to-day swing? compare with the 7-day CVs of the 60 days before
    cvs = [h["cv"] for h in (_hrv_at(lnh, last - timedelta(days=k)) for k in range(7, 67)) if h and h["cv"]]
    p90 = _percentile(cvs, 0.9) if len(cvs) >= 10 else None
    series = []
    for k in range(89, -1, -1):
        d = last - timedelta(days=k)
        h = _hrv_at(lnh, d)
        series.append({"day": d.isoformat(), "hrv": round(math.exp(lnh[d.isoformat()]), 1) if d.isoformat() in lnh else None,
                       "m7": round(math.exp(h["m7"]), 1) if h else None,
                       "lo": round(math.exp(h["lo"]), 1) if h else None,
                       "hi": round(math.exp(h["hi"]), 1) if h else None})
    return {"state": state, "day": last.isoformat(), "m7_ms": round(math.exp(now["m7"]), 1),
            "lo_ms": round(math.exp(now["lo"]), 1), "hi_ms": round(math.exp(now["hi"]), 1),
            "cv": round(now["cv"], 1) if now["cv"] is not None else None,
            "cv_high": bool(p90 is not None and now["cv"] is not None and now["cv"] > p90),
            "series": series}


# ---------------------------------------------------------------- body signals (server copy of the page's)
def signals_block(rows, byday):
    r = next((x for x in reversed(rows) if x.get("recovery") is not None), None)
    if not r:
        return None
    d = _day(r["day"])
    out = []
    for key, bad, label, unit, dec in SIGNALS:
        v = r.get(key)
        vals = [byday[x][key] for x in ((d - timedelta(days=k)).isoformat() for k in range(1, 31))
                if x in byday and byday[x].get(key) is not None]
        if v is None or len(vals) < 7:
            continue
        m, sd = _mean(vals), _sd(vals)
        if not sd:
            continue
        z = (v - m) / sd
        out.append({"key": key, "label": label, "unit": unit, "d": dec, "value": v, "mean": m, "sd": sd,
                    "z": round(z, 2), "off": (z >= 1.5) if bad == "up" else (z <= -1.5)})
    return {"day": r["day"], "items": out, "off": sum(1 for s in out if s["off"])}


# ---------------------------------------------------------------- verdict
def _recovery_level(v):
    return None if v is None else "high" if v >= 67 else "medium" if v >= 34 else "low"


def verdict_block(rows, sleep, hrv, sig):
    r = next((x for x in reversed(rows) if x.get("recovery") is not None), None)
    if not r:
        return None
    rec = r["recovery"]
    off = sig["off"] if sig else 0
    hstate = hrv["state"] if hrv else "unknown"
    debt = sleep["debt_h"] if sleep else None
    if off >= 3 or (off >= 2 and hstate == "below"):
        level, head = "rest", "Take a rest day."
    elif off == 2 or rec < 34 or (hstate == "below" and (rec < 67 or off >= 1)):
        level, head = "easy", "Keep it easy today."
    elif rec >= 67 and hstate in ("in", "above") and off == 0 and (debt or 0) < 2:
        level, head = "push", "Good day to push."
    else:
        level, head = "normal", "Train as normal."
    tail = ""
    bt = sleep.get("bedtime_target") if sleep else None
    if debt is not None and debt >= 2:
        tail = " Sleep debt is %.1f h%s." % (debt, ": aim for bed by " + bt if bt else "")
    elif sleep and sleep.get("last_total_h") is not None and sleep["last_total_h"] < sleep["last_need_h"] - 0.75:
        tail = " Short night%s." % (": aim for bed by " + bt if bt else "")

    why = [{"text": "Recovery %d%%" % round(rec), "tone": {"high": "good", "medium": "warn", "low": "bad"}[_recovery_level(rec)]}]
    if hstate in ("below", "in", "above"):
        why.append({"text": {"below": "HRV 7-day avg below your normal", "in": "HRV 7-day avg in your normal range",
                             "above": "HRV 7-day avg above your normal"}[hstate],
                    "tone": "bad" if hstate == "below" else "good"})
        if hrv.get("cv_high"):
            why.append({"text": "HRV unusually jumpy this week", "tone": "warn"})
    if sig:
        offs = [s["label"] for s in sig["items"] if s["off"]]
        why.append({"text": ("%d body signal%s off: %s" % (len(offs), "" if len(offs) == 1 else "s", ", ".join(offs)))
                    if offs else "No body signals off",
                    "tone": "bad" if len(offs) >= 2 else "warn" if offs else "good"})
    if debt is not None:
        why.append({"text": "Sleep debt %.1f h" % debt, "tone": "bad" if debt >= 2 else "warn" if debt >= 1 else "good"})
    latest_day = rows[-1]["day"]
    return {"level": level, "status": {"push": "good", "normal": "good", "easy": "warning", "rest": "serious"}[level],
            "headline": head + tail, "why": why, "day": r["day"],
            "stale": r["day"] != latest_day,
            "recovery": rec, "recovery_level": _recovery_level(rec), "rules": RULES}


# ---------------------------------------------------------------- data health
def health_block(store, rows, connected):
    now = datetime.now(timezone.utc)
    log = store.get("sync_log") or []
    day_ago = now - timedelta(hours=24)
    recent = [e for e in log if datetime.fromisoformat(e["t"]) >= day_ago]
    oks = [e for e in log if e["ok"]]
    last_ok = oks[-1]["t"] if oks else store.get("last_sync")
    expected = 96
    if log and datetime.fromisoformat(log[0]["t"]) > day_ago:   # log younger than 24 h
        expected = max(1, int((now - datetime.fromisoformat(log[0]["t"])).total_seconds() // 900) + 1)
    states = store.score_states()
    unscored = {t: sum(n for s, n in v.items() if s != "SCORED") for t, v in states.items()}

    days = [r["day"] for r in rows]
    gaps = []
    if days:
        have = set(days)
        d, end = _day(days[0]), _day(days[-1])
        while d <= end:
            if d.isoformat() not in have:
                gaps.append(d.isoformat())
            d += timedelta(days=1)
    seams = [rows[i]["day"] for i in range(1, len(rows))
             if rows[i].get("tz") and rows[i - 1].get("tz") and rows[i]["tz"] != rows[i - 1]["tz"]]
    multi = [r["day"] for r in rows if r.get("cycles", 1) > 1]
    stale_pending = [r["day"] for r in rows[:-2] if r.get("provisional")]

    last_ok_age = (now - datetime.fromisoformat(last_ok)).total_seconds() / 60 if last_ok else None
    issues = []
    if not connected:
        issues.append(("bad", "WHOOP is not connected"))
    if last_ok_age is None or last_ok_age > 120:
        issues.append(("bad", "No successful sync for %s" % ("ever" if last_ok_age is None else "%d h" % (last_ok_age // 60))))
    fails = sum(1 for e in recent if not e["ok"])
    if fails >= 3:
        issues.append(("warn", "%d failed syncs in the last 24 h" % fails))
    if log and len(recent) < expected * 0.8:
        issues.append(("warn", "%d of ~%d expected syncs ran in the last 24 h" % (len(recent), expected)))
    recent_gaps = [g for g in gaps if g >= (_day(days[-1]) - timedelta(days=30)).isoformat()] if days else []
    if recent_gaps:
        issues.append(("warn", "%d day%s without data in the last 30 days" % (len(recent_gaps), "" if len(recent_gaps) == 1 else "s")))
    if stale_pending:
        issues.append(("warn", "%d older day%s still not scored by WHOOP" % (len(stale_pending), "" if len(stale_pending) == 1 else "s")))
    level = "bad" if any(i[0] == "bad" for i in issues) else "warn" if issues else "ok"
    return {
        "level": level, "issues": [i[1] for i in issues],
        "last_ok_sync": last_ok, "sync_log": bool(log), "syncs_24h": len(recent), "failed_24h": fails, "expected_24h": expected,
        "unscored": unscored, "gaps": len(gaps), "recent_gaps": recent_gaps[-10:],
        "tz_seams": len(seams), "last_tz_seams": seams[-5:], "multi_cycle_days": len(multi),
        "stale_pending": stale_pending[-10:], "algo_version": store.get("algo_version"),
        "rebuilt": store.get("rebuilt"), "days": len(days),
    }


# ---------------------------------------------------------------- entry points
def build(store, connected=True):
    rows = _prep(store.days())
    byday = _by_day(rows)
    if not rows:
        return {"empty": True, "health": health_block(store, rows, connected)}
    since = (_day(rows[-1]["day"]) - timedelta(days=17)).isoformat()
    sleep = sleep_block(rows, byday, store.sleeps(since))
    hrv = hrv_block(rows)
    sig = signals_block(rows, byday)
    return {
        "verdict": verdict_block(rows, sleep, hrv, sig),
        "hrv": hrv, "sleep": sleep, "signals": sig,
        "health": health_block(store, rows, connected),
    }


def ha_state(store, connected=True):
    """Small, flat payload for Home Assistant REST sensors."""
    ins = build(store, connected)
    if ins.get("empty"):
        return {"available": False}
    v, h, s, g = ins["verdict"] or {}, ins["hrv"] or {}, ins["sleep"] or {}, ins["signals"] or {}
    now = datetime.now(timezone.utc)
    hard = [w for w in store.workouts((now - timedelta(days=2)).date().isoformat())
            if w.get("end") and w.get("strain") is not None
            and _parse(w["end"]) >= now - timedelta(hours=18)]
    top = max((w["strain"] for w in hard), default=None)
    off = g.get("off", 0)
    rows = store.days((now - timedelta(days=3)).date().isoformat())
    last_hrv = next((r["hrv"] for r in reversed(rows) if r.get("hrv") is not None), None)
    return {
        "available": True,
        "recovery": _r(v.get("recovery"), 0), "recovery_level": v.get("recovery_level"), "recovery_day": v.get("day"),
        "verdict": v.get("level"), "hrv": _r(last_hrv), "hrv_7d": h.get("m7_ms"), "hrv_band": h.get("state"),
        "sleep_debt_h": s.get("debt_h"), "last_sleep_h": s.get("last_total_h"),
        "bedtime_target": s.get("bedtime_target"),
        "signals_off": off, "sentinel": "alert" if off >= 3 else "watch" if off == 2 else "ok",
        "hard_workout": bool(top is not None and top >= 14), "last_workout_strain": _r(top),
        "data_health": ins["health"]["level"], "updated": store.get("last_sync"),
    }
