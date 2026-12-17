"""SQLite storage for Fit. One file, owned by the service user, mode 600."""
import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS cycle (
  id INTEGER PRIMARY KEY, start TEXT, "end" TEXT, tz TEXT, day TEXT, score_state TEXT,
  strain REAL, kilojoule REAL, avg_hr INTEGER, max_hr INTEGER, updated_at TEXT, raw TEXT);
CREATE TABLE IF NOT EXISTS recovery (
  cycle_id INTEGER PRIMARY KEY, sleep_id TEXT, score_state TEXT, recovery REAL, rhr REAL,
  hrv REAL, spo2 REAL, skin_temp REAL, calibrating INTEGER, updated_at TEXT, raw TEXT);
CREATE TABLE IF NOT EXISTS sleep (
  id TEXT PRIMARY KEY, cycle_id INTEGER, start TEXT, "end" TEXT, tz TEXT, day TEXT, nap INTEGER,
  score_state TEXT, in_bed_ms INTEGER, awake_ms INTEGER, light_ms INTEGER, deep_ms INTEGER,
  rem_ms INTEGER, sleep_cycles INTEGER, disturbances INTEGER, need_ms INTEGER, resp_rate REAL,
  performance REAL, consistency REAL, efficiency REAL, updated_at TEXT, raw TEXT);
CREATE TABLE IF NOT EXISTS workout (
  id TEXT PRIMARY KEY, start TEXT, "end" TEXT, tz TEXT, day TEXT, sport TEXT, score_state TEXT,
  strain REAL, avg_hr INTEGER, max_hr INTEGER, kilojoule REAL, pct_recorded REAL,
  distance_m REAL, alt_gain_m REAL, z0 INTEGER, z1 INTEGER, z2 INTEGER, z3 INTEGER, z4 INTEGER,
  z5 INTEGER, updated_at TEXT, raw TEXT);
CREATE INDEX IF NOT EXISTS cycle_day ON cycle(day);
CREATE INDEX IF NOT EXISTS sleep_cycle ON sleep(cycle_id);
CREATE INDEX IF NOT EXISTS workout_day ON workout(day);
CREATE TABLE IF NOT EXISTS tag_def (
  key TEXT PRIMARY KEY, label TEXT NOT NULL, sort INTEGER DEFAULT 100, archived INTEGER DEFAULT 0,
  source TEXT DEFAULT 'manual');
CREATE TABLE IF NOT EXISTS day_tag (
  day TEXT NOT NULL, key TEXT NOT NULL, value INTEGER NOT NULL, source TEXT DEFAULT 'manual',
  updated TEXT, PRIMARY KEY (day, key));
