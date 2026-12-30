# -*- coding: utf-8 -*-
"""玄学解读质量：本地八字更具体，放宽无意义措辞但不放宽事实/隐私/确定性护栏。"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_oracle as jo  # noqa: E402


def _bazi_board(verdict="身弱", top=None, elements=None, ten_gods=None):
    top = top or {"七杀": 3, "比肩": 3, "偏财": 2, "食神": 1, "日主": 1}
    return {
        "day_master": "戊",
        "day_master_element": "土",
        "favorable": {
            "verdict": verdict,
            "elements": elements or ["火", "土"],
            "ten_gods": ten_gods or ["印", "比劫"],
            "de_ling": False,
        },
        "shi_shen_count": top,
    }


class OracleToneTests(unittest.TestCase):
    def test_prompt_demands_specific_grounded_interpretation_not_translation(self):
        p = jo._AI_PROMPT_SYSTEM
        self.assertIn("至少3项 payload.board", p)
        self.assertIn("约900至1500个汉字", p)
        self.assertIn("【核心判断】【盘面依据】【放到你的求职场景】【优先修正与验证】", p)
        self.assertIn("tips 写4条", p)
        self.assertIn("70至140个汉字", p)
        self.assertIn("至少一处要解释两项信号怎样合起来看", p)
        self.assertIn("不要逐颗罗列十四主星", jo._AI_MODULE_FOCUS["ziwei"])
        self.assertIn("至少3项盘面依据", jo._AI_MODULE_FOCUS["ziwei"])
        self.assertIn("至少3项依据", jo._AI_MODULE_FOCUS["bazi"])
        self.assertIn("至少引用3项盘面依据", jo._AI_MODULE_FOCUS["qimen"])
        self.assertIn("至少引用3项盘面依据", jo._AI_MODULE_FOCUS["liuyao"])
        self.assertIn("不要只写", p)
        self.assertIn("不要反复解释", p)
        self.assertNotIn("你只负责把已给的本地文案", p)
        self.assertEqual(set(jo._AI_MODULE_FOCUS), {"bazi", "ziwei", "qimen", "liuyao"})
        self.assertIn("日主", jo._AI_MODULE_FOCUS["bazi"])
        self.assertIn("context.ask", p)
        # 直断政策：允许有依据的日期、数字、概率与绝对化语气，但仍禁止编造、迎合、自动执行与改盘。
        self.assertIn("直断边界", p)
        self.assertIn("日期、年份、年龄、地点、数字、百分比、概率", p)
        self.assertIn("一定/肯定/必然/注定/绝对", p)
        self.assertIn("不执行任何操作", p)
        self.assertIn("改盘", p)
        self.assertIn("迎合", p)
        self.assertIn("编造盘面没有", p)
        self.assertNotIn("不要编造或输出具体日期", p)
        self.assertNotIn("不作无条件结果断言", p)
        followup = jo._AI_FOLLOWUP_PROMPT_SYSTEM
        self.assertIn("直断边界", followup)
        self.assertIn("日期、年份、年龄、地点、数字、百分比、概率", followup)
        self.assertIn("不执行任何操作", followup)
        self.assertIn("迎合", followup)
        self.assertIn("编造盘面没有", followup)
        self.assertNotIn("不要输出具体日期", followup)

    def test_local_bazi_uses_real_ten_god_counts_and_favorable_guidance(self):
        loc = jo._local_bazi(_bazi_board(), [])
        text = json.dumps(loc, ensure_ascii=False)
        self.assertIn("日主为戊土", loc["summary"])
        self.assertIn("判为身弱", loc["summary"])
        self.assertIn("七杀（3）、比肩（3）、偏财（2）", loc["summary"])
        self.assertIn("印、比劫", text)
        self.assertIn("目标与规则意识", loc["strengths"][0])
        self.assertIn("自主推进", loc["strengths"][1])
        self.assertIn("借力是优势", loc["strengths"][2])
        self.assertEqual(len(loc["interview_tips"]), 3)
        self.assertTrue(all(len(x) <= 130 for x in loc["interview_tips"]))
        self.assertNotIn("四柱干支提供了理解自身特质的文化视角", text)
        self.assertNotIn("万全", text)

    def test_local_bazi_strong_branch_and_plain_advice_does_not_echo_boilerplate(self):
        loc = jo._local_bazi(
            _bazi_board(verdict="身强", top={"食神": 3, "正财": 2, "正官": 2},
                        elements=["木", "水"], ten_gods=["食伤", "财"]), [])
        self.assertIn("判为身强", loc["summary"])
        self.assertIn("表达与产出", loc["strengths"][0])
        self.assertIn("主动输出是优势", loc["strengths"][2])
        self.assertIn("食伤、财", json.dumps(loc, ensure_ascii=False))
        self.assertNotIn("本内容仅供内部娱乐参考", json.dumps(loc, ensure_ascii=False))

    def test_local_bazi_small_or_empty_counts_falls_back_without_inventing(self):
        loc = jo._local_bazi({"day_master": "甲", "day_master_element": "木",
                              "shi_shen_count": {}, "favorable": {}}, [])
        self.assertEqual(len(loc["interview_tips"]), 3)
        self.assertIn("十神分布较均衡", loc["summary"])
        self.assertNotIn("七杀", json.dumps(loc, ensure_ascii=False))

    def test_validation_allows_grounded_direct_judgments_but_keeps_privacy_and_term_guards(self):
        rec = {"module": "bazi", "board": _bazi_board(), "local": {}}
        good = {"summary": "身弱的你更要先借力：前期一定要把目标拆小，先找有经验的人校准，而不是独自硬扛。这并非概率判断。",
                "tips": ["先写下本周最想推进的两件事，再约一位信任的人给反馈。",
                         "面试前用两个真实项目各写四句话，先给结论再给证据。",
                         "沟通结束后记录对方的问题与自己的卡点，下一次只改一个点。"]}
        obj, reason = jo._validate_ai_output(json.dumps(good, ensure_ascii=False), rec)
        self.assertEqual(reason, "ok", reason)
        self.assertEqual(obj["summary"], good["summary"])
        # 有盘面依据的直断：日期、数字、百分比、绝对化措辞都不再一刀切回退。
        direct = ("按盘面，身弱有比肩帮身、七杀受压，这次面试通过的机会大，录用概率约80%；"
                  "建议你在2026年3月2日前跟进，你一定能拿到复试机会。")
        obj, reason = jo._validate_ai_output(json.dumps(
            {"summary": direct, "tips": good["tips"]}, ensure_ascii=False), rec)
        self.assertEqual(reason, "ok", reason)
        self.assertEqual(obj["summary"], direct)
        # 联系方式、HTML、链接等格式/隐私边界仍然保留。
        for bad in ("加我微信 abc12345", "联系 a@b.com", "<b>结论</b>", "申请链接 https://example.com"):
            payload = {"summary": bad, "tips": good["tips"]}
            obj, reason = jo._validate_ai_output(json.dumps(payload, ensure_ascii=False), rec)
            self.assertIsNone(obj, bad)
            self.assertTrue(reason, bad)
            self.assertIn(reason, {"contact", "html", "markdown", "link"}, (bad, reason))
        zi = {"module": "ziwei", "board": {"palaces": [{"major_stars": [{"name": "紫微"}]}]},
              "local": {}}
        obj, reason = jo._validate_ai_output(json.dumps(
            {"summary": "破军星主威，认真准备。", "tips": good["tips"]}, ensure_ascii=False), zi)
        self.assertIsNone(obj)
        self.assertEqual(reason, "term:破军")

    def test_summary_and_tips_allow_practical_depth_but_have_caps(self):
        rec = {"module": "bazi", "board": _bazi_board(), "local": {}}
        tips = ["甲" * 220, "乙" * 220, "丙" * 220, "丁" * 220]
        self.assertEqual(jo._validate_ai_output(
            json.dumps({"summary": "甲" * 2200, "tips": tips}, ensure_ascii=False), rec)[1], "ok")
        self.assertEqual(jo._validate_ai_output(
            json.dumps({"summary": "甲" * 2201, "tips": tips}, ensure_ascii=False), rec)[1],
            "too-long:summary")
        self.assertEqual(jo._validate_ai_output(
            json.dumps({"summary": "甲" * 20, "tips": ["甲" * 221, "乙", "丙", "丁"]}, ensure_ascii=False), rec)[1],
            "too-long:tips")

    def test_detailed_summary_keeps_four_paragraphs_and_three_to_five_tips(self):
        rec = {"module": "bazi", "board": _bazi_board(), "local": {}}
        summary = ("【核心判断】先借力校准，再把目标拆小。\n\n"
                   "【盘面依据】日主戊土失令而身弱，七杀三见；比肩可用来借力。\n\n"
                   "【放到你的求职场景】面试回答先给结论；遇到追问时用真实案例说明动作。\n\n"
                   "【优先修正与验证】本周先改掉独自硬扛的习惯；约同事模拟一次追问，记录卡点。")
        tips = ["先写下本周最想推进的两件事和完成标准，再请同事逐条给反馈。",
                "把一段真实项目写成四句话：目标、动作、结果、复盘，再练习先讲结论。",
                "约一位信任的同行模拟一次追问，结束后记录自己卡住的两处并重答。",
                "下一次沟通前先列出三个要确认的问题，沟通后补记对方回答和待办。"]
        obj, reason = jo._validate_ai_output(
            json.dumps({"summary": summary, "tips": tips}, ensure_ascii=False), rec)
        self.assertEqual(reason, "ok")
        self.assertEqual(obj["summary"], summary)
        self.assertEqual(len(obj["tips"]), 4)
        # 3 条旧样本继续兼容，5 条新详细建议也可用；过少或过多仍拒绝。
        five = tips + ["把这次复盘写成三条可检查的记录，下一次只改其中最薄弱的一处。"]
        six = five + ["最后把要确认的问题按优先级排好，约好下一次回看的时间。"]
        for payload_tips, expected in ((tips[:3], "ok"), (five, "ok"), (tips[:2], "tips"), (six, "tips")):
            got, why = jo._validate_ai_output(json.dumps(
                {"summary": summary, "tips": payload_tips}, ensure_ascii=False), rec)
            self.assertEqual(why, expected, len(payload_tips))
        # 控制字符不让通过；但 summary 的换行是用来分段的。
        got, why = jo._validate_ai_output(json.dumps(
            {"summary": summary, "tips": ["甲\n乙", "丙", "丁"]}, ensure_ascii=False), rec)
        self.assertEqual(why, "control")
        got, why = jo._validate_ai_output(json.dumps(
            {"summary": "第一段\x07第二段", "tips": tips[:3]}, ensure_ascii=False), rec)
        self.assertEqual(why, "control")

    def test_long_output_tolerates_raw_newlines_and_drops_empty_trailing_headings(self):
        rec = {"module": "bazi", "board": _bazi_board(), "local": {}}
        raw = ('{"summary":"第一段：先看盘面。\n\n第二段：再落到行动。","tips":["甲","乙","丙"]}')
        obj, reason = jo._validate_ai_output(raw, rec)
        self.assertEqual(reason, "ok")
        self.assertIn("\n\n", obj["summary"])
        messy = ("第一段有内容。\n\n第二段有内容。\n\n"
                 "【盘面依据】\n\n【放到你的求职场景】\n\n【优先修正与验证】")
        obj, reason = jo._validate_ai_output(json.dumps(
            {"summary": messy, "tips": ["甲", "乙", "丙"]}, ensure_ascii=False), rec)
        self.assertEqual(reason, "ok")
        self.assertEqual(obj["summary"], "第一段有内容。\n\n第二段有内容。")

    def test_liuyao_derived_relation_terms_require_the_actual_relation(self):
        base = {"meta": {}, "primary": {"relations": {"liuChong": False, "liuHe": False, "sanHe": []}},
                "changed": {"relations": {"liuChong": False, "liuHe": False, "sanHe": []}}}
        tips = ["先核对岗位职责。", "再准备一个真实案例。", "沟通后记录待确认项。"]
        rec = {"module": "liuyao", "board": {"chart": base}, "local": {}}
        self.assertIn("term:六冲", jo._validate_ai_output(json.dumps(
            {"summary": "变卦为六冲，先别急着下结论。", "tips": tips}, ensure_ascii=False), rec)[1])
        base["changed"]["relations"]["liuChong"] = True
        obj, reason = jo._validate_ai_output(json.dumps(
            {"summary": "变卦为六冲，先别急着下结论。", "tips": tips}, ensure_ascii=False), rec)
        self.assertEqual(reason, "ok")
        self.assertIn("六冲", obj["summary"])

    def test_parser_tolerates_fence_or_extra_explanation_key_without_rendering_it(self):
        rec = {"module": "bazi", "board": _bazi_board(), "local": {}}
        body = {"summary": "先借力校准，再拿小成果验证方向，面试时先讲结论和依据。",
                "tips": ["先写三条目标与验收标准。", "准备两个真实案例并录音复盘。", "约一位伙伴模拟一次追问。"],
                "basis": ["七杀3", "身弱取印比"]}
        fenced = "```json\n" + json.dumps(body, ensure_ascii=False) + "\n```"
        obj, reason = jo._validate_ai_output(fenced, rec)
        self.assertEqual(reason, "ok")
        self.assertEqual(set(obj), {"summary", "tips"})
        self.assertNotIn("basis", json.dumps(obj, ensure_ascii=False))
        self.assertEqual(jo._validate_ai_output("not-json", rec)[1], "bad-json")

    def test_local_ziwei_and_qimen_use_their_own_chart_fields_instead_of_generic_copy(self):
        board = {
            "mutagens": [{"star": "天机", "mutagen": "禄"}, {"star": "太阴", "mutagen": "忌"}],
            "palaces": [
                {"is_soul_palace": True, "is_body_palace": False, "major_stars": [{"name": "天相"}]},
                {"is_soul_palace": False, "is_body_palace": True, "major_stars": [{"name": "武曲"}, {"name": "贪狼"}]},
            ],
        }
        loc = jo._local_ziwei(board)
        text = json.dumps(loc, ensure_ascii=False)
        self.assertIn("命宫主星「天相」", loc["summary"])
        self.assertIn("重规则和合作", loc["summary"])
        self.assertIn("多线投入", text)
        self.assertIn("太阴化忌", text)
        self.assertEqual(len(loc["interview_tips"]), 3)
        self.assertNotIn("提供了理解自身特质的文化视角", text)
        q = jo._local_qimen({
            "method": {"name": "拆补法", "dun": "阳遁", "ju": 4, "yuan": "下元", "dunju": "阳遁4局·下元"},
            "zhi_fu": {"star": "天禽", "palace": 9, "palace_name": "离"},
            "zhi_shi": {"door": "死门", "palace": 2, "palace_name": "坤"},
            "palaces": [],
        })
        qtext = json.dumps(q, ensure_ascii=False)
        self.assertIn("值使「死门」", q["summary"])
        self.assertIn("推进节奏偏慢", q["summary"])
        self.assertIn("流程节点", qtext)
        self.assertEqual(len(q["interview_tips"]), 3)
        self.assertNotIn("提供了把握时机的文化视角", qtext)

    def test_ai_payload_omits_generic_meta_disclaimers_from_local(self):
        rec = {"module": "bazi", "board": _bazi_board(), "local": {
            "summary": "具体摘要", "strengths": ["具体优势"],
            "cautions": ["本内容仅供内部娱乐参考"], "interview_tips": ["具体行动"],
            "suggestions": ["以岗位 JD 和事实底稿为准"]}}
        p = jo._ai_payload(rec)
        self.assertEqual(set(p["local"]), {"summary", "strengths", "interview_tips"})
        blob = json.dumps(p, ensure_ascii=False)
        self.assertNotIn("本内容仅供内部娱乐参考", blob)
        self.assertNotIn("以岗位 JD 和事实底稿为准", blob)
        self.assertIn("具体行动", blob)

    def test_liuyao_local_fallback_answers_question_topic_not_only_boilerplate(self):
        board = {
            "chart": {"primary": {"name": "泽水困"}, "changed": {"name": "水风井"}},
            "analysis": {"signals": [{"tone": "favorable", "label": "世得月令"},
                                      {"tone": "caution", "label": "父母失月令"}]},
        }
        loc = jo._local_liuyao(board, "这周沟通前，我该先核对哪两个数字？")
        self.assertIn("薪资结构", loc["summary"])
        self.assertTrue(any("三个要确认的数字" in t for t in loc["interview_tips"]))
        self.assertEqual(len(loc["interview_tips"]), 3)
        # 分享会带 local summary，所以本地兜底只能按主题给建议，不能回显所问或其中的联系方式。
        self.assertNotIn("QXYZ", loc["summary"])
        self.assertNotIn("这周沟通前", loc["summary"])
        loc2 = jo._local_liuyao(board, "面试前想联系 someone@example.com")
        self.assertNotIn("someone@example.com", json.dumps(loc2, ensure_ascii=False))
        self.assertNotIn("〔联系方式〕", loc2["summary"])
        # 不写所问时仍保持旧的通用兜底。
        loc3 = jo._local_liuyao(board)
        self.assertEqual(loc3["summary"], loc["summary"].replace(
            "这次先把沟通前能核对的数字列清：薪资结构、绩效口径、到岗时间；听到模糊说法就追问计算方式。", ""))

    def test_direct_predictions_allowed_but_auto_actions_and_sycophancy_still_blocked(self):
        rec = {"module": "bazi", "board": _bazi_board(), "local": {}}
        tips = ["先写下本周最想推进的两件事，再约一位信任的人给反馈。",
                "面试前用两个真实项目各写四句话，先给结论再给证据。",
                "沟通结束后记录对方的问题与自己的卡点，下一次只改一个点。"]
        summary = ("按盘面，身弱有比肩帮身、七杀受压，这次面试通过的机会大，录用概率约80%；"
                   "建议你在2026年3月2日前跟进，你一定能拿到复试机会。")
        obj, reason = jo._validate_ai_output(json.dumps(
            {"summary": summary, "tips": tips}, ensure_ascii=False), rec)
        self.assertEqual(reason, "ok", reason)
        for bad in ("我已经自动为你投递了这个岗位。", "系统已修改你的岗位状态。",
                    "我已替你重排了盘面。", "卦象已经被改了，不用重摇。",
                    "已改盘，结果如下。", "我已经替你联系了招聘方。"):
            obj, reason = jo._validate_ai_output(json.dumps(
                {"summary": bad, "tips": tips}, ensure_ascii=False), rec)
            self.assertIsNone(obj, bad)
            self.assertEqual(reason, "auto-action", bad)
        for bad in ("如你所愿，这次肯定能成。", "你希望听好消息，我就说这个岗位很有希望。",
                    "为了让你高兴，我就说你能过。", "报喜不报忧，只挑好话讲。"):
            obj, reason = jo._validate_ai_output(json.dumps(
                {"summary": bad, "tips": tips}, ensure_ascii=False), rec)
            self.assertIsNone(obj, bad)
            self.assertEqual(reason, "sycophancy", bad)
        for benign in ("我不会替你投递，也不会修改你的状态。",
                       "不要改盘，也不要重新起摇。",
                       "我已经建议你尽快准备，但最终投递由你决定。",
                       "如果你已经投递了，可以准备跟进。"):
            obj, reason = jo._validate_ai_output(json.dumps(
                {"summary": benign, "tips": tips}, ensure_ascii=False), rec)
            self.assertEqual(reason, "ok", (benign, reason))


if __name__ == "__main__":
    unittest.main()
