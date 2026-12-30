# -*- coding: utf-8 -*-
"""CORS: 只允许本机同源，避免任意网页或 DNS rebinding 读取玄学出生资料。"""
import http.client
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit  # noqa: E402
import jobkit_oracle as jo  # noqa: E402


class _QuietHandler(jobkit.Handler):
    def log_message(self, fmt, *args):
        pass


class CorsSameOriginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
        cls.port = cls.server.server_address[1]
        cls.origin = "http://127.0.0.1:%d" % cls.port
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(jo, "DATA", Path(self.tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.profile = {
            "label": "合成档案（非真实）", "gender": "female", "calendar": "solar",
            "birth": "1995-08-15", "time": "10:30", "is_leap_month": False,
            "birth_place": "上海", "longitude": 121.47,
            "true_solar_time": False, "zi_mode": "zichu",
        }
        code, body = jo.handle_api("POST", "/api/oracle/profiles", data=self.profile, token_ok=True)
        self.assertEqual(code, 200, body)
        self.pid = body["profile"]["id"]
        code, body = jo.handle_api("POST", "/api/oracle/readings", data={
            "module": "bazi", "profile_id": self.pid,
            "input": {"year": 1995, "month": 8, "day": 15, "hour": 10, "minute": 30,
                      "calendar": "solar", "gender": "female", "zi_mode": "zichu"},
            "question": "结合盘面，这轮求职我该先准备什么？",
        }, token_ok=True)
        self.assertEqual(code, 200, body)
        self.rid = body["reading"]["id"]

    def request(self, method, path, origin=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {}
        if origin:
            headers["Origin"] = origin
        if host:
            headers["Host"] = host
        if method == "OPTIONS":
            headers.update({"Access-Control-Request-Method": "GET"})
        try:
            conn.request(method, path, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
        finally:
            conn.close()

    def test_foreign_origin_cannot_read_profile_pii(self):
        st, hdrs, raw = self.request(
            "GET", "/api/oracle/profiles", origin="https://evil.example")
        self.assertEqual(st, 200)
        self.assertIn("1995-08-15", raw.decode("utf-8"))
        self.assertNotIn("access-control-allow-origin", hdrs)
        self.assertNotIn("access-control-allow-private-network", hdrs)

    def test_foreign_origin_cannot_read_single_reading(self):
        st, hdrs, raw = self.request(
            "GET", "/api/oracle/readings/" + self.rid, origin="https://evil.example")
        self.assertEqual(st, 200)
        self.assertIn("1995", raw.decode("utf-8"))
        self.assertNotIn("access-control-allow-origin", hdrs)
        self.assertNotIn("access-control-allow-private-network", hdrs)

    def test_dns_rebinding_same_host_header_is_not_allowlisted(self):
        fake = "evil.example:%d" % self.port
        st, hdrs, raw = self.request(
            "GET", "/api/oracle/profiles",
            origin="http://" + fake, host=fake)
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(raw.decode("utf-8")).get("code"), "forbidden_host")
        self.assertNotIn("access-control-allow-origin", hdrs)
        self.assertNotIn("access-control-allow-private-network", hdrs)

    def test_non_loopback_host_header_is_rejected(self):
        for host in ("evil.example", "evil.example:%d" % self.port,
                     "127.0.0.1.evil.example:%d" % self.port,
                     "127.0.0.1@evil.example:%d" % self.port):
            with self.subTest(host=host):
                st, hdrs, raw = self.request("GET", "/api/oracle/profiles",
                                             origin=self.origin, host=host)
                self.assertEqual(st, 403)
                self.assertEqual(json.loads(raw.decode("utf-8")).get("code"), "forbidden_host")

    def test_loopback_host_must_match_listening_port(self):
        for host in ("127.0.0.1", "127.0.0.1:%d" % (self.port + 1)):
            with self.subTest(host=host):
                st, hdrs, raw = self.request("GET", "/api/oracle/profiles",
                                             origin=self.origin, host=host)
                self.assertEqual(st, 403, raw)
                self.assertEqual(json.loads(raw.decode("utf-8")).get("code"), "forbidden_host")
        local_origin = "http://localhost:%d" % self.port
        st, hdrs, raw = self.request("GET", "/api/oracle/profiles",
                                     origin=local_origin, host="localhost:%d" % self.port)
        self.assertEqual(st, 200, raw)
        self.assertEqual(hdrs.get("access-control-allow-origin"), local_origin)

    def test_loopback_origin_with_other_host_alias_is_not_same_origin(self):
        origin = "http://localhost:%d" % self.port
        st, hdrs, raw = self.request("GET", "/api/oracle/profiles", origin=origin)
        self.assertEqual(st, 200)
        self.assertNotIn("access-control-allow-origin", hdrs)

    def test_https_loopback_origin_is_not_same_http_origin(self):
        origin = "https://127.0.0.1:%d" % self.port
        st, hdrs, raw = self.request("GET", "/api/oracle/profiles", origin=origin)
        self.assertEqual(st, 200)
        self.assertNotIn("access-control-allow-origin", hdrs)

    def test_same_origin_get_is_allowed(self):
        st, hdrs, raw = self.request("GET", "/api/oracle/profiles", origin=self.origin)
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("access-control-allow-origin"), self.origin)
        self.assertEqual(hdrs.get("vary"), "Origin")
        self.assertEqual(hdrs.get("access-control-allow-private-network"), "true")

    def test_foreign_origin_preflight_gets_no_cors_permission(self):
        st, hdrs, raw = self.request(
            "OPTIONS", "/api/oracle/profiles", origin="https://evil.example")
        self.assertEqual(st, 204)
        self.assertEqual(raw, b"")
        self.assertNotIn("access-control-allow-origin", hdrs)
        self.assertNotIn("access-control-allow-private-network", hdrs)
        self.assertNotIn("access-control-allow-methods", hdrs)

    def test_same_origin_preflight_is_allowed(self):
        st, hdrs, raw = self.request("OPTIONS", "/api/oracle/profiles", origin=self.origin)
        self.assertEqual(st, 204)
        self.assertEqual(hdrs.get("access-control-allow-origin"), self.origin)
        self.assertIn("GET", hdrs.get("access-control-allow-methods", ""))
        self.assertEqual(hdrs.get("access-control-allow-private-network"), "true")

    def test_config_never_reflects_foreign_origin(self):
        st, hdrs, raw = self.request("GET", "/api/config", origin="https://evil.example")
        self.assertEqual(st, 200)
        self.assertNotIn("access-control-allow-origin", hdrs)


if __name__ == "__main__":
    unittest.main(verbosity=2)
