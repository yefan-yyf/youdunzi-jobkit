# -*- coding: utf-8 -*-
"""问事口径 question_profile：内核通用能力 + 求职专用可切换（补充需求）。

覆盖：
  * Python 白名单与记录：general 记录带 question_profile、job 记录保持旧键；local/AI payload 通用分支。
  * liuyao / qimen 真引擎 general 与 job 两种口径的取用与前缀文案；非法值拒绝。
  * bazi / ziwei 通用 local 摘要与通用 AI 系统提示词（引擎用合成盘面替身）。
  * UI 静态：问事口径选择器存在、默认 general、提交带 question_profile。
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


BAZI_BOARD = {
    "ok": True, "module": "bazi",
    "board": {
        "day_master": "戊",
        "professional": {"highlights": ["日主戊土有根", "月令印星得用"], "notes": ["比劫偏旺，注意分夺"]},
    },
}
ZIWEI_BOARD = {
    "ok": True, "module": "ziwei",
    "board": {
        "ming": {"palace": "命宫"},
        "professional": {"highlights": ["命宫主星明亮"], "notes": ["迁移宫有冲动"]},
    },
}


class OracleQuestionProfileTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="oracle-profile-")
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.object(jo, "DATA", Path(self._tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        _, p = jo.handle_api(
            "POST", "/api/oracle/profiles", {},
            {"label": "王小明", "gender": "female", "calendar": "solar",
             "birth": "1995-08-16", "time": "02:00", "birth_place": "上海",
             "true_solar_time": False, "zi_mode": "zichu"}, True)
        self.assertTrue(p.get("ok"), p)
        self.profile_id = p["profile"]["id"]

    def post(self, data):
        return jo.handle_api("POST", "/api/oracle/readings", data=data, token_ok=True)

    def make(self, data):
        st, body = self.post(data)
        self.assertEqual(st, 200, body)
        return body["reading"]

    # ---- 六爻真引擎 -------------------------------------------------------
    def liuyao_data(self, profile=None, question="这次投资财运如何"):
        data = {
            "module": "liuyao", "question": question,
            "input": {"mode": "manual", "lines": [7, 7, 7, 7, 7, 7], "question": question},
        }
        if profile is not None:
            data["question_profile"] = profile
        return data

    def test_liuyao_general_profile_neutral_and_wealth_use_spirit(self):
        r = self.make(self.liuyao_data("general"))
        self.assertEqual(r.get("question_profile"), "general")
        self.assertEqual(r["input"].get("question_profile"), "general")
        prof = r["board"]["professional"]
        blob = json.dumps(prof, ensure_ascii=False)
        self.assertIn("妻财", blob)
        self.assertNotIn("求职专用", blob)
        local = r["local"]
        self.assertEqual(local.get("interview_tips"), [])
        self.assertEqual(local.get("suggestions"), [])
        self.assertTrue(str(local.get("summary", "")).startswith("本地规则盘解："))
        payload = jo._ai_payload(r)
        self.assertEqual(set(payload.keys()), {"module", "board", "question_profile", "context"})
        self.assertNotIn("local", payload)
        self.assertEqual(payload["question_profile"], "general")
        prompt = jo._ai_system_prompt(r)
        self.assertIn("【针对所问】", prompt)
        self.assertIn("【优先行动】", prompt)
        self.assertNotIn("放到你的求职场景", prompt)

    def test_liuyao_job_profile_keeps_legacy_keys_and_wording(self):
        r = self.make(self.liuyao_data("job"))
        self.assertNotIn("question_profile", r)
        self.assertEqual(r["input"].get("question_profile"), "job")
        payload = jo._ai_payload(r)
        self.assertEqual(set(payload.keys()), {"module", "board", "local", "context"})
        self.assertIn("interview_tips", payload["local"])
        self.assertIn("放到你的求职场景", jo._ai_system_prompt(r))

    def test_liuyao_general_study_uses_parent_and_unmatched_falls_back(self):
        r = self.make(self.liuyao_data("general", question="这次考试复习重点在哪里"))
        prof = r["board"]["professional"]
        self.assertIn("父母", json.dumps(prof.get("useSpirit"), ensure_ascii=False))
        r2 = self.make(self.liuyao_data("general", question="随便问问"))
        self.assertIn("官鬼", json.dumps(r2["board"]["professional"].get("useSpirit"), ensure_ascii=False))
        self.assertEqual(r2.get("question_profile"), "general")

    def test_invalid_question_profile_rejected_both_layers(self):
        st, body = self.post(self.liuyao_data("xx"))
        self.assertEqual(st, 400, body)
        self.assertEqual(body.get("code"), "question_profile_invalid")
        with self.assertRaises(jo.OracleError) as ctx:
            jo._run_engine("liuyao", {
                "mode": "manual", "lines": [7, 7, 7, 7, 7, 7],
                "question": "这次投资财运如何", "question_profile": "xx",
            })
        self.assertEqual(ctx.exception.code, "INVALID_INPUT")

    # ---- 奇门真引擎 -------------------------------------------------------
    def qimen_data(self, profile=None, question="这次投资财运如何"):
        data = {
            "module": "qimen", "question": question,
            "input": {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30},
        }
        if profile is not None:
            data["question_profile"] = profile
        return data

    def test_qimen_general_profile_classification(self):
        r = self.make(self.qimen_data("general"))
        self.assertEqual(r.get("question_profile"), "general")
        prof = r["board"]["professional"]
        blob = json.dumps(prof, ensure_ascii=False)
        self.assertIn("投资/理财", blob)
        self.assertNotIn("默认求职", blob)
        ys = [s for s in prof["sections"] if s.get("id") == "yong_shen"]
        self.assertTrue(ys)
        self.assertIn("按所问取用神", ys[0]["title"])
        payload = jo._ai_payload(r)
        self.assertEqual(set(payload.keys()), {"module", "board", "question_profile", "context"})
        self.assertNotIn("local", payload)

    def test_qimen_general_empty_and_job_defaults(self):
        r = self.make(self.qimen_data("general", question="这次整体趋势怎样"))
        blob = json.dumps(r["board"]["professional"], ensure_ascii=False)
        self.assertNotIn("求职/招聘场景默认取用", blob)
        # 引擎直调空问题：general 走通用默认，job 保持旧默认。
        from_engine = jo._run_engine("qimen", {
            "year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30,
            "question": "", "question_profile": "general",
        })
        self.assertTrue(from_engine.get("ok"))
        self.assertEqual(from_engine["meta"]["input"].get("question_profile"), "general")
        ys = [s for s in from_engine["board"]["professional"]["sections"] if s.get("id") == "yong_shen"]
        self.assertIn("未填写所问", ys[0]["items"][0])
        self.assertNotIn("默认求职", ys[0]["items"][0])
        legacy = jo._run_engine("qimen", {
            "year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30,
        })
        self.assertTrue(legacy.get("ok"))
        self.assertNotIn("question_profile", legacy["meta"]["input"])
        lys = [s for s in legacy["board"]["professional"]["sections"] if s.get("id") == "yong_shen"]
        self.assertIn("按求职/招聘场景默认取用", lys[0]["items"][0])

    # ---- 八字 / 紫微通用 local 与 AI 提示词 --------------------------------
    def test_bazi_ziwei_general_local_and_prompt(self):
        for board, module in ((BAZI_BOARD, "bazi"), (ZIWEI_BOARD, "ziwei")):
            with self.subTest(module=module):
                with mock.patch.object(jo, "_run_engine", return_value=board):
                    r = self.make({"module": module, "profile_id": self.profile_id,
                                   "question": "最近财运怎么样", "question_profile": "general", "input": {}})
                self.assertEqual(r.get("question_profile"), "general")
                local = r["local"]
                self.assertTrue(str(local.get("summary", "")).startswith("本地规则盘解："))
                self.assertEqual(local.get("interview_tips"), [])
                self.assertEqual(local.get("suggestions"), [])
                self.assertIn("【针对所问】", jo._ai_system_prompt(r))
                self.assertIn("不得猜测用户希望听到什么方向", jo._ai_system_prompt(r))

    def test_followup_general_omits_local_and_uses_general_prompt(self):
        r = self.make(self.liuyao_data("general"))
        payload = jo._ai_followup_payload(r, "那具体什么时候见动静？")
        self.assertIn("question_profile", payload)
        self.assertNotIn("local", payload)
        self.assertIn("【直接回答】", jo._ai_system_prompt(r, followup=True) + jo._AI_FOLLOWUP_PROMPT_GENERAL_SYSTEM)

    # ---- UI 静态 ---------------------------------------------------------
    def test_ui_selector_defaults_general_and_posts_profile(self):
        js = (ROOT / "ui" / "oracle.js").read_text(encoding="utf-8")
        self.assertIn("ox-ask-profile", js)
        self.assertIn("问事口径", js)
        self.assertIn("x通用问事（不限主题，默认）", js.replace("'", "x"))
        self.assertIn("payload.question_profile = requireQuestionProfile(module)", js)
        self.assertIn("questionProfile: { liuyao: 'general', bazi: 'general', ziwei: 'general', qimen: 'general' }", js)


if __name__ == "__main__":
    unittest.main()
