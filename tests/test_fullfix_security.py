"""task-90 安全回归：扩展 Origin 白名单、Host 准入、严格请求体边界、并发上限、HTML 附件 CSP。

只用临时目录作为 DATA/PROFILE，不读写正式 data/profile。
"""
import http.client
import json
import shutil
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

import jobkit as jk

EXT = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
TOKEN = "test-token-0123456789abcdef"


class _QuietHandler(jk.Handler):
    def log_message(self, *args, **kwargs):  # noqa: D401
        return


class SecurityBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="jobkit-sec-")
        root = Path(self.tmp.name)
        data = root / "data"
        profile = root / "profile"
        self.names = ("DATA", "JOBS", "REPORTS", "RESUMES", "GREETINGS", "INTERVIEW",
                      "SEARCH_DIR", "UI", "PROFILE", "TOKEN_FILE", "STORY_FILE", "KIND_DIR")
        self.saved = {n: getattr(jk, n) for n in self.names}
        jk.DATA = data
        jk.JOBS = data / "jobs"
        jk.REPORTS = data / "reports"
        jk.RESUMES = data / "resumes"
        jk.GREETINGS = data / "greetings"
        jk.INTERVIEW = data / "interview"
        jk.SEARCH_DIR = data / "search"
        jk.UI = root / "ui"
        jk.PROFILE = profile
        jk.TOKEN_FILE = data / ".capture_token"
        jk.STORY_FILE = profile / "stories.json"
        jk.KIND_DIR = {"report": jk.REPORTS, "resume": jk.RESUMES,
                       "greeting": jk.GREETINGS, "interview": jk.INTERVIEW}
        for d in (jk.DATA, jk.JOBS, jk.REPORTS, jk.RESUMES, jk.GREETINGS, jk.INTERVIEW,
                  jk.SEARCH_DIR, jk.UI, jk.PROFILE):
            d.mkdir(parents=True, exist_ok=True)
        jk.TOKEN_FILE.write_text(TOKEN + "\n", encoding="utf-8")
        self.server = jk.ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        try:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=5)
        finally:
            for n, v in self.saved.items():
                setattr(jk, n, v)
            self.tmp.cleanup()

    # ---- helpers ---------------------------------------------------------
    def request(self, method, path, *, origin=None, token=None, body=None, host=None,
                headers=None):
        hdrs = {"Host": host or f"127.0.0.1:{self.port}", "Connection": "close"}
        if origin:
            hdrs["Origin"] = origin
        if token:
            hdrs["X-Jobkit-Token"] = token
        raw = None
        if body is not None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        hs = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        try:
            obj = json.loads(data.decode("utf-8"))
        except Exception:
            obj = None
        return resp.status, hs, data, obj

    def raw_exchange(self, payload: bytes, *, shutdown=True, timeout=6):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=timeout)
        s.sendall(payload)
        if shutdown:
            s.shutdown(socket.SHUT_WR)
        chunks = []
        try:
            while True:
                b = s.recv(65536)
                if not b:
                    break
                chunks.append(b)
        except socket.timeout:
            pass
        finally:
            s.close()
        data = b"".join(chunks)
        head, _, body = data.partition(b"\r\n\r\n")
        try:
            status = int(head.split()[1])
        except Exception:
            status = 0
        return status, head, body


