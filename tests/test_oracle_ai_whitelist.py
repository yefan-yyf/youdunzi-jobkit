# -*- coding: utf-8 -*-
"""真实四引擎输出 → AI 白名单的隐私回归测试。

全部合成数据、临时 data；只调用本地引擎与后端构造，不调用真实 AI/网络。
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_oracle as jo  # noqa: E402
import jobkit_ai as ja  # noqa: E402


def _walk(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield ("key", str(k))
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)
    else:
        yield ("value", obj)


class OracleAiRealWhitelistTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="oracle-ai-whitelist-")
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.object(jo, "DATA", Path(self._tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        _, p = jo.handle_api("POST", "/api/oracle/profiles", {},
                             {"label": "王小明", "gender": "female", "calendar": "solar",
                              "birth": "1995-08-16", "time": "02:00", "birth_place": "上海",
                              "true_solar_time": False, "zi_mode": "zichu"}, True)
        self.assertTrue(p.get("ok"), p)
        self.profile_id = p["profile"]["id"]

    def create(self, module, inp):
        data = {
            "module": module, "profile_id": self.profile_id,
            "include_job": True, "job_id": "JOBXYZ", "job_label": "机密招聘",
            "input": inp,
        }
        data["question"] = "这次与招聘方沟通前，我该先核对什么？"
        _, r = jo.handle_api("POST", "/api/oracle/readings", {}, data, True)
        self.assertTrue(r.get("ok"), r)
        return r["reading"]

    def test_real_engines_payload_has_no_pii_or_birth_datetime(self):
        inputs = {
            "bazi": {"year": 1995, "month": 8, "day": 16, "hour": 2, "minute": 0,
                     "calendar": "solar", "gender": "female", "zi_mode": "zichu",
                     "true_solar_time": False},
            "ziwei": {"year": 1995, "month": 8, "day": 16, "hour": 2, "minute": 0,
                      "calendar": "solar", "gender": "female"},
            "qimen": {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30},
            "liuyao": {"mode": "coins", "coin_lines": [[1, 1, 0], [0, 0, 0], [0, 0, 1], [1, 0, 1], [0, 1, 0], [1, 1, 1]],
                       "seed": "SECRETSEED", "time": {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30}},
        }
        allowed_top = {
            "bazi": {"ganzhi", "pillars", "tai_yuan", "tai_yuan_nayin", "tai_xi", "ming_gong",
                     "shen_gong", "day_master", "day_master_element", "shi_shen_count",
                     "five_elements_summary", "favorable", "professional"},
            "ziwei": {"soul_palace_branch", "body_palace_branch",
                      "soul", "body", "five_elements_class", "mutagens", "palaces", "decadal_list",
                      "professional"},
            "qimen": {"four_pillars", "solar_term", "method", "xun_shou", "fu_shou", "zhi_fu",
                      "zhi_shi", "palaces", "center", "tian_qin", "void", "professional"},
            "liuyao": {"chart", "analysis", "professional"},
        }
        for module, inp in inputs.items():
            with self.subTest(module=module):
                r = self.create(module, inp)
                payload = jo._ai_payload(r)
                blob = json.dumps(payload, ensure_ascii=False)
                self.assertEqual(set(payload["board"]), allowed_top[module])
                # exact personal / birth / place / job / runtime secrets
                for banned in ("王小明", "1995", "一九九五", "08-16", "8-16", "8月16", "02:00",
                               "上海", "Shanghai", "Asia/Shanghai", "SECRETSEED", "JOBXYZ",
                               "机密招聘", "2026-12-27", "12月27", "11:30"):
                    self.assertNotIn(banned, blob, f"{module}: {banned}")
                # no numeric year smuggled in nested values
                for kind, value in _walk(payload):
                    if kind == "value" and isinstance(value, (int, float)) and not isinstance(value, bool):
                        self.assertNotIn(value, (1995, 2026), f"{module}: numeric year leak")
                    if kind == "key":
                        self.assertNotIn(value.lower(), ("coins", "coin_lines", "seed", "question", "calendar",
                                                         "solar", "lunar", "lunar_year", "solar_date",
                                                         "lunar_date", "raw_dates", "timezone", "utc_offset",
                                                         "source", "ages", "age_range", "year_range", "range",
                                                         "sign", "zodiac", "year_yin_yang"),
                                         f"{module}: key {value}")

    def test_liuyao_payload_keeps_primary_changed_and_signals_without_raw_coins(self):
        r = self.create("liuyao", {"mode": "coins", "coin_lines": [[1, 1, 0], [0, 0, 0], [0, 0, 1],
                                                                    [1, 0, 1], [0, 1, 0], [1, 1, 1]],
                                   "seed": "SECRETSEED",
                                   "time": {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30}})
        p = jo._ai_payload(r)["board"]
        self.assertEqual(p["chart"]["primary"]["name"], "风山渐")
        self.assertEqual(p["chart"]["changed"]["name"], "水风井")
        self.assertTrue(p["analysis"]["signals"])
        self.assertNotIn("coins", json.dumps(p, ensure_ascii=False))
        self.assertNotIn("SECRETSEED", json.dumps(p, ensure_ascii=False))

    def test_real_ai_call_messages_and_log_contain_no_birth_or_personal_data(self):
        r = self.create("ziwei", {"year": 1995, "month": 8, "day": 16, "hour": 2, "minute": 0,
                                  "calendar": "solar", "gender": "female"})
        seen = {}

        def fake_chat(cfg, messages):
            seen["messages"] = messages
            return {"content": json.dumps({"summary": "命宫天相，可把沟通表达作为准备重点。",
                                            "tips": ["核对岗位职责", "准备具体案例", "记录面试问题"]},
                                           ensure_ascii=False),
                    "usage": {"prompt_tokens": 10, "completion_tokens": 8}}

        logs = []
        with mock.patch.object(ja, "public_config", return_value={"configured": True, "model": "test"}), \
                mock.patch.object(ja, "_effective", return_value={"model": "test-model"}), \
                mock.patch.object(ja, "chat_completion", side_effect=fake_chat), \
                mock.patch.object(ja, "log_call", side_effect=logs.append):
            _, result = jo.handle_api("POST", f"/api/oracle/readings/{r['id']}/ai",
                                      {}, {"enabled": True}, True)
        self.assertEqual(result["reading"]["ai"]["status"], "ok", result)
        sent = json.dumps(seen["messages"], ensure_ascii=False)
        for banned in ("王小明", "1995", "一九九五", "1995-8-16", "08-16", "02:00", "上海",
                       "Shanghai", "Asia/Shanghai", "JOBXYZ", "机密招聘"):
            self.assertNotIn(banned, sent, banned)
        logged = json.dumps(logs, ensure_ascii=False)
        for banned in ("王小明", "1995", "1995-8-16", "上海", "JOBXYZ", "机密招聘"):
            self.assertNotIn(banned, logged, banned)

    def test_ai_output_requires_chinese_and_allows_dates_in_grounded_direct_judgment(self):
        rec = {"module": "liuyao", "board": {}, "local": {}}
        ok = json.dumps({"summary": "把注意力放回能控制的事，先准备一个具体案例。",
                         "tips": ["读一遍岗位原文", "写下一个可验证的例子", "留出复盘时间"]},
                        ensure_ascii=False)
        obj, reason = jo._validate_ai_output(ok, rec)
        self.assertEqual(reason, "ok")
        self.assertTrue(obj)
        payload = json.dumps({"summary": "This is advice.",
                              "tips": ["先读岗位原文", "准备一个案例", "留出复盘时间"]},
                             ensure_ascii=False)
        got, reason = jo._validate_ai_output(payload, rec)
        self.assertIsNone(got)
        self.assertEqual(reason, "not-chinese")
        # 直断政策：具体日期/时间不再一刀切拦截；有盘面依据时可直接说。
        for direct in ("建议你在2026年3月1日再联系。", "建议你等到2026再联系。", "建议你约在14:30沟通。"):
            payload = json.dumps({"summary": direct, "tips": ["先读岗位原文", "准备一个案例", "留出复盘时间"]},
                                 ensure_ascii=False)
            got, reason = jo._validate_ai_output(payload, rec)
            self.assertEqual(reason, "ok", direct)
            self.assertEqual(got["summary"], direct)

    def test_ai_output_allows_percentages_and_absolute_language_in_direct_judgment(self):
        rec = {"module": "liuyao", "board": {}, "local": {}}
        for direct in ("百分之百录取", "百分之九十九稳妥", "万无一失", "稳了", "这次一定能上岸。"):
            payload = json.dumps({"summary": direct, "tips": ["先读岗位原文", "准备一个案例", "留出复盘时间"]},
                                 ensure_ascii=False)
            got, reason = jo._validate_ai_output(payload, rec)
            self.assertEqual(reason, "ok", direct)
            self.assertEqual(got["summary"], direct)

    def test_ai_error_text_is_redacted_even_if_upstream_forgets(self):
        key = "sk-should-never-leak-123456"
        exc = ja.AIError("upstream echoed " + key + "?token=SECRET")
        with mock.patch.object(ja, "_effective", return_value={"api_key": key, "model": "x"}):
            text = jo._safe_ai_error_text(exc)
        self.assertNotIn(key, text)
        self.assertNotIn("SECRET", text)
        self.assertIn("暂不可用", text)
        with mock.patch.object(ja, "_effective", side_effect=RuntimeError("bad config " + key)):
            fallback = jo._safe_ai_error_text(exc)
        self.assertEqual(fallback, "AI 暂不可用，已保留本地文案")
        self.assertNotIn(key, fallback)

    def test_ziwei_empty_soul_palace_does_not_call_owner_a_major_star(self):
        # 真实 iztro：2000-08-16 02:00 女，命宫/身宫无主星，命主武曲、身主文昌。
        r = self.create("ziwei", {"year": 2000, "month": 8, "day": 16, "hour": 2, "minute": 0,
                                  "calendar": "solar", "gender": "female"})
        summary = r["local"]["summary"]
        self.assertIn("命宫无主星（命主「武曲」）", summary)
        self.assertIn("身宫无主星（身主「文昌」）", summary)
        self.assertNotIn("命宫主星「武曲」", summary)
        self.assertNotIn("身宫主星「文昌」", summary)
        self.assertEqual(r["title"], "紫微·命主武曲")

    def test_non_beijing_timezone_is_rejected_not_silently_ignored(self):
        for module, inp in (
            ("bazi", {"year": 1995, "month": 8, "day": 16, "hour": 2, "minute": 0,
                      "gender": "female", "timezone": "UTC"}),
            ("liuyao", {"mode": "manual", "lines": [7, 8, 7, 8, 7, 8],
                        "time": {"year": 2026, "month": 12, "day": 27, "hour": 11,
                                 "minute": 30, "timezone": "UTC"}}),
        ):
            with self.assertRaises(jo.OracleError) as ctx:
                jo._normalize_input(module, inp, None)
            self.assertEqual(ctx.exception.code, "unsupported_timezone")
        # 明确的北京时间标记允许；无 timezone 字段的旧客户端保持兼容。
        ok = jo._normalize_input(
            "bazi", {"year": 1995, "month": 8, "day": 16, "hour": 2, "minute": 0,
                     "gender": "female", "timezone": "Asia/Shanghai"}, None)
        self.assertEqual(ok["hour"], 2)

    def test_leap_month_warning_matches_fix_leap_false(self):
        r = self.create("ziwei", {"year": 2023, "month": 2, "day": 16, "is_leap_month": True,
                                  "hour": 10, "minute": 0, "calendar": "lunar",
                                  "gender": "male", "fix_leap": False})
        warnings = "\n".join(r.get("warnings") or [])
        self.assertIn("fixLeap=false", warnings)
        self.assertIn("整月按闰月，不调整", warnings)
        self.assertNotIn(">15 起按下月", warnings)


if __name__ == "__main__":
    unittest.main()
