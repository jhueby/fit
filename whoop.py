"""WHOOP v2 API client: OAuth (authorization code + rotating refresh tokens) and sync."""
import json
import logging
import secrets
import string
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

AUTH_URL = "https://api.prod.whoop.com/oauth/oauth2/auth"
TOKEN_URL = "https://api.prod.whoop.com/oauth/oauth2/token"
API = "https://api.prod.whoop.com/developer"
SCOPES = ("offline read:recovery read:cycles read:sleep read:workout "
          "read:profile read:body_measurement")
UA = "fit-personal/1.0"
COLLECTIONS = (  # (path, store method)
    ("/v2/cycle", "save_cycle"),
    ("/v2/recovery", "save_recovery"),
    ("/v2/activity/sleep", "save_sleep"),
    ("/v2/activity/workout", "save_workout"),
)
log = logging.getLogger("fit.whoop")


class AuthError(Exception):
    pass


class Whoop:
    def __init__(self, store, client_id, client_secret, redirect_uri):
        self.store = store
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.refresh_lock = threading.Lock()   # WHOOP rotates refresh tokens: never refresh twice at once
        self.sync_lock = threading.Lock()
        self.states = {}                        # state -> expiry (single-use, 10 min)
        self.last_call = 0.0

    # ---------------- OAuth ----------------
    def authorize_url(self):
        now = time.time()
        self.states = {s: t for s, t in self.states.items() if t > now}
        alphabet = string.ascii_letters + string.digits
        state = "".join(secrets.choice(alphabet) for _ in range(8))  # WHOOP: state must be 8 chars
        self.states[state] = now + 600
        q = urllib.parse.urlencode({
            "response_type": "code", "client_id": self.client_id,
            "redirect_uri": self.redirect_uri, "scope": SCOPES, "state": state})
        return AUTH_URL + "?" + q

    def check_state(self, state):
        exp = self.states.pop(state or "", 0)
        return exp > time.time()

    def _token_request(self, form):
        body = urllib.parse.urlencode(dict(form, client_id=self.client_id,
                                           client_secret=self.client_secret)).encode()
        req = urllib.request.Request(TOKEN_URL, data=body, method="POST", headers={
            "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json",
            "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                tok = json.load(r)
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode("utf-8", "replace")
            raise AuthError("token endpoint HTTP %s: %s" % (e.code, detail)) from None
        if "access_token" not in tok:
            raise AuthError("token endpoint returned no access_token")
        tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600)) - 120
        if not tok.get("refresh_token"):
            old = self.store.get("token") or {}
            tok["refresh_token"] = old.get("refresh_token")
        self.store.put("token", tok)            # persist the rotated refresh token before anything else
        return tok

    def exchange_code(self, code):
        self._token_request({"grant_type": "authorization_code", "code": code,
                             "redirect_uri": self.redirect_uri})
        self.store.delete("auth_error")

    def access_token(self):
        tok = self.store.get("token")
        if not tok:
            raise AuthError("not connected")
        if tok["expires_at"] > time.time():
            return tok["access_token"]
        with self.refresh_lock:
            tok = self.store.get("token")      # another thread may have refreshed meanwhile
            if tok["expires_at"] > time.time():
                return tok["access_token"]
            if not tok.get("refresh_token"):
                raise AuthError("no refresh token (was the offline scope granted?)")
            return self._token_request({"grant_type": "refresh_token",
                                        "refresh_token": tok["refresh_token"],
                                        "scope": "offline"})["access_token"]

    def connected(self):
        return bool(self.store.get("token"))

    def disconnect(self):
        try:
            self._call("DELETE", "/v2/user/access")
        except Exception as e:  # still forget the tokens locally
            log.warning("revoke failed: %s", e)
        self.store.delete("token")

    # ---------------- API ----------------
    def _call(self, method, path, params=None, retried=False):
        gap = 0.7 - (time.time() - self.last_call)   # stay well under 100 req/min
        if gap > 0:
            time.sleep(gap)
        self.last_call = time.time()
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        req = urllib.request.Request(url, method=method, headers={
            "Authorization": "Bearer " + self.access_token(), "Accept": "application/json",
            "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                data = r.read()
                return json.loads(data) if data else None
        except urllib.error.HTTPError as e:
            if e.code == 401 and not retried:
                tok = self.store.get("token") or {}
                tok["expires_at"] = 0
                self.store.put("token", tok)
                return self._call(method, path, params, True)
            if e.code == 429 and not retried:
                wait = int(e.headers.get("X-RateLimit-Reset") or 60)
                log.warning("rate limited, sleeping %ss", wait)
                time.sleep(min(max(wait, 5), 300))
                return self._call(method, path, params, True)
            raise

    def _collection(self, path, start=None):
        params = {"limit": 25}
        if start:
            params["start"] = start
        while True:
            page = self._call("GET", path, params)
            for rec in page.get("records") or []:
                yield rec
            nxt = page.get("next_token")
            if not nxt:
                return
            params["nextToken"] = nxt

    # ---------------- sync ----------------
    def sync(self, full=False):
        """Pull new/updated records. First run (or full=True) backfills all history."""
        if not self.sync_lock.acquire(blocking=False):
            return False
        try:
            self.store.put("syncing", True)
            started = datetime.now(timezone.utc)
            last = self.store.get("last_sync")
            start = None
            if last and not full:
                # rescoring can touch the last few days - re-read a window, upsert is idempotent
                start = (datetime.fromisoformat(last) - timedelta(days=4)).strftime(
                    "%Y-%m-%dT%H:%M:%S.000Z")
            n = 0
            for path, method in COLLECTIONS:
                save = getattr(self.store, method)
                for rec in self._collection(path, start):
                    save(rec)
                    n += 1
                    if n % 100 == 0:
                        self.store.commit()
                self.store.commit()
            prof = self._call("GET", "/v2/user/profile/basic") or {}
            body = self._call("GET", "/v2/user/measurement/body") or {}
            self.store.put("profile", {"first_name": prof.get("first_name")})
            self.store.put("body", body)
            self.store.put("last_sync", started.isoformat())
            self.store.put("last_sync_records", n)
            self.store.delete("sync_error")
            self.store.log_sync(True, n)
            log.info("sync ok: %d records (%s)", n, "full" if start is None else "since " + start)
            return True
        except AuthError as e:
            self.store.put("sync_error", str(e))
            self.store.log_sync(False, error="auth")
            log.error("sync auth error: %s", e)
        except Exception as e:  # keep the loop alive; surface the error in /api/status
            self.store.put("sync_error", "%s: %s" % (type(e).__name__, e))
            self.store.log_sync(False, error=type(e).__name__)
            log.exception("sync failed")
        finally:
            self.store.put("syncing", False)
            self.sync_lock.release()
        return False

    def loop(self, every=900):
        while True:
            if self.connected():
                self.sync()
            time.sleep(every)