class ExtensionOriginTests(SecurityBase):
    def test_extension_origin_can_read_config(self):
        # 扩展读 /api/config 依赖 host_permissions，不需要 CORS 响应头；Host 校验必须放行。
        status, hs, _, obj = self.request("GET", "/api/config", origin=EXT)
        self.assertEqual(status, 200)
        self.assertEqual(obj.get("capture_token"), TOKEN)
        self.assertNotIn("access-control-allow-origin", hs)  # 不无谓反射（config 路由未带 CORS）

    def test_extension_origin_can_capture_with_token(self):
        # 扩展实际写入路径是 /api/capture；仅此路径反射扩展 Origin。
        status, hs, _, obj = self.request(
            "POST", "/api/capture", origin=EXT, token=TOKEN,
            body={"url": "https://example.com/job/ext-1", "title": "扩展写入回归",
                  "text": "在隔离测试里验证扩展 Origin 可用"})
        self.assertEqual(status, 200, obj)
        self.assertEqual(hs.get("access-control-allow-origin"), EXT)
        self.assertTrue(obj.get("ok"))
        self.assertEqual(len(list(jk.JOBS.glob("*.json"))), 1)

    def test_extension_origin_still_needs_capture_token(self):
        status, hs, _, obj = self.request(
            "POST", "/api/capture", origin=EXT,
            body={"url": "https://example.com/job/no-token", "title": "无令牌"})
        self.assertEqual(status, 403)
        self.assertEqual(hs.get("access-control-allow-origin"), EXT)
        self.assertIn("令牌", obj.get("error", ""))
        self.assertEqual(list(jk.JOBS.glob("*.json")), [])

    def test_extension_origin_cannot_write_other_apis(self):
        # 扩展 Origin 不得被当作其他写接口的通行证；/api/stories 无 CORS、直接 403。
        status, hs, _, obj = self.request(
            "POST", "/api/stories", origin=EXT, token=TOKEN,
            body={"action": "save", "story": {"title": "越权", "situation": "x"}})
        self.assertEqual(status, 403)
        self.assertEqual(obj.get("code"), "forbidden_origin")
        self.assertNotIn("access-control-allow-origin", hs)
        self.assertFalse(jk.STORY_FILE.exists())

    def test_extension_origin_not_reflected_on_data_get(self):
        # host_permissions 的扩展本就可读 /api/config；不额外让任意扩展经 CORS 读数据接口。
        status, hs, _, _ = self.request("GET", "/api/stories", origin=EXT)
        self.assertEqual(status, 200)
        self.assertNotIn("access-control-allow-origin", hs)

    def test_malformed_extension_origin_not_reflected(self):
        for bad in ("chrome-extension://abc", "chrome-extension://" + "A" * 32,
                    "chrome-extension://" + "a" * 32 + "/x",
                    "chrome-extension://" + "a" * 32 + ":1",
                    "chrome-extension://" + "a" * 31 + "z"):
            with self.subTest(bad=bad):
                status, hs, _, _ = self.request("GET", "/api/config", origin=bad)
                self.assertEqual(status, 200)
                self.assertNotIn("access-control-allow-origin", hs)

    def test_malformed_extension_origin_cannot_write_even_with_token(self):
        bad = "chrome-extension://abc"
        status, hs, _, obj = self.request(
            "POST", "/api/stories", origin=bad, token=TOKEN,
            body={"action": "save", "story": {"title": "x", "situation": "y"}})
        self.assertEqual(status, 403)
        self.assertEqual(obj.get("code"), "forbidden_origin")
        self.assertNotIn("access-control-allow-origin", hs)
        self.assertFalse(jk.STORY_FILE.exists())

    def test_foreign_origin_still_rejected_with_valid_token(self):
        status, hs, _, obj = self.request(
            "POST", "/api/stories", origin="https://evil.example", token=TOKEN,
            body={"action": "save", "story": {"title": "x", "situation": "y"}})
        self.assertEqual(status, 403)
        self.assertEqual(obj.get("code"), "forbidden_origin")
        self.assertFalse(jk.STORY_FILE.exists())

    def test_options_preflight_for_extension(self):
        status, hs, _, _ = self.request(
            "OPTIONS", "/api/capture", origin=EXT,
            headers={"Access-Control-Request-Method": "POST",
                     "Access-Control-Request-Headers": "content-type,x-jobkit-token"})
        self.assertEqual(status, 204)
        self.assertEqual(hs.get("access-control-allow-origin"), EXT)
        self.assertIn("POST", hs.get("access-control-allow-methods", ""))
        self.assertIn("X-Jobkit-Token", hs.get("access-control-allow-headers", ""))
        # 其他路径的扩展预检不反射
        status, hs2, _, _ = self.request(
            "OPTIONS", "/api/stories", origin=EXT,
            headers={"Access-Control-Request-Method": "POST"})
        self.assertEqual(status, 204)
        self.assertNotIn("access-control-allow-origin", hs2)

    def test_dns_rebinding_host_rejected_even_with_extension_origin(self):
        status, _, _, obj = self.request("GET", "/api/config", origin=EXT,
                                         host="evil.example")
        self.assertEqual(status, 403)
        self.assertEqual(obj.get("code"), "forbidden_host")
        # 回环但端口不对也拒绝
        status, _, _, obj = self.request("GET", "/api/config",
                                         host="127.0.0.1:1")
        self.assertEqual(status, 403)
        self.assertEqual(obj.get("code"), "forbidden_host")
        # 正确 Host 可用
        status, _, _, _ = self.request("GET", "/api/config")
        self.assertEqual(status, 200)


