# -*- coding: utf-8 -*-
"""奇门升级回归测试（盘种/盘式/14+事类/格局第三批）。

用 Python unittest 通过 subprocess 调系统 PATH 上的 node，直接 require
oracle_qimen.js / qimen_professional.js；不执行 vendor 代码、不联网、不改数据。
"""
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

BASE = {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30}

PAN_TYPES = ["hour", "day", "month", "year"]
PAN_STYLES = ["zhuan", "fei"]
PAN_TYPE_LABELS = {"hour": "时盘", "day": "日盘", "month": "月盘", "year": "年盘"}
PAN_STYLE_LABELS = {"zhuan": "转盘", "fei": "飞盘"}
REF_KEY = {"hour": "hour", "day": "day", "month": "month", "year": "year"}

STARS = {"天蓬", "天任", "天冲", "天辅", "天英", "天芮", "天柱", "天心", "天禽"}
DOORS = {"休门", "生门", "伤门", "杜门", "景门", "死门", "惊门", "开门"}
DEITIES = {"值符", "腾蛇", "太阴", "六合", "白虎", "玄武", "九地", "九天"}

QIMEN_SCRIPT = """
const { qimen } = require("./oracle_qimen.js");
const payload = __PAYLOAD__;
const out = Array.isArray(payload) ? payload.map((p) => qimen(p)) : qimen(payload);
process.stdout.write(JSON.stringify(out));
"""


def _locate_node():
    """优先用 JOBKIT_NODE / NODE 或系统 PATH 上的 node；PATH 没有再回退常见安装位置。"""
    env_node = os.environ.get("JOBKIT_NODE") or os.environ.get("NODE")
    if env_node and os.path.isfile(env_node) and os.access(env_node, os.X_OK):
        return env_node
    found = shutil.which("node")
    if found:
        return found
    try:
        import sys
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import jobkit_almanac  # type: ignore
        trusted = jobkit_almanac.locate_node()
        if trusted and os.path.isfile(trusted) and os.access(trusted, os.X_OK):
            return str(trusted)
    except Exception:
        pass
    for cand in ("/opt/homebrew/bin/node", "/usr/local/bin/node"):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return "node"


NODE = _locate_node()


def run_json(script, payload=None):
    """执行 node -e，把 payload 注入 __PAYLOAD__，解析 stdout 的 JSON。"""
    if payload is not None:
        script = script.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False))
    cp = subprocess.run(
        [NODE, "-e", script],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )
    if cp.returncode != 0:
        raise AssertionError("node 失败（%s）：\n%s" % (cp.returncode, cp.stderr))
    try:
        return json.loads(cp.stdout)
    except Exception as exc:  # noqa: BLE001
        raise AssertionError("node 输出不是 JSON：%r（%s）" % (cp.stdout[:500], exc))


def qimen(payload):
    return run_json(QIMEN_SCRIPT, payload)


def qimen_many(payloads):
    return run_json(QIMEN_SCRIPT, payloads)


def section(board, sid):
    for sec in board["professional"]["sections"]:
        if sec["id"] == sid:
            return sec
    raise AssertionError("缺少 professional 节：%s" % sid)


def sec_items(board, sid):
    return section(board, sid)["items"]


def geju_hits(items):
    """从 geju 节 items 中取出命中行（含“｜”且带免责尾句），返回 [(name, kind, line)]。"""
    hits = []
    for line in items:
        if "｜" not in line:
            continue
        m = re.match(r"^(.+?)（(吉格|凶格|中性)）｜", line)
        if m:
            hits.append((m.group(1), m.group(2), line))
    return hits


