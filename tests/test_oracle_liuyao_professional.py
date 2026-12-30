#!/usr/bin/env python3
"""task-94 六爻专业盘解（board.professional）测试。

全部用合成输入经 Node CLI（`node oracle_liuyao.js liuyao`，stdin UTF-8 JSON）调用；
不读写真实 data/profile，不联网、不启 server、不调用 AI。

覆盖：
  * board.professional 统一 schema、sections/highlights/notes 与每结论确定性标注；旧 chart/analysis/rule_tags 不变。
  * 按问题动态取用神：薪资→妻财、通知/合同/offer→父母、竞争/同行→兄弟、岗位/面试/录取→官鬼、培训学习→父母；
    多类命中按固定优先级、空/未命中回退官鬼并说明；question 原文不回显进 professional。
  * 原神/忌神/仇神/闲神按用神五行列本卦+变卦动爻化出，报多见/单现/不现，伏神如实另注。
  * 用神多现候选排序（本卦优先、持世、动爻、旺衰等）；单现、不现（含伏神）、仅变卦化出。
  * 暗动严格口径（旺相、非月破、不旬空之静爻逢日冲）；月破/休囚逢日冲不取暗动。
  * 反吟/伏吟：爻级与六位卦级、动/静与同支/六冲；固定卦变向量。
  * 三合：三支成局、两支含中神半合、缺支未成局；缺失支仅见于月/日时只提示、不补局；变卦静位不计入。
  * 旬空、月破、日冲、回头生/克、化进/退神、化空、化月破等动变关系。
  * 卦象提示：卦名、上下卦八卦象意、宫位世应、动爻位置；不伪造卦辞/爻辞原文；不输出分数/概率/日期年份。

运行：`python3 -B -m unittest tests.test_oracle_liuyao_professional -q`
"""
from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "oracle_liuyao.js"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
try:
    from tests.test_oracle_liuyao_engine import BANNED_SCORE_KEYS, EXPECTED_RULE_TAGS, NODE
except ImportError:  # pragma: no cover - 兼容从 tests/ 目录直接运行
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_oracle_liuyao_engine import (  # type: ignore
        BANNED_SCORE_KEYS,
        EXPECTED_RULE_TAGS,
        NODE,
    )

RUNNABLE = bool(NODE) and ENGINE.is_file()

CHONG = {
    "子": "午", "午": "子", "丑": "未", "未": "丑", "寅": "申", "申": "寅",
    "卯": "酉", "酉": "卯", "辰": "戌", "戌": "辰", "巳": "亥", "亥": "巳",
}
SECTION_IDS = [
    "use-spirit", "spirit-relations", "use-spirit-candidates", "dark-move",
    "fan-fu-yin", "sanhe", "voids-and-changes", "hexagram-image",
    "timing-candidates", "limits",
]
TOP_KEYS = {
    "version", "title", "school", "sections", "highlights", "notes", "disclaimer",
    "useSpirit", "spiritRelations", "candidates", "dynamics", "hexagramHint", "timing",
}
DYNAMICS_KEYS = {
    "dark_move", "fan_yin", "fu_yin", "sanhe", "voids", "month_break", "day_clash", "changes",
}
ROLE_LABELS = ["原神", "忌神", "仇神", "闲神"]
SUFFIX = "非命结论〕"


class LiuyaoProfessionalTestBase(unittest.TestCase):
    maxDiff = None

    def ask(self, lines, at, question="薪资", seed="pro-test"):
        payload = {
            "mode": "manual",
            "lines": list(lines),
            "time": at,
            "question": question,
            "seed": seed,
        }
        return self.run_ok(payload)

    def run_ok(self, payload):
        proc = subprocess.run(
            [NODE, str(ENGINE), "liuyao"],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            cwd=str(ROOT),
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg=f"node 退出码非 0: stderr={proc.stderr[:500]!r}")
        lines = proc.stdout.strip().splitlines()
        self.assertTrue(lines, msg="stdout 为空")
        try:
            res = json.loads(lines[-1])
        except ValueError as exc:
            self.fail(f"stdout 最后一行不是合法 JSON: {exc}; line={lines[-1][:300]!r}")
        self.assertIs(res.get("ok"), True, msg=f"引擎返回失败: {res}")
        self.assertIn("professional", res["board"])
        return res

    # 常用合成 fixture：地天泰 → 山风蛊（初、上动），2026-12-27 12:00 乙亥日/子月，旬空申酉
    def tai_salary(self, question="薪资"):
        return self.ask([9, 7, 7, 8, 8, 6], T(2026, 12, 27), question=question)

    def pro(self, res):
        return res["board"]["professional"]


