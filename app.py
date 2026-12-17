"""Fit - a personal, self-hosted dashboard for your own WHOOP data. Standard library only.

Env: FIT_PORT, FIT_DB, WHOOP_CLIENT_ID, WHOOP_CLIENT_SECRET, WHOOP_REDIRECT_URI,
     FIT_ALLOW (comma list of client IPs or CIDR ranges allowed to talk to the server at all),
     FIT_TUNNEL (subset of FIT_ALLOW that are cloudflared connectors: they must carry an Access JWT),
     FIT_HA (comma list of IPs - Home Assistant - allowed to read /api/ha and nothing else).
"""
import csv
import io
import ipaddress
import json
import logging
import os
import re
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import analytics
from store import Store, since_for
from whoop import Whoop

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
PORT = int(os.environ.get("FIT_PORT", "8099"))


def nets(text):
    """'10.0.0.5, 10.0.1.0/24' -> networks. A typo stops Fit at startup rather than opening it up."""
    return [ipaddress.ip_network(part.strip(), strict=False) for part in text.split(",") if part.strip()]


def within(ip, networks):
    addr = ipaddress.ip_address(ip)
    return any(addr in n for n in networks)


ALLOW = nets(os.environ.get("FIT_ALLOW", "127.0.0.1"))
TUNNEL = nets(os.environ.get("FIT_TUNNEL", ""))
HA_IPS = nets(os.environ.get("FIT_HA", ""))
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
KEY_RE = re.compile(r"^[a-z0-9_]{1,40}$")
MAX_BODY = 2 * 1024 * 1024
# WHOOP journal export question text -> (tag key, label)
JOURNAL_MAP = {
    "have any alcoholic drinks?": ("alcohol", "Alcohol"),
    "consumed caffeine?": ("caffeine", "Caffeine"),
    "ate food close to bedtime?": ("late_meal", "Late meal"),
    "read (non-screened device) while in bed?": ("read_in_bed", "Read in bed (paper / e-ink)"),
    "consumed protein?": ("protein", "Protein"),
}
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
         ".jpg": "image/jpeg", ".ico": "image/x-icon", ".json": "application/json",
         ".webmanifest": "application/manifest+json"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("fit")
store = Store(os.environ.get("FIT_DB", os.path.join(HERE, "fit.db")))
whoop = Whoop(store, os.environ.get("WHOOP_CLIENT_ID", ""), os.environ.get("WHOOP_CLIENT_SECRET", ""),
              os.environ.get("WHOOP_REDIRECT_URI", "http://localhost:8099/auth/callback"))

DAY_FIELDS = ["day", "recovery", "hrv", "rhr", "spo2", "skin_temp", "resp_rate", "strain", "kilojoule",
              "avg_hr", "max_hr", "sleep_start", "sleep_end", "in_bed_ms", "awake_ms", "light_ms",
              "deep_ms", "rem_ms", "nap_ms", "need_ms", "disturbances", "performance", "consistency",
              "efficiency", "workouts", "calibrating"]


