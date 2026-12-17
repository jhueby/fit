"""Runs Fit against made-up data on a spare local port and checks the routes and the access rules."""
import http.client
import importlib
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


class FitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        db = os.path.join(cls.tmp.name, "demo.db")
        subprocess.run([sys.executable, os.path.join(ROOT, "dev", "seed_demo.py"), db], check=True, stdout=subprocess.DEVNULL)
        os.environ.update({"FIT_DB": db, "FIT_NO_SYNC": "1", "FIT_ALLOW": "127.0.0.1"})
        cls.app = importlib.import_module("app")
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), cls.app.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        self.app.ALLOW, self.app.TUNNEL, self.app.HA_IPS = self.app.nets("127.0.0.1"), [], []

    def req(self, path, method="GET", headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=20)
        c.request(method, path, headers=headers or {})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body

    def test_pages_and_api(self):
        for path in ("/", "/privacy", "/static/app.js", "/api/status", "/api/days?days=30", "/api/workouts?days=30",
                     "/api/insights", "/api/tags", "/api/ha", "/export.csv"):
            status, body = self.req(path)
            self.assertEqual(status, 200, path)
            self.assertTrue(body, path)

    def test_static_stays_in_its_folder(self):
        self.assertEqual(self.req("/static/../app.py")[0], 404)

    def test_unknown_address_is_refused(self):
        self.app.ALLOW = self.app.nets("10.9.8.0/24")
        self.assertEqual(self.req("/api/days")[0], 403)
        self.assertEqual(self.req("/api/sync", "POST", {"X-Fit": "1"})[0], 403)

    def test_tunnel_needs_access_header(self):
        self.app.TUNNEL = self.app.nets("127.0.0.0/8")
        self.assertEqual(self.req("/api/days")[0], 403)
        self.assertEqual(self.req("/api/days", headers={"Cf-Access-Jwt-Assertion": "x"})[0], 200)

    def test_home_assistant_reads_one_route(self):
        self.app.ALLOW, self.app.HA_IPS = self.app.nets("10.9.8.7"), self.app.nets("127.0.0.1")
        self.assertEqual(self.req("/api/ha")[0], 200)
        self.assertEqual(self.req("/api/days")[0], 403)

    def test_post_needs_custom_header(self):
        self.assertEqual(self.req("/api/sync", "POST")[0], 400)


if __name__ == "__main__":
    unittest.main()
