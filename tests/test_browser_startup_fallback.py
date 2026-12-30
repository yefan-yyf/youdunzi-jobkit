# -*- coding: utf-8 -*-
"""受控 Chrome 启动边界：标准模式失败默认停止；只有明确单次同意才用 no-sandbox。纯单测，不启动真实 Chrome。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_browser as jb  # noqa: E402


class BrowserStartupFallbackTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="browser-startup-")
        self.addCleanup(self._tmp.cleanup)
        self.data = Path(self._tmp.name)
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)
        os.environ.pop("JOBKIT_CHROME_NO_SANDBOX", None)
        os.environ.pop("JOBKIT_CHROME_STABILITY_SECONDS", None)
        for patcher in (
            mock.patch.object(jb, "get_session", return_value=None),
            mock.patch.object(jb, "find_chrome", return_value="/tmp/fake-chrome"),
            mock.patch.object(jb, "_write_json", wraps=jb._write_json),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_launch_args_standard_fallback_and_headless(self):
        standard = jb._chrome_launch_args("chrome", Path("/tmp/p"), 9223, False, False)
        fallback = jb._chrome_launch_args("chrome", Path("/tmp/p"), 9223, False, True)
        headless = jb._chrome_launch_args("chrome", Path("/tmp/p"), 9223, True, False)
        self.assertNotIn("--no-sandbox", standard)
        self.assertNotIn("--disable-gpu", standard)
        self.assertIn("--remote-debugging-port=9223", standard)
        for flag in ("--no-sandbox", "--disable-gpu", "--disable-crash-reporter", "--disable-breakpad"):
            self.assertIn(flag, fallback)
            self.assertIn(flag, headless)
        self.assertIn("--headless=new", headless)

    def test_crashed_standard_start_stops_without_sandbox_retry_and_is_retryable(self):
        p = SimpleNamespace(pid=43210)
        calls = []
        def start(chrome, profile, port, headless, no_sandbox, start_url, stability_seconds=None):
            calls.append({"port": port, "headless": headless, "no_sandbox": no_sandbox,
                          "start_url": start_url, "stable": stability_seconds})
            if len(calls) == 1:
                raise jb.BrowserError("标准模式刚启动就退出了（退出码 6）")
            return p
        with mock.patch.object(jb, "_start_chrome_attempt", side_effect=start), \
             mock.patch.object(jb, "_pick_port", side_effect=[9223, 9224]), \
             mock.patch.object(jb, "new_tab") as nt:
            with self.assertRaises(jb.BrowserError) as cm:
                jb.ensure_browser(self.data, 9223, start_url="https://example.invalid/search", stability_seconds=0.01)
        # SEC-05：标准模式失败不自动降级，不重试 no-sandbox，不创建会话。
        self.assertEqual([c["no_sandbox"] for c in calls], [False])
        self.assertEqual([c["port"] for c in calls], [9223])
        self.assertTrue(calls[0]["stable"] == 0.01)
        self.assertFalse(calls[0]["headless"])
        self.assertEqual(calls[0]["start_url"], "https://example.invalid/search")
        nt.assert_not_called()
        self.assertEqual(cm.exception.code, "chrome_standard_failed")
        self.assertTrue(cm.exception.can_retry_compat)
        msg = str(cm.exception)
        self.assertIn("标准安全模式", msg)
        self.assertIn("没有禁用沙箱重试", msg)
        self.assertIn("--allow-no-sandbox", msg)
        self.assertIn("明确允许本次禁用沙箱", msg)
        self.assertNotIn("页面点击", msg)
        self.assertFalse((self.data / jb._SESSION_NAME).exists())

    def test_explicit_single_consent_launches_no_sandbox_and_marks_mode(self):
        calls = []
        def start(chrome, profile, port, headless, no_sandbox, start_url, stability_seconds=None):
            calls.append({"port": port, "no_sandbox": no_sandbox, "start_url": start_url})
            return SimpleNamespace(pid=43210)
        with mock.patch.object(jb, "_start_chrome_attempt", side_effect=start), \
             mock.patch.object(jb, "_pick_port", return_value=9223), \
             mock.patch.object(jb, "new_tab") as nt:
            sess = jb.ensure_browser(self.data, 9223, start_url="https://example.invalid/",
                                     allow_no_sandbox=True)
        self.assertEqual([c["no_sandbox"] for c in calls], [True])
        self.assertEqual(sess["launch_mode"], "no-sandbox")
        self.assertTrue(sess["sandbox_disabled"])
        self.assertEqual(sess["compat_reason"], "user_confirmed")
        nt.assert_called_once_with(9223, "https://example.invalid/")
        raw = (self.data / jb._SESSION_NAME).read_text(encoding="utf-8")
        self.assertIn('"launch_mode": "no-sandbox"', raw)
        self.assertIn('"sandbox_disabled": true', raw)

    def test_env_no_sandbox_no_longer_skips_standard_attempt(self):
        # SEC-05：环境变量不再隐式允许长期无沙箱；默认仍先走标准安全模式。
        os.environ["JOBKIT_CHROME_NO_SANDBOX"] = "1"
        calls = []
        def start(chrome, profile, port, headless, no_sandbox, start_url, stability_seconds=None):
            calls.append((no_sandbox, start_url))
            return SimpleNamespace(pid=99)
        with mock.patch.object(jb, "_start_chrome_attempt", side_effect=start), \
             mock.patch.object(jb, "_pick_port", return_value=9223):
            sess = jb.ensure_browser(self.data, 9223, stability_seconds=0.01)
        self.assertEqual(calls, [(False, "")])
        self.assertEqual(sess["launch_mode"], "standard")
        self.assertNotIn("sandbox_disabled", sess)
        self.assertEqual(sess["pid"], 99)

    def test_headless_does_not_retry_twice(self):
        calls = []
        def start(chrome, profile, port, headless, no_sandbox, start_url, stability_seconds=None):
            calls.append((headless, no_sandbox, stability_seconds))
            return SimpleNamespace(pid=7)
        with mock.patch.object(jb, "_start_chrome_attempt", side_effect=start), \
             mock.patch.object(jb, "_pick_port", return_value=9223):
            sess = jb.ensure_browser(self.data, 9223, headless=True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], True)
        self.assertEqual(sess["launch_mode"], "no-sandbox")

    def test_compat_mode_failure_gives_actionable_error_and_no_session(self):
        def start(*a, **kw):
            raise jb.BrowserError("兼容崩溃（退出码 134）")
        with mock.patch.object(jb, "_start_chrome_attempt", side_effect=start), \
             mock.patch.object(jb, "_pick_port", return_value=9223), \
             mock.patch.object(jb, "new_tab") as nt:
            with self.assertRaises(jb.BrowserError) as cm:
                jb.ensure_browser(self.data, 9223, allow_no_sandbox=True, stability_seconds=0.01)
        msg = str(cm.exception)
        self.assertEqual(cm.exception.code, "chrome_compat_failed")
        self.assertFalse(cm.exception.can_retry_compat)
        self.assertIn("兼容模式启动失败", msg)
        self.assertIn("兼容崩溃", msg)
        self.assertIn("python3 jobkit.py browser", msg)
        nt.assert_not_called()
        self.assertFalse((self.data / jb._SESSION_NAME).exists())

    def test_existing_live_session_reused_without_launch(self):
        with mock.patch.object(jb, "get_session", return_value={"port": 9223, "pid": 55}), \
             mock.patch.object(jb, "_start_chrome_attempt") as start, \
             mock.patch.object(jb, "new_tab") as nt:
            sess = jb.ensure_browser(self.data, 9223, start_url="https://example.invalid/")
        start.assert_not_called()
        nt.assert_called_once_with(9223, "https://example.invalid/")
        self.assertEqual(sess["pid"], 55)


if __name__ == "__main__":
    unittest.main()
