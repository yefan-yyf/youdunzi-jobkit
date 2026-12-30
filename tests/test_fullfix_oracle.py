# -*- coding: utf-8 -*-
"""全改 2/4 回归：玄学后端在途删除防复活、严格布尔 include_job、整数 throws。

只使用 tempfile 数据目录、合成盘面、mock AI：不读写正式 data/profile，不调用真实
模型或引擎。运行：python3 -B -m unittest tests.test_fullfix_oracle -q
"""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_ai as ja  # noqa: E402
import jobkit_oracle as jo  # noqa: E402


BAZI_BOARD = {
    "ok": True, "module": "bazi",
    "board": {
        "day_master": "戊", "day_master_element": "土",
        "favorable": {"verdict": "身弱", "elements": ["火", "土"], "ten_gods": ["印", "比劫"]},
        "pillars": {
            "year": {"ganzhi": "乙亥", "stem": "乙", "branch": "亥"},
            "day": {"ganzhi": "戊寅", "stem": "戊", "branch": "寅"},
        },
    },
    "rule_tags": ["子初换日·23:00"],
}

GOOD_AI = json.dumps({
    "summary": "盘面提示保持谨慎，认真准备即可。",
    "tips": ["梳理岗位要求", "准备具体案例", "保持平稳心态"],
}, ensure_ascii=False)


class _OracleBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data_dir = Path(self._tmp.name)
        p = mock.patch.object(jo, "DATA", self.data_dir)
        p.start()
        self.addCleanup(p.stop)
        # 防止任何意外路径写入正式 AI 日志。
        p2 = mock.patch.object(ja, "log_call", mock.Mock())
        p2.start()
        self.addCleanup(p2.stop)
        p3 = mock.patch.object(ja, "public_config", return_value={"configured": True, "model": "test"})
        p3.start()
        self.addCleanup(p3.stop)
        p4 = mock.patch.object(ja, "_effective", return_value={"model": "test-model", "base_url": "http://x"})
        p4.start()
        self.addCleanup(p4.stop)

    def api(self, method, path, query=None, data=None, token_ok=True):
        return jo.handle_api(method, path, query=query, data=data, token_ok=token_ok)

    def install_engine(self, result=BAZI_BOARD):
        p = mock.patch.object(jo, "_run_engine", return_value=result)
        p.start()
        self.addCleanup(p.stop)

    def create_profile(self):
        fields = {
            "label": "我的档案", "gender": "male", "calendar": "solar",
            "birth": "1995-08-15", "time": "10:30", "is_leap_month": False,
            "birth_place": "上海", "longitude": 121.47,
            "true_solar_time": False, "zi_mode": "zichu",
        }
        st, body = self.api("POST", "/api/oracle/profiles", data=fields)
        self.assertEqual(st, 200, body)
        return body["profile"]

    def create_reading(self, module="bazi", **over):
        data = {
            "module": module,
            "input": {"year": 1995, "month": 8, "day": 15, "hour": 10, "minute": 30},
            "question": "结合盘面，这轮求职我该先准备什么？",
        }
        data.update(over)
        st, body = self.api("POST", "/api/oracle/readings", data=data)
        self.assertEqual(st, 200, body)
        return body["reading"]

    def _share_ids(self):
        return jo._share_ids()

    def _reading_files(self):
        d = jo._readings_dir()
        return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


