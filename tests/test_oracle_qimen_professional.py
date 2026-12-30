#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""奇门遁甲专业升级回归测试（task-95）。

覆盖：
  * 拆补法（默认，旧口径兼容）/ 置闰法 / 茅山法三种定局法真实作用于 board；
  * board.professional 统一 schema、确定性、minute 非边界不变性；
  * 十干克应（81 组表与逐宫对照）、三奇得使、玉女守门、门迫/宫迫、六仪击刑、
    入墓（含乙落坤异说）、空亡、旺相休囚；
  * 按所问取用神：类别/优先级/默认求职/甲日干与甲时干；
  * question 与 ju_method 的输入校验、question 原文不回显；
  * qimen(input) 不修改调用方输入对象、重复调用不互相污染。

运行：
  python3 -m unittest tests.test_oracle_qimen_professional -v
  python3 tests/test_oracle_qimen_professional.py -v
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "oracle_qimen.js"
HELPER = ROOT / "qimen_professional.js"
TABLES = ROOT / "qimen_professional_tables.js"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _locate_node():
    """与 tests/test_oracle_qimen_engine.py 相同的 Node 定位顺序。"""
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

BASE = {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30}

# ---- 独立于被测实现的公开口径表（用于逐宫复算） ----
PALACE_LABEL = {
    1: "坎一宫", 2: "坤二宫", 3: "震三宫", 4: "巽四宫", 5: "中五宫",
    6: "乾六宫", 7: "兑七宫", 8: "艮八宫", 9: "离九宫",
}
OUTER = (1, 2, 3, 4, 6, 7, 8, 9)
PALACE_EL = {1: "水", 2: "土", 3: "木", 4: "木", 6: "金", 7: "金", 8: "土", 9: "火"}
PALACE_BRANCHES = {
    1: ["子"], 2: ["未", "申"], 3: ["卯"], 4: ["辰", "巳"],
    6: ["戌", "亥"], 7: ["酉"], 8: ["丑", "寅"], 9: ["午"],
}
DOOR_EL = {"开门": "金", "休门": "水", "生门": "土", "伤门": "木", "杜门": "木", "景门": "火", "死门": "土", "惊门": "金"}
STAR_EL = {"天蓬": "水", "天任": "土", "天冲": "木", "天辅": "木", "天英": "火", "天芮": "土", "天柱": "金", "天心": "金", "天禽": "土"}
STEM_EL = {"甲": "木", "乙": "木", "丙": "火", "丁": "火", "戊": "土", "己": "土", "庚": "金", "辛": "金", "壬": "水", "癸": "水"}
BRANCH_EL = {"寅": "木", "卯": "木", "巳": "火", "午": "火", "申": "金", "酉": "金", "亥": "水", "子": "水", "辰": "土", "戌": "土", "丑": "土", "未": "土"}
SHENG = {"木": "火", "火": "土", "土": "金", "金": "水", "水": "木"}  # 我生者
KE = {"木": "土", "火": "金", "土": "水", "金": "木", "水": "火"}  # 我克者
JI_XING = {"戊": (3, "甲子戊落震三宫，子卯相刑"), "己": (2, "甲戌己落坤二宫，戌未相刑"), "庚": (8, "甲申庚落艮八宫，申寅相刑"),
           "辛": (9, "甲午辛落离九宫，午午自刑"), "壬": (4, "甲辰壬落巽四宫，辰辰自刑"), "癸": (4, "甲寅癸落巽四宫，寅巳相刑")}
RU_MU = {"乙": 6, "丙": 6, "戊": 6, "丁": 8, "己": 8, "庚": 8, "辛": 4, "壬": 4, "癸": 2}
RU_MU_DESC = {"乙": "乙墓在戌，落乾六宫", "丙": "丙墓在戌，落乾六宫", "戊": "戊墓在戌，落乾六宫",
              "丁": "丁墓在丑，落艮八宫", "己": "己墓在丑，落艮八宫", "庚": "庚墓在丑，落艮八宫",
              "辛": "辛墓在辰，落巽四宫", "壬": "壬墓在辰，落巽四宫", "癸": "癸墓在未，落坤二宫"}
SAN_QI_DE_SHI = {"乙": {"己": "甲戌己", "辛": "甲午辛"}, "丙": {"戊": "甲子戊", "庚": "甲申庚"}, "丁": {"壬": "甲辰壬", "癸": "甲寅癸"}}
XUN_HIDDEN = {"甲子": "戊", "甲戌": "己", "甲申": "庚", "甲午": "辛", "甲辰": "壬", "甲寅": "癸"}
STEMS = "甲乙丙丁戊己庚辛壬癸"
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
CORE_SECTIONS = ["patterns", "men_po", "ji_xing", "ru_mu", "kong_wang", "wang_shuai", "yong_shen"]


def _xun_shou(pillar):
    s = (BRANCHES.index(pillar[1]) - STEMS.index(pillar[0])) % 12
    return "甲" + BRANCHES[s]


def _xun_void(pillar):
    s = (BRANCHES.index(pillar[1]) - STEMS.index(pillar[0])) % 12
    return [BRANCHES[(s + 10) % 12], BRANCHES[(s + 11) % 12]]


def _season(month_branch):
    if month_branch in "寅卯":
        return "春·木旺", "木"
    if month_branch in "巳午":
        return "夏·火旺", "火"
    if month_branch in "申酉":
        return "秋·金旺", "金"
    if month_branch in "亥子":
        return "冬·水旺", "水"
    return "四季·土旺", "土"


def _state(el, month_el):
    """当令者旺、我生者相、生我者休、克我者囚、我克者死（“我”=月令）。"""
    if el == month_el:
        return "旺"
    if el == SHENG[month_el]:
        return "相"
    if SHENG[el] == month_el:
        return "休"
    if KE[el] == month_el:
        return "囚"
    return "死"


def _sections(result):
    return {s["id"]: s["items"] for s in result["board"]["professional"]["sections"]}


def _by_num(board):
    return {p["palace"]: p for p in board["palaces"]}


def _chart_sig(board):
    return [
        (p["palace"], p["star"], p["door"], p["deity"], p["heaven_stem"], p["earth_stem"])
        for p in sorted(board["palaces"], key=lambda x: x["palace"])
    ]


def _strip_dt(board):
    b = copy.deepcopy(board)
    b.pop("datetime", None)
    return b


def _locate_symbol(board, symbol, day_stem="", hour_stem=""):
    """按公开口径独立定位用神；日/时干为甲时按旬首所隐六仪定位。"""
    outer = [p for p in board["palaces"] if p["palace"] != 5]

    def stem_loc(stem):
        for p in outer:
            if p["heaven_stem"] == stem:
                return p
        for p in outer:
            if p.get("ji_stem") == stem:
                return p
        return None

    if symbol in DOOR_EL:
        return next(p for p in outer if p["door"] == symbol)
    if symbol == "日干":
        if day_stem == "甲":
            return stem_loc(XUN_HIDDEN[_xun_shou(board["four_pillars"]["day"])])
        return stem_loc(day_stem)
    if symbol == "时干":
        if hour_stem == "甲":
            return stem_loc(XUN_HIDDEN[_xun_shou(board["four_pillars"]["hour"])])
        return stem_loc(hour_stem)
    if symbol == "值符":
        return _by_num(board)[board["zhi_fu"]["palace"]]
    return stem_loc(symbol)