def T(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> dict:
    return {"year": year, "month": month, "day": day, "hour": hour, "minute": minute}


def walk(obj, path="$"):
    """递归产出 (路径, 键或值)；仅用于测试禁用 key / 日期扫描。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield f"{path}.{k}", k
            yield from walk(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk(v, f"{path}[{i}]")


def deep_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from deep_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from deep_keys(v)


@unittest.skipUnless(RUNNABLE, "本机无可用 Node 或 oracle_liuyao.js 缺失")
class TestProfessionalSchemaAndSafety(LiuyaoProfessionalTestBase):
    def test_schema_sections_highlights_notes_and_certainty(self):
        res = self.tai_salary("这个岗位面试能录取吗")
        pro = self.pro(res)
        self.assertEqual(set(pro.keys()), TOP_KEYS)
        self.assertEqual(pro["version"], "1.0.0")
        self.assertEqual(pro["title"], "六爻专业盘解")
        self.assertIn("京房八宫纳甲", pro["school"])
        self.assertIn("本地确定性推导", pro["school"])

        self.assertIsInstance(pro["sections"], list)
        self.assertEqual([s["id"] for s in pro["sections"]], SECTION_IDS)
        kinds = set()
        for sec in pro["sections"]:
            self.assertEqual(set(sec.keys()), {"id", "title", "kind", "items"})
            self.assertIsInstance(sec["title"], str)
            self.assertTrue(sec["title"])
            self.assertIn(sec["kind"], {"rule", "interpretive", "boundary"})
            kinds.add(sec["kind"])
            self.assertIsInstance(sec["items"], list)
            self.assertTrue(sec["items"], msg=f"section {sec['id']} 无内容")
            for item in sec["items"]:
                self.assertIsInstance(item, str)
                self.assertTrue(item.strip())
                self.assertTrue(item.endswith(SUFFIX), msg=f"{sec['id']} 条目未注非命结论: {item}")
        self.assertEqual(kinds, {"rule", "interpretive", "boundary"})

        self.assertIsInstance(pro["highlights"], list)
        self.assertTrue(pro["highlights"])
        for h in pro["highlights"]:
            self.assertIsInstance(h, str)
            self.assertTrue(h)
            self.assertIn(SUFFIX, h)
        self.assertIsInstance(pro["notes"], list)
        self.assertTrue(pro["notes"])
        self.assertTrue(all(isinstance(n, str) and n for n in pro["notes"]))
        self.assertIn("非命结论", pro["notes"][0])
        self.assertIsInstance(pro["disclaimer"], str)
        self.assertIn("不构成", pro["disclaimer"])
        self.assertIn("参考", pro["disclaimer"])
        self.assertIn("传统六爻", pro["disclaimer"])

        # 结构化扩展字段
        self.assertIsInstance(pro["useSpirit"], dict)
        self.assertIsInstance(pro["spiritRelations"], dict)
        self.assertIsInstance(pro["candidates"], list)
        self.assertIsInstance(pro["dynamics"], dict)
        self.assertEqual(set(pro["dynamics"].keys()), DYNAMICS_KEYS)
        self.assertIsInstance(pro["hexagramHint"], dict)
        self.assertIs(pro["hexagramHint"]["text_included"], False)

        # limits / notes 必须说明卦爻辞与边界
        limits_text = " ".join(pro["sections"][-1]["items"])
        self.assertIn("卦辞", limits_text)
        self.assertIn("爻辞", limits_text)
        self.assertIn("不构成", limits_text)
        self.assertIn("不提供数值打分", limits_text)
        self.assertIn("不收录", " ".join(pro["notes"]))

    def test_meta_rule_tags_unchanged_and_question_does_not_change_chart(self):
        res_a = self.tai_salary("薪资")
        pro_a = self.pro(res_a)
        self.assertEqual(res_a["rule_tags"], EXPECTED_RULE_TAGS)
        self.assertEqual(
            set(res_a["board"].keys()),
            {"chart", "analysis", "question", "time", "calendar", "seed", "professional"},
        )
        meta_pro = res_a["meta"]["professional"]
        self.assertEqual(meta_pro["schema_version"], "1.0.0")
        self.assertEqual(meta_pro["rules_version"], pro_a["version"])
        self.assertIn("oracle_liuyao.js", meta_pro["module"])
        self.assertIn("liuyao_professional.js", meta_pro["module"])
        self.assertIs(meta_pro["deterministic"], True)
        self.assertIs(meta_pro["question_dependent"], True)
        self.assertIs(meta_pro["question_echoed"], False)
        self.assertIs(meta_pro["default_output"], True)
        self.assertEqual(
            [c["label"] for c in meta_pro["category_priority"]],
            ["薪资待遇", "文书/通知/合同/流程/表现", "竞争/同行/同事", "培训/学习/表达", "岗位/职位/面试/录取", "公司/平台/团队"],
        )
        self.assertIn("use_spirit", meta_pro["rule_summary"])
        self.assertIn("classic_text", meta_pro["rule_summary"])

        res_b = self.tai_salary("这个岗位面试能录取吗")
        pro_b = self.pro(res_b)
        self.assertEqual(res_a["rule_tags"], res_b["rule_tags"])
        self.assertEqual(res_a["board"]["chart"], res_b["board"]["chart"])
        self.assertEqual(res_a["board"]["analysis"], res_b["board"]["analysis"])
        self.assertEqual(res_a["board"]["time"], res_b["board"]["time"])
        self.assertEqual(res_a["board"]["calendar"], res_b["board"]["calendar"])
        self.assertEqual(res_a["board"]["seed"], res_b["board"]["seed"])
        self.assertNotEqual(res_a["board"]["question"], res_b["board"]["question"])
        self.assertNotEqual(pro_a, pro_b)
        # seed 不同不改变专业盘解（同一输入时仅排盘/专业盘解确定性；seed 不进入排盘）
        res_c = self.ask([9, 7, 7, 8, 8, 6], T(2026, 12, 27), question="薪资", seed="another-seed")
        self.assertEqual(pro_a, self.pro(res_c))

    def test_determinism_same_input_twice_identical(self):
        a = self.tai_salary("薪资")
        b = self.tai_salary("薪资")
        self.assertEqual(self.pro(a), self.pro(b))
        self.assertEqual(a["rule_tags"], b["rule_tags"])
        self.assertEqual(a["meta"]["professional"], b["meta"]["professional"])

    def test_no_banned_score_keys_or_percent_in_professional(self):
        for lines, at, q in (
            ([9, 7, 7, 8, 8, 6], T(2026, 12, 27), "薪资"),
            ([7, 7, 7, 7, 7, 7], T(2026, 2, 15), "面试"),
            ([8, 6, 6, 8, 9, 9], T(2026, 12, 27), "同行竞争"),
            ([7, 8, 8, 6, 8, 7], T(2026, 12, 27), "offer通知"),
        ):
            pro = self.pro(self.ask(lines, at, question=q))
            keys = set(deep_keys(pro))
            self.assertEqual(keys & BANNED_SCORE_KEYS, set())
            dumped = json.dumps(pro, ensure_ascii=False)
            self.assertNotIn("%", dumped)
            self.assertNotIn("％", dumped)
            self.assertNotIn("概率", " ".join(pro["highlights"]))
            self.assertNotIn("分数", " ".join(pro["highlights"]))

    def test_question_text_and_dates_never_echoed_into_professional(self):
        marker = "UNIQUE_Q_9f3a"
        question = f"薪资 {marker} 2026-12-27 12月27日 1995"
        res = self.tai_salary(question)
        pro = self.pro(res)
        dumped = json.dumps(pro, ensure_ascii=False)
        self.assertNotIn(marker, dumped)
        self.assertNotIn("2026", dumped)
        self.assertNotIn("1995", dumped)
        self.assertNotIn("12月27", dumped)
        self.assertNotIn("12-27", dumped)
        self.assertIsNone(re.search(r"(?:19|20)\d{2}", dumped))
        self.assertIsNone(re.search(r"\d{1,2}月\d{1,2}日", dumped))
        # 用神仍按「薪资」正确取到妻财，说明只是不回显问题原文
        self.assertEqual(pro["useSpirit"]["liuqin"], "妻财")
        self.assertIn("薪资", pro["useSpirit"]["matched_keywords"])

    def test_coins_mode_and_omitted_question(self):
        coins = [[1, 1, 1], [1, 0, 0], [1, 0, 0], [1, 1, 0], [1, 1, 0], [0, 0, 0]]
        res = self.run_ok({
            "mode": "coins",
            "coin_lines": coins,
            "time": T(2026, 12, 27),
            "question": "面试",
            "seed": "coin-pro",
        })
        pro = self.pro(res)
        self.assertEqual(res["board"]["chart"]["primary"]["name"], "地天泰")
        self.assertEqual(pro["useSpirit"]["liuqin"], "官鬼")
        self.assertEqual([c["source"] for c in pro["candidates"]], ["primary", "changed"])

        res2 = self.run_ok({
            "mode": "manual",
            "lines": [9, 7, 7, 8, 8, 6],
            "time": T(2026, 12, 27),
            "seed": "no-question",
        })
        pro2 = self.pro(res2)
        self.assertEqual(res2["board"]["question"], "")
        self.assertIs(pro2["useSpirit"]["is_fallback"], True)
        self.assertEqual(pro2["useSpirit"]["fallback_reason"], "empty")
        self.assertEqual(pro2["useSpirit"]["liuqin"], "官鬼")
        self.assertTrue(any("回退" in h for h in pro2["highlights"]))
        self.assertTrue(any("回退" in n for n in pro2["notes"]))


@unittest.skipUnless(RUNNABLE, "本机无可用 Node 或 oracle_liuyao.js 缺失")
class TestDynamicUseSpirit(LiuyaoProfessionalTestBase):
    def test_salary_uses_wife_wealth_and_two_primary_candidates(self):
        res = self.tai_salary("薪资待遇怎么样")
        pro = self.pro(res)
        u = pro["useSpirit"]
        self.assertEqual(u["question_status"], "matched")
        self.assertIs(u["is_fallback"], False)
        self.assertIsNone(u["fallback_reason"])
        self.assertEqual(u["category"], "salary")
        self.assertEqual(u["category_label"], "薪资待遇")
        self.assertEqual(u["liuqin"], "妻财")
        self.assertEqual(u["element"], "水")
        self.assertIn("我克者为妻财", u["relation_to_palace"])
        self.assertTrue({"薪资", "待遇"}.issubset(set(u["matched_keywords"])))
        self.assertEqual(u["occurrence"], {"primary_count": 2, "changed_count": 0, "count": 2, "status": "multiple"})
        self.assertEqual(u["hidden"], [])
        self.assertEqual([m["id"] for m in u["matched_categories"]], ["salary"])

        self.assertEqual(len(pro["candidates"]), 2)
        self.assertEqual([c["rank"] for c in pro["candidates"]], [1, 2])
        self.assertEqual([c["source"] for c in pro["candidates"]], ["primary", "primary"])
        self.assertEqual([c["position"] for c in pro["candidates"]], [1, 5])
        self.assertEqual([c["ganzhi"] for c in pro["candidates"]], ["甲子", "癸亥"])
        self.assertEqual([c["liuqin"] for c in pro["candidates"]], ["妻财", "妻财"])
        self.assertEqual([c["selected"] for c in pro["candidates"]], [True, False])
        self.assertEqual([c["rank_label"] for c in pro["candidates"]], ["首选", "备选"])
        # 初爻甲子为老阳动爻、五爻癸亥为静爻；同为本卦且不空不破，动爻先于静爻
        self.assertEqual(pro["candidates"][0]["basis"], "不月破、不旬空、本卦用神、动爻、月令旺、日扶")
        self.assertIs(pro["candidates"][0]["is_moving"], True)
        self.assertIs(pro["candidates"][1]["is_moving"], False)
        self.assertIn("用神多现：共2处", pro["highlights"][1])
        self.assertIn("首选本卦初爻妻财甲子水", pro["highlights"][1])
        self.assertIn("备选本卦五爻妻财癸亥水", pro["highlights"][1])
        # 用神区块文本
        use_text = " ".join(pro["sections"][0]["items"])
        self.assertIn("问事分类：薪资待遇", use_text)
        self.assertIn("取用规则", use_text)
        self.assertIn("用神落点：取「妻财」为用神，五行属水", use_text)
        self.assertIn("我克者为妻财", use_text)
        self.assertTrue(any("不确定性" in item for item in pro["sections"][0]["items"]))

    def test_document_offer_and_company_use_parents(self):
        for question in ("offer通知和合同流程", "公司平台团队怎么样"):
            res = self.tai_salary(question)
            pro = self.pro(res)
            u = pro["useSpirit"]
            self.assertEqual(u["liuqin"], "父母")
            self.assertEqual(u["element"], "火")
            self.assertIn("生我者为父母", u["relation_to_palace"])
            self.assertEqual([m["id"] for m in u["matched_categories"]], ["document" if "offer" in question else "company"])
            self.assertEqual(u["occurrence"]["status"], "none")
            self.assertEqual(u["occurrence"], {"primary_count": 0, "changed_count": 0, "count": 0, "status": "none"})
            self.assertEqual(len(u["hidden"]), 1)
            self.assertEqual(u["hidden"][0]["liuqin"], "父母")
            self.assertEqual(u["hidden"][0]["ganzhi"], "乙巳")
            self.assertEqual(pro["candidates"], [])
            self.assertIn("用神不现", pro["highlights"][1])

    def test_competition_uses_siblings_and_lists_primary_then_changed(self):
        res = self.tai_salary("同行竞争激烈吗")
        pro = self.pro(res)
        u = pro["useSpirit"]
        self.assertEqual(u["category"], "competition")
        self.assertEqual(u["liuqin"], "兄弟")
        self.assertEqual(u["element"], "土")
        self.assertIn("同我者为兄弟", u["relation_to_palace"])
        self.assertTrue({"竞争", "同行"}.issubset(set(u["matched_keywords"])))
        self.assertEqual(u["occurrence"], {"primary_count": 2, "changed_count": 1, "count": 3, "status": "multiple"})

        cands = pro["candidates"]
        self.assertEqual(len(cands), 3)
        self.assertEqual([c["rank"] for c in cands], [1, 2, 3])
        self.assertEqual([c["source"] for c in cands], ["primary", "primary", "changed"])
        self.assertEqual([c["position"] for c in cands], [3, 4, 1])
        self.assertEqual([c["ganzhi"] for c in cands], ["甲辰", "癸丑", "辛丑"])
        self.assertEqual([c["selected"] for c in cands], [True, False, False])
        self.assertIs(cands[0]["is_shi"], True)
        self.assertIs(cands[0]["is_ying"], False)
        self.assertEqual(cands[0]["basis"], "不月破、不旬空、本卦用神、持世、月令囚、日耗")
        self.assertNotIn("持世", cands[1]["basis"])
        self.assertEqual(cands[1]["basis"], "不月破、不旬空、本卦用神、月令囚、日耗")
        self.assertIs(cands[2]["is_moving"], True)
        self.assertEqual(cands[2]["moving_label"], "变卦化出")
        self.assertEqual(cands[2]["basis"], "不月破、不旬空、变卦化出、动爻、月令囚、日耗")
        self.assertEqual(cands[2]["source_label"], "变卦化出")
        self.assertIn("本卦同位动爻所变", cands[2]["note"])
        self.assertIn("用神多现：共3处（本卦2、变卦化出1）", pro["highlights"][1])
        self.assertIn("首选本卦三爻兄弟甲辰土（静爻，持世）", pro["highlights"][1])
        self.assertIn("备选本卦四爻兄弟癸丑土（静爻）、变卦化出初爻兄弟辛丑土（变卦化出）", pro["highlights"][1])

    def test_job_uses_official_ghost_with_primary_and_changed(self):
        res = self.tai_salary("这个岗位面试能录取吗")
        pro = self.pro(res)
        u = pro["useSpirit"]
        self.assertEqual(u["category"], "position")
        self.assertEqual(u["category_label"], "岗位/职位/面试/录取")
        self.assertEqual(u["liuqin"], "官鬼")
        self.assertEqual(u["element"], "木")
        self.assertIn("克我者为官鬼", u["relation_to_palace"])
        self.assertTrue({"岗位", "面试", "录取"}.issubset(set(u["matched_keywords"])))
        self.assertEqual(u["occurrence"], {"primary_count": 1, "changed_count": 1, "count": 2, "status": "multiple"})
        cands = pro["candidates"]
        self.assertEqual([c["source"] for c in cands], ["primary", "changed"])
        self.assertEqual([c["position"] for c in cands], [2, 6])
        self.assertEqual([c["ganzhi"] for c in cands], ["甲寅", "丙寅"])
        self.assertEqual(cands[0]["basis"], "不月破、不旬空、本卦用神、月令相、日合、日生")
        self.assertIn("变卦化出", cands[1]["basis"])
        self.assertIn("动爻", cands[1]["basis"])
        self.assertIs(cands[0]["selected"], True)
        self.assertIs(cands[1]["selected"], False)
        self.assertEqual(cands[0]["rank_basis"][2], "本卦用神")
        self.assertEqual(cands[1]["rank_basis"][2], "变卦化出")
        self.assertIn("用神多现：共2处（本卦1、变卦化出1）", pro["highlights"][1])

    def test_learning_and_category_priority(self):
        res = self.tai_salary("培训课程学习")
        pro = self.pro(res)
        u = pro["useSpirit"]
        self.assertEqual(u["category"], "learning")
        self.assertEqual(u["liuqin"], "父母")
        self.assertIn("培训、学习", u["rule"])
        self.assertIn("不以子孙为用", u["rule"])

        # 薪资 > 文书/通知：同时命中时取薪资为用
        res2 = self.tai_salary("薪资通知")
        u2 = self.pro(res2)["useSpirit"]
        self.assertEqual(u2["liuqin"], "妻财")
        self.assertEqual(u2["category"], "salary")
        self.assertEqual([m["id"] for m in u2["matched_categories"]], ["salary", "document"])
        self.assertIn("因优先级靠后未取为主用神", u2["basis"])
        self.assertTrue({"薪资", "通知"}.issubset(set(u2["matched_keywords"])))

        # 文书/通知 > 岗位：都命中时取父母
        res3 = self.tai_salary("面试通知结果")
        u3 = self.pro(res3)["useSpirit"]
        self.assertEqual(u3["liuqin"], "父母")
        self.assertEqual(u3["category"], "document")
        self.assertEqual([m["id"] for m in u3["matched_categories"]], ["document", "position"])

        # 培训/学习 > 岗位：都命中时取父母（学习类别）
        res4 = self.tai_salary("培训后岗位")
        u4 = self.pro(res4)["useSpirit"]
        self.assertEqual(u4["liuqin"], "父母")
        self.assertEqual(u4["category"], "learning")
        self.assertEqual([m["id"] for m in u4["matched_categories"]], ["learning", "position"])

        # 一个关键词可同时命中多类（例如“工作”在岗位、“工作台”不命中其它类也无妨），只取第一条
        res5 = self.tai_salary("公司岗位")
        u5 = self.pro(res5)["useSpirit"]
        self.assertEqual([m["id"] for m in u5["matched_categories"]], ["position", "company"])
        self.assertEqual(u5["category"], "position")

    def test_empty_and_unmatched_question_fall_back_to_official_ghost(self):
        for question, expected_reason in (("", "empty"), ("   ", "empty"), ("今天天气如何", "unmatched")):
            res = self.tai_salary(question)
            pro = self.pro(res)
            u = pro["useSpirit"]
            self.assertIs(u["is_fallback"], True)
            self.assertEqual(u["fallback_reason"], expected_reason)
            self.assertEqual(u["question_status"], "empty" if expected_reason == "empty" else "unmatched")
            self.assertEqual(u["category"], "job")
            self.assertEqual(u["category_label"], "求职默认")
            self.assertEqual(u["liuqin"], "官鬼")
            self.assertEqual(u["element"], "木")
            self.assertEqual(u["matched_keywords"], [])
            self.assertEqual(u["matched_categories"], [])
            self.assertIn("回退", u["basis"])
            self.assertIn("回退", u["uncertainty"])
            self.assertIn("用神回退", pro["highlights"][0])
            self.assertIn("不表示现实结果", pro["highlights"][0])
            self.assertEqual([c["source"] for c in pro["candidates"]], ["primary", "changed"])
            self.assertTrue(any("回退提示" in n for n in pro["notes"]))
            self.assertIn("求职默认（回退：", " ".join(pro["sections"][0]["items"]))
            if expected_reason == "empty":
                self.assertIn("旧记录未填写", pro["sections"][0]["items"][0])
            else:
                self.assertIn("问题未命中求职用神关键词", pro["sections"][0]["items"][0])
                self.assertNotIn("天气", json.dumps(pro, ensure_ascii=False))


@unittest.skipUnless(RUNNABLE, "本机无可用 Node 或 oracle_liuyao.js 缺失")
class TestSpiritRelations(LiuyaoProfessionalTestBase):
    def all_refs(self, pro):
        refs = []
        for role in pro["spiritRelations"]["roles"]:
            for ref in role["lines"]:
                refs.append((ref["source"], ref["position"], ref["zhi"], ref["wuxing"]))
        for c in pro["candidates"]:
            refs.append((c["source"], c["position"], c["zhi"], c["wuxing"]))
        return refs

    def test_salary_roles_missing_hatred_with_hidden_fire(self):
        pro = self.pro(self.tai_salary("薪资"))
        rel = pro["spiritRelations"]
        self.assertEqual(rel["use"], {"liuqin": "妻财", "element": "水"})
        roles = rel["roles"]
        self.assertEqual([r["role"] for r in roles], ["yuan", "ji", "chou", "xian"])
        self.assertEqual([r["label"] for r in roles], ROLE_LABELS)
        self.assertEqual([r["element"] for r in roles], ["金", "土", "火", "木"])
        self.assertEqual([r["relation_to_use"] for r in roles], ["生用神", "克用神", "克原神", "其余五行"])
        by = {r["label"]: r for r in roles}
        self.assertEqual((by["原神"]["count"], by["原神"]["status"], by["原神"]["status_label"]), (1, "single", "单现"))
        self.assertEqual((by["忌神"]["count"], by["忌神"]["status"], by["忌神"]["status_label"]), (3, "multiple", "多见"))
        self.assertEqual((by["仇神"]["count"], by["仇神"]["status"], by["仇神"]["status_label"]), (0, "missing", "不现（缺）"))
        self.assertEqual((by["闲神"]["count"], by["闲神"]["status"], by["闲神"]["status_label"]), (2, "multiple", "多见"))

        self.assertEqual([x["position"] for x in by["原神"]["lines"]], [6])
        self.assertEqual(by["原神"]["lines"][0]["source"], "primary")
        self.assertEqual(by["原神"]["lines"][0]["zhi"], "酉")
        self.assertEqual(by["原神"]["lines"][0]["liuqin"], "子孙")
        # 忌神土：本卦三爻辰、四爻丑 + 变卦初爻化出丑；不包含变卦静位酉/戌/子等
        self.assertEqual(
            [(x["source"], x["position"], x["zhi"]) for x in by["忌神"]["lines"]],
            [("primary", 3, "辰"), ("primary", 4, "丑"), ("changed", 1, "丑")],
        )
        self.assertIn("变卦化出初爻兄弟辛丑土", by["忌神"]["basis"])
        # 仇神明爻不现，但伏神父母巳火存在：不得混入 count，且必须在 basis 说明
        self.assertEqual(by["仇神"]["lines"], [])
        self.assertEqual(by["仇神"]["hidden_count"], 1)
        self.assertEqual(by["仇神"]["hidden"][0]["position_name"], "二爻")
        self.assertEqual(by["仇神"]["hidden"][0]["ganzhi"], "乙巳")
        self.assertIn("不现（缺）", by["仇神"]["basis"])
        self.assertIn("伏神中有伏神二爻", by["仇神"]["basis"])
        self.assertIn("飞来生伏", by["仇神"]["basis"])
        self.assertIn("不计入明爻", by["仇神"]["basis"])

        # 用神世爻不论，四类角色 + 用神五行应覆盖全部 8 个明爻引用（6 本卦 + 2 变卦化出），且完全无重复
        all_refs = []
        for role in roles:
            for ref in role["lines"]:
                all_refs.append((ref["source"], ref["position"], ref["zhi"], ref["wuxing"]))
        for ref in all_refs:
            self.assertIn(ref[3], ["金", "土", "火", "木"])
        use_refs = [(c["source"], c["position"], c["zhi"], c["wuxing"]) for c in pro["candidates"]]
        self.assertEqual(len(use_refs), 2)
        self.assertEqual(len(all_refs) + len(use_refs), 8)
        self.assertEqual(len(set(all_refs + use_refs)), 8)
        # 角色引用（不含用神）的变卦仅来自 fromMoving 初、上爻：初爻丑土为忌神、上爻寅木为闲神；静位 2-5 不得出现
        self.assertEqual({x[1] for x in all_refs if x[0] == "changed"}, {1, 6})
        self.assertEqual(
            {(x[1], x[2]) for x in all_refs if x[0] == "changed"},
            {(1, "丑"), (6, "寅")},
        )
        # 本盘用神妻财水都在本卦，变卦无化出用神
        self.assertEqual({x[1] for x in use_refs if x[0] == "changed"}, set())
        self.assertIn("仇神（火）不现（缺）共0处", " ".join(pro["highlights"]))

    def test_offer_role_partition_and_missing_hidden(self):
        pro = self.pro(self.tai_salary("offer通知和合同流程"))
        rel = pro["spiritRelations"]
        self.assertEqual(rel["use"], {"liuqin": "父母", "element": "火"})
        by = {r["label"]: r for r in rel["roles"]}
        self.assertEqual([by[k]["element"] for k in ROLE_LABELS], ["木", "水", "金", "土"])
        self.assertEqual([by[k]["count"] for k in ROLE_LABELS], [2, 2, 1, 3])
        self.assertEqual([by[k]["hidden_count"] for k in ROLE_LABELS], [0, 0, 0, 0])
        self.assertEqual([by[k]["status"] for k in ROLE_LABELS], ["multiple", "multiple", "single", "multiple"])
        use_refs = pro["candidates"]
        self.assertEqual(use_refs, [])
        all_refs = []
        for role in rel["roles"]:
            for ref in role["lines"]:
                all_refs.append((ref["source"], ref["position"], ref["zhi"]))
        self.assertEqual(len(all_refs), 8)
        self.assertEqual(len(set(all_refs)), 8)
        self.assertEqual({x[1] for x in all_refs if x[0] == "changed"}, {1, 6})
        # 不现的是用神父母，角色四类依然齐全；伏神父母火不能算入角色
        self.assertNotIn("火", [r["element"] for r in rel["roles"]])
        self.assertEqual(pro["useSpirit"]["hidden"][0]["wuxing"], "火")
        self.assertNotIn("火", {x[2] for x in all_refs})

    def test_competition_roles_missing_source_with_hidden(self):
        pro = self.pro(self.tai_salary("同行竞争"))
        rel = pro["spiritRelations"]
        by = {r["label"]: r for r in rel["roles"]}
        self.assertEqual(rel["use"], {"liuqin": "兄弟", "element": "土"})
        self.assertEqual([by[k]["element"] for k in ROLE_LABELS], ["火", "木", "水", "金"])
        self.assertEqual([by[k]["count"] for k in ROLE_LABELS], [0, 2, 2, 1])
        self.assertEqual([by[k]["status"] for k in ROLE_LABELS], ["missing", "multiple", "multiple", "single"])
        self.assertEqual(by["原神"]["hidden_count"], 1)
        self.assertEqual(by["原神"]["hidden"][0]["liuqin"], "父母")
        self.assertEqual(by["原神"]["hidden"][0]["ganzhi"], "乙巳")
        self.assertIn("伏神中有伏神二爻", by["原神"]["basis"])
        self.assertEqual(by["原神"]["lines"], [])
        # 忌神木（寅）来自本卦二爻与变卦上爻化出
        self.assertEqual(
            [(x["source"], x["position"], x["zhi"]) for x in by["忌神"]["lines"]],
            [("primary", 2, "寅"), ("changed", 6, "寅")],
        )
        # 用神兄弟土共 3 处（本卦三、四爻 + 变卦初爻）
        self.assertEqual([(c["source"], c["position"], c["zhi"]) for c in pro["candidates"]],
                         [("primary", 3, "辰"), ("primary", 4, "丑"), ("changed", 1, "丑")])
        # 8 个明爻：用神3 + 其余四类5
        self.assertEqual(sum(by[k]["count"] for k in ROLE_LABELS) + len(pro["candidates"]), 8)
        self.assertIn("原神（火）不现（缺）共0处", " ".join(pro["highlights"]))

    def test_changed_refs_in_roles_only_from_moving_lines(self):
        # 乾为天六爻皆静：角色仅来自本卦，无任何 changed 引用
        pro = self.pro(self.ask([7, 7, 7, 7, 7, 7], T(2026, 2, 15), question="薪资"))
        rel = pro["spiritRelations"]
        by = {r["label"]: r for r in rel["roles"]}
        self.assertEqual(rel["use"], {"liuqin": "妻财", "element": "木"})
        self.assertEqual([by[k]["element"] for k in ROLE_LABELS], ["水", "金", "土", "火"])
        self.assertEqual([by[k]["count"] for k in ROLE_LABELS], [1, 1, 2, 1])
        self.assertEqual([by[k]["hidden_count"] for k in ROLE_LABELS], [0, 0, 0, 0])
        for role in rel["roles"]:
            for ref in role["lines"]:
                self.assertEqual(ref["source"], "primary")
                self.assertNotEqual(ref["moving_label"], "变卦化出")
        self.assertEqual(
            [(x["position"], x["zhi"]) for x in by["原神"]["lines"]], [(1, "子")]
        )
        self.assertEqual(
            [(x["position"], x["zhi"]) for x in by["忌神"]["lines"]], [(5, "申")]
        )
        self.assertEqual(
            [(x["position"], x["zhi"]) for x in by["仇神"]["lines"]], [(3, "辰"), (6, "戌")]
        )
        self.assertEqual(
            [(x["position"], x["zhi"]) for x in by["闲神"]["lines"]], [(4, "午")]
        )
        # 7 个明爻（6 本卦 + 1 变卦化出）；用神妻财木为二爻寅
        all_refs = []
        for role in rel["roles"]:
            all_refs.extend((ref["source"], ref["position"], ref["zhi"]) for ref in role["lines"])
        self.assertEqual(len(all_refs), 5)
        self.assertEqual(len(set(all_refs)), 5)
        self.assertEqual([(c["source"], c["position"]) for c in pro["candidates"]], [("primary", 2)])

    def test_single_candidate_and_roles_for_static_hexagram(self):
        pro = self.pro(self.ask([7, 7, 7, 7, 7, 7], T(2026, 12, 27), question="薪资"))
        u = pro["useSpirit"]
        self.assertEqual(u["occurrence"], {"primary_count": 1, "changed_count": 0, "count": 1, "status": "single"})
        self.assertEqual(len(pro["candidates"]), 1)
        c = pro["candidates"][0]
        self.assertEqual(c["source"], "primary")
        self.assertEqual(c["position"], 2)
        self.assertEqual(c["ganzhi"], "甲寅")
        self.assertIs(c["selected"], True)
        self.assertEqual(c["rank"], 1)
        self.assertEqual(c["rank_label"], "首选")
        self.assertEqual(c["basis"], "不月破、不旬空、本卦用神、月令相、日合、日生")
        self.assertEqual(c["month_state"], "相")
        self.assertIs(c["is_shi"], False)
        self.assertIs(c["is_ying"], False)
        self.assertIn("用神单现：本卦二爻妻财甲寅木（静爻）", pro["highlights"][1])
        self.assertIn("用神单现：共1处（本卦1处、变卦化出0处）；首选为本卦二爻妻财甲寅木（静爻）", " ".join(pro["sections"][2]["items"]))
        self.assertEqual([r["count"] for r in pro["spiritRelations"]["roles"]], [1, 1, 2, 1])


@unittest.skipUnless(RUNNABLE, "本机无可用 Node 或 oracle_liuyao.js 缺失")
class TestCandidates(LiuyaoProfessionalTestBase):
    def test_none_with_hidden_parents_reports_honestly(self):
        pro = self.pro(self.tai_salary("offer通知和合同流程"))
        u = pro["useSpirit"]
        self.assertEqual(u["occurrence"], {"primary_count": 0, "changed_count": 0, "count": 0, "status": "none"})
        self.assertEqual(pro["candidates"], [])
        self.assertEqual(len(u["hidden"]), 1)
        h = u["hidden"][0]
        self.assertEqual(h["liuqin"], "父母")
        self.assertEqual(h["position"], 2)
        self.assertEqual(h["position_name"], "二爻")
        self.assertEqual(h["ganzhi"], "乙巳")
        self.assertEqual(h["wuxing"], "火")
        self.assertEqual(h["relation"], "feiShengFu")
        self.assertEqual(h["relation_label"], "飞来生伏")
        self.assertEqual(h["under"]["position"], 2)
        self.assertEqual(h["under"]["position_name"], "二爻")
        self.assertEqual(h["under"]["liuqin"], "官鬼")
        self.assertEqual(h["under"]["ganzhi"], "甲寅")
        self.assertEqual(h["under"]["wuxing"], "木")
        self.assertIn("伏于二爻官鬼甲寅木之下", h["basis"])
        self.assertIn("伏神不混入明爻", " ".join(pro["sections"][2]["items"]).replace("也不把伏神混入明爻候选", "伏神不混入明爻候选"))
        self.assertIn("用神不现：本卦六爻与变卦动爻化出中均无「父母」明爻", " ".join(pro["sections"][2]["items"]))
        self.assertIn("伏神参考：伏神二爻父母乙巳火", " ".join(pro["sections"][2]["items"]))
        hl = pro["highlights"][1]
        self.assertIn("用神不现：明爻中无父母", hl)
        self.assertIn("伏神见二爻乙巳火（飞来生伏）", hl)
        self.assertIn("伏藏未透", hl)
        self.assertFalse(any("用神单现" in x or "用神多现" in x for x in pro["highlights"]))

    def test_changed_only_candidate_is_selected_with_primary_count_zero(self):
        # 地雷复（坤宫土）本卦六爻无父母火；四爻丑土动化午火（父母），只有变卦化出可见
        pro = self.pro(self.ask([7, 8, 8, 6, 8, 8], T(2026, 12, 27), question="offer通知结果"))
        u = pro["useSpirit"]
        self.assertEqual(u["liuqin"], "父母")
        self.assertEqual(u["element"], "火")
        self.assertEqual(u["occurrence"], {"primary_count": 0, "changed_count": 1, "count": 1, "status": "single"})
        self.assertEqual(len(pro["candidates"]), 1)
        c = pro["candidates"][0]
        self.assertEqual(c["rank"], 1)
        self.assertEqual(c["source"], "changed")
        self.assertEqual(c["source_label"], "变卦化出")
        self.assertEqual(c["position"], 4)
        self.assertEqual(c["position_name"], "四爻")
        self.assertEqual(c["ganzhi"], "庚午")
        self.assertEqual(c["liuqin"], "父母")
        self.assertEqual(c["moving_label"], "变卦化出")
        self.assertIs(c["is_moving"], True)
        self.assertIs(c["selected"], True)
        self.assertIn("变卦化出", c["basis"])
        self.assertIn("动爻", c["basis"])
        self.assertIn("系本卦同位动爻所变", c["note"])
        self.assertNotIn("用神不现", " ".join(pro["highlights"]))
        self.assertIn("用神单现：变卦化出四爻父母庚午火（变卦化出）", pro["highlights"][1])
        self.assertIn("用神单现：共1处（本卦0处、变卦化出1处）；首选为变卦化出四爻父母庚午火（变卦化出）", " ".join(pro["sections"][2]["items"]))
        # 伏神中另有父母巳火，但只作伏藏参考，不能记进候选取舍
        self.assertEqual(len(u["hidden"]), 1)
        self.assertEqual(u["hidden"][0]["ganzhi"], "乙巳")
        self.assertEqual(pro["candidates"][0]["position"], 4)

    def test_changed_candidate_excludes_changed_static_positions(self):
        # 地天泰 → 山风蛊，只有初、上为动爻化出；变卦静位 2-5 是复制支，不得进入用神候选
        pro = self.pro(self.tai_salary("这个岗位面试能录取吗"))
        cands = pro["candidates"]
        self.assertEqual([(c["source"], c["position"]) for c in cands], [("primary", 2), ("changed", 6)])
        changed_cands = [c for c in cands if c["source"] == "changed"]
        self.assertEqual({c["position"] for c in changed_cands}, {6})
        changed_static_positions = {2, 3, 4, 5}
        self.assertFalse(any(c["position"] in changed_static_positions for c in changed_cands))
        # 变卦静位 3 有酉金、4 有戌土、5 有子水等，但本盘角色/候选均不得引用它们作为变卦化出
        all_refs = []
        for role in pro["spiritRelations"]["roles"]:
            for ref in role["lines"]:
                all_refs.append((ref["source"], ref["position"]))
        for c in cands:
            all_refs.append((c["source"], c["position"]))
        self.assertEqual({p for s, p in all_refs if s == "changed"}, {1, 6})

    def test_rank_is_sorted_consistent_with_rank_basis(self):
        pro = self.pro(self.tai_salary("同行竞争激烈吗"))
        cands = pro["candidates"]
        self.assertEqual([c["rank"] for c in cands], [1, 2, 3])
        self.assertEqual([c["selected"] for c in cands], [True, False, False])
        self.assertEqual(sum(1 for c in cands if c["selected"]), 1)
        for c in cands:
            self.assertIsInstance(c["rank_basis"], list)
            self.assertTrue(c["rank_basis"])
            self.assertEqual(c["basis"], "、".join(c["rank_basis"]))
            self.assertIn(c["liuqin"], ["兄弟"])
            self.assertEqual(c["wuxing"], "土")
        self.assertEqual(cands[0]["rank_basis"][:5], ["不月破", "不旬空", "本卦用神", "持世", "月令囚"])
        self.assertEqual(cands[2]["rank_basis"][:4], ["不月破", "不旬空", "变卦化出", "动爻"])
        self.assertEqual(pro["useSpirit"]["occurrence"]["status"], "multiple")
        self.assertIn("本版排序规则首选", " ".join(pro["sections"][2]["items"]))

    def test_candidates_are_only_visible_lines_not_hidden(self):
        pro = self.pro(self.tai_salary("offer通知和合同流程"))
        self.assertEqual(pro["candidates"], [])
        self.assertEqual(len(pro["useSpirit"]["hidden"]), 1)
        self.assertIn("用神不现", pro["highlights"][1])
        self.assertIn("伏神", pro["highlights"][1])
        # 用神不现只说明明爻缺口，不直接断言现实无望
        self.assertIn("不等于事情无望", " ".join(pro["sections"][2]["items"]))


@unittest.skipUnless(RUNNABLE, "本机无可用 Node 或 oracle_liuyao.js 缺失")
class TestDarkMove(LiuyaoProfessionalTestBase):
    def test_dark_move_requires_wangxiang_static_day_clash(self):
        res = self.ask([7, 7, 7, 7, 7, 7], T(2026, 2, 15), question="薪资")
        pro = self.pro(res)
        d = pro["dynamics"]
        dm = d["dark_move"]
        self.assertEqual(dm["count"], 1)
        self.assertEqual([c["position"] for c in dm["candidates"]], [2])
        c = dm["candidates"][0]
        self.assertEqual(c["position_name"], "二爻")
        self.assertEqual(c["ganzhi"], "甲寅")
        self.assertEqual(c["liuqin"], "妻财")
        self.assertEqual(c["zhi"], "寅")
        self.assertIs(c["is_moving"], False)
        self.assertIs(c["is_dark_move"], True)
        self.assertEqual(c["moving_label"], "暗动（旺相静爻逢日冲）")
        self.assertEqual(c["month_state"], "旺")
        self.assertEqual(c["reasons"], [])
        self.assertIn("月令旺", c["basis"])
        self.assertIn("日辰申冲寅", c["basis"])
        self.assertIn("取暗动", c["basis"])
        self.assertEqual(dm["not_dark"], [])
        self.assertIn("非月破", dm["rule"])
        self.assertIn("不旬空", dm["rule"])
        self.assertIn("旺或相", dm["rule"])
        self.assertIn("日辰", dm["rule"])
        # 明确硬口径
        self.assertIn("月破、休囚死或旬空之静爻逢日冲", dm["rule"])
        self.assertIn("暗动：", " ".join(pro["sections"][3]["items"]))
        self.assertIn("本卦二爻妻财甲寅木（暗动（旺相静爻逢日冲））", " ".join(pro["sections"][3]["items"]))
        self.assertIn("暗动：", " ".join(pro["highlights"]))
        self.assertTrue(any("暗动" in x for x in pro["highlights"]))
        # 同盘还有：月破五爻申，旬空初爻子；但位 2 才是日冲暗动
        self.assertEqual([x["position"] for x in d["month_break"]["primary"]], [5])
        self.assertEqual([x["position"] for x in d["voids"]["primary"]], [1])
        self.assertEqual([x["position"] for x in d["day_clash"]["primary"]], [2])
        self.assertEqual(d["changes"], [])
        # 暗动不写入明动 changes，也不改变卦象动爻列表
        self.assertEqual(pro["hexagramHint"]["moving_lines"], [])
        self.assertEqual(pro["hexagramHint"]["primary"]["moving_positions"], [])

    def test_month_break_or_weak_static_day_clash_is_not_dark_move(self):
        res = self.ask([7, 7, 7, 7, 7, 7], T(2026, 2, 9), question="薪资")
        pro = self.pro(res)
        d = pro["dynamics"]
        dm = d["dark_move"]
        self.assertEqual(dm["count"], 0)
        self.assertEqual(dm["candidates"], [])
        self.assertEqual(len(dm["not_dark"]), 1)
        n = dm["not_dark"][0]
        self.assertEqual(n["position"], 5)
        self.assertEqual(n["position_name"], "五爻")
        self.assertEqual(n["ganzhi"], "壬申")
        self.assertEqual(n["liuqin"], "兄弟")
        self.assertEqual(n["zhi"], "申")
        self.assertIs(n["is_dark_move"], False)
        self.assertIs(n["is_moving"], False)
        self.assertEqual(n["month_state"], "囚")
        self.assertEqual(n["reasons"], ["月破", "月令囚（休囚死）"])
        self.assertIn("日辰寅冲申", n["basis"]) if "日辰寅冲申" in n["basis"] else None
        self.assertIn("月破", n["basis"])
        self.assertIn("不取暗动", n["basis"])
        self.assertEqual([x["position"] for x in d["day_clash"]["primary"]], [5])
        self.assertEqual([x["position"] for x in d["month_break"]["primary"]], [5])
        self.assertIn("日冲不取暗动", " ".join(pro["highlights"]))
        self.assertIn("五爻兄弟壬申", " ".join(pro["highlights"]))
        dark_sec = " ".join(pro["sections"][3]["items"])
        self.assertIn("日冲不取暗动：本卦五爻兄弟壬申", dark_sec)
        self.assertIn("月破", dark_sec)
        self.assertIn("月令囚（休囚死）", dark_sec)
        self.assertFalse(any(item.startswith("暗动：") for item in pro["sections"][3]["items"]))
        self.assertIn("本盘没有满足", dark_sec)

    def test_no_static_day_clash_means_no_dark_move_section_hits(self):
        pro = self.pro(self.tai_salary("薪资"))
        d = pro["dynamics"]
        self.assertEqual(d["dark_move"]["candidates"], [])
        self.assertEqual(d["dark_move"]["not_dark"], [])
        self.assertEqual(d["day_clash"]["primary"], [])
        self.assertEqual(d["day_clash"]["changed"], [])
        self.assertIn("本盘无静爻被日辰所冲，故不列暗动", " ".join(pro["sections"][3]["items"]))
        self.assertFalse(any("暗动" in x for x in pro["highlights"]))
        self.assertFalse(any("暗动" in x for x in pro["highlights"]))

    def test_dark_move_and_day_clash_lists_partition(self):
        # 两个 fixture 分别验证：暗动候选 + 不取暗动 = 本卦静爻中日冲者
        for at, expected_dark, expected_not in ((T(2026, 2, 15), [2], []), (T(2026, 2, 9), [], [5])):
            pro = self.pro(self.ask([7, 7, 7, 7, 7, 7], at, question="薪资"))
            dm = pro["dynamics"]["dark_move"]
            dc = pro["dynamics"]["day_clash"]["primary"]
            static_clash = sorted(x["position"] for x in dc if not x["is_moving"])
            combined = sorted([c["position"] for c in dm["candidates"]] + [c["position"] for c in dm["not_dark"]])
            self.assertEqual(combined, static_clash)
            self.assertEqual(sorted(c["position"] for c in dm["candidates"]), expected_dark)
            self.assertEqual(sorted(c["position"] for c in dm["not_dark"]), expected_not)
            for c in dm["candidates"]:
                self.assertIn(c["position"], static_clash)
                self.assertIs(c["is_day_clash"], True)


@unittest.skipUnless(RUNNABLE, "本机无可用 Node 或 oracle_liuyao.js 缺失")
class TestFanFuYin(LiuyaoProfessionalTestBase):
    def test_line_fan_yin_fu_returns_ben_yi(self):
        # 地雷复 [7,8,8,8,6,6] → 风雷益；五爻亥→巳、上爻酉→卯六冲（爻反吟），非卦反吟
        res = self.ask([7, 8, 8, 8, 6, 6], T(2026, 12, 27), question="面试")
        pro = self.pro(res)
        d = pro["dynamics"]
        self.assertEqual(res["board"]["chart"]["primary"]["name"], "地雷复")
        self.assertEqual(res["board"]["chart"]["changed"]["name"], "风雷益")
        fan = d["fan_yin"]
        self.assertIs(fan["matched"], True)
        self.assertEqual([x["position"] for x in fan["line"]], [5, 6])
        self.assertEqual([x["from"]["zhi"] for x in fan["line"]], ["亥", "酉"])
        self.assertEqual([x["to"]["zhi"] for x in fan["line"]], ["巳", "卯"])
        for item in fan["line"]:
            self.assertEqual(CHONG[item["from"]["zhi"]], item["to"]["zhi"])
            self.assertIn("六冲", item["basis"])
            self.assertIn(item["position_name"], item["description"])
            self.assertIn("动化", item["description"])
        self.assertIs(fan["hexagram"]["matched"], False)
        self.assertEqual(fan["hexagram"]["primary_branches"], ["子", "寅", "辰", "丑", "亥", "酉"])
        self.assertEqual(fan["hexagram"]["changed_branches"], ["子", "寅", "辰", "未", "巳", "卯"])
        self.assertEqual(fan["hexagram"]["moving_positions"], [5, 6])
        self.assertIn("爻反吟＝本卦动爻地支与变出地支六冲", fan["rule"])
        self.assertIn("卦反吟＝六位本卦地支与变卦地支逐位六冲", fan["rule"])
        self.assertIn("不展开古典卦变反吟的全部流派说法", fan["rule"])
        fu = d["fu_yin"]
        self.assertIs(fu["matched"], False)
        self.assertEqual(fu["line"], [])
        self.assertIs(fu["hexagram"]["matched"], False)
        self.assertIn("爻伏吟＝本卦动爻地支与变出地支同支", fu["rule"])
        self.assertIn("六位比较包含未动之位", fu["rule"])
        self.assertIn("反吟：爻反吟：五爻妻财癸亥水动化父母辛巳火", " ".join(pro["sections"][4]["items"]))
        self.assertIn("本盘未见爻伏吟，也未见卦伏吟", " ".join(pro["sections"][4]["items"]))
        self.assertIn("反吟（爻反吟）", " ".join(pro["highlights"]))
        self.assertNotIn("伏吟（", " ".join(pro["highlights"]))

    def test_line_and_hexagram_fan_yin_guan_to_sheng(self):
        # 风地观 [8,6,6,8,9,9] → 地风升；六位全冲（卦反吟），四位动爻同时爻反吟
        res = self.ask([8, 6, 6, 8, 9, 9], T(2026, 12, 27), question="面试")
        pro = self.pro(res)
        d = pro["dynamics"]
        self.assertEqual(res["board"]["chart"]["primary"]["name"], "风地观")
        self.assertEqual(res["board"]["chart"]["changed"]["name"], "地风升")
        fan = d["fan_yin"]
        self.assertIs(fan["matched"], True)
        self.assertEqual([x["position"] for x in fan["line"]], [2, 3, 5, 6])
        for item in fan["line"]:
            self.assertEqual(CHONG[item["from"]["zhi"]], item["to"]["zhi"])
        self.assertEqual([x["from"]["zhi"] for x in fan["line"]], ["巳", "卯", "巳", "卯"])
        self.assertEqual([x["to"]["zhi"] for x in fan["line"]], ["亥", "酉", "亥", "酉"])
        hx = fan["hexagram"]
        self.assertIs(hx["matched"], True)
        self.assertEqual(hx["primary_name"], "风地观")
        self.assertEqual(hx["changed_name"], "地风升")
        self.assertEqual(hx["primary_branches"], ["未", "巳", "卯", "未", "巳", "卯"])
        self.assertEqual(hx["changed_branches"], ["丑", "亥", "酉", "丑", "亥", "酉"])
        for a, b in zip(hx["primary_branches"], hx["changed_branches"]):
            self.assertEqual(CHONG[a], b)
        self.assertEqual(hx["moving_positions"], [2, 3, 5, 6])
        self.assertEqual([x["position"] for x in d["fu_yin"]["line"]], [])
        self.assertIs(d["fu_yin"]["matched"], False)
        sec = " ".join(pro["sections"][4]["items"])
        self.assertIn("爻反吟：二爻官鬼乙巳火动化子孙辛亥水", sec)
        self.assertIn("卦反吟：本卦「风地观」六位地支（未、巳、卯、未、巳、卯）与变卦「地风升」（丑、亥、酉、丑、亥、酉）逐位六冲", sec)
        self.assertIn("反吟（卦反吟兼爻反吟）", " ".join(pro["highlights"]))
        # 同盘动变：四位均回头克；三、上爻化出酉金在申酉空，化空
        chg = {c["position"]: c for c in d["changes"]}
        self.assertEqual([c["position"] for c in d["changes"]], [2, 3, 5, 6])
        for p in (2, 3, 5, 6):
            self.assertEqual(chg[p]["relation"], "huitouKe")
            self.assertIn("回头克", chg[p]["flags"])
            self.assertIs(chg[p]["is_return_control"], True)
        self.assertIn("化空", chg[3]["flags"])
        self.assertIn("化空", chg[6]["flags"])
        self.assertNotIn("化空", chg[2]["flags"])
        self.assertNotIn("化空", chg[5]["flags"])
        self.assertEqual([x["position"] for x in d["voids"]["changed"]], [3, 6])
        self.assertEqual([x["zhi"] for x in d["voids"]["changed"]], ["酉", "酉"])

    def test_line_and_hexagram_fu_yin_fu_to_tai(self):
        # 地雷复 [7,6,6,8,8,8] → 地天泰；二爻寅→寅、三爻辰→辰，且六位全同（卦伏吟）
        res = self.ask([7, 6, 6, 8, 8, 8], T(2026, 12, 27), question="面试")
        pro = self.pro(res)
        d = pro["dynamics"]
        self.assertEqual(res["board"]["chart"]["primary"]["name"], "地雷复")
        self.assertEqual(res["board"]["chart"]["changed"]["name"], "地天泰")
        fu = d["fu_yin"]
        self.assertIs(fu["matched"], True)
        self.assertEqual([x["position"] for x in fu["line"]], [2, 3])
        self.assertEqual([x["from"]["zhi"] for x in fu["line"]], ["寅", "辰"])
        self.assertEqual([x["to"]["zhi"] for x in fu["line"]], ["寅", "辰"])
        for item in fu["line"]:
            self.assertEqual(item["from"]["zhi"], item["to"]["zhi"])
            self.assertIn("同支", item["basis"])
        hx = fu["hexagram"]
        self.assertIs(hx["matched"], True)
        self.assertEqual(hx["primary_branches"], ["子", "寅", "辰", "丑", "亥", "酉"])
        self.assertEqual(hx["changed_branches"], hx["primary_branches"])
        self.assertEqual(hx["moving_positions"], [2, 3])
        fan = d["fan_yin"]
        self.assertIs(fan["matched"], False)
        self.assertEqual(fan["line"], [])
        self.assertIs(fan["hexagram"]["matched"], False)
        sec = " ".join(pro["sections"][4]["items"])
        self.assertIn("爻伏吟：二爻官鬼庚寅木动化官鬼甲寅木", sec)
        self.assertIn("卦伏吟：本卦「地雷复」六位地支（子、寅、辰、丑、亥、酉）与变卦「地天泰」（子、寅、辰、丑、亥、酉）逐位相同", sec)
        self.assertIn("伏吟（卦伏吟兼爻伏吟）", " ".join(pro["highlights"]))
        self.assertNotIn("反吟（", " ".join(pro["highlights"]))
        # 动变：二、三爻化比和（同支）
        chg = d["changes"]
        self.assertEqual([c["position"] for c in chg], [2, 3])
        for c in chg:
            self.assertEqual(c["relation"], "biHe")
            self.assertEqual(c["flags"], ["化比和"])
        self.assertFalse(chg[0]["is_advance"] or chg[0]["is_retreat"] or chg[0]["is_hua_kong"])

    def test_static_hexagram_has_no_fan_fu_or_changed(self):
        pro = self.pro(self.ask([7, 7, 7, 7, 7, 7], T(2026, 12, 27), question="面试"))
        d = pro["dynamics"]
        for key in ("fan_yin", "fu_yin"):
            obj = d[key]
            self.assertIs(obj["matched"], False)
            self.assertEqual(obj["line"], [])
            self.assertIs(obj["hexagram"]["matched"], False)
            self.assertIsNone(obj["hexagram"]["changed_name"])
            self.assertEqual(obj["hexagram"]["moving_positions"], [])
            self.assertIn("本卦无动爻，不变卦", obj["hexagram"]["basis"])
        sec = " ".join(pro["sections"][4]["items"])
        self.assertIn("本盘未见爻反吟，也未见卦反吟", sec)
        self.assertIn("本盘未见爻伏吟，也未见卦伏吟", sec)
        self.assertNotIn("反吟/伏吟", " ".join(pro["highlights"]))


@unittest.skipUnless(RUNNABLE, "本机无可用 Node 或 oracle_liuyao.js 缺失")
class TestSanhe(LiuyaoProfessionalTestBase):
    def groups(self, pro):
        return {g["name"]: g for g in pro["dynamics"]["sanhe"]["groups"]}

    def test_qian_static_full_and_none_groups(self):
        pro = self.pro(self.ask([7, 7, 7, 7, 7, 7], T(2026, 12, 27), question="薪资"))
        sh = pro["dynamics"]["sanhe"]
        self.assertEqual(sh["full"], ["水", "火"])
        self.assertEqual(sh["half"], [])
        self.assertEqual(sh["incomplete"], [])
        self.assertEqual(sh["none"], ["木", "金"])
        g = self.groups(pro)
        self.assertEqual(g["水局"]["branches"], ["申", "子", "辰"])
        self.assertEqual(g["水局"]["present_branches"], ["申", "子", "辰"])
        self.assertEqual(g["水局"]["missing_branches"], [])
        self.assertEqual(g["水局"]["status"], "full")
        self.assertIs(g["水局"]["complete"], True)
        self.assertIs(g["水局"]["half"], False)
        self.assertIs(g["水局"]["broken"], False)
        self.assertEqual([x["zhi"] for x in g["水局"]["present"]], ["子", "辰", "申"])  # 按爻位自下而上
        self.assertEqual(g["火局"]["present_branches"], ["寅", "午", "戌"])
        self.assertEqual(g["火局"]["status"], "full")
        self.assertEqual(g["木局"]["status"], "none")
        self.assertEqual(g["木局"]["status_label"], "三支皆缺，未成局（按破局提示；缺亥、卯、未）")
        self.assertIs(g["木局"]["broken"], True)
        self.assertIs(g["木局"]["complete"], False)
        self.assertEqual(g["木局"]["present"], [])
        self.assertEqual(g["金局"]["status"], "none")
        self.assertIn("三合成局：成局：水局、火局；三支皆缺：木局、金局。", " ".join(pro["highlights"]))
        self.assertIn("只按真实存在的支核算", sh["rule"])
        self.assertIn("三支齐全为三合成局", sh["rule"])
        self.assertIn("两支且含中神为半合", sh["rule"])
        self.assertIn("不把变卦静位复制支计入", sh["rule"])
        sec = " ".join(pro["sections"][5]["items"])
        self.assertIn("水局（申子辰，中神子）：三合成局（三支齐全）", sec)
        self.assertIn("木局（亥卯未，中神卯）：三支皆缺，未成局（按破局提示；缺亥、卯、未）", sec)

    def test_tai_half_groups_and_incomplete_groups(self):
        pro = self.pro(self.tai_salary("薪资"))
        sh = pro["dynamics"]["sanhe"]
        self.assertEqual(sh["full"], [])
        self.assertEqual(sh["half"], ["水", "金"])
        self.assertEqual(sh["incomplete"], ["木", "火"])
        self.assertEqual(sh["none"], [])
        g = self.groups(pro)
        self.assertEqual(g["水局"]["status"], "half")
        self.assertEqual(g["水局"]["status_label"], "半合（两支且含中神子，未成全局）")
        self.assertEqual(g["水局"]["present_branches"], ["子", "辰"])
        self.assertEqual(g["水局"]["missing_branches"], ["申"])
        self.assertIs(g["水局"]["half"], True)
        self.assertIs(g["水局"]["complete"], False)
        self.assertIs(g["水局"]["broken"], False)
        # 水局现支来自本卦初爻子、三爻辰；不能把变卦静位复制支或伏神（无）算入
        self.assertEqual([(x["source"], x["position"]) for x in g["水局"]["present"]],
                         [("primary", 1), ("primary", 3)])
        self.assertEqual(g["金局"]["status"], "half")
        self.assertEqual(g["金局"]["present_branches"], ["酉", "丑"])
        self.assertEqual(g["金局"]["missing_branches"], ["巳"])
        self.assertEqual(g["金局"]["status_label"], "半合（两支且含中神酉，未成全局）")
        self.assertIs(g["金局"]["half"], True)
        # 木局只有亥（本卦五爻）；火局只有寅（本卦二爻与变卦上爻化出，同一支只计一次）；均缺两支 -> 缺支未成局
        self.assertEqual(g["木局"]["status"], "incomplete")
        self.assertEqual(g["木局"]["present_branches"], ["亥"])
        self.assertEqual(g["木局"]["missing_branches"], ["卯", "未"])
        self.assertEqual([(x["source"], x["position"], x["zhi"]) for x in g["木局"]["present"]], [("primary", 5, "亥")])
        self.assertEqual(g["木局"]["status_label"], "缺卯、未，未成局（按破局提示）")
        self.assertIs(g["木局"]["broken"], True)
        self.assertEqual(g["火局"]["status"], "incomplete")
        self.assertEqual(g["火局"]["present_branches"], ["寅"])
        self.assertEqual(g["火局"]["missing_branches"], ["午", "戌"])
        self.assertIn("三合成局：半合：水局、金局；缺支未成局：木局、火局。", " ".join(pro["highlights"]))
        sec = " ".join(pro["sections"][5]["items"])
        self.assertIn("水局（申子辰，中神子）：半合（两支且含中神子，未成全局）", sec)
        self.assertIn("木局（亥卯未，中神卯）：缺卯、未，未成局（按破局提示）", sec)

    def test_day_or_month_missing_branch_is_only_hint_not_completion(self):
        # 地天泰 2026-02-15：庚申日/寅月；水局缺申，申见于日辰，但仍只是半合，不补为三合
        pro = self.pro(self.ask([9, 7, 7, 8, 8, 6], T(2026, 2, 15), question="薪资"))
        self.assertEqual(pro["dynamics"]["month_break"]["month_branch"], "寅")
        self.assertEqual(pro["dynamics"]["day_clash"]["day_branch"], "申")
        g = self.groups(pro)
        w = g["水局"]
        self.assertEqual(w["status"], "half")
        self.assertIs(w["complete"], False)
        self.assertEqual(w["missing_branches"], ["申"])
        self.assertEqual(w["missing_in_day_month"], [{"zhi": "申", "sources": ["日辰"]}])
        self.assertIn("缺失支申（日辰）见于月建/日辰", w["day_month_hint"])
        self.assertIn("本版不据此补支成局", w["day_month_hint"])
        self.assertEqual(pro["dynamics"]["sanhe"]["full"], [])
        self.assertEqual(pro["dynamics"]["sanhe"]["half"], ["水", "金"])
        self.assertIn("三合成局：半合：水局、金局；缺支未成局：木局、火局。", " ".join(pro["highlights"]))
        self.assertIn("半合：水局、金局", " ".join(pro["highlights"]))
        self.assertIn("缺失支申（日辰）见于月建/日辰，仅作条件提示；本版不据此补支成局", " ".join(pro["sections"][5]["items"]))

        # 乾为天 2026-03-10（癸未日/卯月）：木局三支皆缺，卯月建、未日辰都仅提示，不补局
        pro2 = self.pro(self.ask([7, 7, 7, 7, 7, 7], T(2026, 3, 10), question="薪资"))
        g2 = self.groups(pro2)
        wood = g2["木局"]
        self.assertEqual(wood["status"], "none")
        self.assertIs(wood["complete"], False)
        self.assertEqual(wood["missing_branches"], ["亥", "卯", "未"])
        self.assertEqual(
            wood["missing_in_day_month"],
            [{"zhi": "卯", "sources": ["月建"]}, {"zhi": "未", "sources": ["日辰"]}],
        )
        self.assertIn("缺失支卯（月建）、未（日辰）见于月建/日辰", wood["day_month_hint"])
        self.assertIn("三支皆缺，未成局", wood["status_label"])
        self.assertEqual(pro2["dynamics"]["sanhe"]["full"], ["水", "火"])
        self.assertEqual(pro2["dynamics"]["sanhe"]["none"], ["木", "金"])

    def test_changed_static_positions_are_not_counted_in_sanhe(self):
        # 坤为地 [6,8,8,6,8,8] → 震为雷，动爻仅初、四，化出子、午；
        # 变卦静位复制支含辰、申、寅、戌，若误算会得到水局/火局全；正确口径应仍是缺支未成局。
        res = self.ask([6, 8, 8, 6, 8, 8], T(2026, 12, 27), question="薪资")
        pro = self.pro(res)
        self.assertEqual(res["board"]["chart"]["primary"]["name"], "坤为地")
        self.assertEqual(res["board"]["chart"]["changed"]["name"], "震为雷")
        changed = res["board"]["chart"]["changed"]["lines"]
        self.assertEqual([l["position"] for l in changed if l["fromMoving"]], [1, 4])
        self.assertEqual([l["zhi"] for l in changed if not l["fromMoving"]], ["寅", "辰", "申", "戌"])
        sh = pro["dynamics"]["sanhe"]
        self.assertEqual(sh["full"], ["木", "金"])
        self.assertEqual(sh["half"], [])
        self.assertEqual(sh["incomplete"], ["水", "火"])
        self.assertEqual(sh["none"], [])
        g = self.groups(pro)
        for name, branch, missing in (
            ("水局", "子", ["申", "辰"]),
            ("火局", "午", ["寅", "戌"]),
        ):
            grp = g[name]
            self.assertEqual(grp["status"], "incomplete")
            self.assertIs(grp["complete"], False)
            self.assertEqual(grp["present_branches"], [branch])
            self.assertEqual(grp["missing_branches"], missing)
            self.assertEqual([(x["source"], x["position"]) for x in grp["present"]], [("changed", 1 if name == "水局" else 4)])
        # 本卦坤为地已有木局（亥卯未）与金局（巳丑酉）
        self.assertEqual(g["木局"]["present_branches"], ["亥", "卯", "未"])
        self.assertEqual(g["金局"]["present_branches"], ["巳", "酉", "丑"])
        self.assertEqual(set(g["金局"]["present_branches"]), {"巳", "酉", "丑"})
        self.assertIn("缺支未成局：水局、火局", " ".join(pro["highlights"]))
        self.assertIn("三合成局：成局：木局、金局；缺支未成局：水局、火局。", " ".join(pro["highlights"]))
        self.assertNotIn("三合成局：成局：水局", " ".join(pro["highlights"]))
        sec = " ".join(pro["sections"][5]["items"])
        self.assertIn("水局（申子辰，中神子）：缺申、辰，未成局（按破局提示）", sec)
        self.assertIn("火局（寅午戌，中神午）：缺寅、戌，未成局（按破局提示）", sec)


@unittest.skipUnless(RUNNABLE, "本机无可用 Node 或 oracle_liuyao.js 缺失")
class TestVoidBreakClashAndChanges(LiuyaoProfessionalTestBase):
    def test_xunkong_month_break_day_clash_on_qian(self):
        pro = self.pro(self.ask([7, 7, 7, 7, 7, 7], T(2026, 2, 15), question="薪资"))
        d = pro["dynamics"]
        v = d["voids"]
        self.assertEqual(v["xun_kong"], ["子", "丑"])
        self.assertEqual(v["xun_name"], "甲寅旬")
        self.assertEqual([x["source"] for x in v["primary"]], ["primary"])
        self.assertEqual([x["position"] for x in v["primary"]], [1])
        self.assertEqual([x["zhi"] for x in v["primary"]], ["子"])
        self.assertEqual([x["liuqin"] for x in v["primary"]], ["子孙"])
        self.assertEqual(v["primary"][0]["ganzhi"], "甲子")
        self.assertIs(v["primary"][0]["is_void"], True)
        self.assertIn("支子落入旬空（甲寅旬空子、丑）", v["primary"][0]["basis"])
        self.assertEqual(v["changed"], [])
        self.assertEqual(v["hidden"], [])
        self.assertIs(v["has_any"], True)

        mb = d["month_break"]
        self.assertEqual(mb["month_branch"], "寅")
        self.assertEqual([x["position"] for x in mb["primary"]], [5])
        self.assertEqual([x["zhi"] for x in mb["primary"]], ["申"])
        self.assertEqual([x["liuqin"] for x in mb["primary"]], ["兄弟"])
        self.assertEqual(mb["primary"][0]["ganzhi"], "壬申")
        self.assertIs(mb["primary"][0]["is_month_break"], True)
        self.assertIn("支申被月建寅所冲（月破）", mb["primary"][0]["basis"])
        self.assertEqual(mb["changed"], [])

        dc = d["day_clash"]
        self.assertEqual(dc["day_branch"], "申")
        self.assertEqual([x["position"] for x in dc["primary"]], [2])
        self.assertEqual([x["zhi"] for x in dc["primary"]], ["寅"])
        self.assertEqual([x["liuqin"] for x in dc["primary"]], ["妻财"])
        self.assertEqual(dc["primary"][0]["ganzhi"], "甲寅")
        self.assertIs(dc["primary"][0]["is_day_clash"], True)
        self.assertIn("支寅被日辰申所冲（日冲，不等同暗动）", dc["primary"][0]["basis"])
        self.assertEqual(dc["changed"], [])

        sec = " ".join(pro["sections"][6]["items"])
        self.assertIn("旬空：本卦旬空：本卦初爻子孙甲子水（静爻）；变卦动爻化出旬空（化空）：无；伏神旬空：无", sec)
        self.assertIn("月破（月建寅所冲）：本卦：本卦五爻兄弟壬申金（静爻）；变卦动爻化出：无", sec)
        # 二爻既是日冲也是暗动，日冲清单保留其暗动标注；另见暗动专节
        self.assertIn("日冲（日辰申所冲，含动爻与静爻；暗动另见专节）：本卦：本卦二爻妻财甲寅木（暗动（旺相静爻逢日冲））；变卦动爻化出：无", sec)
        self.assertIn("动变关系：本卦无动爻（六爻皆静）", sec)
        self.assertIn("旬空：本卦旬空初爻", " ".join(pro["highlights"]))
        self.assertIn("月破：五爻兄弟申（被月建所冲）", " ".join(pro["highlights"]))
        self.assertIn("日冲：二爻妻财寅", " ".join(pro["highlights"]))
        self.assertIn("不直接等同于吉凶或暗动", sec)
        self.assertIn("旬空只表示空亡状态", sec)

    def test_tai_void_on_top_and_no_month_break_or_day_clash(self):
        pro = self.pro(self.tai_salary("薪资"))
        d = pro["dynamics"]
        self.assertEqual(d["voids"]["xun_kong"], ["申", "酉"])
        self.assertEqual(d["voids"]["xun_name"], "甲戌旬")
        self.assertEqual([x["position"] for x in d["voids"]["primary"]], [6])
        self.assertEqual([x["zhi"] for x in d["voids"]["primary"]], ["酉"])
        self.assertEqual([x["liuqin"] for x in d["voids"]["primary"]], ["子孙"])
        self.assertIs(d["voids"]["primary"][0]["is_moving"], True)
        self.assertIn("甲戌旬空申、酉", d["voids"]["primary"][0]["basis"])
        self.assertEqual(d["voids"]["changed"], [])
        self.assertEqual(d["voids"]["hidden"], [])
        self.assertEqual(d["month_break"]["primary"], [])
        self.assertEqual(d["month_break"]["changed"], [])
        self.assertEqual(d["day_clash"]["primary"], [])
        self.assertEqual(d["day_clash"]["changed"], [])
        self.assertIn("本盘未见月破之爻", " ".join(pro["sections"][6]["items"]))
        self.assertIn("本盘未见日冲之爻", " ".join(pro["sections"][6]["items"]))
        self.assertNotIn("月破：", " ".join(pro["highlights"]))
        self.assertNotIn("日冲：", " ".join(pro["highlights"]))
        self.assertIn("旬空：本卦旬空上爻", " ".join(pro["highlights"]))

    def test_changes_return_control_hao_kong_and_month_break(self):
        # 地天泰 初爻子→丑回头克，上爻酉→寅化耗
        pro = self.pro(self.tai_salary("薪资"))
        chg = pro["dynamics"]["changes"]
        self.assertEqual([c["position"] for c in chg], [1, 6])
        c1, c6 = chg
        self.assertEqual(c1["position_name"], "初爻")
        self.assertEqual(c1["from"]["ganzhi"], "甲子")
        self.assertEqual(c1["from"]["liuqin"], "妻财")
        self.assertEqual(c1["to"]["ganzhi"], "辛丑")
        self.assertEqual(c1["to"]["liuqin"], "兄弟")
        self.assertEqual(c1["relation"], "huitouKe")
        self.assertEqual(c1["relation_label"], "回头克")
        self.assertEqual(c1["flags"], ["回头克"])
        self.assertIs(c1["is_return_control"], True)
        self.assertIs(c1["is_return_generate"], False)
        self.assertIs(c1["is_hua_kong"], False)
        self.assertIs(c1["is_hua_month_break"], False)
        self.assertIn("初爻妻财甲子水动化兄弟辛丑土，化变关系「回头克」", c1["basis"])
        self.assertEqual(c6["from"]["zhi"], "酉")
        self.assertEqual(c6["to"]["zhi"], "寅")
        self.assertEqual(c6["relation"], "huaHao")
        self.assertEqual(c6["relation_label"], "化耗")
        self.assertEqual(c6["flags"], ["化耗"])
        self.assertIs(c6["is_return_generate"], False)
        self.assertIs(c6["is_return_control"], False)
        self.assertIs(c6["is_advance"], False)
        self.assertIs(c6["is_retreat"], False)
        self.assertIs(c6["is_hua_kong"], False)
        self.assertEqual(c6["to"]["liuqin"], "官鬼")
        sec = " ".join(pro["sections"][6]["items"])
        self.assertIn("动变关系：初爻妻财甲子水动化兄弟辛丑土，化变关系「回头克」", sec)
        self.assertIn("本版标注：回头克", sec)
        self.assertIn("本版标注：化耗", sec)

        # 地雷复 [7,8,8,6,8,8] → 震为雷：四爻丑→午回头生，且午被月建子冲为化月破
        pro2 = self.pro(self.ask([7, 8, 8, 6, 8, 8], T(2026, 12, 27), question="薪资"))
        d2 = pro2["dynamics"]
        c = d2["changes"][0]
        self.assertEqual(c["position"], 4)
        self.assertEqual(c["from"]["zhi"], "丑")
        self.assertEqual(c["to"]["zhi"], "午")
        self.assertEqual(c["relation"], "huitouSheng")
        self.assertEqual(c["relation_label"], "回头生")
        self.assertEqual(c["flags"], ["回头生", "化月破"])
        self.assertIs(c["is_return_generate"], True)
        self.assertIs(c["is_return_control"], False)
        self.assertIs(c["is_hua_kong"], False)
        self.assertIs(c["is_hua_month_break"], True)
        self.assertIs(c["to"]["is_month_break"], True)
        self.assertEqual([x["position"] for x in d2["month_break"]["changed"]], [4])
        self.assertEqual([x["zhi"] for x in d2["month_break"]["changed"]], ["午"])
        self.assertEqual(d2["month_break"]["primary"], [])
        self.assertIn("变出支逢月破", c["basis"])

    def test_changes_advance_retreat_and_hua_kong(self):
        # 化进神：地雷复 [7,6,8,8,8,8] 二爻寅→卯
        pro = self.pro(self.ask([7, 6, 8, 8, 8, 8], T(2026, 12, 27), question="薪资"))
        c = pro["dynamics"]["changes"][0]
        self.assertEqual(c["position"], 2)
        self.assertEqual(c["from"]["zhi"], "寅")
        self.assertEqual(c["to"]["zhi"], "卯")
        self.assertEqual(c["relation"], "huaJin")
        self.assertEqual(c["relation_label"], "化进神")
        self.assertEqual(c["flags"], ["化进神"])
        self.assertIs(c["is_advance"], True)
        self.assertIs(c["is_retreat"], False)
        self.assertIs(c["is_hua_kong"], False)

        # 化退神 + 化空：泽雷随 [7,8,8,7,9,8] 五爻酉→申，申在甲戌旬空（申酉）
        pro = self.pro(self.ask([7, 8, 8, 7, 9, 8], T(2026, 12, 27), question="薪资"))
        d = pro["dynamics"]
        c = d["changes"][0]
        self.assertEqual(c["position"], 5)
        self.assertEqual(c["from"]["zhi"], "酉")
        self.assertEqual(c["to"]["zhi"], "申")
        self.assertEqual(c["relation"], "huaTui")
        self.assertEqual(c["relation_label"], "化退神")
        self.assertEqual(c["flags"], ["化退神", "化空"])
        self.assertIs(c["is_retreat"], True)
        self.assertIs(c["is_advance"], False)
        self.assertIs(c["is_hua_kong"], True)
        self.assertIs(c["to"]["is_void"], True)
        self.assertEqual([x["position"] for x in d["voids"]["changed"]], [5])
        self.assertEqual([x["zhi"] for x in d["voids"]["changed"]], ["申"])
        self.assertIn("变出支申落入旬空（化空）", c["basis"])

        # 化泄 + 化空：山雷颐 [7,8,8,6,8,7] 四爻戌→酉，酉在甲戌旬空
        pro = self.pro(self.ask([7, 8, 8, 6, 8, 7], T(2026, 12, 27), question="薪资"))
        d = pro["dynamics"]
        c = d["changes"][0]
        self.assertEqual(c["position"], 4)
        self.assertEqual(c["from"]["zhi"], "戌")
        self.assertEqual(c["to"]["zhi"], "酉")
        self.assertEqual(c["relation"], "huaXie")
        self.assertEqual(c["relation_label"], "化泄")
        self.assertEqual(c["flags"], ["化泄", "化空"])
        self.assertIs(c["is_hua_kong"], True)
        self.assertEqual([x["position"] for x in d["voids"]["changed"]], [4])
        self.assertEqual([x["zhi"] for x in d["voids"]["changed"]], ["酉"])
        self.assertIn("四爻妻财丙戌土动化官鬼己酉金，化变关系「化泄」", c["basis"])
        self.assertIn("变出支酉落入旬空（化空）", c["basis"])
        self.assertIs(c["to"]["is_void"], True)
        # 化空不改变回头生/克/进退标志
        for flag in ("is_return_generate", "is_return_control", "is_advance", "is_retreat"):
            self.assertIs(c[flag], False)


@unittest.skipUnless(RUNNABLE, "本机无可用 Node 或 oracle_liuyao.js 缺失")
class TestHexagramHintAndTextBoundary(LiuyaoProfessionalTestBase):
    def test_tai_to_gu_hexagram_hint(self):
        pro = self.pro(self.tai_salary("这个岗位面试能录取吗"))
        h = pro["hexagramHint"]
        p = h["primary"]
        self.assertEqual(p["name"], "地天泰")
        self.assertEqual(p["upper"], {"name": "坤", "nature": "地", "element": "土", "image": "承载、包容、稳守"})
        self.assertEqual(p["lower"], {"name": "乾", "nature": "天", "element": "金", "image": "刚健、主动、开创"})
        self.assertEqual(p["palace"], "坤")
        self.assertEqual(p["palace_element"], "土")
        self.assertEqual(p["stage"], "三世")
        self.assertEqual(p["shi"], 3)
        self.assertEqual(p["ying"], 6)
        self.assertEqual(p["shi_position_name"], "三爻")
        self.assertEqual(p["ying_position_name"], "上爻")
        self.assertIs(p["is_liu_he"], True)
        self.assertIs(p["is_liu_chong"], False)
        self.assertEqual(p["moving_positions"], [1, 6])
        c = h["changed"]
        self.assertEqual(c["name"], "山风蛊")
        self.assertEqual(c["upper"], {"name": "艮", "nature": "山", "element": "土", "image": "停止、边界、积累"})
        self.assertEqual(c["lower"], {"name": "巽", "nature": "风", "element": "木", "image": "渗透、渐进、传达"})
        self.assertEqual(c["palace"], "巽")
        self.assertEqual(c["palace_element"], "木")
        self.assertEqual(c["stage"], "归魂")
        self.assertEqual(h["static_note"], "")
        self.assertIs(h["text_included"], False)
        self.assertEqual(
            [m["position"] for m in h["moving_lines"]], [1, 6]
        )
        self.assertEqual([m["position_name"] for m in h["moving_lines"]], ["初爻", "上爻"])
        self.assertEqual([m["yin_yang"] for m in h["moving_lines"]], ["阳", "阴"])
        self.assertEqual([m["liuqin"] for m in h["moving_lines"]], ["妻财", "子孙"])
        self.assertEqual([m["zhi"] for m in h["moving_lines"]], ["子", "酉"])
        self.assertIn("初爻动：", h["moving_lines"][0]["hint"])
        self.assertIn("上爻动：", h["moving_lines"][1]["hint"])
        self.assertIn("不收录《周易》卦辞、爻辞原文", h["text_note"])
        self.assertIn("未取得可逐字核实的可靠文本来源", h["text_note"])
        self.assertIn("不做猜补", h["text_note"])

        sec = " ".join(pro["sections"][7]["items"])
        self.assertIn("本卦「地天泰」：上卦坤（地，象意承载、包容、稳守），下卦乾（天，象意刚健、主动、开创）", sec)
        self.assertIn("属坤宫土，三世卦，世在三爻、应在上爻", sec)
        self.assertIn("本卦「地天泰」", sec)
        self.assertIn("变卦「山风蛊」", sec)
        self.assertIn("动爻位置提示：初爻（妻财子）", sec)
        self.assertIn("上爻（子孙酉）", sec)
        self.assertIn("卦辞/爻辞：本版不收录", sec)
        self.assertIn("不是卦辞、爻辞或逐爻断语", sec)
        self.assertEqual(pro["sections"][7]["title"], "卦象提示（不含卦爻辞原文）")

    def test_static_qian_hexagram_hint(self):
        pro = self.pro(self.ask([7, 7, 7, 7, 7, 7], T(2026, 12, 27), question="薪资"))
        h = pro["hexagramHint"]
        p = h["primary"]
        self.assertEqual(p["name"], "乾为天")
        self.assertEqual(p["upper"]["name"], "乾")
        self.assertEqual(p["lower"]["name"], "乾")
        self.assertEqual(p["palace"], "乾")
        self.assertEqual(p["palace_element"], "金")
        self.assertEqual(p["stage"], "本宫")
        self.assertEqual(p["shi_position_name"], "上爻")
        self.assertEqual(p["ying_position_name"], "三爻")
        self.assertIs(p["is_liu_chong"], True)
        self.assertIs(p["is_liu_he"], False)
        self.assertEqual(p["moving_positions"], [])
        self.assertIsNone(h["changed"])
        self.assertEqual(h["moving_lines"], [])
        self.assertIn("本卦六爻皆静", h["static_note"])
        sec = " ".join(pro["sections"][7]["items"])
        self.assertIn("本卦「乾为天」", sec)
        self.assertIn("属乾宫金，本宫卦", sec)
        self.assertIn("为六冲卦", sec)
        self.assertIn("变卦：本卦六爻皆静，无变卦", sec)
        self.assertIn("动爻位置提示：本卦六爻皆静，无动爻位置可提示", sec)

    def test_no_classic_hexagram_or_line_text_is_fabricated(self):
        classic_phrases = [
            "元亨利贞", "潜龙勿用", "见龙在田", "飞龙在天", "亢龙有悔",
            "天行健", "地势坤", "厚德载物", "小往大来", "上下交而其志同",
            "蛊：元亨", "利涉大川", "先甲三日", "后甲三日", "泰：小往大来",
        ]
        for lines, at, q in (
            ([9, 7, 7, 8, 8, 6], T(2026, 12, 27), "面试"),
            ([7, 7, 7, 7, 7, 7], T(2026, 12, 27), "薪资"),
            ([8, 6, 6, 8, 9, 9], T(2026, 12, 27), "面试"),
        ):
            pro = self.pro(self.ask(lines, at, question=q))
            dumped = json.dumps(pro, ensure_ascii=False)
            for phrase in classic_phrases:
                self.assertNotIn(phrase, dumped, msg=f"疑似伪造卦爻辞短语: {phrase}")
            self.assertIs(pro["hexagramHint"]["text_included"], False)
            self.assertIn("不收录", pro["hexagramHint"]["text_note"])
            # 所有卦象区块条目都须声明不是卦爻辞原文
            self.assertIn("不是卦辞、爻辞或逐爻断语", " ".join(pro["sections"][7]["items"]))


if __name__ == "__main__":
    unittest.main()