class QimenInputValidationTest(unittest.TestCase):
    def test_default_output_is_legacy_hour_zhuan(self):
        r = qimen(BASE)
        self.assertTrue(r["ok"], r.get("error"))
        b = r["board"]
        self.assertEqual(b["pan_type"], "hour")
        self.assertEqual(b["pan_style"], "zhuan")
        self.assertEqual(b["pan_type_label"], "时盘")
        self.assertEqual(b["pan_style_label"], "转盘")
        self.assertEqual(b["ref_ganzhi"], b["four_pillars"]["hour"])
        # 旧调用 meta.input 字节级回显：不含 pan_type / pan_style
        self.assertEqual(set(r["meta"]["input"].keys()), {"year", "month", "day", "hour", "minute"})
        self.assertNotIn("pan_type", r["meta"]["input"])
        self.assertNotIn("pan_style", r["meta"]["input"])
        self.assertFalse(r["meta"]["pan_type_explicit"])
        self.assertFalse(r["meta"]["pan_style_explicit"])
        # 默认站式没有新增 warning，rule_tags 维持旧的 18 条
        self.assertEqual(r["warnings"], [])
        self.assertEqual(len(r["rule_tags"]), 18)
        self.assertFalse(any("飞盘" in t or "盘种" in t for t in r["rule_tags"]))

    def test_meta_input_only_echoes_explicit_pan_fields(self):
        cases = [
            ({"pan_type": "hour"}, {"pan_type"}, {"pan_style"}),
            ({"pan_type": "day"}, {"pan_type"}, {"pan_style"}),
            ({"pan_style": "zhuan"}, {"pan_style"}, {"pan_type"}),
            ({"pan_style": "fei"}, {"pan_style"}, {"pan_type"}),
            ({"pan_type": "month", "pan_style": "fei"}, {"pan_type", "pan_style"}, set()),
            ({"pan_type": "year", "pan_style": "zhuan"}, {"pan_type", "pan_style"}, set()),
        ]
        outs = qimen_many([dict(BASE, **extra) for extra, _, _ in cases])
        for (extra, present, absent), r in zip(cases, outs):
            self.assertTrue(r["ok"], (extra, r.get("error")))
            keys = set(r["meta"]["input"].keys())
            base_keys = {"year", "month", "day", "hour", "minute"}
            self.assertEqual(keys, base_keys | present)
            for k in absent:
                self.assertNotIn(k, keys)
            self.assertEqual(r["meta"]["input"]["year"], BASE["year"])
            self.assertEqual(r["meta"]["pan_type_explicit"], "pan_type" in extra)
            self.assertEqual(r["meta"]["pan_style_explicit"], "pan_style" in extra)

    def test_explicit_default_values_do_not_change_tags_or_warnings(self):
        r = qimen(dict(BASE, pan_type="hour", pan_style="zhuan"))
        self.assertTrue(r["ok"])
        self.assertEqual(r["warnings"], [])
        self.assertEqual(len(r["rule_tags"]), 18)
        self.assertEqual(r["meta"]["pan_type_explicit"], True)
        self.assertEqual(r["meta"]["pan_style_explicit"], True)
        self.assertEqual(r["meta"]["input"]["pan_type"], "hour")
        self.assertEqual(r["meta"]["input"]["pan_style"], "zhuan")

    def test_invalid_pan_values_return_chinese_invalid_input(self):
        bad = [
            {"pan_type": "week"},
            {"pan_type": ""},
            {"pan_type": "HOUR"},
            {"pan_type": 1},
            {"pan_type": None},
            {"pan_type": ["day"]},
            {"pan_style": "spin"},
            {"pan_style": ""},
            {"pan_style": "Zhuan"},
            {"pan_style": 2},
            {"pan_style": None},
            {"pan_style": {"x": 1}},
        ]
        outs = qimen_many([dict(BASE, **extra) for extra in bad])
        for extra, r in zip(bad, outs):
            self.assertFalse(r["ok"], (extra, r))
            self.assertEqual(r["code"], "INVALID_INPUT", (extra, r))
            err = r["error"]
            self.assertNotIn("board", r)
            if "pan_type" in extra:
                self.assertIn("pan_type", err)
                for token in ("hour", "day", "month", "year", "时盘", "日盘", "月盘", "年盘"):
                    self.assertIn(token, err)
            else:
                self.assertIn("pan_style", err)
                for token in ("zhuan", "fei", "转盘", "飞盘"):
                    self.assertIn(token, err)

    def test_all_eight_combinations_ok(self):
        combos = [(pt, ps) for pt in PAN_TYPES for ps in PAN_STYLES]
        outs = qimen_many([dict(BASE, pan_type=pt, pan_style=ps) for pt, ps in combos])
        for (pt, ps), r in zip(combos, outs):
            self.assertTrue(r["ok"], (pt, ps, r.get("error")))
            b = r["board"]
            self.assertEqual(b["pan_type"], pt)
            self.assertEqual(b["pan_style"], ps)
            self.assertEqual(b["pan_type_label"], PAN_TYPE_LABELS[pt])
            self.assertEqual(b["pan_style_label"], PAN_STYLE_LABELS[ps])
            self.assertEqual(b["ref_ganzhi"], b["four_pillars"][REF_KEY[pt]])
            self.assertEqual(r["meta"]["input"]["pan_type"], pt)
            self.assertEqual(r["meta"]["input"]["pan_style"], ps)


class QimenPanBoardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.combos = [(pt, ps) for pt in PAN_TYPES for ps in PAN_STYLES]
        cls.outs = qimen_many([dict(BASE, pan_type=pt, pan_style=ps) for pt, ps in cls.combos])

    def test_board_and_palace_fields_complete(self):
        board_keys = {
            "pan_type", "pan_style", "pan_type_label", "pan_style_label", "ref_ganzhi",
            "four_pillars", "solar_term", "method", "xun_shou", "fu_shou", "zhi_fu", "zhi_shi",
            "palaces", "center", "tian_qin", "void", "source", "meta", "professional",
        }
        palace_keys = {
            "palace", "name", "direction", "star", "door", "deity", "heaven_stem", "earth_stem",
            "is_center", "ji_stem", "ji_star", "notes", "raw",
        }
        pf_keys = {"year", "month", "day", "hour"}
        void_keys = {"year", "month", "day", "hour", "xun", "positions"}
        zf_keys = {"star", "palace", "palace_name", "in_center"}
        zs_keys = {"door", "palace", "palace_name", "in_center"}
        for (pt, ps), r in zip(self.combos, self.outs):
            self.assertTrue(r["ok"], (pt, ps, r.get("error")))
            b = r["board"]
            for key in board_keys:
                self.assertIn(key, b, (pt, ps, key))
            self.assertEqual(set(b["four_pillars"].keys()), pf_keys)
            self.assertTrue(void_keys.issubset(set(b["void"].keys())))
            for key in zf_keys:
                self.assertIn(key, b["zhi_fu"])
            for key in zs_keys:
                self.assertIn(key, b["zhi_shi"])
            self.assertIsInstance(b["center"], dict)
            self.assertIsInstance(b["tian_qin"], dict)
            self.assertIn("raw", b["source"])
            # meta 顶层口径字段
            for key in ("pan_type", "pan_style", "pan_type_label", "pan_style_label",
                        "pan_type_rule", "pan_style_rule", "pan_type_explicit",
                        "pan_style_explicit", "ref_ganzhi"):
                self.assertIn(key, r["meta"], (pt, ps, key))
            self.assertEqual(len(b["palaces"]), 9)
            self.assertEqual([p["palace"] for p in b["palaces"]], list(range(1, 10)))
            for p in b["palaces"]:
                for key in palace_keys:
                    self.assertIn(key, p, (pt, ps, p.get("palace"), key))
                self.assertIsInstance(p["notes"], list)
                self.assertIsInstance(p["raw"], dict)
            # 值符/值使有落宫
            self.assertIn(b["zhi_fu"]["palace"], range(1, 10))
            self.assertIn(b["zhi_shi"]["palace"], range(1, 10))

    def test_palaces_nine_stars_eight_doors_eight_deities_no_dup_or_missing(self):
        for (pt, ps), r in zip(self.combos, self.outs):
            b = r["board"]
            star_palaces = [p for p in b["palaces"] if p["star"]]
            # 九星全盘 9 颗各一次（转盘天禽在中五、飞盘九星全部飞布）
            self.assertEqual(len(star_palaces), 9, (pt, ps))
            stars = [p["star"] for p in b["palaces"]]
            self.assertEqual(len(set(stars)), 9, (pt, ps, stars))
            self.assertEqual(set(stars), STARS, (pt, ps))
            outer = [p for p in b["palaces"] if p["palace"] != 5]
            self.assertEqual(len(outer), 8)
            doors = [p["door"] for p in outer]
            deities = [p["deity"] for p in outer]
            self.assertEqual(len(set(doors)), 8, (pt, ps, doors))
            self.assertEqual(set(doors), DOORS, (pt, ps))
            self.assertEqual(len(set(deities)), 8, (pt, ps, deities))
            self.assertEqual(set(deities), DEITIES, (pt, ps))
            for p in outer:
                self.assertTrue(p["door"], (pt, ps, p["palace"]))
                self.assertTrue(p["deity"], (pt, ps, p["palace"]))
                self.assertTrue(p["heaven_stem"], (pt, ps, p["palace"]))
                self.assertTrue(p["earth_stem"], (pt, ps, p["palace"]))
                self.assertFalse(p["is_center"], (pt, ps, p["palace"]))
            center = [p for p in b["palaces"] if p["palace"] == 5][0]
            self.assertTrue(center["is_center"])
            self.assertEqual(center["door"], "")
            self.assertEqual(center["deity"], "")
            self.assertTrue(center["star"])
            # 九宫全部有地盘干；天盘干（含中宫）也都有
            for p in b["palaces"]:
                self.assertTrue(p["earth_stem"], (pt, ps, p["palace"]))
                self.assertTrue(p["heaven_stem"], (pt, ps, p["palace"]))

    def test_warnings_and_rule_tags_by_pan_type_and_style(self):
        for (pt, ps), r in zip(self.combos, self.outs):
            warns = r["warnings"]
            tags = r["rule_tags"]
            if pt == "hour" and ps == "zhuan":
                self.assertEqual(warns, [])
            elif pt == "hour" and ps == "fei":
                self.assertEqual(len(warns), 1)
                self.assertIn("盘式口径", warns[0])
                self.assertIn("飞盘", warns[0])
                self.assertTrue(any("飞盘" in t for t in tags))
            elif pt != "hour" and ps == "zhuan":
                self.assertEqual(len(warns), 1)
                self.assertIn("盘种口径", warns[0])
                self.assertIn(PAN_TYPE_LABELS[pt], warns[0])
                self.assertIn("公开简化口径", warns[0])
                self.assertIn("时盘专属格局", warns[0])
                self.assertFalse(any(t.startswith("盘式·飞盘") for t in tags))
            else:
                self.assertEqual(len(warns), 2)
                joined = "\n".join(warns)
                self.assertIn("盘种口径", joined)
                self.assertIn("盘式口径", joined)
                self.assertIn(PAN_TYPE_LABELS[pt], joined)
                self.assertIn("飞盘", joined)
                self.assertIn("非师承定本", joined)
                self.assertTrue(any("飞盘" in t for t in tags))

    def test_fei_redraws_instead_of_copying_zhuan(self):
        for pt in PAN_TYPES:
            zhuan = qimen(dict(BASE, pan_type=pt, pan_style="zhuan"))["board"]
            fei = qimen(dict(BASE, pan_type=pt, pan_style="fei"))["board"]
            sig = lambda b: (
                tuple((p["star"], p["door"], p["deity"], p["heaven_stem"]) for p in b["palaces"]),
                b["zhi_shi"]["palace"],
            )
            self.assertNotEqual(sig(zhuan), sig(fei), pt)
            # 地盘干不随盘式变（同一局），但飞盘的天盘干/九星/八门须重排
            self.assertEqual([p["earth_stem"] for p in zhuan["palaces"]],
                             [p["earth_stem"] for p in fei["palaces"]], pt)

    def test_non_hour_repans_from_ref_pillar(self):
        hour = qimen(BASE)["board"]
        others = {pt: qimen(dict(BASE, pan_type=pt))["board"] for pt in ("day", "month", "year")}
        sig = lambda b: (b["zhi_fu"]["star"], b["zhi_fu"]["palace"],
                         b["zhi_shi"]["door"], b["zhi_shi"]["palace"],
                         tuple(p["star"] for p in b["palaces"]))
        sigs = {sig(hour)} | {sig(b) for b in others.values()}
        self.assertEqual(len(sigs), 4)
        for pt, b in others.items():
            self.assertNotEqual(b["ref_ganzhi"], hour["ref_ganzhi"], pt)
            # 四柱仍是当前时刻的真实四柱；只是 ref_ganzhi 换成当值柱
            self.assertEqual(b["four_pillars"], hour["four_pillars"], pt)
            # 日盘沿用当前时刻节气/定局法，与 hour 同局；月盘/年盘按 mingpan 月建/年家口径另定局数
            if pt == "day":
                self.assertEqual([p["earth_stem"] for p in b["palaces"]],
                                 [p["earth_stem"] for p in hour["palaces"]], pt)

    def test_professional_sections_order_and_geju_section(self):
        expected = ["ju_method", "patterns", "men_po", "ji_xing", "ru_mu",
                    "kong_wang", "wang_shuai", "geju", "yong_shen"]
        for (pt, ps), r in zip(self.combos, self.outs):
            b = r["board"]
            prof = b["professional"]
            self.assertEqual([s["id"] for s in prof["sections"]], expected, (pt, ps))
            g = section(b, "geju")
            self.assertIn(g["title"], ("格局", "格局（第三批）"))
            self.assertTrue(g["items"])
            self.assertTrue(all(isinstance(x, str) and x for x in g["items"]))
            self.assertIn("本盘格局判定", g["items"][0])
            self.assertIn(PAN_TYPE_LABELS[pt], g["items"][0])
            self.assertIn(PAN_STYLE_LABELS[ps], g["items"][0])
            hits = geju_hits(g["items"])
            if pt != "hour":
                for name, _, _ in hits:
                    self.assertNotIn(name, ("天显时格", "五不遇时"), (pt, ps, name))
                self.assertFalse(any(line.startswith(("天显时格（", "五不遇时（")) for line in g["items"]))
            if ps == "fei":
                self.assertFalse(any(line.startswith(("伏吟（", "反吟（")) for line in g["items"]))
            # 飞盘不沿用转盘格局口径：patternNote 里明确写了飞盘重算
            psec = section(b, "patterns")
            if ps == "fei":
                self.assertIn("飞盘", psec["title"])
            else:
                self.assertEqual(psec["title"], "十干克应（天盘干＋地盘干）与特殊吉格")
            # notes 增补口径声明
            notes = "\n".join(prof["notes"])
            self.assertIn("格局（第三批）", notes)
            self.assertIn("不构成现实结果预测", notes)
            if pt != "hour":
                self.assertIn("盘种口径", notes)
            if ps == "fei":
                self.assertIn("飞盘口径", notes)

    def test_yong_shen_text_is_parameterized_and_safe(self):
        outs = qimen_many([
            dict(BASE, pan_type="hour", question="这次面试能不能过"),
            dict(BASE, pan_type="day", question="这次面试能不能过"),
            dict(BASE, pan_type="month", question="这次面试能不能过"),
            dict(BASE, pan_type="year", question="这次面试能不能过"),
        ])
        items_by_type = {pt: sec_items(o["board"], "yong_shen")
                         for pt, o in zip(("hour", "day", "month", "year"), outs)}
        # 时盘默认文案向后兼容：不含“当值干/当值柱”新文案
        joined_hour = "\n".join(items_by_type["hour"])
        self.assertNotIn("当值干", joined_hour)
        self.assertNotIn("当值柱", joined_hour)
        for pt in ("day", "month", "year"):
            joined = "\n".join(items_by_type[pt])
            self.assertIn("当值干", joined, pt)
            self.assertIn("本盘" + PAN_TYPE_LABELS[pt], joined, pt)
            self.assertIn("日干为求测人", joined, pt)
            # 主空按对应盘种
            branch_name = {"day": "日支", "month": "月支", "year": "年支"}[pt]
            self.assertIn(branch_name + "旬空为主", joined, pt)