CREATE TABLE IF NOT EXISTS day_log (day TEXT PRIMARY KEY, note TEXT, reviewed INTEGER DEFAULT 0, updated TEXT);
"""

# Bump when the way derived columns are computed from the raw WHOOP JSON changes: the store then
# re-derives every row from `raw` on startup (no re-download needed).
#   1 = original columns   2 = + sleep.need_base_ms (WHOOP baseline need, without debt/strain/nap add-ons)
ALGO_VERSION = 2

# columns added after the first release: (table, column, type)
MIGRATIONS = [("sleep", "need_base_ms", "INTEGER")]

DEFAULT_TAGS = [  # behaviours logged against the day they happened; their effect shows the next morning
    ("alcohol", "Alcohol", 10), ("late_meal", "Late meal", 20), ("late_caffeine", "Caffeine after 2 pm", 30),
    ("screens_late", "Screens in bed", 40), ("travel", "Travel", 50), ("sick", "Sick", 60),
    ("sauna", "Sauna / hot tub", 70), ("on_call", "On call / late work", 80),
]


def _parse(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _offset(tz):
    if not tz or tz == "Z":
        return timedelta(0)
    sign = -1 if tz[0] == "-" else 1
    hh, mm = tz[1:].split(":")
    return sign * timedelta(hours=int(hh), minutes=int(mm))


def local_day(ts, tz, shift_hours=0):
    """Calendar date in the member's local time. Cycles start at sleep onset, so they are
    shifted +12 h to land on the day you woke up (matches how the WHOOP app labels days)."""
    return (_parse(ts) + _offset(tz) + timedelta(hours=shift_hours)).date().isoformat()


class Store:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        new = not os.path.exists(path)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        if new:
            os.chmod(path, 0o600)
        self.db.executescript(SCHEMA)
        for table, col, typ in MIGRATIONS:
            have = {r[1] for r in self.db.execute("PRAGMA table_info(%s)" % table)}
            if col not in have:
                self.db.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, typ))
        for key, label, sort in DEFAULT_TAGS:
            self.db.execute("INSERT OR IGNORE INTO tag_def (key, label, sort) VALUES (?,?,?)", (key, label, sort))
        self.db.commit()
        if self.get("algo_version") != ALGO_VERSION:
            self.rebuild()

    def rebuild(self):
        """Re-derive every typed column from the stored raw WHOOP JSON. Idempotent."""
        n = 0
        for table, save in (("cycle", self.save_cycle), ("recovery", self.save_recovery),
                            ("sleep", self.save_sleep), ("workout", self.save_workout)):
            with self.lock:
                raws = [r[0] for r in self.db.execute("SELECT raw FROM %s WHERE raw IS NOT NULL" % table)]
            for raw in raws:
                save(json.loads(raw))
                n += 1
        self.commit()
        self.put("algo_version", ALGO_VERSION)
        self.put("rebuilt", {"at": datetime.now(timezone.utc).isoformat(), "records": n})
        return n

    def log_sync(self, ok, records=0, error=None):
        log = self.get("sync_log") or []
        log.append({"t": datetime.now(timezone.utc).isoformat(), "ok": bool(ok), "n": records,
                    "err": (error or "")[:120] or None})
        self.put("sync_log", log[-400:])

    # ---- key/value (tokens, profile, sync state) ----
    def get(self, key, default=None):
        with self.lock:
            row = self.db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key, value):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, json.dumps(value)))
            self.db.commit()

    def delete(self, key):
        with self.lock:
            self.db.execute("DELETE FROM kv WHERE key=?", (key,))
            self.db.commit()

    # ---- upserts from API records ----
    def _upsert(self, table, row):
        cols = list(row)
        sql = 'INSERT OR REPLACE INTO {} ({}) VALUES ({})'.format(
            table, ",".join('"%s"' % c for c in cols), ",".join("?" * len(cols)))
        with self.lock:
            self.db.execute(sql, [row[c] for c in cols])

    def commit(self):
        with self.lock:
            self.db.commit()

    def save_cycle(self, r):
        s = r.get("score") or {}
        self._upsert("cycle", {
            "id": r["id"], "start": r["start"], "end": r.get("end"), "tz": r.get("timezone_offset"),
            "day": local_day(r["start"], r.get("timezone_offset"), 12), "score_state": r.get("score_state"),
            "strain": s.get("strain"), "kilojoule": s.get("kilojoule"),
            "avg_hr": s.get("average_heart_rate"), "max_hr": s.get("max_heart_rate"),
            "updated_at": r.get("updated_at"), "raw": json.dumps(r)})

    def save_recovery(self, r):
        s = r.get("score") or {}
        self._upsert("recovery", {
            "cycle_id": r["cycle_id"], "sleep_id": r.get("sleep_id"), "score_state": r.get("score_state"),
            "recovery": s.get("recovery_score"), "rhr": s.get("resting_heart_rate"),
            "hrv": s.get("hrv_rmssd_milli"), "spo2": s.get("spo2_percentage"),
            "skin_temp": s.get("skin_temp_celsius"),
            "calibrating": 1 if s.get("user_calibrating") else 0,
            "updated_at": r.get("updated_at"), "raw": json.dumps(r)})

    def save_sleep(self, r):
        s = r.get("score") or {}
        st = s.get("stage_summary") or {}
        nd = s.get("sleep_needed") or {}
        need = None
        if nd:
            need = sum(nd.get(k) or 0 for k in ("baseline_milli", "need_from_sleep_debt_milli",
                                                 "need_from_recent_strain_milli", "need_from_recent_nap_milli"))
        self._upsert("sleep", {
            "id": r["id"], "cycle_id": r.get("cycle_id"), "start": r["start"], "end": r["end"],
            "tz": r.get("timezone_offset"), "day": local_day(r["end"], r.get("timezone_offset")),
            "nap": 1 if r.get("nap") else 0, "score_state": r.get("score_state"),
            "need_base_ms": nd.get("baseline_milli"), "in_bed_ms": st.get("total_in_bed_time_milli"), "awake_ms": st.get("total_awake_time_milli"),
            "light_ms": st.get("total_light_sleep_time_milli"),
            "deep_ms": st.get("total_slow_wave_sleep_time_milli"),
            "rem_ms": st.get("total_rem_sleep_time_milli"), "sleep_cycles": st.get("sleep_cycle_count"),
            "disturbances": st.get("disturbance_count"), "need_ms": need,
            "resp_rate": s.get("respiratory_rate"), "performance": s.get("sleep_performance_percentage"),
            "consistency": s.get("sleep_consistency_percentage"),
            "efficiency": s.get("sleep_efficiency_percentage"),
            "updated_at": r.get("updated_at"), "raw": json.dumps(r)})

    def save_workout(self, r):
        s = r.get("score") or {}
        z = s.get("zone_durations") or {}
        names = ["zero", "one", "two", "three", "four", "five"]
        row = {
            "id": r["id"], "start": r["start"], "end": r["end"], "tz": r.get("timezone_offset"),
            "day": local_day(r["start"], r.get("timezone_offset")), "sport": r.get("sport_name"),
            "score_state": r.get("score_state"), "strain": s.get("strain"),
            "avg_hr": s.get("average_heart_rate"), "max_hr": s.get("max_heart_rate"),
            "kilojoule": s.get("kilojoule"), "pct_recorded": s.get("percent_recorded"),
            "distance_m": s.get("distance_meter"), "alt_gain_m": s.get("altitude_gain_meter"),
            "updated_at": r.get("updated_at"), "raw": json.dumps(r)}
        for i, n in enumerate(names):
            row["z%d" % i] = z.get("zone_%s_milli" % n)
        self._upsert("workout", row)

    # ---- reads for the API ----
    def counts(self):
        with self.lock:
            return {t: self.db.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
                    for t in ("cycle", "recovery", "sleep", "workout")}

    def days(self, since=None):
        q = """
        SELECT c.day, c.id AS cycle_id, c.score_state AS cycle_state, c.strain, c.kilojoule,
               c.avg_hr, c.max_hr, c.tz, (c."end" IS NULL) AS in_progress,
               r.score_state AS recovery_state, r.recovery, r.rhr, r.hrv, r.spo2, r.skin_temp, r.calibrating,
               s.score_state AS sleep_state, s.tz AS sleep_tz,
               s.start AS sleep_start, s."end" AS sleep_end, s.in_bed_ms, s.awake_ms, s.light_ms,
               s.deep_ms, s.rem_ms, s.disturbances, s.need_ms, s.need_base_ms, s.resp_rate, s.performance,
               s.consistency, s.efficiency,
               (SELECT COALESCE(SUM(n.light_ms + n.deep_ms + n.rem_ms), 0) FROM sleep n
                 WHERE n.cycle_id = c.id AND n.nap = 1) AS nap_ms,
               (SELECT COUNT(*) FROM workout w WHERE w.day = c.day) AS workouts
        FROM cycle c
        LEFT JOIN recovery r ON r.cycle_id = c.id
        LEFT JOIN sleep s ON s.id = (
            SELECT id FROM sleep x WHERE x.cycle_id = c.id AND x.nap = 0
            ORDER BY (julianday(x."end") - julianday(x.start)) DESC LIMIT 1)
        {where}
        ORDER BY c.day
        """
        args = ()
        where = ""
        if since:
            where, args = "WHERE c.day >= ?", (since,)
        with self.lock:
            rows = self.db.execute(q.format(where=where), args).fetchall()
        # several cycles can land on one day (travel, very late nights) - keep the latest
        out = {}
        for r in rows:
            d = dict(r)
            d["cycles"] = out[r["day"]]["cycles"] + 1 if r["day"] in out else 1
            # provisional = WHOOP hasn't finished (or couldn't finish) scoring part of this day
            d["provisional"] = int(any(d.get(k) not in (None, "SCORED")
                                       for k in ("cycle_state", "recovery_state", "sleep_state")))
            out[r["day"]] = d
        return list(out.values())

    def sleeps(self, since=None):
        """Every sleep incl. naps (start/end/tz) - for regularity maths."""
        q = 'SELECT day, start, "end", tz, nap FROM sleep {} ORDER BY start'
        where, args = ("WHERE day >= ?", (since,)) if since else ("", ())
        with self.lock:
            return [dict(r) for r in self.db.execute(q.format(where), args).fetchall()]

    def score_states(self):
        out = {}
        with self.lock:
            for t in ("cycle", "recovery", "sleep", "workout"):
                out[t] = {r[0] or "NONE": r[1] for r in self.db.execute(
                    "SELECT score_state, COUNT(*) FROM %s GROUP BY score_state" % t)}
        return out

    def cycle_day_near(self, start_utc_iso):
        """Fit day of the cycle that started within ~10 minutes of the given UTC time, if any."""
        with self.lock:
            r = self.db.execute("SELECT day FROM cycle WHERE abs(julianday(start) - julianday(?)) < 0.007 "
                                "ORDER BY abs(julianday(start) - julianday(?)) LIMIT 1",
                                (start_utc_iso, start_utc_iso)).fetchone()
        return r[0] if r else None

    # ---- tags, notes ----
    def tag_defs(self):
        with self.lock:
            return [dict(r) for r in self.db.execute(
                "SELECT key, label, sort, archived, source FROM tag_def ORDER BY sort, label")]

    def add_tag_def(self, key, label, source="manual"):
        with self.lock:
            sort = self.db.execute("SELECT COALESCE(MAX(sort), 0) + 10 FROM tag_def").fetchone()[0]
            self.db.execute("INSERT OR IGNORE INTO tag_def (key, label, sort, source) VALUES (?,?,?,?)",
                            (key, label, sort, source))
            self.db.execute("UPDATE tag_def SET archived = 0 WHERE key = ?", (key,))
            self.db.commit()

    def archive_tag_def(self, key, archived=True):
        with self.lock:
            self.db.execute("UPDATE tag_def SET archived = ? WHERE key = ?", (1 if archived else 0, key))
            self.db.commit()

    def set_tag(self, day, key, value, source="manual"):
        now = datetime.now(timezone.utc).isoformat()
        with self.lock:
            if value is None:
                self.db.execute("DELETE FROM day_tag WHERE day = ? AND key = ?", (day, key))
            else:
                self.db.execute("INSERT OR REPLACE INTO day_tag VALUES (?,?,?,?,?)",
                                (day, key, 1 if value else 0, source, now))
            if source == "manual":   # touching a day = it was reviewed, so untouched tags that day mean "no"
                self.db.execute("INSERT INTO day_log (day, reviewed, updated) VALUES (?,1,?) "
                                "ON CONFLICT(day) DO UPDATE SET reviewed = 1, updated = excluded.updated",
                                (day, now))
            self.db.commit()

    def set_note(self, day, note):
        now = datetime.now(timezone.utc).isoformat()
        with self.lock:
            self.db.execute("INSERT INTO day_log (day, note, reviewed, updated) VALUES (?,?,1,?) "
                            "ON CONFLICT(day) DO UPDATE SET note = excluded.note, reviewed = 1, "
                            "updated = excluded.updated", (day, note or None, now))
            self.db.commit()

    def day_tags(self, since=None):
        out = {}
        where, args = ("WHERE day >= ?", (since,)) if since else ("", ())
        with self.lock:
            for r in self.db.execute("SELECT day, key, value, source FROM day_tag %s" % where, args):
                out.setdefault(r[0], {"tags": {}, "note": None, "reviewed": 0})["tags"][r[1]] = r[2]
            for r in self.db.execute("SELECT day, note, reviewed FROM day_log %s" % where, args):
                d = out.setdefault(r[0], {"tags": {}, "note": None, "reviewed": 0})
                d["note"], d["reviewed"] = r[1], r[2]
        return out

    def workouts(self, since=None):
        q = ('SELECT id, day, start, "end", tz, sport, score_state, strain, avg_hr, max_hr, kilojoule, '
             'distance_m, alt_gain_m, z0, z1, z2, z3, z4, z5 FROM workout {} ORDER BY start DESC')
        args = ()
        where = ""
        if since:
            where, args = "WHERE day >= ?", (since,)
        with self.lock:
            return [dict(r) for r in self.db.execute(q.format(where), args).fetchall()]


def since_for(days):
    if not days:
        return None
    return (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
