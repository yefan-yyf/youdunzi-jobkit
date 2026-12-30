#!/usr/bin/env python3
"""六爻专业层新增能力：应期候选（地支触发条件，仅候选）测试。

全部使用合成卦例经 Node CLI（`node oracle_liuyao.js liuyao`，stdin UTF-8 JSON）调用，
并直接 require `liuyao_professional.js` 对导出函数做单元测试；
不读写真实 data/profile，不联网、不启 server、不调用 AI、不使用当前时间。

覆盖：
  * 新增 section `timing-candidates`（位于 `limits` 之前，limits 仍最后）、新字段 `timing`、highlights/notes/meta 增量。
  * 用神旬空 → void_fill / void_clash；用神月破 → month_break_value / harmony / exit；
    本卦用神明动 → moving_value / moving_harmony；用神伏神旬空/伏藏 → hidden_void_fill / hidden_void_clash / hidden_release。
  * 只对用神：其他六亲的旬空/月破不进入 applies_to；applies_to 的 liuqin 恒等于用神六亲。
  * 去重键 (mechanism, trigger_zhi) 唯一；机制顺序、十二支固定顺序；触发支均在十二支内。
  * 暗动不列入候选；变卦化出爻不单独按动爻计；用神静而不空不破与泛问/未命中回退必为空候选并给原因。
  * 文案不含年份/公历日期、不含阿拉伯数字日期；用词为候选、不保证应验；同输入两次输出一致。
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
MODULE = ROOT / "liuyao_professional.js"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
try:
    from tests.test_oracle_liuyao_engine import BANNED_SCORE_KEYS, NODE
except ImportError:  # pragma: no cover - 兼容从 tests/ 目录直接运行
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_oracle_liuyao_engine import BANNED_SCORE_KEYS, NODE  # type: ignore

RUNNABLE = bool(NODE) and ENGINE.is_file() and MODULE.is_file()

CHONG = {
    "子": "午", "午": "子", "丑": "未", "未": "丑", "寅": "申", "申": "寅",
    "卯": "酉", "酉": "卯", "辰": "戌", "戌": "辰", "巳": "亥", "亥": "巳",
}
LIU_HE = {
    "子": "丑", "丑": "子", "寅": "亥", "亥": "寅", "卯": "戌", "戌": "卯",
    "辰": "酉", "酉": "辰", "巳": "申", "申": "巳", "午": "未", "未": "午",
}
BRANCHES = ["子", "丑", "寅", "卯", "辰", "巳", "午", "未", "申", "酉", "戌", "亥"]
MECHANISM_ORDER = [
    "void_fill", "void_clash",
    "month_break_value", "month_break_harmony", "month_break_exit",
    "moving_value", "moving_harmony",
    "hidden_void_fill", "hidden_void_clash", "hidden_release",
]
YEAR_RE = re.compile(r"(?:19|20)\d{2}")
DATE_RE = re.compile(r"\d{1,2}月\d{1,2}日")
ANY_DIGIT_RE = re.compile(r"[0-9０-９]")
SUFFIX = "非命结论〕"
TIMING_KEYS = {
    "rule", "is_candidate_only", "not_a_date_prediction",
    "no_candidates_reason", "candidates", "notes",
}
CANDIDATE_KEYS = {"mechanism", "mechanism_label", "trigger_zhi", "applies_to", "condition", "basis"}
APPLIES_KEYS = {"source", "position_name", "liuqin", "zhi"}
OLD_PRO_KEYS = {
    "version", "title", "school", "sections", "highlights", "notes", "disclaimer",
    "useSpirit", "spiritRelations", "candidates", "dynamics", "hexagramHint",
}
SECTION_IDS = [
    "use-spirit", "spirit-relations", "use-spirit-candidates", "dark-move",
    "fan-fu-yin", "sanhe", "voids-and-changes", "hexagram-image",
    "timing-candidates", "limits",
]


def T(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> dict:
    return {"year": year, "month": month, "day": day, "hour": hour, "minute": minute}


_ENGINE_CACHE: dict = {}


def run_engine(lines, at, question="薪资", seed="pro-test"):
    payload = {
        "mode": "manual",
        "lines": list(lines),
        "time": at,
        "question": question,
        "seed": seed,
    }
    key = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    if key not in _ENGINE_CACHE:
        proc = subprocess.run(
            [NODE, str(ENGINE), "liuyao"],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            cwd=str(ROOT),
            timeout=30,
        )
        if proc.returncode != 0:
            raise AssertionError(f"node 退出码非 0: stderr={proc.stderr[:500]!r}")
        out_lines = proc.stdout.strip().splitlines()
        if not out_lines:
            raise AssertionError("stdout 为空")
        res = json.loads(out_lines[-1])
        if res.get("ok") is not True:
            raise AssertionError(f"引擎返回失败: {res}")
        if "professional" not in res["board"]:
            raise AssertionError("board.professional 缺失")
        _ENGINE_CACHE[key] = res
    return copy.deepcopy(_ENGINE_CACHE[key])


def node_eval(code: str):
    proc = subprocess.run(
        [NODE, "-e", code],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=30,
    )
    if proc.returncode != 0:
        raise AssertionError(f"node -e 退出码非 0: stderr={proc.stderr[:800]!r}")
    lines = proc.stdout.strip().splitlines()
    if not lines:
        raise AssertionError("node -e stdout 为空")
    return json.loads(lines[-1])


# 合成卦例（均经实际运行确认命中指定机制）：
#  void_fixture:    2026-12-27 乙亥日/子月（旬空申酉），用神妻财，本卦五爻妻财申旬空；另有兄弟午月破（非用神）
#  tai_fixture:     2026-12-27，地天泰→山风蛊，用神妻财初爻子为本卦明动；另有子孙酉旬空（非用神）
#  month_break:     2026-12-27，用神妻财三爻午月破（月建子）；另有父母申旬空（非用神）
#  hidden_void:     2026-12-27，用神妻财不现，伏神四爻妻财酉旬空，伏于四爻子孙未之下；另有兄弟午月破（非用神）
#  hidden_release:  2026-12-27，用神妻财不现，伏神二爻妻财寅不空，伏于二爻子孙亥之下
#  static_clean:    2026-12-27，用神妻财二爻寅静而不空不破；另有兄弟申旬空、官鬼午月破（非用神）
#  changed_only:    2026-12-27，本卦妻财上爻子静，变卦化出五爻妻财亥 is_moving 恒真但非本卦明动
#  dark_move:       2026-02-15 寅月，用神妻财二爻寅暗动（is_dark_move true、is_moving false）
VOID_FIXTURE = ([7, 8, 7, 7, 7, 7], T(2026, 12, 27), "薪资")
TAI_FIXTURE = ([9, 7, 7, 8, 8, 6], T(2026, 12, 27), "薪资")
MONTH_BREAK_FIXTURE = ([8, 7, 8, 8, 7, 8], T(2026, 12, 27), "薪资")
HIDDEN_VOID_FIXTURE = ([8, 7, 8, 8, 7, 7], T(2026, 12, 27), "薪资")
HIDDEN_RELEASE_FIXTURE = ([8, 7, 7, 7, 7, 7], T(2026, 12, 27), "薪资")
STATIC_CLEAN_FIXTURE = ([7, 7, 7, 7, 7, 7], T(2026, 12, 27), "薪资")
CHANGED_ONLY_FIXTURE = ([8, 8, 8, 8, 9, 8], T(2026, 12, 27), "薪资")
DARK_MOVE_FIXTURE = ([7, 7, 7, 7, 7, 7], T(2026, 2, 15), "薪资")
ALL_FIXTURES = [
    ("void", VOID_FIXTURE),
    ("tai", TAI_FIXTURE),
    ("month_break", MONTH_BREAK_FIXTURE),
    ("hidden_void", HIDDEN_VOID_FIXTURE),
    ("hidden_release", HIDDEN_RELEASE_FIXTURE),
    ("static_clean", STATIC_CLEAN_FIXTURE),
    ("changed_only", CHANGED_ONLY_FIXTURE),
    ("dark_move", DARK_MOVE_FIXTURE),
]


@unittest.skipUnless(RUNNABLE, "需要 JOBKIT_NODE / NODE 与 oracle_liuyao.js、liuyao_professional.js")
class TestTimingCandidatesEngine(unittest.TestCase):
    maxDiff = None

    def pro(self, res):
        return res["board"]["professional"]

    def cand(self, res, mechanism, trigger_zhi):
        matches = [
            c for c in self.pro(res)["timing"]["candidates"]
            if c["mechanism"] == mechanism and c["trigger_zhi"] == trigger_zhi
        ]
        self.assertEqual(len(matches), 1, msg=f"未唯一命中 {mechanism}/{trigger_zhi}: {matches}")
        return matches[0]

    def section(self, res):
        secs = [s for s in self.pro(res)["sections"] if s["id"] == "timing-candidates"]
        self.assertEqual(len(secs), 1)
        return secs[0]

    def test_schema_old_fields_present_new_section_limits_last(self):
        res = run_engine(*TAI_FIXTURE)
        pro = self.pro(res)
        # 旧字段全部保留；新增 timing
        self.assertTrue(OLD_PRO_KEYS.issubset(set(pro.keys())))
        self.assertIn("timing", pro)
        timing = pro["timing"]
        self.assertEqual(set(timing.keys()), TIMING_KEYS)
        self.assertIs(timing["is_candidate_only"], True)
        self.assertIs(timing["not_a_date_prediction"], True)
        self.assertIsNone(timing["no_candidates_reason"])
        self.assertIn("只列地支触发条件", timing["rule"])
        self.assertIn("不换算日期", timing["rule"])
        self.assertIn("不是日期预测", timing["rule"])
        self.assertIn("不保证应验", timing["rule"])
        self.assertIsInstance(timing["notes"], list)
        self.assertTrue(timing["notes"])
        self.assertTrue(any("不保证应验" in n for n in timing["notes"]))
        self.assertTrue(any("不换算公历日期" in n for n in timing["notes"]))
        self.assertTrue(any("暗动不列入" in n for n in timing["notes"]))
        self.assertTrue(any("变卦化出爻不单独按动爻计" in n for n in timing["notes"]))
        # sections：旧 id/顺序不变，新 section 在 limits 前，limits 仍最后
        ids = [s["id"] for s in pro["sections"]]
        self.assertEqual(ids, SECTION_IDS)
        self.assertEqual(ids[-1], "limits")
        self.assertEqual(ids[-2], "timing-candidates")
        sec = self.section(res)
        self.assertEqual(sec["id"], "timing-candidates")
        self.assertEqual(sec["title"], "应期候选（地支触发条件，仅候选）")
        self.assertEqual(sec["kind"], "interpretive")
        self.assertTrue(sec["items"])
        for item in sec["items"]:
            self.assertTrue(item.endswith(SUFFIX), msg=item)
        joined = "\n".join(sec["items"])
        self.assertIn("触发地支：", joined)
        self.assertIn("条件：", joined)
        self.assertIn("对应：", joined)
        self.assertIn("不是日期预测", joined)
        self.assertIn("不换算公历日期", joined)
        self.assertIn("不保证应验", joined)
        # highlights / notes 增量
        self.assertTrue(any(h.startswith("应期候选（仅触发条件，非日期）：") for h in pro["highlights"]))
        timing_hl = [h for h in pro["highlights"] if h.startswith("应期候选")][0]
        self.assertIn("子（动爻值支）", timing_hl)
        self.assertIn("丑（动爻逢合）", timing_hl)
        self.assertNotIn("概率", " ".join(pro["highlights"]))
        self.assertTrue(any(n.startswith("应期候选：") for n in pro["notes"]))
        self.assertIn("非命结论", pro["notes"][0])
        # meta.rule_summary 新增 timing_candidates
        meta_pro = res["meta"]["professional"]
        self.assertIn("timing_candidates", meta_pro["rule_summary"])
        rule = meta_pro["rule_summary"]["timing_candidates"]
        self.assertIn("不换算日期", rule)
        self.assertIn("不保证应验", rule)
        self.assertIn("暗动不列入", rule)
        # 旧 rule_summary key 未丢
        for key in ("use_spirit", "classic_text", "boundaries"):
            self.assertIn(key, meta_pro["rule_summary"])

    def test_void_use_spirit_gives_fill_and_clash_only_for_use_spirit(self):
        res = run_engine(*VOID_FIXTURE)
        pro = self.pro(res)
        self.assertEqual(pro["useSpirit"]["liuqin"], "妻财")
        use = [c for c in pro["candidates"] if c["liuqin"] == "妻财" and c["is_void"]]
        self.assertEqual(len(use), 1)
        self.assertEqual(use[0]["zhi"], "申")
        self.assertEqual(use[0]["source"], "primary")
        self.assertEqual(use[0]["position_name"], "五爻")
        # 非用神兄弟午月破确实存在于盘面，但不得出现在 candidates 中
        mb_primary = pro["dynamics"]["month_break"]["primary"]
        self.assertTrue(any(x["liuqin"] == "兄弟" and x["zhi"] == "午" for x in mb_primary))
        timing = pro["timing"]
        keys = [(c["mechanism"], c["trigger_zhi"]) for c in timing["candidates"]]
        self.assertEqual(keys, [("void_fill", "申"), ("void_clash", CHONG["申"])])
        fill = self.cand(res, "void_fill", "申")
        clash = self.cand(res, "void_clash", CHONG["申"])
        self.assertEqual(fill["trigger_zhi"], "申")
        self.assertEqual(clash["trigger_zhi"], "寅")
        self.assertEqual(fill["mechanism_label"], "旬空填实")
        self.assertEqual(clash["mechanism_label"], "冲空填实")
        for c in (fill, clash):
            self.assertEqual(set(c.keys()), CANDIDATE_KEYS)
            self.assertEqual(c["applies_to"], [
                {"source": "primary", "position_name": "五爻", "liuqin": "妻财", "zhi": "申"},
            ])
            self.assertIn("若应验", c["condition"])
            self.assertIn("仅候选条件，不是应验日期", c["condition"])
            self.assertIn("不换算日期", c["basis"])
            self.assertIn("规则：", c["basis"])
        self.assertEqual(set(fill["applies_to"][0].keys()), APPLIES_KEYS)
        # 只有用神六亲
        for c in timing["candidates"]:
            for a in c["applies_to"]:
                self.assertEqual(a["liuqin"], pro["useSpirit"]["liuqin"])
                self.assertNotEqual(a["liuqin"], "兄弟")
        # 用神不逢月破/不动，故无 month_break_* / moving_*
        mechs = {c["mechanism"] for c in timing["candidates"]}
        self.assertFalse(mechs & {"month_break_value", "month_break_harmony", "month_break_exit"})
        self.assertFalse(mechs & {"moving_value", "moving_harmony"})
        # 未命中月破用神时不会把兄弟午月破带进候选
        self.assertFalse(any(c["mechanism"].startswith("month_break") for c in timing["candidates"]))
        self.assertFalse(any(a["liuqin"] == "兄弟" for c in timing["candidates"] for a in c["applies_to"]))
        sec = self.section(res)
        self.assertTrue(any("触发地支：申；" in item for item in sec["items"]))
        self.assertTrue(any("对应：本卦五爻妻财（申）" in item for item in sec["items"]))

    def test_month_break_use_spirit_gives_three_candidates(self):
        res = run_engine(*MONTH_BREAK_FIXTURE)
        pro = self.pro(res)
        self.assertEqual(pro["useSpirit"]["liuqin"], "妻财")
        month_branch = pro["dynamics"]["month_break"]["month_branch"]
        self.assertEqual(month_branch, "子")
        use = [c for c in pro["candidates"] if c["liuqin"] == "妻财" and c["is_month_break"]]
        self.assertEqual(len(use), 1)
        self.assertEqual(use[0]["zhi"], "午")
        self.assertEqual(use[0]["source"], "primary")
        self.assertEqual(use[0]["position_name"], "三爻")
        # 非用神父母申旬空存在，但用神不逢旬空 → 不产生 void_*
        self.assertTrue(any(x["liuqin"] == "父母" and x["zhi"] == "申" for x in pro["dynamics"]["voids"]["primary"]))
        timing = pro["timing"]
        keys = [(c["mechanism"], c["trigger_zhi"]) for c in timing["candidates"]]
        self.assertEqual(keys, [
            ("month_break_value", "午"),
            ("month_break_harmony", LIU_HE["午"]),
            ("month_break_exit", CHONG[month_branch]),
        ])
        self.assertEqual(LIU_HE["午"], "未")
        self.assertEqual(CHONG[month_branch], "午")
        for mech in ("month_break_value", "month_break_harmony", "month_break_exit"):
            c = [x for x in timing["candidates"] if x["mechanism"] == mech][0]
            self.assertEqual(c["applies_to"], [
                {"source": "primary", "position_name": "三爻", "liuqin": "妻财", "zhi": "午"},
            ])
        self.assertEqual(self.cand(res, "month_break_value", "午")["mechanism_label"], "月破值月")
        self.assertEqual(self.cand(res, "month_break_harmony", "未")["mechanism_label"], "月破逢合")
        exit_c = self.cand(res, "month_break_exit", "午")
        self.assertEqual(exit_c["trigger_zhi"], CHONG[month_branch])
        self.assertIn("冲月建", exit_c["mechanism_label"])
        self.assertIn("出月", exit_c["mechanism_label"])
        # 非用神六亲不在 applies_to
        for c in timing["candidates"]:
            for a in c["applies_to"]:
                self.assertEqual(a["liuqin"], "妻财")
                self.assertEqual(a["zhi"], "午")
        mechs = {c["mechanism"] for c in timing["candidates"]}
        self.assertFalse(mechs & {"void_fill", "void_clash", "moving_value", "moving_harmony"})

    def test_primary_moving_use_spirit_gives_value_and_harmony_and_excludes_non_use(self):
        res = run_engine(*TAI_FIXTURE)
        pro = self.pro(res)
        self.assertEqual(pro["useSpirit"]["liuqin"], "妻财")
        moving_use = [c for c in pro["candidates"] if c["liuqin"] == "妻财" and c["is_moving"] and c["source"] == "primary"]
        self.assertEqual(len(moving_use), 1)
        self.assertEqual(moving_use[0]["position_name"], "初爻")
        self.assertEqual(moving_use[0]["zhi"], "子")
        # 非用神子孙酉旬空存在，但不得进入 applies_to
        self.assertTrue(any(x["liuqin"] == "子孙" and x["zhi"] == "酉" for x in pro["dynamics"]["voids"]["primary"]))
        timing = pro["timing"]
        keys = [(c["mechanism"], c["trigger_zhi"]) for c in timing["candidates"]]
        self.assertEqual(keys, [
            ("moving_value", "子"),
            ("moving_harmony", LIU_HE["子"]),
        ])
        self.assertEqual(LIU_HE["子"], "丑")
        value_c = self.cand(res, "moving_value", "子")
        harmony_c = self.cand(res, "moving_harmony", "丑")
        self.assertEqual(value_c["mechanism_label"], "动爻值支")
        self.assertEqual(harmony_c["mechanism_label"], "动爻逢合")
        for c in (value_c, harmony_c):
            self.assertEqual(c["applies_to"], [
                {"source": "primary", "position_name": "初爻", "liuqin": "妻财", "zhi": "子"},
            ])
        for c in timing["candidates"]:
            for a in c["applies_to"]:
                self.assertEqual(a["liuqin"], pro["useSpirit"]["liuqin"])
                self.assertNotIn(a["liuqin"], {"子孙", "兄弟", "官鬼", "父母"})
        mechs = {c["mechanism"] for c in timing["candidates"]}
        self.assertFalse(mechs & {"void_fill", "void_clash", "month_break_value"})
        # 变卦化出爻虽 is_moving 恒真，但不是本卦明动，不进入 applies_to
        self.assertTrue(all(a["source"] == "primary" for c in timing["candidates"] for a in c["applies_to"]))

    def test_changed_ref_is_not_counted_as_moving(self):
        res = run_engine(*CHANGED_ONLY_FIXTURE)
        pro = self.pro(res)
        self.assertEqual(pro["useSpirit"]["liuqin"], "妻财")
        # 变卦化出用神 ref 的 is_moving 确实为 true（makeRef 语义），但本卦用神静而不空不破
        changed_use = [c for c in pro["candidates"] if c["source"] == "changed" and c["liuqin"] == "妻财"]
        self.assertTrue(changed_use)
        self.assertTrue(all(c["is_moving"] is True for c in changed_use))
        self.assertTrue(all(c["is_void"] is False and c["is_month_break"] is False for c in changed_use))
        timing = pro["timing"]
        self.assertEqual(timing["candidates"], [])
        self.assertEqual(timing["no_candidates_reason"], "用神静而不空不破，本规则不列应期候选")
        self.assertEqual(set(timing.keys()), TIMING_KEYS)
        mechs = {c["mechanism"] for c in timing["candidates"]}
        self.assertFalse(mechs & {"moving_value", "moving_harmony"})
        sec = self.section(res)
        self.assertTrue(any("用神静而不空不破" in item for item in sec["items"]))
        self.assertTrue(any("空候选原因：" in item for item in sec["items"]))

    def test_hidden_use_void_and_release(self):
        res = run_engine(*HIDDEN_VOID_FIXTURE)
        pro = self.pro(res)
        self.assertEqual(pro["useSpirit"]["liuqin"], "妻财")
        hidden = pro["useSpirit"]["hidden"]
        self.assertEqual(len(hidden), 1)
        h = hidden[0]
        self.assertEqual(h["liuqin"], "妻财")
        self.assertEqual(h["position_name"], "四爻")
        self.assertEqual(h["zhi"], "酉")
        self.assertIs(h["is_void"], True)
        self.assertEqual(h["under"]["zhi"], "未")
        # 本卦/变卦没有明现妻财
        self.assertEqual(pro["candidates"], [])
        # 非用神兄弟午月破存在，不得进入候选
        self.assertTrue(any(x["liuqin"] == "兄弟" and x["zhi"] == "午" for x in pro["dynamics"]["month_break"]["primary"]))
        timing = pro["timing"]
        keys = [(c["mechanism"], c["trigger_zhi"]) for c in timing["candidates"]]
        self.assertEqual(keys, [
            ("hidden_void_fill", h["zhi"]),
            ("hidden_void_clash", CHONG[h["zhi"]]),
            ("hidden_release", CHONG[h["under"]["zhi"]]),
        ])
        self.assertEqual(CHONG[h["zhi"]], "卯")
        self.assertEqual(CHONG[h["under"]["zhi"]], "丑")
        expected_apply = [
            {"source": "hidden", "position_name": "四爻", "liuqin": "妻财", "zhi": "酉"},
        ]
        for mech, label in (
            ("hidden_void_fill", "伏神旬空填实"),
            ("hidden_void_clash", "伏神冲空填实"),
            ("hidden_release", "冲飞露伏"),
        ):
            c = [x for x in timing["candidates"] if x["mechanism"] == mech][0]
            self.assertEqual(c["mechanism_label"], label)
            self.assertEqual(set(c.keys()), CANDIDATE_KEYS)
            self.assertEqual(c["applies_to"], expected_apply)
            self.assertEqual(set(c["applies_to"][0].keys()), APPLIES_KEYS)
            self.assertIn("仅候选条件，不是应验日期", c["condition"])
        for c in timing["candidates"]:
            for a in c["applies_to"]:
                self.assertEqual(a["liuqin"], pro["useSpirit"]["liuqin"])
                self.assertEqual(a["source"], "hidden")
        self.assertEqual(timing["no_candidates_reason"], None)
        sec = self.section(res)
        self.assertTrue(any("对应：用神伏神四爻妻财（酉）" in item for item in sec["items"]))
        timing_hl = [x for x in pro["highlights"] if x.startswith("应期候选")][0]
        self.assertIn("酉（伏神旬空填实）", timing_hl)
        self.assertIn("卯（伏神冲空填实）", timing_hl)
        self.assertIn("丑（冲飞露伏）", timing_hl)

    def test_hidden_use_release_without_void(self):
        res = run_engine(*HIDDEN_RELEASE_FIXTURE)
        pro = self.pro(res)
        self.assertEqual(pro["useSpirit"]["liuqin"], "妻财")
        hidden = pro["useSpirit"]["hidden"]
        self.assertEqual(len(hidden), 1)
        h = hidden[0]
        self.assertEqual(h["liuqin"], "妻财")
        self.assertEqual(h["position_name"], "二爻")
        self.assertEqual(h["zhi"], "寅")
        self.assertIs(h["is_void"], False)
        self.assertEqual(h["under"]["zhi"], "亥")
        self.assertEqual(pro["candidates"], [])
        timing = pro["timing"]
        keys = [(c["mechanism"], c["trigger_zhi"]) for c in timing["candidates"]]
        self.assertEqual(keys, [("hidden_release", CHONG["亥"])])
        self.assertEqual(timing["candidates"][0]["trigger_zhi"], "巳")
        self.assertEqual(timing["candidates"][0]["applies_to"], [
            {"source": "hidden", "position_name": "二爻", "liuqin": "妻财", "zhi": "寅"},
        ])
        self.assertEqual(timing["candidates"][0]["mechanism_label"], "冲飞露伏")

    def test_static_use_spirit_no_triggers_gives_empty_with_reason(self):
        res = run_engine(*STATIC_CLEAN_FIXTURE)
        pro = self.pro(res)
        self.assertEqual(pro["useSpirit"]["liuqin"], "妻财")
        use = [c for c in pro["candidates"] if c["liuqin"] == "妻财"]
        self.assertEqual(len(use), 1)
        self.assertIs(use[0]["is_void"], False)
        self.assertIs(use[0]["is_month_break"], False)
        self.assertIs(use[0]["is_moving"], False)
        # 盘面确有非用神旬空与月破，演示"只对用神"
        self.assertTrue(any(x["liuqin"] == "兄弟" and x["zhi"] == "申" for x in pro["dynamics"]["voids"]["primary"]))
        self.assertTrue(any(x["liuqin"] == "官鬼" and x["zhi"] == "午" for x in pro["dynamics"]["month_break"]["primary"]))
        timing = pro["timing"]
        self.assertEqual(timing["candidates"], [])
        self.assertEqual(timing["no_candidates_reason"], "用神静而不空不破，本规则不列应期候选")
        self.assertIs(timing["is_candidate_only"], True)
        self.assertIs(timing["not_a_date_prediction"], True)
        sec = self.section(res)
        self.assertTrue(any("空候选原因：用神静而不空不破，本规则不列应期候选" in item for item in sec["items"]))
        self.assertTrue(all(item.endswith(SUFFIX) for item in sec["items"]))
        self.assertTrue(any(h.startswith("应期候选：") and "用神静而不空不破" in h for h in pro["highlights"]))
        self.assertTrue(any("本盘：用神静而不空不破" in n for n in pro["notes"]))

    def test_dark_move_not_listed_as_moving(self):
        res = run_engine(*DARK_MOVE_FIXTURE)
        pro = self.pro(res)
        self.assertEqual(pro["useSpirit"]["liuqin"], "妻财")
        use = [c for c in pro["candidates"] if c["liuqin"] == "妻财"]
        self.assertEqual(len(use), 1)
        self.assertIs(use[0]["is_dark_move"], True)
        self.assertIs(use[0]["is_moving"], False)
        self.assertIs(use[0]["is_void"], False)
        self.assertIs(use[0]["is_month_break"], False)
        timing = pro["timing"]
        self.assertEqual(timing["candidates"], [])
        self.assertIsNotNone(timing["no_candidates_reason"])
        self.assertIn("用神静而不空不破", timing["no_candidates_reason"])
        self.assertTrue(any("暗动不列入本候选规则" in n for n in timing["notes"]))
        # highlights 不写暗动（避免与既有无暗动命中判断冲突），且无 moving_* 候选
        timing_hl = [h for h in pro["highlights"] if h.startswith("应期候选")]
        self.assertEqual(len(timing_hl), 1)
        self.assertNotIn("暗动", timing_hl[0])
        self.assertIn("用神静而不空不破", timing_hl[0])
        self.assertFalse(any(c["mechanism"].startswith("moving_") for c in timing["candidates"]))

    def test_fallback_question_gives_empty_candidates_with_reason(self):
        for question in ("今天怎么样", "", "随便看看"):
            res = run_engine([8, 7, 8, 8, 7, 7], T(2026, 12, 27), question=question)
            pro = self.pro(res)
            self.assertIs(pro["useSpirit"]["is_fallback"], True, msg=question)
            timing = pro["timing"]
            self.assertEqual(timing["candidates"], [], msg=question)
            self.assertIsNotNone(timing["no_candidates_reason"], msg=question)
            self.assertIn("泛问或未命中明确事类，不列应期候选", timing["no_candidates_reason"])
            self.assertIs(timing["is_candidate_only"], True)
            self.assertIs(timing["not_a_date_prediction"], True)
            sec = self.section(res)
            self.assertTrue(any("空候选原因：泛问或未命中明确事类，不列应期候选" in item for item in sec["items"]))
            self.assertTrue(all(item.endswith(SUFFIX) for item in sec["items"]))
        # 同一卦盘用明确事类关键词“薪资”时确有候选（对照组，证明是泛问口径导致空候选）
        control = run_engine([8, 7, 8, 8, 7, 7], T(2026, 12, 27), question="薪资")
        control_pro = self.pro(control)
        self.assertIs(control_pro["useSpirit"]["is_fallback"], False)
        self.assertTrue(control_pro["timing"]["candidates"])
        self.assertIsNone(control_pro["timing"]["no_candidates_reason"])

    def test_all_fixtures_use_spirit_only_dedup_order_branches_and_text_safety(self):
        for name, fixture in ALL_FIXTURES:
            with self.subTest(fixture=name):
                res = run_engine(*fixture)
                pro = self.pro(res)
                timing = pro["timing"]
                use_liuqin = pro["useSpirit"]["liuqin"]
                candidates = timing["candidates"]
                # 去重后 (mechanism, trigger_zhi) 唯一
                pairs = [(c["mechanism"], c["trigger_zhi"]) for c in candidates]
                self.assertEqual(len(pairs), len(set(pairs)), msg=f"{name}: {pairs}")
                # 机制顺序 + 十二支固定顺序
                mech_idx = [MECHANISM_ORDER.index(c["mechanism"]) for c in candidates]
                self.assertEqual(mech_idx, sorted(mech_idx), msg=f"{name}: {pairs}")
                for i in range(1, len(candidates)):
                    if candidates[i]["mechanism"] == candidates[i - 1]["mechanism"]:
                        self.assertLessEqual(
                            BRANCHES.index(candidates[i]["trigger_zhi"]),
                            BRANCHES.index(candidates[i - 1]["trigger_zhi"]),
                            msg=f"{name}: {pairs}",
                        )
                # 触发支均在十二支内；只对用神六亲；applies_to 结构固定
                for c in candidates:
                    self.assertIn(c["trigger_zhi"], BRANCHES)
                    self.assertEqual(set(c.keys()), CANDIDATE_KEYS)
                    self.assertIn(c["mechanism"], MECHANISM_ORDER)
                    self.assertTrue(c["applies_to"])
                    for a in c["applies_to"]:
                        self.assertEqual(set(a.keys()), APPLIES_KEYS)
                        self.assertEqual(a["liuqin"], use_liuqin)
                        self.assertIn(a["source"], {"primary", "changed", "hidden"})
                        self.assertIn(a["zhi"], BRANCHES)
                        self.assertTrue(a["position_name"].endswith("爻"))
                    self.assertIn("若应验", c["condition"])
                    self.assertIn("仅候选条件，不是应验日期", c["condition"])
                    self.assertIn("不换算日期", c["basis"])
                    self.assertNotIn("概率", c["condition"])
                    self.assertNotIn("保证", c["condition"])
                # 候选与空候选原因互斥
                if candidates:
                    self.assertIsNone(timing["no_candidates_reason"], msg=name)
                else:
                    self.assertTrue(timing["no_candidates_reason"], msg=name)
                # 文案安全：无年份/公历日期样式、无阿拉伯数字
                sec = self.section(res)
                text = "\n".join([
                    json.dumps(timing, ensure_ascii=False),
                    "\n".join(sec["items"]),
                    "\n".join(pro["highlights"]),
                    "\n".join(pro["notes"]),
                ])
                self.assertIsNone(YEAR_RE.search(text), msg=f"{name}: year-like text found")
                self.assertIsNone(DATE_RE.search(text), msg=f"{name}: date-like text found")
                self.assertIsNone(ANY_DIGIT_RE.search(json.dumps(timing, ensure_ascii=False) + "\n".join(sec["items"])),
                                  msg=f"{name}: arabic digit in timing copy")
                self.assertIn("不是日期预测", json.dumps(timing, ensure_ascii=False) + "\n".join(sec["items"]) + "\n".join(timing["notes"]))
                self.assertIn("不保证应验", json.dumps(timing, ensure_ascii=False) + "\n".join(sec["items"]) + "\n".join(timing["notes"]))
                # 无评分/概率类 key 进入 timing
                for _, key in _walk(timing):
                    if isinstance(key, str):
                        self.assertNotIn(key, BANNED_SCORE_KEYS, msg=f"{name}: banned key {key}")
                # 旧字段仍然完整
                self.assertTrue(OLD_PRO_KEYS.issubset(set(pro.keys())))
                self.assertEqual([s["id"] for s in pro["sections"]], SECTION_IDS)

    def test_determinism_same_input_twice_identical_timing(self):
        payload = VOID_FIXTURE
        res_a = run_engine(*payload, seed="det-seed")
        res_b = run_engine(*payload, seed="det-seed")
        pro_a, pro_b = self.pro(res_a), self.pro(res_b)
        self.assertEqual(pro_a["timing"], pro_b["timing"])
        self.assertEqual(
            [s for s in pro_a["sections"] if s["id"] == "timing-candidates"],
            [s for s in pro_b["sections"] if s["id"] == "timing-candidates"],
        )
        self.assertEqual(pro_a["highlights"], pro_b["highlights"])
        self.assertEqual(pro_a["notes"], pro_b["notes"])
        self.assertTrue(pro_a["timing"]["candidates"])
        # seed 不影响 timing
        res_c = run_engine(*payload, seed="other-seed")
        self.assertEqual(pro_a["timing"], self.pro(res_c)["timing"])


def _walk(obj, path="$"):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield f"{path}.{k}", k
            yield from _walk(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")


@unittest.skipUnless(RUNNABLE, "需要 JOBKIT_NODE / NODE 与 liuyao_professional.js")
class TestTimingExportedFunctions(unittest.TestCase):
    """直接 require liuyao_professional.js 验证新增导出函数与常量。"""

    @classmethod
    def setUpClass(cls):
        module_path = json.dumps(str(MODULE))
        code = "\n".join([
            "const M = require(" + module_path + ");",
            "const out = {",
            "  exports: Object.keys(M).sort(),",
            "  liuhe: M.LIU_HE,",
            "  mechanisms: M.TIMING_MECHANISMS,",
            "  refVoid: M.timingCandidatesForRef({source:'primary',position_name:'初爻',liuqin:'妻财',zhi:'子',is_void:true}, '申'),",
            "  refAll: M.timingCandidatesForRef({source:'primary',position:2,liuqin:'妻财',zhi:'子',is_void:true,is_month_break:true,is_moving:true}, '申'),",
            "  refChanged: M.timingCandidatesForRef({source:'changed',position_name:'二爻',liuqin:'妻财',zhi:'寅',is_moving:true}, '申'),",
            "  refDark: M.timingCandidatesForRef({source:'primary',position_name:'二爻',liuqin:'妻财',zhi:'寅',is_moving:false,is_dark_move:true}, '申'),",
            "  refMonthBreakNoMonth: M.timingCandidatesForRef({source:'primary',position_name:'二爻',liuqin:'妻财',zhi:'寅',is_month_break:true}, ''),",
            "  hidden: M.timingCandidatesForHidden({position_name:'三爻',liuqin:'妻财',zhi:'酉',is_void:true,under:{position_name:'三爻',zhi:'未'}}),",
            "  hiddenNoUnder: M.timingCandidatesForHidden({position_name:'三爻',liuqin:'妻财',zhi:'酉',is_void:false,under:{position_name:'三爻',zhi:''}}),",
            "  hiddenPlain: M.timingCandidatesForHidden(null),",
            "  merged: M.buildTimingCandidates({useRefs:[",
            "    {source:'primary',position_name:'五爻',liuqin:'妻财',zhi:'酉',is_void:true},",
            "    {source:'primary',position_name:'二爻',liuqin:'妻财',zhi:'子',is_void:true},",
            "    {source:'primary',position_name:'二爻',liuqin:'妻财',zhi:'酉',is_void:true},",
            "  ], hiddenUse:[], monthBranch:'子', isFallback:false}),",
            "  fallback: M.buildTimingCandidates({useRefs:[{source:'primary',position_name:'五爻',liuqin:'妻财',zhi:'酉',is_void:true}], hiddenUse:[], monthBranch:'子', isFallback:true}),",
            "  static: M.buildTimingCandidates({useRefs:[{source:'primary',position_name:'二爻',liuqin:'妻财',zhi:'寅'}], hiddenUse:[], monthBranch:'子', isFallback:false}),",
            "  emptyIn: M.buildTimingCandidates({}),",
            "  sectionEmpty: M.buildTimingSection({rule:'口径测试',is_candidate_only:true,not_a_date_prediction:true,no_candidates_reason:'测试原因',candidates:[],notes:[]}),",
            "  meta: M.professionalMeta(),",
            "};",
            "console.log(JSON.stringify(out));",
        ])
        cls.data = node_eval(code)

    def test_exports_include_new_helpers(self):
        exports = set(self.data["exports"])
        for name in (
            "buildProfessional", "professionalMeta", "buildTimingCandidates",
            "timingCandidatesForRef", "timingCandidatesForHidden", "buildTimingSection",
            "LIU_HE", "TIMING_MECHANISMS",
        ):
            self.assertIn(name, exports)

    def test_liu_he_is_bidirectional_six_harmony(self):
        self.assertEqual(self.data["liuhe"], LIU_HE)
        for a, b in LIU_HE.items():
            self.assertEqual(LIU_HE[b], a)
            self.assertIn(a, BRANCHES)
            self.assertIn(b, BRANCHES)
            self.assertNotEqual(CHONG[a], b)

    def test_mechanism_table_order_and_labels(self):
        mechs = self.data["mechanisms"]
        self.assertEqual([m["id"] for m in mechs], MECHANISM_ORDER)
        for m in mechs:
            self.assertEqual(set(m.keys()), {"id", "label", "condition"})
            self.assertTrue(m["label"])
            self.assertIn("传统上关注", m["condition"])
            self.assertIsNone(ANY_DIGIT_RE.search(m["label"] + m["condition"]), msg=m["id"])

    def test_timing_candidates_for_ref_rules(self):
        ref_void = self.data["refVoid"]
        self.assertEqual([(c["mechanism"], c["trigger_zhi"]) for c in ref_void], [
            ("void_fill", "子"), ("void_clash", "午"),
        ])
        for c in ref_void:
            self.assertEqual(c["applies_to"], [
                {"source": "primary", "position_name": "初爻", "liuqin": "妻财", "zhi": "子"},
            ])
            self.assertEqual(set(c.keys()), CANDIDATE_KEYS)
        ref_all = self.data["refAll"]
        self.assertEqual([(c["mechanism"], c["trigger_zhi"]) for c in ref_all], [
            ("void_fill", "子"),
            ("void_clash", CHONG["子"]),
            ("month_break_value", "子"),
            ("month_break_harmony", LIU_HE["子"]),
            ("month_break_exit", CHONG["申"]),
            ("moving_value", "子"),
            ("moving_harmony", LIU_HE["子"]),
        ])
        # 缺 monthBranch 时不产生 month_break_exit，其余保留
        self.assertEqual(
            [c["mechanism"] for c in self.data["refMonthBreakNoMonth"]],
            ["month_break_value", "month_break_harmony"],
        )
        # 变卦化出即使 is_moving 恒真也不单独按动爻计；暗动不列入
        self.assertEqual(self.data["refChanged"], [])
        self.assertEqual(self.data["refDark"], [])
        # 非法输入返回空数组
        for code in ("M.timingCandidatesForRef(null, '子')", "M.timingCandidatesForRef({}, '子')",
                     "M.timingCandidatesForHidden(null)", "M.timingCandidatesForHidden({zhi:'子'})"):
            out = node_eval("const M = require(" + json.dumps(str(MODULE)) + "); console.log(JSON.stringify(" + code + "));")
            self.assertEqual(out, [], msg=code)

    def test_timing_candidates_for_hidden_rules(self):
        hidden = self.data["hidden"]
        self.assertEqual([(c["mechanism"], c["trigger_zhi"]) for c in hidden], [
            ("hidden_void_fill", "酉"),
            ("hidden_void_clash", CHONG["酉"]),
            ("hidden_release", CHONG["未"]),
        ])
        expected = [{"source": "hidden", "position_name": "三爻", "liuqin": "妻财", "zhi": "酉"}]
        for c in hidden:
            self.assertEqual(set(c.keys()), CANDIDATE_KEYS)
            self.assertEqual(c["applies_to"], expected)
        self.assertEqual(self.data["hiddenNoUnder"], [])
        self.assertEqual(self.data["hiddenPlain"], [])
        # 伏神不空但有飞神 → 仅 hidden_release
        out = node_eval(
            "const M = require(" + json.dumps(str(MODULE)) + ");"
            "console.log(JSON.stringify(M.timingCandidatesForHidden("
            "{position_name:'二爻',liuqin:'妻财',zhi:'寅',is_void:false,under:{position_name:'二爻',zhi:'亥'}})));"
        )
        self.assertEqual([(c["mechanism"], c["trigger_zhi"]) for c in out], [("hidden_release", CHONG["亥"])])

    def test_build_timing_candidates_merges_dedup_and_sorts(self):
        merged = self.data["merged"]
        self.assertEqual(set(merged.keys()), TIMING_KEYS)
        self.assertIs(merged["is_candidate_only"], True)
        self.assertIs(merged["not_a_date_prediction"], True)
        self.assertIsNone(merged["no_candidates_reason"])
        pairs = [(c["mechanism"], c["trigger_zhi"]) for c in merged["candidates"]]
        # 机制顺序 + 固定支序（子丑寅卯辰巳午未申酉戌亥）：
        # void_fill 子(二爻) → void_fill 酉(五爻+二爻合并) → void_clash 卯(酉的冲) → void_clash 午(子的冲)
        self.assertEqual(pairs, [
            ("void_fill", "子"),
            ("void_fill", "酉"),
            ("void_clash", "卯"),
            ("void_clash", "午"),
        ])
        by_key = {(c["mechanism"], c["trigger_zhi"]): c for c in merged["candidates"]}
        self.assertEqual(by_key[("void_fill", "酉")]["applies_to"], [
            {"source": "primary", "position_name": "五爻", "liuqin": "妻财", "zhi": "酉"},
            {"source": "primary", "position_name": "二爻", "liuqin": "妻财", "zhi": "酉"},
        ])
        self.assertEqual(by_key[("void_fill", "子")]["applies_to"], [
            {"source": "primary", "position_name": "二爻", "liuqin": "妻财", "zhi": "子"},
        ])
        self.assertEqual(by_key[("void_clash", "卯")]["trigger_zhi"], CHONG["酉"])
        self.assertEqual(by_key[("void_clash", "午")]["trigger_zhi"], CHONG["子"])
        # 泛问/未命中回退 → 空候选 + 原因
        fallback = self.data["fallback"]
        self.assertEqual(fallback["candidates"], [])
        self.assertEqual(fallback["no_candidates_reason"], "泛问或未命中明确事类，不列应期候选")
        self.assertIs(fallback["is_candidate_only"], True)
        self.assertIs(fallback["not_a_date_prediction"], True)
        # 静而不空不破 → 空候选 + 原因
        static = self.data["static"]
        self.assertEqual(static["candidates"], [])
        self.assertEqual(static["no_candidates_reason"], "用神静而不空不破，本规则不列应期候选")
        # 空入参同样安全
        empty = self.data["emptyIn"]
        self.assertEqual(empty["candidates"], [])
        self.assertIsNotNone(empty["no_candidates_reason"])

    def test_build_timing_section_shape_and_empty_reason(self):
        sec = self.data["sectionEmpty"]
        self.assertEqual(sec["id"], "timing-candidates")
        self.assertEqual(sec["title"], "应期候选（地支触发条件，仅候选）")
        self.assertEqual(sec["kind"], "interpretive")
        self.assertTrue(sec["items"])
        self.assertTrue(all(item.endswith(SUFFIX) for item in sec["items"]))
        joined = "\n".join(sec["items"])
        self.assertIn("测试原因", joined)
        self.assertIn("不是日期预测", joined)
        self.assertIn("不保证应验", joined)
        self.assertIn("不换算公历日期", joined)
        self.assertIsNone(ANY_DIGIT_RE.search(joined))
        self.assertIsNone(YEAR_RE.search(joined))
        self.assertIsNone(DATE_RE.search(joined))

    def test_meta_rule_summary_has_timing_candidates(self):
        meta = self.data["meta"]
        self.assertIn("timing_candidates", meta["rule_summary"])
        rule = meta["rule_summary"]["timing_candidates"]
        self.assertIn("不换算日期", rule)
        self.assertIn("不保证应验", rule)
        self.assertIn("暗动不列入", rule)
        self.assertIn("变卦化出爻不单独按动爻计", rule)
        self.assertIsNone(ANY_DIGIT_RE.search(rule))


if __name__ == "__main__":
    unittest.main()
