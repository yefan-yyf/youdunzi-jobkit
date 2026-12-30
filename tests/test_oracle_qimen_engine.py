"""oracle_qimen.js 的端到端契约测试（stdlib unittest；通过 subprocess 调用 Node）。

运行:
    python3 -m unittest tests.test_oracle_qimen_engine -v
或:
    python3 -m unittest discover -s tests -p 'test_oracle_qimen_engine.py' -v

固定口径（详见 oracle_qimen.js 文件头与 vendor/*/VENDORING.md）:
- 时家转盘 + 拆补法，Asia/Shanghai 墙钟，公历 1900–2100；
- 四柱: lunar-javascript sect1（23:00 子初换日）；
- 定局: bigfishmarquis-qimen chaiBuJuByGanZhi(上一节气, sect2 未换日日柱, hour)；
  hour>=23 由 bigfish 自行加一天，与 sect1 日柱等价（见 test_zi_hour_*）；
- 排盘: qimen-dunjia generateQimenChart + chartToObject；
- 值符落中五 → 寄坤二宫（in_center=true）；值使自中五起算，落中五 → 寄坤二宫；
- 神名归一: 勾陈→白虎、朱雀→玄武；繁体门/星/神/方位归一到简体。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from collections import namedtuple
from datetime import datetime as _datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "oracle_qimen.js"
VENDOR = ROOT / "vendor"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _locate_node():
    """优先复用求职工作台的 Node 定位逻辑；失败再退回环境变量/固定路径。"""
    env_node = os.environ.get("JOBKIT_NODE") or os.environ.get("NODE")
    if env_node and os.path.isfile(env_node) and os.access(env_node, os.X_OK):
        return env_node
    try:
        import jobkit_almanac  # type: ignore

        found = jobkit_almanac.locate_node()
        if found and os.path.isfile(found):
            return str(found)
    except Exception:
        pass
    which = shutil.which("node")
    if which:
        return which
    return None


NODE = _locate_node()
NO_NODE_REASON = "未找到可用 Node.js 运行时（设置 JOBKIT_NODE 或 NODE）"

STEMS = list("甲乙丙丁戊己庚辛壬癸")
BRANCHES = list("子丑寅卯辰巳午未申酉戌亥")
STARS = ["天蓬", "天任", "天冲", "天辅", "天英", "天芮", "天柱", "天心", "天禽"]
DOORS = ["休门", "生门", "伤门", "杜门", "景门", "死门", "惊门", "开门"]
DEITIES = ["值符", "腾蛇", "太阴", "六合", "白虎", "玄武", "九地", "九天"]
TERMS = [
    "立春", "雨水", "惊蛰", "春分", "清明", "谷雨", "立夏", "小满", "芒种", "夏至", "小暑", "大暑",
    "立秋", "处暑", "白露", "秋分", "寒露", "霜降", "立冬", "小雪", "大雪", "冬至", "小寒", "大寒",
]
PALACE_NAMES = {1: "坎", 2: "坤", 3: "震", 4: "巽", 5: "中", 6: "乾", 7: "兑", 8: "艮", 9: "离"}
DIRECTIONS = {1: "北", 2: "西南", 3: "东", 4: "东南", 5: "中", 6: "西北", 7: "西", 8: "东北", 9: "南"}
VOID_POSITIONS = {
    "东", "东北东", "东南东", "北", "北北东", "北北西",
    "南", "南南东", "南南西", "西", "西北西", "西南西",
}
# 六甲旬空（独立于引擎的查表，用于交叉核对 void.hour == XUN_VOID[void.xun.hour]）。
XUN_VOID = {
    "甲子": ["戌", "亥"], "甲戌": ["申", "酉"], "甲申": ["午", "未"],
    "甲午": ["辰", "巳"], "甲辰": ["寅", "卯"], "甲寅": ["子", "丑"],
}
# 旬首所遁六仪（甲子戊、甲戌己、甲申庚、甲午辛、甲辰壬、甲寅癸）。
XUN_FU = {"甲子": "戊", "甲戌": "己", "甲申": "庚", "甲午": "辛", "甲辰": "壬", "甲寅": "癸"}
# 旬首地支在 60 甲子中的偏移：(branch_index - stem_index) % 12。
XUN_BRANCH = {0: "子", 10: "戌", 8: "申", 6: "午", 4: "辰", 2: "寅"}

BASE = {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30}
BASE_DT = "2026-12-27 11:30"
WARNING_PREFIXES = ("子初换日：", "交节边界：", "值符入中：", "值使入中：")


def payload(dt):
    """'YYYY-MM-DD HH:MM' -> qimen input dict。"""
    date, clock = dt.split(" ")
    year, month, day = (int(x) for x in date.split("-"))
    hour, minute = (int(x) for x in clock.split(":"))
    return {"year": year, "month": month, "day": day, "hour": hour, "minute": minute}


def _run(args=(), stdin_text="", env_extra=None, timeout=180):
    if not NODE:
        raise unittest.SkipTest(NO_NODE_REASON)
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [NODE, str(ENGINE), *args],
        input=stdin_text if stdin_text is not None else "",
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(ROOT),
        env=env,
        timeout=timeout,
    )


def _checked(cp):
    """成功与协议级失败都必须是：exit 0、stderr 空、stdout 恰好一行 JSON。"""
    if cp.returncode != 0:
        raise AssertionError(f"exit={cp.returncode}; stderr={cp.stderr!r}; stdout={cp.stdout!r}")
    if cp.stderr != "":
        raise AssertionError(f"stderr 应为空，实际 {cp.stderr!r}")
    if not cp.stdout.endswith("\n") or cp.stdout.count("\n") != 1:
        raise AssertionError(f"stdout 必须恰好一行 JSON，实际 {cp.stdout!r}")
    try:
        return json.loads(cp.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"stdout 不是合法 JSON: {exc}; {cp.stdout!r}")


def call_payload(data, env_extra=None):
    raw = json.dumps(data, ensure_ascii=False)
    return _checked(_run(("qimen",), raw, env_extra=env_extra))


def _without_datetime(board):
    clone = json.loads(json.dumps(board, ensure_ascii=False))
    clone.pop("datetime", None)
    return clone


def _walk(value, path=""):
    """递归产出 (path, key, value)；key 为 None 表示列表元素。"""
    if isinstance(value, dict):
        for k, v in value.items():
            p = f"{path}/{k}"
            yield p, k, v
            yield from _walk(v, p)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            p = f"{path}[{i}]"
            yield p, None, v
            yield from _walk(v, p)


# ───────────────────────────── golden 表 ─────────────────────────────
# 每行: dt, four_pillars, term, term_time, dun, ju, yuan, xun_shou, fu_shou,
#       zhi_fu(star,palace,palace_name,in_center), zhi_shi(door,palace,palace_name,in_center),
#       tian_qin(host_palace, host_name, ji_stem), warnings 前缀元组
Golden = namedtuple(
    "Golden", "dt pillars term term_time dun ju yuan xun fu zhi_fu zhi_shi tianqin warnings"
)

GOLDEN = [
    # 主金标：2026-12-27 11:30（报告 §3.3 逐宫表见 test_golden_1130_full_board）
    Golden("2026-12-27 11:30", ("丙午", "庚子", "乙亥", "壬午"), "冬至", "2026-12-22 04:50:14",
           "阳遁", 4, "下元", "甲戌", "己", ("天禽", 8, "艮", False), ("死门", 4, "巽", False),
           (8, "艮", "己"), ()),
    # 22:00 乙亥日丁亥时；值符天心坎、值使开门离
    Golden("2026-12-27 22:00", ("丙午", "庚子", "乙亥", "丁亥"), "冬至", "2026-12-22 04:50:14",
           "阳遁", 4, "下元", "甲申", "庚", ("天心", 1, "坎", False), ("开门", 9, "离", False),
           (7, "兑", "己"), ()),
    # 23:00 子初换日 → 丙子日戊子时；sect2 未换日日柱 + hour>=23 由 bigfish 加一天
    Golden("2026-12-27 23:00", ("丙午", "庚子", "丙子", "戊子"), "冬至", "2026-12-22 04:50:14",
           "阳遁", 4, "下元", "甲申", "庚", ("天心", 4, "巽", False), ("开门", 1, "坎", False),
           (8, "艮", "己"), ("子初换日：",)),
    Golden("2026-12-27 23:30", ("丙午", "庚子", "丙子", "戊子"), "冬至", "2026-12-22 04:50:14",
           "阳遁", 4, "下元", "甲申", "庚", ("天心", 4, "巽", False), ("开门", 1, "坎", False),
           (8, "艮", "己"), ("子初换日：",)),
    # 2026-02-04 立春 04:02:08：03:00/04:00 仍大寒阳3上；值使伤门入中 → 寄坤2（in_center）
    Golden("2026-02-04 03:00", ("乙巳", "己丑", "己酉", "丙寅"), "大寒", "2026-01-20 09:44:56",
           "阳遁", 3, "上元", "甲子", "戊", ("天冲", 1, "坎", False), ("伤门", 2, "坤", True),
           (4, "巽", "庚"), ("值使入中：",)),
    Golden("2026-02-04 04:00", ("乙巳", "己丑", "己酉", "丙寅"), "大寒", "2026-01-20 09:44:56",
           "阳遁", 3, "上元", "甲子", "戊", ("天冲", 1, "坎", False), ("伤门", 2, "坤", True),
           (4, "巽", "庚"), ("值使入中：",)),
    # 05:00 立春后：值符天任入中 → 寄坤2（in_center）；值使生门落坤2（非入中，是宫位本落）
    Golden("2026-02-04 05:00", ("丙午", "庚寅", "己酉", "丁卯"), "立春", "2026-02-04 04:02:08",
           "阳遁", 8, "上元", "甲子", "戊", ("天任", 2, "坤", True), ("生门", 2, "坤", False),
           (8, "艮", "丁"), ("值符入中：",)),
    # 10:00（同上局）：值符天任落离9、值使生门落巽4（与 05:00 不同，用实际输出）
    Golden("2026-02-04 10:00", ("丙午", "庚寅", "己酉", "己巳"), "立春", "2026-02-04 04:02:08",
           "阳遁", 8, "上元", "甲子", "戊", ("天任", 9, "离", False), ("生门", 4, "巽", False),
           (1, "坎", "丁"), ()),
    Golden("2026-12-21 10:00", ("丙午", "庚子", "己巳", "己巳"), "大雪", "2026-12-07 10:52:32",
           "阴遁", 7, "中元", "甲子", "戊", ("天柱", 6, "乾", False), ("惊门", 2, "坤", False),
           (7, "兑", "庚"), ()),
    Golden("2026-12-22 00:30", ("丙午", "庚子", "庚午", "丙子"), "大雪", "2026-12-07 10:52:32",
           "阴遁", 7, "中元", "甲戌", "己", ("天心", 9, "离", False), ("开门", 4, "巽", False),
           (3, "震", "庚"), ()),
    Golden("2026-12-22 05:00", ("丙午", "庚子", "庚午", "己卯"), "冬至", "2026-12-22 04:50:14",
           "阳遁", 7, "中元", "甲戌", "己", ("天任", 8, "艮", False), ("生门", 4, "巽", False),
           (2, "坤", "丙"), ("交节边界：",)),
    Golden("2026-08-05 10:00", ("丙午", "乙未", "辛亥", "癸巳"), "大暑", "2026-07-23 03:13:05",
           "阴遁", 7, "上元", "甲申", "庚", ("天禽", 2, "坤", False), ("死门", 2, "坤", True),
           (2, "坤", "庚"), ("值使入中：",)),
    Golden("2026-07-06 10:00", ("丙午", "甲午", "辛巳", "癸巳"), "夏至", "2026-06-21 16:24:30",
           "阴遁", 9, "上元", "甲申", "庚", ("天柱", 4, "巽", False), ("惊门", 7, "兑", False),
           (3, "震", "壬"), ()),
    # 支持范围两端（1900–2100）
    Golden("1900-01-01 00:00", ("己亥", "丙子", "甲戌", "甲子"), "冬至", "1899-12-22 08:56:12",
           "阳遁", 4, "下元", "甲子", "戊", ("天辅", 4, "巽", False), ("杜门", 4, "巽", False),
           (2, "坤", "己"), ()),
    Golden("1900-02-28 23:30", ("庚子", "戊寅", "癸酉", "壬子"), "雨水", "1900-02-19 10:01:14",
           "阳遁", 6, "中元", "甲辰", "壬", ("天蓬", 1, "坎", False), ("休门", 9, "离", False),
           (2, "坤", "乙"), ("子初换日：",)),
    Golden("1900-03-01 00:00", ("庚子", "戊寅", "癸酉", "壬子"), "雨水", "1900-02-19 10:01:14",
           "阳遁", 6, "中元", "甲辰", "壬", ("天蓬", 1, "坎", False), ("休门", 9, "离", False),
           (2, "坤", "乙"), ()),
    Golden("2100-02-28 10:00", ("庚申", "戊寅", "辛丑", "癸巳"), "雨水", "2100-02-18 22:37:15",
           "阳遁", 6, "中元", "甲申", "庚", ("天任", 2, "坤", False), ("生门", 8, "艮", False),
           (8, "艮", "乙"), ()),
    Golden("2100-12-31 23:59", ("庚申", "戊子", "戊申", "壬子"), "冬至", "2100-12-22 03:50:52",
           "阳遁", 4, "下元", "甲辰", "壬", ("天任", 8, "艮", False), ("生门", 7, "兑", False),
           (2, "坤", "己"), ("子初换日：",)),
]

# 2026-12-27 11:30 逐宫（宫号: star, door, deity, heaven_stem, earth_stem），报告 §3.3。
EXPECTED_1130 = {
    1: ("天英", "伤门", "九天", "癸", "丁"),
    2: ("天任", "开门", "白虎", "壬", "丙"),
    3: ("天柱", "景门", "腾蛇", "辛", "乙"),
    4: ("天心", "死门", "太阴", "庚", "戊"),
    5: ("天禽", "", "", "己", "己"),
    6: ("天辅", "生门", "九地", "戊", "庚"),
    7: ("天冲", "休门", "玄武", "乙", "辛"),
    8: ("天芮", "杜门", "值符", "丙", "壬"),
    9: ("天蓬", "惊门", "六合", "丁", "癸"),
}


@unittest.skipUnless(NODE, NO_NODE_REASON)
class GoldenBoardTests(unittest.TestCase):
    """金标盘（来源：研发报告 + 三库对拍；全部先跑实际输出再固化为断言）。"""

    def test_golden_matrix(self):
        for g in GOLDEN:
            with self.subTest(datetime=g.dt):
                res = call_payload(payload(g.dt))
                self.assertIs(res.get("ok"), True, msg=res)
                b = res["board"]
                self.assertEqual(b["datetime"], g.dt)
                self.assertEqual(
                    [b["four_pillars"][k] for k in ("year", "month", "day", "hour")], list(g.pillars)
                )
                self.assertEqual(b["solar_term"], {"name": g.term, "time": g.term_time})
                self.assertEqual(
                    (b["method"]["dun"], b["method"]["ju"], b["method"]["yuan"]),
                    (g.dun, g.ju, g.yuan),
                )
                self.assertEqual(b["method"]["dunju"], f"{g.dun}{g.ju}局·{g.yuan}")
                self.assertEqual((b["xun_shou"], b["fu_shou"]), (g.xun, g.fu))
                zf = b["zhi_fu"]
                self.assertEqual(
                    (zf["star"], zf["palace"], zf["palace_name"], zf["in_center"]), g.zhi_fu
                )
                zs = b["zhi_shi"]
                self.assertEqual(
                    (zs["door"], zs["palace"], zs["palace_name"], zs["in_center"]), g.zhi_shi
                )
                tq = b["tian_qin"]
                self.assertEqual((tq["palace"], tq["palace_name"], tq["ji_stem"]), g.tianqin)
                host = b["palaces"][tq["palace"] - 1]
                self.assertEqual(host["palace"], tq["palace"])
                self.assertEqual(host["star"], "天芮")
                self.assertEqual(host["ji_stem"], tq["ji_stem"])
                self.assertEqual(host["ji_star"], "天禽")
                self.assertEqual(
                    len(res["warnings"]), len(g.warnings), msg=f"warnings={res['warnings']}"
                )
                for w, prefix in zip(res["warnings"], g.warnings):
                    self.assertTrue(w.startswith(prefix), msg=(w, prefix))

    def test_golden_1130_full_board(self):
        """2026-12-27 11:30 逐宫与报告 §3.3 表完全一致。"""
        res = call_payload(BASE)
        self.assertIs(res.get("ok"), True)
        self.assertEqual(res["warnings"], [])
        b = res["board"]
        self.assertEqual(b["timezone"], "Asia/Shanghai")
        self.assertEqual(b["utc_offset"], "+08:00")
        self.assertEqual([p["palace"] for p in b["palaces"]], list(range(1, 10)))
        for p in b["palaces"]:
            n = p["palace"]
            with self.subTest(palace=n):
                self.assertEqual(
                    (p["star"], p["door"], p["deity"], p["heaven_stem"], p["earth_stem"]),
                    EXPECTED_1130[n],
                )
                self.assertEqual(p["name"], PALACE_NAMES[n])
                self.assertEqual(p["direction"], DIRECTIONS[n])
                self.assertIs(p["is_center"], n == 5)
                self.assertEqual(p["raw"]["position"], PALACE_NAMES[n])
        # 中五：天禽本宫、无门无神；天禽/寄干在艮8（天芮宫）
        p5 = b["palaces"][4]
        self.assertEqual(p5["star"], "天禽")
        self.assertEqual((p5["door"], p5["deity"]), ("", ""))
        self.assertEqual((p5["heaven_stem"], p5["earth_stem"]), ("己", "己"))
        self.assertIsNone(p5["ji_stem"])
        self.assertIsNone(p5["ji_star"])
        self.assertTrue(any("无门" in note for note in p5["notes"]), msg=p5["notes"])
        p8 = b["palaces"][7]
        self.assertEqual(p8["star"], "天芮")
        self.assertEqual(p8["ji_star"], "天禽")
        self.assertEqual(p8["ji_stem"], "己")
        self.assertTrue(any("天禽寄宫" in note for note in p8["notes"]), msg=p8["notes"])
        self.assertEqual(
            b["center"],
            {
                "palace": 5, "name": "中", "star": "天禽", "door": "", "deity": "",
                "heaven_stem": "己", "earth_stem": "己",
                "ji_gong": "艮", "ji_gong_palace": 8, "ji_stem": "己",
            },
        )
        self.assertEqual(
            b["tian_qin"],
            {"star": "天禽", "host_star": "天芮", "palace": 8, "palace_name": "艮", "ji_stem": "己"},
        )
        self.assertEqual(
            b["zhi_fu"], {"star": "天禽", "palace": 8, "palace_name": "艮", "in_center": False}
        )
        self.assertEqual(
            b["zhi_shi"], {"door": "死门", "palace": 4, "palace_name": "巽", "in_center": False}
        )
        # 四柱旬空：年甲辰旬空寅卯、月甲午旬空辰巳、日/时甲戌旬空申酉
        self.assertEqual(
            b["void"]["xun"], {"year": "甲辰", "month": "甲午", "day": "甲戌", "hour": "甲戌"}
        )
        self.assertEqual(b["void"]["year"], ["寅", "卯"])
        self.assertEqual(b["void"]["month"], ["辰", "巳"])
        self.assertEqual(b["void"]["day"], ["申", "酉"])
        self.assertEqual(b["void"]["hour"], ["申", "酉"])
        self.assertEqual(b["void"]["positions"]["year"], {"gu": ["东北东", "东"], "xu": ["西南西", "西"]})
        self.assertEqual(b["void"]["positions"]["month"], {"gu": ["东南东", "南南东"], "xu": ["西北西", "北北西"]})
        self.assertEqual(b["void"]["positions"]["day"], {"gu": ["西南西", "西"], "xu": ["东北东", "东"]})
        self.assertEqual(b["void"]["positions"]["hour"], {"gu": ["西南西", "西"], "xu": ["东北东", "东"]})

    def test_golden_1130_source_traceability(self):
        """原始宫序/繁体原文/神名别名必须保留在 source.raw，可追溯。"""
        res = call_payload(BASE)
        b = res["board"]
        src = b["source"]
        raw = src["raw"]
        self.assertEqual(src["order"], ["巽", "离", "坤", "震", "中", "兑", "艮", "坎", "乾"])
        self.assertEqual(
            src["palace_by_position"],
            {"巽": 4, "离": 9, "坤": 2, "震": 3, "中": 5, "兑": 7, "艮": 8, "坎": 1, "乾": 6},
        )
        self.assertEqual(raw["九星"], ["天心", "天蓬", "天任", "天柱", "天禽", "天沖", "天芮", "天英", "天輔"])
        self.assertEqual(raw["天門"], ["死門", "驚門", "開門", "景門", "", "休門", "杜門", "傷門", "生門"])
        self.assertEqual(raw["八神"], ["太陰", "六合", "勾陳", "騰蛇", "", "朱雀", "值符", "九天", "九地"])
        self.assertEqual(raw["天盤"], ["庚", "丁", "壬", "辛", "己", "乙", "丙", "癸", "戊"])
        self.assertEqual(raw["地盤"], ["戊", "癸", "丙", "乙", "己", "辛", "壬", "丁", "庚"])
        self.assertEqual(raw["方位"], ["巽", "離", "坤", "震", "中", "兌", "艮", "坎", "乾"])
        self.assertEqual(raw["天禽落宮"], "艮")
        self.assertEqual(raw["中宮寄干"], {"干": "己", "落宮": "艮"})
        self.assertEqual((raw["旬首"], raw["符首"]), ("甲戌", "己"))
        self.assertIs(raw["值符入中"], False)
        self.assertIs(raw["值使入中"], False)
        self.assertEqual(len(raw), 37)
        # 原始 八神 的勾陳/朱雀 在规范字段里被归一为白虎/玄武
        self.assertIn("勾陳", raw["八神"])
        self.assertIn("朱雀", raw["八神"])
        self.assertIn("白虎", [p["deity"] for p in b["palaces"]])
        self.assertIn("玄武", [p["deity"] for p in b["palaces"]])
        self.assertNotIn("勾陈", [p["deity"] for p in b["palaces"]])
        self.assertNotIn("朱雀", [p["deity"] for p in b["palaces"]])

    def test_engine_and_rule_tags_1130(self):
        res = call_payload(BASE)
        eng = res["engine"]
        self.assertEqual(eng["name"], "youdunzi-qimen-chaibu-hybrid")
        self.assertEqual(eng["version"], "1.0.0")
        self.assertEqual(eng["rule_version"], "qimen-chaibu-hybrid-v1")
        self.assertEqual(
            [c["name"] for c in eng["components"]],
            ["lunar-javascript", "bigfishmarquis-qimen", "qimen-dunjia"],
        )
        tags = res["rule_tags"]
        self.assertIsInstance(tags, list)
        self.assertEqual(len(tags), 18)
        blob = "\n".join(tags)
        for needle in [
            "固定流派", "时家转盘", "拆补", "勾陈→白虎", "朱雀→玄武", "中五起算",
            "寄坤二宫", "阳艮阴坤", "并非固定", "子初换日", "getPrevJieQi(false)",
            "Asia/Shanghai", "真太阳时", "sect2", "洛书宫号", "排盘：qimen-dunjia",
        ]:
            self.assertIn(needle, blob, msg=f"rule_tags 缺少 {needle}")
        for tag in tags:
            self.assertIsInstance(tag, str)
            self.assertTrue(tag)
            self.assertNotIn("\n", tag)
            self.assertRegex(tag, r"[\u4e00-\u9fff]")

    def test_zi_hour_switch_and_sect2_equivalence(self):
        """22:59→23:00 子初换日；23:00–23:59 同盘；23:30 与次日 00:30 同盘（sect1/sect2 等价）。"""
        r2259 = call_payload(payload("2026-12-27 22:59"))
        self.assertEqual(
            [r2259["board"]["four_pillars"][k] for k in ("year", "month", "day", "hour")],
            ["丙午", "庚子", "乙亥", "丁亥"],
        )
        self.assertEqual(r2259["warnings"], [])
        self.assertEqual(r2259["board"]["zhi_fu"]["star"], "天心")
        self.assertEqual(r2259["board"]["zhi_fu"]["palace"], 1)

        zi = [call_payload(payload(dt)) for dt in ("2026-12-27 23:00", "2026-12-27 23:30", "2026-12-27 23:59")]
        for res in zi:
            b = res["board"]
            self.assertEqual(
                [b["four_pillars"][k] for k in ("year", "month", "day", "hour")],
                ["丙午", "庚子", "丙子", "戊子"],
            )
            self.assertEqual(b["method"]["dunju"], "阳遁4局·下元")
            self.assertEqual(b["xun_shou"], "甲申")
            self.assertEqual(b["fu_shou"], "庚")
            self.assertEqual(len(res["warnings"]), 1)
            self.assertTrue(res["warnings"][0].startswith("子初换日："))
        ref = _without_datetime(zi[0]["board"])
        for res in zi[1:]:
            self.assertEqual(_without_datetime(res["board"]), ref)
        # 次日 00:30 同一盘面（不含 datetime），但无子初换日 warning
        nxt = call_payload(payload("2026-12-28 00:30"))
        self.assertEqual(_without_datetime(nxt["board"]), ref)
        self.assertEqual(
            [nxt["board"]["four_pillars"][k] for k in ("year", "month", "day", "hour")],
            ["丙午", "庚子", "丙子", "戊子"],
        )
        self.assertEqual(nxt["warnings"], [])
        # 22:59 与 23:00 日柱/时柱/局/值符值使不同
        self.assertNotEqual(r2259["board"]["zhi_fu"], zi[0]["board"]["zhi_fu"])

    def test_within_hour_minute_invariance(self):
        """非交节小时：11:00 / 11:30 / 11:59 盘面相同，仅 datetime/meta.input 不同。"""
        res = [call_payload(payload(f"2026-12-27 11:{m:02d}")) for m in (0, 30, 59)]
        ref = _without_datetime(res[1]["board"])
        for r in res:
            self.assertEqual(_without_datetime(r["board"]), ref)
            self.assertEqual(
                [r["board"]["four_pillars"][k] for k in ("year", "month", "day", "hour")],
                ["丙午", "庚子", "乙亥", "壬午"],
            )
            self.assertEqual(r["warnings"], [])
        self.assertEqual([r["meta"]["input"]["minute"] for r in res], [0, 30, 59])
        self.assertEqual([r["board"]["datetime"] for r in res], ["2026-12-27 11:00", "2026-12-27 11:30", "2026-12-27 11:59"])

    def test_lichun_minute_boundary_2026_02_04(self):
        """立春 2026-02-04 04:02:08；04:00/04:01/04:02 大寒阳3上，04:03 起立春阳8上。"""
        early = {}
        for minute in (0, 1, 2):
            r = call_payload(payload(f"2026-02-04 04:{minute:02d}"))
            b = r["board"]
            early[minute] = r
            with self.subTest(minute=minute):
                self.assertEqual(
                    [b["four_pillars"][k] for k in ("year", "month", "day", "hour")],
                    ["乙巳", "己丑", "己酉", "丙寅"],
                )
                self.assertEqual(b["solar_term"], {"name": "大寒", "time": "2026-01-20 09:44:56"})
                self.assertEqual(b["method"]["dunju"], "阳遁3局·上元")
                self.assertEqual((b["zhi_fu"]["star"], b["zhi_fu"]["palace"], b["zhi_fu"]["in_center"]), ("天冲", 1, False))
                self.assertEqual((b["zhi_shi"]["door"], b["zhi_shi"]["palace"], b["zhi_shi"]["in_center"]), ("伤门", 2, True))
                self.assertEqual((b["tian_qin"]["palace"], b["tian_qin"]["ji_stem"]), (4, "庚"))
                self.assertEqual(len(r["warnings"]), 1)
                self.assertTrue(r["warnings"][0].startswith("值使入中："))
        # 立春后
        post = {}
        for minute in (3, 32, 33, 59):
            r = call_payload(payload(f"2026-02-04 04:{minute:02d}"))
            post[minute] = r
            b = r["board"]
            with self.subTest(minute=minute):
                self.assertEqual(
                    [b["four_pillars"][k] for k in ("year", "month", "day", "hour")],
                    ["丙午", "庚寅", "己酉", "丙寅"],
                )
                self.assertEqual(b["solar_term"], {"name": "立春", "time": "2026-02-04 04:02:08"})
                self.assertEqual(b["method"]["dunju"], "阳遁8局·上元")
                self.assertEqual((b["zhi_fu"]["star"], b["zhi_fu"]["palace"], b["zhi_fu"]["in_center"]), ("天任", 6, False))
                self.assertEqual((b["zhi_shi"]["door"], b["zhi_shi"]["palace"], b["zhi_shi"]["in_center"]), ("生门", 1, False))
                self.assertEqual((b["tian_qin"]["palace"], b["tian_qin"]["ji_stem"]), (4, "丁"))
        # 交节边界 warning：交节后 30 分钟内（04:03、04:32 有；04:33、04:59 无）
        for minute in (3, 32):
            self.assertEqual(len(post[minute]["warnings"]), 1, msg=post[minute]["warnings"])
            self.assertTrue(post[minute]["warnings"][0].startswith("交节边界："))
        for minute in (33, 59):
            self.assertEqual(post[minute]["warnings"], [])
        # 04:03/04:32/04:33/04:59 盘面相同（同一时辰/节气/局）
        ref = _without_datetime(post[3]["board"])
        for minute in (32, 33, 59):
            self.assertEqual(_without_datetime(post[minute]["board"]), ref)
        # 04:03 与 04:00 的盘面必须不同（节气/局切换）
        self.assertNotEqual(_without_datetime(early[2]["board"]), ref)
        # 05:00 立春后：天任值符入中寄坤2；生门值使落坤2（非入中）；10:00 天任9离/生门4巽
        r0500 = call_payload(payload("2026-02-04 05:00"))
        b = r0500["board"]
        self.assertEqual([b["four_pillars"][k] for k in ("year", "month", "day", "hour")], ["丙午", "庚寅", "己酉", "丁卯"])
        self.assertEqual((b["zhi_fu"]["star"], b["zhi_fu"]["palace"], b["zhi_fu"]["palace_name"], b["zhi_fu"]["in_center"]), ("天任", 2, "坤", True))
        self.assertEqual((b["zhi_shi"]["door"], b["zhi_shi"]["palace"], b["zhi_shi"]["palace_name"], b["zhi_shi"]["in_center"]), ("生门", 2, "坤", False))
        self.assertEqual((b["tian_qin"]["palace"], b["tian_qin"]["palace_name"], b["tian_qin"]["ji_stem"]), (8, "艮", "丁"))
        self.assertEqual(len(r0500["warnings"]), 1)
        self.assertTrue(r0500["warnings"][0].startswith("值符入中："))
        self.assertEqual(b["palaces"][1]["deity"], "值符")  # 入中值符寄坤2，盘面坤2带值符
        self.assertIn("值符入中", " ".join(b["palaces"][1]["notes"]))
        r1000 = call_payload(payload("2026-02-04 10:00"))
        b = r1000["board"]
        self.assertEqual([b["four_pillars"][k] for k in ("year", "month", "day", "hour")], ["丙午", "庚寅", "己酉", "己巳"])
        self.assertEqual((b["zhi_fu"]["star"], b["zhi_fu"]["palace"], b["zhi_fu"]["in_center"]), ("天任", 9, False))
        self.assertEqual((b["zhi_shi"]["door"], b["zhi_shi"]["palace"], b["zhi_shi"]["in_center"]), ("生门", 4, False))
        self.assertEqual(r1000["warnings"], [])

    def test_dongzhi_minute_boundary_2026_12_22(self):
        """冬至 2026-12-22 04:50:14；04:50 大雪阴7中，04:51 起冬至阳7中。"""
        before = call_payload(payload("2026-12-22 04:50"))
        b = before["board"]
        self.assertEqual([b["four_pillars"][k] for k in ("year", "month", "day", "hour")], ["丙午", "庚子", "庚午", "戊寅"])
        self.assertEqual(b["solar_term"], {"name": "大雪", "time": "2026-12-07 10:52:32"})
        self.assertEqual(b["method"]["dunju"], "阴遁7局·中元")
        self.assertEqual((b["zhi_fu"]["star"], b["zhi_fu"]["palace"], b["zhi_fu"]["in_center"]), ("天心", 7, False))
        self.assertEqual((b["zhi_shi"]["door"], b["zhi_shi"]["palace"], b["zhi_shi"]["in_center"]), ("开门", 2, False))
        self.assertEqual((b["tian_qin"]["palace"], b["tian_qin"]["ji_stem"]), (9, "庚"))
        self.assertEqual(before["warnings"], [])

        after = call_payload(payload("2026-12-22 04:51"))
        b = after["board"]
        self.assertEqual([b["four_pillars"][k] for k in ("year", "month", "day", "hour")], ["丙午", "庚子", "庚午", "戊寅"])
        self.assertEqual(b["solar_term"], {"name": "冬至", "time": "2026-12-22 04:50:14"})
        self.assertEqual(b["method"]["dunju"], "阳遁7局·中元")
        self.assertEqual((b["zhi_fu"]["star"], b["zhi_fu"]["palace"], b["zhi_fu"]["in_center"]), ("天任", 7, False))
        self.assertEqual((b["zhi_shi"]["door"], b["zhi_shi"]["palace"], b["zhi_shi"]["in_center"]), ("生门", 3, False))
        self.assertEqual((b["tian_qin"]["palace"], b["tian_qin"]["ji_stem"]), (3, "丙"))
        self.assertEqual(len(after["warnings"]), 1)
        self.assertTrue(after["warnings"][0].startswith("交节边界："))
        # 05:00 同冬至盘（庚午日己卯时），交节 10 分钟 → 仍有边界 warning
        r0500 = call_payload(payload("2026-12-22 05:00"))
        b5 = r0500["board"]
        self.assertEqual([b5["four_pillars"][k] for k in ("year", "month", "day", "hour")], ["丙午", "庚子", "庚午", "己卯"])
        self.assertEqual(b5["method"]["dunju"], "阳遁7局·中元")
        self.assertEqual((b5["zhi_fu"]["star"], b5["zhi_fu"]["palace"], b5["zhi_fu"]["in_center"]), ("天任", 8, False))
        self.assertEqual((b5["zhi_shi"]["door"], b5["zhi_shi"]["palace"], b5["zhi_shi"]["in_center"]), ("生门", 4, False))
        self.assertEqual((b5["tian_qin"]["palace"], b5["tian_qin"]["ji_stem"]), (2, "丙"))
        self.assertNotEqual(_without_datetime(b), _without_datetime(b5))  # 04:51 戊寅时 vs 05:00 己卯时
        self.assertEqual(len(r0500["warnings"]), 1)
        self.assertTrue(r0500["warnings"][0].startswith("交节边界："))
        # 00:30 大雪阴7中（金标表已含，此处补一条直接断言）
        r0030 = call_payload(payload("2026-12-22 00:30"))
        self.assertEqual(r0030["board"]["solar_term"], {"name": "大雪", "time": "2026-12-07 10:52:32"})
        self.assertEqual(r0030["board"]["method"]["dunju"], "阴遁7局·中元")
        self.assertEqual(r0030["warnings"], [])

    def test_tianqin_zhifu_is_not_fixed_yang_gen_yin_kun(self):
        """“阳艮阴坤”不是通用规则：天禽为值符时随天芮落宫（反例阳遁坎1、阴遁坎1）。"""
        for dt, dun in (("2026-01-01 01:00", "阳遁"), ("2026-06-22 10:00", "阴遁")):
            with self.subTest(datetime=dt):
                res = call_payload(payload(dt))
                b = res["board"]
                self.assertEqual(b["method"]["dun"], dun)
                self.assertEqual(b["zhi_fu"]["star"], "天禽")
                self.assertEqual(b["zhi_fu"]["palace"], 1)
                self.assertEqual(b["zhi_fu"]["palace_name"], "坎")
                self.assertIs(b["zhi_fu"]["in_center"], False)
                self.assertEqual(b["tian_qin"]["palace"], 1)
                self.assertEqual(b["tian_qin"]["palace_name"], "坎")
                self.assertEqual(b["palaces"][0]["star"], "天芮")
                self.assertEqual(b["palaces"][0]["ji_star"], "天禽")
                self.assertEqual(res["warnings"], [])
        tags = "\n".join(call_payload(BASE)["rule_tags"])
        self.assertIn("并非固定“阳艮阴坤”", tags)

    def test_zhifu_and_zhishi_center_are_marked_in_center(self):
        """值符/值使入中：palace=2/坤、in_center=true、warning 与 notes 同时标注；值使中五起算。"""
        # 值使入中：2026-02-04 03:00（伤门）、2026-08-05 10:00（死门）
        for dt, star, palace, door in (
            ("2026-02-04 03:00", "天冲", 1, "伤门"),
            ("2026-08-05 10:00", "天禽", 2, "死门"),
        ):
            with self.subTest(datetime=dt):
                res = call_payload(payload(dt))
                b = res["board"]
                self.assertEqual((b["zhi_fu"]["star"], b["zhi_fu"]["palace"], b["zhi_fu"]["in_center"]), (star, palace, False))
                self.assertEqual((b["zhi_shi"]["door"], b["zhi_shi"]["palace"], b["zhi_shi"]["palace_name"], b["zhi_shi"]["in_center"]), (door, 2, "坤", True))
                self.assertTrue(any(w.startswith("值使入中：") for w in res["warnings"]), msg=res["warnings"])
                self.assertIn("值使入中", " ".join(b["palaces"][1]["notes"]))
                self.assertEqual(b["source"]["raw"]["值使入中"], True)
                self.assertEqual(b["source"]["raw"]["值使落宮"], "坤")
        # 值符入中：2026-02-04 05:00
        r = call_payload(payload("2026-02-04 05:00"))
        b = r["board"]
        self.assertEqual((b["zhi_fu"]["palace"], b["zhi_fu"]["palace_name"], b["zhi_fu"]["in_center"]), (2, "坤", True))
        self.assertIs(b["zhi_shi"]["in_center"], False)
        self.assertTrue(any(w.startswith("值符入中：") for w in r["warnings"]))
        self.assertEqual(b["source"]["raw"]["值符入中"], True)
        self.assertEqual(b["source"]["raw"]["值符落宮"], "坤")
        # 11:30 值使死门不在中五：死门落巽4（由时宫起算，不是值使“死门本宫”）；真正入中见上。
        r1130 = call_payload(BASE)
        self.assertEqual((r1130["board"]["zhi_shi"]["door"], r1130["board"]["zhi_shi"]["palace"], r1130["board"]["zhi_shi"]["in_center"]), ("死门", 4, False))
        self.assertFalse(any("入中" in w for w in r1130["warnings"]))

    def test_support_range_boundaries_and_center_values(self):
        """1900-01-01 00:00 与 2100-12-31 23:59 可用（金标表），并验证极端闰年规则。"""
        r0 = call_payload(payload("1900-01-01 00:00"))
        self.assertEqual(r0["meta"]["input"], {"year": 1900, "month": 1, "day": 1, "hour": 0, "minute": 0})
        self.assertEqual(r0["board"]["datetime"], "1900-01-01 00:00")
        r1 = call_payload(payload("2100-12-31 23:59"))
        self.assertEqual(r1["meta"]["input"], {"year": 2100, "month": 12, "day": 31, "hour": 23, "minute": 59})
        self.assertEqual(r1["board"]["datetime"], "2100-12-31 23:59")
        # 1900 与 2100 都不是闰年，1900-02-29 / 2100-02-29 必须拒绝（见 InputValidationTests）；
        # 2000 是闰年、2024 是闰年，2 月 29 日必须接受。
        for y in (2000, 2024):
            res = call_payload({"year": y, "month": 2, "day": 29, "hour": 12, "minute": 0})
            self.assertIs(res["ok"], True)
            self.assertEqual(res["board"]["datetime"], f"{y}-02-29 12:00")


@unittest.skipUnless(NODE, NO_NODE_REASON)
class SchemaContractTests(unittest.TestCase):
    """输出 schema：键、类型、取值范围与跨字段一致性；五组不同盘面样本。"""

    SAMPLES = ["2026-12-27 11:30", "2026-12-27 23:30", "2026-02-04 03:00", "2026-02-04 05:00", "2026-08-05 10:00"]

    @classmethod
    def setUpClass(cls):
        cls.results = {dt: call_payload(payload(dt)) for dt in cls.SAMPLES}

    def _assert_board(self, res, dt):
        self.assertIs(res["ok"], True)
        self.assertEqual(res["module"], "qimen")
        b = res["board"]
        self.assertTrue(
            {
                "datetime", "timezone", "utc_offset", "four_pillars", "solar_term", "method",
                "xun_shou", "fu_shou", "zhi_fu", "zhi_shi", "palaces", "center", "tian_qin",
                "void", "source",
            }
            <= set(b),
            msg=f"board keys={sorted(b)}",
        )
        self.assertEqual(b["datetime"], dt)
        self.assertEqual(b["timezone"], "Asia/Shanghai")
        self.assertEqual(b["utc_offset"], "+08:00")
        self.assertRegex(b["datetime"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

        # four_pillars
        fp = b["four_pillars"]
        self.assertEqual(set(fp), {"year", "month", "day", "hour"})
        for key, pillar in fp.items():
            self.assertRegex(pillar, r"^[\u4e00-\u9fa5]{2}$")
            stem, branch = pillar[0], pillar[1]
            self.assertIn(stem, STEMS)
            self.assertIn(branch, BRANCHES)
            # 合法干支：阳干配阳支、阴干配阴支（0-based 索引同奇偶）
            self.assertEqual(STEMS.index(stem) % 2, BRANCHES.index(branch) % 2, msg=pillar)
        inp = res["meta"]["input"]
        self.assertEqual(
            b["datetime"],
            f"{inp['year']:04d}-{inp['month']:02d}-{inp['day']:02d} {inp['hour']:02d}:{inp['minute']:02d}",
        )

        # solar_term
        term = b["solar_term"]
        self.assertEqual(set(term), {"name", "time"})
        self.assertIn(term["name"], TERMS)
        self.assertRegex(term["time"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        input_dt = _datetime.strptime(b["datetime"], "%Y-%m-%d %H:%M")
        term_dt = _datetime.strptime(term["time"], "%Y-%m-%d %H:%M:%S")
        gap = (input_dt - term_dt).total_seconds()
        self.assertGreaterEqual(gap, 0, msg=f"{dt} 的节气 {term['name']} 尚未交节")
        self.assertLess(gap, 17 * 86400, msg=f"{dt} 距上一节气超过 17 天")

        # method
        m = b["method"]
        self.assertEqual(m["name"], "拆补法")
        self.assertIn(m["dun"], ("阳遁", "阴遁"))
        self.assertIs(type(m["ju"]), int)
        self.assertTrue(1 <= m["ju"] <= 9)
        self.assertIn(m["yuan"], ("上元", "中元", "下元"))
        self.assertEqual(m["dunju"], f"{m['dun']}{m['ju']}局·{m['yuan']}")

        # xun_shou / fu_shou
        self.assertRegex(b["xun_shou"], r"^甲[子戌申午辰寅]$")
        self.assertIn(b["fu_shou"], "戊己庚辛壬癸")
        self.assertEqual(b["fu_shou"], XUN_FU[b["xun_shou"]])

        # palaces
        palaces = b["palaces"]
        self.assertIsInstance(palaces, list)
        self.assertEqual(len(palaces), 9)
        self.assertEqual([p["palace"] for p in palaces], list(range(1, 10)))
        for p in palaces:
            n = p["palace"]
            self.assertEqual(p["name"], PALACE_NAMES[n])
            self.assertEqual(p["direction"], DIRECTIONS[n])
            self.assertIn(p["star"], STARS)
            self.assertIn(p["door"], DOORS + [""])
            self.assertIn(p["deity"], DEITIES + [""])
            self.assertIn(p["heaven_stem"], STEMS)
            self.assertIn(p["earth_stem"], STEMS)
            self.assertIs(type(p["is_center"]), bool)
            self.assertEqual(p["is_center"], n == 5)
            self.assertIsInstance(p["notes"], list)
            self.assertTrue(all(isinstance(x, str) for x in p["notes"]))
            self.assertIsInstance(p["raw"], dict)
            for key in ("position", "star", "door", "deity", "heaven_stem", "earth_stem"):
                self.assertIsInstance(p["raw"][key], str)
            self.assertIn(p["raw"]["position"], PALACE_NAMES.values())
            if n == 5:
                self.assertEqual((p["star"], p["door"], p["deity"]), ("天禽", "", ""))
                self.assertIsNone(p["ji_stem"])
                self.assertIsNone(p["ji_star"])
                self.assertTrue(p["notes"], msg="中五宫 notes 应说明无门无神/寄宫")
            else:
                self.assertIn(p["door"], DOORS)
                self.assertIn(p["deity"], DEITIES)
        # 九星/九门/八神/天地盘干是 9 宫上的排列（天禽居中、天芮在寄宫）
        self.assertEqual(sorted(p["star"] for p in palaces), sorted(STARS))
        self.assertEqual(sorted(p["door"] for p in palaces if p["door"]), sorted(DOORS))
        self.assertEqual([p["palace"] for p in palaces if p["door"] == ""], [5])
        self.assertEqual([p["palace"] for p in palaces if p["deity"] == ""], [5])
        self.assertEqual(sorted(p["deity"] for p in palaces if p["deity"]), sorted(DEITIES))
        self.assertEqual(len({p["heaven_stem"] for p in palaces}), 9)
        self.assertEqual(len({p["earth_stem"] for p in palaces}), 9)
        self.assertTrue({p["heaven_stem"] for p in palaces} <= set(STEMS))
        self.assertTrue({p["earth_stem"] for p in palaces} <= set(STEMS))
        # 天禽寄宫：唯一 ji_stem；该宫 star=天芮、ji_star=天禽
        ji = [p for p in palaces if p["ji_stem"] is not None]
        self.assertEqual(len(ji), 1, msg=f"{dt} ji palaces={[p['palace'] for p in ji]}")
        host = ji[0]
        self.assertEqual(host["star"], "天芮")
        self.assertEqual(host["ji_star"], "天禽")
        self.assertIn(host["ji_stem"], STEMS)
        self.assertNotEqual(host["palace"], 5)

        # zhi_fu / zhi_shi
        tq = b["tian_qin"]
        self.assertEqual(set(tq), {"star", "host_star", "palace", "palace_name", "ji_stem"})
        self.assertEqual((tq["star"], tq["host_star"]), ("天禽", "天芮"))
        self.assertEqual(tq["palace"], host["palace"])
        self.assertEqual(tq["palace_name"], host["name"])
        self.assertEqual(tq["ji_stem"], host["ji_stem"])
        zf = b["zhi_fu"]
        self.assertEqual(set(zf), {"star", "palace", "palace_name", "in_center"})
        self.assertIn(zf["star"], STARS)
        self.assertIs(type(zf["palace"]), int)
        self.assertTrue(1 <= zf["palace"] <= 9)
        self.assertEqual(zf["palace_name"], PALACE_NAMES[zf["palace"]])
        self.assertIs(type(zf["in_center"]), bool)
        if zf["in_center"]:
            self.assertEqual((zf["palace"], zf["palace_name"]), (2, "坤"))
        if zf["star"] == "天禽":
            self.assertEqual(zf["palace"], tq["palace"], msg="值符天禽必须随天芮落宫")
            self.assertEqual(zf["palace_name"], tq["palace_name"])
        zs = b["zhi_shi"]
        self.assertEqual(set(zs), {"door", "palace", "palace_name", "in_center"})
        self.assertIn(zs["door"], DOORS)
        self.assertIs(type(zs["palace"]), int)
        self.assertTrue(1 <= zs["palace"] <= 9)
        self.assertEqual(zs["palace_name"], PALACE_NAMES[zs["palace"]])
        self.assertIs(type(zs["in_center"]), bool)
        if zs["in_center"]:
            self.assertEqual((zs["palace"], zs["palace_name"]), (2, "坤"))

        # center 对象
        c = b["center"]
        self.assertEqual(c["palace"], 5)
        self.assertEqual(c["name"], "中")
        self.assertEqual((c["star"], c["door"], c["deity"]), ("天禽", "", ""))
        self.assertEqual((c["heaven_stem"], c["earth_stem"]), (palaces[4]["heaven_stem"], palaces[4]["earth_stem"]))
        self.assertEqual((c["ji_gong"], c["ji_gong_palace"], c["ji_stem"]), (host["name"], host["palace"], host["ji_stem"]))

        # void：用独立公式核对旬首/旬空/符首/孤虚方位
        v = b["void"]
        self.assertEqual(set(v), {"year", "month", "day", "hour", "xun", "positions"})
        self.assertEqual(set(v["xun"]), {"year", "month", "day", "hour"})
        self.assertEqual(set(v["positions"]), {"year", "month", "day", "hour"})
        for k in ("year", "month", "day", "hour"):
            pillar = fp[k]
            si, bi = STEMS.index(pillar[0]), BRANCHES.index(pillar[1])
            self.assertEqual(v["xun"][k], "甲" + XUN_BRANCH[(bi - si) % 12], msg=f"{dt} {k} {pillar}")
            self.assertEqual(v[k], XUN_VOID[v["xun"][k]], msg=f"{dt} {k}")
            self.assertEqual(len(v[k]), 2)
            self.assertIn(v[k][0], BRANCHES)
            self.assertIn(v[k][1], BRANCHES)
            self.assertNotEqual(v[k][0], v[k][1])
            pos = v["positions"][k]
            self.assertEqual(set(pos), {"gu", "xu"})
            for side in ("gu", "xu"):
                self.assertIsInstance(pos[side], list)
                self.assertEqual(len(pos[side]), 2, msg=f"{dt} {k} {side}={pos[side]}")
                for s in pos[side]:
                    self.assertIn(s, VOID_POSITIONS, msg=f"{dt} {k} {side}: {s}")
        self.assertEqual(v["xun"]["hour"], b["xun_shou"])
        self.assertEqual(b["fu_shou"], XUN_FU[v["xun"]["hour"]])

        # source：原始宫序、方位与规范字段一致
        src = b["source"]
        self.assertEqual(set(src), {"order", "palace_by_position", "raw"})
        self.assertEqual(len(src["order"]), 9)
        self.assertEqual(set(src["order"]), set(PALACE_NAMES.values()))
        self.assertEqual(set(src["palace_by_position"]), set(src["order"]))
        for name, num in src["palace_by_position"].items():
            self.assertEqual(PALACE_NAMES[num], name)
            p = palaces[num - 1]
            self.assertEqual(p["raw"]["position"], name)
        raw = src["raw"]
        self.assertEqual(len(raw["九星"]), 9)
        self.assertEqual(len(raw["天門"]), 9)
        self.assertEqual(len(raw["八神"]), 9)
        self.assertEqual(len(raw["天盤"]), 9)
        self.assertEqual(len(raw["地盤"]), 9)
        self.assertEqual(len(raw["方位"]), 9)
        simp_table = str.maketrans({"門": "门", "傷": "伤", "開": "开", "驚": "惊", "輔": "辅", "沖": "冲", "騰": "腾", "陰": "阴", "陽": "阳", "離": "离", "兌": "兑", "東": "东"})
        deity_alias = {"勾陳": "白虎", "勾陈": "白虎", "朱雀": "玄武"}
        # 注意：raw.* 数组按上游“方位”数组（巽离坤震中兑艮坎乾）的宫序排列，不是洛书 1..9；
        # 必须先用 raw 方位定位下标，再与按洛书宫号升序的 palaces 对照。
        self.assertEqual([x.translate(simp_table) for x in raw["方位"]], src["order"])
        for p in palaces:
            num = p["palace"]
            raw_i = src["order"].index(p["raw"]["position"])
            self.assertEqual(raw["方位"][raw_i].translate(simp_table), p["name"])
            self.assertEqual(src["order"][raw_i], p["name"])
            self.assertEqual(src["palace_by_position"][p["name"]], num)
            self.assertEqual(raw["九星"][raw_i].translate(simp_table), p["star"], msg=f"{dt} {num} star")
            self.assertEqual(raw["天門"][raw_i].translate(simp_table), p["door"], msg=f"{dt} {num} door")
            self.assertEqual(deity_alias.get(raw["八神"][raw_i], raw["八神"][raw_i].translate(simp_table)), p["deity"], msg=f"{dt} {num} deity")
            self.assertEqual(raw["天盤"][raw_i], p["heaven_stem"])
            self.assertEqual(raw["地盤"][raw_i], p["earth_stem"])
            self.assertEqual(raw["天盤"][raw_i], p["raw"]["heaven_stem"])
            self.assertEqual(raw["地盤"][raw_i], p["raw"]["earth_stem"])

    def test_board_shape(self):
        for dt, res in self.results.items():
            with self.subTest(datetime=dt):
                self._assert_board(res, dt)

    def test_top_level_engine_tags_warnings_meta(self):
        for dt, res in self.results.items():
            with self.subTest(datetime=dt):
                self.assertTrue({"ok", "module", "engine", "board", "rule_tags", "warnings", "meta"} <= set(res))
                eng = res["engine"]
                self.assertTrue({"name", "version", "rule_version", "components"} <= set(eng))
                self.assertEqual(eng["name"], "youdunzi-qimen-chaibu-hybrid")
                self.assertEqual(eng["version"], "1.0.0")
                self.assertEqual(eng["rule_version"], "qimen-chaibu-hybrid-v1")
                comps = eng["components"]
                self.assertEqual([c["name"] for c in comps], ["lunar-javascript", "bigfishmarquis-qimen", "qimen-dunjia"])
                for c in comps:
                    for key in ("name", "version", "commit", "role", "license", "source", "sha256", "artifact"):
                        self.assertIn(key, c)
                    self.assertIsInstance(c["role"], str)
                    self.assertTrue(c["role"])
                    self.assertEqual(c["license"], "MIT")
                    self.assertTrue(c["source"].startswith("https://github.com/"))
                    self.assertRegex(c["sha256"], r"^[0-9a-f]{64}$")
                    if c["name"] == "lunar-javascript":
                        self.assertIsNone(c["commit"])
                        self.assertEqual(c["version_ref"], "npm:lunar-javascript@1.7.8")
                        self.assertEqual(c["version"], "1.7.8")
                    else:
                        self.assertRegex(c["commit"], r"^[0-9a-f]{40}$")
                self.assertEqual(comps[1]["version"], "1.0.0")
                self.assertEqual(comps[1]["commit"], "6112b3937d7fcaa2ab0a34aec2a52f74e2effe6c")
                self.assertEqual(comps[2]["version"], "3.1.0+2cfdd1a")
                self.assertEqual(comps[2]["commit"], "2cfdd1a4e09fa5613f65723c841c607b8a2a4eab")

                tags = res["rule_tags"]
                self.assertIsInstance(tags, list)
                self.assertGreaterEqual(len(tags), 15)
                for tag in tags:
                    self.assertIsInstance(tag, str)
                    self.assertTrue(tag)
                    self.assertNotIn("\n", tag)
                blob = "\n".join(tags)
                for needle in ["固定流派", "时家转盘", "拆补", "勾陈→白虎", "朱雀→玄武", "中五起算", "寄坤二宫", "阳艮阴坤", "并非固定", "子初换日", "getPrevJieQi(false)", "Asia/Shanghai", "真太阳时"]:
                    self.assertIn(needle, blob)

                warnings = res["warnings"]
                self.assertIsInstance(warnings, list)
                for w in warnings:
                    self.assertIsInstance(w, str)
                    self.assertTrue(w.startswith(WARNING_PREFIXES), msg=w)
                    self.assertNotIn("\n", w)
                    # 同一条 warning 不应重复出现
                self.assertEqual(len(warnings), len(set(warnings)))

                meta = res["meta"]
                self.assertTrue(
                    {
                        "schema_version", "rule_version", "engine_version", "input", "calendar",
                        "timezone", "utc_offset", "supported_years", "minute_precision",
                        "solar_term_precision", "pillars_sect", "ju_day_pillar_sect", "deterministic",
                    }
                    <= set(meta),
                    msg=sorted(meta),
                )
                self.assertEqual(meta["schema_version"], "1.0.0")
                self.assertEqual(meta["rule_version"], "qimen-chaibu-hybrid-v1")
                self.assertEqual(meta["engine_version"], "1.0.0")
                self.assertEqual(meta["calendar"], "gregorian")
                self.assertEqual(meta["timezone"], "Asia/Shanghai")
                self.assertEqual(meta["utc_offset"], "+08:00")
                self.assertEqual(meta["supported_years"], [1900, 2100])
                self.assertIs(meta["minute_precision"], True)
                self.assertEqual(meta["solar_term_precision"], "second")
                self.assertEqual(meta["pillars_sect"], 1)
                self.assertEqual(meta["ju_day_pillar_sect"], 2)
                self.assertIs(meta["deterministic"], True)
                inp = meta["input"]
                self.assertEqual(set(inp), {"year", "month", "day", "hour", "minute"})
                for k, val in inp.items():
                    self.assertIs(type(val), int, msg=k)
                self.assertEqual(
                    f"{inp['year']:04d}-{inp['month']:02d}-{inp['day']:02d} {inp['hour']:02d}:{inp['minute']:02d}",
                    dt,
                )

    def test_warning_expectations_for_samples(self):
        expect = {
            "2026-12-27 11:30": (),
            "2026-12-27 23:30": ("子初换日：",),
            "2026-02-04 03:00": ("值使入中：",),
            "2026-02-04 05:00": ("值符入中：",),
            "2026-08-05 10:00": ("值使入中：",),
        }
        for dt, prefixes in expect.items():
            with self.subTest(datetime=dt):
                warnings = self.results[dt]["warnings"]
                self.assertEqual(len(warnings), len(prefixes), msg=warnings)
                for w, prefix in zip(warnings, prefixes):
                    self.assertTrue(w.startswith(prefix), msg=(w, prefix))

    def test_no_wall_clock_random_or_control_characters_in_output(self):
        forbidden_keys = {"now", "timestamp", "generated_at", "created_at", "elapsed_ms", "duration_ms", "random", "seed", "uuid", "nonce"}
        for dt, res in self.results.items():
            with self.subTest(datetime=dt):
                for path, key, value in _walk(res):
                    if key is not None:
                        self.assertNotIn(key, forbidden_keys, msg=f"出现疑似时钟/随机字段 {path}")
                        self.assertNotIn(key.lower(), {"random", "nonce", "uuid"}, msg=path)
                    if isinstance(value, str):
                        self.assertNotIn("\n", value, msg=path)
                        self.assertNotIn("\r", value, msg=path)
                        self.assertNotIn("\t", value, msg=path)
                        self.assertNotIn("\x00", value, msg=path)
                        # 规范字段不允许残留繁体门/星/神字（raw 除外）
                        if not (path.startswith("/board/source/raw") or "/raw/" in path or path.endswith("/raw")):
                            self.assertNotRegex(value, r"[門傷開驚輔沖騰陰陽離兌東虛]", msg=f"{path}={value!r}")


@unittest.skipUnless(NODE, NO_NODE_REASON)
class InputValidationTests(unittest.TestCase):
    """非法输入必须 ok:false + 中文可读 error + code，无 traceback，不静默修正。"""

    def _reject(self, data, code=None):
        res = call_payload(data)
        self.assertIs(res.get("ok"), False, msg=f"payload={data!r} 不应成功: {res}")
        self.assertEqual(set(res), {"ok", "error", "code"}, msg=res)
        self.assertIsInstance(res["error"], str)
        self.assertTrue(res["error"].strip())
        self.assertRegex(res["error"], r"[\u4e00-\u9fff]")
        self.assertNotIn("Traceback", res["error"])
        self.assertNotIn("\n", res["error"])
        self.assertLess(len(res["error"]), 400)
        self.assertIsInstance(res["code"], str)
        self.assertRegex(res["code"], r"^[A-Z_]+$")
        if code is not None:
            self.assertEqual(res["code"], code, msg=res)
        return res

    def test_invalid_calendar_dates(self):
        cases = [
            (2026, 2, 29), (2023, 2, 29), (1900, 2, 29), (2100, 2, 29), (2026, 2, 30),
            (2024, 2, 30), (2026, 4, 31), (2026, 6, 31), (2026, 9, 31), (2026, 11, 31),
            (2026, 1, 32), (2026, 3, 32), (2026, 12, 32), (2026, 1, 0), (2026, 12, 0),
        ]
        for y, m, d in cases:
            with self.subTest(date=f"{y}-{m}-{d}"):
                res = self._reject({"year": y, "month": m, "day": d, "hour": 12}, "INVALID_DATE")
                self.assertIn(f"{y}-{m:02d}-{d:02d}", res["error"])

    def test_valid_calendar_extremes(self):
        for y, m, d in [(2024, 2, 29), (2000, 2, 29), (2026, 2, 28), (1900, 2, 28), (2100, 2, 28), (2026, 1, 31), (2026, 12, 31)]:
            with self.subTest(date=f"{y}-{m}-{d}"):
                res = call_payload({"year": y, "month": m, "day": d, "hour": 12, "minute": 0})
                self.assertIs(res["ok"], True, msg=res)

    def test_out_of_range_fields(self):
        for y in (1899, 2101, 0, -1, 9999):
            with self.subTest(year=y):
                self._reject({"year": y, "month": 1, "day": 1, "hour": 0, "minute": 0}, "OUT_OF_RANGE")
        for m in (0, 13, -1, 100):
            with self.subTest(month=m):
                self._reject({"year": 2026, "month": m, "day": 1, "hour": 0, "minute": 0}, "OUT_OF_RANGE")
        for h in (24, 25, -1, 100):
            with self.subTest(hour=h):
                self._reject({"year": 2026, "month": 12, "day": 27, "hour": h, "minute": 0}, "OUT_OF_RANGE")
        for mi in (60, 61, -1, 100):
            with self.subTest(minute=mi):
                self._reject({"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": mi}, "OUT_OF_RANGE")

    def test_wrong_types(self):
        base = dict(BASE)
        cases = [
            # JSON 没有独立的 int/float 类型：2026.0 经 JSON.parse 即 2026，JS 侧 Number.isInteger 为 true，
            # 无法也无需拒绝数学上为整数的写法；这里只把字符串/布尔/数组/对象/null/非整小数当作类型错误。
            ("year", 2026.5), ("year", "2026"), ("year", True), ("year", [2026]), ("year", {"v": 2026}),
            ("year", None), ("month", "12"), ("month", 12.5), ("month", False),
            ("day", 27.5), ("day", "27"), ("day", None), ("hour", True), ("hour", "11"),
            ("hour", [11]), ("minute", "30"), ("minute", 30.5), ("minute", None), ("minute", False),
            ("hour", {"value": 11}),
        ]
        for field, bad in cases:
            with self.subTest(field=field, bad=bad):
                data = dict(base)
                data[field] = bad
                self._reject(data, "INVALID_INPUT")

    def test_missing_fields(self):
        for field in ("year", "month", "day", "hour"):
            with self.subTest(missing=field):
                data = dict(BASE)
                data.pop(field)
                res = self._reject(data, "INVALID_INPUT")
                self.assertIn(field, res["error"])
        self._reject({}, "INVALID_INPUT")
        self._reject({"year": 2026, "month": 12, "day": 27}, "INVALID_INPUT")

    def test_minute_defaults_to_zero_and_matches_explicit_zero(self):
        implicit = {"year": 2026, "month": 12, "day": 27, "hour": 11}
        r_imp = call_payload(implicit)
        r_zero = call_payload({"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 0})
        r_1130 = call_payload(BASE)
        self.assertIs(r_imp["ok"], True)
        self.assertEqual(r_imp["meta"]["input"], {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 0})
        self.assertEqual(r_imp, r_zero)
        self.assertNotEqual(r_imp["board"]["datetime"], r_1130["board"]["datetime"])
        self.assertEqual(_without_datetime(r_imp["board"]), _without_datetime(r_1130["board"]))
        self.assertEqual(r_imp["board"]["four_pillars"], r_1130["board"]["four_pillars"])

    def test_non_object_inputs(self):
        for data in (None, [], "2026-12-27 11:30", 202612271130, 123, True, []):
            with self.subTest(payload=data):
                self._reject(data, "INVALID_INPUT")

    def test_timezone_handling(self):
        baseline = call_payload(BASE)
        for tz in ("Asia/Shanghai", "asia/shanghai", "UTC+8", "UTC+08:00", "+08:00", "+8", "GMT+8", "GMT+08:00", " Asia/Shanghai "):
            with self.subTest(tz=tz):
                res = call_payload(dict(BASE, timezone=tz))
                self.assertIs(res["ok"], True, msg=res)
                # 时区只是声明；固定按 Asia/Shanghai 墙钟计算，输入不会被换算
                self.assertEqual(res, baseline)
        for tz in ("America/New_York", "UTC", "Asia/Tokyo", "Europe/London", "+09:00", "8", "", 8, None, "Asia/Shanghai,UTC+8"):
            with self.subTest(tz=tz):
                res = self._reject(dict(BASE, timezone=tz), "UNSUPPORTED_TIMEZONE")
                self.assertIn("Asia/Shanghai", res["error"])

    def test_unknown_fields_are_ignored_not_used(self):
        baseline = call_payload(BASE)
        data = dict(BASE, second=45, calendar="lunar", lunar={"year": 2026}, longitude=121.47, true_solar_time=True)
        res = call_payload(data)
        self.assertEqual(res, baseline)
        self.assertEqual(set(res["meta"]["input"]), {"year", "month", "day", "hour", "minute"})
        # 未知字段不得改变盘面：若 true_solar_time 被误用会改变 datetime/四柱
        self.assertEqual(res["board"]["four_pillars"], baseline["board"]["four_pillars"])

    def test_failure_never_leaks_python_or_node_traceback(self):
        bad_payloads = [
            {"year": 2026, "month": 2, "day": 29, "hour": 11},
            {"year": 2026, "month": 12, "day": 27, "hour": 24},
            {"year": "2026", "month": 12, "day": 27, "hour": 11},
            {"year": 2026, "month": 12, "day": 27, "hour": 11, "timezone": "UTC"},
            {},
        ]
        for data in bad_payloads:
            cp = _run(("qimen",), json.dumps(data, ensure_ascii=False))
            self.assertEqual(cp.returncode, 0)
            self.assertEqual(cp.stderr, "")
            self.assertNotIn("Traceback", cp.stdout)
            self.assertNotIn("    at ", cp.stdout)  # Node stack frame
            res = _checked(cp)
            self.assertIs(res["ok"], False)
            self.assertRegex(res["error"], r"[\u4e00-\u9fff]")


@unittest.skipUnless(NODE, NO_NODE_REASON)
class CliContractTests(unittest.TestCase):
    """CLI 多种调用形态、stdout 一行 JSON、失败 exit 0、--help。"""

    def test_stdin_json_and_argument_forms_are_equivalent(self):
        js = json.dumps(BASE, ensure_ascii=False)
        ref = call_payload(BASE)
        variants = [
            ("qimen",),  # stdin
            (js,),  # 直接 JSON 参数（兼容旧入口 qimen_call）
            ("qimen", js),
            ("qimen", "2026", "12", "27", "11", "30"),
            ("2026", "12", "27", "11", "30"),
        ]
        for args in variants:
            with self.subTest(args=args):
                res = _checked(_run(args, js + "\n"))
                self.assertEqual(res, ref)
        cp = _run(("qimen",), js + "\n")
        self.assertEqual(cp.stdout.count("\n"), 1)
        self.assertTrue(cp.stdout.endswith("\n"))
        self.assertEqual(cp.stderr, "")
        self.assertEqual(cp.returncode, 0)

    def test_positional_four_args_defaults_minute_to_zero(self):
        ref = call_payload({"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 0})
        for args in (("qimen", "2026", "12", "27", "11"), ("2026", "12", "27", "11")):
            with self.subTest(args=args):
                res = _checked(_run(args, ""))
                self.assertEqual(res, ref)

    def test_bom_whitespace_and_pretty_json_on_stdin(self):
        ref = call_payload(BASE)
        pretty = json.dumps(BASE, ensure_ascii=False, indent=2)
        for text in ("\ufeff" + pretty + "\n", "  \n\t" + json.dumps(BASE, ensure_ascii=False) + "  \n"):
            with self.subTest(text=text[:10]):
                res = _checked(_run(("qimen",), text))
                self.assertEqual(res, ref)

    def test_help(self):
        cp = _run(("--help",), "")
        self.assertEqual(cp.returncode, 0)
        self.assertEqual(cp.stderr, "")
        self.assertIn("用法", cp.stdout)
        self.assertIn("oracle_qimen.js", cp.stdout)
        self.assertNotIn("Traceback", cp.stdout)
        self.assertFalse(cp.stdout.lstrip().startswith("{"), msg="--help 不应输出 JSON 结果")

    def test_empty_stdin_is_protocol_failure_with_exit_zero(self):
        cp = _run(("qimen",), "")
        res = _checked(cp)
        self.assertIs(res["ok"], False)
        self.assertEqual(set(res), {"ok", "error", "code"})
        self.assertEqual(res["code"], "INVALID_INPUT")
        self.assertIn("未收到输入", res["error"])
        self.assertIn("JSON", res["error"])

    def test_malformed_json_on_stdin(self):
        for bad in ("{", '{"year":2026,}', "not json", '{"year": 2026, "month": 12, "day": 27, "hour": 11} trailing'):
            with self.subTest(bad=bad):
                cp = _run(("qimen",), bad)
                self.assertEqual(cp.returncode, 0)
                self.assertEqual(cp.stderr, "")
                res = _checked(cp)
                self.assertIs(res["ok"], False)
                self.assertEqual(res["code"], "INVALID_INPUT")
                self.assertIn("JSON", res["error"])
                self.assertRegex(res["error"], r"[\u4e00-\u9fff]")
                self.assertNotIn("Traceback", cp.stdout)

    def test_json_non_object_on_stdin(self):
        for text in ("null", "[]", '"hello"', "123", "true"):
            with self.subTest(text=text):
                res = _checked(_run(("qimen",), text))
                self.assertIs(res["ok"], False)
                self.assertEqual(set(res), {"ok", "error", "code"})
                self.assertEqual(res["code"], "INVALID_INPUT")
                self.assertRegex(res["error"], r"[\u4e00-\u9fff]")

    def test_bad_argument_shapes(self):
        cases = [
            ("bogus", "x"),
            ("qimen", "2026", "12", "27"),
            ("qimen", "2026", "12", "27", "11", "30", "00"),
            ("qimen", "2026", "12", "27", "11:30"),
            ("2026", "12", "27", "11", "30", "00"),
            ("bogus",),
        ]
        for args in cases:
            with self.subTest(args=args):
                cp = _run(args, "")
                self.assertEqual(cp.returncode, 0)
                self.assertEqual(cp.stderr, "")
                res = _checked(cp)
                self.assertIs(res["ok"], False)
                self.assertEqual(res["code"], "INVALID_INPUT")
                self.assertTrue(res["error"])
                self.assertNotIn("Traceback", cp.stdout)

    def test_protocol_failure_stdout_is_single_line_json_with_exit_zero(self):
        cp = _run(("qimen",), '{"year": 2026, "month": 2, "day": 29, "hour": 11, "minute": 0}')
        self.assertEqual(cp.returncode, 0)
        self.assertEqual(cp.stderr, "")
        self.assertEqual(cp.stdout.count("\n"), 1)
        self.assertTrue(cp.stdout.endswith("\n"))
        res = json.loads(cp.stdout)
        self.assertEqual(set(res), {"ok", "error", "code"})
        self.assertIs(res["ok"], False)
        self.assertEqual(res["code"], "INVALID_DATE")


@unittest.skipUnless(NODE, NO_NODE_REASON)
class DeterminismAndPurityTests(unittest.TestCase):
    """同一输入逐字节同、与系统时区无关、进程内无共享可变状态、不写 data、无时钟/随机/网络。"""

    def test_two_processes_byte_identical(self):
        for dt in ("2026-12-27 11:30", "2026-12-27 23:30", "2026-08-05 10:00", "2026-02-04 05:00", "1900-01-01 00:00"):
            with self.subTest(datetime=dt):
                stdin = json.dumps(payload(dt), ensure_ascii=False)
                a = _run(("qimen",), stdin)
                b = _run(("qimen",), stdin)
                self.assertEqual(a.returncode, 0)
                self.assertEqual(a.stderr, "")
                self.assertEqual(a.stdout, b.stdout)
                self.assertEqual(a.stdout.encode("utf-8"), b.stdout.encode("utf-8"))
                self.assertIsInstance(json.loads(a.stdout), dict)

    def test_tz_environment_does_not_change_output(self):
        stdin = json.dumps(payload("2026-12-27 23:30"), ensure_ascii=False)
        baseline = _run(("qimen",), stdin, env_extra={"TZ": "UTC"}).stdout
        self.assertTrue(baseline)
        for tz in ("America/New_York", "Asia/Shanghai", "Pacific/Kiritimati", "Europe/London", "UTC", "Etc/GMT+12", "Asia/Kathmandu"):
            with self.subTest(tz=tz):
                cp = _run(("qimen",), stdin, env_extra={"TZ": tz})
                self.assertEqual(cp.returncode, 0)
                self.assertEqual(cp.stdout, baseline, msg=f"TZ={tz} 不应影响输出")
                self.assertEqual(cp.stderr, "")

    def test_in_process_repeat_and_no_shared_mutable_state(self):
        """先篡改第一次返回值（含深层 raw/components/rule_tags/warnings），后续调用不受污染。"""
        js = r"""
