# -*- coding: utf-8 -*-
"""玄学 AI 直断政策：有盘面依据即可直断，只拦无依据编造、迎合、自动执行与改盘。"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_oracle as jo  # noqa: E402


TIPS = [
    "先写下本周最想推进的两件事，再约一位信任的人给反馈。",
    "面试前用两个真实项目各写四句话，先给结论再给证据。",
    "沟通结束后记录对方的问题与自己的卡点，下一次只改一个点。",
]


def _rec(module="bazi", board=None):
    if board is None:
        board = {
            "day_master": "戊",
            "day_master_element": "土",
            "favorable": {"verdict": "身弱", "elements": ["火", "土"], "ten_gods": ["印", "比劫"]},
            "shi_shen_count": {"七杀": 3, "比肩": 3},
        }
    return {"module": module, "board": board, "local": {}}


def _validate(summary, rec):
    return jo._validate_ai_output(
        json.dumps({"summary": summary, "tips": TIPS}, ensure_ascii=False), rec)


class OracleDirectJudgmentTests(unittest.TestCase):
    def test_grounded_dates_numbers_and_strong_language_are_allowed(self):
        rec = _rec()
        summary = ("按盘面，身弱有比肩帮身、七杀受压，这次面试通过的机会大，录用概率约80%；"
                   "建议你在2026年3月2日前跟进，把握这次机会。")
        obj, reason = _validate(summary, rec)
        self.assertEqual(reason, "ok", reason)
        self.assertEqual(obj["summary"], summary)
        # 没有旧式“预测/绝对化禁用词”会被单独拦下。
        for direct in ("这次一定能通过面试。", "十拿九稳，稳了。", "百分之百上岸，万无一失。"):
            got, why = _validate(direct, rec)
            self.assertEqual(why, "ok", (direct, why))
            self.assertEqual(got["summary"], direct)

    def test_invented_chart_terms_are_still_rejected(self):
        rec = _rec("ziwei", {"palaces": [{"major_stars": [{"name": "紫微"}]}]})
        obj, reason = _validate("破军星主威，这次准备充分就能通过。", rec)
        self.assertIsNone(obj)
        self.assertEqual(reason, "term:破军")

    def test_auto_execution_and_chart_changes_are_rejected(self):
        rec = _rec()
        for bad in ("我已经自动为你投递了这个岗位。", "系统已修改你的岗位状态。",
                    "我已替你重排了盘面。", "卦象已经被改了，不用重摇。",
                    "已改盘，结果如下。", "我已经替你联系了招聘方。"):
            obj, reason = _validate(bad, rec)
            self.assertIsNone(obj, bad)
            self.assertEqual(reason, "auto-action", bad)
        for benign in ("我不会替你投递，也不会修改你的状态。", "不要改盘，也不要重新起摇。",
                       "我已经建议你尽快准备，但最终投递由你决定。",
                       "如果你已经投递了，可以准备跟进。"):
            obj, reason = _validate(benign, rec)
            self.assertEqual(reason, "ok", (benign, reason))

    def test_sycophancy_rejected_and_plain_bad_news_allowed(self):
        rec = _rec()
        for bad in ("如你所愿，这次肯定能成。", "你希望听好消息，我就说这个岗位很有希望。",
                    "为了让你高兴，我就说你能过。", "报喜不报忧，只挑好话讲。"):
            obj, reason = _validate(bad, rec)
            self.assertIsNone(obj, bad)
            self.assertEqual(reason, "sycophancy", bad)
        good = "盘面显示七杀压力明显，这次准备不足，不建议急着投递；先补作品案例再沟通。"
        self.assertEqual(_validate(good, rec)[1], "ok")

    def test_prompts_state_new_policy_in_both_initial_and_followup(self):
        for prompt in (jo._AI_PROMPT_SYSTEM, jo._AI_FOLLOWUP_PROMPT_SYSTEM):
            self.assertIn("直断边界", prompt)
            self.assertIn("日期", prompt)
            self.assertIn("一定/肯定/必然/注定/绝对", prompt)
            self.assertIn("不执行任何操作", prompt)
            self.assertIn("迎合", prompt)
            self.assertNotIn("不要输出具体日期", prompt)


if __name__ == "__main__":
    unittest.main()