class StrictBoolTests(_OracleBase):
    def test_share_include_job_rejects_non_bool_and_defaults_false(self):
        self.install_engine()
        r = self.create_reading(include_job=True, job_id="job123", job_label="抖音运营主管")
        self.assertIs(r.get("include_job"), True)
        url = "/api/oracle/readings/" + r["id"] + "/share"

        # 省略 / 显式 False 才是不含岗位；字符串 "false" 绝不能被当 true。
        st, body = self.api("POST", url, data={"format": "text"})
        self.assertEqual(st, 200, body)
        self.assertFalse(body["share"]["include_job"])
        self.assertIsNone(body["share"]["job_title"])
        before = len(self._share_ids())

        for bad in ("false", "true", "0", "1", 0, 1, 0.0, 1.0, None, [], {}, ["false"]):
            st, body = self.api("POST", url, data={"format": "text", "include_job": bad})
            self.assertEqual(st, 400, (bad, body))
            self.assertEqual(body.get("code"), "share_invalid", (bad, body))
            self.assertIn("include_job", body.get("error", ""), bad)
            self.assertEqual(len(self._share_ids()), before, bad)

        st, body = self.api("POST", url, data={"format": "text", "include_job": False})
        self.assertEqual(st, 200, body)
        self.assertFalse(body["share"]["include_job"])
        st, body = self.api("POST", url, data={"format": "text", "include_job": True})
        self.assertEqual(st, 200, body)
        self.assertTrue(body["share"]["include_job"])
        self.assertEqual(body["share"]["job_title"], "抖音运营主管")

    def test_direct_make_share_rejects_non_bool(self):
        self.install_engine()
        r = self.create_reading(include_job=True, job_id="job123", job_label="抖音运营主管")
        for bad in ("false", "true", 1, 0, None, [], {}):
            with self.assertRaises(jo.OracleError) as cm:
                jo._make_share(r["id"], "text", bad)
            self.assertEqual(cm.exception.status, 400)
            self.assertEqual(cm.exception.code, "share_invalid")
        self.assertEqual(self._share_ids(), [])

    def test_reading_create_include_job_strict_bool(self):
        self.install_engine()
        base = {"module": "bazi",
                "input": {"year": 1995, "month": 8, "day": 15, "hour": 10, "minute": 30},
                "question": "结合盘面，这轮求职我该先准备什么？"}
        for bad in ("false", "true", "1", "0", 0, 1, 0.0, 1.0, None, [], {}):
            st, body = self.api("POST", "/api/oracle/readings", data=dict(base, include_job=bad))
            self.assertEqual(st, 400, (bad, body))
            self.assertEqual(body.get("code"), "reading_invalid", (bad, body))
            self.assertEqual(self._reading_files(), [], bad)

        st, body = self.api("POST", "/api/oracle/readings", data=base)
        self.assertEqual(st, 200, body)
        self.assertNotIn("include_job", body["reading"])
        self.assertEqual(self._reading_files(), [body["reading"]["id"] + ".json"])

        st, body = self.api("POST", "/api/oracle/readings",
                            data=dict(base, include_job=True, job_id="job123", job_label="抖音运营主管"))
        self.assertEqual(st, 200, body)
        self.assertIs(body["reading"]["include_job"], True)

    def test_ai_enabled_is_strict_bool_and_false_string_never_calls_ai(self):
        self.install_engine()
        r = self.create_reading()
        chat = mock.Mock(return_value={"content": GOOD_AI, "usage": {}})
        with mock.patch.object(ja, "chat_completion", chat):
            url = "/api/oracle/readings/" + r["id"] + "/ai"
            for bad in ("false", "true", "0", "1", 0, 1, 0.0, 1.0, None, [], {}):
                st, body = self.api("POST", url, data={"enabled": bad})
                self.assertEqual(st, 400, (bad, body))
                self.assertEqual(body.get("code"), "bad_enabled", (bad, body))
                self.assertIn("enabled", body.get("error", ""), bad)
            chat.assert_not_called()
            # omitted enabled 沿用既有安全默认 off（不调用模型）。
            st, body = self.api("POST", url, data={})
            self.assertEqual(st, 200, body)
            self.assertFalse(body["reading"]["ai"]["enabled"])
            chat.assert_not_called()
            st, body = self.api("POST", url, data={"enabled": False})
            self.assertEqual(st, 200, body)
            self.assertFalse(body["reading"]["ai"]["enabled"])
            chat.assert_not_called()

    def test_profile_and_birth_flag_fields_strict_bool(self):
        # 同一模式的其他入口：档案布尔字段与排盘出生布尔字段也不能把
        # 字符串 "false"（或 0/1）静默当成 true。出错时不得落盘。
        profile = {
            "label": "我的档案", "gender": "male", "calendar": "solar",
            "birth": "1995-08-15", "time": "10:30", "birth_place": "上海",
            "longitude": 121.47, "zi_mode": "zichu",
        }
        for key in ("is_leap_month", "true_solar_time"):
            for bad in ("false", "true", 0, 1, 0.0, 1.0, None, [], {}):
                st, body = self.api("POST", "/api/oracle/profiles",
                                    data=dict(profile, **{key: bad}))
                self.assertEqual(st, 400, (key, bad, body))
                self.assertEqual(body.get("code"), "profile_invalid", (key, bad, body))
                self.assertEqual(jo._list_profiles(), [], (key, bad))

        self.install_engine()
        base = {"year": 1995, "month": 8, "day": 15, "hour": 10, "minute": 30}
        for module, key in (("bazi", "true_solar_time"), ("bazi", "is_leap_month"),
                            ("ziwei", "is_leap_month"), ("ziwei", "fix_leap")):
            # None 在输入规范化里按“未提供”省略（旧行为），不属于字符串误转 true。
            for bad in ("false", "true", 0, 1, 0.0, 1.0, [], {}):
                st, body = self.api("POST", "/api/oracle/readings",
                                    data={"module": module, "input": dict(base, **{key: bad}),
                                          "question": "结合盘面，这轮求职我该先准备什么？"})
                self.assertEqual(st, 400, (module, key, bad, body))
                self.assertEqual(body.get("code"), "birth_invalid", (module, key, bad, body))
                self.assertEqual(self._reading_files(), [], (module, key, bad))

        # 显式 true / false 仍正常通过；默认保持原语义（fix_leap 缺省 True）。
        st, body = self.api("POST", "/api/oracle/readings",
                            data={"module": "ziwei", "input": dict(base, fix_leap=False),
                                  "question": "结合盘面，这轮求职我该先准备什么？"})
        self.assertEqual(st, 200, body)
        self.assertIs(body["reading"]["input"].get("fix_leap"), False)