const { qimen } = require('./oracle_qimen.js');
const base = { year: 2026, month: 12, day: 27, hour: 11, minute: 30 };
const first = qimen(base);
const snap = JSON.stringify(first);
const b = first.board;
b.palaces[0].star = 'MUTATED';
b.palaces[0].raw.star = 'MUTATED';
b.palaces[0].notes.push('MUTATED');
b.source.raw['方位'][0] = 'MUTATED';
b.source.raw['九星'][0] = 'MUTATED';
b.source.order.push('MUTATED');
b.tian_qin.ji_stem = 'MUTATED';
first.engine.components[0].name = 'MUTATED';
first.engine.components.push({});
first.rule_tags.push('MUTATED');
first.warnings.push('MUTATED');
first.meta.supported_years.push(9999);
first.meta.input.minute = 0;
const second = qimen({ ...base });
const third = qimen(base);
process.stdout.write(JSON.stringify({
  same: JSON.stringify(second) === snap && JSON.stringify(third) === snap,
  minute: second.meta.input.minute,
  warnings: second.warnings.length,
  ruleTags: second.rule_tags.length,
  firstTag: second.rule_tags[0].slice(0, 12),
}));
"""
        cp = subprocess.run([NODE, "-e", js], capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT), timeout=60)
        self.assertEqual(cp.returncode, 0, msg=cp.stderr)
        out = json.loads(cp.stdout)
        self.assertIs(out["same"], True, msg=out)
        self.assertEqual(out["minute"], 30)
        self.assertEqual(out["warnings"], 0)
        self.assertEqual(out["ruleTags"], 18)
        self.assertTrue(out["firstTag"])

    def test_engine_source_has_no_clock_random_network_or_write_apis(self):
        src = ENGINE.read_text(encoding="utf-8")
        # 去掉注释后再扫（注释里会出现 “不依赖 Date/时区” 等说明文字与 URL）。
        code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
        code = re.sub(r"(?m)(^|[^:])//.*$", r"\1", code)
        forbidden = [
            r"\bDate\b", r"Date\.now", r"new Date", r"Math\.random", r"process\.env",
            r"fetch\s*\(", r"XMLHttpRequest", r"WebSocket", r"node:http", r"node:https",
            r"require\(['\"](?:https?|http|https|net|dgram|dns)['\"]\)", r"from ['\"](?:node:)?https?['\"]",
            r"writeFile(?:Sync)?", r"appendFile(?:Sync)?", r"createWriteStream", r"renameSync",
            r"unlinkSync", r"mkdirSync", r"rmSync", r"child_process", r"setInterval", r"setTimeout",
            r"process\.hrtime", r"performance\.now", r"new Worker", r"crypto\.random",
        ]
        for pat in forbidden:
            self.assertIsNone(re.search(pat, code), msg=f"oracle_qimen.js 不允许出现 {pat}")
        # 仅允许的读 IO：只读 vendor/ 包与 stdin；任何写盘调用已在上方禁掉。
        self.assertIn("fs.readFileSync(bundlePath, 'utf8')", code)

    def test_call_does_not_modify_project_data_directory(self):
        data_dir = ROOT / "data"
        if not data_dir.is_dir():
            self.skipTest("data/ 目录不存在，跳过写盘快照")
        def snapshot():
            return tuple(sorted(
                (str(p.relative_to(ROOT)), p.stat().st_size, p.stat().st_mtime_ns)
                for p in data_dir.rglob("*") if p.is_file()
            ))
        before = snapshot()
        for dt in ("2026-12-27 11:30", "2026-12-27 23:30", "2026-08-05 10:00"):
            call_payload(payload(dt))
        after = snapshot()
        self.assertEqual(after, before, msg="qimen 调用不应写入/改动 data/ 下任何文件")


@unittest.skipUnless(NODE, NO_NODE_REASON)
class VendorIntegrityTests(unittest.TestCase):
    """vendor 组合可追溯：commit/sha/许可证/说明文档与 engine.components 对齐。"""

    def test_engine_component_hashes_match_vendor_artifacts(self):
        res = call_payload(BASE)
        comps = {c["name"]: c for c in res["engine"]["components"]}
        self.assertEqual(set(comps), {"lunar-javascript", "bigfishmarquis-qimen", "qimen-dunjia"})
        for name, c in comps.items():
            with self.subTest(component=name):
                artifact = ROOT / c["artifact"]
                self.assertTrue(artifact.is_file(), msg=f"缺少 {artifact}")
                data = artifact.read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), c["sha256"], msg=name)
                for up in c.get("upstream_files", []):
                    self.assertTrue((ROOT / up).is_file(), msg=f"缺少上游源文件 {up}")
        # 项目既有 lunar-javascript（只读引用，未改动）
        self.assertEqual(comps["lunar-javascript"]["artifact"], "vendor/lunar-javascript/lunar.js")
        self.assertEqual(comps["lunar-javascript"]["version"], "1.7.8")
        self.assertIsNone(comps["lunar-javascript"]["commit"])
        self.assertEqual(comps["bigfishmarquis-qimen"]["artifact"], "vendor/bigfish-qimen/dist/bigfish-chaibu.cjs")
        self.assertEqual(comps["qimen-dunjia"]["artifact"], "vendor/qimen-dunjia/qimen.standalone.min.js")

    def test_qimen_dunjia_integrity_and_docs(self):
        comp = next(c for c in call_payload(BASE)["engine"]["components"] if c["name"] == "qimen-dunjia")
        base = VENDOR / "qimen-dunjia"
        for rel in ("qimen.standalone.min.js", "LICENSE", "THIRD-PARTY-LICENSES.txt", "VENDORING.md", "INTEGRITY.json"):
            self.assertTrue((base / rel).is_file(), msg=f"缺少 vendor/qimen-dunjia/{rel}")
        lic = (base / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("MIT License", lic)
        self.assertIn("Arc", lic)
        third = (base / "THIRD-PARTY-LICENSES.txt").read_text(encoding="utf-8")
        self.assertIn("lunar-javascript", third)
        self.assertIn("MIT", third)
        doc = (base / "VENDORING.md").read_text(encoding="utf-8")
        self.assertIn(comp["commit"], doc)
        self.assertIn("2cfdd1a", doc)
        self.assertIn("105", doc)
        self.assertIn("qimen.standalone.min.js", doc)
        self.assertIn("THIRD-PARTY-LICENSES.txt", doc)
        integrity = json.loads((base / "INTEGRITY.json").read_text(encoding="utf-8"))
        self.assertEqual(integrity["name"], "qimen-dunjia")
        self.assertEqual(integrity["license"], "MIT")
        self.assertEqual(integrity["upstream"]["commit"], comp["commit"])
        self.assertEqual(integrity["upstream"]["repository"], comp["source"])
        files = {item["path"]: item for item in integrity["files"]}
        self.assertTrue({"qimen.standalone.min.js", "LICENSE", "THIRD-PARTY-LICENSES.txt"} <= set(files))
        for rel, item in files.items():
            p = base / rel
            data = p.read_bytes()
            self.assertEqual(len(data), item["bytes"], msg=rel)
            self.assertEqual(hashlib.sha256(data).hexdigest(), item["sha256"], msg=rel)
        bundle = files["qimen.standalone.min.js"]
        self.assertEqual(bundle["sha256"], comp["sha256"])
        self.assertEqual(bundle["bytes"], (base / "qimen.standalone.min.js").stat().st_size)

    def test_bigfish_qimen_integrity_and_docs(self):
        comp = next(c for c in call_payload(BASE)["engine"]["components"] if c["name"] == "bigfishmarquis-qimen")
        base = VENDOR / "bigfish-qimen"
        for rel in ("src/engines/chaibuquju.ts", "src/engines/maoshan.ts", "LICENSE", "dist/bigfish-chaibu.cjs", "build.cjs", "VENDORING.md", "INTEGRITY.json"):
            self.assertTrue((base / rel).is_file(), msg=f"缺少 vendor/bigfish-qimen/{rel}")
        lic = (base / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("MIT License", lic)
        self.assertIn("BigFishMarquis", lic)
        doc = (base / "VENDORING.md").read_text(encoding="utf-8")
        self.assertIn(comp["commit"], doc)
        self.assertIn("6112b39", doc)
        self.assertIn("chaibuquju.ts", doc)
        self.assertIn("maoshan.ts", doc)
        self.assertIn("stripTypeScriptTypes", doc)
        integrity = json.loads((base / "INTEGRITY.json").read_text(encoding="utf-8"))
        self.assertEqual(integrity["name"], "bigfishmarquis-qimen")
        self.assertEqual(integrity["license"], "MIT")
        self.assertEqual(integrity["upstream"]["commit"], comp["commit"])
        self.assertEqual(integrity["upstream"]["repository"], comp["source"])
        by_path = {}
        for group in ("upstream_files", "license_files"):
            for item in integrity[group]:
                by_path[item["path"]] = item
                p = base / item["path"]
                self.assertTrue(p.is_file(), msg=item["path"])
                data = p.read_bytes()
                self.assertEqual(len(data), item["bytes"], msg=item["path"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), item["sha256"], msg=item["path"])
        self.assertTrue({"src/engines/chaibuquju.ts", "src/engines/maoshan.ts"} <= set(by_path))
        self.assertIn("LICENSE", by_path)
        gen = integrity["generated"]
        self.assertEqual(gen["path"], "dist/bigfish-chaibu.cjs")
        gen_bytes = (base / gen["path"]).read_bytes()
        self.assertEqual(len(gen_bytes), gen["bytes"])
        self.assertEqual(hashlib.sha256(gen_bytes).hexdigest(), gen["sha256"])
        self.assertEqual(gen["sha256"], comp["sha256"])
        self.assertIn("sha256", gen)


@unittest.skipUnless(NODE, NO_NODE_REASON)
class FullRangeSmokeTests(unittest.TestCase):
    """1900-01-01..2100-12-31 每日 00:00/12:00/23:00 全量冒烟（2100 边界 + 23 点子初换日）。"""

    def test_every_day_in_supported_range_at_0_12_23(self):
        js = r"""