def _valid_day(v):
    if not (isinstance(v, str) and DAY_RE.match(v)):
        return False
    try:
        datetime.strptime(v, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def _int(v, default):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


class Handler(BaseHTTPRequestHandler):
    server_version = "fit"
    sys_version = ""

    def log_message(self, fmt, *args):  # no access log: health data + paths stay out of journald
        pass

    # ---- plumbing ----
    def _allowed(self):
        ip = self.client_address[0]
        if not within(ip, ALLOW):
            return False
        if within(ip, TUNNEL) and not self.headers.get("Cf-Access-Jwt-Assertion"):
            return False
        return True

    def _send(self, code, body=b"", ctype="text/plain; charset=utf-8", headers=None):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, separators=(",", ":")), "application/json")

    def _redirect(self, where):
        self._send(302, "", headers={"Location": where})

    def _static(self, name):
        path = os.path.realpath(os.path.join(STATIC, name))
        if not path.startswith(STATIC + os.sep) or not os.path.isfile(path):
            return self._send(404, "not found")
        ctype = TYPES.get(os.path.splitext(path)[1].lower(), "application/octet-stream")
        with open(path, "rb") as f:
            self._send(200, f.read(), ctype)

    # ---- routes ----
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urlparse(self.path)
        p = url.path
        if p == "/healthz":
            return self._send(200, "ok")
        if p == "/api/ha" and within(self.client_address[0], HA_IPS):
            return self._json(analytics.ha_state(store, whoop.connected()))
        if not self._allowed():
            return self._send(403, "forbidden")
        q = parse_qs(url.query)
        if p == "/":
            return self._static("index.html")
        if p == "/privacy":
            return self._static("privacy.html")
        if p.startswith("/static/"):
            return self._static(p[len("/static/"):])
        if p == "/auth/login":
            if not whoop.client_id or not whoop.client_secret:
                return self._send(500, "WHOOP client credentials are not configured")
            return self._redirect(whoop.authorize_url())
        if p == "/auth/callback":
            return self._callback(q)
        if p == "/api/status":
            return self._json(self._status())
        if p == "/api/days":
            days = _int(q.get("days", ["90"])[0], 90)
            return self._json(store.days(since_for(days)))
        if p == "/api/workouts":
            days = _int(q.get("days", ["90"])[0], 90)
            return self._json(store.workouts(since_for(days)))
        if p == "/api/insights":
            return self._json(analytics.build(store, whoop.connected()))
        if p == "/api/ha":
            return self._json(analytics.ha_state(store, whoop.connected()))
        if p == "/api/tags":
            days = _int(q.get("days", ["120"])[0], 120)
            return self._json({"defs": store.tag_defs(), "days": store.day_tags(since_for(days))})
        if p == "/export.csv":
            return self._export()
        return self._send(404, "not found")

    def do_POST(self):
        p = urlparse(self.path).path
        if not self._allowed():
            return self._send(403, "forbidden")
        # simple CSRF guard: browsers can't add custom headers cross-site without a preflight
        if self.headers.get("X-Fit") != "1":
            return self._send(400, "missing header")
        if p == "/api/sync":
            if not whoop.connected():
                return self._json({"started": False, "error": "not connected"}, 409)
            threading.Thread(target=whoop.sync, daemon=True).start()
            return self._json({"started": True})
        if p == "/api/disconnect":
            whoop.disconnect()
            return self._json({"disconnected": True})
        n = _int(self.headers.get("Content-Length"), 0)
        if n < 0 or n > MAX_BODY:
            return self._send(413, "too large")
        raw = self.rfile.read(n) if n else b""
        if p == "/api/journal/import":
            return self._json(self._import_journal(raw.decode("utf-8-sig", "replace")))
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            return self._send(400, "bad json")
        if not isinstance(body, dict):
            return self._send(400, "bad json")
        day = body.get("day")
        if p in ("/api/tag", "/api/note") and not _valid_day(day):
            return self._send(400, "bad day")
        if p == "/api/tag":
            key, val = body.get("key"), body.get("value")
            if not (isinstance(key, str) and KEY_RE.match(key)) or val not in (None, 0, 1, True, False) \
                    or key not in {d["key"] for d in store.tag_defs()}:
                return self._send(400, "bad tag")
            store.set_tag(day, key, val)
            return self._json({"ok": True})
        if p == "/api/note":
            note = body.get("note") or ""
            if not isinstance(note, str):
                return self._send(400, "bad note")
            store.set_note(day, note.strip()[:1000])
            return self._json({"ok": True})
        if p == "/api/tagdef":
            if isinstance(body.get("key"), str) and KEY_RE.match(body["key"]) and "archived" in body:
                store.archive_tag_def(body["key"], bool(body["archived"]))
                return self._json({"ok": True})
            label = body.get("label")
            if not isinstance(label, str) or not label.strip():
                return self._send(400, "bad label")
            label = label.strip()[:40]
            key = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")[:40] or "tag"
            store.add_tag_def(key, label)
            return self._json({"ok": True, "key": key})
        return self._send(405, "method not allowed")

    def _import_journal(self, text):
        """WHOOP export journal_entries.csv -> day tags (yes = 1, no = 0) + notes."""
        try:
            rows = list(csv.DictReader(io.StringIO(text)))
        except csv.Error:
            return {"ok": False, "error": "not a CSV file"}
        need = {"Cycle start time", "Cycle timezone", "Question text", "Answered yes"}
        if not rows or not need.issubset(rows[0].keys()):
            return {"ok": False, "error": "expected WHOOP's journal_entries.csv"}
        defs = {d["key"] for d in store.tag_defs()}
        days, answers, matched, created = set(), 0, 0, []
        notes = {}
        for r in rows:
            try:
                local = datetime.strptime(r["Cycle start time"].strip()[:19], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            m = re.match(r"^UTC([+-])(\d{2}):(\d{2})$", (r.get("Cycle timezone") or "").strip())
            day = None
            if m:
                off = timedelta(hours=int(m.group(2)), minutes=int(m.group(3))) * (1 if m.group(1) == "+" else -1)
                day = store.cycle_day_near((local - off).strftime("%Y-%m-%dT%H:%M:%S.000Z"))
                matched += 1 if day else 0
            day = day or (local + timedelta(hours=12)).date().isoformat()
            qtext = (r.get("Question text") or "").strip()
            if not qtext:
                continue
            key, label = JOURNAL_MAP.get(qtext.lower(), (None, None))
            if not key:
                key = re.sub(r"[^a-z0-9]+", "_", qtext.lower()).strip("_")[:40] or "journal"
                label = qtext.rstrip("?")[:40]
            if key not in defs:
                store.add_tag_def(key, label, source="journal")
                defs.add(key)
                created.append(label)
            yes = (r.get("Answered yes") or "").strip().lower() in ("true", "yes", "1")
            store.set_tag(day, key, 1 if yes else 0, source="journal")
            answers += 1
            days.add(day)
            if (r.get("Notes") or "").strip():
                notes.setdefault(day, []).append("%s %s" % (qtext, r["Notes"].strip()))
        existing = store.day_tags()
        for day, items in notes.items():
            cur = (existing.get(day) or {}).get("note") or ""
            add = [i for i in items if i not in cur]
            if add:
                store.set_note(day, (cur + "\n" if cur else "") + "\n".join(add))
        return {"ok": True, "answers": answers, "days": len(days), "matched_cycles": matched,
                "new_tags": created}

    def _callback(self, q):
        err = q.get("error", [None])[0]
        if err:
            store.put("auth_error", "WHOOP returned: %s" % err[:100])
            return self._redirect("/?auth=error")
        if not whoop.check_state(q.get("state", [None])[0]):
            store.put("auth_error", "sign-in link expired or state mismatch - try Connect again")
            return self._redirect("/?auth=error")
        code = q.get("code", [None])[0]
        if not code:
            return self._redirect("/?auth=error")
        try:
            whoop.exchange_code(code)
        except Exception as e:
            log.error("code exchange failed: %s", e)
            store.put("auth_error", str(e)[:300])
            return self._redirect("/?auth=error")
        threading.Thread(target=whoop.sync, kwargs={"full": True}, daemon=True).start()
        return self._redirect("/?auth=ok")

    def _status(self):
        return {
            "connected": whoop.connected(),
            "configured": bool(whoop.client_id and whoop.client_secret),
            "syncing": bool(store.get("syncing")),
            "last_sync": store.get("last_sync"),
            "last_sync_records": store.get("last_sync_records"),
            "sync_error": store.get("sync_error"),
            "auth_error": store.get("auth_error"),
            "profile": store.get("profile") or {},
            "body": store.get("body") or {},
            "counts": store.counts(),
        }

    def _export(self):
        buf = io.StringIO()
        defs = store.tag_defs()
        tags = store.day_tags()
        w = csv.DictWriter(buf, fieldnames=DAY_FIELDS + ["provisional"] + ["tag_" + d["key"] for d in defs] + ["note"],
                           extrasaction="ignore")
        w.writeheader()
        for row in store.days():
            t = tags.get(row["day"]) or {}
            for d in defs:
                row["tag_" + d["key"]] = (t.get("tags") or {}).get(d["key"])
            row["note"] = t.get("note")
            w.writerow(row)
        self._send(200, buf.getvalue(), "text/csv; charset=utf-8",
                   {"Content-Disposition": 'attachment; filename="fit-days.csv"'})


def main():
    if os.environ.get("FIT_NO_SYNC") != "1":
        threading.Thread(target=whoop.loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    log.info("fit listening on :%d", PORT)
    srv.serve_forever()


if __name__ == "__main__":
    main()
