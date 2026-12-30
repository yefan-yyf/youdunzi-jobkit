#!/usr/bin/env python3
"""今日求职签「黄历精确到时」测试（隔离副本内运行）。

覆盖四层：
1. 纯 Python 独立闭式（不调用 lunar-javascript）：五鼠遁、子初换日（23:00）、
   十二时辰顺序/标签/边界（00:30 / 11:30 / 22:59 / 23:00 / 23:59）。
2. 公开载荷：GET 新字段、日级主签按 date 固定、23:xx 仅日柱/时柱换次日，
   年柱/月柱不因时柱误改。
3. AI 白名单：任何时刻输入完全一致，绝不含 hour/asOf/时柱/次日子时干支。
4. api_today(now=...)：注入 UTC 时刻验证上海时区与上述边界；api_interpret body 不变。

金标来源：五鼠遁口诀「甲己还加甲，乙庚丙作初，丙辛从戊起，丁壬庚子居，
戊癸何方发，壬子是真途」+ 已知日柱（2026-12-27 乙亥 = 农历丙午年庚子月乙亥日）。
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_almanac as jal  # noqa: E402

NODE = jal.locate_node()

STEMS = "甲乙丙丁戊己庚辛壬癸"
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
LABELS = [
    "子时 · 23:00–00:59",
    "丑时 · 01:00–02:59",
    "寅时 · 03:00–04:59",
    "卯时 · 05:00–06:59",
    "辰时 · 07:00–08:59",
    "巳时 · 09:00–10:59",
    "午时 · 11:00–12:59",
    "未时 · 13:00–14:59",
    "申时 · 15:00–16:59",
    "酉时 · 17:00–18:59",
    "戌时 · 19:00–20:59",
    "亥时 · 21:00–22:59",
]
# 五鼠遁（子时起干）已知表：甲乙丙丁戊己庚辛壬癸 日 → 子时天干
ZI_START = {"甲": "甲子", "乙": "丙子", "丙": "戊子", "丁": "庚子", "戊": "壬子",
            "己": "甲子", "庚": "丙子", "辛": "戊子", "壬": "庚子", "癸": "壬子"}
# 五组完整时柱表（口诀直抄，非模块生成）
FULL_TABLES = {
    "甲": "甲子 乙丑 丙寅 丁卯 戊辰 己巳 庚午 辛未 壬申 癸酉 甲戌 乙亥",
    "乙": "丙子 丁丑 戊寅 己卯 庚辰 辛巳 壬午 癸未 甲申 乙酉 丙戌 丁亥",
    "丙": "戊子 己丑 庚寅 辛卯 壬辰 癸巳 甲午 乙未 丙申 丁酉 戊戌 己亥",
    "丁": "庚子 辛丑 壬寅 癸卯 甲辰 乙巳 丙午 丁未 戊申 己酉 庚戌 辛亥",
    "戊": "壬子 癸丑 甲寅 乙卯 丙辰 丁巳 戊午 己未 庚申 辛酉 壬戌 癸亥",
}
FULL_TABLES.update({"己": FULL_TABLES["甲"], "庚": FULL_TABLES["乙"], "辛": FULL_TABLES["丙"],
                    "壬": FULL_TABLES["丁"], "癸": FULL_TABLES["戊"]})

OLD_ROOT_KEYS = {"ok", "schema", "date", "timezone", "traditional", "jobAdvice", "disclaimer"}
OLD_TRAD_KEYS = {"lunarDate", "ganzhi", "solarTerm", "jianchu", "chongSha",
                 "monthBoundary", "source", "engine"}
HOUR_TRAD_EXTRA = {"dailyGanzhi", "hourGanzhi", "hourBranch", "hourLabel", "hourIndex",
                   "hourRule", "hours"}
HOUR_ITEM_KEYS = {"index", "branch", "label", "timeGanzhi", "dayGanzhi",
                  "start", "end", "active"}
WHITELIST_KEYS = {"ganzhi", "solarTerm", "jianchu", "keyword", "jobDo", "jobDont", "actionTip"}
SH = dt.timezone(dt.timedelta(hours=8), "Asia/Shanghai")


def skip_without_node(test):
    return unittest.skipUnless(NODE is not None, "本机无可用 Node 运行时（locate_node() is None）")(test)


def utc(y, mo, d, h, mi):
    return dt.datetime(y, mo, d, h, mi, tzinfo=dt.timezone.utc)


def pure_expected_hour_ganzhi(day_ganzhi: str, index: int) -> str:
    """独立于模块的实现：先按口诀查子时干，再顺数时支。"""
    zi = ZI_START[day_ganzhi[0]]
    return STEMS[(STEMS.index(zi[0]) + index) % 10] + BRANCHES[index]


class PythonFiveRatFormulaTests(unittest.TestCase):
    """纯 Python 参考实现：五鼠遁 + 时支索引 + 子初换日。"""

    def test_hour_index_table_and_label_boundaries(self):
        # 子 23:00–00:59；丑 01–02:59；…；亥 21–22:59（表格直写）
        expected = {
            0: 0, 1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 3, 7: 4, 8: 4, 9: 5, 10: 5, 11: 6,
            12: 6, 13: 7, 14: 7, 15: 8, 16: 8, 17: 9, 18: 9, 19: 10, 20: 10, 21: 11,
            22: 11, 23: 0,
        }
        for hour, idx in expected.items():
            self.assertEqual(jal.py_hour_index(hour), idx, "hour=%d" % hour)
            self.assertEqual(jal.py_hour_index(hour), ((hour + 1) // 2) % 12)
            self.assertEqual(BRANCHES[jal.py_hour_index(hour)], BRANCHES[idx])
        self.assertEqual(len(expected), 24)
        for idx, label in enumerate(LABELS):
            self.assertEqual(jal.py_hour_label(idx), label)
        # 23:00 与 00:00 同属子时，但由调用方按 23 点规则决定用哪一天的日柱
        self.assertEqual(jal.py_hour_index(23), jal.py_hour_index(0))

    def test_hour_index_rejects_bad_input(self):
        for bad in (-1, 24, 25, 100, 1.0, "11", None, True, False):
            with self.assertRaises(ValueError, msg=repr(bad)):
                jal.py_hour_index(bad)

    def test_wu_shu_dun_known_tables_all_day_stems(self):
        for stem, row in FULL_TABLES.items():
            day_gz = stem + BRANCHES[STEMS.index(stem) % 2]  # 同奇偶 → 合法日柱
            self.assertIn(day_gz, jal._GANZHI_60)
            want = row.split()
            got = [jal.py_hour_ganzhi(day_gz, i) for i in range(12)]
            self.assertEqual(got, want, day_gz)
            # 与独立公式（口诀查表 + 顺数）一致
            self.assertEqual(got, [pure_expected_hour_ganzhi(day_gz, i) for i in range(12)])
            # 首项：子时干与口诀一致
            self.assertEqual(got[0], ZI_START[stem])
        # 全部 60 个日柱 × 12 时辰：时支必等于 index，时干阴晴与支同阴阳；
        for day_gz in jal._GANZHI_60:
            for i in range(12):
                gz = jal.py_hour_ganzhi(day_gz, i)
                self.assertEqual(gz[1], BRANCHES[i])
                self.assertEqual(STEMS.index(gz[0]) % 2, i % 2, (day_gz, i, gz))
                self.assertEqual(gz, pure_expected_hour_ganzhi(day_gz, i))
        # 60 日干日支产生的时柱集合恰为六十甲子（不重不漏）
        produced = {jal.py_hour_ganzhi(d, i) for d in jal._GANZHI_60 for i in range(12)}
        self.assertEqual(produced, set(jal._GANZHI_60))
        self.assertEqual(len(produced), 60)

    def test_wu_shu_dun_anchors_for_2026_12_27_11_30(self):
        # 2026-12-27 为丙午年庚子月乙亥日；乙日午时（index 6）应为壬午，不是丙午/甲午。
        self.assertEqual(jal.py_day_ganzhi(2026, 12, 27), "乙亥")
        self.assertEqual(jal.py_hour_index(11), 6)
        self.assertEqual(jal.py_hour_label(6), "午时 · 11:00–12:59")
        self.assertEqual(jal.py_hour_ganzhi("乙亥", 6), "壬午")
        self.assertEqual(jal.py_hour_ganzhi("乙亥", 0), "丙子")
        self.assertEqual(jal.py_hour_ganzhi("乙亥", 11), "丁亥")
        # 相邻日 丙子日：子时戊子、午时甲午
        self.assertEqual(jal.py_day_ganzhi(2026, 12, 28), "丙子")
        self.assertEqual(jal.py_hour_ganzhi("丙子", 0), "戊子")
        self.assertEqual(jal.py_hour_ganzhi("丙子", 6), "甲午")
        # 已知参考日 2000-01-07 = 甲子日（甲子日甲子时）
        self.assertEqual(jal.py_day_ganzhi(2000, 1, 7), "甲子")
        self.assertEqual(jal.py_hour_ganzhi("甲子", 0), "甲子")

    def test_hour_ganzhi_rejects_bad_input(self):
        for bad_day in ("", "甲", "甲X", "子甲", "甲午甲", None, 123):
            with self.assertRaises(ValueError, msg=repr(bad_day)):
                jal.py_hour_ganzhi(bad_day, 0)
        for bad_idx in (-1, 12, 13, 1.0, "0", None, True):
            with self.assertRaises(ValueError, msg=repr(bad_idx)):
                jal.py_hour_ganzhi("乙亥", bad_idx)
        for bad in (-1, 12, 1.0, "0", None, True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                jal.py_hour_label(bad)


class PythonSiChuSwitchDayTests(unittest.TestCase):
    """子初换日：23:00–23:59 日柱取次日；00:00–00:59 属当日子初日。"""

    def block(self, y, m, d, hour):
        return jal.py_hour_block(y, m, d, hour)

    def test_five_boundaries_golden(self):
        # 2026-12-27（乙亥日）五个关键时刻
        b0030 = self.block(2026, 12, 27, 0)
        b1130 = self.block(2026, 12, 27, 11)
        b2259 = self.block(2026, 12, 27, 22)
        b2300 = self.block(2026, 12, 27, 23)
        for b, want in (
            (b0030, ("乙亥", "丙子", "子", 0), ),
            (b1130, ("乙亥", "壬午", "午", 6), ),
            (b2259, ("乙亥", "丁亥", "亥", 11), ),
            (b2300, ("丙子", "戊子", "子", 0), ),
        ):
            self.assertEqual((b["dayGanzhi"], b["hourGanzhi"], b["hourBranch"], b["hourIndex"]), want)
            self.assertEqual(b["hourLabel"], LABELS[b["hourIndex"]])
            self.assertEqual(len(b["hours"]), 12)
            self.assertEqual(set(b), {"dayGanzhi", "hourGanzhi", "hourBranch", "hourLabel",
                                      "hourIndex", "dayStart", "hours"})
        # 00:30 属当日（12-27）子初日：传统日仍乙亥，子时丙子，日起点 12-26 23:00
        self.assertEqual(b0030["dayStart"], "2026-12-26 23:00")
        self.assertEqual(b0030["hours"][0]["start"], "2026-12-26 23:00")
        self.assertEqual(b0030["hours"][0]["end"], "2026-12-27 00:59")
        # 22:59 仍是乙亥日亥时；23:00 起切入丙子日戊子时，日起点 12-27 23:00
        self.assertEqual(b2300["dayStart"], "2026-12-27 23:00")
        self.assertEqual(b2300["hours"][0]["start"], "2026-12-27 23:00")
        self.assertEqual(b2300["hours"][0]["end"], "2026-12-28 00:59")
        # 23:00 与 23:59 是同一时辰块（边界采样）；00:00 与 00:59 也共享 00:xx 块
        self.assertEqual(self.block(2026, 12, 27, 23), b2300)

    def test_23xx_equals_next_day_00xx_and_22xx_stays_today(self):
        # 12-27 23:xx 与 12-28 00:xx 是同一个传统日（丙子日）子时
        self.assertEqual(self.block(2026, 12, 27, 23), self.block(2026, 12, 28, 0))
        self.assertEqual(self.block(2026, 12, 28, 0)["dayGanzhi"], "丙子")
        # 12-26 23:xx 与 12-27 00:xx 是同一个传统日（乙亥日）子时
        self.assertEqual(self.block(2026, 12, 26, 23), self.block(2026, 12, 27, 0))
        self.assertEqual(self.block(2026, 12, 26, 23)["dayGanzhi"], "乙亥")
        # 12-28 11:xx：丙子日午时 = 甲午
        b = self.block(2026, 12, 28, 11)
        self.assertEqual((b["dayGanzhi"], b["hourGanzhi"], b["hourBranch"], b["hourIndex"]),
                         ("丙子", "甲午", "午", 6))
        self.assertEqual(b["dayStart"], "2026-12-27 23:00")
        # 反而 12-27 22:xx 仍是乙亥日，不是丙子日
        self.assertEqual(self.block(2026, 12, 27, 22)["dayGanzhi"], "乙亥")
        # 跨月/跨年：12-31 23:00 起为 2027-01-01 的传统日
        b_newyear = self.block(2026, 12, 31, 23)
        self.assertEqual(b_newyear["dayGanzhi"], jal.py_day_ganzhi(2027, 1, 1))
        self.assertEqual(b_newyear["dayGanzhi"], self.block(2027, 1, 1, 0)["dayGanzhi"])
        self.assertNotEqual(b_newyear["dayGanzhi"], jal.py_day_ganzhi(2026, 12, 31))
        self.assertEqual(b_newyear["dayStart"], "2026-12-31 23:00")
        self.assertEqual(b_newyear["hours"][0]["end"], "2027-01-01 00:59")

    def test_twelve_hours_order_start_labels_and_activation(self):
        # 11:30 → 午时，列表仍自子时 23:00 起顺排 12 项
        mid = self.block(2026, 12, 27, 11)
        hours = mid["hours"]
        self.assertEqual([h["index"] for h in hours], list(range(12)))
        self.assertEqual([h["branch"] for h in hours], list(BRANCHES))
        self.assertEqual([h["label"] for h in hours], LABELS)
        self.assertEqual([h["timeGanzhi"] for h in hours],
                         "丙子 丁丑 戊寅 己卯 庚辰 辛巳 壬午 癸未 甲申 乙酉 丙戌 丁亥".split())
        self.assertEqual([h["active"] for h in hours], [i == 6 for i in range(12)])
        for i, h in enumerate(hours):
            self.assertEqual(set(h), HOUR_ITEM_KEYS)
            self.assertEqual(h["dayGanzhi"], "乙亥")
            self.assertEqual(h["timeGanzhi"], pure_expected_hour_ganzhi("乙亥", i))
            self.assertEqual(h["timeGanzhi"], jal.py_hour_ganzhi("乙亥", i))
        self.assertEqual(hours[0]["start"], "2026-12-26 23:00")
        self.assertEqual(hours[0]["end"], "2026-12-27 00:59")
        self.assertEqual(hours[1]["start"], "2026-12-27 01:00")
        self.assertEqual(hours[1]["end"], "2026-12-27 02:59")
        self.assertEqual(hours[6]["start"], "2026-12-27 11:00")
        self.assertEqual(hours[6]["end"], "2026-12-27 12:59")
        self.assertEqual(hours[11]["start"], "2026-12-27 21:00")
        self.assertEqual(hours[11]["end"], "2026-12-27 22:59")

    def test_twelve_hours_at_00_30_and_23_30_use_traditional_day(self):
        # 00:30 → 乙亥日 子时；列表首项即当前时辰（active=0），起点在前一日 23:00
        early = self.block(2026, 12, 27, 0)
        self.assertEqual(early["dayGanzhi"], "乙亥")
        self.assertEqual([h["active"] for h in early["hours"]], [i == 0 for i in range(12)])
        self.assertEqual(early["hours"][0]["timeGanzhi"], "丙子")
        self.assertEqual(early["hours"][0]["start"], "2026-12-26 23:00")
        self.assertEqual(early["hours"][11]["end"], "2026-12-27 22:59")
        self.assertTrue(all(h["dayGanzhi"] == "乙亥" for h in early["hours"]))
        # 23:30 → 丙子日 子时；12 项日柱全部是丙子，首项 12-27 23:00 起
        late = self.block(2026, 12, 27, 23)
        self.assertEqual(late["dayGanzhi"], "丙子")
        self.assertEqual([h["active"] for h in late["hours"]], [i == 0 for i in range(12)])
        self.assertEqual([h["timeGanzhi"] for h in late["hours"]],
                         "戊子 己丑 庚寅 辛卯 壬辰 癸巳 甲午 乙未 丙申 丁酉 戊戌 己亥".split())
        self.assertTrue(all(h["dayGanzhi"] == "丙子" for h in late["hours"]))
        self.assertEqual(late["hours"][0]["start"], "2026-12-27 23:00")
        self.assertEqual(late["hours"][0]["end"], "2026-12-28 00:59")
        self.assertEqual(late["hours"][11]["start"], "2026-12-28 21:00")
        self.assertEqual(late["hours"][11]["end"], "2026-12-28 22:59")
        # 00:30 与 23:30 的 12 时辰列表不是同一套（日柱变了）
        self.assertNotEqual(early["hours"], late["hours"])

    def test_hour_block_rejects_bad_input(self):
        for bad in (-1, 24, 23.0, "23", None, True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                jal.py_hour_block(2026, 12, 27, bad)

    def test_hour_rule_and_disclaimer_text_meet_new_contract(self):
        self.assertIn("子初换日（23:00）", jal.HOUR_RULE)
        self.assertIn("23:00–23:59 属次日子时", jal.HOUR_RULE)
        self.assertIn("00:00–00:59 属当日子初", jal.HOUR_RULE)
        self.assertIn("不随时辰变化", jal.HOUR_RULE)
        self.assertIn("年柱以立春", jal.HOUR_RULE)
        self.assertIn("月柱按节令", jal.HOUR_RULE)
        self.assertIn("日柱与时柱按子初换日（23:00）", jal.DISCLAIMER)
        # 旧口径「只到日 / 无时柱」不许残留
        self.assertNotIn("仅到日", jal.DISCLAIMER + jal.HOUR_RULE)
        self.assertNotIn("无时柱", jal.DISCLAIMER + jal.HOUR_RULE)


@skip_without_node
class PublicHourPayloadTests(unittest.TestCase):
    """_public_today：旧日级字段兼容 + 时柱新字段 + 主签稳定。"""

    @classmethod
    def setUpClass(cls):
        cls.baseline = jal._public_today(jal.compute_day("2026-12-27"))

    def public_at(self, hhmm, date_text="2026-12-27"):
        raw = jal.compute_day(date_text, jal.DEFAULT_USER_ID, hhmm)
        return jal._public_today(raw)

    def test_day_level_public_payload_is_legacy_shape(self):
        p = self.baseline
        self.assertEqual(set(p), OLD_ROOT_KEYS)
        self.assertEqual(set(p["traditional"]), OLD_TRAD_KEYS)
        self.assertNotIn("asOf", p)
        for key in ("hourGanzhi", "hourBranch", "hourLabel", "hourRule", "hours",
                    "hourIndex", "dailyGanzhi"):
            self.assertNotIn(key, p["traditional"])
        self.assertEqual(p["date"], "2026-12-27")
        self.assertEqual(p["timezone"], "Asia/Shanghai")
        self.assertEqual(p["traditional"]["ganzhi"], {"year": "丙午", "month": "庚子", "day": "乙亥"})
        self.assertEqual(p["traditional"]["lunarDate"], "冬月十九")
        self.assertEqual(p["traditional"]["jianchu"], "闭")
        self.assertEqual(p["traditional"]["chongSha"], "冲蛇 煞西")
        self.assertEqual(p["jobAdvice"]["keyword"], "收束充电")
        self.assertIn("子初换日", p["disclaimer"])
        # 日级重复计算稳定（同一 date 两次调用逐字段相同）
        self.assertEqual(p, jal._public_today(jal.compute_day("2026-12-27")))

    def test_public_payload_at_five_boundaries(self):
        # hhmm → (traditional.ganzhi.day, hourIndex, hourBranch, hourGanzhi, hourLabel)
        cases = {
            "00:30": ("乙亥", 0, "子", "丙子", LABELS[0]),
            "11:30": ("乙亥", 6, "午", "壬午", LABELS[6]),
            "22:59": ("乙亥", 11, "亥", "丁亥", LABELS[11]),
            "23:00": ("丙子", 0, "子", "戊子", LABELS[0]),
            "23:59": ("丙子", 0, "子", "戊子", LABELS[0]),
        }
        for hhmm, (day_gz, idx, branch, hour_gz, label) in cases.items():
            with self.subTest(hhmm=hhmm):
                p = self.public_at(hhmm)
                t = p["traditional"]
                self.assertEqual(set(p), OLD_ROOT_KEYS | {"asOf"})
                self.assertEqual(p["asOf"], hhmm)
                self.assertEqual(set(t), OLD_TRAD_KEYS | HOUR_TRAD_EXTRA)
                self.assertEqual(t["hourIndex"], idx)
                self.assertEqual(t["hourBranch"], branch)
                self.assertEqual(t["hourGanzhi"], hour_gz)
                self.assertEqual(t["hourLabel"], label)
                self.assertEqual(t["hourRule"], jal.HOUR_RULE)
                # 传统日柱按子初换日；日级主签口径 dailyGanzhi 恒为 乙亥
                self.assertEqual(t["ganzhi"]["day"], day_gz)
                self.assertEqual(t["dailyGanzhi"], {"year": "丙午", "month": "庚子", "day": "乙亥"})
                self.assertEqual(t["ganzhi"]["year"], "丙午")
                self.assertEqual(t["ganzhi"]["month"], "庚子")
                # 12 项与独立 Python 闭式逐字段一致（含 active）
                expected = jal.py_hour_block(2026, 12, 27, int(hhmm[0:2]))
                self.assertEqual(len(t["hours"]), 12)
                self.assertEqual(t["hours"], expected["hours"])
                self.assertEqual([h["index"] for h in t["hours"] if h["active"]], [idx])
                for h in t["hours"]:
                    self.assertEqual(set(h), HOUR_ITEM_KEYS)
                    self.assertEqual(h["dayGanzhi"], day_gz)
                    self.assertEqual(h["timeGanzhi"], pure_expected_hour_ganzhi(day_gz, h["index"]))
                self.assertEqual(t["hours"][idx]["timeGanzhi"], hour_gz)
                self.assertEqual(t["hours"][idx]["dayGanzhi"], day_gz)
                # 旧日级内容（农历/建除/冲煞/节气/来源/引擎）不因时辰变
                for key in ("lunarDate", "solarTerm", "jianchu", "chongSha",
                            "monthBoundary", "source", "engine"):
                    self.assertEqual(t[key], self.baseline["traditional"][key], key)
                # 主签（今日求职签）完整逐字段等于日级基线
                self.assertEqual(p["jobAdvice"], self.baseline["jobAdvice"])
                self.assertEqual(p["disclaimer"], self.baseline["disclaimer"])
                self.assertEqual(p["schema"], self.baseline["schema"])
                self.assertEqual(p["date"], self.baseline["date"])
                self.assertEqual(p["timezone"], self.baseline["timezone"])

    def test_23xx_and_next_day_00xx_share_effective_day_pillar(self):
        late = self.public_at("23:59")
        nxt = self.public_at("00:30", "2026-12-28")
        lt, nt = late["traditional"], nxt["traditional"]
        self.assertEqual(lt["ganzhi"]["day"], "丙子")
        self.assertEqual(nt["ganzhi"]["day"], "丙子")
        # 时柱/有效日柱/十二时辰块完全一致；dailyGanzhi 仍各自跟日历日（主签口径）
        for key in ("ganzhi", "hourGanzhi", "hourBranch", "hourLabel",
                    "hourIndex", "hourRule", "hours"):
            self.assertEqual(lt[key], nt[key], key)
        self.assertEqual(lt["dailyGanzhi"]["day"], "乙亥")  # 12-27 主签日柱
        self.assertEqual(nt["dailyGanzhi"]["day"], "丙子")  # 12-28 主签日柱
        # 23:59（12-27）的时柱块 = 12-28 00:30 的时柱块（同一传统日子时）
        self.assertEqual(late["asOf"], "23:59")
        self.assertEqual(nxt["asOf"], "00:30")
        self.assertEqual(lt["hours"][0]["start"], "2026-12-27 23:00")
        self.assertEqual(nt["hours"][0]["start"], "2026-12-27 23:00")
        # 主签仍随日历日不同，不同日不要求相同
        self.assertEqual(late["date"], "2026-12-27")
        self.assertEqual(nxt["date"], "2026-12-28")
        # 23:00 与 22:59 同属 12-27：日柱/时柱不同、主签相同
        before = self.public_at("22:59")
        at = self.public_at("23:00")
        self.assertEqual(before["traditional"]["ganzhi"]["day"], "乙亥")
        self.assertEqual(at["traditional"]["ganzhi"]["day"], "丙子")
        self.assertNotEqual(before["traditional"]["hourGanzhi"], at["traditional"]["hourGanzhi"])
        self.assertEqual(before["jobAdvice"], at["jobAdvice"])

    def test_ai_whitelist_is_identical_at_every_hour_and_has_no_hour_data(self):
        wl0 = jal._whitelist_from_public(self.baseline)
        self.assertEqual(set(wl0), WHITELIST_KEYS)
        self.assertEqual(wl0["ganzhi"], {"year": "丙午", "month": "庚子", "day": "乙亥"})
        msg0 = jal.build_ai_messages(wl0)
        text0 = json.dumps(msg0, ensure_ascii=False)
        leaks = ("asOf", "hourGanzhi", "hourBranch", "hourLabel", "hourIndex", "hourRule",
                 "hours", "dailyGanzhi", "时柱", "子初", "23:00", "11:30", "00:30", "22:59",
                 "23:59", "戊子", "丙子", "壬午", "丁亥", "午时", "子时", "亥时")
        for hhmm in ("00:30", "11:30", "22:59", "23:00", "23:59"):
            with self.subTest(hhmm=hhmm):
                public = self.public_at(hhmm)
                wl = jal._whitelist_from_public(public)
                self.assertEqual(wl, wl0)  # 白名单逐字段相同，且日柱仍是乙亥
                self.assertEqual(set(wl), WHITELIST_KEYS)
                self.assertEqual(wl["ganzhi"]["day"], "乙亥")
                self.assertEqual(jal.build_ai_messages(wl), msg0)
                text = json.dumps(jal.build_ai_messages(wl), ensure_ascii=False)
                for token in leaks:
                    self.assertNotIn(token, text, "AI 输入泄漏 %r @ %s" % (token, hhmm))
        # 23:30 时公开页 traditional.ganzhi.day 已是丙子，但白名单仍取 dailyGanzhi=乙亥
        p2330 = self.public_at("23:30")
        self.assertEqual(p2330["traditional"]["ganzhi"]["day"], "丙子")
        self.assertEqual(jal._whitelist_from_public(p2330)["ganzhi"]["day"], "乙亥")
        self.assertEqual(jal._whitelist_from_public(p2330), wl0)
        # 原始日期/农历月日/冲煞也不能进 AI 输入（keyword 是允许的白话当天主签）
        for token in ("2026-12-27", "冬月十九", "冲蛇"):
            self.assertNotIn(token, text0, token)
        self.assertIn("收束充电", text0)

    def test_whitelist_falls_back_to_ganzhi_without_daily_field(self):
        # 旧 fixture/旧载荷没有 dailyGanzhi → 回退 ganzhi（兼容）
        legacy = copy.deepcopy(self.baseline)
        self.assertNotIn("dailyGanzhi", legacy["traditional"])
        wl = jal._whitelist_from_public(legacy)
        self.assertEqual(wl["ganzhi"], {"year": "丙午", "month": "庚子", "day": "乙亥"})
        # 有 hourly 字段但没有 dailyGanzhi 时也按 ganzhi 回退（不 KeyError）
        odd = copy.deepcopy(legacy)
        odd["traditional"].update({"hourGanzhi": "戊子", "hours": [], "hourRule": jal.HOUR_RULE})
        odd["asOf"] = "23:30"
        self.assertEqual(jal._whitelist_from_public(odd)["ganzhi"]["day"], "乙亥")

    def test_compute_day_hhmm_validation_and_opt_in(self):
        raw = jal.compute_day("2026-12-27", jal.DEFAULT_USER_ID, "11:30")
        self.assertEqual(raw["hour"]["asOf"], "11:30")
        raw_none = jal.compute_day("2026-12-27")
        self.assertNotIn("hour", raw_none)
        raw_0000 = jal.compute_day("2026-12-27", hhmm="00:00")
        raw_2359 = jal.compute_day("2026-12-27", hhmm="23:59")
        self.assertEqual(raw_0000["hour"]["hourGanzhi"], "丙子")
        self.assertEqual(raw_2359["hour"]["hourGanzhi"], "戊子")
        for bad in ("24:00", "9:30", "11:60", "11:3", "11:30:00", "1130", " 11:30", "11:30 ", "ab:cd"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                jal.compute_day("2026-12-27", hhmm=bad)
        for bad in ("2026-02-30", "2026-13-01", "2026-1-1", ""):
            with self.assertRaises(ValueError, msg=repr(bad)):
                jal.compute_day(bad, hhmm="11:30")

    def test_tampered_hour_block_is_rejected_by_python_crosscheck(self):
        raw = jal.compute_day("2026-12-27", jal.DEFAULT_USER_ID, "11:30")
        jal._validate_hour_block(raw, 2026, 12, 27, "11:30")  # 未篡改：静默通过
        tampered = copy.deepcopy(raw)
        tampered["hour"]["hourGanzhi"] = "甲午"
        with self.assertRaises(jal.AlmanacUnavailable):
            jal._validate_hour_block(tampered, 2026, 12, 27, "11:30")
        tampered = copy.deepcopy(raw)
        tampered["hour"]["hours"][6]["timeGanzhi"] = "丙午"
        with self.assertRaises(jal.AlmanacUnavailable):
            jal._validate_hour_block(tampered, 2026, 12, 27, "11:30")
        tampered = copy.deepcopy(raw)
        tampered["hour"]["hours"][0]["active"] = True
        tampered["hour"]["hours"][6]["active"] = False
        with self.assertRaises(jal.AlmanacUnavailable):
            jal._validate_hour_block(tampered, 2026, 12, 27, "11:30")
        tampered = copy.deepcopy(raw)
        tampered["hour"]["hours"] = tampered["hour"]["hours"][:11]
        with self.assertRaises(jal.AlmanacUnavailable):
            jal._validate_hour_block(tampered, 2026, 12, 27, "11:30")
        tampered = copy.deepcopy(raw)
        tampered["hour"]["asOf"] = "11:31"
        with self.assertRaises(jal.AlmanacUnavailable):
            jal._validate_hour_block(tampered, 2026, 12, 27, "11:30")
        tampered = copy.deepcopy(raw)
        tampered["hour"]["dayGanzhi"] = "乙亥"  # 11:30 本该乙亥，但换 23:00 后的应得丙子
        tampered["hour"]["dayStart"] = "2026-12-26 23:00"
        # 同字段自洽但 hhmm=23:00 下应为丙子/戊子 → 被拒
        with self.assertRaises(jal.AlmanacUnavailable):
            jal._validate_hour_block(tampered, 2026, 12, 27, "23:00")


@skip_without_node
class TodayApiHourTests(unittest.TestCase):
    """api_today(now=...) / api_interpret：时区、边界、主签稳定、AI 调用边界。"""

    # (上海本地 HH:MM, 对应 UTC now, hourIndex, hourBranch, hourGanzhi, 传统日柱)
    CASES = [
        ("00:30", utc(2026, 12, 26, 16, 30), 0, "子", "丙子", "乙亥"),
        ("11:30", utc(2026, 12, 27, 3, 30), 6, "午", "壬午", "乙亥"),
        ("22:59", utc(2026, 12, 27, 14, 59), 11, "亥", "丁亥", "乙亥"),
        ("23:00", utc(2026, 12, 27, 15, 0), 0, "子", "戊子", "丙子"),
        ("23:59", utc(2026, 12, 27, 15, 59), 0, "子", "戊子", "丙子"),
    ]

    @classmethod
    def setUpClass(cls):
        cls.baseline = jal._public_today(jal.compute_day("2026-12-27"))
        cls.responses = []
        for hhmm, now, idx, branch, hour_gz, day_gz in cls.CASES:
            status, payload = jal.api_today(now=now)
            cls.responses.append((hhmm, status, payload))

    def test_api_today_boundaries_injectable_utc(self):
        self.assertEqual(len(self.responses), 5)
        for (hhmm, status, payload), (_, now, idx, branch, hour_gz, day_gz) in zip(
                self.responses, self.CASES):
            with self.subTest(hhmm=hhmm, now=now.isoformat()):
                self.assertEqual(status, 200)
                self.assertEqual(payload.get("ok"), True)
                self.assertEqual(payload["date"], "2026-12-27")
                self.assertEqual(payload["timezone"], "Asia/Shanghai")
                self.assertEqual(payload["asOf"], hhmm)
                self.assertEqual(set(payload), OLD_ROOT_KEYS | {"asOf"})
                t = payload["traditional"]
                self.assertEqual(set(t), OLD_TRAD_KEYS | HOUR_TRAD_EXTRA)
                self.assertEqual(t["hourIndex"], idx)
                self.assertEqual(t["hourBranch"], branch)
                self.assertEqual(t["hourLabel"], LABELS[idx])
                self.assertEqual(t["hourGanzhi"], hour_gz)
                self.assertEqual(t["hourRule"], jal.HOUR_RULE)
                self.assertEqual(t["ganzhi"]["day"], day_gz)
                self.assertEqual(t["dailyGanzhi"], {"year": "丙午", "month": "庚子", "day": "乙亥"})
                self.assertEqual([h["index"] for h in t["hours"] if h["active"]], [idx])
                self.assertEqual(len(t["hours"]), 12)
                # 与 Python 独立闭式逐项一致
                self.assertEqual(t["hours"], jal.py_hour_block(2026, 12, 27, int(hhmm[0:2]))["hours"])
                # 主签按日固定：5 个时刻 jobAdvice 完整相同（含版本/关键词/宜/忌/行动/注）
                self.assertEqual(payload["jobAdvice"], self.baseline["jobAdvice"])
                self.assertEqual(payload["jobAdvice"], self.responses[0][2]["jobAdvice"])
                self.assertEqual(payload["disclaimer"], self.baseline["disclaimer"])
                # 日级字段（农历/建除/冲煞/年月柱）不随时辰变
                for key in ("lunarDate", "solarTerm", "jianchu", "chongSha",
                            "monthBoundary", "source", "engine"):
                    self.assertEqual(t[key], self.baseline["traditional"][key], key)
                self.assertEqual(t["ganzhi"]["year"], self.baseline["traditional"]["ganzhi"]["year"])
                self.assertEqual(t["ganzhi"]["month"], self.baseline["traditional"]["ganzhi"]["month"])

    def test_api_today_naive_now_is_utc_and_shanghai_conversion(self):
        # now 为 naive → 文档约定按 UTC；2026-12-27 11:30 UTC = 上海 19:30（戌时）
        status, payload = jal.api_today(now=dt.datetime(2026, 12, 27, 11, 30))
        self.assertEqual(status, 200)
        self.assertEqual(payload["date"], "2026-12-27")
        self.assertEqual(payload["asOf"], "19:30")
        self.assertEqual(payload["traditional"]["hourIndex"], 10)
        self.assertEqual(payload["traditional"]["hourBranch"], "戌")
        self.assertEqual(payload["traditional"]["hourGanzhi"], "丙戌")
        self.assertEqual(payload["traditional"]["ganzhi"]["day"], "乙亥")

    def test_api_today_main_sign_stable_across_whole_day(self):
        # 同一天 00:00～23:59：主签 7 个字段任意时刻完全一致，关键词/宜忌不变
        baseline_adv = self.baseline["jobAdvice"]
        for hhmm, now, *_ in self.CASES:
            _, payload = jal.api_today(now=now)
            self.assertEqual(payload["jobAdvice"], baseline_adv, hhmm)
            self.assertEqual(payload["jobAdvice"]["keyword"], "收束充电")
            self.assertEqual(payload["jobAdvice"]["note"], jal.ADVICE_NOTE)
        # 23:00 前日柱=主签日柱；23:00 后只 traditional.ganzhi.day 换次日，主签不变
        _, p_mid = jal.api_today(now=self.CASES[1][1])
        _, p_late = jal.api_today(now=self.CASES[3][1])
        self.assertEqual(p_mid["traditional"]["ganzhi"]["day"], "乙亥")
        self.assertEqual(p_mid["traditional"]["dailyGanzhi"]["day"], "乙亥")
        self.assertEqual(p_late["traditional"]["ganzhi"]["day"], "丙子")
        self.assertEqual(p_late["traditional"]["dailyGanzhi"]["day"], "乙亥")
        self.assertEqual(p_mid["jobAdvice"], p_late["jobAdvice"])

    def test_api_interpret_contract_unchanged_and_hour_body_rejected(self):
        # 旧 body 只接受 {"date"}；任何 hour 字段都 400，不进入 AI
        with mock.patch.object(jal, "_resolve_ai", side_effect=AssertionError("不得调用 AI")):
            for bad in ({"date": "2026-12-27", "hour": "11:30"},
                        {"date": "2026-12-27", "hhmm": "11:30"},
                        {"date": "2026-12-27", "hourGanzhi": "壬午"},
                        {"date": "2026-12-27", "asOf": "11:30"},
                        {"date": "2026-12-27", "hours": []}):
                status, payload = jal.api_interpret(bad, now=self.CASES[1][1])
                self.assertEqual(status, 400, bad)
                self.assertEqual(payload["ok"], False)
            # body 完全没变：旧合法 body 正常走（AI 不可用则本地兜底），不因新增时辰而变
            with mock.patch.object(jal, "AI_CALLER", None), \
                 mock.patch.object(jal, "_resolve_ai", return_value=None):
                s1, p1 = jal.api_interpret({"date": "2026-12-27"}, now=self.CASES[1][1])
                s2, p2 = jal.api_interpret({"date": "2026-12-27"}, now=self.CASES[3][1])
                self.assertEqual((s1, s2), (200, 200))
                self.assertEqual(p1, p2)  # 23:00 前后主签白话完全相同
                self.assertEqual(p1["date"], "2026-12-27")
                self.assertEqual(p1["usedAi"], False)
                for token in ("hour", "asOf", "时柱", "hours", "hourGanzhi"):
                    self.assertNotIn(token, json.dumps(p1, ensure_ascii=False))

    def test_artifacts_for_report_are_serializable_and_expected_sample(self):
        # 11:30 样例（报告/前端契约用）
        _, p = jal.api_today(now=self.CASES[1][1])
        t = p["traditional"]
        self.assertEqual(t["hourGanzhi"], "壬午")
        self.assertEqual(t["hourLabel"], "午时 · 11:00–12:59")
        self.assertEqual(t["hours"][6]["label"], "午时 · 11:00–12:59")
        self.assertEqual(t["hours"][6]["timeGanzhi"], "壬午")
        self.assertEqual(t["hours"][0]["label"], "子时 · 23:00–00:59")
        self.assertEqual(t["hourRule"], jal.HOUR_RULE)
        self.assertEqual(p["asOf"], "11:30")
        json.dumps(p, ensure_ascii=False)  # 必须可 JSON 序列化


if __name__ == "__main__":
    unittest.main()