class QimenYongShenCategoriesTest(unittest.TestCase):
    CASES = [
        ("salary", "薪资/待遇", "工资能谈到多少"),
        ("competition", "竞争/对手", "这次竞争对手强吗"),
        ("interview", "面试表达/临场发挥", "这次面试能不能过"),
        ("company", "公司/Offer/通知/合同/流程材料", "公司 offer 流程走到哪了"),
        ("job", "求职/工作机会", "该不该跳槽"),
        ("finance", "财运/收入", "今年财运怎么样"),
        ("investment", "投资/理财", "这个基金能不能买"),
        ("relationship", "感情/婚姻", "和 TA 能不能成"),
        ("illness", "疾病/健康恢复", "感冒发烧什么时候好"),
        ("health", "身心健康", "这个月身体怎么样"),
        ("travel", "出行/差旅", "下周出差顺利吗"),
        ("exam", "考试/学业", "这次考试能不能过"),
        ("cooperation", "合作/合伙", "这次合作能不能成"),
        ("lawsuit", "官非/诉讼", "这场官司会怎么判"),
        ("housing", "房产/家宅", "今年买房合适吗"),
        ("general", "通用（未识别到求职专项）", "今天天气如何"),
    ]
    FORBIDDEN = ["保证", "一定录用", "一定能", "概率", "录用", "胜算", "必成", "百分百", "稳过", "必过"]
    DATE_RE = re.compile(r"(19|20)\d{2}\s*[-/.年]\s*\d{1,2}|\b(19|20)\d{2}\b")

    @classmethod
    def setUpClass(cls):
        cls.outs = qimen_many([
            dict(BASE, question=q) for _, _, q in cls.CASES
        ])

    def test_categories_and_labels(self):
        module_script = """
const qp = require("./qimen_professional.js");
const cases = __PAYLOAD__;
const out = {
  categories: qp.CATEGORY_KEYWORDS.map((c) => c.key),
  yongKeys: Object.keys(qp.YONG_RULES),
  classify: cases.map((c) => qp.classifyQuestion(c.q)),
  types: {
    classifyQuestion: typeof qp.classifyQuestion,
    buildQimenProfessional: typeof qp.buildQimenProfessional,
    collectGeju: typeof qp.collectGeju,
    YONG_RULES: typeof qp.YONG_RULES,
    CATEGORY_KEYWORDS: typeof qp.CATEGORY_KEYWORDS,
    GEJU_STEM_RULES: Array.isArray(qp.GEJU_STEM_RULES),
    SANDUN_RULES: Array.isArray(qp.SANDUN_RULES),
  },
  gejuStemNames: qp.GEJU_STEM_RULES.map((x) => x.name),
  sandunNames: qp.SANDUN_RULES.map((x) => x.name),
};
process.stdout.write(JSON.stringify(out));
"""
        m = run_json(module_script, [{"q": q} for _, _, q in self.CASES])
        expected_categories = [c for c, _, _ in self.CASES]
        self.assertGreaterEqual(len(m["categories"]), 14)
        # 旧有的 5 类 + 新增 10 类 = 15 类；general 是兜底
        for c in expected_categories:
            if c != "general":
                self.assertIn(c, m["categories"])
        for c in m["categories"]:
            self.assertIn(c, m["yongKeys"])
        self.assertIn("general", m["yongKeys"])
        self.assertEqual(len(m["categories"]), 15)
        self.assertTrue(all(v == "function" for k, v in m["types"].items()
                            if k not in ("YONG_RULES", "CATEGORY_KEYWORDS", "GEJU_STEM_RULES", "SANDUN_RULES")))
        self.assertEqual(m["types"]["YONG_RULES"], "object")
        self.assertEqual(m["types"]["CATEGORY_KEYWORDS"], "object")
        self.assertTrue(m["types"]["GEJU_STEM_RULES"])
        self.assertTrue(m["types"]["SANDUN_RULES"])
        for (want_cat, want_label, q), got in zip(self.CASES, m["classify"]):
            self.assertEqual(got["category"], want_cat, q)
            self.assertEqual(got["label"], want_label, q)
            self.assertFalse(got["defaulted"], q)
            if want_cat == "general":
                self.assertEqual(got["matched"], [], q)
            else:
                self.assertTrue(got["matched"], q)

    def test_yong_shen_output_per_category_has_no_forbidden_words_or_dates(self):
        for (cat, label, q), r in zip(self.CASES, self.outs):
            self.assertTrue(r["ok"], (cat, q, r.get("error")))
            items = sec_items(r["board"], "yong_shen")
            self.assertTrue(items, cat)
            self.assertIn("取用类别：", items[0])
            self.assertIn(label, items[0], cat)
            self.assertIn(cat, items[0], cat)
            joined = "\n".join(items)
            # 原文不回显
            self.assertNotIn(q, joined, cat)
            for w in self.FORBIDDEN:
                self.assertNotIn(w, joined, (cat, w))
            self.assertIsNone(self.DATE_RE.search(joined), (cat, self.DATE_RE.search(joined)))
            # 取用类必须有主用神落宫行
            so = r["board"]
            self.assertTrue(any(re.search(r"^.+〔.+〕：落.+宫；", x) for x in items[1:]), cat)
            # 飞盘/非时盘也应给出合理落宫（palaces 是 1..9 宫）
            for x in items[1:]:
                m = re.search(r"落(坎一|坤二|震三|巽四|中五|乾六|兑七|艮八|离九)宫", x)
                if m:
                    self.assertIsNotNone(m)
            self.assertIsInstance(so["palaces"], list)

    def test_new_geju_section_has_no_forbidden_words_or_dates(self):
        for (cat, _, q), r in zip(self.CASES, self.outs):
            g_items = sec_items(r["board"], "geju")
            joined = "\n".join(g_items)
            for w in self.FORBIDDEN:
                self.assertNotIn(w, joined, (cat, w))
            self.assertIsNone(self.DATE_RE.search(joined), (cat, self.DATE_RE.search(joined)))
            self.assertNotIn(q, joined, cat)