class RequestBoundaryTests(SecurityBase):
    def _post_head(self, extra: str):
        return (f"POST /api/stories HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{self.port}\r\n"
                f"Content-Type: application/json\r\n"
                f"{extra}\r\n").encode("utf-8")

    def test_negative_non_numeric_duplicate_and_chunked_content_length_rejected(self):
        cases = [
            ("Content-Length: -1\r\n", "{}"),
            ("Content-Length: abc\r\n", "{}"),
            ("Content-Length: 2.5\r\n", "{}"),
            ("Content-Length: 2\r\nContent-Length: 2\r\n", "{}"),
            ("Transfer-Encoding: chunked\r\n", "2\r\n{}\r\n0\r\n\r\n"),
            ("Content-Length: 2, 2\r\n", "{}"),
        ]
        for extra, body in cases:
            with self.subTest(extra=extra.strip()):
                payload = self._post_head(extra) + body.encode("utf-8")
                status, head, resp = self.raw_exchange(payload)
                self.assertEqual(status, 400, (head, resp))

    def test_non_utf8_or_non_dict_json_rejected(self):
        for body in (b"[]", b'"x"', b"not-json", b"\xff\xfe"):
            with self.subTest(body=body):
                payload = (self._post_head(f"Content-Length: {len(body)}\r\n") + body)
                status, head, resp = self.raw_exchange(payload)
                self.assertEqual(status, 400, (head, resp))

    def test_oversized_declared_body_gets_413_without_reading(self):
        payload = (f"POST /api/facts/check HTTP/1.1\r\n"
                   f"Host: 127.0.0.1:{self.port}\r\n"
                   f"Content-Type: application/json\r\n"
                   f"Content-Length: 6000000\r\n\r\n").encode("utf-8")
        status, head, resp = self.raw_exchange(payload)
        self.assertEqual(status, 413, (head, resp))

    def test_slow_body_is_cut_off(self):
        old = jk.REQUEST_READ_TIMEOUT
        jk.REQUEST_READ_TIMEOUT = 0.3
        try:
            payload = (f"POST /api/stories HTTP/1.1\r\n"
                       f"Host: 127.0.0.1:{self.port}\r\n"
                       f"Content-Type: application/json\r\n"
                       f"Content-Length: 50\r\n\r\n" + '{"a":').encode("utf-8")
            started = time.monotonic()
            status, head, resp = self.raw_exchange(payload, shutdown=False, timeout=5)
            elapsed = time.monotonic() - started
            self.assertEqual(status, 400, (head, resp))
            self.assertLess(elapsed, 4.0)
            self.assertIn("超时", resp.decode("utf-8", "replace"))
        finally:
            jk.REQUEST_READ_TIMEOUT = old

    def test_too_many_concurrent_requests_gets_503(self):
        held = 0
        try:
            for _ in range(jk.MAX_CONCURRENT_REQUESTS):
                self.assertTrue(jk._REQUEST_SLOTS.acquire(blocking=False))
                held += 1
            status, hs, _, obj = self.request("GET", "/api/config")
            self.assertEqual(status, 503)
            self.assertEqual(obj.get("code"), "server_busy")
            self.assertEqual(hs.get("retry-after"), "1")
        finally:
            for _ in range(held):
                jk._REQUEST_SLOTS.release()
        # 槽位释放后应恢复正常
        status, _, _, _ = self.request("GET", "/api/config")
        self.assertEqual(status, 200)


class HtmlAttachmentCspTests(SecurityBase):
    def test_recovered_html_is_sandboxed(self):
        (jk.RESUMES / "job-abc123.html").write_text(
            "<html><body><script>fetch('/api/config')</script>hi</body></html>",
            encoding="utf-8")
        status, hs, raw, _ = self.request("GET", "/api/file/job-abc123/resume.html")
        self.assertEqual(status, 200)
        self.assertTrue(raw.startswith(b"<html>"))
        csp = hs.get("content-security-policy", "")
        self.assertIn("sandbox", csp)
        self.assertIn("default-src 'none'", csp)
        self.assertNotIn("allow-scripts", csp)
        self.assertNotIn("allow-same-origin", csp)
        self.assertEqual(hs.get("x-content-type-options"), "nosniff")

    def test_markdown_artifact_still_served_plainly(self):
        (jk.REPORTS / "job-abc123.md").write_text("# 报告\n正文", encoding="utf-8")
        status, hs, raw, _ = self.request("GET", "/api/file/job-abc123/report.md")
        self.assertEqual(status, 200)
        self.assertTrue(raw.startswith("# 报告".encode("utf-8")))
        self.assertNotIn("content-security-policy", hs)


if __name__ == "__main__":
    unittest.main()
