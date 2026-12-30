#!/usr/bin/env python3
"""oracle_bazi_ziwei 引擎（八字 / 紫微）金标 + 边界 + 非法输入 + 独立公式复核。

标准库 unittest。全隔离：只读合成输入向量、临时文件，不读写真实 data/ 与 profile/；
不联网、不启 server。Node 运行时定位顺序：JOBKIT_NODE → PATH 中的 node → 受信 DSH
primary-runtime 绝对路径；找不到则整组 skip。

金标值全部来自研究副本 REPORT（lunar-javascript@1.7.8 / iztro@2.7.1 锁版），
真太阳时用例额外用 Python 独立实现公式复核，不依赖被测模块自身结论。
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "oracle_bazi_ziwei.js"

# 受信 Node 绝对路径候选（顺序：真实 node 在前，wrapper 在后）。
_TRUSTED_NODE_CANDIDATES = (
    os.path.expanduser("~/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin/node"),
    "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/primary-runtime/dependencies/node/bin/node",
    "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/bin/node",
)


def locate_node(env=None) -> str | None:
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


def skip_without_node(test):
    return unittest.skipUnless(
        NODE is not None and ENGINE.is_file(), "本机无可用 Node 或引擎文件缺失"
    )(test)


def run(module: str, payload: dict) -> dict:
    """调用 `node oracle_bazi_ziwei.js <module>`，stdin 传入 JSON，返回解析后的 dict。"""
    proc = subprocess.run(
        [NODE, str(ENGINE), module],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=30,
    )
    return json.loads(proc.stdout)


def run_raw(module: str, raw: str) -> dict:
    proc = subprocess.run(
        [NODE, str(ENGINE), module],
        input=raw,
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=30,
    )
    return json.loads(proc.stdout)


# ---------------------------------------------------------------------------
# 独立真太阳时公式（Python 侧复核，不依赖被测模块）
# ---------------------------------------------------------------------------


def _eot_minutes(y: int, m: int, d: int) -> float:
    n = (dt.date(y, m, d) - dt.date(y, 1, 1)).days + 1
    b = 2 * math.pi / 365 * (n - 81)
    return 9.87 * math.sin(2 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)


def _js_round(x: float) -> int:
    """复刻 JS Math.round（四舍五入远离零）。"""
    if x >= 0:
        return int(math.floor(x + 0.5))
    return -int(math.floor(-x + 0.5))


def _true_solar(y, m, d, hour, minute, lon):
    eot = _eot_minutes(y, m, d)
    offset = 4 * (lon - 120) + eot
    total = _js_round(hour * 60 + minute + offset)
    day_off = total // 1440
    mins = total - day_off * 1440
    base = dt.datetime(y, m, d) + dt.timedelta(days=day_off)
    return base.replace(hour=mins // 60, minute=mins % 60), eot, offset


# ---------------------------------------------------------------------------
# 八字
# ---------------------------------------------------------------------------


class BaziGoldenTests(unittest.TestCase):
    @skip_without_node
    def test_2000_08_16_female_full_board(self):
        r = run("bazi", {"year": 2000, "month": 8, "day": 16, "hour": 2, "minute": 0,
                         "calendar": "solar", "gender": "female", "zi_mode": "zichu"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["module"], "bazi")
        self.assertEqual(r["engine"], {"name": "lunar-javascript", "version": "1.7.8"})
        b = r["board"]
        self.assertEqual(b["ganzhi"], {"year": "庚辰", "month": "甲申", "day": "丙午", "time": "己丑"})
        self.assertEqual(b["tai_yuan"], "乙亥")
        self.assertEqual(b["tai_xi"], "辛未")
        self.assertEqual(b["ming_gong"], "甲申")
        self.assertEqual(b["shen_gong"], "丙戌")
        self.assertEqual(b["day_master"], "丙")
        self.assertEqual(b["day_master_element"], "火")
        # 大运：女命逆行
        self.assertFalse(b["yun"]["forward"])
        self.assertEqual(b["yun"]["start_text"], "2年10月0日0时")
        self.assertEqual(b["yun"]["start_solar"], "2003-06-16 02:00:00")
        self.assertGreaterEqual(len(b["yun"]["list"]), 8)
        # 喜用神：固定扶抑启发式
        self.assertIn("扶抑", b["favorable"]["method"])
        self.assertEqual(b["favorable"]["verdict"], "身弱")
        self.assertEqual(b["favorable"]["elements"], ["木", "火"])
        self.assertEqual(b["favorable"]["ten_gods"], ["印", "比劫"])
        self.assertIn("子初换日·23:00", r["rule_tags"])
        self.assertIn("年柱立春", r["rule_tags"])
        self.assertIn("月柱节令", r["rule_tags"])

    @skip_without_node
    def test_2000_08_16_male_yun_forward(self):
        r = run("bazi", {"year": 2000, "month": 8, "day": 16, "hour": 2, "minute": 0,
                         "calendar": "solar", "gender": "male"})
        self.assertTrue(r["ok"], r)
        b = r["board"]
        self.assertTrue(b["yun"]["forward"])
        self.assertEqual(b["yun"]["start_text"], "7年6月10日0时")
        self.assertEqual(b["yun"]["start_solar"], "2008-02-26 02:00:00")


class BaziZiModeBoundaryTests(unittest.TestCase):
    """子初换日(23:00) vs 晚子时(24:00) 的日时柱差异。"""

    def _gz(self, y, m, d, h, mi, zm):
        r = run("bazi", {"year": y, "month": m, "day": d, "hour": h, "minute": mi,
                         "calendar": "solar", "gender": "female", "zi_mode": zm})
        self.assertTrue(r["ok"], r)
        return r["board"]["ganzhi"]

    @skip_without_node
    def test_2024_02_10_day_time_pillars(self):
        # 22:30 未到子时
        g = self._gz(2024, 2, 10, 22, 30, "zichu")
        self.assertEqual((g["day"], g["time"]), ("甲辰", "乙亥"))
        # 23:00 zichu：日柱换日
        g = self._gz(2024, 2, 10, 23, 0, "zichu")
        self.assertEqual((g["day"], g["time"]), ("乙巳", "丙子"))
        # 23:30 / 23:59 同 23:00
        self.assertEqual(self._gz(2024, 2, 10, 23, 30, "zichu"), g)
        self.assertEqual(self._gz(2024, 2, 10, 23, 59, "zichu"), g)
        # 23:00 wanzi：日柱不换，时柱同
        g2 = self._gz(2024, 2, 10, 23, 0, "wanzi")
        self.assertEqual((g2["day"], g2["time"]), ("甲辰", "丙子"))
        # 次日 00:00：两口径一致，已换日
        for zm in ("zichu", "wanzi"):
            g3 = self._gz(2024, 2, 11, 0, 0, zm)
            self.assertEqual((g3["day"], g3["time"]), ("乙巳", "丙子"))

    @skip_without_node
    def test_2024_lichun_minute_boundary(self):
        # 立春 2024-02-04 16:27:07；分钟粒度下 16:27:00 仍在节前。
        for mi, exp in ((26, ("癸卯", "乙丑")), (27, ("癸卯", "乙丑")), (28, ("甲辰", "丙寅"))):
            r = run("bazi", {"year": 2024, "month": 2, "day": 4, "hour": 16, "minute": mi,
                             "calendar": "solar", "gender": "male"})
            self.assertTrue(r["ok"], r)
            g = r["board"]["ganzhi"]
            self.assertEqual((g["year"], g["month"]), exp, f"16:{mi}")


class BaziLunarTests(unittest.TestCase):
    @skip_without_node
    def test_2023_leap_month_2(self):
        r = run("bazi", {"year": 2023, "month": -2, "day": 15, "hour": 8, "minute": 0,
                         "calendar": "lunar", "gender": "male"})
        self.assertTrue(r["ok"], r)
        b = r["board"]
        self.assertEqual(b["lunar"], "二〇二三年闰二月十五")
        self.assertEqual(b["ganzhi"], {"year": "癸卯", "month": "乙卯", "day": "癸巳", "time": "丙辰"})
        self.assertTrue(any("闰" in w for w in r["warnings"]))


class BaziTrueSolarTests(unittest.TestCase):
    @skip_without_node
    def test_urumqi_cross_day(self):
        # 乌鲁木齐 87.6°E：经度时差约 -129.6 分，2000-08-16 02:00 民用 → 08-15 23:47 真太阳时，跨日并跨 23 点。
        r = run("bazi", {"year": 2000, "month": 8, "day": 16, "hour": 2, "minute": 0,
                         "calendar": "solar", "gender": "male",
                         "true_solar_time": True, "longitude": 87.6})
        self.assertTrue(r["ok"], r)
        b = r["board"]
        self.assertEqual(b["civil_datetime"], "2000-08-16 02:00")
        self.assertEqual(b["adjusted_datetime"], "2000-08-15 23:47")
        self.assertEqual(b["true_solar_time"], True)
        self.assertEqual(b["longitude"], 87.6)
        # 子初换日：23:47 已归次日 丙午，子时五鼠遁从丙起 → 戊子
        self.assertEqual(b["ganzhi"], {"year": "庚辰", "month": "甲申", "day": "丙午", "time": "戊子"})
        self.assertIn("真太阳时", r["rule_tags"])
        self.assertTrue(any("跨" in w for w in r["warnings"]))
        # Python 独立复核公式与结果
        adj, eot, offset = _true_solar(2000, 8, 16, 2, 0, 87.6)
        self.assertEqual(adj.strftime("%Y-%m-%d %H:%M"), "2000-08-15 23:47")
        self.assertAlmostEqual(eot, -3.75, delta=0.02)
        self.assertAlmostEqual(offset, -133.35, delta=0.02)

    @skip_without_node
    def test_urumqi_same_day(self):
        # 上海 121.47°E，正午：跨时不跨日，公式记录于 meta/board。
        r = run("bazi", {"year": 2000, "month": 8, "day": 16, "hour": 12, "minute": 0,
                         "calendar": "solar", "gender": "female",
                         "true_solar_time": True, "longitude": 121.47})
        self.assertTrue(r["ok"], r)
        b = r["board"]
        self.assertEqual(b["civil_datetime"], "2000-08-16 12:00")
        # 经度 +1.47° ≈ +5.88 分 + 均时差 ≈ -3.75 → 约 12:02
        self.assertEqual(b["adjusted_datetime"], "2000-08-16 12:02")
        adj, eot, offset = _true_solar(2000, 8, 16, 12, 0, 121.47)
        self.assertEqual(adj.strftime("%Y-%m-%d %H:%M"), "2000-08-16 12:02")

    @skip_without_node
    def test_lunar_true_solar_chain(self):
        # 农历输入先转公历再校正；2000 年七月十七 = 2000-08-16。
        r = run("bazi", {"year": 2000, "month": 7, "day": 17, "hour": 2, "minute": 0,
                         "calendar": "lunar", "gender": "male",
                         "true_solar_time": True, "longitude": 87.6})
        self.assertTrue(r["ok"], r)
        b = r["board"]
        self.assertEqual(b["civil_datetime"], "2000-08-16 02:00")
        self.assertEqual(b["adjusted_datetime"], "2000-08-15 23:47")


class BaziInvalidInputTests(unittest.TestCase):
    @skip_without_node
    def test_rejections(self):
        cases = [
            ({"year": 2023, "month": 2, "day": 30, "hour": 8, "minute": 0, "calendar": "solar", "gender": "male"},
             "invalid-date"),
            ({"year": 2023, "month": -2, "day": 30, "hour": 8, "minute": 0, "calendar": "lunar", "gender": "male"},
             "invalid-date"),
            ({"year": 2000, "month": 8, "day": 16, "hour": 24, "minute": 0, "calendar": "solar", "gender": "male"},
             "invalid-hour"),
            ({"year": 2000, "month": 8, "day": 16, "hour": 2, "minute": 60, "calendar": "solar", "gender": "male"},
             "invalid-minute"),
            ({"year": 2000, "month": 8, "day": 16, "hour": 2, "minute": 0, "calendar": "solar"},
             "invalid-gender"),
            ({"year": 1899, "month": 8, "day": 16, "hour": 2, "minute": 0, "calendar": "solar", "gender": "male"},
             "year-out-of-range"),
            ({"year": 2101, "month": 8, "day": 16, "hour": 2, "minute": 0, "calendar": "solar", "gender": "male"},
             "year-out-of-range"),
            ({"year": 2000, "month": 8, "day": 16, "hour": 2, "minute": 0, "calendar": "solar",
              "gender": "male", "is_leap_month": True}, "invalid-leap-month"),
            ({"year": 2000, "month": 8, "day": 16, "hour": 2, "minute": 0, "calendar": "solar",
              "gender": "male", "true_solar_time": True}, "true-solar-time-requires-longitude"),
            ({"year": 2000, "month": 8, "day": 16, "hour": 2, "minute": 0, "calendar": "solar",
              "gender": "male", "zi_mode": "bad"}, "invalid-zi-mode"),
            ({"year": 2000, "month": 8, "day": 16, "hour": 2, "minute": 0, "calendar": "solar",
              "gender": "male", "longitude": 200}, "invalid-longitude"),
            ({"year": 2000, "month": 8, "day": 16, "hour": 2, "minute": 0, "calendar": "solar",
              "gender": "male", "true_solar_time": True, "longitude": 200}, "invalid-longitude"),
        ]
        for payload, code in cases:
            r = run("bazi", payload)
            self.assertFalse(r["ok"], payload)
            self.assertEqual(r["code"], code, payload)
            self.assertTrue(r["error"], payload)

    @skip_without_node
    def test_bad_json(self):
        r = run_raw("bazi", "not json at all")
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], "bad-json")
        self.assertTrue(r["error"])

    @skip_without_node
    def test_non_integer_fields(self):
        r = run("bazi", {"year": 2000.5, "month": 8, "day": 16, "hour": 2, "minute": 0,
                         "calendar": "solar", "gender": "male"})
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], "invalid-year")


# ---------------------------------------------------------------------------
# 紫微
# ---------------------------------------------------------------------------


class ZiweiGoldenTests(unittest.TestCase):
    @skip_without_node
    def test_2000_08_16_female_t1(self):
        r = run("ziwei", {"year": 2000, "month": 8, "day": 16, "hour": 2, "minute": 0,
                          "calendar": "solar", "gender": "female"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["module"], "ziwei")
        self.assertEqual(r["engine"], {"name": "iztro", "version": "2.7.1"})
        b = r["board"]
        self.assertEqual(b["chinese_date"], "庚辰 甲申 丙午 己丑")
        self.assertEqual(b["time_index"], 1)  # 02:00 → 丑时，不是 2
        self.assertEqual(b["time"], "丑时")
        self.assertEqual(b["time_range"], "01:00~03:00")
        self.assertEqual(b["soul_palace_branch"], "未")
        self.assertEqual(b["body_palace_branch"], "酉")
        self.assertEqual(b["soul"], "武曲")
        self.assertEqual(b["body"], "文昌")
        self.assertEqual(b["five_elements_class"], "木三局")
        self.assertEqual(b["zodiac"], "龙")
        self.assertEqual(b["sign"], "狮子座")
        self.assertEqual(b["year_yin_yang"], "阳年")
        self.assertEqual(b["mutagens"], [
            {"star": "太阳", "mutagen": "禄"},
            {"star": "武曲", "mutagen": "权"},
            {"star": "太阴", "mutagen": "科"},
            {"star": "天同", "mutagen": "忌"},
        ])
        self.assertEqual(len(b["palaces"]), 12)
        self.assertGreaterEqual(len(b["decadal_list"]), 10)
        # 命宫 / 身宫 / 来因宫 落位
        by_branch = {p["earthly_branch"]: p for p in b["palaces"]}
        self.assertTrue(by_branch["未"]["is_soul_palace"])
        self.assertTrue(by_branch["酉"]["is_body_palace"])
        self.assertTrue(any(p["is_original_palace"] and p["earthly_branch"] == "辰" for p in b["palaces"]))
        # 流派标签
        tags = r["rule_tags"]
        self.assertIn("iztro default 通行版", tags)
        self.assertIn("fixLeap=true", tags)
        self.assertTrue(any("dayDivide=forward" in t for t in tags))
        self.assertEqual(b["year_divide"], "normal")
        self.assertEqual(b["horoscope_divide"], "normal")
        self.assertEqual(b["algorithm"], "default")

    @skip_without_node
    def test_time_index_mapping(self):
        # iztro TIME_RANGE：0=早子(00)、1=丑(01-02)、…、11=亥(21-22)、12=晚子(23)。
        for hour, expected in ((0, 0), (1, 1), (2, 1), (3, 2), (12, 6), (21, 11), (22, 11), (23, 12)):
            r = run("ziwei", {"year": 2000, "month": 8, "day": 16, "hour": hour, "minute": 0,
                              "calendar": "solar", "gender": "female"})
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["board"]["time_index"], expected, f"hour={hour}")

    @skip_without_node
    def test_lunar_leap_month(self):
        r = run("ziwei", {"year": 2023, "month": -2, "day": 15, "hour": 10, "minute": 30,
                          "calendar": "lunar", "is_leap_month": True, "gender": "male"})
        self.assertTrue(r["ok"], r)
        b = r["board"]
        self.assertEqual(b["lunar_date"], "二〇二三年闰二月十五")
        self.assertEqual(b["time_index"], 5)  # 10:30 → 巳时(09-10) → floor(11/2)=5
        self.assertTrue(any("闰" in w for w in r["warnings"]))

    @skip_without_node
    def test_invalid_gender(self):
        r = run("ziwei", {"year": 2000, "month": 8, "day": 16, "hour": 2, "minute": 0,
                          "calendar": "solar", "gender": "x"})
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], "invalid-gender")


if __name__ == "__main__":
    unittest.main(verbosity=2)