'use strict';
const { qimen } = require('./oracle_qimen.js');
const TERMS = ['立春','雨水','惊蛰','春分','清明','谷雨','立夏','小满','芒种','夏至','小暑','大暑','立秋','处暑','白露','秋分','寒露','霜降','立冬','小雪','大雪','冬至','小寒','大寒'];
const out = { days: 0, calls: 0, bad: 0, terms: [], errors: [] };
const seen = new Set();
let prev23Day = null;
for (let t = Date.UTC(1900, 0, 1); t <= Date.UTC(2100, 11, 31); t += 86400000) {
  const d = new Date(t);
  const y = d.getUTCFullYear(), mo = d.getUTCMonth() + 1, da = d.getUTCDate();
  out.days++;
  let day0 = null, day12 = null, day23 = null;
  for (const h of [0, 12, 23]) {
    out.calls++;
    const r = qimen({ year: y, month: mo, day: da, hour: h, minute: 0 });
    if (!r.ok) { out.bad++; if (out.errors.length < 6) out.errors.push(`${y}-${mo}-${da} ${h}:00 ${r.error}`); continue; }
    const b = r.board;
    seen.add(b.solar_term.name);
    if (h === 0) day0 = b;
    if (h === 12) day12 = b;
    if (h === 23) day23 = b;
    const shapeOk = b.palaces.length === 9
      && b.palaces.every((p, i) => p.palace === i + 1)
      && new Set(b.palaces.map((p) => p.star)).size === 9
      && b.zhi_fu.palace >= 1 && b.zhi_fu.palace <= 9
      && b.zhi_shi.palace >= 1 && b.zhi_shi.palace <= 9
      && (!b.zhi_fu.in_center || b.zhi_fu.palace === 2)
      && (!b.zhi_shi.in_center || b.zhi_shi.palace === 2)
      && b.void.hour.length === 2
      && b.solar_term.time <= b.datetime + ':00'
      && /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/.test(b.datetime);
    if (!shapeOk) { out.bad++; if (out.errors.length < 6) out.errors.push(`${y}-${mo}-${da} ${h}:00 shape`); }
  }
  if (day0 && day12 && day0.four_pillars.day !== day12.four_pillars.day) {
    out.bad++; if (out.errors.length < 6) out.errors.push(`${y}-${mo}-${da}: 00:00 与 12:00 日柱应相同`);
  }
  if (day0 && day23) {
    if (day23.four_pillars.day === day0.four_pillars.day) {
      out.bad++; if (out.errors.length < 6) out.errors.push(`${y}-${mo}-${da}: 23:00 日柱应已换日`);
    }
    if (prev23Day !== null && day0.four_pillars.day !== prev23Day) {
      out.bad++; if (out.errors.length < 6) out.errors.push(`${y}-${mo}-${da}: 00:00 日柱应等于前一日 23:00 日柱`);
    }
    prev23Day = day23.four_pillars.day;
  }
}
out.terms = [...seen].sort();
process.stdout.write(JSON.stringify(out) + '\n');
"""
        cp = subprocess.run(
            [NODE, "-e", js], capture_output=True, text=True, encoding="utf-8",
            cwd=str(ROOT), timeout=300,
        )
        self.assertEqual(cp.returncode, 0, msg=cp.stderr)
        self.assertEqual(cp.stderr, "")
        out = json.loads(cp.stdout)
        self.assertEqual(out["errors"], [])
        self.assertEqual(out["bad"], 0)
        self.assertEqual(out["days"], 73414)  # 1900–2100 共 201 年，含 49 个闰日
        self.assertEqual(out["calls"], 73414 * 3)
        self.assertEqual(out["terms"], sorted(TERMS))
        # 端点单独再核一次（全量循环覆盖 1900-01-01 00:00 与 2100-12-31 23:00；23:59 见金标表）
        self.assertEqual(call_payload(payload("1900-01-01 00:00"))["board"]["datetime"], "1900-01-01 00:00")
        self.assertEqual(call_payload(payload("2100-12-31 23:59"))["board"]["datetime"], "2100-12-31 23:59")


if __name__ == "__main__":
    unittest.main(verbosity=2)