class QimenProfessionalTest(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls._cache = {}

    def _run(self, payload, use_cache=True):
        """调用 CLI；返回 (res, raw_stdout)。use_cache 仅缓存成功结果。"""
        key = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        if use_cache and key in self._cache:
            return copy.deepcopy(self._cache[key]), None
        env = os.environ.copy()
        env["TZ"] = "UTC"  # 引擎固定 Asia/Shanghai 墙钟，不应受宿主时区影响
        proc = subprocess.run(
            [NODE, str(ENGINE), "qimen"],
            input=json.dumps(payload, ensure_ascii=False),
            text=True, capture_output=True, cwd=str(ROOT), env=env, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=f"exit={proc.returncode} stderr={proc.stderr!r} payload={payload!r}")
        self.assertEqual(proc.stderr, "", msg=f"stderr={proc.stderr!r} payload={payload!r}")
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, msg=f"stdout 非单行 JSON: {proc.stdout!r}")
        try:
            res = json.loads(lines[0])
        except Exception as exc:  # pragma: no cover
            self.fail(f"stdout 不是合法 JSON: {exc}: {lines[0][:200]!r}")
        if use_cache and res.get("ok") is True:
            self._cache[key] = res
        return copy.deepcopy(res), lines[0]

    def _ok(self, payload, use_cache=True):
        res, _ = self._run(payload, use_cache=use_cache)
        self.assertIs(res.get("ok"), True, msg=f"期望 ok:true，实际：{res}")
        return res

    def _err(self, payload):
        res, raw = self._run(payload, use_cache=False)
        self.assertIs(res.get("ok"), False, msg=f"期望 ok:false，实际：{res}")
        self.assertNotIn("board", res)
        return res, raw

    def _yong(self, res):
        return _sections(res)["yong_shen"]

    def _node(self, script, use_cache=False):
        proc = subprocess.run([NODE, "-e", script], text=True, capture_output=True, cwd=str(ROOT), timeout=60)
        self.assertEqual(proc.returncode, 0, msg=f"node script failed: {proc.stderr!r}")
        return json.loads(proc.stdout.strip())

    # ------------------------------------------------------------------ 默认兼容
    def test_01_default_chai_bu_compat_and_professional_schema(self):
        r0 = self._ok(BASE)
        board = r0["board"]
        self.assertEqual(board["ju_method"], "chai_bu")
        self.assertEqual(board["meta"], {"ju_method": "chai_bu", "ju_method_label": "拆补法"})
        self.assertEqual(board["method"], {"name": "拆补法", "dun": "阳遁", "ju": 4, "yuan": "下元", "dunju": "阳遁4局·下元"})
        self.assertEqual(r0["meta"]["ju_method"], "chai_bu")
        self.assertEqual(r0["meta"]["ju_method_label"], "拆补法")
        self.assertEqual(r0["meta"]["rule_version"], "qimen-chaibu-hybrid-v1")
        self.assertEqual(r0["meta"]["input"], BASE)
        self.assertNotIn("question", r0["meta"]["input"])
        self.assertEqual(r0["warnings"], [])
        tags = r0["rule_tags"]
        self.assertEqual(len(tags), 18)
        self.assertFalse(any(t.startswith("定局法·") for t in tags))
        self.assertFalse(any(t.startswith("专业层：") for t in tags))

        prof = board["professional"]
        self.assertEqual(set(prof), {"version", "title", "school", "sections", "highlights", "notes", "disclaimer"})
        self.assertEqual(prof["version"], "1.0.0")
        self.assertIn("奇门", prof["title"])
        self.assertIn("拆补法", prof["school"])
        self.assertIn("时家转盘", prof["school"])
        sids = [s["id"] for s in prof["sections"]]
        self.assertEqual(sids, ["ju_method", "patterns", "men_po", "ji_xing", "ru_mu", "kong_wang", "wang_shuai", "geju", "yong_shen"])
        self.assertEqual([s["title"] for s in prof["sections"]], ["定局法", "十干克应（天盘干＋地盘干）与特殊吉格", "门迫", "六仪击刑", "入墓", "空亡", "旺相休囚", "格局（第三批）", "按所问取用神"])
        for sec in prof["sections"]:
            self.assertEqual(set(sec), {"id", "title", "items"})
            self.assertIsInstance(sec["items"], list)
            self.assertTrue(sec["items"], msg=f"{sec['id']} 为空")
            for item in sec["items"]:
                self.assertIsInstance(item, str)
                self.assertTrue(item.strip())
        self.assertTrue(prof["highlights"] and all(isinstance(x, str) and x.strip() for x in prof["highlights"]))
        self.assertTrue(prof["notes"] and all(isinstance(x, str) and x.strip() for x in prof["notes"]))
        self.assertIn("传统文化象意参考", prof["disclaimer"])
        self.assertIn("不构成", prof["disclaimer"])
        self.assertIn("不预测结果", prof["disclaimer"])
        self.assertIn("不给概率或分数", prof["disclaimer"])
        # 旧字段仍在且不被破坏
        for key in ("datetime", "four_pillars", "solar_term", "method", "xun_shou", "fu_shou", "zhi_fu", "zhi_shi", "palaces", "center", "tian_qin", "void", "source"):
            self.assertIn(key, board)
        self.assertEqual(len(board["palaces"]), 9)

    def test_02_explicit_chai_bu_matches_default_with_input_echo(self):
        r0 = self._ok(BASE)
        r1 = self._ok(dict(BASE, ju_method="chai_bu"))
        self.assertEqual(r0["board"], r1["board"])
        self.assertEqual(r1["meta"]["input"], dict(BASE, ju_method="chai_bu"))
        self.assertNotIn("question", r1["meta"]["input"])
        self.assertEqual(r1["rule_tags"], r0["rule_tags"])
        self.assertEqual(r1["warnings"], r0["warnings"])
        self.assertEqual(r1["meta"]["ju_method"], "chai_bu")

    def test_03_invalid_ju_method_rejected(self):
        for bad in [123, "", "拆补法", "chai-bu", "ZHI_RUN", None, True, [], {}, "zhi_run "]:
            res, _ = self._err(dict(BASE, ju_method=bad))
            self.assertEqual(res.get("code"), "INVALID_INPUT", msg=f"ju_method={bad!r}")
            self.assertIn("ju_method", res.get("error", ""))
            self.assertIn("chai_bu", res.get("error", ""))

    # ------------------------------------------------------------------ 三种定局法
    def test_04_three_methods_change_board_and_share_professional_core(self):
        # 2026-02-04 03:00（立春交节后）：三法定局各不相同
        a = {"year": 2026, "month": 2, "day": 4, "hour": 3, "minute": 0}
        exp_a = {
            "chai_bu": ("拆补法", "阳遁", 3, "上元", "阳遁3局·上元"),
            "zhi_run": ("置闰法", "阳遁", 8, "上元", "阳遁8局·上元"),
            "mao_shan": ("茅山法", "阳遁", 6, "下元", "阳遁6局·下元"),
        }
        ra = {}
        for method, (name, dun, ju, yuan, dunju) in exp_a.items():
            res = self._ok(dict(a, ju_method=method))
            ra[method] = res
            b = res["board"]
            self.assertEqual(b["method"], {"name": name, "dun": dun, "ju": ju, "yuan": yuan, "dunju": dunju})
            self.assertEqual(b["ju_method"], method)
            self.assertEqual(b["meta"], {"ju_method": method, "ju_method_label": name})
            self.assertEqual(res["meta"]["ju_method"], method)
            self.assertEqual(res["meta"]["ju_method_label"], name)
            self.assertEqual(res["meta"]["input"], dict(a, ju_method=method))
            self.assertIn(name, b["professional"]["school"])
            self.assertTrue(b["professional"]["highlights"][0].startswith(f"定局：{name} · {dunju}（"))
            self.assertEqual(len(res["rule_tags"]), 18 if method == "chai_bu" else 20)
        sigs = {m: _chart_sig(ra[m]["board"]) for m in exp_a}
        self.assertEqual(len({json.dumps(s, ensure_ascii=False) for s in sigs.values()}), 3, msg="三法定局不同却没有重排 board")
        # 定局法必须真实改变八宫盘面，而非只改标签
        for m1, m2 in (("chai_bu", "zhi_run"), ("chai_bu", "mao_shan"), ("zhi_run", "mao_shan")):
            self.assertNotEqual(sigs[m1], sigs[m2], msg=f"{m1} 与 {m2} 盘面相同")
        # 2026-12-27 11:30：拆补与置闰同局 → 八宫/核心判断完全一致；茅山不同局 → 盘面不同
        zb = self._ok(dict(BASE, ju_method="zhi_run"))
        mb = self._ok(dict(BASE, ju_method="mao_shan"))
        cb = self._ok(dict(BASE, ju_method="chai_bu"))
        self.assertEqual(zb["board"]["method"]["dunju"], "阳遁4局·下元")
        self.assertEqual(mb["board"]["method"]["dunju"], "阳遁7局·中元")
        self.assertEqual(cb["board"]["method"]["dunju"], "阳遁4局·下元")
        self.assertEqual(_chart_sig(cb["board"]), _chart_sig(zb["board"]))
        self.assertNotEqual(_chart_sig(cb["board"]), _chart_sig(mb["board"]))
        sa, sz = _sections(cb), _sections(zb)
        for sid in CORE_SECTIONS:
            self.assertEqual(sa[sid], sz[sid], msg=f"同局下 {sid} 不应因定局法标签不同而变化")
        self.assertEqual(cb["board"]["method"]["name"], "拆补法")
        self.assertEqual(zb["board"]["method"]["name"], "置闰法")

    def test_05_method_tags_warnings_and_transparency(self):
        a = {"year": 2026, "month": 2, "day": 4, "hour": 3, "minute": 0}
        z = self._ok(dict(a, ju_method="zhi_run"))
        m = self._ok(dict(a, ju_method="mao_shan"))
        c = self._ok(dict(a, ju_method="chai_bu"))
        zw = "\n".join(z["warnings"])
        mw = "\n".join(m["warnings"])
        # 置闰：九日阈值、23点、符头与实际节气不同、与拆补对照
        for needle in ("置闰法：", "超九日", "hour=23（23:00–23:59）按次日子时（次日 00:00）定局", "未实现“超十四日”派",
                       "已交节气为「大寒」", "置闰法与拆补法定局不同：置闰法 阳遁8局·上元；拆补法 阳遁3局·上元"):
            self.assertIn(needle, zw, msg=f"置闰 warnings 缺少：{needle}")
        zju = "\n".join(_sections(z)["ju_method"])
        for needle in ("符头定局节气「立春」", "盘面实际已交节气为「大寒」", "符头 己酉", "上元符头 己酉", "超接 正授（0 天）", "置闰：否", "拆补法对照：阳遁3局·上元"):
            self.assertIn(needle, zju, msg=f"置闰过程缺少：{needle}")
        zt = z["rule_tags"][18:]
        self.assertEqual(len(z["rule_tags"]), 20)
        self.assertTrue(zt[0].startswith("定局法·置闰法："))
        self.assertIn("超九日", zt[0])
        self.assertIn("hour=23", zt[0])
        self.assertTrue(zt[1].startswith("专业层："))
        self.assertIn("十干克应（81 组）", zt[1])
        self.assertIn("三种定局法共用同一套专业规则", zt[1])
        self.assertTrue(z["board"]["professional"]["notes"][0].startswith("定局口径：置闰法（zhi_run）"))
        self.assertIn("未实现“超十四日”派", z["board"]["professional"]["notes"][0])
        # 茅山：每元 60 时辰/120 小时、23:00 不换定局日、与拆补对照
        for needle in ("茅山法：", "每元 60 时辰/120 小时", "上元<60、中元<120、下元≥120", "不按符头、不置闰、23:00 不换定局日",
                       "茅山法与拆补法定局不同：茅山法 阳遁6局·下元；拆补法 阳遁3局·上元", "vendor/bigfish-qimen/src/engines/maoshan.ts"):
            self.assertIn(needle, mw, msg=f"茅山 warnings 缺少：{needle}")
        mt = m["rule_tags"][18:]
        self.assertEqual(len(m["rule_tags"]), 20)
        self.assertTrue(mt[0].startswith("定局法·茅山法："))
        self.assertIn("60 时辰", mt[0])
        self.assertIn("23:00 不换定局日", mt[0])
        self.assertTrue(mt[1].startswith("专业层："))
        self.assertTrue(m["board"]["professional"]["notes"][0].startswith("定局口径：茅山法（mao_shan）"))
        self.assertIn("上元<60、中元<120、下元≥120", m["board"]["professional"]["notes"][0])
        # 同局时拆补/置闰：不误报“定局不同”，notes 明示同局
        zsame = self._ok(dict(BASE, ju_method="zhi_run"))
        zsw = "\n".join(zsame["warnings"])
        self.assertNotIn("置闰法与拆补法定局不同", zsw)
        self.assertTrue(any("两法口径不同但此盘结果一致" in n for n in zsame["board"]["professional"]["notes"]))
        # 拆补法保持旧标签与旧说明，不新增专业标签
        self.assertEqual(len(c["rule_tags"]), 18)
        self.assertEqual(c["board"]["professional"]["notes"][0][:6], "定局口径：拆")
        # chai_bu 对照值只作为对照文本出现，不参与排盘
        self.assertIn("拆补法对照：阳遁3局·上元", "\n".join(_sections(z)["ju_method"]))
        self.assertIn("拆补法对照：阳遁3局·上元", "\n".join(_sections(m)["ju_method"]))

    def test_06_zhi_run_leap_month_2024_12_22(self):
        day = {"year": 2024, "month": 12, "day": 22, "hour": 12, "minute": 0}
        z = self._ok(dict(day, ju_method="zhi_run"))
        c = self._ok(dict(day, ju_method="chai_bu"))
        m = self._ok(dict(day, ju_method="mao_shan"))
        self.assertEqual(c["board"]["method"]["dunju"], "阳遁4局·下元")
        self.assertEqual(z["board"]["method"], {"name": "置闰法", "dun": "阴遁", "ju": 1, "yuan": "下元", "dunju": "阴遁1局·下元"})
        self.assertEqual(m["board"]["method"]["dunju"], "阳遁1局·上元")
        self.assertEqual(z["board"]["solar_term"]["name"], "冬至")
        self.assertEqual(z["board"]["four_pillars"], {"year": "甲辰", "month": "丙子", "day": "庚申", "hour": "壬午"})
        zw = "\n".join(z["warnings"])
        for needle in ("本盘符头超九日，已触发置闰", "符头 己未", "上元符头 己酉", "局数为 阴遁1局·下元",
                       "置闰法与拆补法定局不同：置闰法 阴遁1局·下元；拆补法 阳遁4局·下元"):
            self.assertIn(needle, zw, msg=f"置闰触发日 warnings 缺少：{needle}")
        ju = _sections(z)["ju_method"]
        self.assertEqual(len(ju), 3)
        self.assertTrue(ju[0].startswith("本盘定局：置闰法 · 阴遁1局·下元（大雪；四柱 甲辰 丙子 庚申 壬午"))
        for needle in ("符头定局节气「大雪」", "盘面实际已交节气为「冬至」", "符头 己未", "上元符头 己酉",
                       "超接 接气（5 天）", "置闰：是", "拆补法对照：阳遁4局·下元", "过十四日而闰", "未实现十四日派"):
            self.assertIn(needle, ju[1], msg=f"置闰过程缺少：{needle}")
        self.assertIn("同一套规则", ju[2])
        self.assertEqual(z["board"]["professional"]["highlights"][0], "定局：置闰法 · 阴遁1局·下元（大雪；四柱 甲辰 丙子 庚申 壬午）。")
        self.assertNotEqual(_chart_sig(z["board"]), _chart_sig(c["board"]))
        self.assertNotEqual(_chart_sig(z["board"]), _chart_sig(m["board"]))
        self.assertNotEqual(_sections(z)["patterns"], _sections(c)["patterns"])

    def test_07_zhi_run_fu_tou_term_vs_actual_term_transparency(self):
        day = {"year": 2026, "month": 6, "day": 21, "hour": 12, "minute": 0}  # 甲午时
        z = self._ok(dict(day, ju_method="zhi_run"))
        c = self._ok(dict(day, ju_method="chai_bu"))
        self.assertEqual(z["board"]["solar_term"]["name"], "芒种")
        self.assertEqual(z["board"]["method"]["dunju"], "阴遁9局·上元")
        self.assertEqual(c["board"]["method"]["dunju"], "阳遁6局·上元")
        zw = "\n".join(z["warnings"])
        self.assertIn("符头定局所用节气为「夏至」", zw)
        self.assertIn("盘面实际已交节气为「芒种」", zw)
        self.assertIn("超神/接气换局；qimen-dunjia 内置符头口径，局数按符头节气起", zw)
        ju = _sections(z)["ju_method"]
        self.assertIn("符头定局节气「夏至」", ju[1])
        self.assertIn("实际已交节气为「芒种」", ju[1])
        self.assertIn("符头 甲子", ju[1])
        self.assertIn("超接 超神（2 天）", ju[1])
        self.assertIn("置闰：否", ju[1])
        self.assertNotEqual(_chart_sig(z["board"]), _chart_sig(c["board"]))

    def test_08_zhi_run_23_uses_next_midnight_ju(self):
        late = dict(BASE, hour=23, minute=30, ju_method="zhi_run")
        next0 = {"year": 2026, "month": 12, "day": 28, "hour": 0, "minute": 0, "ju_method": "zhi_run"}
        r_late = self._ok(late)
        r_next = self._ok(next0)
        self.assertEqual(r_late["board"]["four_pillars"], r_next["board"]["four_pillars"])
        self.assertEqual(r_late["board"]["four_pillars"]["day"], "丙子")
        self.assertEqual(r_late["board"]["method"]["dunju"], "阳遁4局·下元")
        self.assertEqual(r_late["board"]["method"], r_next["board"]["method"])
        self.assertEqual(_strip_dt(r_late["board"]), _strip_dt(r_next["board"]))
        self.assertEqual(r_late["board"]["professional"], r_next["board"]["professional"])
        self.assertIn("hour=23（23:00–23:59）按次日子时（次日 00:00）定局", "\n".join(r_late["warnings"]))

    def test_09_mao_shan_elapsed_shichen_and_23_no_day_switch(self):
        r = self._ok(dict(BASE, ju_method="mao_shan"))
        self.assertEqual(r["board"]["method"], {"name": "茅山法", "dun": "阳遁", "ju": 7, "yuan": "中元", "dunju": "阳遁7局·中元"})
        term = datetime.strptime(r["board"]["solar_term"]["time"], "%Y-%m-%d %H:%M:%S")
        now = datetime.strptime(r["board"]["datetime"], "%Y-%m-%d %H:%M")
        self.assertEqual(r["board"]["solar_term"]["name"], "冬至")
        elapsed_sec = (now - term).total_seconds()
        shichen = int(elapsed_sec // 7200)
        self.assertEqual(shichen, 63)
        ju = _sections(r)["ju_method"]
        self.assertIn(f"距「冬至」交节已过 {shichen} 个时辰（每元 60 时辰），取中元", ju[1])
        self.assertIn("拆补法对照：阳遁4局·下元", ju[1])
        self.assertIn("茅山法不随日柱换日（23:00 不换定局日）", ju[1])
        self.assertIn("已过 63 个时辰", ju[1])
        self.assertIn("上元<60、中元<120、下元≥120", r["board"]["professional"]["notes"][0])
        # 23:00 / 23:30 同为戊子时，不因日柱换日而改变定局；与 23:00 盘面一致（仅 datetime/输入分钟不同）
        r2300 = self._ok({"year": 2026, "month": 12, "day": 27, "hour": 23, "minute": 0, "ju_method": "mao_shan"})
        r2330 = self._ok({"year": 2026, "month": 12, "day": 27, "hour": 23, "minute": 30, "ju_method": "mao_shan"})
        self.assertEqual(r2300["board"]["four_pillars"]["hour"], "戊子")
        self.assertEqual(r2330["board"]["four_pillars"]["hour"], "戊子")
        self.assertEqual(r2300["board"]["datetime"], "2026-12-27 23:00")
        self.assertEqual(r2330["board"]["datetime"], "2026-12-27 23:30")
        self.assertEqual(r2300["board"]["method"], r2330["board"]["method"])
        self.assertEqual(r2300["board"]["method"]["dunju"], "阳遁7局·中元")
        self.assertEqual(_chart_sig(r2300["board"]), _chart_sig(r2330["board"]))
        self.assertEqual(_strip_dt(r2300["board"]), _strip_dt(r2330["board"]))
        self.assertIn("23:00 不换定局日", "\n".join(r2300["warnings"]))

    def test_10_mao_shan_yuan_boundary_120_shichen(self):
        # 冬至 2026-12-22 04:50:14 起算：2027-01-01 04:00 为第 119 个时辰（中元），05:00 为第 120 个时辰（下元）
        p04 = {"year": 2027, "month": 1, "day": 1, "hour": 4, "minute": 0, "ju_method": "mao_shan"}
        p05 = {"year": 2027, "month": 1, "day": 1, "hour": 5, "minute": 0, "ju_method": "mao_shan"}
        r04 = self._ok(p04)
        r05 = self._ok(p05)
        self.assertEqual(r04["board"]["solar_term"]["name"], "冬至")
        self.assertEqual(r05["board"]["solar_term"]["name"], "冬至")
        term = datetime.strptime(r04["board"]["solar_term"]["time"], "%Y-%m-%d %H:%M:%S")
        sh04 = int((datetime.strptime(r04["board"]["datetime"], "%Y-%m-%d %H:%M") - term).total_seconds() // 7200)
        sh05 = int((datetime.strptime(r05["board"]["datetime"], "%Y-%m-%d %H:%M") - term).total_seconds() // 7200)
        self.assertEqual((sh04, sh05), (119, 120))
        self.assertEqual(r04["board"]["method"]["dunju"], "阳遁7局·中元")
        self.assertEqual(r05["board"]["method"]["dunju"], "阳遁4局·下元")
        self.assertIn("已过 119 个时辰（每元 60 时辰），取中元", _sections(r04)["ju_method"][1])
        self.assertIn("已过 120 个时辰（每元 60 时辰），取下元", _sections(r05)["ju_method"][1])
        self.assertIn("拆补法对照：阳遁1局·上元", _sections(r04)["ju_method"][1])
        self.assertNotEqual(_chart_sig(r04["board"]), _chart_sig(r05["board"]))

    # ------------------------------------------------------------------ 确定性与边界
    def test_11_professional_deterministic_and_minute_invariance(self):
        # 无缓存重复调用应完全一致（含 meta/rule_tags/warnings/professional）
        r1, raw1 = self._run(BASE, use_cache=False)
        r2, raw2 = self._run(BASE, use_cache=False)
        self.assertEqual(raw1, raw2)
        self.assertEqual(r1, r2)
        self.assertIs(r1["ok"], True)
        # 非交节小时：11:00/11:30/11:59 三法 board 相同（仅 datetime 与输入分钟不同）
        for method in ("chai_bu", "zhi_run", "mao_shan"):
            boards = []
            for minute in (0, 30, 59):
                res = self._ok(dict(BASE, minute=minute, ju_method=method))
                self.assertEqual(res["meta"]["input"]["minute"], minute)
                boards.append(res["board"])
            self.assertEqual(_strip_dt(boards[0]), _strip_dt(boards[1]), msg=f"{method} 11:00 vs 11:30")
            self.assertEqual(_strip_dt(boards[1]), _strip_dt(boards[2]), msg=f"{method} 11:30 vs 11:59")
            self.assertEqual(boards[0]["datetime"], "2026-12-27 11:00")
            self.assertEqual(boards[2]["datetime"], "2026-12-27 11:59")

    # ------------------------------------------------------------------ 十干克应/格局
    def test_12_ten_stem_ke_ying_eight_palaces_match_board(self):
        known = {
            11: {
                1: ("螣蛇夭矫", "凶格"), 2: ("水蛇入火", "凶格"), 3: ("白虎猖狂", "凶格"), 4: ("太白天乙伏宫", "凶格"),
                6: ("值符飞宫", "凶格"), 7: ("青龙逃走", "凶格"), 8: ("火入天罗", "凶格"), 9: ("朱雀投江", "凶格"),
            },
            15: {
                1: ("狱神得奇", "吉格"), 2: ("青龙返首", "吉格"), 3: ("人遁", "吉格"), 4: ("蛇化龙", "吉格"),
                6: ("荧入太白", "凶格"), 7: ("网盖天牢", "凶格"), 8: ("小格", "凶格"), 9: ("华盖青龙", "吉格"),
            },
        }
        for hour, table in known.items():
            res = self._ok({"year": 2026, "month": 1, "day": 3, "hour": hour, "minute": 0})
            items = _sections(res)["patterns"]
            joined = "\n".join(items)
            by = _by_num(res["board"])
            ge = [it for it in items if "｜" in it and "：天盘" in it and "＋地盘" in it and "断语：" in it]
            self.assertEqual(len(ge), 8, msg=f"{hour}时八宫十干克应条目数")
            for num in OUTER:
                p = by[num]
                name, ji = table[num]
                needle = f"{name}（{ji}）｜{PALACE_LABEL[num]}：天盘{p['heaven_stem']}＋地盘{p['earth_stem']}；断语："
                self.assertIn(needle, joined, msg=f"{hour}时 {PALACE_LABEL[num]} 克应不符")
            # 中五宫不参与十干克应（寄坤），也不重复列天禽寄干
            self.assertFalse(any("｜中五宫：天盘" in it for it in items))
            self.assertIn("中五宫寄坤不论十干克应", joined)
            self.assertIn("81 组", joined)
            self.assertIn("同一宫可同时命中吉格与凶格", joined)
        # 81 组表在 JS 侧完整且可被 Node 读取（另见 test_21）

    def test_13_san_qi_de_shi_and_yu_nv_shou_men(self):
        for hour in (11, 15):
            res = self._ok({"year": 2026, "month": 1, "day": 3, "hour": hour, "minute": 0})
            items = _sections(res)["patterns"]
            joined = "\n".join(items)
            by = _by_num(res["board"])
            # 三奇得使：乙逢己/辛、丙逢戊/庚、丁逢壬/癸（按天盘奇 + 地盘干）
            expected = []
            for num in OUTER:
                p = by[num]
                if p["heaven_stem"] in SAN_QI_DE_SHI and p["earth_stem"] in SAN_QI_DE_SHI[p["heaven_stem"]]:
                    expected.append((num, p["heaven_stem"], p["earth_stem"], SAN_QI_DE_SHI[p["heaven_stem"]][p["earth_stem"]]))
            self.assertEqual(len([it for it in items if it.startswith("三奇得使（吉格）｜")]), len(expected), msg=f"{hour}时三奇得使数量")
            for num, h, e, xun in expected:
                needle = f"三奇得使（吉格）｜{PALACE_LABEL[num]}：天盘{h}奇＋地盘{e}（{xun}）；"
                self.assertIn(needle, joined, msg=f"{hour}时缺 {needle}")
            # 玉女守门：值使门落宫与地盘丁奇同宫
            zs = res["board"]["zhi_shi"]
            zs_p = by[zs["palace"]]
            yunv = zs_p["earth_stem"] == "丁"
            yunv_items = [it for it in items if it.startswith("玉女守门（吉格）｜")]
            self.assertEqual(len(yunv_items), 1 if yunv else 0, msg=f"{hour}时玉女守门判定")
            if yunv:
                self.assertIn(f"玉女守门（吉格）｜{PALACE_LABEL[zs_p['palace']]}：值使{zs['door']}落宫，地盘丁奇同宫", joined)
                self.assertIn("值使门加临地盘丁奇", joined)
        # 11:00 同时存在 乙+辛 的“青龙逃走（凶格）”与“三奇得使（吉格）”，不得互相覆盖
        res11 = self._ok({"year": 2026, "month": 1, "day": 3, "hour": 11, "minute": 0})
        s11 = "\n".join(_sections(res11)["patterns"])
        self.assertIn("青龙逃走（凶格）｜兑七宫", s11)
        self.assertIn("三奇得使（吉格）｜兑七宫", s11)
        # 15:00 三奇得使 乾六宫 丙+庚；玉女守门不成立
        res15 = self._ok({"year": 2026, "month": 1, "day": 3, "hour": 15, "minute": 0})
        s15 = "\n".join(_sections(res15)["patterns"])
        self.assertIn("三奇得使（吉格）｜乾六宫：天盘丙奇＋地盘庚（甲申庚）", s15)
        self.assertNotIn("玉女守门（吉格）｜", s15)

    # ------------------------------------------------------------------ 门迫/击刑/入墓
    def test_14_men_po_and_gong_po_independent(self):
        for hour in (11, 15):
            res = self._ok({"year": 2026, "month": 1, "day": 3, "hour": hour, "minute": 0})
            items = _sections(res)["men_po"]
            by = _by_num(res["board"])
            po, gongpo = [], []
            for num in OUTER:
                p = by[num]
                d_el = DOOR_EL[p["door"]]
                p_el = PALACE_EL[num]
                if KE[d_el] == p_el:
                    po.append((num, p["door"], d_el, p_el))
                if KE[p_el] == d_el:
                    gongpo.append((num, p["door"]))
            po_items = [it for it in items if it.startswith("门迫｜")]
            self.assertEqual(len(po_items), len(po), msg=f"{hour}时门迫数量")
            if po:
                self.assertFalse(items[0].startswith("未见门迫"))
            else:
                self.assertTrue(items[0].startswith("未见门迫："))
            for num, door, d_el, p_el in po:
                needle = f"门迫｜{PALACE_LABEL[num]}：{door}（{d_el}）克{PALACE_LABEL[num]}（{p_el}），门克宫为门迫"
                self.assertIn(needle, "\n".join(items), msg=f"{hour}时门迫 {door}@{num}")
            last = items[-1]
            if gongpo:
                expect = "备参：宫迫有 " + "、".join(f"{PALACE_LABEL[n]}·{d}" for n, d in gongpo) + "。"
            else:
                expect = "备参：宫迫未见。"
            self.assertIn(expect, last, msg=f"{hour}时宫迫备参")
            self.assertIn("门克宫为门迫；宫克门为宫迫（门受制，不并入本条", last)
        # 11:00：门迫 生门坎一宫、伤门艮八宫；15:00：无门迫，宫迫震三宫·生门、艮八宫·休门
        r11 = self._ok({"year": 2026, "month": 1, "day": 3, "hour": 11, "minute": 0})
        m11 = "\n".join(_sections(r11)["men_po"])
        self.assertIn("门迫｜坎一宫：生门（土）克坎一宫（水）", m11)
        self.assertIn("门迫｜艮八宫：伤门（木）克艮八宫（土）", m11)
        self.assertIn("备参：宫迫未见。", m11)
        r15 = self._ok({"year": 2026, "month": 1, "day": 3, "hour": 15, "minute": 0})
        m15 = "\n".join(_sections(r15)["men_po"])
        self.assertIn("未见门迫：", m15)
        self.assertIn("备参：宫迫有 震三宫·生门、艮八宫·休门。", m15)

    def test_15_ji_xing_independent(self):
        for hour in (11, 15):
            res = self._ok({"year": 2026, "month": 1, "day": 3, "hour": hour, "minute": 0})
            items = _sections(res)["ji_xing"]
            by = _by_num(res["board"])
            expected = []
            for num in OUTER:
                p = by[num]
                stem = p["heaven_stem"]
                if stem in JI_XING and JI_XING[stem][0] == num:
                    expected.append((num, stem, JI_XING[stem][1]))
            ge = [it for it in items if it.startswith("六仪击刑｜")]
            self.assertEqual(len(ge), len(expected), msg=f"{hour}时击刑数量")
            if expected:
                for num, stem, desc in expected:
                    needle = f"六仪击刑｜{PALACE_LABEL[num]}：天盘{stem}落{PALACE_LABEL[num]}（{desc}）"
                    self.assertIn(needle, "\n".join(items), msg=f"{hour}时击刑 {stem}@{num}")
            else:
                self.assertTrue(items[0].startswith("未见六仪击刑："))
            self.assertIn("只取天盘六仪，中五与天禽寄干不论", "\n".join(items))
        r15 = self._ok({"year": 2026, "month": 1, "day": 3, "hour": 15, "minute": 0})
        s15 = "\n".join(_sections(r15)["ji_xing"])
        self.assertIn("六仪击刑｜巽四宫：天盘壬落巽四宫（甲辰壬落巽四宫，辰辰自刑）", s15)
        self.assertIn("六仪击刑｜艮八宫：天盘庚落艮八宫（甲申庚落艮八宫，申寅相刑）", s15)
        r11 = self._ok({"year": 2026, "month": 1, "day": 3, "hour": 11, "minute": 0})
        self.assertTrue(_sections(r11)["ji_xing"][0].startswith("未见六仪击刑："))

    def test_16_ru_mu_independent_and_yi_at_kun_alternative(self):
        for hour in (11, 15):
            res = self._ok({"year": 2026, "month": 1, "day": 3, "hour": hour, "minute": 0})
            items = _sections(res)["ru_mu"]
            by = _by_num(res["board"])
            expected = []
            for num in OUTER:
                p = by[num]
                stem = p["heaven_stem"]
                if stem in RU_MU and RU_MU[stem] == num:
                    expected.append((num, stem))
            ge = [it for it in items if it.startswith("入墓｜")]
            self.assertEqual(len(ge), len(expected), msg=f"{hour}时入墓数量")
            for num, stem in expected:
                needle = f"入墓｜{PALACE_LABEL[num]}：天盘{stem}落{PALACE_LABEL[num]}（{RU_MU_DESC[stem]}）"
                self.assertIn(needle, "\n".join(items), msg=f"{hour}时入墓 {stem}@{num}")
            alt = any("异说提示｜坤二宫：天盘乙奇落坤二宫" in it for it in items)
            self.assertEqual(alt, by[2]["heaven_stem"] == "乙", msg=f"{hour}时乙落坤异说触发条件")
            if not expected:
                self.assertTrue(items[0].startswith("未见入墓："))
            self.assertIn("只取天盘干", "\n".join(items))
        r15 = self._ok({"year": 2026, "month": 1, "day": 3, "hour": 15, "minute": 0})
        s15 = "\n".join(_sections(r15)["ru_mu"])
        self.assertIn("入墓｜巽四宫：天盘壬落巽四宫（壬墓在辰，落巽四宫）", s15)
        self.assertIn("入墓｜乾六宫：天盘丙落乾六宫（丙墓在戌，落乾六宫）", s15)
        self.assertIn("入墓｜艮八宫：天盘庚落艮八宫（庚墓在丑，落艮八宫）", s15)
        r11 = self._ok({"year": 2026, "month": 1, "day": 3, "hour": 11, "minute": 0})
        s11 = "\n".join(_sections(r11)["ru_mu"])
        self.assertIn("入墓｜乾六宫：天盘戊落乾六宫（戊墓在戌，落乾六宫）", s11)
        self.assertNotIn("异说提示｜坤二宫", s11)
        # 2026-01-01 01:00：天盘乙落坤二宫，但主表（乙丙戊→乾）不计入墓；仅备参异说，不重复计数
        alt = self._ok({"year": 2026, "month": 1, "day": 1, "hour": 1, "minute": 0})
        self.assertEqual(_by_num(alt["board"])[2]["heaven_stem"], "乙")
        items = _sections(alt)["ru_mu"]
        self.assertTrue(items[0].startswith("未见入墓："))
        self.assertFalse(any(it.startswith("入墓｜坤二宫") for it in items))
        self.assertIn("异说提示｜坤二宫：天盘乙奇落坤二宫", "\n".join(items))
        self.assertIn("不重复计数", "\n".join(items))
        self.assertIn("另有乙落坤二宫之异说提示", "\n".join(alt["board"]["professional"]["highlights"]))

    # ------------------------------------------------------------------ 空亡/旺衰
    def test_17_kong_wang_independent(self):
        for chart in ({"year": 2026, "month": 1, "day": 3, "hour": 11, "minute": 0},
                      {"year": 2024, "month": 2, "day": 10, "hour": 8, "minute": 0}):
            res = self._ok(chart)
            items = _sections(res)["kong_wang"]
            board = res["board"]
            pillars = board["four_pillars"]
            hour_void = _xun_void(pillars["hour"])
            day_void = _xun_void(pillars["day"])
            year_void = _xun_void(pillars["year"])
            month_void = _xun_void(pillars["month"])
            by = _by_num(board)
            hour_hits = [n for n in OUTER if any(b in PALACE_BRANCHES[n] for b in hour_void)]
            day_hits = [n for n in OUTER if any(b in PALACE_BRANCHES[n] for b in day_void)]
            hit = sorted(set(hour_hits) | set(day_hits))
            hit_items = [it for it in items if it.startswith("空亡｜")]
            self.assertEqual(len(hit_items), len(hit), msg=f"{chart} 空亡宫数")
            for num in hit:
                labels = []
                if num in hour_hits:
                    labels.append("时支旬空" + "".join(hour_void) + "落宫")
                if num in day_hits:
                    labels.append("日支旬空" + "".join(day_void) + "落宫")
                needle = f"空亡｜{PALACE_LABEL[num]}：" + "；".join(labels) + "；按“时支为主、日支为辅”论空。"
                self.assertIn(needle, "\n".join(items), msg=f"{chart} {PALACE_LABEL[num]}")
                if num == 2:
                    self.assertIn("中五寄坤二宫，坤宫空则寄宫同论。", "\n".join(hit_items))
            self.assertFalse(any("空亡｜中五宫" in it for it in items))

            def landing(void_branches):
                nums = [n for n in OUTER if any(b in PALACE_BRANCHES[n] for b in void_branches)]
                return "、".join(PALACE_LABEL[n] for n in nums) if nums else "八宫之外"

            backup = "备参：年支旬空（" + "".join(year_void) + "）落" + landing(year_void) + "；月支旬空（" + "".join(month_void) + "）落" + landing(month_void) + "；年/月空不计入命中。"
            self.assertIn(backup, items[-1], msg=f"{chart} 年月空备参")
            self.assertIn("口径：以时支旬空为主、日支旬空为辅，只列八宫", items[-1])
        # 2026-01-03 11:00 具体期望：时支寅卯落震三/艮八；日支申酉落坤二/兑七
        r = self._ok({"year": 2026, "month": 1, "day": 3, "hour": 11, "minute": 0})
        s = "\n".join(_sections(r)["kong_wang"])
        self.assertIn("空亡｜坤二宫：日支旬空申酉落宫；", s)
        self.assertIn("空亡｜震三宫：时支旬空寅卯落宫；", s)
        self.assertIn("空亡｜兑七宫：日支旬空申酉落宫；", s)
        self.assertIn("空亡｜艮八宫：时支旬空寅卯落宫；", s)
        self.assertIn("年支旬空（寅卯）落震三宫、艮八宫；月支旬空（午未）落坤二宫、离九宫", s)

    def test_18_wang_shuai_independent(self):
        for chart in ({"year": 2026, "month": 1, "day": 3, "hour": 15, "minute": 0},
                      {"year": 2024, "month": 2, "day": 10, "hour": 8, "minute": 0}):
            res = self._ok(chart)
            items = _sections(res)["wang_shuai"]
            board = res["board"]
            by = _by_num(board)
            month_branch = board["four_pillars"]["month"][1]
            season_text, month_el = _season(month_branch)
            inv_sheng = next(k for k, v in SHENG.items() if v == month_el)
            inv_ke = next(k for k, v in KE.items() if v == month_el)
            total = f"总则：以月支定月令（寅卯木、巳午火、申酉金、亥子水、辰戌丑未土），当令者旺、我生者相、生我者休、克我者囚、我克者死。本盘月令为「{month_branch}」，{season_text}（{month_el}旺，{SHENG[month_el]}相，{inv_sheng}休，{inv_ke}囚，{KE[month_el]}死）。"
            self.assertEqual(items[0], total)
            for num in (1, 2, 3, 4, 5, 6, 7, 8, 9):
                p = by[num]
                parts = [f"{p['star']}（{STAR_EL[p['star']]}）→ {_state(STAR_EL[p['star']], month_el)}"]
                if p["door"]:
                    parts.append(f"{p['door']}（{DOOR_EL[p['door']]}）→ {_state(DOOR_EL[p['door']], month_el)}")
                parts.append(f"天盘{p['heaven_stem']}（{STEM_EL[p['heaven_stem']]}）→ {_state(STEM_EL[p['heaven_stem']], month_el)}")
                if p["earth_stem"] and p["earth_stem"] != p["heaven_stem"]:
                    parts.append(f"地盘{p['earth_stem']}（{STEM_EL[p['earth_stem']]}）→ {_state(STEM_EL[p['earth_stem']], month_el)}")
                line = PALACE_LABEL[num] + ("（寄坤二宫）" if num == 5 else "") + "：" + "；".join(parts) + "。"
                self.assertIn(line, items, msg=f"{chart} {PALACE_LABEL[num]} 旺衰")
            self.assertEqual(len(items), 11)
            self.assertIn("九星另有烟波/法窍/统宗/三元经等门派异说，本层不采用", items[-1])
        # 2026-01-03 15:00（月令子·水旺）抽检
        r = self._ok({"year": 2026, "month": 1, "day": 3, "hour": 15, "minute": 0})
        s = "\n".join(_sections(r)["wang_shuai"])
        self.assertIn("本盘月令为「子」，冬·水旺（水旺，木相，金休，土囚，火死）。", s)
        self.assertIn("坎一宫：天柱（金）→ 休；开门（金）→ 休；天盘辛（金）→ 休；地盘丁（火）→ 死。", s)
        self.assertIn("中五宫（寄坤二宫）：天禽（土）→ 囚；天盘己（土）→ 囚。", s)

    # ------------------------------------------------------------------ 用神
    def test_19_yong_shen_default_job_and_targets(self):
        res = self._ok(BASE)
        items = self._yong(res)
        day_stem = res["board"]["four_pillars"]["day"][0]
        hour_stem = res["board"]["four_pillars"]["hour"][0]
        self.assertTrue(items[0].startswith("取用类别：求职/工作机会（job）。未填写所问事项（question 为空或未传）"))
        self.assertIn("question 原文不回显、不写入盘面", items[0])
        self.assertEqual(len(items), 6)  # 类别 + 4 用神 + 口径
        prefixes = ["开门〔工作/公司/岗位机会〕", "值符〔招聘方/主导方〕", f"日干{day_stem}〔求测人自己〕", f"时干{hour_stem}〔所问之事/进展〕"]
        for idx, prefix in enumerate(prefixes, start=1):
            self.assertTrue(items[idx].startswith(prefix + "：落"), msg=f"job 用神顺序 {idx}: {items[idx][:40]}")
        # 首取开门：独立定位门宫并核对落宫标签与首取摘要
        p_open = _locate_symbol(res["board"], "开门", day_stem, hour_stem)
        place = PALACE_LABEL[p_open["palace"]]
        self.assertIn(f"：落{place}；天盘{p_open['heaven_stem']}＋地盘{p_open['earth_stem']}，", items[1])
        self.assertIn(f"用神：按「求职/工作机会」取 开门、值符、日干、时干；首取开门落{place}。", "\n".join(res["board"]["professional"]["highlights"]))
        # 值符落宫按 zhi_fu.palace
        zf = res["board"]["zhi_fu"]
        zf_place = PALACE_LABEL[zf["palace"]] + ("（值符入中，寄坤二宫）" if zf.get("in_center") else "")
        self.assertIn(f"值符〔招聘方/主导方〕：落{zf_place}；", items[2])
        # 默认/空/空白/null 都按默认求职
        for q in ("", "   ", "\t\n", None):
            rq = self._ok(dict(BASE, question=q))
            yq = self._yong(rq)
            self.assertTrue(yq[0].startswith("取用类别：求职/工作机会（job）。未填写所问事项"), msg=f"question={q!r}")
            self.assertEqual(yq[1:5], items[1:5])

    def test_20_yong_shen_categories_priority_and_general(self):
        cases = [
            ("面试公司薪资", "salary", "薪资/待遇", "生门", "薪资/利润/收益"),
            ("岗位竞争", "competition", "竞争/对手", "庚", "竞争对手/竞争阻力"),
            ("公司岗位", "company", "公司/Offer/通知/合同/流程材料", "开门", "公司/岗位"),
            ("面试公司", "interview", "面试表达/临场发挥", "景门", "面试表达/临场表现"),
            ("面试薪资", "salary", "薪资/待遇", "生门", "薪资/利润/收益"),
            ("今天天气如何", "general", "通用（未识别到求职专项）", "日干", "求测人自己"),
        ]
        for q, cat, label, first, first_role in cases:
            res = self._ok(dict(BASE, question=q))
            items = self._yong(res)
            self.assertTrue(items[0].startswith(f"取用类别：{label}（{cat}）。"), msg=f"{q!r} 分类错误：{items[0][:60]}")
            self.assertIn("question 原文不回显、不写入盘面", items[0])
            day_stem = res["board"]["four_pillars"]["day"][0]
            hour_stem = res["board"]["four_pillars"]["hour"][0]
            p = _locate_symbol(res["board"], first, day_stem, hour_stem)
            place = "中五宫（寄坤二宫）" if p["palace"] == 5 else PALACE_LABEL[p["palace"]]
            first_label = (f"日干{day_stem}" if first == "日干" else first)
            self.assertTrue(items[1].startswith(f"{first_label}〔{first_role}〕：落{place}；"), msg=f"{q!r} 首取用神不符：{items[1][:60]}")
            self.assertIn(f"用神：按「{label}」取 ", "\n".join(res["board"]["professional"]["highlights"]))
            self.assertIn(f"首取{first}落{place}", "\n".join(res["board"]["professional"]["highlights"]), msg=f"{q!r} 首取摘要")
            self.assertNotIn(q, json.dumps(res, ensure_ascii=False), msg=f"{q!r} 原文被回显")
        # 通用取用目标顺序：日干、时干、值符
        g = self._ok(dict(BASE, question="今天天气如何"))
        gi = self._yong(g)
        self.assertEqual(len(gi), 5)
        day_stem = g["board"]["four_pillars"]["day"][0]
        hour_stem = g["board"]["four_pillars"]["hour"][0]
        self.assertTrue(gi[1].startswith(f"日干{day_stem}〔求测人自己〕：落"))
        self.assertTrue(gi[2].startswith(f"时干{hour_stem}〔所问之事/进展〕：落"))
        self.assertTrue(gi[3].startswith("值符〔主导方/大环境〕：落"))
        self.assertIn("按通用取用（日干/时干/值符）", gi[0])

    def test_21_yong_shen_jia_day_and_jia_hour_use_hidden_instrument(self):
        # 2024-02-10 08:00：甲辰日、戊辰时；日干甲为旬首，甲辰旬隐壬
        r = self._ok({"year": 2024, "month": 2, "day": 10, "hour": 8, "minute": 0})
        self.assertEqual(r["board"]["four_pillars"]["day"], "甲辰")
        items = self._yong(r)
        day_item = next(it for it in items if it.startswith("日干甲〔求测人自己〕"))
        hidden = XUN_HIDDEN[_xun_shou("甲辰")]
        self.assertEqual(hidden, "壬")
        p = _locate_symbol(r["board"], "日干", "甲", "戊")
        place = PALACE_LABEL[p["palace"]]
        self.assertIn(f"日干甲〔求测人自己〕：落{place}；天盘{p['heaven_stem']}＋地盘{p['earth_stem']}，", day_item)
        self.assertIn("甲为旬首，隐于壬", day_item)
        self.assertIn("（木；甲为旬首，隐于壬）→ 旺（按甲木论）", day_item)  # 月令寅·木旺
        self.assertIn("按甲木论", day_item)
        # 2026-06-21 12:00：丙寅日、甲午时；时干甲为旬首，甲午旬隐辛；月令午·火旺 → 木休
        r2 = self._ok({"year": 2026, "month": 6, "day": 21, "hour": 12, "minute": 0})
        self.assertEqual(r2["board"]["four_pillars"]["hour"], "甲午")
        items2 = self._yong(r2)
        hour_item = next(it for it in items2 if it.startswith("时干甲〔所问之事/进展〕"))
        p2 = _locate_symbol(r2["board"], "时干", "丙", "甲")
        place2 = PALACE_LABEL[p2["palace"]]
        self.assertIn(f"时干甲〔所问之事/进展〕：落{place2}；天盘{p2['heaven_stem']}＋地盘{p2['earth_stem']}，", hour_item)
        self.assertIn("（木；甲为旬首，隐于辛）→ 休（按甲木论）", hour_item)
        self.assertIn("（月令午，夏·火旺）", hour_item)

    # ------------------------------------------------------------------ question 校验与隐私
    def test_22_question_validation_boundaries_and_no_echo(self):
        sentinel = "秘密暗号XYZ"
        res = self._ok(dict(BASE, question=sentinel + "面试公司薪资"))
        raw = json.dumps(res, ensure_ascii=False)
        self.assertNotIn(sentinel, raw)
        self.assertNotIn(sentinel, self._run(dict(BASE, question=sentinel + "面试公司薪资"), use_cache=False)[1])
        self.assertTrue(self._yong(res)[0].startswith("取用类别：薪资/待遇（salary）。"))
        self.assertNotIn("question", res["meta"]["input"])
        self.assertNotIn("question", res["board"])
        self.assertNotIn("question", res["board"]["meta"])
        self.assertNotIn(sentinel, json.dumps(res["meta"], ensure_ascii=False))
        # 首尾空白：trim 后分类；原文不回显
        r_trim = self._ok(dict(BASE, question="   面试   "))
        yi = self._yong(r_trim)
        self.assertIn("（interview）", yi[0])
        self.assertNotIn("   面试   ", json.dumps(r_trim, ensure_ascii=False))
        # 恰好 200 个 Unicode 码点（含 emoji 按码点计）可接受且不回显
        long_ok = "😀" * 200
        r_long = self._ok(dict(BASE, question=long_ok))
        self.assertIn("（general）", self._yong(r_long)[0])
        self.assertNotIn("😀", json.dumps(r_long, ensure_ascii=False))
        self.assertEqual(len(self._ok(dict(BASE, question="薪" * 200))["board"]["professional"]["sections"]), 9)
        self.assertIn("（salary）", self._yong(self._ok(dict(BASE, question="薪" * 200)))[0])
        # 非法类型 / 超长：明确 INVALID_INPUT，不静默丢弃或截断
        for bad in (123, 1.5, True, [], {}):
            err, raw = self._err(dict(BASE, question=bad))
            self.assertEqual(err.get("code"), "INVALID_INPUT", msg=f"question={bad!r}")
            self.assertIn("question", err.get("error", ""))
            self.assertIn("必须是字符串", err.get("error", ""))
        over = "秘" * 201
        err, raw = self._err(dict(BASE, question=over))
        self.assertEqual(err.get("code"), "INVALID_INPUT")
        self.assertIn("question", err.get("error", ""))
        self.assertIn("最多 200 字", err.get("error", ""))
        self.assertIn("收到 201 字", err.get("error", ""))
        self.assertNotIn("秘秘秘", err.get("error", ""))
        self.assertNotIn("秘秘秘", raw)

    # ------------------------------------------------------------------ JS API 纯净性与表/边界自检
    def test_23_js_api_purity_table_completeness_and_mao_table_boundaries(self):
        script = r"""
const { qimen } = require('./oracle_qimen.js');
const { maoShanJu } = require('./qimen_professional.js');
const table = require('./qimen_professional_tables.js');
const input = {year:2026,month:12,day:27,hour:11,minute:30,ju_method:'mao_shan',question:'秘密暗号XYZ面试公司薪资'};
const snap = JSON.stringify(input);
const a = qimen(input);
const b = qimen(input);
const stems = '乙丙丁戊己庚辛壬癸';
const combos = new Set();
for (const h of stems) for (const e of stems) combos.add(h + e);
const tkeys = Object.keys(table);
const cases = [
  ['冬至', 0, true, 1, '上元'],
  ['冬至', 119.99, true, 1, '上元'],
  ['冬至', 120, true, 7, '中元'],
  ['冬至', 239.99, true, 7, '中元'],
  ['冬至', 240, true, 4, '下元'],
  ['立春', 0, true, 8, '上元'],
  ['夏至', 0, false, 9, '上元'],
  ['夏至', 120, false, 3, '中元'],
  ['夏至', 240, false, 6, '下元'],
  ['大雪', 240, false, 1, '下元'],
];
const maoBoundary = cases.map(([term, hours, isYang, ju, yuan]) => {
  const r = maoShanJu(term, hours);
  return r.isYangDun === isYang && r.juNumber === ju && r.yuan === yuan && r.elapsedShichen === Math.floor(hours / 2);
});
console.log(JSON.stringify({
  ok: a.ok === true && b.ok === true,
  inputUnchanged: JSON.stringify(input) === snap,
  inputStillHasQuestion: Object.prototype.hasOwnProperty.call(input, 'question'),
  deterministic: JSON.stringify(a) === JSON.stringify(b),
  noQuestionEcho: !JSON.stringify(a).includes('秘密暗号XYZ'),
  tableKeys: tkeys.length,
  tableAllPairs: tkeys.every(k => k.length === 2 && combos.has(k)) && new Set(tkeys).size === 81,
  tableValuesOk: tkeys.every(k => Array.isArray(table[k]) && table[k].length === 3 && ['吉','凶','中性'].includes(table[k][1]) && typeof table[k][0] === 'string' && table[k][0] && typeof table[k][2] === 'string' && table[k][2]),
  tableKnown: table['乙辛'][0] === '青龙逃走' && table['丁乙'][0] === '人遁' && table['癸癸'][0] === '天网四张',
  maoBoundary: maoBoundary,
}));
"""
        out = self._node(script)
        self.assertIs(out["ok"], True)
        self.assertIs(out["inputUnchanged"], True)
        self.assertIs(out["inputStillHasQuestion"], True)
        self.assertIs(out["deterministic"], True)
        self.assertIs(out["noQuestionEcho"], True)
        self.assertEqual(out["tableKeys"], 81)
        self.assertIs(out["tableAllPairs"], True)
        self.assertIs(out["tableValuesOk"], True)
        self.assertIs(out["tableKnown"], True)
        self.assertEqual(out["maoBoundary"], [True] * 10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