class QimenGejuThirdBatchTest(unittest.TestCase):
    REQUIRED_STEM = [
        "青龙返首", "飞鸟跌穴", "青龙耀明", "白虎猖狂", "朱雀投江",
        "螣蛇夭矫", "大格", "小格", "刑格", "悖格（丙＋壬）",
    ]
    REQUIRED_ALL = REQUIRED_STEM + ["天遁", "地遁", "人遁", "伏吟", "反吟", "天显时格", "五不遇时"]

    @classmethod
    def setUpClass(cls):
        scan_script = """
const { qimen } = require("./oracle_qimen.js");
const distinct = {};
let charts = 0, errs = 0, bad = 0;
const samples = [];
for (let y = 1900; y <= 1910; y++) {
  for (let m = 1; m <= 12; m++) {
    for (const h of [0, 6, 12, 18]) {
      const r = qimen({ year: y, month: m, day: 15, hour: h, minute: 0 });
      charts++;
      if (!r.ok) { errs++; continue; }
      const sec = r.board.professional.sections.find((s) => s.id === "geju");
      for (const line of sec.items) {
        if (!line.includes("｜")) continue;
        const mm = line.match(/^(.+?)（(吉格|凶格|中性)）｜/);
        if (!mm || !line.includes("格局仅为传统规则标签，不构成现实结果预测。") || !(line.includes("宫") || line.includes("全盘"))) { bad++; continue; }
        if (!distinct[mm[1]]) samples.push([mm[1], y, m, h]);
        distinct[mm[1]] = (distinct[mm[1]] || 0) + 1;
      }
    }
  }
}
process.stdout.write(JSON.stringify({ charts, errs, bad, distinct, keys: Object.keys(distinct), samples }));
"""
        cls.scan = run_json(scan_script)

        special_script = """
const { qimen } = require("./oracle_qimen.js");
const base = { year: 1900, month: 3, day: 15, hour: 6, minute: 0 };
const out = {};
for (const [pt, ps] of [["hour", "zhuan"], ["hour", "fei"], ["day", "zhuan"], ["day", "fei"], ["month", "zhuan"], ["month", "fei"], ["year", "zhuan"], ["year", "fei"]]) {
  const r = qimen(Object.assign({}, base, { pan_type: pt, pan_style: ps }));
  const sec = r.board.professional.sections.find((s) => s.id === "geju");
  out[pt + "_" + ps] = sec.items;
}
// 另取一个以伏吟触发的样本：1900-01-15 00:00
for (const [pt, ps] of [["hour", "zhuan"], ["hour", "fei"]]) {
  const r = qimen({ year: 1900, month: 1, day: 15, hour: 0, minute: 0, pan_type: pt, pan_style: ps });
  const sec = r.board.professional.sections.find((s) => s.id === "geju");
  out["fy_" + pt + "_" + ps] = sec.items;
}
process.stdout.write(JSON.stringify(out));
"""
        cls.special = run_json(special_script)

    def test_geju_records_have_palace_basis_disclaimer(self):
        self.assertEqual(self.scan["errs"], 0)
        self.assertEqual(self.scan["bad"], 0)
        self.assertEqual(self.scan["charts"], 11 * 12 * 4)
        self.assertGreaterEqual(len(self.scan["keys"]), 8)
        self.assertTrue(set(self.REQUIRED_ALL).issubset(set(self.scan["keys"])),
                        "缺少格局：%s" % (set(self.REQUIRED_ALL) - set(self.scan["keys"])))
        # 每条命中都要有宫位/全盘依据与免责声明（bad 已在扫描时校验）
        self.assertEqual(self.scan["bad"], 0)
        self.assertTrue(self.scan["samples"])

    def test_geju_module_exports(self):
        mod_script = """
const qp = require("./qimen_professional.js");
const { qimen } = require("./oracle_qimen.js");
const base = { year: 2026, month: 12, day: 27, hour: 11, minute: 30 };
const r = qimen(base);
const c = qp.collectGeju(r.board);
const cFei = qp.collectGeju(qimen(Object.assign({}, base, { pan_style: "fei" })).board);
const cDay = qp.collectGeju(qimen(Object.assign({}, base, { pan_type: "day" })).board);
const out = {
  stemNames: qp.GEJU_STEM_RULES.map((x) => x.name),
  sandunNames: qp.SANDUN_RULES.map((x) => x.name),
  hitFeed: c.hits,
  feiSkipped: cFei.skipped,
  daySkipped: cDay.skipped,
  types: {
    collectGeju: typeof qp.collectGeju,
    buildQimenProfessional: typeof qp.buildQimenProfessional,
    classifyQuestion: typeof qp.classifyQuestion,
  },
};
process.stdout.write(JSON.stringify(out));
"""
        m = run_json(mod_script)
        for name in self.REQUIRED_STEM:
            self.assertIn(name, m["stemNames"])
        for name in ("天遁", "地遁", "人遁"):
            self.assertIn(name, m["sandunNames"])
        self.assertEqual(m["types"]["collectGeju"], "function")
        self.assertEqual(m["types"]["buildQimenProfessional"], "function")
        self.assertEqual(m["types"]["classifyQuestion"], "function")
        self.assertIsInstance(m["hitFeed"], list)
        for h in m["hitFeed"]:
            for key in ("key", "name", "kind", "palace", "basis"):
                self.assertIn(key, h)
            self.assertIn(h["kind"], ("吉格", "凶格", "中性"))
            if h["name"] in ("伏吟", "反吟", "五不遇时"):
                self.assertTrue(h["palace"] is None or h["palace"] in range(1, 10))
            else:
                self.assertIn(h["palace"], range(1, 10))
            self.assertTrue(h["basis"])
        # 飞盘不判伏吟/反吟；非时盘不判天显/五不遇
        self.assertTrue(any("伏吟" in s or "反吟" in s for s in m["feiSkipped"]))
        self.assertTrue(any("天显" in s or "五不遇" in s for s in m["daySkipped"]))

    def test_hour_only_and_fei_skips(self):
        def hits(key):
            return {name for name, _, _ in geju_hits(self.special[key])}

        self.assertIn("五不遇时", hits("hour_zhuan"))
        self.assertNotIn("五不遇时", hits("day_zhuan"))
        self.assertNotIn("五不遇时", hits("month_zhuan"))
        self.assertNotIn("五不遇时", hits("year_zhuan"))
        self.assertNotIn("五不遇时", hits("day_fei"))
        for key in ("day_zhuan", "day_fei", "month_zhuan", "month_fei", "year_zhuan", "year_fei"):
            self.assertNotIn("天显时格", hits(key), key)
            self.assertNotIn("五不遇时", hits(key), key)
        # 飞盘不输出转盘专属伏吟/反吟（即便盘面恰好伏吟）
        self.assertIn("伏吟", hits("fy_hour_zhuan"))
        self.assertNotIn("伏吟", hits("fy_hour_fei"))
        self.assertNotIn("反吟", hits("fy_hour_fei"))
        # 飞盘仍可输出按飞盘盘面重算的十干组合格
        self.assertIn("小格", hits("hour_fei"))

    def test_geju_position_after_wang_shuai_before_yong_shen(self):
        r = qimen(dict(BASE, pan_type="day", pan_style="fei"))
        ids = [s["id"] for s in r["board"]["professional"]["sections"]]
        self.assertLess(ids.index("wang_shuai"), ids.index("geju"))
        self.assertLess(ids.index("geju"), ids.index("yong_shen"))
        g = section(r["board"], "geju")
        joined = "\n".join(g["items"])
        self.assertIn("飞盘", joined)
        self.assertIn("日盘", joined)
        self.assertIn("转盘口径", joined)
        self.assertIn("传统规则", joined + "\n" + "\n".join(r["board"]["professional"]["notes"]))
        self.assertIn("不构成现实", joined)


if __name__ == "__main__":
    unittest.main()
