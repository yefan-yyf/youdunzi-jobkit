#!/usr/bin/env python3
"""八字专业规则层测试：board.professional（扶抑 + 子平格局 + 调候）。

标准库 unittest。只读合成输入向量与本仓库隔离副本；不读写真实 data/ / profile/，
不联网、不启 server。覆盖：
- 旧 board 字段与旧 favorable 口径保持不变，仅新增 professional；
- 至少 3 个八字案例（本文件 5 个）：偏财格、正官格、阳刃格、建禄格、伤官格（皆不透取本气）；
- 月令取格/透干/候选/成败提醒/调候主次用与“与扶抑同向、部分同向、不同向”的关系；
- 调候十干×十二月表 120 格全覆盖与来源/流派口径说明；
- 人类可读文本无阿拉伯数字/年份日期样式（供 AI 提示词白名单使用）；
- 同输入重复调用结果确定。

运行：
    python3 -m unittest tests.test_oracle_bazi_professional -v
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
STEMS = "甲乙丙丁戊己庚辛壬癸"
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"


def skip_without_node(test):
    return unittest.skipUnless(
        NODE is not None and ENGINE.is_file(),
        "本机无可用 Node 或 oracle_bazi_ziwei.js 缺失",
    )(test)


def call_bazi(**overrides):
    """调用 `node oracle_bazi_ziwei.js bazi`，返回解析后的完整响应 dict。"""
    payload = {
        "year": 2000,
        "month": 8,
        "day": 16,
        "hour": 2,
        "minute": 0,
        "calendar": "solar",
        "gender": "female",
    }
    payload.update(overrides)
    proc = subprocess.run(
        [NODE, str(ENGINE), "bazi"],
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


def human_texts(professional):
    """收集专业层人类可读文本（供 AI 白名单/禁数字扫描）。"""
    texts = [professional.get("title", ""), professional.get("school", "")]
    for section in professional.get("sections", []):
        texts.append(section.get("title", ""))
        texts.extend(section.get("items", []))
    texts.extend(professional.get("highlights", []))
    texts.extend(professional.get("notes", []))
    texts.append(professional.get("disclaimer", ""))
    return [t for t in texts if isinstance(t, str)]


@skip_without_node
class BaziProfessionalSchemaTest(unittest.TestCase):
    """案例一：2000-08-16 02:00 女（庚辰/甲申/丙午/己丑）偏财格。"""

    @classmethod
    def setUpClass(cls):
        cls.response = call_bazi()
        cls.board = cls.response["board"]
        cls.prof = cls.board["professional"]

    def test_old_board_fields_unchanged_and_professional_added(self):
        b = self.board
        # 旧字段值沿用旧引擎口径（原 tests.test_oracle_bazi_ziwei_engine 的黄金断言）。
        self.assertEqual(b["ganzhi"], {"year": "庚辰", "month": "甲申", "day": "丙午", "time": "己丑"})
        self.assertEqual(b["pillars"]["day"]["stem"], "丙")
        fav = b["favorable"]
        self.assertEqual(fav["verdict"], "身弱")
        self.assertEqual(fav["elements"], ["木", "火"])
        self.assertEqual(fav["ten_gods"], ["印", "比劫"])
        self.assertEqual(fav["support_count"], 3)
        self.assertEqual(fav["drain_count"], 5)
        self.assertTrue(fav["de_ling"] is False)
        self.assertEqual(fav["month_main_element"], "金")
        self.assertEqual(
            b["five_elements_summary"],
            "扶抑法简化启发式：日主丙（火），月令金（不当令），四柱天干+地支本气同类（木、火）3处、异类5处，综合判身弱，故取印、比劫（对应五行 木、火）为喜用方向。",
        )
        # 旧顶层字段全部保留，只新增 professional。
        for key in (
            "ganzhi", "pillars", "day_master", "day_master_element", "shi_shen_count",
            "five_elements_summary", "favorable", "tai_yuan", "ming_gong", "shen_gong",
            "yun", "lunar", "solar",
        ):
            self.assertIn(key, b)
        self.assertIn("professional", b)
        self.assertEqual(
            set(b["favorable"].keys()),
            {"method", "verdict", "day_master_element", "elements", "ten_gods",
             "support_count", "drain_count", "de_ling", "month_main_element", "reason", "note", "roles"},
        )

    def test_professional_top_schema(self):
        p = self.prof
        self.assertEqual(p["version"], "1.0.0")
        self.assertIn("八字专业规则分析", p["title"])
        self.assertIn("子平格局", p["school"])
        self.assertIn("调候", p["school"])
        self.assertIn("非师承定本", p["school"])
        self.assertEqual(
            [s["id"] for s in p["sections"]],
            ["fuyi", "geju", "geju-chengbai", "tiaohou", "cross", "shensha", "dayun-liunian"],
        )
        for section in p["sections"]:
            self.assertTrue(section["title"])
            self.assertIsInstance(section["items"], list)
            self.assertGreaterEqual(len(section["items"]), 3, section["id"])
            for item in section["items"]:
                self.assertIsInstance(item, str)
                self.assertTrue(item.strip())
        self.assertEqual(len(p["highlights"]), 5)
        self.assertTrue(all(isinstance(h, str) and h for h in p["highlights"]))
        self.assertGreaterEqual(len(p["notes"]), 3)
        self.assertTrue(p["disclaimer"])
        meta = self.response["meta"]
        self.assertEqual(meta["professional"]["version"], "1.0.0")
        for word in ("扶抑", "子平格局", "调候"):
            self.assertIn(word, meta["professional"]["rule"])

    def test_geju_month_hidden_candidates_and_selected(self):
        geju = self.prof["geju"]
        month = geju["month"]
        self.assertEqual(month["branch"], "申")
        self.assertEqual(
            [(h["stem"], h["role"], h["ten_god"], h["transparent"]) for h in month["hidden_stems"]],
            [("庚", "本气", "偏财", True), ("壬", "中气", "七杀", False), ("戊", "余气", "食神", False)],
        )
        # 庚透年干（transparent_pillars 含 year）。
        self.assertEqual(month["hidden_stems"][0]["transparent_pillars"], ["year"])
        cands = geju["candidates"]
        self.assertEqual([c["name"] for c in cands], ["偏财格", "七杀格", "食神格"])
        self.assertEqual([c["hidden_role"] for c in cands], ["本气", "中气", "余气"])
        self.assertEqual([c["is_selected"] for c in cands], [True, False, False])
        self.assertEqual(cands[0]["transparent_pillars"], ["year"])
        self.assertEqual(cands[0]["basis"], "月令本气庚透于年干")
        self.assertFalse(cands[1]["transparent"])
        self.assertIn("未透", cands[1]["basis"])
        self.assertEqual(
            geju["selected"],
            {
                "name": "偏财格",
                "ten_god": "偏财",
                "hidden_stem": "庚",
                "hidden_role": "本气",
                "basis": "月令本气庚透干，取偏财格",
                "special": False,
            },
        )
        # 格局主线类别与扶抑喜用类别的关系字段：偏财属财，扶抑喜用为印/比劫 → 不同类。
        self.assertEqual(geju["fuyi"]["geju_category"], "财")
        self.assertEqual(geju["fuyi"]["verdict"], "身弱")
        self.assertEqual(geju["fuyi"]["elements"], ["木", "火"])
        self.assertFalse(geju["fuyi"]["aligns_with_fuyi"])
        self.assertTrue(geju["fuyi"]["note"])

    def test_chengbai_reminders_and_highlights(self):
        cheng = self.prof["geju"]["cheng_bai"]
        self.assertEqual(
            [c["title"] for c in cheng],
            ["官杀混杂", "财星混杂", "印星混杂", "食伤混杂", "食伤生财", "比劫分财", "财多身弱"],
        )
        self.assertEqual(
            [c["type"] for c in cheng],
            ["提醒", "提醒", "提醒", "提醒", "成", "提醒", "提醒"],
        )
        for c in cheng:
            self.assertTrue(c["detail"])
            self.assertFalse(re.search(r"\d", c["detail"]), c["detail"])
        # 藏干十神计数复核（年/月/时干 + 四支全部藏干）：
        # 庚(偏财,年) 甲(偏印,月) 己(伤官,时)；辰(戊伤官/乙正印/癸正官)、
        # 申(庚偏财/壬七杀/戊伤官)、午(丁劫财/己伤官)、丑(己伤官/癸正官/辛正财)。
        # 正官二、七杀一 → 官杀混杂；正财一、偏财二 → 财星混杂；食神二、伤官三 → 食伤混杂。
        by_title = {c["title"]: c["detail"] for c in cheng}
        self.assertIn("正官二", by_title["官杀混杂"])
        self.assertIn("七杀一", by_title["官杀混杂"])
        self.assertIn("正财一", by_title["财星混杂"])
        self.assertIn("偏财二", by_title["财星混杂"])
        self.assertIn("食神二", by_title["食伤混杂"])
        self.assertIn("伤官三", by_title["食伤混杂"])
        section_items = self.prof["sections"][2]["items"]
        self.assertTrue(any("【成】食伤生财" in item for item in section_items))
        self.assertTrue(any("【提醒】财多身弱" in item for item in section_items))
        joined = "\n".join(self.prof["highlights"])
        self.assertIn("偏财格", joined)
        self.assertIn("身弱", joined)
        self.assertIn("主用俱见", joined)
        self.assertIn("不同向", joined)

    def test_tiaohou_named_use_and_presence(self):
        t = self.prof["tiaohou"]
        self.assertEqual(t["day_stem"], "丙")
        self.assertEqual(t["month_branch"], "申")
        self.assertEqual(t["primary"], ["壬"])
        self.assertEqual(t["secondary"], ["戊"])
        self.assertEqual(t["season"], "秋")
        self.assertEqual(t["climate"], "初秋，金气渐凉")
        self.assertEqual(t["verdict"], "主用俱见（部分藏支）")
        self.assertTrue(t["main_present"])
        self.assertFalse(t["main_visible"])
        self.assertEqual(t["main_total"], 1)
        self.assertTrue(t["secondary_present"])
        # main_total/secondary_total 是表列主用/次用字数（不是盘中出现次数）。
        self.assertEqual(t["secondary_total"], 1)
        presence = {s["stem"]: s for s in t["stem_presence"]}
        self.assertEqual(presence["壬"]["role"], "主用")
        self.assertEqual(presence["壬"]["visible"], 0)
        self.assertEqual(presence["壬"]["hidden"], 1)  # 壬藏申（本气庚、中气壬、余气戊）
        self.assertEqual(presence["壬"]["level"], "藏支")
        self.assertTrue(presence["壬"]["present"])
        self.assertFalse(presence["壬"]["is_day_master"])
        self.assertEqual(presence["戊"]["role"], "次用")
        self.assertEqual(presence["戊"]["hidden"], 2)  # 戊藏申、辰
        self.assertEqual(presence["戊"]["level"], "藏支")
        # stem_presence 只列主用/次用（日主丙不在本格主次用名单内，故不出现）。
        self.assertEqual([s["stem"] for s in t["stem_presence"]], ["壬", "戊"])
        self.assertEqual({s["role"] for s in t["stem_presence"]}, {"主用", "次用"})
        self.assertNotIn("丙", presence)
        self.assertIn("壬", t["assessment"]["primary"])
        self.assertIn("戊", t["assessment"]["secondary"])
        self.assertEqual(t["assessment"]["conclusion"], t["verdict"])
        rel = t["relation_to_fuyi"]
        self.assertEqual(rel["fuyi_verdict"], "身弱")
        self.assertEqual(rel["fuyi_elements"], ["木", "火"])
        self.assertEqual(rel["tiaohou_elements"], ["水"])
        self.assertEqual(rel["overlap"], [])
        self.assertEqual(rel["relation"], "different")
        self.assertIn("不在扶抑喜用", rel["text"])
        self.assertTrue(t["source_note"])
        self.assertTrue(t["table_note"])
        self.assertTrue(t["notes"])
        self.assertTrue(t["disclaimer"])


@skip_without_node
class BaziProfessionalCasesTest(unittest.TestCase):
    """其余 4 个八字案例：正官格 / 阳刃格 / 建禄格 / 伤官格（皆不透取本气）。"""

    def test_zhengguan_case_1988_10_15(self):
        resp = call_bazi(year=1988, month=10, day=15, hour=12, minute=0, gender="male")
        b = resp["board"]
        p = b["professional"]
        self.assertEqual(b["ganzhi"], {"year": "戊辰", "month": "壬戌", "day": "癸卯", "time": "戊午"})
        self.assertEqual(b["favorable"]["verdict"], "身弱")
        self.assertEqual(b["favorable"]["elements"], ["金", "水"])
        geju = p["geju"]
        hidden = geju["month"]["hidden_stems"]
        self.assertEqual(
            [(h["stem"], h["role"], h["ten_god"], h["transparent"]) for h in hidden],
            [("戊", "本气", "正官", True), ("辛", "中气", "偏印", False), ("丁", "余气", "偏财", False)],
        )
        self.assertEqual(hidden[0]["transparent_pillars"], ["year", "time"])
        cands = geju["candidates"]
        self.assertEqual([c["name"] for c in cands], ["正官格", "偏印格", "偏财格"])
        self.assertEqual([c["is_selected"] for c in cands], [True, False, False])
        self.assertEqual(cands[0]["basis"], "月令本气戊透于年、时干")
        self.assertEqual(geju["selected"]["name"], "正官格")
        self.assertEqual(geju["selected"]["ten_god"], "正官")
        self.assertEqual(geju["selected"]["hidden_stem"], "戊")
        self.assertEqual(geju["selected"]["basis"], "月令本气戊透干，取正官格")
        self.assertFalse(geju["selected"]["special"])
        self.assertEqual(geju["fuyi"]["geju_category"], "官杀")
        self.assertFalse(geju["fuyi"]["aligns_with_fuyi"])
        # 成败提醒：官杀混杂（正官二、七杀一）、财生官、印护官、身弱官旺、月令逢冲（辰戌冲）。
        self.assertEqual(
            [(c["type"], c["title"]) for c in geju["cheng_bai"]],
            [("提醒", "官杀混杂"), ("成", "财生官"), ("成", "印护官"), ("提醒", "身弱官旺"), ("提醒", "月令逢冲")],
        )
        for c in geju["cheng_bai"]:
            self.assertFalse(re.search(r"\d", c["detail"]), c["detail"])
        # 调候：癸日戌月主辛、甲，次癸、壬；辛藏戌，甲不见；癸（日主）与壬透干。
        t = p["tiaohou"]
        self.assertEqual(t["primary"], ["辛", "甲"])
        self.assertEqual(t["secondary"], ["癸", "壬"])
        self.assertEqual(t["verdict"], "主用部分得见")
        self.assertEqual(t["season"], "秋")
        self.assertEqual(t["climate"], "季秋，燥土")
        presence = {s["stem"]: s for s in t["stem_presence"]}
        self.assertEqual((presence["辛"]["hidden"], presence["辛"]["present"], presence["辛"]["level"]), (1, True, "藏支"))
        self.assertEqual((presence["甲"]["hidden"], presence["甲"]["present"], presence["甲"]["level"]), (0, False, "不见"))
        self.assertEqual((presence["辛"]["visible"], presence["辛"]["role"]), (0, "主用"))
        self.assertTrue(presence["癸"]["is_day_master"])
        self.assertEqual((presence["癸"]["visible"], presence["癸"]["hidden"], presence["癸"]["role"]), (1, 1, "次用"))
        self.assertEqual((presence["壬"]["visible"], presence["壬"]["level"]), (1, "透干"))
        self.assertTrue(t["main_present"])
        self.assertFalse(t["main_visible"])
        self.assertEqual(t["main_total"], 2)  # 主用表列辛、甲二字
        self.assertTrue(t["secondary_present"])
        self.assertEqual(t["secondary_total"], 2)  # 次用表列癸、壬二字
        rel = t["relation_to_fuyi"]
        self.assertEqual(rel["fuyi_elements"], ["金", "水"])
        self.assertEqual(rel["tiaohou_elements"], ["金", "木"])
        self.assertEqual(rel["overlap"], ["金"])
        self.assertEqual(rel["relation"], "partial")
        self.assertIn("部分重叠", rel["text"])
        joined = "\n".join(p["highlights"])
        self.assertIn("正官格", joined)
        self.assertIn("主用部分得见", joined)
        self.assertIn("部分同向", joined)

    def test_yangren_case_1989_03_15(self):
        resp = call_bazi(year=1989, month=3, day=15, hour=12, minute=0, gender="male")
        b = resp["board"]
        p = b["professional"]
        self.assertEqual(b["ganzhi"], {"year": "己巳", "month": "丁卯", "day": "甲戌", "time": "庚午"})
        self.assertEqual(b["favorable"]["verdict"], "身弱")
        self.assertEqual(b["favorable"]["elements"], ["水", "木"])
        geju = p["geju"]
        self.assertEqual(
            [(h["stem"], h["role"], h["ten_god"]) for h in geju["month"]["hidden_stems"]],
            [("乙", "本气", "劫财")],
        )
        # 月令本气为比劫：甲日卯月 → 阳刃格（非普通十神格，不走透干候选）。
        self.assertEqual(geju["candidates"], [])
        self.assertEqual(
            geju["selected"],
            {
                "name": "阳刃格",
                "ten_god": "劫财",
                "hidden_stem": "乙",
                "hidden_role": "本气",
                "basis": "甲日生于卯月，月令为日主之刃（阳刃），本气劫财，按阳刃格论",
                "special": True,
            },
        )
        self.assertEqual(geju["fuyi"]["geju_category"], "比劫")
        self.assertTrue(geju["fuyi"]["aligns_with_fuyi"])
        self.assertEqual(
            [(c["type"], c["title"]) for c in geju["cheng_bai"]],
            [("提醒", "官杀混杂"), ("提醒", "财星混杂"), ("提醒", "食伤混杂"),
             ("成", "官杀制刃"), ("成", "财星为用"), ("成", "食伤泄秀")],
        )
        t = p["tiaohou"]
        self.assertEqual((t["primary"], t["secondary"]), (["庚"], ["丙", "丁"]))
        self.assertEqual(t["verdict"], "主用俱透")  # 庚透时干
        self.assertEqual(t["season"], "春")
        self.assertEqual(t["climate"], "仲春，气温渐升")
        presence = {s["stem"]: s for s in t["stem_presence"]}
        self.assertEqual((presence["庚"]["visible"], presence["庚"]["hidden"], presence["庚"]["role"]), (1, 1, "主用"))
        self.assertEqual(presence["庚"]["level"], "透干")
        self.assertEqual((presence["丙"]["visible"], presence["丙"]["hidden"], presence["丙"]["level"]), (0, 1, "藏支"))
        self.assertEqual((presence["丁"]["visible"], presence["丁"]["hidden"], presence["丁"]["level"]), (1, 2, "透干"))
        self.assertTrue(t["main_present"])
        self.assertTrue(t["main_visible"])
        self.assertEqual(t["main_total"], 1)  # 主用表列庚一字（透时干）
        self.assertTrue(t["secondary_present"])
        self.assertEqual(t["secondary_total"], 2)  # 次用表列丙、丁二字
        self.assertEqual(t["verdict"], "主用俱透")
        rel = t["relation_to_fuyi"]
        self.assertEqual(rel["fuyi_elements"], ["水", "木"])
        self.assertEqual(rel["tiaohou_elements"], ["金"])
        self.assertEqual(rel["overlap"], [])
        self.assertEqual(rel["relation"], "different")
        joined = "\n".join(p["highlights"])
        self.assertIn("阳刃格", joined)
        self.assertIn("主用俱透", joined)
        self.assertIn("不同向", joined)

    def test_jianlu_case_1993_03_15_and_primary_absent(self):
        resp = call_bazi(year=1993, month=3, day=15, hour=12, minute=0, gender="male")
        b = resp["board"]
        p = b["professional"]
        self.assertEqual(b["ganzhi"], {"year": "癸酉", "month": "乙卯", "day": "乙未", "time": "壬午"})
        self.assertEqual(b["favorable"]["verdict"], "身强")
        self.assertEqual(b["favorable"]["elements"], ["金", "土", "火"])
        geju = p["geju"]
        self.assertEqual(
            [(h["stem"], h["role"], h["ten_god"]) for h in geju["month"]["hidden_stems"]],
            [("乙", "本气", "比肩")],
        )
        self.assertEqual(geju["candidates"], [])
        self.assertEqual(geju["selected"]["name"], "建禄格")
        self.assertEqual(geju["selected"]["hidden_stem"], "乙")
        self.assertEqual(geju["selected"]["ten_god"], "比肩")
        self.assertTrue(geju["selected"]["special"])
        self.assertIn("建禄", geju["selected"]["basis"])
        self.assertEqual(geju["fuyi"]["geju_category"], "比劫")
        self.assertFalse(geju["fuyi"]["aligns_with_fuyi"])
        self.assertEqual(
            [(c["type"], c["title"]) for c in geju["cheng_bai"]],
            [("提醒", "印星混杂"), ("成", "官杀为用"), ("成", "财星为用"),
             ("成", "食伤泄秀"), ("提醒", "比劫重叠"), ("提醒", "月令逢冲")],
        )
        # 调候：乙日卯月主丙、次癸；丙火不见（午藏丁己，不含丙），癸透年干 → 主用不见、次用得见。
        t = p["tiaohou"]
        self.assertEqual((t["primary"], t["secondary"]), (["丙"], ["癸"]))
        self.assertEqual(t["verdict"], "主用不见")
        presence = {s["stem"]: s for s in t["stem_presence"]}
        self.assertEqual((presence["丙"]["visible"], presence["丙"]["hidden"], presence["丙"]["present"], presence["丙"]["level"]), (0, 0, False, "不见"))
        self.assertEqual((presence["癸"]["visible"], presence["癸"]["hidden"], presence["癸"]["role"], presence["癸"]["level"]), (1, 0, "次用", "透干"))
        self.assertFalse(t["main_present"])
        self.assertFalse(t["main_visible"])
        self.assertEqual(t["main_total"], 1)  # 主用表列丙一字（不见）
        self.assertTrue(t["secondary_present"])
        self.assertEqual(t["secondary_total"], 1)  # 次用表列癸一字（透年干）
        rel = t["relation_to_fuyi"]
        self.assertEqual(rel["fuyi_elements"], ["金", "土", "火"])
        self.assertEqual(rel["tiaohou_elements"], ["火"])
        self.assertEqual(rel["overlap"], ["火"])
        self.assertEqual(rel["relation"], "same")
        self.assertIn("方向一致", rel["text"])
        joined = "\n".join(p["highlights"])
        self.assertIn("建禄格", joined)
        self.assertIn("主用不见", joined)
        self.assertIn("同向", joined)

    def test_shangguan_case_no_transparent_takes_main_qi(self):
        resp = call_bazi(year=1989, month=5, day=15, hour=12, minute=0, gender="male")
        b = resp["board"]
        p = b["professional"]
        self.assertEqual(b["ganzhi"], {"year": "己巳", "month": "己巳", "day": "乙亥", "time": "壬午"})
        self.assertEqual(b["favorable"]["verdict"], "身弱")
        geju = p["geju"]
        self.assertEqual(
            [(h["stem"], h["role"], h["ten_god"], h["transparent"]) for h in geju["month"]["hidden_stems"]],
            [("丙", "本气", "伤官", False), ("庚", "中气", "正官", False), ("戊", "余气", "正财", False)],
        )
        cands = geju["candidates"]
        self.assertEqual([c["name"] for c in cands], ["伤官格", "正官格", "正财格"])
        self.assertEqual([c["is_selected"] for c in cands], [True, False, False])
        self.assertEqual([c["transparent"] for c in cands], [False, False, False])
        self.assertEqual([c["transparent_pillars"] for c in cands], [[], [], []])
        # 乙日巳月：本气丙（伤官）、中气庚（正官）、余气戊（正财）皆不透 → 取本气。
        self.assertEqual(geju["selected"]["name"], "伤官格")
        self.assertEqual(geju["selected"]["ten_god"], "伤官")
        self.assertEqual(geju["selected"]["hidden_stem"], "丙")
        self.assertEqual(geju["selected"]["hidden_role"], "本气")
        self.assertEqual(geju["selected"]["basis"], "月令本气丙未透，按本气取伤官格")
        self.assertFalse(geju["selected"]["special"])
        self.assertEqual(geju["fuyi"]["geju_category"], "食伤")
        self.assertFalse(geju["fuyi"]["aligns_with_fuyi"])
        self.assertEqual(
            [(c["type"], c["title"]) for c in geju["cheng_bai"]],
            [("提醒", "财星混杂"), ("提醒", "食伤混杂"), ("成", "伤官佩印"),
             ("成", "伤官生财"), ("败", "伤官见官"), ("提醒", "月令逢冲")],
        )
        by_title = {c["title"]: c["detail"] for c in geju["cheng_bai"]}
        self.assertIn("印星", by_title["伤官佩印"])
        self.assertIn("伤官佩印", by_title["伤官佩印"])
        self.assertIn("正官", by_title["伤官见官"])
        self.assertIn("伤官见官", by_title["伤官见官"])
        # 调候：乙日巳月主癸；癸水不见 → 主用不见；次用为空 → 次用不见。
        t = p["tiaohou"]
        self.assertEqual((t["primary"], t["secondary"]), (["癸"], []))
        self.assertEqual(t["verdict"], "主用不见")
        self.assertEqual([s["stem"] for s in t["stem_presence"]], ["癸"])
        presence = {s["stem"]: s for s in t["stem_presence"]}
        self.assertEqual((presence["癸"]["hidden"], presence["癸"]["visible"], presence["癸"]["present"]), (0, 0, False))
        self.assertFalse(t["main_present"])
        self.assertEqual(t["main_total"], 1)  # 主用表列癸一字（不见）
        self.assertFalse(t["secondary_present"])
        self.assertEqual(t["secondary_total"], 0)
        self.assertEqual(t["assessment"]["secondary"], "无")
        rel = t["relation_to_fuyi"]
        self.assertEqual(rel["fuyi_elements"], ["水", "木"])
        self.assertEqual(rel["tiaohou_elements"], ["水"])
        self.assertEqual(rel["overlap"], ["水"])
        self.assertEqual(rel["relation"], "same")
        joined = "\n".join(p["highlights"])
        self.assertIn("伤官格", joined)
        self.assertIn("主用不见", joined)
        self.assertIn("伤官见官", joined)


@skip_without_node
class BaziProfessionalTableAndSafetyTest(unittest.TestCase):
    def _helper_payload(self):
        if not HELPER.is_file():
            self.skipTest("bazi_ziwei_professional.js 缺失")
        script = (
            "const m = require(process.argv[1]);"
            "const out = {table: m.TIAOHOU_TABLE, source_note: m.TIAOHOU_SOURCE_NOTE};"
            "console.log(JSON.stringify(out));"
        )
        proc = subprocess.run(
            [NODE, "-e", script, str(HELPER)],
            capture_output=True,
            text=True,
            cwd=str(ROOT),
            timeout=30,
        )
        if proc.returncode != 0:
            self.fail(f"helper load failed: {proc.stderr[-600:]}")
        return json.loads(proc.stdout)

    def test_tiaohou_table_full_120_cells_and_source_scope(self):
        data = self._helper_payload()
        table = data["table"]
        self.assertEqual(set(table.keys()), set(STEMS), "调候表须覆盖十干")
        seen = set()
        for stem, cells in table.items():
            self.assertEqual(set(cells.keys()), set(BRANCHES), f"{stem} 干须覆盖十二月")
            for branch, cell in cells.items():
                seen.add((stem, branch))
                self.assertTrue(cell["primary"], f"{stem}{branch} 主用为空")
                self.assertIsInstance(cell["primary"], list)
                self.assertIsInstance(cell["secondary"], list)
                self.assertTrue(set(cell["primary"]) <= set(STEMS))
                self.assertTrue(set(cell["secondary"]) <= set(STEMS))
                self.assertEqual(len(cell["primary"]), len(set(cell["primary"])))
                self.assertEqual(len(cell["secondary"]), len(set(cell["secondary"])))
                # 主用与次用不重复（避免同一字既主又次）。
                self.assertFalse(set(cell["primary"]) & set(cell["secondary"]), f"{stem}{branch}")
                self.assertTrue(cell["note"].strip(), f"{stem}{branch} 缺说明")
        self.assertEqual(len(seen), 120)
        # 抽样核对表内实际录入值（与 helper 当前公开口径一致）。
        self.assertEqual(table["甲"]["寅"]["primary"], ["丙"])
        self.assertEqual(table["甲"]["寅"]["secondary"], ["癸"])
        self.assertEqual(table["甲"]["卯"]["primary"], ["庚"])
        self.assertEqual(table["甲"]["卯"]["secondary"], ["丙", "丁"])
        self.assertEqual(table["甲"]["申"]["primary"], ["庚"])
        self.assertEqual(table["甲"]["申"]["secondary"], ["丁", "壬"])
        self.assertEqual(table["丙"]["申"]["primary"], ["壬"])
        self.assertEqual(table["丙"]["申"]["secondary"], ["戊"])
        self.assertEqual(table["癸"]["戌"]["primary"], ["辛", "甲"])
        self.assertEqual(table["癸"]["戌"]["secondary"], ["癸", "壬"])
        self.assertEqual(table["乙"]["卯"]["secondary"], ["癸"])
        # 来源/口径：明确《穷通宝鉴》公开提要口径 + 流派差异 + 不称定本。
        note = data["source_note"]
        self.assertIn("穷通宝鉴", note)
        self.assertIn("流派", note)
        self.assertTrue("不称" in note or "非" in note)

    def test_tiaohou_source_notes_are_honest_about_schools(self):
        resp = call_bazi()
        t = resp["board"]["professional"]["tiaohou"]
        self.assertIn("穷通宝鉴", t["source_note"])
        self.assertIn("流派", t["source_note"])
        # 不伪造“师承定本/秘传”之类权威出处。
        joined = "\n".join(human_texts(resp["board"]["professional"]))
        for fake in ("秘传", "祖传", "权威定本", "古法嫡传"):
            self.assertNotIn(fake, joined)
        # 只以否定形式出现“师承定本”（非师承定本），不自我标榜师承。
        self.assertNotIn("是师承定本", joined)
        self.assertIn("仅用于", resp["board"]["professional"]["disclaimer"])
        self.assertIn("非师承定本", resp["board"]["professional"]["school"])

    def test_human_readable_text_has_no_arabic_digits_or_year_patterns(self):
        cases = [
            dict(year=2000, month=8, day=16, hour=2, minute=0, gender="female"),
            dict(year=1988, month=10, day=15, hour=12, minute=0, gender="male"),
            dict(year=1989, month=5, day=15, hour=12, minute=0, gender="male"),
            dict(year=1993, month=3, day=15, hour=12, minute=0, gender="male"),
        ]
        for payload in cases:
            with self.subTest(**payload):
                p = call_bazi(**payload)["board"]["professional"]
                texts = human_texts(p)
                self.assertTrue(texts)
                for text in texts:
                    self.assertIsNone(re.search(r"\d", text), f"出现阿拉伯数字：{text}")
                    self.assertNotIn("2026", text)
                    self.assertNotIn("1995", text)
                # 顶层可被 AI 白名单直接读取的文本字段均不带年份/日期样式。
                payload_text = json.dumps(
                    {
                        "title": p["title"],
                        "school": p["school"],
                        "sections": p["sections"],
                        "highlights": p["highlights"],
                        "notes": p["notes"],
                        "disclaimer": p["disclaimer"],
                    },
                    ensure_ascii=False,
                )
                self.assertIsNone(re.search(r"(?:19|20)\d{2}", payload_text))
                self.assertIsNone(re.search(r"\d+\s*[年月日]", payload_text))

    def test_deterministic_same_input_same_professional(self):
        first = call_bazi(year=1989, month=3, day=15, hour=12, minute=0, gender="male")
        second = call_bazi(year=1989, month=3, day=15, hour=12, minute=0, gender="male")
        self.assertEqual(first["board"]["professional"], second["board"]["professional"])
        self.assertEqual(first["board"]["favorable"], second["board"]["favorable"])
        # 独立输入只改变性别，不应改变八字原局专业分析（大运/流年另算；新增 dayun-liunian 依性别顺逆起运）。
        female = call_bazi(year=1989, month=3, day=15, hour=12, minute=0, gender="female")
        def natal_only(prof):
            return {k: v for k, v in prof.items() if k != "dayun_liunian"} | {
                "sections": [s for s in prof["sections"] if s["id"] != "dayun-liunian"]
            }
        self.assertEqual(natal_only(first["board"]["professional"]), natal_only(female["board"]["professional"]))
        self.assertEqual(first["board"]["ganzhi"], female["board"]["ganzhi"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