class ThrowsStrictIntTests(_OracleBase):
    def test_coins_rejects_float_bool_str_none(self):
        for bad in ("6", "1", 6.0, 1.0, 0.0, 2.0, True, False, None, [], {}, "06"):
            st, body = self.api("POST", "/api/oracle/liuyao/coins", data={"throws": bad})
            self.assertEqual(st, 400, (bad, body))
            self.assertEqual(body.get("code"), "bad_throws", (bad, body))

    def test_coins_accepts_only_true_int_1_or_6_and_does_not_persist(self):
        for good in (1, 6):
            st, body = self.api("POST", "/api/oracle/liuyao/coins", data={"throws": good})
            self.assertEqual(st, 200, (good, body))
            self.assertEqual(len(body["throws"]), good)
        self.assertEqual(self._reading_files(), [])

    def test_direct_coins_rejects_float(self):
        for bad in (6.0, 1.0, True, False, "6", None, 2, 0):
            with self.assertRaises(jo.OracleError) as cm:
                jo._coins(bad)
            self.assertEqual(cm.exception.status, 400)
            self.assertEqual(cm.exception.code, "bad_throws")


class InflightDeleteTests(_OracleBase):
    def _start_blocked_ai(self, reading_id, started, gate, outcome=None):
        """在独立线程发起 enabled:true 的 AI；chat_completion 阻塞到 gate 放行。"""
        holder = {}

        def slow_chat(cfg, messages):
            started.set()
            if not gate.wait(8):
                raise AssertionError("test gate timeout")
            if outcome == "error":
                raise ja.AIError("合成上游失败")
            return {"content": GOOD_AI, "usage": {"prompt_tokens": 1, "completion_tokens": 2}}

        def worker():
            try:
                holder["resp"] = self.api(
                    "POST", "/api/oracle/readings/" + reading_id + "/ai", data={"enabled": True})
            except BaseException as exc:  # noqa: BLE001
                holder["err"] = exc

        chat = mock.Mock(side_effect=slow_chat)
        patcher = mock.patch.object(ja, "chat_completion", chat)
        patcher.start()
        self.addCleanup(patcher.stop)
        th = threading.Thread(target=worker, name="fullfix-ai-inflight")
        th.start()
        self.assertTrue(started.wait(5), "AI call did not start")
        return th, gate, holder, chat

    def _finish(self, th, gate, holder, expected_code):
        gate.set()
        th.join(8)
        self.assertFalse(th.is_alive(), "AI request thread did not finish")
        self.assertNotIn("err", holder, holder.get("err"))
        st, body = holder["resp"]
        self.assertEqual(st, 404, body)
        self.assertEqual(body.get("code"), expected_code, body)

    def test_ai_inflight_reading_delete_does_not_resurrect_reading_or_share(self):
        self.install_engine()
        r = self.create_reading(include_job=True, job_id="job123", job_label="抖音运营主管")
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/share",
                            data={"format": "text", "include_job": True})
        self.assertEqual(st, 200, body)
        sid = body["share"]["id"]
        started, gate = threading.Event(), threading.Event()
        th, gate, holder, _ = self._start_blocked_ai(r["id"], started, gate)
        st, body = self.api("DELETE", "/api/oracle/readings/" + r["id"])
        self.assertEqual(st, 200, body)
        self.assertFalse(jo._reading_path(r["id"]).exists())
        self.assertIsNone(jo._load_share(sid))
        self._finish(th, gate, holder, "reading_missing")
        # 迟到的成功结果既没有重写 reading，也没有重建 share。
        self.assertFalse(jo._reading_path(r["id"]).exists())
        self.assertIsNone(jo._load_share(sid))
        self.assertEqual(self._share_ids(), [])
        self.assertEqual(self._reading_files(), [])

    def test_ai_inflight_profile_delete_does_not_resurrect_reading_or_share(self):
        self.install_engine()
        prof = self.create_profile()
        r = self.create_reading(profile_id=prof["id"], include_job=True,
                                job_id="job123", job_label="抖音运营主管")
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/share",
                            data={"format": "text"})
        self.assertEqual(st, 200, body)
        sid = body["share"]["id"]
        started, gate = threading.Event(), threading.Event()
        th, gate, holder, _ = self._start_blocked_ai(r["id"], started, gate)
        st, body = self.api("DELETE", "/api/oracle/profiles/" + prof["id"])
        self.assertEqual(st, 200, body)
        self.assertFalse(jo._reading_path(r["id"]).exists())
        self.assertIsNone(jo._load_share(sid))
        # 档案删除级联已清掉 reading，所以锁内复核首先报 reading_missing。
        self._finish(th, gate, holder, "reading_missing")
        self.assertFalse(jo._reading_path(r["id"]).exists())
        self.assertIsNone(jo._load_share(sid))
        self.assertEqual(self._share_ids(), [])
        self.assertEqual(self._reading_files(), [])
        self.assertEqual(jo._list_profiles(), [])
        # 列表/分享 API 也查不到已删资源。
        st, body = self.api("GET", "/api/oracle/shares/" + sid)
        self.assertEqual(st, 404, body)

    def test_ai_inflight_fallback_does_not_resurrect_deleted_reading(self):
        self.install_engine()
        r = self.create_reading()
        started, gate = threading.Event(), threading.Event()
        th, gate, holder, _ = self._start_blocked_ai(r["id"], started, gate, outcome="error")
        st, body = self.api("DELETE", "/api/oracle/readings/" + r["id"])
        self.assertEqual(st, 200, body)
        self._finish(th, gate, holder, "reading_missing")
        self.assertFalse(jo._reading_path(r["id"]).exists())
        self.assertEqual(self._reading_files(), [])

    def test_ai_inflight_failure_keeps_reading_for_existing_record(self):
        # 反向对照：记录没被删时，迟到的 fallback 仍正常写回，不误伤现有行为。
        self.install_engine()
        r = self.create_reading()
        started, gate = threading.Event(), threading.Event()
        th, gate, holder, _ = self._start_blocked_ai(r["id"], started, gate, outcome="error")
        gate.set()
        th.join(8)
        self.assertFalse(th.is_alive())
        st, body = holder["resp"]
        self.assertEqual(st, 200, body)
        self.assertEqual(body["reading"]["ai"]["status"], "fallback")
        self.assertTrue(jo._reading_path(r["id"]).exists())


if __name__ == "__main__":
    unittest.main()
