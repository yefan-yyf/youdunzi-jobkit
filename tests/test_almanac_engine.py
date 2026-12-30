#!/usr/bin/env python3
"""今日求职黄历：时间边界 / 独立公式 / 引擎金标 / 全量对拍 / 运行时定位 / 只读 GET。

标准库 unittest；全隔离、无真实网络；HTTP 只在 127.0.0.1 临时端口启一个进程内 server。
不读取、不修改真实 data/ 内容；TZ 相关用例通过子进程注入 TZ 验证与宿主时区无关。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import http.client
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit  # noqa: E402
import jobkit_almanac as jal  # noqa: E402

NODE = jal.locate_node()
ENGINE = ROOT / "almanac_engine.js"
VENDOR = ROOT / "vendor" / "lunar-javascript"
DATA = ROOT / "data"
PROFILE = ROOT / "profile"

FIXED_NOW = dt.datetime(2026, 12, 27, 2, 0, 0, tzinfo=dt.timezone.utc)  # 上海 2026-12-27 10:00
FIXED_DATE = "2026-12-27"


def skip_without_node(test):
    return unittest.skipUnless(NODE is not None, "本机无可用 Node 运行时（locate_node() is None）")(test)


def snapshot_tree(root: Path) -> dict:
    """文件内容 + mtime 快照，用于证明 GET 只读（忽略 __pycache__）。"""
    out = {}
    if not root.exists():
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for name in sorted(filenames):
            if name.endswith(".pyc"):
                continue
            p = Path(dirpath) / name
            rel = str(p.relative_to(root))
            if p.is_symlink():
                out[rel] = ("link", os.readlink(p))
                continue
            st = p.stat()
            out[rel] = (st.st_size, st.st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
    return out


def run_engine(*args: str, timeout: int = 30) -> dict:
    if NODE is None:
        raise unittest.SkipTest("本机无可用 Node 运行时")
    cp = subprocess.run([NODE, str(ENGINE), *args], cwd=str(ROOT), capture_output=True,
                        text=True, encoding="utf-8", timeout=timeout)
    if cp.returncode != 0:
        raise AssertionError("engine %s 失败 rc=%s stderr=%s" % (args, cp.returncode, cp.stderr[-800:]))
    return json.loads(cp.stdout)


def ref_time_ganzhi(date: str, hour: int) -> str:
    """独立五鼠遁参考：23 点按次日日干，其余按当日日干；不调用任何 JS。"""
    y, m, d = [int(x) for x in date.split("-")]
    if hour == 23:
        nxt = dt.date(y, m, d) + dt.timedelta(days=1)
        y, m, d = nxt.year, nxt.month, nxt.day
    day_gz = jal.py_day_ganzhi(y, m, d)
    base = jal.STEMS.index(day_gz[0])
    branch_idx = ((hour + 1) // 2) % 12
    return jal.STEMS[(base * 2 + branch_idx) % 10] + jal.BRANCHES[branch_idx]


# ---------------------------------------------------------------------------
# 1. 上海业务日期的时区边界（独立于宿主 TZ）
# ---------------------------------------------------------------------------
class ShanghaiTimeTests(unittest.TestCase):
    def test_midnight_uses_utc_plus_8_not_utc_or_host(self):
        cases = [
            (dt.datetime(2026, 12, 26, 15, 59, 59, tzinfo=dt.timezone.utc), "2026-12-26"),
            (dt.datetime(2026, 12, 26, 16, 0, 0, tzinfo=dt.timezone.utc), "2026-12-27"),
            (dt.datetime(2026, 12, 27, 15, 59, 59, tzinfo=dt.timezone.utc), "2026-12-27"),
            (dt.datetime(2026, 12, 27, 16, 0, 0, tzinfo=dt.timezone.utc), "2026-12-28"),
            # UTC+8 直给的边界
            (dt.datetime(2026, 12, 27, 0, 0, 0, tzinfo=dt.timezone(dt.timedelta(hours=8))), "2026-12-27"),
            (dt.datetime(2026, 12, 27, 23, 59, 59, tzinfo=dt.timezone(dt.timedelta(hours=8))), "2026-12-27"),
            (dt.datetime(2026, 12, 28, 0, 0, 0, tzinfo=dt.timezone(dt.timedelta(hours=8))), "2026-12-28"),
        ]
        for moment, expected in cases:
            with self.subTest(moment=moment.isoformat()):
                self.assertEqual(jal.today_ymd(moment), expected)
                self.assertEqual(jal.shanghai_now(moment).date().isoformat(), expected)

    def test_naive_datetime_is_treated_as_utc(self):
        naive = dt.datetime(2026, 12, 26, 16, 0, 0)
        self.assertEqual(jal.today_ymd(naive), "2026-12-27")
        self.assertEqual(jal.shanghai_now(naive).strftime("%Y-%m-%d %H:%M"), "2026-12-27 00:00")
        self.assertEqual(jal.today_ymd(dt.datetime(2026, 12, 26, 15, 59, 59)), "2026-12-26")

    def test_now_none_goes_through_injectable_utc_clock(self):
        with mock.patch.object(jal, "_utc_now", return_value=dt.datetime(2026, 12, 27, 15, 59, 59, tzinfo=dt.timezone.utc)):
            self.assertEqual(jal.today_ymd(), "2026-12-27")
        with mock.patch.object(jal, "_utc_now", return_value=dt.datetime(2026, 12, 27, 16, 0, 0, tzinfo=dt.timezone.utc)):
            self.assertEqual(jal.today_ymd(), "2026-12-28")

    def test_host_tz_env_does_not_change_result(self):
        """在子进程中把 TZ 设为不同值，固定 UTC 时刻的上海日期必须完全一致。"""
        code = (
            "import sys,json,datetime as dt\n"
            "sys.path.insert(0,'.')\n"
            "import jobkit_almanac as j\n"
            "a=dt.datetime(2026,12,26,16,0,0,tzinfo=dt.timezone.utc)\n"
            "b=dt.datetime(2026,12,26,15,59,59,tzinfo=dt.timezone.utc)\n"
            "print(json.dumps([j.today_ymd(a), j.shanghai_now(a).strftime('%Y-%m-%d %H:%M'), j.today_ymd(b)], ensure_ascii=False))\n"
        )
        zones = ["UTC", "America/New_York", "Pacific/Kiritimati", "Asia/Shanghai", "Europe/London"]
        for tz in zones:
            with self.subTest(TZ=tz):
                env = {k: v for k, v in os.environ.items() if k not in ("JOBKIT_NODE", "PYTHONPATH")}
                env["TZ"] = tz
                env["PYTHONDONTWRITEBYTECODE"] = "1"
                cp = subprocess.run([sys.executable, "-B", "-c", code], cwd=str(ROOT), env=env,
                                    capture_output=True, text=True, timeout=20)
                self.assertEqual(cp.returncode, 0, cp.stderr[-800:])
                self.assertEqual(json.loads(cp.stdout), ["2026-12-27", "2026-12-27 00:00", "2026-12-26"], tz)


# ---------------------------------------------------------------------------
# 2. 独立闭式：日柱 & 建除（不经过 JS）
# ---------------------------------------------------------------------------
class FormulaTests(unittest.TestCase):
    def test_jdn_known_values(self):
        self.assertEqual(jal._jdn(2000, 1, 1), 2451545)
        self.assertEqual(jal._jdn(2000, 1, 7), 2451551)
        self.assertEqual(jal._jdn(1900, 1, 1), 2415021)
        self.assertEqual(jal._jdn(2100, 12, 31), 2488434)
        # 连续日期 JDN 差 1；闰年 2/28→2/29→3/1 连续
        self.assertEqual(jal._jdn(2024, 3, 1) - jal._jdn(2024, 2, 29), 1)
        self.assertEqual(jal._jdn(2024, 2, 29) - jal._jdn(2024, 2, 28), 1)
        # 格里高利世纪闰年规则
        self.assertEqual(jal._jdn(2000, 3, 1) - jal._jdn(2000, 2, 28), 2)
        self.assertEqual(jal._jdn(1900, 3, 1) - jal._jdn(1900, 2, 28), 1)

    def test_day_ganzhi_golden_anchors(self):
        goldens = {
            (2000, 1, 7): "甲子", (2000, 1, 8): "乙丑",
            (2026, 12, 27): "乙亥", (2026, 12, 26): "甲戌",
            (2025, 7, 25): "乙未", (2025, 2, 3): "癸卯",
            (2024, 2, 29): "癸亥", (1900, 1, 1): "甲戌", (2100, 12, 31): "丁未",
            (2026, 2, 3): "戊申", (2026, 2, 4): "己酉",
        }
        for (y, m, d), expected in goldens.items():
            with self.subTest(date="%04d-%02d-%02d" % (y, m, d)):
                self.assertEqual(jal.py_day_ganzhi(y, m, d), expected)

    def test_day_ganzhi_is_60_day_cycle(self):
        start = dt.date(2000, 1, 7)  # 甲子
        for i in range(60):
            d = start + dt.timedelta(days=i)
            self.assertEqual(jal.py_day_ganzhi(d.year, d.month, d.day), jal._GANZHI_60[i], d.isoformat())
        self.assertEqual(jal._GANZHI_60[0], "甲子")
        self.assertEqual(jal._GANZHI_60[11], "乙亥")

    def test_day_ganzhi_does_not_use_time_library_or_regex_only(self):
        """公式对 1900–2100 每天都能算，且跨月/跨年连续。"""
        d = dt.date(1900, 1, 1)
        prev_idx = jal._GANZHI_60.index(jal.py_day_ganzhi(d.year, d.month, d.day))
        while d < dt.date(2100, 12, 31):
            d += dt.timedelta(days=1)
            idx = jal._GANZHI_60.index(jal.py_day_ganzhi(d.year, d.month, d.day))
            if idx != (prev_idx + 1) % 60:
                self.fail("day ganzhi discontinuity at %s" % d.isoformat())
            prev_idx = idx

    def test_jianchu_all_12_offsets(self):
        branches = jal.BRANCHES
        jc = jal.JIANCHU
        for mb in branches:
            month_gz = "甲" + mb
            for offset in range(12):
                day_branch = branches[(branches.index(mb) + offset) % 12]
                self.assertEqual(jal.py_jianchu("甲" + day_branch, month_gz), jc[offset],
                                 (mb, day_branch))
        # 与引擎/契约里的典型值一致
        self.assertEqual(jal.py_jianchu("乙亥", "庚子"), "闭")   # 亥日 子月 → 11
        self.assertEqual(jal.py_jianchu("甲戌", "庚子"), "开")   # 戌日 子月 → 10
        self.assertEqual(jal.py_jianchu("癸卯", "戊寅"), "除")
        self.assertEqual(jal.py_jianchu("乙未", "癸未"), "建")
        self.assertEqual(jal.py_jianchu("戊申", "己丑"), "危")
        self.assertEqual(jal.py_jianchu("甲子", "丙子"), "建")

    def test_jianchu_rejects_malformed_input(self):
        for args in (("甲X", "庚子"), ("甲子", "庚X"), ("", "庚子"), ("甲子", "")):
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    jal.py_jianchu(*args)


# ---------------------------------------------------------------------------
# 3. 引擎金标：立春换年换月、闰月、建除、五鼠遁
# ---------------------------------------------------------------------------
@skip_without_node
class EngineGoldenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.range_2025_2026 = run_engine("range", "2025-01-01", "2026-12-31")
        cls.rows = {}
        for line in cls.range_2025_2026["lines"]:
            parts = line.split("|")
            cls.rows[parts[0]] = parts

    def test_day_2026_12_27_full_golden(self):
        got = run_engine("day", "2026-12-27")
        self.assertTrue(got["ok"])
        self.assertEqual(got["engine"], "almanac-v1")
        self.assertEqual(got["lunarVersion"], "1.7.8")
        self.assertEqual(got["date"], "2026-12-27")
        cal = got["calendar"]
        self.assertEqual(cal["date"], "2026-12-27")
        self.assertEqual(cal["ganzhi"], {"year": "丙午", "month": "庚子", "day": "乙亥"})
        self.assertEqual(cal["lunarDate"], "冬月十九")
        self.assertIs(cal["isLeapMonth"], False)
        self.assertEqual((cal["lunarMonth"], cal["lunarDay"]), (11, 19))
        self.assertIsNone(cal["solarTerm"])
        self.assertEqual(cal["jianchu"], "闭")
        self.assertEqual(cal["chongSha"], "冲蛇 煞西")
        self.assertEqual(cal["checks"], {
            "libraryDayGanzhi": "乙亥", "libraryJianchu": "闭",
            "dayGanzhiAgrees": True, "jianchuAgrees": True,
        })
        adv = got["advice"]
        self.assertEqual(adv["version"], "job-advice-v1")
        self.assertEqual(adv["jianchu"], "闭")
        self.assertEqual(adv["keyword"], "收束充电")
        self.assertEqual(adv["seed"], 0x68B0FAFD)
        self.assertEqual(adv["seedHex"], "0x68b0fafd")
        self.assertEqual(adv["ids"], {
            "do": ["do-闭-05", "do-闭-03", "do-闭-08"],
            "dont": ["dont-闭-08", "dont-闭-01", "dont-闭-06"],
            "tip": ["tip-闭-05", "tip-闭-06", "tip-闭-04"],
        })
        self.assertEqual(adv["jobDo"], [
            "给自己泡杯热饮，听一首喜欢的歌",
            "把今天的求职进展简单记两笔，然后合上电脑",
            "把明天的第一件事写下来，今晚就不再想它",
        ])
        self.assertEqual(adv["jobDont"], [
            "拿别人的好消息和自己比较到失眠",
            "深夜还在一遍遍刷新招聘软件和未读消息",
            "把休息当成偷懒，带愧疚地刷手机到凌晨",
        ])
        self.assertEqual(adv["actionTip"], [
            "给今天写一句不带评价的记录",
            "如果还睡不着，就起来翻几页轻松的书",
            "睡前做三轮缓慢的深呼吸，把注意力放回身体",
        ])
        self.assertEqual(adv["pickCount"], 3)

    def test_lichun_day_boundary_switches_year_and_month(self):
        """2025-02-03 立春当天：年柱乙巳、月柱戊寅；前一天仍是甲辰/丁丑。"""
        expected = {
            "2025-02-01": ("甲辰", "丁丑", "辛丑", "建", ""),
            "2025-02-02": ("甲辰", "丁丑", "壬寅", "除", ""),
            "2025-02-03": ("乙巳", "戊寅", "癸卯", "除", "立春"),
            "2025-02-04": ("乙巳", "戊寅", "甲辰", "满", ""),
            # 春节（2025-01-29）不换年柱：仍按立春
            "2025-01-28": ("甲辰", "丁丑", "丁酉", "成", ""),
            "2025-01-29": ("甲辰", "丁丑", "戊戌", "收", ""),
        }
        for date, (year, month, day, jc, term) in expected.items():
            with self.subTest(date=date):
                row = self.rows[date]
                # 行格式：日期|年|月|库日柱|公式日柱|库建除|公式建除|节气
                self.assertEqual(row[1], year)
                self.assertEqual(row[2], month)
                self.assertEqual(row[3], day)
                self.assertEqual(row[4], day)
                self.assertEqual(row[5], jc)
                self.assertEqual(row[6], jc)
                self.assertEqual(row[7], term)
        # 2026 立春 02-04 起 丙午/庚寅（02-03 还是乙巳/己丑）
        self.assertEqual(self.rows["2026-02-03"][1:3], ["乙巳", "己丑"])
        self.assertEqual(self.rows["2026-02-04"][1:3], ["丙午", "庚寅"])
        self.assertEqual(self.rows["2026-02-04"][7], "立春")
        self.assertEqual(self.rows["2026-02-03"][7], "")
        day = run_engine("day", "2025-02-03")
        self.assertEqual(day["calendar"]["ganzhi"], {"year": "乙巳", "month": "戊寅", "day": "癸卯"})
        self.assertEqual(day["calendar"]["lunarDate"], "正月初六")
        self.assertEqual(day["calendar"]["solarTerm"], "立春")
        self.assertEqual(day["calendar"]["jianchu"], "除")
        self.assertEqual(day["calendar"]["chongSha"], "冲鸡 煞西")

    def test_leap_month_lunar_dates_and_jianchu(self):
        expected = {
            "2025-07-24": ("六月三十", False, 6, 30, "闭"),
            "2025-07-25": ("闰六月初一", True, 6, 1, "建"),
            "2025-08-22": ("闰六月廿九", True, 6, 29, "平"),
            "2025-08-23": ("七月初一", False, 7, 1, "定"),
        }
        for date, (lunar, leap, lm, ld, jc) in expected.items():
            with self.subTest(date=date):
                cal = run_engine("day", date)["calendar"]
                self.assertEqual(cal["lunarDate"], lunar)
                self.assertIs(cal["isLeapMonth"], leap)
                self.assertEqual((cal["lunarMonth"], cal["lunarDay"]), (lm, ld))
                self.assertEqual(cal["jianchu"], jc)
        day = run_engine("day", "2025-07-25")
        self.assertEqual(day["calendar"]["ganzhi"], {"year": "乙巳", "month": "癸未", "day": "乙未"})
        self.assertEqual(day["calendar"]["chongSha"], "冲牛 煞西")
        self.assertEqual(day["calendar"]["solarTerm"], None)
        day2 = run_engine("day", "2025-08-23")
        self.assertEqual(day2["calendar"]["solarTerm"], "处暑")
        self.assertEqual(day2["calendar"]["ganzhi"], {"year": "乙巳", "month": "甲申", "day": "甲子"})

    def test_spring_festival_does_not_switch_year_and_jan1_does_not(self):
        # 元旦不换年、不换月：2025-01-01 仍是甲辰年 丙子月（小寒前）
        self.assertEqual(self.rows["2025-01-01"][1:4], ["甲辰", "丙子", "庚午"])
        # 小寒交节后换月但年柱不变
        for date in ("2025-01-28", "2025-01-29", "2025-01-31", "2025-02-02"):
            self.assertEqual(self.rows[date][1], "甲辰", date)
            self.assertEqual(self.rows[date][2], "丁丑", date)
        self.assertEqual(self.rows["2025-01-29"][3], "戊戌")
        self.assertEqual(self.rows["2025-01-29"][5], "收")
        self.assertEqual(self.rows["2025-01-29"][7], "")

    def test_range_rows_cover_every_day_and_match_formula(self):
        """2025–2026 两年 730 天：库日柱/库建除 与 独立公式逐日一致。"""
        start, end = dt.date(2025, 1, 1), dt.date(2026, 12, 31)
        total = (end - start).days + 1
        self.assertEqual(self.range_2025_2026["count"], total)
        self.assertEqual(len(self.range_2025_2026["lines"]), total)
        cursor = start
        mismatches = []
        for line in self.range_2025_2026["lines"]:
            parts = line.split("|")
            self.assertEqual(len(parts), 8, line)
            self.assertEqual(parts[0], cursor.isoformat())
            y, m, d = cursor.year, cursor.month, cursor.day
            formula_day = jal.py_day_ganzhi(y, m, d)
            formula_jc = jal.py_jianchu(formula_day, parts[2])
            if parts[3] != parts[4] or parts[4] != formula_day:
                mismatches.append(("day", line, formula_day))
            if parts[5] != parts[6] or parts[6] != formula_jc:
                mismatches.append(("jianchu", line, formula_jc))
            self.assertIn(parts[4], jal._GANZHI_60)
            self.assertIn(parts[5], jal.JIANCHU)
            self.assertIn(parts[1], jal._GANZHI_60)
            self.assertIn(parts[2], jal._GANZHI_60)
            cursor += dt.timedelta(days=1)
        self.assertEqual(mismatches, [])
        self.assertEqual(cursor, end + dt.timedelta(days=1))

    def test_hour_ganzhi_and_library_crosscheck_24h(self):
        """五鼠遁 + 子初换日 23:00：24 小时逐时与独立公式、锁版库双向对拍。"""
        branches = jal.BRANCHES
        for date in ("2000-01-07", "2026-12-27", "2025-02-03"):
            got = run_engine("shichen", date)
            hours = got["hours"]
            self.assertEqual(len(hours), 24, date)
            civil = dt.date.fromisoformat(date)
            nxt = civil + dt.timedelta(days=1)
            for h in range(24):
                entry = hours[h]
                self.assertEqual(entry["hour"], h)
                self.assertEqual(entry["timeGanzhi"], ref_time_ganzhi(date, h), (date, h))
                self.assertEqual(entry["libraryTimeGanzhi"], entry["timeGanzhi"], (date, h))
                self.assertEqual(entry["timeGanzhi"][1], branches[((h + 1) // 2) % 12], (date, h))
                self.assertIs(entry["agrees"], True, (date, h))
                # 23 点晚子时：日柱/时干都按次日子初起；其余小时按当日子初起。
                effect = nxt if h == 23 else civil
                expected_day = jal.py_day_ganzhi(effect.year, effect.month, effect.day)
                self.assertEqual(entry["dayGanzhi"], expected_day, (date, h))
                self.assertEqual(entry["libraryDayGanzhiExact"], expected_day, (date, h))
                self.assertEqual(entry["dayGanzhiExact"], expected_day, (date, h))
                self.assertEqual(entry["dayGanzhiExact2"],
                                 jal.py_day_ganzhi(civil.year, civil.month, civil.day), (date, h))
            self.assertIs(got["checks"]["ziAgrees"], True, date)
            self.assertIs(got["checks"]["lateZiAgrees"], True, date)
            self.assertIs(got["checks"]["allHoursAgree"], True, date)
            self.assertEqual(got["checks"]["libraryDayGanzhi"],
                             jal.py_day_ganzhi(civil.year, civil.month, civil.day))
        # 2000-01-07 甲子日金标：子甲子、丑乙丑、午庚午、亥乙亥；23 点入乙丑日，时柱丙子。
        d7 = run_engine("shichen", "2000-01-07")
        self.assertEqual([d7["hours"][h]["timeGanzhi"] for h in (0, 1, 11, 22, 23)],
                         ["甲子", "乙丑", "庚午", "乙亥", "丙子"])
        self.assertEqual([d7["hours"][h]["dayGanzhi"] for h in (0, 22, 23)], ["甲子", "甲子", "乙丑"])
        # 2026-12-27 乙亥日：00:30 子时丙子；11:30 午时壬午（乙庚丙作初，午为壬午）；22:59 亥时丁亥；
        # 23:00 起为丙子日，时柱戊子（丙辛从戊起）。
        x = run_engine("shichen", "2026-12-27")
        self.assertEqual([x["hours"][h]["timeGanzhi"] for h in (0, 6, 11, 22, 23)],
                         ["丙子", "己卯", "壬午", "丁亥", "戊子"])
        self.assertEqual(x["hours"][11]["timeGanzhi"], "壬午")
        self.assertEqual(x["hours"][11]["libraryTimeGanzhi"], "壬午")
        self.assertEqual(x["hours"][23]["dayGanzhi"], "丙子")
        self.assertEqual(x["hours"][23]["libraryDayGanzhiExact"], "丙子")

    def test_hour_boundaries_branch_ranges(self):
        """子 23:00–00:59、丑 01:00–02:59 … 亥 21:00–22:59；逐小时 00/59 分边界全量核验。"""
        date = "2026-12-27"
        branches = jal.BRANCHES
        for h in range(24):
            for mm in ("00", "59"):
                hhmm = "%02d:%s" % (h, mm)
                got = run_engine("shichen", date, hhmm)
                hour = got["hour"]
                b = ((h + 1) // 2) % 12
                rng = "23:00–00:59" if b == 0 else "%02d:00–%02d:59" % (2 * b - 1, 2 * b)
                self.assertEqual(hour["asOf"], hhmm)
                self.assertEqual(hour["hourIndex"], b, hhmm)
                self.assertEqual(hour["hourBranch"], branches[b], hhmm)
                self.assertEqual(hour["hourLabel"], branches[b] + "时 · " + rng, hhmm)
                self.assertEqual(hour["hourGanzhi"], ref_time_ganzhi(date, h), hhmm)
                self.assertEqual(hour["hours"][b]["timeGanzhi"], hour["hourGanzhi"], hhmm)
                self.assertEqual(hour["hours"][b]["label"], hour["hourLabel"], hhmm)
                self.assertEqual([i for i, e in enumerate(hour["hours"]) if e["active"]], [b], hhmm)
                self.assertEqual(hour["dayStart"],
                                 ("2026-12-27 23:00" if h == 23 else "2026-12-26 23:00"), hhmm)
                self.assertIs(hour["checks"]["hourAgrees"], True, hhmm)
                self.assertIs(hour["checks"]["branchAgrees"], True, hhmm)
                self.assertIs(hour["checks"]["dayExactAgrees"], True, hhmm)
        # 手工边界：子初换日 23:00 与午夜 00:59/01:00、午未交界 12:59/13:00。
        cases = {
            "00:00": ("子", "丙子", "乙亥"), "00:59": ("子", "丙子", "乙亥"),
            "01:00": ("丑", "丁丑", "乙亥"), "02:59": ("丑", "丁丑", "乙亥"),
            "10:59": ("巳", "辛巳", "乙亥"), "11:00": ("午", "壬午", "乙亥"),
            "12:59": ("午", "壬午", "乙亥"), "13:00": ("未", "癸未", "乙亥"),
            "21:00": ("亥", "丁亥", "乙亥"), "22:59": ("亥", "丁亥", "乙亥"),
            "23:00": ("子", "戊子", "丙子"), "23:59": ("子", "戊子", "丙子"),
        }
        for hhmm, (branch, hour_gz, day_gz) in cases.items():
            hour = run_engine("shichen", date, hhmm)["hour"]
            self.assertEqual((hour["hourBranch"], hour["hourGanzhi"], hour["dayGanzhi"]),
                             (branch, hour_gz, day_gz), hhmm)

    def test_hour_list_order_and_traditional_day_start(self):
        """十二时辰从当前传统日的子时 23:00 顺排；23:xx 列表属于次日日柱起点。"""
        branches = list(jal.BRANCHES)
        labels = ["子时 · 23:00–00:59", "丑时 · 01:00–02:59", "寅时 · 03:00–04:59",
                  "卯时 · 05:00–06:59", "辰时 · 07:00–08:59", "巳时 · 09:00–10:59",
                  "午时 · 11:00–12:59", "未时 · 13:00–14:59", "申时 · 15:00–16:59",
                  "酉时 · 17:00–18:59", "戌时 · 19:00–20:59", "亥时 · 21:00–22:59"]
        mid = run_engine("shichen", "2026-12-27", "11:30")["hour"]
        hours = mid["hours"]
        self.assertEqual([x["index"] for x in hours], list(range(12)))
        self.assertEqual([x["branch"] for x in hours], branches)
        self.assertEqual([x["label"] for x in hours], labels)
        self.assertEqual([x["timeGanzhi"] for x in hours],
                         ["丙子", "丁丑", "戊寅", "己卯", "庚辰", "辛巳",
                          "壬午", "癸未", "甲申", "乙酉", "丙戌", "丁亥"])
        self.assertEqual({x["dayGanzhi"] for x in hours}, {"乙亥"})
        self.assertEqual([i for i, x in enumerate(hours) if x["active"]], [6])
        self.assertEqual(mid["dayStart"], "2026-12-26 23:00")
        self.assertEqual((hours[0]["start"], hours[0]["end"]), ("2026-12-26 23:00", "2026-12-27 00:59"))
        self.assertEqual((hours[1]["start"], hours[1]["end"]), ("2026-12-27 01:00", "2026-12-27 02:59"))
        self.assertEqual((hours[11]["start"], hours[11]["end"]), ("2026-12-27 21:00", "2026-12-27 22:59"))
        # 23:30：已入丙子日，列表从 2026-12-27 23:00 的子时起；子时戊子起干。
        late = run_engine("shichen", "2026-12-27", "23:30")["hour"]
        self.assertEqual(late["dayStart"], "2026-12-27 23:00")
        self.assertEqual({x["dayGanzhi"] for x in late["hours"]}, {"丙子"})
        self.assertEqual(late["hours"][0]["start"], "2026-12-27 23:00")
        self.assertEqual(late["hours"][0]["end"], "2026-12-28 00:59")
        self.assertEqual(late["hours"][1]["start"], "2026-12-28 01:00")
        self.assertEqual(late["hours"][11]["start"], "2026-12-28 21:00")
        self.assertEqual(late["hours"][11]["end"], "2026-12-28 22:59")
        self.assertEqual([x["timeGanzhi"] for x in late["hours"]],
                         ["戊子", "己丑", "庚寅", "辛卯", "壬辰", "癸巳",
                          "甲午", "乙未", "丙申", "丁酉", "戊戌", "己亥"])
        self.assertEqual([i for i, x in enumerate(late["hours"]) if x["active"]], [0])
        # 次日 00:30 与 23:30 是同一个传统日：十二时辰列表逐字段一致。
        early = run_engine("shichen", "2026-12-28", "00:30")["hour"]
        self.assertEqual(early["hours"], late["hours"])
        self.assertEqual(early["dayStart"], "2026-12-27 23:00")
        self.assertEqual((early["hourIndex"], early["hourGanzhi"], early["dayGanzhi"]), (0, "戊子", "丙子"))

    def test_late_zi_switches_day_pillar_but_not_day_level_or_year_month(self):
        """23:xx：hour.dayGanzhi 取次日，但日级 calendar/advice、主签日与年月口径不变。"""
        plain = run_engine("day", "2026-12-27", "local")
        late = run_engine("day", "2026-12-27", "local", "23:30")
        self.assertEqual(late["calendar"], plain["calendar"])
        self.assertEqual(late["advice"], plain["advice"])
        self.assertEqual(late["calendar"]["ganzhi"], {"year": "丙午", "month": "庚子", "day": "乙亥"})
        self.assertEqual(late["calendar"]["jianchu"], "闭")
        h = late["hour"]
        self.assertEqual(h["dayGanzhi"], "丙子")
        self.assertNotEqual(h["dayGanzhi"], late["calendar"]["ganzhi"]["day"])
        self.assertEqual((h["hourGanzhi"], h["hourBranch"], h["hourLabel"]), ("戊子", "子", "子时 · 23:00–00:59"))
        self.assertEqual((h["asOf"], h["hourIndex"], h["dayStart"]), ("23:30", 0, "2026-12-27 23:00"))
        for key in ("dayExactAgrees", "hourAgrees", "branchAgrees", "yearMonthAgrees"):
            self.assertIs(h["checks"][key], True, key)
        early = run_engine("day", "2026-12-28", "local", "00:30")["hour"]
        self.assertEqual((early["dayGanzhi"], early["hourGanzhi"], early["hourIndex"], early["hourLabel"], early["dayStart"]),
                         ("丙子", "戊子", 0, "子时 · 23:00–00:59", "2026-12-27 23:00"))
        self.assertEqual(early["hours"], h["hours"])
        before = run_engine("day", "2026-12-27", "local", "22:59")["hour"]
        self.assertEqual((before["dayGanzhi"], before["hourGanzhi"], before["hourIndex"], before["hourLabel"], before["dayStart"]),
                         ("乙亥", "丁亥", 11, "亥时 · 21:00–22:59", "2026-12-26 23:00"))
        self.assertIs(before["checks"]["dayExactAgrees"], True)
        mid = run_engine("day", "2026-12-27", "local", "11:30")["hour"]
        self.assertEqual((mid["dayGanzhi"], mid["hourGanzhi"], mid["hourBranch"], mid["hourIndex"], mid["asOf"]),
                         ("乙亥", "壬午", "午", 6, "11:30"))
        self.assertEqual(mid["hourLabel"], "午时 · 11:00–12:59")

    def test_lichun_and_spring_festival_year_month_not_changed_by_hour(self):
        """春节/立春附近：年柱立春、月柱节令（日级口径）；时柱/子初换日不改年月与日级结果。"""
        expected = {
            "2025-01-29": ("甲辰", "丁丑", "戊戌"),  # 春节
            "2025-02-02": ("甲辰", "丁丑", "壬寅"),
            "2025-02-03": ("乙巳", "戊寅", "癸卯"),  # 立春
            "2025-02-04": ("乙巳", "戊寅", "甲辰"),
            "2026-02-03": ("乙巳", "己丑", "戊申"),
            "2026-02-04": ("丙午", "庚寅", "己酉"),  # 立春
            "2026-02-17": ("丙午", "庚寅", "壬戌"),  # 春节
        }
        for date, (year, month, day) in expected.items():
            plain = run_engine("day", date, "local")
            self.assertEqual(plain["calendar"]["ganzhi"], {"year": year, "month": month, "day": day}, date)
            for hhmm in ("00:30", "11:30", "22:59", "23:00", "23:59"):
                got = run_engine("day", date, "local", hhmm)
                h = got["hour"]
                self.assertEqual(got["calendar"]["ganzhi"], {"year": year, "month": month, "day": day}, (date, hhmm))
                self.assertIs(h["checks"]["yearMonthAgrees"], True, (date, hhmm))
                self.assertEqual(h["hours"][0]["dayGanzhi"], h["dayGanzhi"], (date, hhmm))
                if hhmm >= "23:00":
                    nxt = dt.date.fromisoformat(date) + dt.timedelta(days=1)
                    self.assertEqual(h["dayGanzhi"], jal.py_day_ganzhi(nxt.year, nxt.month, nxt.day), (date, hhmm))
                else:
                    self.assertEqual(h["dayGanzhi"], day, (date, hhmm))
        # 2026-02-03 23:00 已换日柱（戊申→己酉日）但年月仍是 02-03 的 乙巳/己丑，不提前用次日庚寅月。
        h = run_engine("day", "2026-02-03", "local", "23:00")["hour"]
        self.assertEqual(h["dayGanzhi"], "己酉")
        self.assertIs(h["checks"]["yearMonthAgrees"], True)

    def test_hour_block_is_opt_in_and_day_output_backward_compatible(self):
        """旧调用 day <date> <userId> / shichen <date> 不追加 hour 块；显式 HH:MM 才有。"""
        plain = run_engine("day", "2026-12-27", "local")
        self.assertNotIn("hour", plain)
        self.assertEqual(plain["calendar"]["ganzhi"]["day"], "乙亥")
        self.assertEqual(plain["advice"], run_engine("day", "2026-12-27", "local", "11:30")["advice"])
        self.assertEqual(plain["advice"], run_engine("day", "2026-12-27", "local", "23:30")["advice"])
        shi = run_engine("shichen", "2000-01-07")
        self.assertNotIn("hour", shi)
        self.assertEqual(len(shi["hours"]), 24)
        with_hour = run_engine("day", "2026-12-27", "local", "11:30")
        self.assertIn("hour", with_hour)
        self.assertEqual(set(with_hour["hour"]),
                         {"asOf", "dayGanzhi", "hourGanzhi", "hourBranch", "hourLabel",
                          "hourIndex", "dayStart", "hours", "checks"})
        self.assertEqual(set(with_hour["hour"]["hours"][0]),
                         {"index", "branch", "label", "timeGanzhi", "dayGanzhi", "start", "end", "active"})
        self.assertEqual(set(with_hour["hour"]["checks"]),
                         {"libraryDayGanzhi", "libraryDayExact", "libraryTimeGanzhi",
                          "dayExactAgrees", "hourAgrees", "branchAgrees", "yearMonthAgrees"})

    def test_engine_hour_library_use_is_explicit(self):
        """公开日级入口只用 Solar.fromYmd(y,m,d)；fromYmdHms 仅限时柱/逐时对拍。"""
        src = (ROOT / "almanac_engine.js").read_text(encoding="utf-8")
        self.assertIn("const solar = Solar.fromYmd(y, m, d);", src)
        self.assertEqual(src.count("Solar.fromYmdHms("), 2)
        self.assertIn("const lunarExact = Solar.fromYmdHms(y, m, d, h, mi, 0).getLunar();", src)
        self.assertIn("const lunar = Solar.fromYmdHms(y, m, d, h, 30, 0).getLunar();", src)
        # 两处带小时调用都在日级入口 libraryDay 之后（即只出现在 buildHour / cmdShichen 对拍里）。
        self.assertLess(src.index("function libraryDay"), src.index("function buildHour"))
        self.assertLess(src.index("function buildHour"), src.index("Solar.fromYmdHms("))

    def test_engine_rejects_invalid_day_arguments_cleanly(self):
        cp = subprocess.run([NODE, str(ENGINE), "day", "2026-13-40"], cwd=str(ROOT),
                            capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertNotEqual(cp.returncode, 0)
        self.assertIn("almanac_engine", cp.stderr)
        self.assertNotIn("Traceback", cp.stderr)


# ---------------------------------------------------------------------------
# 4. 全量对拍 1901–2099（现代范围）；以独立公式为准
# ---------------------------------------------------------------------------
@skip_without_node
class FullRangeCrossCheckTests(unittest.TestCase):
    def test_full_range_1901_2099_agrees_with_independent_formula(self):
        start, end = dt.date(1901, 1, 1), dt.date(2099, 12, 31)
        total = (end - start).days + 1
        got = jal._run_engine("range", ["1901-01-01", "2099-12-31"], timeout=60)
        self.assertTrue(got["ok"])
        self.assertEqual(got["count"], total)
        lines = got["lines"]
        self.assertEqual(len(lines), total)
        self.assertEqual(lines[0], "1901-01-01|庚子|戊子|己卯|己卯|平|平|")
        self.assertEqual(lines[-1], "2099-12-31|己未|丙子|壬寅|壬寅|满|满|")

        py_day = jal.py_day_ganzhi
        py_jc = jal.py_jianchu
        ganzhi60 = set(jal._GANZHI_60)
        jc_set = set(jal.JIANCHU)
        terms = {"立春", "雨水", "惊蛰", "春分", "清明", "谷雨", "立夏", "小满", "芒种", "夏至",
                 "小暑", "大暑", "立秋", "处暑", "白露", "秋分", "寒露", "霜降", "立冬", "小雪",
                 "大雪", "冬至", "小寒", "大寒"}
        cursor = start
        mismatches = []
        checked = 0
        for line in lines:
            parts = line.split("|")
            if len(parts) != 8 or parts[0] != cursor.isoformat():
                self.fail("range 行格式/日期不连续: %r (expected %s)" % (line, cursor.isoformat()))
            y, m, d = cursor.year, cursor.month, cursor.day
            fday = py_day(y, m, d)
            fjc = py_jc(fday, parts[2])
            # 契约：库值若与公式不一致，记录并以独立公式为准；当前库 1.7.8 应 0 不一致。
            if parts[3] != fday or parts[4] != fday:
                mismatches.append((parts[0], "day", parts[3], parts[4], fday))
            if parts[5] != fjc or parts[6] != fjc:
                mismatches.append((parts[0], "jianchu", parts[5], parts[6], fjc))
            if not (parts[1] in ganzhi60 and parts[2] in ganzhi60 and parts[4] in ganzhi60 and parts[5] in jc_set):
                self.fail("非法干支/建除: %r" % line)
            if parts[7] and parts[7] not in terms:
                self.fail("非法节气: %r" % line)
            cursor += dt.timedelta(days=1)
            checked += 1
        self.assertEqual(checked, total)
        self.assertEqual(cursor, end + dt.timedelta(days=1))
        self.assertEqual(mismatches, [], "全量对拍不一致: %r" % mismatches[:5])
        self.assertEqual(jal.mismatch_log(), [])

    def test_mismatch_log_starts_empty_and_compute_day_agrees(self):
        jal._mismatch_log.clear()
        for date in ("1901-01-01", "2000-01-07", "2025-02-03", "2026-12-27", "2099-12-31"):
            raw = jal.compute_day(date)
            self.assertEqual(raw["date"], date)
            self.assertIs(raw["calendar"]["checks"]["dayGanzhiAgrees"], True)
            self.assertIs(raw["calendar"]["checks"]["jianchuAgrees"], True)
        self.assertEqual(jal.mismatch_log(), [])

    def test_compute_day_rejects_out_of_range_and_bad_dates(self):
        for bad in ("1899-12-31", "2101-01-01", "2026-02-30", "2026-2-3", "2026-13-01", "", "today"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    jal.compute_day(bad)
        # 支持范围端点可算
        self.assertEqual(jal.compute_day("1900-01-01")["calendar"]["ganzhi"]["day"], "甲戌")
        self.assertEqual(jal.compute_day("2100-12-31")["calendar"]["ganzhi"]["day"], "丁未")


# ---------------------------------------------------------------------------
# 5. Node runtime locator / 启动探测 / 引擎缺失 503
# ---------------------------------------------------------------------------
class RuntimeLocatorTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(jal.reset_runtime_cache)
        jal.reset_runtime_cache()

    def _fake_node(self, directory: Path, body: str) -> Path:
        p = directory / "fake-node"
        p.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return p

    @skip_without_node
    def test_default_probe_ok_and_reports_versions(self):
        state = jal.probe(force=True)
        self.assertTrue(state["ok"], state)
        self.assertEqual(state["engine"], "almanac-v1") if "engine" in state else None
        self.assertEqual(state["node"], NODE)
        self.assertEqual(state["adviceVersion"], "job-advice-v1")
        self.assertRegex(state["nodeVersion"], r"^v\d+\.\d+\.\d+")

    @skip_without_node
    def test_jobkit_node_override_wins_and_blocks_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            fake = self._fake_node(td, 'echo \'{"ok":true,"engine":"almanac-v1","lunarVersion":"1.7.8",'
                                      '"adviceVersion":"job-advice-v1","node":"fake"}\'')
            env = {"JOBKIT_NODE": str(fake), "PATH": "/nonexistent"}
            self.assertEqual(jal.locate_node(env), str(fake))
            with mock.patch.dict(os.environ, env, clear=False):
                jal.reset_runtime_cache()
                state = jal.probe(force=True)
                self.assertTrue(state["ok"], state)
                self.assertEqual(state["node"], str(fake))
                self.assertEqual(state["nodeVersion"], "fake")
                # 假 node 只会回 version JSON，不提供真实 day 数据 → 应 503，不崩、不回退
                code, payload = jal.api_today(FIXED_NOW)
                self.assertEqual(code, 503)
                self.assertEqual(payload, jal.UNAVAILABLE_PAYLOAD)
        jal.reset_runtime_cache()

    @skip_without_node
    def test_bad_jobkit_node_is_exclusive_even_if_trusted_nodes_exist(self):
        with mock.patch.dict(os.environ, {"JOBKIT_NODE": "/nonexistent/jobkit-node", "PATH": "/nonexistent"}, clear=False):
            jal.reset_runtime_cache()
            self.assertEqual(jal._candidate_nodes(), ["/nonexistent/jobkit-node"])
            state = jal.probe(force=True)
            self.assertFalse(state["ok"])
            self.assertEqual(state["error"], "no-usable-node")
            code, payload = jal.api_today(FIXED_NOW)
            self.assertEqual((code, payload), (503, jal.UNAVAILABLE_PAYLOAD))
        jal.reset_runtime_cache()

    @skip_without_node
    def test_path_node_used_first_and_broken_path_falls_back_to_trusted(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            broken = td / "node"
            broken.write_text("#!/bin/sh\necho not-json-at-all\n", encoding="utf-8")
            broken.chmod(0o755)
            with mock.patch.dict(os.environ, {"JOBKIT_NODE": "", "PATH": str(td)}, clear=False):
                jal.reset_runtime_cache()
                cands = jal._candidate_nodes()
                self.assertEqual(cands[0], str(broken))
                self.assertIn(str(NODE), cands)
                self.assertEqual(jal.locate_node(), str(broken))
                state = jal.probe(force=True)
                self.assertTrue(state["ok"], state)
                self.assertEqual(state["node"], str(NODE))
                self.assertTrue(any(t.get("node") == "probe-bad-json" for t in state["tried"]), state["tried"])
        jal.reset_runtime_cache()

    @skip_without_node
    def test_broken_first_trusted_candidate_falls_through_to_next(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            broken = self._fake_node(td, "echo oops")
            with mock.patch.dict(os.environ, {"JOBKIT_NODE": "", "PATH": "/nonexistent"}, clear=False), \
                 mock.patch.object(jal, "TRUSTED_NODE_CANDIDATES", (str(broken), str(NODE))):
                jal.reset_runtime_cache()
                self.assertEqual(jal._candidate_nodes(), [str(broken), str(NODE)])
                state = jal.probe(force=True)
                self.assertTrue(state["ok"], state)
                self.assertEqual(state["node"], str(NODE))
                self.assertTrue(any(t.get("node") == "probe-bad-json" for t in state["tried"]), state["tried"])
        jal.reset_runtime_cache()

    def test_trusted_dsh_wrapper_that_fails_does_not_block_real_node(self):
        """DSH 的 runtime/bin/node 是无 env 会 exit 127 的 wrapper；候选顺序应能落到真实 node。"""
        wrapper = "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/bin/node"
        real = str(NODE or "")
        if not (os.path.isfile(wrapper) and real):
            self.skipTest("无 DSH wrapper 或真实 node，跳过")
        with mock.patch.dict(os.environ, {"JOBKIT_NODE": "", "PATH": "/nonexistent",
                                          "DSH_DESKTOP_NODE_EXECUTABLE": ""}, clear=False), \
             mock.patch.object(jal, "TRUSTED_NODE_CANDIDATES", (wrapper, real)):
            jal.reset_runtime_cache()
            state = jal.probe(force=True)
            self.assertTrue(state["ok"], state)
            self.assertEqual(state["node"], real)
            self.assertTrue(any(t.get("node") == "probe-exit" for t in state["tried"]), state["tried"])
        jal.reset_runtime_cache()

    @skip_without_node
    def test_engine_missing_or_vendor_tampered_returns_unavailable(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            with mock.patch.object(jal, "ENGINE_PATH", td / "missing_runner.js"):
                jal.reset_runtime_cache()
                self.assertFalse(jal.probe(force=True)["ok"])
                self.assertEqual(jal.probe(force=True)["error"], "runner-missing")
                self.assertEqual(jal.api_today(FIXED_NOW), (503, jal.UNAVAILABLE_PAYLOAD))
            tampered = td / "lunar.js"
            tampered.write_bytes((ROOT / "vendor" / "lunar-javascript" / "lunar.js").read_bytes() + b"\n// tamper\n")
            with mock.patch.object(jal, "VENDOR_LUNAR_JS", tampered):
                jal.reset_runtime_cache()
                state = jal.probe(force=True)
                self.assertFalse(state["ok"])
                self.assertEqual(state["error"], "vendor-sha-mismatch")
                self.assertEqual(jal.api_today(FIXED_NOW), (503, jal.UNAVAILABLE_PAYLOAD))
            badpkg = td / "package.json"
            badpkg.write_text(json.dumps({"name": "lunar-javascript", "version": "1.7.9", "license": "MIT"}),
                              encoding="utf-8")
            with mock.patch.object(jal, "VENDOR_LUNAR_PACKAGE", badpkg):
                jal.reset_runtime_cache()
                state = jal.probe(force=True)
                self.assertFalse(state["ok"])
                self.assertEqual(state["error"], "vendor-version-mismatch")
        jal.reset_runtime_cache()


# ---------------------------------------------------------------------------
# 6. 精确 vendor 校验
# ---------------------------------------------------------------------------
class VendorIntegrityTests(unittest.TestCase):
    def test_vendor_is_exact_lunar_javascript_1_7_8_mit(self):
        pkg = json.loads((VENDOR / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(pkg["name"], "lunar-javascript")
        self.assertEqual(pkg["version"], "1.7.8")
        self.assertEqual(pkg["license"], "MIT")
        self.assertFalse(pkg.get("dependencies"), "vendor 包不应带额外依赖: %r" % pkg.get("dependencies"))
        scripts = pkg.get("scripts") or {}
        self.assertNotIn("postinstall", scripts)
        self.assertNotIn("install", scripts)
        license_text = (VENDOR / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("MIT License", license_text)
        self.assertIn("Copyright (c) 2018 6tail", license_text)
        self.assertTrue((VENDOR / "lunar.js").is_file())
        self.assertGreater((VENDOR / "lunar.js").stat().st_size, 400_000)
        self.assertFalse((VENDOR / "node_modules").exists())
        self.assertFalse((ROOT / "node_modules").exists(), "不应引入 node_modules")

    def test_integrity_manifest_hashes_match_files(self):
        manifest = json.loads((VENDOR / "INTEGRITY.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["package"], "lunar-javascript")
        self.assertEqual(manifest["version"], "1.7.8")
        self.assertEqual(manifest["license"], "MIT")
        self.assertEqual(manifest["tarballSha256"],
                         "27170f0985dce4fd11c707235500560e4752bff4d5453335a967f5115c0b1cda")
        self.assertIn("registry.npmjs.org/lunar-javascript", manifest["source"])
        self.assertEqual(set(manifest["files"]), {"lunar.js", "LICENSE", "package.json", "README.md"})
        for name, expected in manifest["files"].items():
            actual = hashlib.sha256((VENDOR / name).read_bytes()).hexdigest()
            self.assertEqual(actual, expected, name)
        self.assertEqual(manifest["files"]["lunar.js"], jal.VENDOR_LUNAR_SHA256)
        self.assertEqual(jal.VENDOR_LUNAR_SHA256,
                         hashlib.sha256((VENDOR / "lunar.js").read_bytes()).hexdigest())

    def test_tarball_matches_vendor_byte_for_byte_if_available(self):
        tarball = Path("/tmp/lunar-javascript-1.7.8.tgz")
        if not tarball.is_file():
            self.skipTest("tarball 不在 /tmp（已保留清单哈希校验）")
        self.assertEqual(hashlib.sha256(tarball.read_bytes()).hexdigest(),
                         "27170f0985dce4fd11c707235500560e4752bff4d5453335a967f5115c0b1cda")
        with tarfile.open(tarball, "r:gz") as tf:
            members = {m.name: m for m in tf.getmembers() if m.isfile()}
            for name in ("lunar.js", "LICENSE", "package.json", "README.md"):
                member = "package/" + name
                self.assertIn(member, members, name)
                data = tf.extractfile(members[member]).read()
                self.assertEqual(hashlib.sha256(data).hexdigest(),
                                 hashlib.sha256((VENDOR / name).read_bytes()).hexdigest(), name)
                self.assertEqual(data, (VENDOR / name).read_bytes(), name)

    def test_no_cdn_or_external_lunar_reference_in_runner(self):
        sources = [ENGINE, ROOT / "jobkit_almanac.py", ROOT / "almanac_advice.js"]
        for p in sources:
            txt = p.read_text(encoding="utf-8")
            for bad in ("cdn.jsdelivr", "unpkg.com", "cdnjs", "https://registry.npmjs", "require('lunar-javascript')",
                        'require("lunar-javascript")', "import lunar"):
                self.assertNotIn(bad, txt, "%s 不应引用外部资源: %r" % (p.name, bad))
        # require 必须指向本地 vendor/ 的 lunar.js（先 path.join 再 require 变量）
        eng = ENGINE.read_text(encoding="utf-8")
        self.assertIn("path.join(__dirname, 'vendor', 'lunar-javascript', 'lunar.js')", eng)
        self.assertIn("require(VENDOR_LUNAR)", eng)


# ---------------------------------------------------------------------------
# 7. HTTP GET /api/almanac/today（真实 jobkit.Handler，临时端口）
# ---------------------------------------------------------------------------
class _QuietHandler(jobkit.Handler):
    def log_message(self, fmt, *args):
        pass


@skip_without_node
class HTTPGetTodayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        self.clock = mock.patch.object(jal, "_utc_now", return_value=FIXED_NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.addCleanup(jal.reset_runtime_cache)
        jal.reset_runtime_cache()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            hdrs = dict(headers or {})
            data = None
            if body is not None:
                data = body if isinstance(body, bytes) else body.encode("utf-8")
                hdrs.setdefault("Content-Type", "application/json")
            conn.request(method, path, body=data, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
        finally:
            conn.close()

    def get_today(self, path="/api/almanac/today", headers=None):
        status, hdrs, raw = self.request("GET", path, headers=headers)
        return status, hdrs, raw, json.loads(raw.decode("utf-8"))

    def test_get_today_200_full_contract_payload(self):
        status, hdrs, raw, payload = self.get_today()
        self.assertEqual(status, 200)
        self.assertTrue(hdrs.get("content-type", "").startswith("application/json"))
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertEqual(set(payload.keys()), {"ok", "schema", "date", "timezone", "traditional",
                                               "jobAdvice", "disclaimer", "asOf"})
        self.assertEqual(payload["asOf"], "10:00")
        self.assertIs(payload["ok"], True)
        self.assertEqual(payload["schema"], "almanac-v1")
        self.assertEqual(payload["date"], FIXED_DATE)
        self.assertEqual(payload["timezone"], "Asia/Shanghai")
        trad = payload["traditional"]
        self.assertEqual(set(trad.keys()), {
            "lunarDate", "ganzhi", "solarTerm", "jianchu", "chongSha", "monthBoundary", "source", "engine",
            "dailyGanzhi", "hourGanzhi", "hourBranch", "hourLabel", "hourIndex", "hourRule", "hours",
        })
        self.assertEqual(trad["lunarDate"], "冬月十九")
        self.assertEqual(trad["ganzhi"], {"year": "丙午", "month": "庚子", "day": "乙亥"})
        self.assertEqual(trad["dailyGanzhi"], {"year": "丙午", "month": "庚子", "day": "乙亥"})
        # FIXED_NOW = 上海 10:00 → 巳时（09:00–10:59）；乙日巳时 = 辛巳（五鼠遁：乙庚丙作初）。
        self.assertEqual(trad["hourBranch"], "巳")
        self.assertEqual(trad["hourIndex"], 5)
        self.assertEqual(trad["hourLabel"], "巳时 · 09:00–10:59")
        self.assertEqual(trad["hourGanzhi"], "辛巳")
        self.assertEqual(trad["hourRule"], jal.HOUR_RULE)
        self.assertIn("子初换日", trad["hourRule"])
        self.assertEqual(len(trad["hours"]), 12)
        self.assertEqual([x["index"] for x in trad["hours"]], list(range(12)))
        self.assertEqual([i for i, x in enumerate(trad["hours"]) if x["active"]], [5])
        self.assertEqual(set(trad["hours"][0]),
                         {"index", "branch", "label", "timeGanzhi", "dayGanzhi", "start", "end", "active"})
        self.assertTrue(all(x["dayGanzhi"] == "乙亥" for x in trad["hours"]))
        self.assertEqual(trad["hours"][0]["label"], "子时 · 23:00–00:59")
        self.assertEqual(trad["hours"][0]["timeGanzhi"], "丙子")
        self.assertEqual((trad["hours"][0]["start"], trad["hours"][0]["end"]),
                         ("2026-12-26 23:00", "2026-12-27 00:59"))
        self.assertEqual((trad["hours"][11]["start"], trad["hours"][11]["end"]),
                         ("2026-12-27 21:00", "2026-12-27 22:59"))
        self.assertEqual(trad["hours"][5]["timeGanzhi"], "辛巳")
        self.assertIsNone(trad["solarTerm"])
        self.assertEqual(trad["jianchu"], "闭")
        self.assertEqual(trad["chongSha"], "冲蛇 煞西")
        self.assertEqual(trad["source"], "lunar-javascript@1.7.8")
        self.assertEqual(trad["engine"], "almanac-v1")
        self.assertEqual(trad["monthBoundary"], "节气交节日界（北京时间）")
        adv = payload["jobAdvice"]
        self.assertEqual(set(adv.keys()), {"version", "keyword", "jobDo", "jobDont", "actionTip", "note"})
        self.assertEqual(adv["version"], "job-advice-v1")
        self.assertEqual(adv["keyword"], "收束充电")
        self.assertEqual(adv["jobDo"], [
            "给自己泡杯热饮，听一首喜欢的歌",
            "把今天的求职进展简单记两笔，然后合上电脑",
            "把明天的第一件事写下来，今晚就不再想它",
        ])
        self.assertEqual(adv["jobDont"], [
            "拿别人的好消息和自己比较到失眠",
            "深夜还在一遍遍刷新招聘软件和未读消息",
            "把休息当成偷懒，带愧疚地刷手机到凌晨",
        ])
        self.assertEqual(adv["actionTip"], [
            "给今天写一句不带评价的记录",
            "如果还睡不着，就起来翻几页轻松的书",
            "睡前做三轮缓慢的深呼吸，把注意力放回身体",
        ])
        self.assertEqual(adv["note"], "自建求职行动提醒，非传统宜忌；不预测录用")
        self.assertEqual(payload["disclaimer"], jal.DISCLAIMER)
        self.assertIn("lunar-javascript", payload["disclaimer"])
        self.assertIn("年柱以立春换年，月柱按节令换月", payload["disclaimer"])
        self.assertNotIn("年柱月柱以立春为界", payload["disclaimer"])
        # 约定字段之外不暴露内部信息/随机种子/用户
        for leaked in ("seed", "seedHex", "userId", "ids", "ai_config", "api_key", "traceback",
                       "jobkit_almanac", "pickCount", "libraryDayExact", "libraryTimeGanzhi",
                       "dayExactAgrees", "hourAgrees", "branchAgrees"):
            self.assertNotIn(leaked, raw.decode("utf-8"), leaked)
        self.assertNotIn("seed", payload)
        self.assertNotIn("ids", payload)
        # 中文不被转义成 \uXXXX
        self.assertNotIn(b"\\u51ac", raw)

    def test_get_today_midnight_boundary_utc_plus_8(self):
        with mock.patch.object(jal, "_utc_now", return_value=dt.datetime(2026, 12, 26, 15, 59, 59, tzinfo=dt.timezone.utc)):
            status, _, _, payload = self.get_today()
            self.assertEqual(status, 200)
            self.assertEqual(payload["date"], "2026-12-26")
            self.assertEqual(payload["asOf"], "23:59")
            # 23:59 上海：时柱/日柱按子初换日为次日乙亥日；日级主签日柱仍甲戌（dailyGanzhi）。
            self.assertEqual(payload["traditional"]["dailyGanzhi"], {"year": "丙午", "month": "庚子", "day": "甲戌"})
            self.assertEqual(payload["traditional"]["ganzhi"]["day"], "乙亥")
            self.assertEqual(payload["traditional"]["hourGanzhi"], "丙子")
            self.assertEqual(payload["traditional"]["hourIndex"], 0)
            self.assertEqual(payload["traditional"]["hourLabel"], "子时 · 23:00–00:59")
            self.assertEqual(payload["traditional"]["lunarDate"], "冬月十八")
            self.assertEqual(payload["traditional"]["jianchu"], "开")
            self.assertEqual(payload["traditional"]["hours"][0]["start"], "2026-12-26 23:00")
            self.assertTrue(all(x["dayGanzhi"] == "乙亥" for x in payload["traditional"]["hours"]))
            self.assertEqual(payload["jobAdvice"]["keyword"], "开放连接")
        with mock.patch.object(jal, "_utc_now", return_value=dt.datetime(2026, 12, 26, 16, 0, 0, tzinfo=dt.timezone.utc)):
            status, _, _, payload = self.get_today()
            self.assertEqual(status, 200)
            self.assertEqual(payload["date"], "2026-12-27")
            self.assertEqual(payload["asOf"], "00:00")
            self.assertEqual(payload["traditional"]["dailyGanzhi"]["day"], "乙亥")
            self.assertEqual(payload["traditional"]["ganzhi"]["day"], "乙亥")
            self.assertEqual(payload["traditional"]["hourGanzhi"], "丙子")
            self.assertEqual(payload["traditional"]["hourIndex"], 0)
            self.assertEqual(payload["traditional"]["lunarDate"], "冬月十九")

    def test_get_ignores_browser_reported_date_query_and_headers(self):
        status, _, _, payload = self.get_today("/api/almanac/today?date=2025-01-01",
                                               headers={"X-Date": "2025-01-01", "X-Timezone": "UTC",
                                                        "X-User-Id": "attacker"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["date"], FIXED_DATE)
        self.assertEqual(payload["traditional"]["ganzhi"]["day"], "乙亥")
        status, _, _, payload2 = self.get_today("/api/almanac/today")
        self.assertEqual(payload, payload2, "query/header 不得影响盘面")

    def test_get_does_not_call_ai(self):
        def boom(*args, **kwargs):  # noqa: ANN001
            raise AssertionError("GET /api/almanac/today 不应触发 AI")
        with mock.patch.object(jal, "AI_CALLER", boom):
            status, _, _, payload = self.get_today()
        self.assertEqual(status, 200)
        self.assertNotIn("usedAi", payload)
        self.assertNotIn("text", payload)

    def test_get_is_readonly_no_files_changed(self):
        self.get_today()  # 预热（首次探测只写进程内缓存）
        before_data, before_profile = snapshot_tree(DATA), snapshot_tree(PROFILE)
        for _ in range(2):
            status, _, _, payload = self.get_today()
            self.assertEqual(status, 200)
        status, _, raw = self.request("POST", "/api/almanac/interpret", body=json.dumps({"date": FIXED_DATE}))
        self.assertEqual(status, 200)
        after_data, after_profile = snapshot_tree(DATA), snapshot_tree(PROFILE)
        self.assertEqual(before_data, after_data, "GET/POST 不应写入 data/")
        self.assertEqual(before_profile, after_profile, "GET/POST 不应写入 profile/")

    def test_get_503_when_no_node_available(self):
        with mock.patch.dict(os.environ, {"JOBKIT_NODE": "", "PATH": "/nonexistent"}, clear=False), \
             mock.patch.object(jal, "TRUSTED_NODE_CANDIDATES", ()):
            jal.reset_runtime_cache()
            status, hdrs, raw, payload = self.get_today()
            self.assertEqual(status, 503)
            self.assertTrue(hdrs.get("content-type", "").startswith("application/json"))
            self.assertEqual(payload, {"ok": False, "unavailable": True, "error": "历法暂不可用"})
            self.assertNotIn(b"Traceback", raw)
            self.assertNotIn(b"jobkit", raw)
        jal.reset_runtime_cache()
        # 恢复后 GET 仍可用（不把 503 缓存成永久状态）
        status, _, _, payload = self.get_today()
        self.assertEqual(status, 200)
        self.assertEqual(payload["date"], FIXED_DATE)

    def test_get_503_when_node_override_invalid_not_crash(self):
        with mock.patch.dict(os.environ, {"JOBKIT_NODE": "/nonexistent/node", "PATH": "/usr/bin:/bin"}, clear=False):
            jal.reset_runtime_cache()
            status, _, raw, payload = self.get_today()
            self.assertEqual(status, 503)
            self.assertEqual(payload, jal.UNAVAILABLE_PAYLOAD)
        jal.reset_runtime_cache()

    def test_get_503_when_fake_node_returns_wrong_payload(self):
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "node"
            fake.write_text(
                "#!/bin/sh\n"
                "echo '{\"ok\":true,\"engine\":\"almanac-v1\",\"lunarVersion\":\"1.7.8\","
                "\"adviceVersion\":\"job-advice-v1\",\"node\":\"fake\"}'\n",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            with mock.patch.dict(os.environ, {"JOBKIT_NODE": str(fake)}, clear=False):
                jal.reset_runtime_cache()
                # probe 通过（version 输出合法），但 day 输出无法通过 compute_day 校验 → 503
                self.assertTrue(jal.probe(force=True)["ok"])
                status, _, raw, payload = self.get_today()
                self.assertEqual(status, 503)
                self.assertEqual(payload, jal.UNAVAILABLE_PAYLOAD)
        jal.reset_runtime_cache()
        status, _, _, payload = self.get_today()
        self.assertEqual(status, 200)

    def test_get_503_when_runner_missing(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(jal, "ENGINE_PATH", Path(td) / "nope.js"):
                jal.reset_runtime_cache()
                status, _, raw, payload = self.get_today()
                self.assertEqual(status, 503)
                self.assertEqual(payload, jal.UNAVAILABLE_PAYLOAD)
        jal.reset_runtime_cache()

    def test_get_503_when_vendor_tampered(self):
        with tempfile.TemporaryDirectory() as td:
            tampered = Path(td) / "lunar.js"
            tampered.write_bytes((VENDOR / "lunar.js").read_bytes() + b"\n// tampered\n")
            with mock.patch.object(jal, "VENDOR_LUNAR_JS", tampered):
                jal.reset_runtime_cache()
                status, _, raw, payload = self.get_today()
                self.assertEqual(status, 503)
                self.assertEqual(payload, jal.UNAVAILABLE_PAYLOAD)
        jal.reset_runtime_cache()
        self.assertEqual(self.get_today()[0], 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
