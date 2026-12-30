# -*- coding: utf-8 -*-
"""流式 Chat Completions 的单元测试（本地假服务，不联网、不读写真实配置）。"""
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_ai as ja  # noqa: E402


class _State:
    mode = "sse"
    last_payload = None


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        try:
            _State.last_payload = json.loads(raw.decode("utf-8"))
        except Exception:
            _State.last_payload = None
        if _State.mode == "sse":
            events = [
                {"id": "chatcmpl-test", "choices": [{"delta": {"content": "你"}, "finish_reason": None}]},
                {"choices": [{"delta": {"content": "好"}, "finish_reason": None}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}},
            ]
            body = "".join("data: " + json.dumps(e, ensure_ascii=False) + "\n\n" for e in events)
            body += "data: [DONE]\n\n"
            data = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif _State.mode == "json":
            data = json.dumps({
                "id": "chatcmpl-json", "choices": [{"message": {"content": "普通返回"},
                                                   "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
            }, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            data = json.dumps({"error": {"message": "bad key"}}).encode("utf-8")
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)


class StreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.cfg = {"base_url": "http://127.0.0.1:%d/v1" % cls.port,
                   "model": "test-model", "api_key": "sk-test-not-real"}

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        _State.mode = "sse"
        _State.last_payload = None

    def test_sse_accumulates_and_streams_deltas(self):
        got = []
        r = ja.chat_completion_stream(self.cfg, [{"role": "user", "content": "hi"}],
                                      on_delta=got.append)
        self.assertEqual(got, ["你", "好"])
        self.assertEqual(r["content"], "你好")
        self.assertEqual(r["finish_reason"], "stop")
        self.assertEqual(r["response_id"], "chatcmpl-test")
        self.assertEqual(r["usage"]["total_tokens"], 7)
        self.assertTrue(_State.last_payload["stream"])

    def test_plain_json_fallback_also_calls_on_delta_once(self):
        _State.mode = "json"
        got = []
        r = ja.chat_completion_stream(self.cfg, [{"role": "user", "content": "hi"}],
                                      on_delta=got.append)
        self.assertEqual(got, ["普通返回"])
        self.assertEqual(r["content"], "普通返回")

    def test_http_error_is_ai_error(self):
        _State.mode = "error"
        with self.assertRaises(ja.AIError) as cm:
            ja.chat_completion_stream(self.cfg, [{"role": "user", "content": "hi"}])
        self.assertIn("API Key", str(cm.exception))
        self.assertEqual(cm.exception.status, 400)

    def test_run_ai_uses_stream_when_callback_given(self):
        def fake_stream(cfg, messages, on_delta=None):
            on_delta("您好")
            return {"content": "您好，这是一段测试开场白。" * 12, "usage": {}, "finish_reason": "stop",
                    "latency_ms": 1}

        cfg = {"base_url": "http://example.invalid/v1", "model": "test-model"}
        with mock.patch.object(ja, "_effective", return_value=cfg), \
                mock.patch.object(ja, "build_messages", return_value=[{"role": "user", "content": "hi"}]), \
                mock.patch.object(ja, "chat_completion_stream", side_effect=fake_stream) as stream_call, \
                mock.patch.object(ja, "chat_completion") as plain_call:
            got = []
            r = ja.run_ai("greeting", {"title": "抖音运营", "company": "测试公司"}, on_delta=got.append)
        self.assertTrue(stream_call.called)
        self.assertFalse(plain_call.called)
        self.assertEqual(got, ["您好"])
        self.assertEqual(r["kind"], "greeting")


if __name__ == "__main__":
    unittest.main()
