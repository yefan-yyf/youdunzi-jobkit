#!/usr/bin/env python3
"""紫微专业规则层测试：board.professional（三合主线 + 宫干飞星四化）。

标准库 unittest。只读合成输入向量与本仓库隔离副本；不读写真实 data/ / profile/，
不联网、不启 server。覆盖：
- 旧 board 字段与旧排盘口径保持不变，仅新增 professional；
- 三合/中州通行主线：命身、借对宫、三方四正、生年四化、常见格局与成败提醒；
- 飞星四化：通行十干四化表、飞化落宫、同宫自化、落宫统计，并用测试内独立
  字典与“星→宫”映射重算交叉验证（非照抄实现输出）；
- 8 个紫微命例（1 个样本 + 4 个主线案例 + 3 个稀有格局命中案例）：紫府同宫/府相朝垣、
  杀破狼、机月同梁/三奇嘉会、命身同宫且命无正曜，以及阳梁昌禄、火贪、铃贪的真实命中盘；
- 口径与限制：明确“iztro default 非完整中州派”、流派异说与“同宫自化未分向心/离心”；
- 人类可读文本（含专业层全部字符串，除版本号）无阿拉伯数字/年份样式；
- 同输入重复调用结果确定。

运行：
    python3 -m unittest tests.test_oracle_ziwei_professional -v
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "oracle_bazi_ziwei.js"
HELPER = ROOT / "bazi_ziwei_professional.js"

_TRUSTED_NODE_CANDIDATES = (
    os.path.expanduser("~/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin/node"),
    "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/primary-runtime/dependencies/node/bin/node",
    "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/bin/node",
)


def locate_node(env=None):
    """按 JOBKIT_NODE → PATH → 受信 DSH 绝对路径 顺序返回首个可执行 node。"""
    env = os.environ if env is None else env
    override = str(env.get("JOBKIT_NODE") or "").strip()
    if override:
        cand = override if os.path.isabs(override) else shutil.which(override)
        return os.path.abspath(cand) if cand else None
    candidates = []
    found = shutil.which("node")
    if found:
        candidates.append(found)
    for cand in _TRUSTED_NODE_CANDIDATES:
        if cand and cand not in candidates:
            candidates.append(cand)
    for cand in candidates:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


NODE = locate_node()

MUTAGENS = ["禄", "权", "科", "忌"]
STEMS = "甲乙丙丁戊己庚辛壬癸"
OPPOSITE = {
    "子": "午", "午": "子", "丑": "未", "未": "丑", "寅": "申", "申": "寅",
    "卯": "酉", "酉": "卯", "辰": "戌", "戌": "辰", "巳": "亥", "亥": "巳",
}

# 通行十干四化表（测试内独立列出；与实现表、iztro 生年四化表互相校验）。
SIHUA = {
    "甲": {"禄": "廉贞", "权": "破军", "科": "武曲", "忌": "太阳"},
    "乙": {"禄": "天机", "权": "天梁", "科": "紫微", "忌": "太阴"},
    "丙": {"禄": "天同", "权": "天机", "科": "文昌", "忌": "廉贞"},
    "丁": {"禄": "太阴", "权": "天同", "科": "天机", "忌": "巨门"},
    "戊": {"禄": "贪狼", "权": "太阴", "科": "右弼", "忌": "天机"},
    "己": {"禄": "武曲", "权": "贪狼", "科": "天梁", "忌": "文曲"},
    "庚": {"禄": "太阳", "权": "武曲", "科": "太阴", "忌": "天同"},
    "辛": {"禄": "巨门", "权": "太阳", "科": "文曲", "忌": "文昌"},
    "壬": {"禄": "天梁", "权": "紫微", "科": "左辅", "忌": "武曲"},
    "癸": {"禄": "破军", "权": "巨门", "科": "太阴", "忌": "贪狼"},
}

CHECKED_IDS = [
    "zi-fu-tong-gong",
    "sha-po-lang",
    "ji-yue-tong-liang",
    "yang-liang-chang-lu",
    "huo-tan",
    "ling-tan",
    "fu-xiang-chao-yuan",
    "san-qi-jia-hui",
]
CHECKED_NAMES = [
    "紫府同宫格",
    "杀破狼格",
    "机月同梁格",
    "阳梁昌禄格",
    "火贪格",
    "铃贪格",
    "府相朝垣格",
    "三奇嘉会格",
]

AUSPICIOUS = {"左辅", "右弼", "文昌", "文曲", "天魁", "天钺"}
MALEFIC = {"擎羊", "陀罗", "火星", "铃星", "地空", "地劫"}
LUMA = {"禄存", "天马"}

SAMPLE_PAYLOAD = {
    "year": 2000, "month": 8, "day": 16, "hour": 2, "minute": 0,
    "calendar": "solar", "gender": "female",
}

# 名称 → (输入, 年干)。年干用于核对生年四化与十干表。
CASES = {
    "sample": (SAMPLE_PAYLOAD, "庚"),
    "zifu_1988": (
        {"year": 1988, "month": 6, "day": 15, "hour": 8, "minute": 0,
         "calendar": "solar", "gender": "female"}, "戊",
    ),
    "shapolang_1986_08": (
        {"year": 1986, "month": 6, "day": 15, "hour": 8, "minute": 0,
         "calendar": "solar", "gender": "female"}, "丙",
    ),
    "jiyue_1986_04": (
        {"year": 1986, "month": 6, "day": 15, "hour": 4, "minute": 0,
         "calendar": "solar", "gender": "female"}, "丙",
    ),
    "ming_shen_same_1985": (
        {"year": 1985, "month": 6, "day": 15, "hour": 0, "minute": 0,
         "calendar": "solar", "gender": "female"}, "乙",
    ),
    # 以下三例由日期扫描选出，分别真实命中铃贪、阳梁昌禄、火贪。
    "lingtan_1995_01": (
        {"year": 1995, "month": 1, "day": 5, "hour": 4, "minute": 0,
         "calendar": "solar", "gender": "female"}, "甲",  # 公历 1 月仍在甲戌年（立春/春节前）
    ),
    "yangliang_1995_02": (
        {"year": 1995, "month": 2, "day": 5, "hour": 10, "minute": 0,
         "calendar": "solar", "gender": "female"}, "乙",
    ),
    "huotan_1995_03": (
        {"year": 1995, "month": 3, "day": 5, "hour": 12, "minute": 0,
         "calendar": "solar", "gender": "female"}, "乙",
    ),
}

_CACHE = {}


def skip_without_node(test):
    return unittest.skipUnless(
        NODE is not None and ENGINE.is_file() and HELPER.is_file(),
        "本机无可用 Node 或 oracle_bazi_ziwei.js / bazi_ziwei_professional.js 缺失",
    )(test)


def call_ziwei(**overrides):
    """调用 `node oracle_bazi_ziwei.js ziwei`，返回解析后的完整响应 dict。"""
    payload = dict(SAMPLE_PAYLOAD)
    payload.update(overrides)
    proc = subprocess.run(
        [NODE, str(ENGINE), "ziwei"],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=30,
    )
    if proc.returncode != 0:
        raise AssertionError(f"engine exited {proc.returncode}: {proc.stderr[-600:]}")
    data = json.loads(proc.stdout)
    if not data.get("ok"):
        raise AssertionError(f"engine returned not ok: {data.get('error')!r}")
    return data


def chart(name):
    """带缓存地载入 CASES 中的命例。"""
    if name not in _CACHE:
        payload, _stem = CASES[name]
        _CACHE[name] = call_ziwei(**payload)
    return _CACHE[name]


def all_strings(value, skip_keys=("version",)):
    """递归收集专业层中的全部字符串（机器 id 也一并扫描，版本号除外）。"""
    out = []
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for key, val in value.items():
            if key in skip_keys:
                continue
            out.extend(all_strings(val, skip_keys))
    elif isinstance(value, list):
        for val in value:
            out.extend(all_strings(val, skip_keys))
    return out


def star_palace_map(board):
    """从旧 board.palaces 独立建立 星 → [宫名] 映射（主星、辅星、杂曜）。"""
    mapping = {}
    for palace in board["palaces"]:
        for key in ("major_stars", "minor_stars", "adjective_stars"):
            for star in palace.get(key, []):
                mapping.setdefault(star["name"], []).append(palace["name"])
    return mapping


def unique(seq):
    out = []
    for x in seq:
        if x not in out:
            out.append(x)
    return out


def summarize_raw(palace):
    """按公开星曜分类独立重建宫位摘要（不调用被测 helper）。"""
    majors = [s["name"] for s in palace["major_stars"]]
    minors = [s["name"] for s in palace["minor_stars"]]
    all_names = majors + minors
    detail = [
        (s["name"], s.get("mutagen"))
        for s in list(palace["major_stars"]) + list(palace["minor_stars"])
        if s.get("mutagen")
    ]
    return {
        "name": palace["name"],
        "branch": palace["earthly_branch"],
        "stem": palace["heavenly_stem"],
        "major_stars": [
            {"name": s["name"], "brightness": s.get("brightness"), "mutagen": s.get("mutagen")}
            for s in palace["major_stars"]
        ],
        "auspicious": [n for n in all_names if n in AUSPICIOUS],
        "malefic": [n for n in all_names if n in MALEFIC],
        "lu_ma": [n for n in all_names if n in LUMA],
        "other_minor": [n for n in minors if n not in AUSPICIOUS and n not in MALEFIC and n not in LUMA],
        "natal_mutagens": [{"star": n, "mutagen": m} for n, m in detail],
        "is_body_palace": bool(palace.get("is_body_palace")),
        "is_soul_palace": bool(palace.get("is_soul_palace")),
    }


@skip_without_node
class ZiweiSchemaAndScopeTest(unittest.TestCase):
    """样本：2000-08-16 02:00 女，命宫未宫无正曜、身宫福德。"""

    @classmethod
    def setUpClass(cls):
        cls.response = chart("sample")
        cls.board = cls.response["board"]
        cls.meta = cls.response["meta"]
        cls.prof = cls.board["professional"]

    def test_old_board_fields_unchanged_and_professional_added(self):
        b = self.board
        # 旧字段值沿用旧引擎口径（原 tests.test_oracle_bazi_ziwei_engine 的黄金断言）。
        self.assertEqual(b["algorithm"], "default")
        self.assertEqual(b["soul"], "武曲")
        self.assertEqual(b["body"], "文昌")
        self.assertEqual(b["five_elements_class"], "木三局")
        self.assertEqual(b["year_yin_yang"], "阳年")
        self.assertEqual(b["soul_palace_branch"], "未")
        self.assertEqual(b["body_palace_branch"], "酉")
        self.assertEqual(len(b["palaces"]), 12)
        self.assertEqual(len(b["decadal_list"]), 12)
        self.assertEqual(
            [(m["star"], m["mutagen"]) for m in b["mutagens"]],
            [("太阳", "禄"), ("武曲", "权"), ("太阴", "科"), ("天同", "忌")],
        )
        old_keys = {
            "algorithm", "fix_leap", "day_divide", "year_divide", "horoscope_divide",
            "input_gender", "gender", "calendar", "time_index", "hour", "minute",
            "solar_date", "lunar_date", "chinese_date", "raw_dates", "time",
            "time_range", "sign", "zodiac", "year_yin_yang", "soul_palace_branch",
            "body_palace_branch", "soul", "body", "five_elements_class", "mutagens",
            "palaces", "decadal_list",
        }
        self.assertTrue(old_keys.issubset(b.keys()))
        self.assertEqual(set(b.keys()) - old_keys, {"professional"})
        self.assertEqual(b["soul_palace_branch"], b["palaces"][[p["name"] for p in b["palaces"]].index("命宫")]["earthly_branch"])

    def test_meta_states_iztro_is_not_complete_zhongzhou(self):
        self.assertEqual(self.meta["iztro_version"], "2.7.1")
        self.assertEqual(self.meta["algorithm"], "default（通行版，非中州派）")
        pm = self.meta["professional"]
        self.assertEqual(pm["version"], "1.0.0")
        self.assertIn("三合/中州通行主线", pm["rule"])
        self.assertIn("宫干飞星四化", pm["rule"])
        self.assertIn("非中州派师承", pm["rule"])
        self.assertIn("iztro default", pm["rule"])
        self.assertEqual(self.meta["module_version"], "1.0.0")

    def test_professional_schema_keys_and_sections(self):
        p = self.prof
        # 新增运限叠宫/来因宫/流派字段，追加型兼容。
        self.assertEqual(
            list(p.keys()),
            ["version", "title", "school", "school_id", "sections", "highlights", "notes", "disclaimer", "sanhe", "feixing", "yunxian", "laiyin_palace"],
        )
        self.assertEqual(p["version"], "1.0.0")
        self.assertIn("三合主线", p["title"])
        self.assertIn("飞星四化", p["title"])
        self.assertIn("规则化要点", p["school"])
        self.assertIn("非中州派师承", p["school"])
        self.assertEqual(
            [s["id"] for s in p["sections"]],
            ["sanhe-ming-shen", "sanhe-trine", "sanhe-patterns", "sanhe-work",
             "feixing-key", "feixing-self", "notes", "yunxian"],
        )
        # 旧 7 节保留；sanhe-ming-shen 追加来因宫一行（8→9），feixing-self 追加向心/离心自化两行（5→7），
        # notes 追加流派口径两行（6→8）；新增 yunxian 节。
        self.assertEqual([len(s["items"]) for s in p["sections"][:7]], [9, 7, 4, 7, 5, 7, 8])
        self.assertGreaterEqual(len(p["sections"][7]["items"]), 4)
        for section in p["sections"]:
            self.assertEqual(list(section.keys()), ["id", "title", "items"])
            self.assertTrue(section["title"])
            for item in section["items"]:
                self.assertIsInstance(item, str)
                self.assertTrue(item.strip())
        self.assertGreaterEqual(len(p["highlights"]), 6)
        self.assertGreaterEqual(len(p["notes"]), 6)
        self.assertIn("文化研究", p["disclaimer"])
        self.assertIn("不构成", p["disclaimer"])

        sanhe = p["sanhe"]
        self.assertEqual(
            list(sanhe.keys()),
            ["method", "lineage_note", "school", "laiyin_palace", "soul", "body", "soul_master", "body_master",
             "five_elements_class", "year_yin_yang", "trine4", "trine_summary",
             "natal_mutagens", "patterns", "alerts", "work_style"],
        )
        self.assertIn("不是完整中州派", sanhe["lineage_note"])
        self.assertIn("非任何门派师承", sanhe["lineage_note"])
        self.assertEqual(sanhe["soul_master"], "武曲")
        self.assertEqual(sanhe["body_master"], "文昌")
        self.assertEqual(sanhe["five_elements_class"], "木三局")
        self.assertEqual(sanhe["year_yin_yang"], "阳年")

        feixing = p["feixing"]
        self.assertEqual(
            list(feixing.keys()),
            ["method", "school", "table", "table_note", "school_note", "key_palaces",
             "all_flyings", "self_mutations", "directional_self_mutations", "landing_counts", "notes", "disclaimer"],
        )
        self.assertIn("宫干飞化", feixing["method"])
        self.assertIn("文化参考", feixing["disclaimer"])

    def test_highlights_and_notes_reflect_sample_and_limits(self):
        h = self.prof["highlights"]
        self.assertIn("借对宫迁移", h[0])
        self.assertIn("天同、巨门", h[0])
        self.assertIn("福德", h[1])
        self.assertIn("命宫、财帛、官禄、迁移", h[2])
        self.assertIn("未见本模块所列常见格局", h[3])
        self.assertIn("太阳化禄在财帛", h[4])
        self.assertIn("天同化忌在迁移", h[4])
        self.assertIn("财帛自化科", h[5])
        self.assertIn("官禄自化禄", h[5])
        joined = "".join(self.prof["notes"])
        self.assertIn("非中州派完整排盘", joined)
        self.assertIn("不称中州派师承定本", joined)
        self.assertIn("向心自化/离心自化", joined)
        self.assertIn("未处理生年四化与自化叠并", joined)

    def test_all_text_no_arabic_digits_or_year_patterns(self):
        texts = all_strings(self.prof)
        self.assertGreater(len(texts), 60)
        for text in texts:
            self.assertNotRegex(text, r"[0-9]", f"专业层字符串含阿拉伯数字: {text!r}")
            self.assertNotRegex(text, r"(?:19|20)[0-9]{2}\s*年", f"专业层字符串含年份样式: {text!r}")

    def test_repeat_calls_are_deterministic(self):
        again = call_ziwei()
        self.assertEqual(again["board"]["professional"], self.prof)
        self.assertEqual(again["board"]["palaces"], self.board["palaces"])
        self.assertEqual(again["board"]["mutagens"], self.board["mutagens"])
        self.assertEqual(again["board"]["soul"], self.board["soul"])


@skip_without_node
class ZiweiSanheSampleTest(unittest.TestCase):
    """样本三合主线细节：借对宫、三方四正、生年四化、格局未命中。"""

    @classmethod
    def setUpClass(cls):
        cls.board = chart("sample")["board"]
        cls.sanhe = cls.board["professional"]["sanhe"]

    def test_soul_and_body_borrow_logic(self):
        s = self.sanhe
        self.assertEqual(
            s["soul"],
            {
                "name": "命宫", "branch": "未", "stem": "癸",
                "major_stars": [], "borrowed": True,
                "borrowed_from": {"name": "迁移", "branch": "丑", "major_stars": ["天同", "巨门"]},
                "effective_major_stars": ["天同", "巨门"],
                "auspicious": ["天钺"], "malefic": ["陀罗"], "lu_ma": [],
                "natal_mutagens": [],
            },
        )
        self.assertEqual(
            s["body"],
            {
                "name": "福德", "branch": "酉", "stem": "乙",
                "major_stars": [], "same_as_soul": False,
                "auspicious": ["文昌"], "malefic": ["擎羊"], "lu_ma": [],
                "natal_mutagens": [],
            },
        )

    def test_trine4_exact(self):
        expected = [
            {
                "name": "命宫", "branch": "未", "stem": "癸", "role": "本宫",
                "major_stars": [], "auspicious": ["天钺"], "malefic": ["陀罗"],
                "lu_ma": [], "natal_mutagens": [],
                "is_soul_palace": True, "is_body_palace": False,
            },
            {
                "name": "财帛", "branch": "卯", "stem": "己", "role": "三合",
                "major_stars": [
                    {"name": "太阳", "brightness": "庙", "mutagen": "禄"},
                    {"name": "天梁", "brightness": "庙", "mutagen": None},
                ],
                "auspicious": [], "malefic": ["火星"], "lu_ma": [],
                "natal_mutagens": [{"star": "太阳", "mutagen": "禄"}],
                "is_soul_palace": False, "is_body_palace": False,
            },
            {
                "name": "官禄", "branch": "亥", "stem": "丁", "role": "三合",
                "major_stars": [{"name": "太阴", "brightness": "庙", "mutagen": "科"}],
                "auspicious": [], "malefic": ["铃星"], "lu_ma": [],
                "natal_mutagens": [{"star": "太阴", "mutagen": "科"}],
                "is_soul_palace": False, "is_body_palace": False,
            },
            {
                "name": "迁移", "branch": "丑", "stem": "己", "role": "对宫",
                "major_stars": [
                    {"name": "天同", "brightness": "不", "mutagen": "忌"},
                    {"name": "巨门", "brightness": "不", "mutagen": None},
                ],
                "auspicious": ["天魁"], "malefic": [], "lu_ma": [],
                "natal_mutagens": [{"star": "天同", "mutagen": "忌"}],
                "is_soul_palace": False, "is_body_palace": False,
            },
        ]
        for got, exp in zip(self.sanhe["trine4"], expected):
            for key, value in exp.items():
                self.assertEqual(got[key], value, f"{exp['name']}.{key}")

    def test_trine_summary_and_natal_mutagens(self):
        s = self.sanhe
        self.assertEqual(
            s["trine_summary"],
            {
                "palaces": ["命宫", "财帛", "官禄", "迁移"],
                "auspicious": ["天钺", "天魁"],
                "malefic": ["陀罗", "火星", "铃星"],
                "lu_ma": [],
                "natal_mutagens": [
                    {"star": "太阳", "mutagen": "禄"},
                    {"star": "太阴", "mutagen": "科"},
                    {"star": "天同", "mutagen": "忌"},
                ],
            },
        )
        expected_natal = [
            {"star": "太阳", "mutagen": "禄", "palace": "财帛", "branch": "卯"},
            {"star": "武曲", "mutagen": "权", "palace": "疾厄", "branch": "寅"},
            {"star": "太阴", "mutagen": "科", "palace": "官禄", "branch": "亥"},
            {"star": "天同", "mutagen": "忌", "palace": "迁移", "branch": "丑"},
        ]
        self.assertEqual(s["natal_mutagens"], expected_natal)
        # 与旧 board.mutagens 的星曜一致，仅补充落宫。
        old = {m["mutagen"]: m["star"] for m in self.board["mutagens"]}
        for item in s["natal_mutagens"]:
            self.assertEqual(old[item["mutagen"]], item["star"])
        self.assertEqual({item["mutagen"] for item in s["natal_mutagens"]}, set(MUTAGENS))

    def test_patterns_none_hit_alerts_and_work_style(self):
        s = self.sanhe
        patterns = s["patterns"]
        self.assertEqual([c["id"] for c in patterns["checked"]], CHECKED_IDS)
        self.assertEqual([c["name"] for c in patterns["checked"]], CHECKED_NAMES)
        self.assertTrue(all(c["hit"] is False for c in patterns["checked"]))
        self.assertEqual(patterns["hits"], [])
        for c in patterns["checked"]:
            self.assertTrue(c["basis"].strip())
            for star in ("紫微", "天府", "七杀", "破军", "贪狼", "火星", "铃星", "天相"):
                self.assertNotIn(star + star, c["basis"], f"格局依据出现重复星名: {c['basis']}")
        self.assertEqual([a["title"] for a in s["alerts"]], ["命无正曜", "身宫无正曜"])
        for alert in s["alerts"]:
            self.assertEqual(alert["type"], "提示")
            self.assertTrue(alert["detail"].strip())
        self.assertIn("借对宫迁移", s["alerts"][0]["detail"])
        self.assertIn("天同、巨门", s["alerts"][0]["detail"])
        self.assertIn("不等于命宫原有主星", s["alerts"][0]["detail"])
        self.assertIn("身宫落福德", s["alerts"][1]["detail"])
        self.assertIn("本宫无主星", s["alerts"][1]["detail"])
        self.assertEqual(len(s["work_style"]), 7)
        joined = "".join(s["work_style"])
        self.assertIn("借对宫迁移宫主星参看", joined)
        self.assertIn("身宫落福德（酉）", joined)
        self.assertIn("命宫三方四正未见本模块所列常见格局", joined)
        self.assertIn("不构成职业、收入或人生结果承诺", joined)


@skip_without_node
class ZiweiFeixingSampleTest(unittest.TestCase):
    """样本飞星四化细节：宫干表、四化落宫、自化与落宫统计。"""

    @classmethod
    def setUpClass(cls):
        cls.board = chart("sample")["board"]
        cls.prof = cls.board["professional"]
        cls.feixing = cls.prof["feixing"]

    def test_table_is_tongxing_ten_stems_with_school_notes(self):
        f = self.feixing
        self.assertEqual(f["table"], SIHUA)
        self.assertEqual(list(f["table"].keys()), list(STEMS))
        for stem in STEMS:
            self.assertEqual(set(f["table"][stem].keys()), set(MUTAGENS))
        self.assertIn("通行十干四化表", f["table_note"])
        self.assertIn("与 iztro 生年四化表一致", f["table_note"])
        note = f["school_note"]
        for keyword in ("右弼化科", "太阳化科", "天府化科", "左辅化科", "向心", "离心", "叠并"):
            self.assertIn(keyword, note)
        self.assertIn("戊干", note)
        self.assertIn("庚干", note)
        self.assertIn("壬干", note)
        self.assertEqual(len(f["notes"]), 4)
        self.assertIn("仅描述宫位间的四化关系密度", "".join(f["notes"]))
        self.assertIn("流派分歧", f["disclaimer"])

    def test_key_palaces_flyings(self):
        expected = {
            "命宫": {
                "branch": "未", "stem": "癸",
                "flyings": [
                    {"mutagen": "禄", "star": "破军", "to_palace": "父母", "self": False},
                    {"mutagen": "权", "star": "巨门", "to_palace": "迁移", "self": False},
                    {"mutagen": "科", "star": "太阴", "to_palace": "官禄", "self": False},
                    {"mutagen": "忌", "star": "贪狼", "to_palace": "仆役", "self": False},
                ],
                "self_mutations": [],
                "natal_mutagens": [],
                "ji_in_opposite": False,
            },
            "财帛": {
                "branch": "卯", "stem": "己",
                "flyings": [
                    {"mutagen": "禄", "star": "武曲", "to_palace": "疾厄", "self": False},
                    {"mutagen": "权", "star": "贪狼", "to_palace": "仆役", "self": False},
                    {"mutagen": "科", "star": "天梁", "to_palace": "财帛", "self": True},
                    {"mutagen": "忌", "star": "文曲", "to_palace": "夫妻", "self": False},
                ],
                "self_mutations": [{"mutagen": "科", "star": "天梁"}],
                "natal_mutagens": [{"star": "太阳", "mutagen": "禄"}],
                "ji_in_opposite": False,
            },
            "官禄": {
                "branch": "亥", "stem": "丁",
                "flyings": [
                    {"mutagen": "禄", "star": "太阴", "to_palace": "官禄", "self": True},
                    {"mutagen": "权", "star": "天同", "to_palace": "迁移", "self": False},
                    {"mutagen": "科", "star": "天机", "to_palace": "夫妻", "self": False},
                    {"mutagen": "忌", "star": "巨门", "to_palace": "迁移", "self": False},
                ],
                "self_mutations": [{"mutagen": "禄", "star": "太阴"}],
                "natal_mutagens": [{"star": "太阴", "mutagen": "科"}],
                "ji_in_opposite": False,
            },
            "迁移": {
                "branch": "丑", "stem": "己",
                "flyings": [
                    {"mutagen": "禄", "star": "武曲", "to_palace": "疾厄", "self": False},
                    {"mutagen": "权", "star": "贪狼", "to_palace": "仆役", "self": False},
                    {"mutagen": "科", "star": "天梁", "to_palace": "财帛", "self": False},
                    {"mutagen": "忌", "star": "文曲", "to_palace": "夫妻", "self": False},
                ],
                "self_mutations": [],
                "natal_mutagens": [{"star": "天同", "mutagen": "忌"}],
                "ji_in_opposite": False,
            },
        }
        kp = self.feixing["key_palaces"]
        self.assertEqual([k["name"] for k in kp], ["命宫", "财帛", "官禄", "迁移"])
        for item in kp:
            exp = expected[item["name"]]
            self.assertEqual(item["branch"], exp["branch"])
            self.assertEqual(item["stem"], exp["stem"])
            stripped = [
                {k: row[k] for k in ("mutagen", "star", "to_palace", "self")}
                for row in item["flyings"]
            ]
            self.assertEqual(stripped, exp["flyings"], item["name"])
            self.assertEqual(item["self_mutations"], exp["self_mutations"], item["name"])
            self.assertEqual(item["natal_mutagens"], exp["natal_mutagens"], item["name"])
            self.assertEqual(item["ji_in_opposite"], exp["ji_in_opposite"], item["name"])
            self.assertTrue(item["summary"].startswith("宫干" + exp["stem"]))
            self.assertTrue(item["notes"])
        landing = self.feixing["landing_counts"]
        key_landing = {x["palace"]: x for x in landing}
        self.assertEqual(key_landing["财帛"]["total"], 7)
        self.assertEqual(key_landing["官禄"]["total"], 6)
        self.assertEqual(key_landing["迁移"]["total"], 6)
        self.assertEqual(key_landing["命宫"]["total"], 0)
        self.assertEqual(kp[1]["flyings"][2]["to_palace"], "财帛")
        self.assertIn("天梁入财帛", kp[1]["summary"])
        self.assertIn("宫干己", kp[1]["summary"])

    def test_global_self_mutations_and_landing_counts(self):
        self.assertEqual(
            self.feixing["self_mutations"],
            [
                {"palace": "财帛", "branch": "卯", "mutagen": "科", "star": "天梁"},
                {"palace": "夫妻", "branch": "巳", "mutagen": "科", "star": "文曲"},
                {"palace": "兄弟", "branch": "午", "mutagen": "权", "star": "紫微"},
                {"palace": "父母", "branch": "申", "mutagen": "权", "star": "破军"},
                {"palace": "田宅", "branch": "戌", "mutagen": "忌", "star": "廉贞"},
                {"palace": "官禄", "branch": "亥", "mutagen": "禄", "star": "太阴"},
                {"palace": "仆役", "branch": "子", "mutagen": "禄", "star": "贪狼"},
            ],
        )
        by_palace = {x["palace"]: x for x in self.feixing["landing_counts"]}
        expected = {
            "疾厄": (2, 1, 1, 1, 5), "财帛": (2, 2, 2, 1, 7), "子女": (0, 0, 2, 0, 2),
            "夫妻": (1, 1, 2, 4, 8), "兄弟": (0, 1, 1, 0, 2), "命宫": (0, 0, 0, 0, 0),
            "父母": (1, 1, 0, 0, 2), "福德": (0, 0, 1, 1, 2), "田宅": (1, 0, 1, 1, 3),
            "官禄": (1, 2, 2, 1, 6), "仆役": (2, 2, 0, 1, 5), "迁移": (2, 2, 0, 2, 6),
        }
        self.assertEqual([x["palace"] for x in self.feixing["landing_counts"]], [p["name"] for p in self.board["palaces"]])
        for palace, values in expected.items():
            row = by_palace[palace]
            got = (row["禄"], row["权"], row["科"], row["忌"], row["total"])
            self.assertEqual(got, values, palace)
        self.assertEqual(sum(x["total"] for x in self.feixing["landing_counts"]), 48)


@skip_without_node
class ZiweiPatternChartsTest(unittest.TestCase):
    """4 个案例：紫府/府相、杀破狼、机月同梁/三奇、命身同宫借星。"""

    def assert_hits(self, sanhe, expected):
        checked = sanhe["patterns"]["checked"]
        self.assertEqual([c["id"] for c in checked], CHECKED_IDS)
        self.assertEqual([c["name"] for c in checked], CHECKED_NAMES)
        hits = sanhe["patterns"]["hits"]
        self.assertEqual(
            [(h["id"], h["name"], h["basis"]) for h in hits],
            expected,
        )
        self.assertEqual(
            [(c["id"], c["name"], c["basis"]) for c in checked if c["hit"]],
            expected,
        )
        for hit in hits:
            self.assertEqual(hit["meaning"], hit["meaning"].strip())
            self.assertTrue(hit["meaning"])
            self.assertNotIn("undefined", hit["basis"])
        for c in checked:
            self.assertTrue(c["basis"].strip())
            for star in ("紫微", "天府", "七杀", "破军", "贪狼", "火星", "铃星", "天相", "太阴", "天同", "天机", "天梁"):
                self.assertNotIn(star + star, c["basis"], f"格局依据出现重复星名: {c['basis']}")

    def test_zifu_tonggong_and_fuxiang_1988(self):
        b = chart("zifu_1988")["board"]
        s = b["professional"]["sanhe"]
        self.assertEqual((b["soul"], b["body"], b["five_elements_class"]), ("禄存", "文昌", "水二局"))
        self.assertEqual((s["soul"]["name"], s["soul"]["branch"], s["soul"]["stem"]), ("命宫", "寅", "甲"))
        self.assertEqual(s["soul"]["major_stars"], ["紫微", "天府"])
        self.assertFalse(s["soul"]["borrowed"])
        self.assertIsNone(s["soul"]["borrowed_from"])
        self.assertEqual(s["soul"]["effective_major_stars"], ["紫微", "天府"])
        self.assertEqual(s["soul"]["malefic"], ["铃星"])
        self.assertEqual(s["soul"]["lu_ma"], ["天马"])
        self.assertEqual((s["body"]["name"], s["body"]["branch"], s["body"]["stem"], s["body"]["major_stars"]), ("财帛", "戌", "壬", ["武曲"]))
        self.assertFalse(s["body"]["same_as_soul"])
        self.assertEqual(
            [(t["name"], t["branch"], t["stem"], t["role"]) for t in s["trine4"]],
            [("命宫", "寅", "甲", "本宫"), ("财帛", "戌", "壬", "三合"), ("官禄", "午", "戊", "三合"), ("迁移", "申", "庚", "对宫")],
        )
        self.assertEqual(s["trine4"][1]["major_stars"][0]["name"], "武曲")
        self.assertEqual(s["trine4"][2]["auspicious"], ["右弼", "文昌"])
        self.assertEqual(s["trine4"][2]["malefic"], ["火星", "擎羊"])
        self.assertEqual(s["trine4"][3]["auspicious"], ["左辅", "文曲"])
        self.assertEqual(s["trine4"][3]["major_stars"][0]["name"], "七杀")
        self.assertEqual(s["trine_summary"]["auspicious"], ["右弼", "文昌", "左辅", "文曲"])
        self.assertEqual(s["trine_summary"]["malefic"], ["铃星", "火星", "擎羊"])
        self.assertEqual(s["trine_summary"]["lu_ma"], ["天马"])
        self.assertEqual(s["trine_summary"]["natal_mutagens"], [{"star": "右弼", "mutagen": "科"}])
        self.assertEqual(
            [(x["star"], x["mutagen"], x["palace"]) for x in s["natal_mutagens"]],
            [("贪狼", "禄", "福德"), ("太阴", "权", "父母"), ("右弼", "科", "官禄"), ("天机", "忌", "兄弟")],
        )
        self.assertEqual(s["alerts"], [])
        self.assert_hits(s, [
            ("zi-fu-tong-gong", "紫府同宫格", "紫微、天府同宫于命宫（寅），在命宫三方四正内"),
            ("fu-xiang-chao-yuan", "府相朝垣格", "天府在命宫、天相在官禄；二曜会于命宫三方四正"),
        ])
        self.assertIn("官禄宫主星：廉贞", s["work_style"][2])
        self.assertIn("天相", s["work_style"][2])

    def test_shapolang_1986_08(self):
        b = chart("shapolang_1986_08")["board"]
        s = b["professional"]["sanhe"]
        self.assertEqual((b["soul"], b["body"], b["five_elements_class"]), ("禄存", "天梁", "木三局"))
        self.assertEqual(s["soul"]["major_stars"], ["贪狼"])
        self.assertEqual((s["body"]["name"], s["body"]["branch"], s["body"]["major_stars"]), ("财帛", "戌", ["破军"]))
        self.assertEqual(
            [(t["name"], t["branch"], t["stem"], t["role"]) for t in s["trine4"]],
            [("命宫", "寅", "庚", "本宫"), ("财帛", "戌", "戊", "三合"), ("官禄", "午", "甲", "三合"), ("迁移", "申", "丙", "对宫")],
        )
        self.assertEqual([t["major_stars"][0]["name"] for t in s["trine4"]], ["贪狼", "破军", "七杀", "廉贞"])
        self.assertEqual(s["trine4"][3]["major_stars"][0]["mutagen"], "忌")
        self.assertEqual(s["trine4"][2]["natal_mutagens"], [{"star": "文昌", "mutagen": "科"}])
        self.assertEqual(s["trine4"][3]["auspicious"], ["左辅", "文曲"])
        self.assertEqual(s["trine4"][3]["lu_ma"], ["天马"])
        self.assertEqual(s["alerts"], [])
        self.assert_hits(s, [
            ("sha-po-lang", "杀破狼格", "七杀在官禄、破军在财帛、贪狼在命宫；三曜会于命宫三方四正"),
        ])
        self.assertEqual(
            [(x["star"], x["mutagen"], x["palace"]) for x in s["natal_mutagens"]],
            [("天同", "禄", "子女"), ("天机", "权", "父母"), ("文昌", "科", "官禄"), ("廉贞", "忌", "迁移")],
        )
        self.assertEqual(
            s["work_style"][0],
            "命宫主星：贪狼（多才多艺、重交际与欲望）。",
        )

    def test_jiyue_tongliang_and_sanqi_1986_04(self):
        b = chart("jiyue_1986_04")["board"]
        s = b["professional"]["sanhe"]
        self.assertEqual((b["soul"], b["body"], b["five_elements_class"]), ("廉贞", "天梁", "水二局"))
        self.assertEqual(s["soul"]["major_stars"], ["天机", "天梁"])
        self.assertEqual(s["soul"]["major_stars"], [x["name"] for x in s["trine4"][0]["major_stars"]])
        self.assertEqual(
            s["trine4"][0]["major_stars"],
            [
                {"name": "天机", "brightness": "利", "mutagen": "权"},
                {"name": "天梁", "brightness": "庙", "mutagen": None},
            ],
        )
        self.assertEqual(s["soul"]["natal_mutagens"], [{"star": "天机", "mutagen": "权"}])
        self.assertEqual((s["body"]["name"], s["body"]["branch"], s["body"]["major_stars"]), ("官禄", "申", []))
        self.assertEqual(s["body"]["auspicious"], ["左辅", "文昌"])
        self.assertEqual(s["body"]["lu_ma"], ["天马"])
        self.assertEqual(s["body"]["natal_mutagens"], [{"star": "文昌", "mutagen": "科"}])
        self.assertEqual(s["trine4"][2]["is_body_palace"], True)
        self.assertEqual([a["title"] for a in s["alerts"]], ["身宫无正曜"])
        self.assertIn("身宫落官禄", s["alerts"][0]["detail"])
        self.assertIn("本宫无主星", s["alerts"][0]["detail"])
        self.assert_hits(s, [
            ("ji-yue-tong-liang", "机月同梁格", "天机在命宫、太阴在财帛、天同在财帛、天梁在命宫；四曜会于命宫三方四正"),
            ("san-qi-jia-hui", "三奇嘉会格", "天同化禄在财帛、天机化权在命宫、文昌化科在官禄；禄权科会于命宫三方四正"),
        ])
        self.assertIn("身宫落官禄（申）", s["work_style"][1])
        self.assertEqual(
            s["work_style"][2],
            "官禄宫无正曜，按三合通行法借对宫夫妻宫主星参看，并结合命宫三方整体判断。",
        )
        self.assertEqual(
            s["trine_summary"]["natal_mutagens"],
            [
                {"star": "天机", "mutagen": "权"},
                {"star": "天同", "mutagen": "禄"},
                {"star": "文昌", "mutagen": "科"},
            ],
        )

    def test_ming_shen_same_and_borrowed_1985(self):
        b = chart("ming_shen_same_1985")["board"]
        s = b["professional"]["sanhe"]
        self.assertEqual((b["soul"], b["body"], b["five_elements_class"], b["year_yin_yang"]), ("武曲", "天相", "金四局", "阴年"))
        self.assertTrue(s["soul"]["borrowed"])
        self.assertEqual(s["soul"]["major_stars"], [])
        self.assertEqual(
            s["soul"]["borrowed_from"],
            {"name": "迁移", "branch": "亥", "major_stars": ["廉贞", "贪狼"]},
        )
        self.assertEqual(s["soul"]["effective_major_stars"], ["廉贞", "贪狼"])
        self.assertEqual((s["body"]["name"], s["body"]["branch"]), ("命宫", "巳"))
        self.assertEqual(s["body"]["major_stars"], [])
        self.assertTrue(s["body"]["same_as_soul"])
        self.assertEqual(s["trine4"][1]["major_stars"][0]["name"], "天相")
        self.assertEqual(s["trine4"][2]["major_stars"][0]["name"], "天府")
        self.assertEqual(s["trine4"][3]["malefic"], ["地空", "地劫"])
        self.assertEqual([a["title"] for a in s["alerts"]], ["命无正曜", "身宫无正曜"])
        self.assertIn("廉贞、贪狼", s["alerts"][0]["detail"])
        self.assertIn("身宫落命宫", s["alerts"][1]["detail"])
        self.assertIn("命身同宫", s["work_style"][1])
        self.assert_hits(s, [
            ("fu-xiang-chao-yuan", "府相朝垣格", "天府在官禄、天相在财帛；二曜会于命宫三方四正"),
        ])
        self.assertEqual(
            [(x["star"], x["mutagen"], x["palace"]) for x in s["natal_mutagens"]],
            [("天机", "禄", "父母"), ("天梁", "权", "子女"), ("紫微", "科", "福德"), ("太阴", "忌", "仆役")],
        )


@skip_without_node
class ZiweiRarePatternChartsTest(unittest.TestCase):
    """稀有格局真实命中盘：铃贪、阳梁昌禄、火贪；同时防兄弟格局误报。"""

    def assert_hits(self, sanhe, expected):
        checked = sanhe["patterns"]["checked"]
        self.assertEqual([c["id"] for c in checked], CHECKED_IDS)
        self.assertEqual([(h["id"], h["name"], h["basis"]) for h in sanhe["patterns"]["hits"]], expected)
        self.assertEqual(
            [(c["id"], c["name"], c["basis"]) for c in checked if c["hit"]],
            expected,
        )
        for hit in sanhe["patterns"]["hits"]:
            self.assertTrue(hit["meaning"])
        for c in checked:
            for star in ("紫微", "天府", "七杀", "破军", "贪狼", "火星", "铃星", "天相", "太阳", "天梁", "文昌", "禄存"):
                self.assertNotIn(star + star, c["basis"], f"格局依据出现重复星名: {c['basis']}")

    def test_lingtan_1995_01_hits_lingtan_not_huotan(self):
        b = chart("lingtan_1995_01")["board"]
        s = b["professional"]["sanhe"]
        self.assertEqual((b["soul"], b["body"], b["five_elements_class"], b["year_yin_yang"]), ("巨门", "文昌", "火六局", "阳年"))
        self.assertEqual(s["soul"]["major_stars"], [])
        self.assertTrue(s["soul"]["borrowed"])
        self.assertEqual(s["soul"]["borrowed_from"], {"name": "迁移", "branch": "巳", "major_stars": ["廉贞", "贪狼"]})
        self.assertEqual(s["body"]["name"], "官禄")
        trine = s["trine4"]
        self.assertEqual([(t["name"], t["branch"], t["stem"]) for t in trine], [("命宫", "亥", "乙"), ("财帛", "未", "辛"), ("官禄", "卯", "丁"), ("迁移", "巳", "己")])
        self.assertEqual(trine[2]["malefic"], ["火星", "擎羊"])
        self.assertEqual(trine[2]["major_stars"][0]["name"], "天府")
        self.assertEqual(trine[3]["major_stars"], [
            {"name": "廉贞", "brightness": "陷", "mutagen": "禄"},
            {"name": "贪狼", "brightness": "陷", "mutagen": None},
        ])
        self.assertEqual(trine[3]["malefic"], ["铃星"])
        self.assertEqual(trine[3]["natal_mutagens"], [{"star": "廉贞", "mutagen": "禄"}])
        self.assertEqual([a["title"] for a in s["alerts"]], ["命无正曜"])
        self.assert_hits(s, [
            ("ling-tan", "铃贪格", "铃星与贪狼同宫于迁移（巳），在命宫三方四正内"),
            ("fu-xiang-chao-yuan", "府相朝垣格", "天府在官禄、天相在财帛；二曜会于命宫三方四正"),
        ])
        self.assertIn("格局命中：铃贪格、府相朝垣格", s["work_style"][5])
        self.assertIn("生年四化落于命宫三方四正：廉贞化禄在迁移", s["work_style"][4])

    def test_yangliang_changlu_1995_02(self):
        b = chart("yangliang_1995_02")["board"]
        s = b["professional"]["sanhe"]
        self.assertEqual((b["soul"], b["body"], b["five_elements_class"], b["year_yin_yang"]), ("文曲", "天机", "水二局", "阴年"))
        self.assertEqual((s["soul"]["branch"], s["soul"]["stem"]), ("酉", "乙"))
        self.assertTrue(s["soul"]["borrowed"])
        self.assertEqual(s["soul"]["effective_major_stars"], ["天机", "巨门"])
        self.assertEqual((s["body"]["name"], s["body"]["branch"], s["body"]["major_stars"]), ("夫妻", "未", []))
        trine = s["trine4"]
        self.assertEqual([(t["branch"], t["stem"]) for t in trine], [("酉", "乙"), ("巳", "辛"), ("丑", "己"), ("卯", "己")])
        self.assertEqual([x["name"] for x in trine[0]["major_stars"]], [])
        self.assertEqual(trine[1]["auspicious"], ["文昌"])
        self.assertEqual(trine[1]["lu_ma"], ["天马"])
        self.assertEqual([x["name"] for x in trine[1]["major_stars"]], ["天梁"])
        self.assertEqual([x["name"] for x in trine[2]["major_stars"]], ["太阳", "太阴"])
        self.assertEqual(trine[3]["lu_ma"], ["禄存"])
        self.assertEqual(trine[3]["malefic"], ["铃星"])
        self.assertEqual([a["title"] for a in s["alerts"]], ["命无正曜", "身宫无正曜"])
        self.assert_hits(s, [
            ("yang-liang-chang-lu", "阳梁昌禄格", "太阳在官禄、天梁在财帛、文昌在财帛、禄存在迁移；四曜会于命宫三方四正"),
        ])
        self.assertEqual(
            [(x["star"], x["mutagen"], x["palace"]) for x in s["natal_mutagens"]],
            [("天机", "禄", "迁移"), ("天梁", "权", "财帛"), ("紫微", "科", "疾厄"), ("太阴", "忌", "官禄")],
        )
        self.assertEqual(s["work_style"][5], "格局命中：阳梁昌禄格（详见格局条目）。")

    def test_huotan_1995_03_hits_huotan_not_lingtan(self):
        b = chart("huotan_1995_03")["board"]
        s = b["professional"]["sanhe"]
        self.assertEqual((b["soul"], b["body"], b["five_elements_class"], b["year_yin_yang"]), ("文曲", "天机", "水二局", "阴年"))
        self.assertTrue(s["soul"]["borrowed"])
        self.assertEqual(s["soul"]["borrowed_from"], {"name": "迁移", "branch": "卯", "major_stars": ["紫微", "贪狼"]})
        self.assertTrue(s["body"]["same_as_soul"])
        self.assertEqual(s["body"]["name"], "命宫")
        trine = s["trine4"]
        self.assertEqual([(t["name"], t["branch"], t["stem"]) for t in trine], [("命宫", "酉", "乙"), ("财帛", "巳", "辛"), ("官禄", "丑", "己"), ("迁移", "卯", "己")])
        self.assertEqual(trine[1]["malefic"], ["地空", "地劫"])
        self.assertEqual(trine[1]["auspicious"], ["左辅"])
        self.assertEqual(trine[1]["lu_ma"], ["天马"])
        self.assertEqual(trine[2]["major_stars"][0]["name"], "天府")
        self.assertEqual(trine[3]["major_stars"], [
            {"name": "紫微", "brightness": "旺", "mutagen": "科"},
            {"name": "贪狼", "brightness": "利", "mutagen": None},
        ])
        self.assertEqual(trine[3]["malefic"], ["火星"])
        self.assertEqual(trine[3]["lu_ma"], ["禄存"])
        self.assertEqual([a["title"] for a in s["alerts"]], ["命无正曜", "身宫无正曜"])
        self.assert_hits(s, [
            ("huo-tan", "火贪格", "火星与贪狼同宫于迁移（卯），在命宫三方四正内"),
            ("fu-xiang-chao-yuan", "府相朝垣格", "天府在官禄、天相在财帛；二曜会于命宫三方四正"),
        ])
        self.assertIn("格局命中：火贪格、府相朝垣格", s["work_style"][5])
        self.assertEqual(
            [(x["star"], x["mutagen"], x["palace"]) for x in s["natal_mutagens"]],
            [("天机", "禄", "仆役"), ("天梁", "权", "子女"), ("紫微", "科", "迁移"), ("太阴", "忌", "仆役")],
        )


@skip_without_node
class ZiweiIndependentConsistencyTest(unittest.TestCase):
    """用测试内独立规则重算 5 个命例的三合与飞星结果，防止实现自证。"""

    @classmethod
    def setUpClass(cls):
        cls.charts = {name: chart(name)["board"] for name in CASES}

    def test_trine4_and_summary_match_raw_palaces(self):
        for name, board in self.charts.items():
            with self.subTest(chart=name):
                s = board["professional"]["sanhe"]
                by_name = {p["name"]: p for p in board["palaces"]}
                self.assertEqual(len(by_name), 12)
                trine4 = [by_name["命宫"], by_name["财帛"], by_name["官禄"], by_name["迁移"]]
                roles = ["本宫", "三合", "三合", "对宫"]
                expected = []
                for palace, role in zip(trine4, roles):
                    item = summarize_raw(palace)
                    item["role"] = role
                    expected.append(item)
                self.assertEqual(s["trine4"], expected)
                # 对宫关系必须成立。
                soul_branch = by_name["命宫"]["earthly_branch"]
                self.assertEqual(by_name["迁移"]["earthly_branch"], OPPOSITE[soul_branch])
                # 汇总为三方四正的并集（吉煞禄马去重，生年四化按顺序拼接）。
                self.assertEqual(
                    s["trine_summary"],
                    {
                        "palaces": ["命宫", "财帛", "官禄", "迁移"],
                        "auspicious": unique(sum((t["auspicious"] for t in expected), [])),
                        "malefic": unique(sum((t["malefic"] for t in expected), [])),
                        "lu_ma": unique(sum((t["lu_ma"] for t in expected), [])),
                        "natal_mutagens": [m for t in expected for m in t["natal_mutagens"]],
                    },
                )

    def test_soul_and_body_match_raw_palaces(self):
        for name, board in self.charts.items():
            with self.subTest(chart=name):
                s = board["professional"]["sanhe"]
                by_name = {p["name"]: p for p in board["palaces"]}
                soul_p = by_name["命宫"]
                opp_p = by_name[[p["name"] for p in board["palaces"] if p["earthly_branch"] == OPPOSITE[soul_p["earthly_branch"]]][0]]
                soul_raw = summarize_raw(soul_p)
                soul_major = [x["name"] for x in soul_p["major_stars"]]
                borrowed = len(soul_major) == 0
                expected_soul = {
                    "name": "命宫",
                    "branch": soul_p["earthly_branch"],
                    "stem": soul_p["heavenly_stem"],
                    "major_stars": soul_major,
                    "borrowed": borrowed,
                    "borrowed_from": None if not borrowed else {
                        "name": opp_p["name"],
                        "branch": opp_p["earthly_branch"],
                        "major_stars": [x["name"] for x in opp_p["major_stars"]],
                    },
                    "effective_major_stars": soul_major or [x["name"] for x in opp_p["major_stars"]],
                    "auspicious": soul_raw["auspicious"],
                    "malefic": soul_raw["malefic"],
                    "lu_ma": soul_raw["lu_ma"],
                    "natal_mutagens": soul_raw["natal_mutagens"],
                }
                self.assertEqual(s["soul"], expected_soul)
                self.assertEqual(s["soul_master"], board["soul"])
                self.assertEqual(s["body_master"], board["body"])
                self.assertEqual(s["five_elements_class"], board["five_elements_class"])
                self.assertEqual(s["year_yin_yang"], board["year_yin_yang"])

                body_p = next(p for p in board["palaces"] if p["is_body_palace"])
                body_raw = summarize_raw(body_p)
                expected_body = {
                    "name": body_p["name"],
                    "branch": body_p["earthly_branch"],
                    "stem": body_p["heavenly_stem"],
                    "major_stars": [x["name"] for x in body_p["major_stars"]],
                    "same_as_soul": body_p["name"] == "命宫",
                    "auspicious": body_raw["auspicious"],
                    "malefic": body_raw["malefic"],
                    "lu_ma": body_raw["lu_ma"],
                    "natal_mutagens": body_raw["natal_mutagens"],
                }
                self.assertEqual(s["body"], expected_body)
                self.assertEqual(s["body"]["same_as_soul"], body_p["is_soul_palace"])

    def test_natal_mutagens_match_old_mutagens_and_table(self):
        for name, board in self.charts.items():
            with self.subTest(chart=name):
                year_stem = CASES[name][1]
                s = board["professional"]["sanhe"]
                star_map = star_palace_map(board)
                old = {m["mutagen"]: m["star"] for m in board["mutagens"]}
                self.assertEqual(old, SIHUA[year_stem])
                self.assertEqual([x["mutagen"] for x in board["mutagens"]], MUTAGENS)
                self.assertEqual([x["mutagen"] for x in s["natal_mutagens"]], MUTAGENS)
                for item in s["natal_mutagens"]:
                    self.assertEqual(item["star"], old[item["mutagen"]])
                    self.assertEqual(star_map[item["star"]], [item["palace"]], item["star"])
                    self.assertEqual(
                        item["branch"],
                        next(p["earthly_branch"] for p in board["palaces"] if p["name"] == item["palace"]),
                    )

    def test_feixing_table_flyings_self_and_landing_recomputed(self):
        for name, board in self.charts.items():
            with self.subTest(chart=name):
                f = board["professional"]["feixing"]
                self.assertEqual(f["table"], SIHUA)
                star_map = star_palace_map(board)
                for star in set().union(*[set(v.values()) for v in SIHUA.values()]):
                    self.assertEqual(len(star_map.get(star, [])), 1, f"{star} 在盘面应唯一落宫: {star_map.get(star)}")
                by_name = {p["name"]: p for p in board["palaces"]}
                by_branch = {p["earthly_branch"]: p for p in board["palaces"]}

                all_flyings = f["all_flyings"]
                self.assertEqual(len(all_flyings), 48)
                pairs = {}
                for row in all_flyings:
                    from_p = row["from_palace"]
                    self.assertEqual(row["from_stem"], by_name[from_p]["heavenly_stem"])
                    self.assertEqual(row["from_branch"], by_name[from_p]["earthly_branch"])
                    self.assertEqual(row["star"], SIHUA[row["from_stem"]][row["mutagen"]])
                    self.assertEqual(star_map[row["star"]], [row["to_palace"]], f"{name}:{row}")
                    self.assertEqual(row["to_branch"], by_name[row["to_palace"]]["earthly_branch"])
                    self.assertEqual(row["self"], row["to_palace"] == from_p)
                    pairs.setdefault((from_p, row["mutagen"]), 0)
                    pairs[(from_p, row["mutagen"])] += 1
                self.assertEqual(len(pairs), 48)
                self.assertTrue(all(v == 1 for v in pairs.values()))
                for palace in board["palaces"]:
                    self.assertEqual(
                        [row["mutagen"] for row in all_flyings if row["from_palace"] == palace["name"]],
                        MUTAGENS,
                    )

                # 逐宫按宫干表重算自化（仅同宫自化）与全部 48 条飞化。
                expected_self = []
                for palace in board["palaces"]:
                    for mutagen in MUTAGENS:
                        star = SIHUA[palace["heavenly_stem"]][mutagen]
                        if star_map[star] == [palace["name"]]:
                            expected_self.append({
                                "palace": palace["name"],
                                "branch": palace["earthly_branch"],
                                "mutagen": mutagen,
                                "star": star,
                            })
                self.assertEqual(f["self_mutations"], expected_self)

                # 落宫统计由 48 条飞化重算；每干化禄/权/科/忌各 12 次，总 48。
                expected_landing = []
                for palace in board["palaces"]:
                    row = {"palace": palace["name"], "branch": palace["earthly_branch"]}
                    for mutagen in MUTAGENS:
                        row[mutagen] = sum(
                            1 for x in all_flyings
                            if x["to_palace"] == palace["name"] and x["mutagen"] == mutagen
                        )
                    row["total"] = sum(row[m] for m in MUTAGENS)
                    expected_landing.append(row)
                self.assertEqual(f["landing_counts"], expected_landing)
                for mutagen in MUTAGENS:
                    self.assertEqual(sum(x[mutagen] for x in expected_landing), 12)
                self.assertEqual(sum(x["total"] for x in expected_landing), 48)

                # key_palaces 与 all_flyings 投影一致，ji_in_opposite 独立重算。
                kp = f["key_palaces"]
                self.assertEqual([k["name"] for k in kp], ["命宫", "财帛", "官禄", "迁移"])
                for item in kp:
                    rows = [x for x in all_flyings if x["from_palace"] == item["name"]]
                    self.assertEqual(
                        item["flyings"],
                        [{k: x[k] for k in ("mutagen", "star", "to_palace", "to_branch", "self", "kind")} for x in rows],
                    )
                    self.assertEqual(
                        item["self_mutations"],
                        [{"mutagen": x["mutagen"], "star": x["star"]} for x in expected_self if x["palace"] == item["name"]],
                    )
                    self.assertEqual(item["natal_mutagens"], [
                        {"star": m["star"], "mutagen": m["mutagen"]}
                        for m in board["mutagens"] if star_map[m["star"]] == [item["name"]]
                    ])
                    opp_palace = by_branch[OPPOSITE[item["branch"]]]
                    ji_star = SIHUA[item["stem"]]["忌"]
                    self.assertEqual(item["ji_in_opposite"], star_map[ji_star] == [opp_palace["name"]])
                    self.assertEqual(item["landing"], next(x for x in expected_landing if x["palace"] == item["name"]))
                    self.assertEqual(item["branch"], by_name[item["name"]]["earthly_branch"])
                    self.assertEqual(item["stem"], by_name[item["name"]]["heavenly_stem"])

    def test_all_professional_strings_no_digits_for_all_charts(self):
        for name in CASES:
            with self.subTest(chart=name):
                prof = self.charts[name]["professional"]
                texts = all_strings(prof)
                self.assertGreater(len(texts), 60)
                joined = "|".join(texts)
                self.assertNotRegex(joined, r"[0-9]", f"{name} 专业层字符串含阿拉伯数字")
                self.assertNotRegex(joined, r"(?:19|20)[0-9]{2}\s*年", f"{name} 专业层字符串含年份样式")
                self.assertNotIn("undefined", joined)
                self.assertNotIn("NaN", joined)
                self.assertNotIn("null", joined)

    def test_every_chart_has_four_natal_and_table_consistent_with_school(self):
        note = self.charts["sample"]["professional"]["feixing"]["school_note"]
        for keyword in ("右弼化科", "太阳化科", "天府化科", "左辅化科", "向心", "离心", "叠并"):
            self.assertIn(keyword, note)
        for name in ("zifu_1988", "shapolang_1986_08", "jiyue_1986_04", "ming_shen_same_1985"):
            s = self.charts[name]["professional"]["sanhe"]
            self.assertEqual(len(s["natal_mutagens"]), 4)
            self.assertEqual(len(s["trine4"]), 4)
            lf = self.charts[name]["professional"]["feixing"]["landing_counts"]
            self.assertEqual(len(lf), 12)
            self.assertEqual(sum(x["total"] for x in lf), 48)


if __name__ == "__main__":
    unittest.main()
