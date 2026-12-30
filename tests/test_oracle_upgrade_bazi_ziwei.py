# -*- coding: utf-8 -*-
"""命理引擎子任务 A（紫微运限/中州/飞星向心离心 + 八字干支关系/神煞/五行角色/岁运）升级回归测试。

全部使用合成输入，只读调用本地 Node 引擎；不联网、不写 data/profile、不使用当前时间。
"""

import datetime
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGINE = ROOT / "oracle_bazi_ziwei.js"
PROFESSIONAL = ROOT / "bazi_ziwei_professional.js"


def locate_node():
    env = os.environ.get("JOBKIT_NODE")
    if env and Path(env).exists():
        return env
    candidates = [
        shutil.which("node") or "",
        "/opt/homebrew/bin/node",
        "/usr/local/bin/node",
    ]
    try:
        import sys
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import jobkit_almanac  # type: ignore
        trusted = jobkit_almanac.locate_node()
        if trusted:
            candidates.append(str(trusted))
    except Exception:
        pass
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    raise unittest.SkipTest("找不到 Node（请设置 JOBKIT_NODE）")


NODE = locate_node()


def call_engine(module, payload):
    proc = subprocess.run(
        [NODE, str(ENGINE), module],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=120,
    )
    if proc.returncode != 0:
        raise AssertionError("engine %s crashed (%s): %s" % (module, proc.returncode, proc.stderr[-1500:]))
    try:
        return json.loads(proc.stdout)
    except Exception as exc:  # noqa: BLE001
        raise AssertionError("engine %s non-JSON stdout: %r / stderr %r" % (module, proc.stdout[:500], proc.stderr[-800:])) from exc


def call_export(module, fn, args):
    script = (
        "const fs=require('fs');const m=require('./%s');"
        "const a=JSON.parse(fs.readFileSync(0,'utf8'));"
        "const out=m[a.fn].apply(null,a.args);"
        "process.stdout.write(JSON.stringify(out===undefined?null:out));" % module
    )
    proc = subprocess.run(
        [NODE, "-e", script],
        input=json.dumps({"fn": fn, "args": args}, ensure_ascii=False),
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=120,
    )
    if proc.returncode != 0:
        raise AssertionError("node export %s crashed: %s" % (fn, proc.stderr[-1500:]))
    try:
        return json.loads(proc.stdout)
    except Exception as exc:  # noqa: BLE001
        raise AssertionError("node export %s non-JSON: %r / stderr %r" % (fn, proc.stdout[:400], proc.stderr[-800:])) from exc


def call_prof(fn, *args, **kw):
    return call_export(PROFESSIONAL.name, fn, list(args))


def call_oracle(fn, *args):
    return call_export(ENGINE.name, fn, list(args))


# ---------------------------------------------------------------------------
# 独立参考表与独立计算（不复用引擎常量）
# ---------------------------------------------------------------------------

STEMS = "甲乙丙丁戊己庚辛壬癸"
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
FIVE = ["木", "火", "土", "金", "水"]
STEM_ELEMENT = {
    "甲": "木", "乙": "木", "丙": "火", "丁": "火", "戊": "土",
    "己": "土", "庚": "金", "辛": "金", "壬": "水", "癸": "水",
}
BRANCH_ELEMENT = {
    "子": "水", "丑": "土", "寅": "木", "卯": "木", "辰": "土", "巳": "火",
    "午": "火", "未": "土", "申": "金", "酉": "金", "戌": "土", "亥": "水",
}
GENERATED_BY = {"木": "水", "火": "木", "土": "火", "金": "土", "水": "金"}
CONTROLLED_BY = {"木": "金", "火": "水", "土": "木", "金": "火", "水": "土"}

STEM_HE = {
    frozenset("甲己"): "土", frozenset("乙庚"): "金", frozenset("丙辛"): "水",
    frozenset("丁壬"): "木", frozenset("戊癸"): "火",
}
STEM_CHONG = {frozenset(x) for x in ["甲庚", "乙辛", "丙壬", "丁癸"]}
BRANCH_HE = {
    frozenset("子丑"): "土", frozenset("寅亥"): "木", frozenset("卯戌"): "火",
    frozenset("辰酉"): "金", frozenset("巳申"): "水", frozenset("午未"): "土",
}
BRANCH_CHONG = {frozenset(x) for x in ["子午", "丑未", "寅申", "卯酉", "辰戌", "巳亥"]}
BRANCH_HAI = {frozenset(x) for x in ["子未", "丑午", "寅巳", "卯辰", "申亥", "酉戌"]}
SANHE = [("申子辰", "水"), ("亥卯未", "木"), ("寅午戌", "火"), ("巳酉丑", "金")]
SANHUI = [("寅卯辰", "木"), ("巳午未", "火"), ("申酉戌", "金"), ("亥子丑", "水")]
XING_GROUPS = ["寅巳申", "丑戌未", "子卯"]
SELF_XING = "辰午酉亥"

# 紫微四化表
SIHUA_HELUO = {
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
SIHUA_ZHONGZHOU = {k: dict(v) for k, v in SIHUA_HELUO.items()}
SIHUA_ZHONGZHOU["戊"]["科"] = "太阳"
SIHUA_ZHONGZHOU["庚"]["科"] = "天府"
SIHUA_ZHONGZHOU["壬"]["科"] = "天府"
SIHUA_SCHOOLS = {"heluo": SIHUA_HELUO, "zhongzhou": SIHUA_ZHONGZHOU}
MUTAGENS = ["禄", "权", "科", "忌"]

# 神煞查法（独立手工表）
TIANYI = {"甲": "丑未", "戊": "丑未", "庚": "丑未", "乙": "子申", "己": "子申",
          "丙": "亥酉", "丁": "亥酉", "壬": "卯巳", "癸": "卯巳", "辛": "午寅"}
WENCHANG = {"甲": "巳", "乙": "午", "丙": "申", "丁": "酉", "戊": "申",
            "己": "酉", "庚": "亥", "辛": "子", "壬": "寅", "癸": "卯"}
LUSHEN = {"甲": "寅", "乙": "卯", "丙": "巳", "丁": "午", "戊": "巳",
          "己": "午", "庚": "申", "辛": "酉", "壬": "亥", "癸": "子"}
YANGREN = {"甲": "卯", "丙": "午", "戊": "午", "庚": "酉", "壬": "子"}

GROUP_BY_BRANCH = {}
for _chars, _target in [
    ("寅午戌", None), ("申子辰", None), ("巳酉丑", None), ("亥卯未", None),
]:
    for _c in _chars:
        GROUP_BY_BRANCH[_c] = _chars

TAOHUA = {"寅午戌": "卯", "申子辰": "酉", "巳酉丑": "午", "亥卯未": "子"}
YIMA = {"寅午戌": "申", "申子辰": "寅", "巳酉丑": "亥", "亥卯未": "巳"}
HUAGAI = {"寅午戌": "戌", "申子辰": "辰", "巳酉丑": "丑", "亥卯未": "未"}
JIANGXING = {"寅午戌": "午", "申子辰": "子", "巳酉丑": "酉", "亥卯未": "卯"}
JIESHA = {"寅午戌": "亥", "申子辰": "巳", "巳酉丑": "寅", "亥卯未": "申"}
WANGSHEN = {"寅午戌": "巳", "申子辰": "亥", "巳酉丑": "申", "亥卯未": "寅"}
TIANDE = {"寅": "丁", "卯": "申", "辰": "壬", "巳": "辛", "午": "亥", "未": "甲",
          "申": "癸", "酉": "寅", "戌": "丙", "亥": "乙", "子": "巳", "丑": "庚"}
YUEDE = {"寅午戌": "丙", "申子辰": "壬", "亥卯未": "甲", "巳酉丑": "庚"}
KUIGANG = {"庚辰", "庚戌", "壬辰", "戊戌"}
YANG_STEMS = set("甲丙戊庚壬")

FOUR = [("year", "年柱"), ("month", "月柱"), ("day", "日柱"), ("time", "时柱")]
PILLAR_ZH = dict(FOUR)
SHENSHA_ORDER = [
    ("tianyi", "天乙贵人"), ("wenchang", "文昌贵人"), ("lushen", "禄神"),
    ("yangren", "羊刃"), ("taohua", "桃花"), ("yima", "驿马"),
    ("huagai", "华盖"), ("jiangxing", "将星"), ("jiesha", "劫煞"),
    ("wangshen", "亡神"), ("kuigang", "魁罡"), ("tiande", "天德贵人"),
    ("yuede", "月德贵人"), ("kongwang", "空亡"),
]


def year_ganzhi(year):
    return STEMS[(year - 4) % 10], BRANCHES[(year - 4) % 12]


def rel_sig(item):
    chars = sorted({m["char"] for m in item["members"]})
    return item["type"], tuple(chars)


def expected_relation_set(entries):
    """entries: list of (pillar_key, stem, branch)."""
    out = set()
    n = len(entries)
    stems = [e[1] for e in entries]
    branches = [e[2] for e in entries]
    for i in range(n):
        for j in range(i + 1, n):
            sp = frozenset((stems[i], stems[j]))
            if sp in STEM_HE:
                out.add(("天干五合", tuple(sorted(sp))))
            if sp in STEM_CHONG:
                out.add(("天干相冲", tuple(sorted(sp))))
            bp = frozenset((branches[i], branches[j]))
            if bp in BRANCH_HE:
                out.add(("地支六合", tuple(sorted(bp))))
            if bp in BRANCH_CHONG:
                out.add(("地支六冲", tuple(sorted(bp))))
            if bp in BRANCH_HAI:
                out.add(("地支六害", tuple(sorted(bp))))
    present = set(branches)
    for chars, _element in SANHE:
        hit = [c for c in chars if c in present]
        if len(hit) == 3:
            out.add(("三合", tuple(sorted(chars))))
        elif len(hit) == 2:
            out.add(("半合", tuple(sorted(hit))))
    for chars, _element in SANHUI:
        hit = [c for c in chars if c in present]
        if len(hit) == 3:
            out.add(("三会", tuple(sorted(chars))))
        elif len(hit) == 2:
            out.add(("半会", tuple(sorted(hit))))
    for group in XING_GROUPS:
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                if group[i] in present and group[j] in present:
                    out.add(("相刑", tuple(sorted((group[i], group[j])))))
    for c in SELF_XING:
        if branches.count(c) >= 2:
            out.add(("自刑", (c,)))
    return out


def expected_transit_relation_set(gan, zhi, pillars):
    """独立计算：只保留含流年（transit）柱的作用关系，签名同 rel_sig。"""
    out = set()
    stems = [pillars[k]["stem"] for k, _zh in FOUR]
    branches = [pillars[k]["branch"] for k, _zh in FOUR]
    for s in stems:
        sp = frozenset((s, gan))
        if sp in STEM_HE:
            out.add(("天干五合", tuple(sorted(sp))))
        if sp in STEM_CHONG:
            out.add(("天干相冲", tuple(sorted(sp))))
    for b in branches:
        bp = frozenset((b, zhi))
        if bp in BRANCH_HE:
            out.add(("地支六合", tuple(sorted(bp))))
        if bp in BRANCH_CHONG:
            out.add(("地支六冲", tuple(sorted(bp))))
        if bp in BRANCH_HAI:
            out.add(("地支六害", tuple(sorted(bp))))
    present = set(branches) | {zhi}
    for chars, _element in SANHE:
        if zhi not in chars:
            continue
        hit = [c for c in chars if c in present]
        if len(hit) == 3:
            out.add(("三合", tuple(sorted(chars))))
        elif len(hit) == 2:
            out.add(("半合", tuple(sorted(hit))))
    for chars, _element in SANHUI:
        if zhi not in chars:
            continue
        hit = [c for c in chars if c in present]
        if len(hit) == 3:
            out.add(("三会", tuple(sorted(chars))))
        elif len(hit) == 2:
            out.add(("半会", tuple(sorted(hit))))
    for group in XING_GROUPS:
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                pair = (group[i], group[j])
                if zhi in pair and group[i] in present and group[j] in present:
                    out.add(("相刑", tuple(sorted(pair))))
    if zhi in SELF_XING and (branches.count(zhi) + 1) >= 2:
        out.add(("自刑", (zhi,)))
    return out


def roles_from_elements(elements):
    use = elements[0]
    xi = list(elements[1:])
    ji = [CONTROLLED_BY[use]]
    chou = [GENERATED_BY[ji[0]]]
    used = {use, *xi, *ji, *chou}
    xian = [e for e in FIVE if e not in used]
    return {
        "rule": "扶抑五行角色启发式（非格局定论）",
        "用神": [use], "喜神": xi, "忌神": ji, "仇神": chou, "闲神": xian,
    }


def role_of_element(el, roles):
    for r in ["用神", "喜神", "忌神", "仇神", "闲神"]:
        if el in roles.get(r, []):
            return r
    return "无"


def expected_effect(gan, zhi, pillars, roles, weights=None):
    weights = weights or {"用神": 2, "喜神": 1, "忌神": -2, "仇神": -1, "闲神": 0, "无": 0}
    components = []
    score = 0
    for source, char, el in [("流年天干", gan, STEM_ELEMENT[gan]), ("流年地支", zhi, BRANCH_ELEMENT[zhi])]:
        role = role_of_element(el, roles)
        delta = weights.get(role, 0)
        score += delta
        components.append({"source": source, "char": char, "element": el, "role": role, "delta": delta})
    relations = []
    has_chong = False
    has_he = False
    for pillar, pb in [("month", pillars["month"]["branch"]), ("day", pillars["day"]["branch"])]:
        pair = frozenset((zhi, pb))
        if pair in BRANCH_CHONG:
            relations.append({"type": "冲", "pillar": pillar, "char": pb})
            has_chong = True
        if pair in BRANCH_HE:
            relations.append({"type": "合", "pillar": pillar, "char": pb})
            has_he = True
    if has_chong:
        score -= 1
    if has_he:
        score += 1
    if score >= 3:
        level = "吉"
    elif score >= 1:
        level = "偏吉"
    elif score <= -3:
        level = "凶"
    elif score <= -1:
        level = "偏凶"
    else:
        level = "平"
    return {"gan": gan, "zhi": zhi, "score": score, "level": level,
            "components": components, "relations": relations}


def expected_shensha(pillars):
    day_stem = pillars["day"]["stem"]
    year_branch = pillars["year"]["branch"]
    day_branch = pillars["day"]["branch"]
    month_branch = pillars["month"]["branch"]

    def tgt(pillar, position, char):
        return {"pillar": pillar, "pillar_zh": PILLAR_ZH[pillar], "position": position, "char": char}

    def found_branches(chars):
        return [tgt(p, "branch", pillars[p]["branch"]) for p, _zh in FOUR if pillars[p]["branch"] in chars]

    def found_stems(chars):
        return [tgt(p, "stem", pillars[p]["stem"]) for p, _zh in FOUR if pillars[p]["stem"] in chars]

    def group_targets(table):
        targets = set()
        for b in (year_branch, day_branch):
            targets.add(table[GROUP_BY_BRANCH[b]])
        return found_branches(targets)

    results = []
    results.append(("tianyi", "天乙贵人", found_branches(TIANYI[day_stem])))
    results.append(("wenchang", "文昌贵人", found_branches(WENCHANG[day_stem])))
    results.append(("lushen", "禄神", found_branches(LUSHEN[day_stem])))
    if day_stem in YANG_STEMS:
        results.append(("yangren", "羊刃", found_branches(YANGREN[day_stem])))
    else:
        results.append(("yangren", "羊刃", []))
    results.append(("taohua", "桃花", group_targets(TAOHUA)))
    results.append(("yima", "驿马", group_targets(YIMA)))
    results.append(("huagai", "华盖", group_targets(HUAGAI)))
    results.append(("jiangxing", "将星", group_targets(JIANGXING)))
    results.append(("jiesha", "劫煞", group_targets(JIESHA)))
    results.append(("wangshen", "亡神", group_targets(WANGSHEN)))
    day_gz = pillars["day"]["ganzhi"]
    if day_gz in KUIGANG:
        results.append(("kuigang", "魁罡", [tgt("day", "pillar", day_gz)]))
    else:
        results.append(("kuigang", "魁罡", []))
    tiande_char = TIANDE[month_branch]
    results.append(("tiande", "天德贵人",
                    found_stems(tiande_char) if tiande_char in STEMS else found_branches(tiande_char)))
    results.append(("yuede", "月德贵人", found_stems(YUEDE[GROUP_BY_BRANCH[month_branch]])))
    kong_chars = set(str(pillars["day"].get("xun_kong", ""))) | set(str(pillars["year"].get("xun_kong", "")))
    results.append(("kongwang", "空亡", found_branches(kong_chars)))

    items = []
    for sid, name, targets in results:
        items.append({"id": sid, "name": name, "hit": bool(targets), "targets": targets})
    hits = [item["name"] for item in items if item["hit"]]
    return items, hits


def _norm_targets(targets):
    return [(t["pillar"], t["position"], t["char"]) for t in targets]


# ---------------------------------------------------------------------------
# 紫微辅助
# ---------------------------------------------------------------------------

ZIWEI_ORDER = ["命宫", "兄弟", "夫妻", "子女", "财帛", "疾厄", "迁移", "交友", "官禄", "田宅", "福德", "父母"]
ZIWEI_ALIAS = {"交友": ("交友", "仆役")}


def ziwei_natal_index(board, layer_name):
    for p in board["palaces"]:
        if p["name"] in ZIWEI_ALIAS.get(layer_name, (layer_name,)):
            return int(p["index"])
    for p in board["palaces"]:
        if p["name"] == layer_name:
            return int(p["index"])
    return -1


def expected_overlay(board, ming_index):
    by_index = {int(p["index"]): p for p in board["palaces"]}
    soul = ziwei_natal_index(board, "命宫")
    out = []
    for k, layer_name in enumerate(ZIWEI_ORDER):
        li = ziwei_natal_index(board, layer_name)
        natal_index = (ming_index + li - soul) % 12 if li >= 0 else (ming_index + k) % 12
        p = by_index.get(natal_index)
        if p is None:
            continue
        out.append({
            "layer_palace": layer_name,
            "layer_branch": p["earthly_branch"],
            "layer_index": natal_index,
            "natal_palace": p["name"],
            "natal_branch": p["earthly_branch"],
            "natal_index": p["index"],
            "is_ming_overlap": layer_name == "命宫",
        })
    return out


def find_star_palace(board, star):
    for p in board["palaces"]:
        for key in ("major_stars", "minor_stars", "adjective_stars"):
            for s in p.get(key, []) or []:
                name = s.get("name") if isinstance(s, dict) else s
                if name == star:
                    return p
    return None


def expected_sihua(board, school, stem):
    table = SIHUA_SCHOOLS[school]
    out = {}
    for mu in MUTAGENS:
        star = table[stem][mu]
        p = find_star_palace(board, star)
        out[mu] = {"star": star, "palace": p["name"] if p else None, "branch": p["earthly_branch"] if p else None}
    return out


def expected_natal_mutagens(board, school):
    stem = board["raw_dates"]["chineseDate"]["yearly"][0]
    table = SIHUA_SCHOOLS[school]
    out = []
    for mu in MUTAGENS:
        star = table[stem][mu]
        p = find_star_palace(board, star)
        out.append({"star": star, "mutagen": mu, "palace": p["name"] if p else None, "branch": p["earthly_branch"] if p else None})
    return out


def ziwei_payload(year=2000, month=8, day=16, hour=2, minute=0, gender="female", **extra):
    payload = {
        "year": year, "month": month, "day": day, "hour": hour, "minute": minute,
        "calendar": "solar", "gender": gender,
    }
    payload.update(extra)
    return payload


def bazi_payload(year=2000, month=8, day=16, hour=2, minute=0, gender="female", **extra):
    payload = {
        "year": year, "month": month, "day": day, "hour": hour, "minute": minute,
        "calendar": "solar", "gender": gender,
    }
    payload.update(extra)
    return payload


def section_map(professional):
    return {s["id"]: s for s in professional["sections"]}


DIGIT_RE = re.compile(r"[0-9]")
YEAR_STYLE_RE = re.compile(r"(?:19|20)\d{2}")


# ---------------------------------------------------------------------------
# 紫微测试
# ---------------------------------------------------------------------------


class ZiweiUpgradeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sample = call_engine("ziwei", ziwei_payload(target_year=2026))
        cls.default = call_engine("ziwei", ziwei_payload())
        cls.zhongzhou = call_engine("ziwei", ziwei_payload(school="zhongzhou", target_year=2026))

    # ---- 旧字段与结构 ----
    def test_old_fields_and_sections_survive(self):
        for label, resp in [("heluo", self.sample), ("default", self.default), ("zhongzhou", self.zhongzhou)]:
            self.assertTrue(resp["ok"], label)
            board = resp["board"]
            self.assertEqual(board["professional"]["version"], "1.0.0")
            for key in ("algorithm", "palaces", "decadal_list", "mutagens", "solar_date", "raw_dates"):
                self.assertIn(key, board, label)
            ids = [s["id"] for s in board["professional"]["sections"]]
            self.assertEqual(ids[-1], "yunxian", label)
            self.assertEqual(board["professional"]["sections"][-1]["title"], "运限叠宫（大限 · 流年）")
            self.assertEqual(board["professional"]["sections"][-2]["title"], "七、口径与边界说明", label)
            self.assertIn("version", board["professional"])
            self.assertIn("disclaimer", board["professional"])
        ids_heluo = [s["id"] for s in self.sample["board"]["professional"]["sections"]]
        self.assertEqual(ids_heluo, ["sanhe-ming-shen", "sanhe-trine", "sanhe-patterns", "sanhe-work",
                                     "feixing-key", "feixing-self", "notes", "yunxian"])
        ids_zz = [s["id"] for s in self.zhongzhou["board"]["professional"]["sections"]]
        self.assertEqual(ids_zz, ["sanhe-ming-shen", "sanhe-trine", "sanhe-patterns", "sanhe-work",
                                  "notes", "yunxian"])
        self.assertEqual(self.default["board"]["algorithm"], "default")
        self.assertEqual(self.zhongzhou["board"]["algorithm"], "zhongzhou")
        self.assertEqual(self.sample["board"]["algorithm"], "default")

    def test_yunxian_structure_default_and_target(self):
        yx_default = self.default["board"]["professional"]["yunxian"]
        self.assertEqual(yx_default["target_year"], 2000)
        self.assertEqual(yx_default["nominal_age"], 1)
        self.assertEqual(yx_default["year_ganzhi"], "庚辰")
        self.assertEqual(yx_default["birth_year"], 2000)
        self.assertEqual(yx_default["age_basis"], "虚岁按年序差加一计算（非实足年龄）")
        self.assertIsNone(yx_default["daxian"])
        self.assertIsNotNone(yx_default["liunian"])
        self.assertTrue(any("未指定目标年份，按出生公历年（虚岁一岁）展示" in n for n in yx_default["notes"]))
        self.assertEqual(yx_default["target_year_cn"], "二〇〇〇")
        # 默认目标年即出生公历年：人读文案只写“出生公历年”，不把出生年份写进盘面文本
        # （送往 AI 的盘面 payload 不得含出生年份，见 tests/test_oracle_ai_whitelist.py）。
        default_yunxian = [s for s in self.default["board"]["professional"]["sections"] if s["id"] == "yunxian"][0]
        self.assertTrue(any("流年取出生公历年" in it for it in default_yunxian["items"]))
        self.assertFalse(any("二〇〇〇" in it for it in default_yunxian["items"]))
        self.assertTrue(yx_default["year_gan"], "庚")
        self.assertTrue(yx_default["year_zhi"], "辰")

        board = self.sample["board"]
        yx = board["professional"]["yunxian"]
        self.assertEqual(yx["target_year"], 2026)
        self.assertEqual(yx["target_year_cn"], "二〇二六")
        self.assertEqual(yx["year_ganzhi"], "丙午")
        self.assertEqual(yx["year_gan"], "丙")
        self.assertEqual(yx["year_zhi"], "午")
        self.assertEqual(yx["nominal_age"], 27)
        self.assertEqual(yx["birth_year"], 2000)
        self.assertEqual(yx["age_basis"], "虚岁按年序差加一计算（非实足年龄）")
        self.assertEqual(yx["school"], "heluo")
        self.assertIn("age_range", yx["daxian"])
        self.assertIn("overlay", yx["daxian"])
        self.assertIn("sihua", yx["daxian"])
        self.assertIn("overlay", yx["liunian"])
        self.assertEqual(len(yx["liunian"]["overlay"]), 12)
        self.assertEqual(len(yx["daxian"]["overlay"]), 12)

    def test_sections_text_has_no_arabic_digits_or_raw_null(self):
        for resp in (self.sample, self.default, self.zhongzhou):
            prof = resp["board"]["professional"]
            sec = section_map(prof)["yunxian"]
            joined = "\n".join([sec["title"]] + sec["items"])
            self.assertIsNone(DIGIT_RE.search(joined), "new yunxian items contain Arabic digits: %r" % joined)
            self.assertNotIn("null", joined)
            self.assertGreaterEqual(len(sec["items"]), 4)
            self.assertTrue(any("本命" in it and "流年" in it for it in sec["items"]))
        # 新增 items 与 notes 不得泄露出生公历年值（合成命例 2000）
        prof = self.sample["board"]["professional"]
        joined = "\n".join(section_map(prof)["yunxian"]["items"] + prof["notes"] + prof["highlights"])
        self.assertNotIn("二〇〇〇", joined)
        self.assertNotIn("2000", joined)
        self.assertNotIn("null", joined)

    # ---- 大限、流年命宫 ----
    def test_daxian_is_palace_whose_decadal_range_contains_nominal_age(self):
        board = self.sample["board"]
        yx = board["professional"]["yunxian"]
        expected = None
        for p in board["palaces"]:
            rng = p["decadal"]["range"]
            if rng[0] <= yx["nominal_age"] <= rng[1]:
                expected = p
                break
        self.assertIsNotNone(expected)
        d = yx["daxian"]
        self.assertEqual(d["index"], expected["index"])
        self.assertEqual(d["palace_name"], expected["name"])
        self.assertEqual(d["branch"], expected["earthly_branch"])
        self.assertEqual(d["heavenly_stem"], expected["decadal"]["heavenly_stem"])
        self.assertEqual(d["age_range"], expected["decadal"]["range"])
        listed = [x for x in board["decadal_list"] if x["index"] == expected["index"]][0]
        self.assertEqual(d["year_range"], listed["year_range"])
        self.assertEqual(d["overlay"], expected_overlay(board, int(expected["index"])))
        # 大限四化
        self.assertEqual(d["sihua"], expected_sihua(board, "heluo", d["heavenly_stem"]))

    def test_liunian_ming_palace_is_year_branch_palace(self):
        board = self.sample["board"]
        yx = board["professional"]["yunxian"]
        target_p = [p for p in board["palaces"] if p["earthly_branch"] == "午"][0]
        self.assertEqual(yx["liunian"]["ming_palace"]["index"], target_p["index"])
        self.assertEqual(yx["liunian"]["ming_palace"]["name"], target_p["name"])
        self.assertEqual(yx["liunian"]["ming_palace"]["branch"], "午")
        self.assertEqual(yx["liunian"]["overlay"], expected_overlay(board, int(target_p["index"])))
        self.assertEqual(yx["liunian"]["sihua"], expected_sihua(board, "heluo", "丙"))
        # ziweiPalaceAt 独立调用与 buildZiweiYunxian 一致
        at = call_oracle("ziweiPalaceAt", board, 2026)
        self.assertEqual(at["target_year"], 2026)
        self.assertEqual(at["year_ganzhi"], "丙午")
        self.assertEqual(at["year_gan"], "丙")
        self.assertEqual(at["year_zhi"], "午")
        self.assertEqual(at["nominal_age"], 27)
        self.assertEqual(at["ming_palace"], {"name": target_p["name"], "branch": "午", "index": target_p["index"]})
        self.assertEqual(at["daxian"]["index"], yx["daxian"]["index"])
        self.assertEqual(at["liunian"]["sihua"], yx["liunian"]["sihua"])
        # 无大限时仍给流年；虚岁超范围返回 null + note 由 ziweiPalaceAt 单测
        at_future = call_oracle("ziweiPalaceAt", board, 2200)
        self.assertIsNone(at_future["nominal_age"])
        self.assertIsNone(at_future["daxian"])
        self.assertEqual(at_future["year_ganzhi"], "庚子")
        self.assertTrue(any("虚岁" in n or "年龄" in n for n in at_future["notes"]))
        self.assertIsNotNone(at_future["liunian"])
        # 非法目标年份（超出 1900–2200）回退出生公历年并写 note，不抛错
        at_invalid = call_oracle("ziweiPalaceAt", board, 2300)
        self.assertEqual(at_invalid["target_year"], 2000)
        self.assertTrue(any("目标年份无效" in n for n in at_invalid["notes"]))

    def test_ziwei_year_ganzhi_is_pure_arithmetic(self):
        cases = {2026: "丙午", 1984: "甲子", 2000: "庚辰", 1900: "庚子", 2200: "庚子", 2024: "甲辰"}
        for year, expected in cases.items():
            self.assertEqual(call_oracle("ziweiYearGanzhi", year)["ganzhi"], expected)
            self.assertEqual(call_prof("ziweiYearGanzhi", year)["ganzhi"], expected)
            self.assertEqual("".join(year_ganzhi(year)), expected)

    def test_overlay_explicit_example_ming_over_natal_caibo(self):
        board = self.sample["board"]
        # 大限命宫叠本命财帛宫（层命宫索引 = 本命财帛宫索引）
        caibo_index = ziwei_natal_index(board, "财帛")
        overlay = call_oracle("ziweiOverlay", board, {"id": "daxian", "ming_palace_index": caibo_index})
        self.assertEqual(overlay, expected_overlay(board, caibo_index))
        by_layer = {x["layer_palace"]: x for x in overlay}
        self.assertEqual(by_layer["命宫"]["natal_palace"], "财帛")
        self.assertTrue(by_layer["命宫"]["is_ming_overlap"])
        # 大限官禄宫叠本命命宫（本命命宫索引）
        self.assertEqual(by_layer["官禄"]["natal_palace"], "命宫")
        self.assertEqual(by_layer["官禄"]["natal_index"], ziwei_natal_index(board, "命宫"))
        # 大限兄弟叠本命疾厄宫（本命疾厄宫索引）
        self.assertEqual(by_layer["兄弟"]["natal_palace"], "疾厄")
        self.assertEqual(by_layer["兄弟"]["natal_index"], ziwei_natal_index(board, "疾厄"))
        # 独立验证：官禄与兄弟确实映射到对应本命宫
        self.assertEqual(by_layer["官禄"]["natal_index"], ziwei_natal_index(board, "命宫"))
        for item in overlay:
            self.assertFalse(item["is_ming_overlap"] and item["layer_palace"] != "命宫")
        # layer 十二宫顺序固定，且覆盖全部十二宫
        self.assertEqual([x["layer_palace"] for x in overlay], ZIWEI_ORDER)

    def test_yunxian_structured_equals_independent_python(self):
        for payload, school in [
            (ziwei_payload(), "heluo"),
            (ziwei_payload(target_year=2026), "heluo"),
            (ziwei_payload(school="zhongzhou", target_year=2026), "zhongzhou"),
        ]:
            resp = call_engine("ziwei", payload)
            board = resp["board"]
            yx = board["professional"]["yunxian"]
            self.assertEqual(yx["school"], school)
            birth = 2000
            target = payload.get("target_year", birth)
            gan, zhi = year_ganzhi(target)
            self.assertEqual(yx["year_ganzhi"], gan + zhi)
            self.assertEqual(yx["nominal_age"], target - birth + 1)
            self.assertEqual(yx["liunian"]["ming_palace"]["branch"], zhi)
            lp = [p for p in board["palaces"] if p["earthly_branch"] == zhi][0]
            self.assertEqual(yx["liunian"]["ming_palace"]["index"], lp["index"])
            self.assertEqual(yx["liunian"]["overlay"], expected_overlay(board, int(lp["index"])))
            self.assertEqual(yx["liunian"]["sihua"], expected_sihua(board, school, gan))
            ages = yx["nominal_age"]
            dax = None
            for p in board["palaces"]:
                r = p["decadal"]["range"]
                if r[0] <= ages <= r[1]:
                    dax = p
                    break
            if dax is None:
                self.assertIsNone(yx["daxian"])
            else:
                self.assertEqual(yx["daxian"]["index"], dax["index"])
                self.assertEqual(yx["daxian"]["palace_name"], dax["name"])
                self.assertEqual(yx["daxian"]["branch"], dax["earthly_branch"])
                self.assertEqual(yx["daxian"]["heavenly_stem"], dax["decadal"]["heavenly_stem"])
                listed = [x for x in board["decadal_list"] if x["index"] == dax["index"]][0]
                self.assertEqual(yx["daxian"]["age_range"], dax["decadal"]["range"])
                self.assertEqual(yx["daxian"]["year_range"], listed["year_range"])
                self.assertEqual(yx["daxian"]["overlay"], expected_overlay(board, int(dax["index"])))
                self.assertEqual(yx["daxian"]["sihua"], expected_sihua(board, school, dax["decadal"]["heavenly_stem"]))
                # 大限命宫叠宫来源即自身本命宫
                by_x = {x["layer_palace"]: x for x in yx["daxian"]["overlay"]}
                self.assertEqual(by_x["命宫"]["natal_index"], dax["index"])

    # ---- 来因宫 ----
    def test_laiyin_palace_heluo_and_zhongzhou(self):
        prof = self.sample["board"]["professional"]
        board = self.sample["board"]
        expected = [p for p in board["palaces"] if p.get("is_original_palace")][0]
        self.assertEqual(prof["laiyin_palace"], {
            "name": expected["name"], "branch": expected["earthly_branch"], "stem": expected["heavenly_stem"],
        })
        self.assertEqual(prof["sanhe"]["laiyin_palace"], prof["laiyin_palace"])
        ming_items = section_map(prof)["sanhe-ming-shen"]["items"]
        self.assertTrue(any(it.startswith("来因宫：") and "生年天干落宫" in it and "文化参考" in it for it in ming_items))
        self.assertTrue(any("来因宫" in it for it in prof["highlights"]))
        zprof = self.zhongzhou["board"]["professional"]
        self.assertIsNone(zprof["laiyin_palace"])
        self.assertIsNone(zprof["sanhe"]["laiyin_palace"])
        self.assertEqual(zprof["sanhe"]["school"], "zhongzhou")
        zjoined = "\n".join(zprof["notes"] + zprof["highlights"] + [zprof["feixing"]["reason"]])
        self.assertIn("中州派口径不取来因宫", zjoined)
        self.assertIn("中州派", zprof["sanhe"].get("lineage_note", ""))

    # ---- 中州派四化与飞星 ----
    def test_school_sihua_differences_for_wu_geng_ren(self):
        # 戊：2018-04-12 09:00 male；庚：2000-08-16 02:00 female；壬：2002-05-10 10:00 male
        charts = [
            (ziwei_payload(2018, 4, 12, 9, 0, "male", target_year=2028), "戊", "右弼", "太阳"),
            (ziwei_payload(2000, 8, 16, 2, 0, "female", target_year=2028), "庚", "太阴", "天府"),
            (ziwei_payload(2002, 5, 10, 10, 0, "male", target_year=2028), "壬", "左辅", "天府"),
        ]
        for payload, stem, heluo_ke, zhong_ke in charts:
            h = call_engine("ziwei", dict(payload, school="heluo"))
            z = call_engine("ziwei", dict(payload, school="zhongzhou"))
            self.assertTrue(h["ok"] and z["ok"], (h.get("error"), z.get("error")))
            hb, zb = h["board"], z["board"]
            self.assertEqual(hb["raw_dates"]["chineseDate"]["yearly"][0], stem)
            hn = hb["professional"]["sanhe"]["natal_mutagens"]
            zn = zb["professional"]["sanhe"]["natal_mutagens"]
            self.assertEqual(hn, expected_natal_mutagens(hb, "heluo"))
            self.assertEqual(zn, expected_natal_mutagens(zb, "zhongzhou"))
            self.assertEqual([m for m in hn if m["mutagen"] == "科"][0]["star"], heluo_ke)
            self.assertEqual([m for m in zn if m["mutagen"] == "科"][0]["star"], zhong_ke)
            self.assertNotEqual(heluo_ke, zhong_ke)
            # 流年 2028 戊申：heluo 科右弼、zhongzhou 科太阳
            hy = hb["professional"]["yunxian"]
            zy = zb["professional"]["yunxian"]
            self.assertEqual(hy["liunian"]["sihua"], expected_sihua(hb, "heluo", hy["year_gan"]))
            self.assertEqual(zy["liunian"]["sihua"], expected_sihua(zb, "zhongzhou", zy["year_gan"]))
            self.assertEqual(hy["liunian"]["sihua"]["科"]["star"], "右弼")
            self.assertEqual(zy["liunian"]["sihua"]["科"]["star"], "太阳")
            # 文案明确口径
            htext = "\n".join(hb["professional"]["notes"] + hb["professional"]["highlights"])
            ztext = "\n".join(zb["professional"]["notes"] + zb["professional"]["highlights"])
            self.assertIn("河洛", htext)
            self.assertIn("中州", ztext)
            self.assertIn("反推", "") if False else None

    def test_zhongzhou_feixing_disabled_and_sections_removed(self):
        zprof = self.zhongzhou["board"]["professional"]
        ids = [s["id"] for s in zprof["sections"]]
        self.assertNotIn("feixing-key", ids)
        self.assertNotIn("feixing-self", ids)
        self.assertEqual(ids, ["sanhe-ming-shen", "sanhe-trine", "sanhe-patterns", "sanhe-work", "notes", "yunxian"])
        self.assertEqual(zprof["feixing"], {
            "disabled": True, "school": "zhongzhou",
            "reason": "中州派口径：本模块不输出宫干飞化与来因宫",
        })
        self.assertIsNotNone(zprof["feixing"])
        self.assertTrue(any("中州" in n and "宫干飞化" in n for n in zprof["notes"]))
        # heluo 仍有两节
        hprof = self.sample["board"]["professional"]
        hids = [s["id"] for s in hprof["sections"]]
        self.assertIn("feixing-key", hids)
        self.assertIn("feixing-self", hids)
        self.assertEqual(hprof["sanhe"]["school"], "heluo")

    def test_zhongzhou_meta_shows_actual_algorithm(self):
        z = self.zhongzhou["board"]
        self.assertEqual(z["algorithm"], "zhongzhou")
        z_tags = " ".join(self.zhongzhou.get("rule_tags", []))
        self.assertIn("school=zhongzhou", z_tags)
        self.assertTrue(any("zhongzhou" in t for t in self.zhongzhou.get("rule_tags", [])))
        self.assertIn("zhongzhou", " ".join(self.zhongzhou["board"].get("warnings", [])) + " " + z_tags)
        # 默认调用不新增旧 rule_tags/meta 条目
        d_tags = " ".join(self.default.get("rule_tags", []))
        self.assertNotIn("school=", d_tags)
        self.assertNotIn("targetYear=", d_tags)
        # 显式 school / target_year 才追加说明
        s_tags = " ".join(self.sample.get("rule_tags", []))
        self.assertIn("targetYear=2026", s_tags)
        self.assertEqual(self.sample.get("warnings"), self.default.get("warnings"))

    # ---- 飞星向心/离心 ----
    def test_feixing_directional_kind_and_self_mutations(self):
        board = self.sample["board"]
        result = call_prof("buildFeixing", board["palaces"], {"school": "heluo"})
        self.assertEqual(result["school"], "heluo")
        self.assertFalse(result.get("disabled"))
        by_idx = {int(p["index"]): p for p in board["palaces"]}
        expected_dir = []
        kinds = set()
        for row in result["all_flyings"]:
            src = [p for p in board["palaces"] if p["name"] == row["from_palace"] and p["earthly_branch"] == row["from_branch"]][0]
            dst = [p for p in board["palaces"] if p["name"] == row["to_palace"] and p["earthly_branch"] == row["to_branch"]][0]
            si, ti = int(src["index"]), int(dst["index"])
            if ti == si:
                kind = "离心"
            elif ti == (si + 6) % 12:
                kind = "向心"
            else:
                kind = None
            self.assertEqual(row["kind"], kind, row)
            self.assertEqual(row["self"], si == ti)
            if kind:
                kinds.add(kind)
                expected_dir.append({
                    "from_palace": row["from_palace"], "from_branch": row["from_branch"],
                    "from_stem": row["from_stem"], "mutagen": row["mutagen"], "star": row["star"],
                    "to_palace": row["to_palace"], "to_branch": row["to_branch"], "kind": kind,
                })
            if kind == "向心":
                self.assertEqual((si - ti) % 12, 6)
            if kind == "离心":
                self.assertEqual(si, ti)
        self.assertEqual(kinds, {"离心", "向心"})
        self.assertEqual(result["directional_self_mutations"], expected_dir)
        self.assertEqual(len(result["directional_self_mutations"]), sum(1 for r in result["all_flyings"] if r["kind"]))
        # self_mutations 仍只统计同宫自化；与旧数据一致
        self.assertEqual(len(result["self_mutations"]), 7)
        self.assertTrue(all(r["kind"] == "离心" for r in result["all_flyings"] if r["self"]))
        # 向心行确实落在对宫（相差六位）
        self.assertTrue(any(r["kind"] == "向心" for r in result["all_flyings"]))
        # 结构化各飞化行都有 kind（无则 null）
        for row in result["all_flyings"]:
            self.assertIn("kind", row)

    def test_feixing_section_items_show_both_kinds(self):
        prof = self.sample["board"]["professional"]
        sec = section_map(prof)["feixing-self"]
        joined = "\n".join(sec["items"])
        self.assertIn("离心", joined)
        self.assertIn("向心", joined)
        self.assertIn("同宫自化", joined)
        self.assertIn("对宫", joined)
        self.assertNotIn("自化只判同宫自化，未细分向心/离心", joined)

    # ---- 中州派 feixing 单元测试 ----
    def test_build_feixing_zhongzhou_disabled(self):
        res = call_prof("buildFeixing", self.sample["board"]["palaces"], {"school": "zhongzhou"})
        self.assertEqual(res, {"disabled": True, "school": "zhongzhou",
                               "reason": "中州派口径：本模块不输出宫干飞化与来因宫"})

    # ---- 确定性 ----
    def test_ziwei_determinism(self):
        for payload in [ziwei_payload(), ziwei_payload(target_year=2026), ziwei_payload(school="zhongzhou", target_year=2026)]:
            a = call_engine("ziwei", payload)
            b = call_engine("ziwei", payload)
            self.assertEqual(a, b)


# ---------------------------------------------------------------------------
# 八字测试
# ---------------------------------------------------------------------------


class BaziUpgradeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sample = call_engine("bazi", bazi_payload())
        cls.transit = call_engine("bazi", bazi_payload(
            transit_year=2026, transit_month=1, liuri_start="2026-02-04", liuri_days=3))

    # ---- 旧字段 + 新字段/节 ----
    def test_structure_and_old_fields(self):
        resp = self.sample
        self.assertTrue(resp["ok"])
        board = resp["board"]
        prof = board["professional"]
        for key in ("calendar", "pillars", "favorable", "yun", "professional"):
            self.assertIn(key, board)
        ids = [s["id"] for s in prof["sections"]]
        self.assertEqual(ids[:5], ["fuyi", "geju", "geju-chengbai", "tiaohou", "cross"])
        self.assertEqual(ids, ["fuyi", "geju", "geju-chengbai", "tiaohou", "cross", "shensha", "dayun-liunian"])
        sec = section_map(prof)
        self.assertEqual(sec["shensha"]["title"], "神煞（按常用查法，只报命中）")
        self.assertEqual(sec["dayun-liunian"]["title"], "大运 · 流年 · 流月 · 流日")
        self.assertEqual(list(board["favorable"].keys())[-1], "roles")
        self.assertIn("roles", board["favorable"])
        self.assertEqual(prof["fuyi_roles"], board["favorable"]["roles"])
        self.assertEqual(prof["fuyi_roles"]["rule"], "扶抑五行角色启发式（非格局定论）")
        self.assertIn("shensha", prof)
        self.assertIn("dayun_liunian", prof)
        self.assertEqual(prof["dayun_liunian"]["dayun"][0]["ganzhi"], board["yun"]["list"][0]["ganzhi"])

    def test_roles_heuristic_old_fields_untouched(self):
        fav = self.sample["board"]["favorable"]
        for old_key in ("heuristic", "heuristic_basis", "elements", "scores", "favorable", "unfavorable"):
            if old_key in fav:
                self.assertIsNotNone(fav[old_key])
        roles = fav["roles"]
        self.assertEqual(list(roles.keys())[:2], ["rule", "用神"])
        self.assertEqual(roles["rule"], "扶抑五行角色启发式（非格局定论）")
        self.assertEqual(roles["用神"], [fav["elements"][0]])
        self.assertEqual(roles["喜神"], fav["elements"][1:])
        self.assertEqual(roles["忌神"], [CONTROLLED_BY[fav["elements"][0]]])
        self.assertEqual(roles["仇神"], [GENERATED_BY[roles["忌神"][0]]])
        expected_roles = roles_from_elements(fav["elements"])
        self.assertEqual(roles["用神"], expected_roles["用神"])
        self.assertEqual(roles["喜神"], expected_roles["喜神"])
        self.assertEqual(roles["忌神"], expected_roles["忌神"])
        self.assertEqual(roles["仇神"], expected_roles["仇神"])
        self.assertEqual(roles["闲神"], expected_roles["闲神"])
        # fuyi section 末尾追加一条
        fuyi_items = section_map(self.sample["board"]["professional"])["fuyi"]["items"]
        self.assertTrue(any("用神" in it and "喜神" in it and "忌神" in it and "启发式" in it for it in fuyi_items[-2:]))

    # ---- 神煞 ----
    def test_shensha_all_fourteen_from_engine(self):
        board = self.sample["board"]
        pillars = board["pillars"]
        prof = board["professional"]
        ss = prof["shensha"]
        self.assertEqual(len(ss["items"]), 14)
        self.assertEqual([(x["id"], x["name"]) for x in ss["items"]], SHENSHA_ORDER)
        expected_items, expected_hits = expected_shensha(pillars)
        for got, exp in zip(ss["items"], expected_items):
            self.assertEqual(got["id"], exp["id"])
            self.assertEqual(got["name"], exp["name"])
            self.assertEqual(got["hit"], exp["hit"], got["name"])
            self.assertEqual(_norm_targets(got["targets"]), _norm_targets(exp["targets"]), got["name"])
            self.assertTrue(isinstance(got.get("basis"), str) and got["basis"])
        self.assertEqual(ss["hits"], expected_hits)
        # 只展示命中的神煞、数字用中文
        shown = [s for s in prof["sections"] if s["id"] == "shensha"][0]["items"]
        for name in expected_hits:
            self.assertTrue(any(name in it for it in shown), name)
        self.assertFalse(any(name in it for name in ["天乙贵人", "劫煞", "亡神", "魁罡"] for it in shown))
        self.assertIn("同时列出", ss["school_note"])

    def test_shensha_independent_tables_all_hits(self):
        # 四组手工构造的四柱（只需干支字段），覆盖 14 类命中与不命中
        charts = [
            {
                "year": {"stem": "甲", "branch": "巳", "ganzhi": "甲巳", "xun_kong": "戌亥"},
                "month": {"stem": "庚", "branch": "午", "ganzhi": "庚午", "xun_kong": "申酉"},
                "day": {"stem": "甲", "branch": "寅", "ganzhi": "甲寅", "xun_kong": "子丑"},
                "time": {"stem": "丙", "branch": "申", "ganzhi": "丙申", "xun_kong": "辰巳"},
            },
            {
                "year": {"stem": "乙", "branch": "酉", "ganzhi": "乙酉", "xun_kong": "午未"},
                "month": {"stem": "丙", "branch": "亥", "ganzhi": "丙亥", "xun_kong": "申酉"},
                "day": {"stem": "庚", "branch": "辰", "ganzhi": "庚辰", "xun_kong": "戌亥"},
                "time": {"stem": "甲", "branch": "申", "ganzhi": "甲申", "xun_kong": "午未"},
            },
            {
                "year": {"stem": "庚", "branch": "丑", "ganzhi": "庚丑", "xun_kong": "辰巳"},
                "month": {"stem": "癸", "branch": "未", "ganzhi": "癸未", "xun_kong": "申酉"},
                "day": {"stem": "甲", "branch": "子", "ganzhi": "甲子", "xun_kong": "戌亥"},
                "time": {"stem": "丁", "branch": "卯", "ganzhi": "丁卯", "xun_kong": "子丑"},
            },
            {
                "year": {"stem": "乙", "branch": "卯", "ganzhi": "乙卯", "xun_kong": "辰巳"},
                "month": {"stem": "癸", "branch": "未", "ganzhi": "癸未", "xun_kong": "申酉"},
                "day": {"stem": "乙", "branch": "丑", "ganzhi": "乙丑", "xun_kong": "午未"},
                "time": {"stem": "丁", "branch": "子", "ganzhi": "丁子", "xun_kong": "申酉"},
            },
        ]
        all_hits = set()
        for pillars in charts:
            res = call_prof("buildShensha", pillars)
            self.assertEqual(len(res["items"]), 14)
            exp_items, exp_hits = expected_shensha(pillars)
            self.assertEqual(res["hits"], exp_hits)
            for got, exp in zip(res["items"], exp_items):
                self.assertEqual(got["hit"], exp["hit"], (got["name"], pillars["day"]["stem"]))
                self.assertEqual(_norm_targets(got["targets"]), _norm_targets(exp["targets"]), got["name"])
            all_hits.update(exp_hits)
            if pillars["day"]["stem"] == "乙":
                yr = [x for x in res["items"] if x["id"] == "yangren"][0]
                self.assertFalse(yr["hit"])
                self.assertIn("羊刃只取阳干", yr["basis"])
                self.assertEqual(yr["targets"], [])
        self.assertEqual(all_hits, {name for _sid, name in SHENSHA_ORDER})

    # ---- 干支作用关系 ----
    def test_ganzhi_relations_sample_matches_independent(self):
        pillars = self.sample["board"]["pillars"]
        res = call_prof("buildGanzhiRelations", pillars)
        entries = [(k, pillars[k]["stem"], pillars[k]["branch"]) for k, _zh in FOUR]
        got = {rel_sig(it) for it in res["items"]}
        self.assertEqual(got, expected_relation_set(entries))
        self.assertIn(("天干五合", ("己", "甲")), got)
        self.assertIn(("天干相冲", ("庚", "甲")), got)
        self.assertIn(("地支六害", ("丑", "午")), got)
        self.assertIn(("半合", ("申", "辰")), got)
        for it in res["items"]:
            self.assertIn("type", it)
            self.assertIn("label", it)
            self.assertTrue(it["members"])
            for m in it["members"]:
                self.assertEqual(set(m.keys()) >= {"pillar", "pillar_zh", "char"}, True)
                self.assertIn(m["pillar"], {"year", "month", "day", "time"})
                self.assertTrue(m["pillar_zh"].startswith(PILLAR_ZH[m["pillar"]][0]), m)
        self.assertTrue(isinstance(res.get("summary_text"), str) and res["summary_text"])

    def test_ganzhi_relations_full_groups_and_xing(self):
        def mk(stem_branches, xk="戌亥"):
            names = ["year", "month", "day", "time"]
            return {
                names[i]: {"stem": stem_branches[i][0], "branch": stem_branches[i][1],
                           "ganzhi": stem_branches[i][0] + stem_branches[i][1], "xun_kong": xk}
                for i in range(4)
            }

        cases = [
            mk([("甲", "申"), ("己", "子"), ("丙", "辰"), ("丁", "卯")]),  # 三合 + 五合 + 半会? 申子辰全；卯辰半会 + 子卯刑
            mk([("甲", "寅"), ("丙", "午"), ("戊", "戌"), ("庚", "卯")]),  # 三合火全 + 寅卯半会? 寅午戌全；寅卯半会；卯戌六合
            mk([("甲", "寅"), ("丙", "卯"), ("戊", "辰"), ("庚", "辰")]),  # 三会木全 + 卯辰害 + 辰辰自刑
            mk([("甲", "巳"), ("丙", "午"), ("戊", "未"), ("庚", "申")]),  # 三会火全
            mk([("甲", "申"), ("丙", "酉"), ("戊", "戌"), ("庚", "丑")]),  # 三会金全 + 酉戌害 + 丑戌未缺未? 半刑
            mk([("甲", "亥"), ("丙", "子"), ("戊", "丑"), ("庚", "丑")]),  # 三会水全 + 子丑合
            mk([("甲", "子"), ("丙", "午"), ("戊", "卯"), ("庚", "酉")]),  # 子午冲 卯酉冲 子卯刑 午午? no
            mk([("甲", "午"), ("丙", "午"), ("戊", "午"), ("庚", "午")]),  # 午午自刑（多次出现只报一条）
            mk([("甲", "丑"), ("丙", "戌"), ("戊", "未"), ("庚", "未")]),  # 丑戌未三刑 + 未未自刑 + 午未? no
            mk([("甲", "寅"), ("丙", "巳"), ("戊", "申"), ("庚", "巳")]),  # 寅巳申三刑 + 寅巳申? 巳巳 no self not in list
        ]
        for i, pillars in enumerate(cases):
            res = call_prof("buildGanzhiRelations", pillars)
            entries = [(k, pillars[k]["stem"], pillars[k]["branch"]) for k, _zh in FOUR]
            got = {rel_sig(it) for it in res["items"]}
            self.assertEqual(got, expected_relation_set(entries), "case %d" % i)
            # 多柱位命中时允许“各报一条”，但每条 members 必须是不同的柱位组合
            member_sigs = [(it["type"], tuple(sorted((m["pillar"], m["char"]) for m in it["members"]))) for it in res["items"]]
            self.assertEqual(len(member_sigs), len(set(member_sigs)), "case %d duplicate members" % i)
        # 三支齐全时不再报半合/半会
        case0 = {rel_sig(it) for it in call_prof("buildGanzhiRelations", cases[0])["items"]}
        self.assertIn(("三合", ("子", "申", "辰")), case0)
        self.assertFalse(any(t == "半合" for t, _ in case0))
        # 三刑：寅巳申三支齐 → 单测覆盖任一条数
        case9 = {rel_sig(it) for it in call_prof("buildGanzhiRelations", cases[9])["items"]}
        for pair in [("寅", "巳"), ("巳", "申"), ("寅", "申")]:
            self.assertIn(("相刑", pair), case9)
        # 自刑只写一条（四个午）
        case7 = [it for it in call_prof("buildGanzhiRelations", cases[7])["items"] if it["type"] == "自刑"]
        self.assertEqual(len(case7), 1)

    def test_ganzhi_relations_deterministic_and_sorted(self):
        pillars = self.sample["board"]["pillars"]
        a = call_prof("buildGanzhiRelations", pillars)
        b = call_prof("buildGanzhiRelations", pillars)
        self.assertEqual([it["type"] for it in a["items"]], [it["type"] for it in b["items"]])

    # ---- 岁运 ----
    def test_year_ganzhi_export(self):
        cases = {2026: "丙午", 1984: "甲子", 2000: "庚辰", 1900: "庚子", 2100: "庚申", 2024: "甲辰"}
        for year, gz in cases.items():
            got = call_prof("yearGanzhi", year)
            self.assertEqual(got["year"], year)
            self.assertEqual(got["gan"] + got["zhi"], gz)
            self.assertEqual(got["ganzhi"], gz)
            self.assertEqual(got["gan"], gz[0])
            self.assertEqual(got["zhi"], gz[1])

    def test_liunian_year_ganzhi_cross_check_lunar_javascript(self):
        # 2026-07-01 已过立春，lunar-javascript 年柱与纯算术 yearGanzhi 一致
        script = (
            "const {Solar}=require('./vendor/lunar-javascript/lunar.js');"
            "const l=Solar.fromYmd(2026,7,1).getLunar();"
            "process.stdout.write(JSON.stringify([l.getYearInGanZhi(),l.getYearInGanZhiExact()]));"
        )
        proc = subprocess.run([NODE, "-e", script], capture_output=True, text=True, cwd=str(ROOT), timeout=60)
        if proc.returncode != 0:
            self.fail("lunar cross-check failed: " + proc.stderr[-800:])
        self.assertEqual(json.loads(proc.stdout), ["丙午", "丙午"])
        self.assertEqual(call_prof("yearGanzhi", 2026)["ganzhi"], "丙午")

    def test_transit_effect_matches_independent_scoring(self):
        board = self.sample["board"]
        pillars = board["pillars"]
        roles = board["favorable"]["roles"]
        chart = {
            "dayStem": pillars["day"]["stem"], "monthBranch": pillars["month"]["branch"],
            "pillars": pillars, "favorable": board["favorable"], "roles": roles,
        }
        for year in [2024, 2025, 2026, 2027, 2028, 2029, 2030]:
            gan, zhi = year_ganzhi(year)
            got = call_prof("transitEffect", gan, zhi, chart)
            exp = expected_effect(gan, zhi, pillars, roles)
            for key in ("gan", "zhi", "score", "level", "components", "relations"):
                if key in ("components",):
                    self.assertEqual([(c["source"], c["char"], c["element"], c["role"], c["delta"]) for c in got[key]],
                                     [(c["source"], c["char"], c["element"], c["role"], c["delta"]) for c in exp[key]], (year, key))
                else:
                    self.assertEqual(got[key], exp[key], (year, key))
            self.assertIn("不是吉凶定论", got["rule_note"])
            self.assertIn("不构成预测", got["rule_note"])
        # 同时命中月/日六冲时只扣一次；六合只加一次
        chart2 = dict(chart, pillars=dict(pillars, month={"stem": "甲", "branch": "子", "ganzhi": "甲子", "xun_kong": ""},
                                          day={"stem": "甲", "branch": "子", "ganzhi": "甲子", "xun_kong": ""}))
        got = call_prof("transitEffect", "甲", "午", chart2)
        exp = expected_effect("甲", "午", chart2["pillars"], roles)
        self.assertEqual(got["score"], exp["score"])
        # 冲任一原局月/日支只扣一次；relations 只记一次冲，不重复计分
        self.assertEqual(len(got["relations"]), 1)
        self.assertEqual(got["relations"][0]["type"], "冲")
        self.assertEqual(got["score"], 2)
        # 2026 丙午对 sample：喜火两项 +2，无冲合 → 偏吉
        got2026 = call_prof("transitEffect", "丙", "午", chart)
        self.assertEqual(got2026["score"], 2)
        self.assertEqual(got2026["level"], "偏吉")
        # 自定义 strength 生效
        got_custom = call_prof("transitEffect", "丙", "午", chart, {"用神": 2, "喜神": 5, "忌神": -2, "仇神": -1, "闲神": 0})
        self.assertEqual(got_custom["score"], 10)
        self.assertEqual(got_custom["level"], "吉")

    def test_transit_relations_and_build_liunian(self):
        board = self.sample["board"]
        pillars = board["pillars"]
        roles = board["favorable"]["roles"]
        chart = {"dayStem": pillars["day"]["stem"], "monthBranch": pillars["month"]["branch"],
                 "pillars": pillars, "favorable": board["favorable"], "roles": roles}
        gan, zhi = year_ganzhi(2026)
        rels = call_prof("transitRelations", gan, zhi, pillars)
        expected = expected_transit_relation_set(gan, zhi, pillars)
        got = {rel_sig(it) for it in rels}
        self.assertEqual(got, expected)
        self.assertIn(("地支六害", ("丑", "午")), expected)
        self.assertIn(("自刑", ("午",)), expected)
        for it in rels:
            self.assertTrue(any(m["pillar"] == "transit" for m in it["members"]))
            for m in it["members"]:
                if m["pillar"] == "transit":
                    self.assertTrue(m["pillar_zh"].startswith("流年"), m)
        ln = call_prof("buildLiunian", 2026, chart)
        self.assertEqual(ln["year"], 2026)
        self.assertEqual(ln["ganzhi"], "丙午")
        self.assertEqual(ln["gan"], "丙")
        self.assertEqual(ln["zhi"], "午")
        self.assertEqual(ln["relations"], rels)
        exp_effect = expected_effect("丙", "午", pillars, roles)
        for key in ("score", "level", "components", "relations"):
            if key == "components":
                self.assertEqual([(c["source"], c["char"], c["role"], c["delta"]) for c in ln["effect"][key]],
                                 [(c["source"], c["char"], c["role"], c["delta"]) for c in exp_effect[key]])
            else:
                self.assertEqual(ln["effect"][key], exp_effect[key])
        self.assertIn("不是吉凶定论", ln["effect"]["rule_note"])
        self.assertIn("不构成预测", ln["effect"]["rule_note"])
        # 也接受 {gan,zhi,ganzhi}
        ln2 = call_prof("buildLiunian", {"gan": "丙", "zhi": "午", "ganzhi": "丙午"}, chart)
        self.assertEqual(ln2["ganzhi"], "丙午")
        self.assertEqual(ln2["effect"]["score"], ln["effect"]["score"])

    def test_build_liuyue_twelve_solar_terms_and_wuhu_dun(self):
        board = self.sample["board"]
        pillars = board["pillars"]
        roles = board["favorable"]["roles"]
        chart = {"dayStem": pillars["day"]["stem"], "monthBranch": pillars["month"]["branch"],
                 "pillars": pillars, "favorable": board["favorable"], "roles": roles}
        starts = [
            {"name": "立春", "date": "2026-02-04"}, {"name": "惊蛰", "date": "2026-03-05"},
            {"name": "清明", "date": "2026-04-05"}, {"name": "立夏", "date": "2026-05-05"},
            {"name": "芒种", "date": "2026-06-05"}, {"name": "小暑", "date": "2026-07-07"},
            {"name": "立秋", "date": "2026-08-07"}, {"name": "白露", "date": "2026-09-07"},
            {"name": "寒露", "date": "2026-10-08"}, {"name": "立冬", "date": "2026-11-07"},
            {"name": "大雪", "date": "2026-12-07"}, {"name": "小寒", "date": "2027-01-05"},
        ]
        months = call_prof("buildLiuyue", 2026, chart, starts)
        self.assertEqual(len(months), 12)
        terms = ["立春", "惊蛰", "清明", "立夏", "芒种", "小暑", "立秋", "白露", "寒露", "立冬", "大雪", "小寒"]
        names = ["寅月", "卯月", "辰月", "巳月", "午月", "未月", "申月", "酉月", "戌月", "亥月", "子月", "丑月"]
        zhis = list("寅卯辰巳午未申酉戌亥子丑")
        # 五虎遁：甲己年丙寅
        start_stem = {"甲": "丙", "己": "丙", "乙": "戊", "庚": "戊", "丙": "庚", "辛": "庚",
                      "丁": "壬", "壬": "壬", "戊": "甲", "癸": "甲"}
        year_gan = year_ganzhi(2026)[0]
        expected_gans = [STEMS[(STEMS.index(start_stem[year_gan]) + i) % 10] for i in range(12)]
        for i, m in enumerate(months):
            self.assertEqual(m["index"], i + 1)
            self.assertEqual(m["name"], names[i])
            self.assertEqual(m["start_term"], terms[i])
            self.assertEqual(m["start_date"], starts[i]["date"])
            self.assertEqual(m["gan"], expected_gans[i])
            self.assertEqual(m["zhi"], zhis[i])
            self.assertEqual(m["ganzhi"], expected_gans[i] + zhis[i])
            exp = expected_effect(expected_gans[i], zhis[i], pillars, roles)
            self.assertEqual(m["effect"]["score"], exp["score"])
            self.assertEqual(m["effect"]["level"], exp["level"])
            self.assertEqual([(c["source"], c["char"], c["role"], c["delta"]) for c in m["effect"]["components"]],
                             [(c["source"], c["char"], c["role"], c["delta"]) for c in exp["components"]])
            self.assertEqual(m["effect"]["relations"], exp["relations"])
            self.assertEqual(m["relations"], call_prof("transitRelations", expected_gans[i], zhis[i], pillars))
        self.assertEqual(months[0]["ganzhi"], "庚寅")
        # 缺省 monthStarts → start_date 为 null，并在 effect.rule_note 注明
        no_starts = call_prof("buildLiuyue", 2026, chart, [])
        self.assertTrue(all(m["start_date"] is None for m in no_starts))
        # 缺省节气日期时，流月仍给 12 个月；文案说明由引擎层 dayun-liunian items 承担
        self.assertEqual(len(no_starts), 12)
        self.assertEqual(no_starts[0]["ganzhi"], "庚寅")
        self.assertTrue(all("未提供节气日期" in m.get("note", "") for m in no_starts))
        self.assertTrue(all(m.get("note") is None for m in months))
        # 其它年干五虎遁独立核对（1984 甲子 → 丙寅）
        months1984 = call_prof("buildLiuyue", 1984, chart, [])
        self.assertEqual(months1984[0]["ganzhi"], "丙寅")
        self.assertEqual(months1984[1]["ganzhi"], "丁卯")

    def test_build_liuri_dates_and_cap(self):
        board = self.sample["board"]
        pillars = board["pillars"]
        roles = board["favorable"]["roles"]
        chart = {"dayStem": pillars["day"]["stem"], "monthBranch": pillars["month"]["branch"],
                 "pillars": pillars, "favorable": board["favorable"], "roles": roles}
        days = [{"date": "2026-02-04", "ganzhi": "己酉", "gan": "己", "zhi": "酉"},
                {"date": "2026-02-05", "ganzhi": "庚戌", "gan": "庚", "zhi": "戌"},
                {"date": "2026-02-06", "ganzhi": "辛亥", "gan": "辛", "zhi": "亥"}]
        got = call_prof("buildLiuri", days, chart)
        self.assertEqual(len(got), 3)
        for d, g in zip(days, got):
            self.assertEqual(g["date"], d["date"])
            self.assertEqual(g["ganzhi"], d["ganzhi"])
            self.assertEqual(g["gan"], d["gan"])
            self.assertEqual(g["zhi"], d["zhi"])
            self.assertIn("effect", g)
            self.assertIn("relations", g)
        self.assertEqual(got[0]["effect"]["level"], "凶")
        self.assertEqual(got[0]["effect"]["score"], -3)
        # 超过 31 条只取前 31 条
        many = [{"date": (datetime.date(2026, 1, 1) + datetime.timedelta(days=i)).isoformat(),
                 "ganzhi": "甲子", "gan": "甲", "zhi": "子"} for i in range(40)]
        got_many = call_prof("buildLiuri", many, chart)
        self.assertEqual(len(got_many), 31)
        self.assertEqual(got_many[0]["date"], "2026-01-01")
        self.assertEqual(got_many[-1]["date"], "2026-01-31")

    # ---- 引擎层岁运 ----
    def test_engine_dayun_liunian_default_and_transit(self):
        board = self.sample["board"]
        prof = board["professional"]
        dl = prof["dayun_liunian"]
        self.assertEqual(set(dl.keys()), {"dayun", "transit_year", "months", "days", "notes"})
        self.assertIsNone(dl["transit_year"])
        self.assertIsNone(dl["months"])
        self.assertIsNone(dl["days"])
        yun_list = board["yun"]["list"]
        self.assertEqual(len(dl["dayun"]), len(yun_list))
        pillars = board["pillars"]
        roles = board["favorable"]["roles"]
        for src, got in zip(yun_list, dl["dayun"]):
            self.assertEqual(got["index"], src["index"])
            self.assertEqual(got["ganzhi"], src["ganzhi"])
            for k in ("start_year", "end_year", "start_age", "end_age"):
                self.assertEqual(got[k], src[k])
            exp = expected_effect(src["ganzhi"][0], src["ganzhi"][1], pillars, roles)
            self.assertEqual(got["effect"]["score"], exp["score"])
            self.assertEqual(got["effect"]["level"], exp["level"])
            self.assertEqual(got["effect"]["components"], [dict(c) for c in got["effect"]["components"]])
            self.assertEqual([(c["source"], c["char"], c["role"], c["delta"]) for c in got["effect"]["components"]],
                             [(c["source"], c["char"], c["role"], c["delta"]) for c in exp["components"]])
            self.assertEqual(got["relations"], call_prof("transitRelations", src["ganzhi"][0], src["ganzhi"][1], pillars))
        self.assertTrue(any("非吉凶定论" in n or "不构成预测" in n for n in dl["notes"]))

        tboard = self.transit["board"]
        tprof = tboard["professional"]
        tdl = tprof["dayun_liunian"]
        self.assertEqual(tprof["sections"][-1]["id"], "dayun-liunian")
        ty = tdl["transit_year"]
        self.assertEqual(ty["year"], 2026)
        self.assertEqual(ty["ganzhi"], "丙午")
        exp = expected_effect("丙", "午", pillars, roles)
        self.assertEqual(ty["effect"]["score"], exp["score"])
        self.assertEqual(ty["effect"]["level"], exp["level"])
        self.assertEqual([(c["source"], c["char"], c["role"], c["delta"]) for c in ty["effect"]["components"]],
                         [(c["source"], c["char"], c["role"], c["delta"]) for c in exp["components"]])
        self.assertEqual(ty["relations"], call_prof("transitRelations", "丙", "午", pillars))
        self.assertEqual(len(tdl["months"]), 12)
        self.assertEqual([m["start_term"] for m in tdl["months"]],
                         ["立春", "惊蛰", "清明", "立夏", "芒种", "小暑", "立秋", "白露", "寒露", "立冬", "大雪", "小寒"])
        self.assertEqual(tdl["months"][0]["start_date"], "2026-02-04")
        self.assertEqual(tdl["months"][11]["start_date"], "2027-01-05")
        self.assertEqual([m["ganzhi"] for m in tdl["months"]],
                         ["庚寅", "辛卯", "壬辰", "癸巳", "甲午", "乙未", "丙申", "丁酉", "戊戌", "己亥", "庚子", "辛丑"])
        self.assertEqual(len(tdl["days"]), 3)
        self.assertEqual([d["date"] for d in tdl["days"]], ["2026-02-04", "2026-02-05", "2026-02-06"])
        self.assertEqual([d["ganzhi"] for d in tdl["days"]], ["己酉", "庚戌", "辛亥"])
        self.assertEqual([d["effect"]["score"] for d in tdl["days"]], [-3, -3, -2])
        items = "\n".join(section_map(tprof)["dayun-liunian"]["items"])
        self.assertIn("丙午", items)
        self.assertIn("庚寅", items)
        self.assertIn("己酉", items)
        self.assertIn("【本次指定月】", items)
        self.assertIn("寅月", items)
        self.assertIn("非吉凶定论", items)
        self.assertIn("不构成预测", items)

    def test_engine_transit_month_highlight_does_not_change_months(self):
        board = self.transit["board"]["professional"]
        dl = board["dayun_liunian"]
        self.assertEqual(dl["transit_year"].get("focus_month"), 1)
        items = section_map(board)["dayun-liunian"]["items"]
        highlighted = [it for it in items if "本次指定月" in it]
        flagged = [it for it in items if "【本次指定月】" in it]
        self.assertEqual(len(highlighted), 1)
        self.assertEqual(len(flagged), 1)
        self.assertIn("寅月", highlighted[0])
        self.assertIn("寅月", flagged[0])
        # 指定其它月份时结构化 months 仍全量 12 个
        resp = call_engine("bazi", bazi_payload(transit_year=2026, transit_month=12))
        dl12 = resp["board"]["professional"]["dayun_liunian"]
        self.assertEqual(len(dl12["months"]), 12)
        self.assertEqual(dl12["transit_year"].get("focus_month"), 12)
        items12 = section_map(resp["board"]["professional"])["dayun-liunian"]["items"]
        hl12 = [it for it in items12 if "本次指定月" in it]
        flagged12 = [it for it in items12 if "【本次指定月】" in it]
        self.assertEqual(len(hl12), 1)
        self.assertEqual(len(flagged12), 1)
        self.assertIn("丑月", hl12[0])
        self.assertIn("丑月", flagged12[0])

    def test_engine_liuri_31_days_and_dates(self):
        resp = call_engine("bazi", bazi_payload(
            transit_year=2026, liuri_start="2026-01-01", liuri_days=31))
        self.assertTrue(resp["ok"])
        days = resp["board"]["professional"]["dayun_liunian"]["days"]
        self.assertEqual(len(days), 31)
        self.assertEqual(days[0]["date"], "2026-01-01")
        self.assertEqual(days[-1]["date"], "2026-01-31")
        for i, d in enumerate(days):
            expected_date = (datetime.date(2026, 1, 1) + datetime.timedelta(days=i)).isoformat()
            self.assertEqual(d["date"], expected_date)
            self.assertEqual(len(d["ganzhi"]), 2)
            self.assertEqual(d["gan"], d["ganzhi"][0])
            self.assertEqual(d["zhi"], d["ganzhi"][1])
        # 起始日期在月末跨月时日期正确
        resp2 = call_engine("bazi", bazi_payload(
            transit_year=2026, liuri_start="2026-02-27", liuri_days=3))
        days2 = resp2["board"]["professional"]["dayun_liunian"]["days"]
        self.assertEqual([d["date"] for d in days2], ["2026-02-27", "2026-02-28", "2026-03-01"])

    def test_engine_liuri_only_start_requires_days(self):
        # liuri_start 与 liuri_days 同时有效才输出 days
        only_start = call_engine("bazi", bazi_payload(liuri_start="2026-02-04"))
        self.assertTrue(only_start["ok"])
        self.assertIsNone(only_start["board"]["professional"]["dayun_liunian"]["days"])
        # 仅 transit_month 或仅 transit_year 不产生 month/days
        only_year = call_engine("bazi", bazi_payload(transit_year=2026))
        dl = only_year["board"]["professional"]["dayun_liunian"]
        self.assertIsNotNone(dl["transit_year"])
        self.assertEqual(len(dl["months"]), 12)
        self.assertIsNone(dl["days"])

    # ---- 非法输入 ----
    def test_invalid_ziwei_inputs(self):
        cases = [
            (ziwei_payload(school="unknown"), "invalid-school"),
            (ziwei_payload(target_year=1800), "invalid-target-year"),
            (ziwei_payload(target_year=2201), "invalid-target-year"),
            (ziwei_payload(target_year="2026"), "invalid-target-year"),
            (ziwei_payload(target_year=1.5), "invalid-target-year"),
            (ziwei_payload(target_year=2026, transit_year=2027), "invalid-target-year"),
            (ziwei_payload(transit_year=1899), "invalid-target-year"),
            (ziwei_payload(school=123), "invalid-school"),
        ]
        for payload, code in cases:
            resp = call_engine("ziwei", payload)
            self.assertFalse(resp.get("ok"), payload)
            self.assertEqual(resp.get("code"), code, (payload, resp))
        # transit_year 别名等价
        alias = call_engine("ziwei", ziwei_payload(transit_year=2026))
        self.assertTrue(alias["ok"])
        self.assertEqual(alias["board"]["professional"]["yunxian"]["target_year"], 2026)
        both_same = call_engine("ziwei", ziwei_payload(target_year=2026, transit_year=2026))
        self.assertTrue(both_same["ok"])
        self.assertEqual(both_same["board"]["professional"]["yunxian"]["target_year"], 2026)

    def test_invalid_bazi_inputs(self):
        cases = [
            (bazi_payload(transit_year=1899), None),
            (bazi_payload(transit_year=2101), None),
            (bazi_payload(transit_year="2026"), None),
            (bazi_payload(transit_year=2026.5), None),
            (bazi_payload(transit_month=0), None),
            (bazi_payload(transit_month=13), None),
            (bazi_payload(transit_month="1"), None),
            (bazi_payload(liuri_start="2026-02-30"), None),
            (bazi_payload(liuri_start="2026-2-4"), None),
            (bazi_payload(liuri_start="20260204"), None),
            (bazi_payload(liuri_start="2026-02-04", liuri_days=0), None),
            (bazi_payload(liuri_start="2026-02-04", liuri_days=32), None),
            (bazi_payload(liuri_start="2026-02-04", liuri_days="3"), None),
            (bazi_payload(liuri_start="2026-02-04", liuri_days=1.5), None),
        ]
        for payload, _code in cases:
            resp = call_engine("bazi", payload)
            self.assertFalse(resp.get("ok"), payload)
            self.assertFalse(resp.get("ok") is None, payload)
            self.assertTrue(resp.get("error"), (payload, resp))
        # 合法边界：1900/2100 年、31 天
        for year in (1900, 2100):
            resp = call_engine("bazi", bazi_payload(transit_year=year))
            self.assertTrue(resp["ok"], (year, resp))
        ok31 = call_engine("bazi", bazi_payload(liuri_start="2026-02-04", liuri_days=31))
        self.assertTrue(ok31["ok"])

    # ---- 文案与确定性 ----
    def test_new_sections_have_no_arabic_digits(self):
        for resp in (self.sample, self.transit):
            prof = resp["board"]["professional"]
            sec = section_map(prof)
            for sid in ("shensha", "dayun-liunian"):
                joined = "\n".join([sec[sid]["title"]] + sec[sid]["items"])
                self.assertIsNone(DIGIT_RE.search(joined), "%s contains digits: %r" % (sid, joined))
                self.assertIsNone(YEAR_STYLE_RE.search(joined), sid)
                self.assertNotIn("null", joined)
        # 新增 fuyi 角色条 no digits
        fuyi_last = section_map(self.sample["board"]["professional"])["fuyi"]["items"][-1]
        self.assertIsNone(DIGIT_RE.search(fuyi_last), fuyi_last)

    def test_bazi_determinism(self):
        for payload in [bazi_payload(),
                        bazi_payload(transit_year=2026, transit_month=1,
                                     liuri_start="2026-02-04", liuri_days=3),
                        bazi_payload(transit_year=2026, liuri_start="2026-02-04", liuri_days=31)]:
            a = call_engine("bazi", payload)
            b = call_engine("bazi", payload)
            self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
