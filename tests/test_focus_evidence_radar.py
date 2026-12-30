# -*- coding: utf-8 -*-
"""定焦页「岗位证据覆盖（六项）」雷达：公式 / 状态 / 只读范围 / 接入 的护栏。

范围（隔离副本，合成 fixture；不读真实 data/、不写文件、不联网）：
- 四类权重轴：分子 = 本类 status∈{met,partial,missing} 且 match 为有限数值（0..1，含 0）的权重；
  分母 = 本类全部有效权重；unknown 留分母不进分子；无效 match 的条目留分母、算待核对。
- JD 引文轴 = jd_quote_verified === true 的条数 / N；个人引文轴 = evidence_verified === true 的条数 / N；
  N = 全部有效要求条数（四类与其它类别都算）。
- 旧格式整列缺失 → 不可用（不是 0）；无要求 → — 不适用；全 unknown → 0% 但带「尚未判定」解释。
- 六轴各自独立，不求和/不平均/不作匹配分；缺轴时不闭合、不补零、不跨缺轴连线。
- 无评估 → 短空态 + 只读去完整页链接（不画面积、不出数字）；错误独立可重试。
- 固定金标（fake-job-01 形状的合成 fixture）：71.4 / 66.7 / 100 / 100 / 100 / 66.7；不得出现 71.9 或 80。

实现是 ui/focus-app.js 的纯函数 computeEvidenceCoverage / covSegments / covSvg / covHTML /
covDetailsHTML，用 Node 直接 require 验证（不启动浏览器）；静态检查只读 ui/focus-app.js、
ui/focus.css。真实浏览器截图与竞态实测在预览材料里，不在本文件重复。
"""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    import jobkit_almanac as _jal  # noqa: E402
    NODE = _jal.locate_node()
except Exception:  # pragma: no cover - 环境问题只跳过 Node 用例
    NODE = None

UI = ROOT / "ui"
APP = UI / "focus-app.js"
CSS = UI / "focus.css"
HTML = UI / "focus.html"

SKIP_NO_NODE = unittest.skipUnless(NODE is not None, "本机没有可用的 Node 运行时（locate_node() is None）")

AXIS_ORDER = ["experience", "ability", "duty", "skill", "jd_quote", "evidence"]
GOLD_PCT = [71.4, 66.7, 100, 100, 100, 66.7]


def _req(rid, category, weight, status, match, jd=True, ev=True):
    return {
        "id": rid,
        "category": category,
        "weight": weight,
        "status": status,
        "match": match,
        "jd_quote_verified": jd,
        "evidence_verified": ev,
    }


def gold_requirements():
    """fake-job-01 形状的合成 fixture：六条要求、两类 unknown、两条引文未核到。"""
    return [
        _req("R1", "经验", 5, "met", 1.0),
        _req("R2", "能力", 4, "partial", 0.6),
        _req("R3", "职责", 4, "partial", 0.5),
        _req("R4", "技能", 3, "partial", 0.7),
        _req("R5", "经验", 2, "unknown", None, jd=True, ev=None),
        _req("R6", "能力", 2, "unknown", None, jd=True, ev=None),
    ]


def assessment(requirements=None, job_id="fake-job-01", **extra):
    data = {
        "job_id": job_id,
        "prototype_synthetic": True,
        "requirements": gold_requirements() if requirements is None else requirements,
    }
    data.update(extra)
    return data


def strip_tags(value):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", value)).strip()


def _media_block(css, header):
    """取出 `@media ... {` 的完整平衡花括号块（含头）。"""
    start = css.index(header)
    pos = css.index("{", start)
    depth = 0
    for i in range(pos, len(css)):
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
            if depth == 0:
                return css[start:i + 1]
    raise AssertionError("CSS 媒体查询花括号不平衡：" + header)


def _lin(c):
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _luminance(hex_color):
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _contrast(fg, bg):
    a, b = _luminance(fg), _luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def _blend_hex(rgb, alpha, bg_hex):
    h = bg_hex.lstrip("#")
    bg = [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    out = [round(alpha * rgb[i] + (1 - alpha) * bg[i]) for i in range(3)]
    return "#%02x%02x%02x" % tuple(out)


class _NodeCase(unittest.TestCase):
    """用 Node 直接 require ui/focus-app.js 的纯函数；stdin 传 JSON、stdout 收 JSON。"""

    maxDiff = None

    def _node(self, script, payload=None):
        if NODE is None:
            self.skipTest("本机没有可用的 Node 运行时")
        code = (
            "'use strict';\n"
            "const fs = require('fs');\n"
            "const app = require('./ui/focus-app.js');\n"
            "const input = JSON.parse(fs.readFileSync(0, 'utf8') || '{}');\n"
            "const out = (() => {\n" + script + "\n})();\n"
            "process.stdout.write(JSON.stringify(out));\n"
        )
        proc = subprocess.run(
            [NODE, "-e", code],
            cwd=str(ROOT),
            input=json.dumps(payload or {}),
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertEqual(
            proc.returncode, 0,
            "Node 执行 focus-app.js 失败：\nSTDOUT:\n" + (proc.stdout or "")[-1500:] + "\nSTDERR:\n" + (proc.stderr or "")[-2500:],
        )
        try:
            return json.loads(proc.stdout)
        except Exception as exc:  # pragma: no cover - 诊断输出
            self.fail("Node 输出不是合法 JSON：%r\n%s" % (exc, (proc.stdout or "")[-500:]))

    def _coverage(self, data):
        return self._node(
            "const c = app.computeEvidenceCoverage(input.assessment);"
            "const hasAxes = !!(c && c.axes && c.axes.length);"
            "return {state: c.state || '', reason: c.reason || '', valued: c.valued == null ? null : c.valued,"
            " total: c.total == null ? null : c.total, allIds: c.allIds || [], otherIds: c.otherIds || [],"
            " otherCount: c.otherCount == null ? 0 : c.otherCount, skipped: c.skipped || 0,"
            " axes: c.axes || [], segments: hasAxes ? app.covSegments(c) : [],"
            " svg: hasAxes ? app.covSvg(c) : '', details: hasAxes ? app.covDetailsHTML(c) : '',"
            " card: hasAxes ? app.covHTML(input.job || {id: 't'}, c, '/job/t', false).card : ''};",
            {"assessment": data, "job": {"id": "t"}},
        )


# ——————————————————————————————————————————————————————————————
# 1) 公式：六轴金标、分母保留、0 与无效值、严格 === true、旧格式整列缺失
# ——————————————————————————————————————————————————————————————
@SKIP_NO_NODE
class CoverageFormulaTests(_NodeCase):
    def test_golden_six_axes(self):
        out = self._coverage(assessment())
        self.assertEqual(out["state"], "ready")
        self.assertEqual(out["valued"], 6)
        self.assertEqual(out["total"], 6)
        self.assertEqual(out["allIds"], ["R1", "R2", "R3", "R4", "R5", "R6"])
        self.assertEqual(out["otherCount"], 0)
        self.assertEqual(out["skipped"], 0)
        axes = out["axes"]
        self.assertEqual([a["key"] for a in axes], AXIS_ORDER)
        self.assertEqual([a["label"] for a in axes], ["经验", "能力", "职责", "技能", "JD 引文", "个人引文"])
        self.assertEqual([a["pct"] for a in axes], GOLD_PCT)
        self.assertEqual([a["pctText"] for a in axes], ["71.4%", "66.7%", "100%", "100%", "100%", "66.7%"])
        self.assertEqual([a["valueText"] for a in axes], ["71.4%", "66.7%", "100%", "100%", "100%", "66.7%"])
        self.assertEqual(
            [(a["numerator"], a["denominator"]) for a in axes],
            [(5, 7), (4, 6), (4, 4), (3, 3), (6, 6), (4, 6)],
        )
        self.assertEqual([a["state"] for a in axes], ["value"] * 6)
        self.assertAlmostEqual(axes[0]["ratio"], 5 / 7, places=9)
        self.assertAlmostEqual(axes[1]["ratio"], 4 / 6, places=9)
        self.assertAlmostEqual(axes[5]["ratio"], 4 / 6, places=9)

        # 分子/分母/要求编号/缺失说明（键盘可读清单的正文）
        self.assertEqual(axes[0]["fracText"], "已判定 5 / 7 权重")
        self.assertEqual(axes[1]["fracText"], "已判定 4 / 6 权重")
        self.assertEqual(axes[2]["fracText"], "已判定 4 / 4 权重")
        self.assertEqual(axes[3]["fracText"], "已判定 3 / 3 权重")
        self.assertEqual(axes[4]["fracText"], "已核到 6 / 6 条")
        self.assertEqual(axes[5]["fracText"], "已核到 4 / 6 条")
        self.assertEqual(axes[0]["idsText"], "计入 R1；待核对 R5")
        self.assertEqual(axes[1]["idsText"], "计入 R2；待核对 R6")
        self.assertEqual(axes[2]["idsText"], "计入 R3；待核对 无")
        self.assertEqual(axes[3]["idsText"], "计入 R4；待核对 无")
        self.assertEqual(axes[4]["idsText"], "核到 R1、R2、R3、R4、R5、R6；未核到 无")
        self.assertEqual(axes[5]["idsText"], "核到 R1、R2、R3、R4；未核到 R5、R6")
        self.assertEqual(axes[0]["countedIds"], ["R1"])
        self.assertEqual(axes[0]["pendingIds"], ["R5"])
        self.assertEqual(axes[5]["countedIds"], ["R1", "R2", "R3", "R4"])
        self.assertEqual(axes[5]["pendingIds"], ["R5", "R6"])
        self.assertIn("R5 状态 unknown，尚未判定；保留在分母、不计入分子。", axes[0]["why"])
        self.assertIn("R5（null）、R6（null） 未核到原文（需 === true），保留在分母、不计入分子。", axes[5]["why"])

        # 金标不是右侧证据分 71.9，也不是旧示例的 80
        blob = out["svg"] + out["details"]
        self.assertIn("71.4%", out["svg"])
        self.assertIn("66.7%", out["svg"])
        self.assertNotIn("71.9", blob)
        self.assertNotIn("80%", blob)

    def test_unknown_stays_in_denominator_and_zero_match_counts_as_decided(self):
        reqs = [
            _req("R1", "经验", 3, "met", 0),          # match=0 是有限有效值：已判定
            _req("R2", "经验", 2, "missing", 0),      # missing 且 match=0：已判定，进分子(0)
            _req("R3", "经验", 2, "met", 1.5),        # match 越界：无效 → 待核对，留分母
            _req("R4", "经验", 1, "unknown", 0.8),    # unknown 即使带 match：仍未判定，留分母
            _req("R5", "经验", -2, "met", 1),         # 权重非法：不进分母
            _req("R6", "经验", "4", "met", 1),        # 权重非法（字符串）：不进分母
        ]
        out = self._coverage({"job_id": "t", "requirements": reqs})
        a = out["axes"][0]
        self.assertEqual(a["state"], "value")
        # 分子是「已判定条目的权重合计」：match=0 的 met/missing 仍算已判定 → 3+2=5 / 8
        self.assertEqual((a["numerator"], a["denominator"]), (5, 8))
        self.assertEqual(a["pct"], 62.5)
        self.assertEqual(a["valueText"], "62.5%")
        self.assertEqual(a["countedIds"], ["R1", "R2"])
        self.assertEqual(a["pendingIds"], ["R3", "R4"])
        self.assertIn("R3", a["why"])
        self.assertIn("R4", a["why"])
        self.assertIn("match", a["why"])
        # 有已判定条目 → 不加「尚无已判定」的软化说明
        self.assertNotIn("尚无已判定", a["why"])
        # 无效权重条目不进分母
        self.assertIn("未计入分母", a["why"])
        # 缺的类别不补零
        self.assertEqual(out["axes"][2]["state"], "na")
        self.assertEqual(out["axes"][3]["state"], "na")

    def test_zero_percent_with_decided_entry_is_not_softened(self):
        reqs = [
            _req("R1", "经验", 0, "met", 0),      # 有效权重 0 且已判定 → 计入分子(0)
            _req("R2", "经验", 3, "unknown", None),  # 留分母
        ]
        out = self._coverage({"job_id": "t", "requirements": reqs})
        a = out["axes"][0]
        self.assertEqual((a["numerator"], a["denominator"]), (0, 3))
        self.assertEqual(a["valueText"], "0%")
        self.assertEqual(a["countedIds"], ["R1"])
        self.assertEqual(a["pendingIds"], ["R2"])
        self.assertIn("R2", a["why"])
        self.assertNotIn("尚无已判定", a["why"])

    def test_unknown_keeps_denominator_for_decided_weight_axis(self):
        reqs = [
            _req("R1", "经验", 1, "met", 1.0),
            _req("R2", "经验", 3, "unknown", None),
        ]
        out = self._coverage({"job_id": "t", "requirements": reqs})
        a = out["axes"][0]
        self.assertEqual((a["numerator"], a["denominator"]), (1, 4))
        self.assertEqual(a["valueText"], "25%")
        self.assertEqual(a["fracText"], "已判定 1 / 4 权重")
        self.assertEqual(a["idsText"], "计入 R1；待核对 R2")

    def test_all_unknown_is_zero_percent_but_explained(self):
        reqs = gold_requirements()
        for r in reqs:
            r["status"] = "unknown"
            r["match"] = None
        out = self._coverage({"job_id": "t", "requirements": reqs})
        for i in range(4):
            a = out["axes"][i]
            self.assertEqual(a["state"], "value")
            self.assertEqual(a["pct"], 0)
            self.assertEqual(a["valueText"], "0%")
            self.assertEqual(a["countedIds"], [])
            self.assertTrue(a["denominator"] > 0)
            self.assertIn("当前 0% 只表示尚无已判定的要求，不代表能力为 0 分。", a["why"])
            self.assertIn("尚未判定", a["why"])
        # 引文轴独立于四类判定：只看 === true
        self.assertEqual((out["axes"][4]["numerator"], out["axes"][4]["denominator"]), (6, 6))
        self.assertEqual((out["axes"][5]["numerator"], out["axes"][5]["denominator"]), (4, 6))
        self.assertIn("0%", out["svg"])
        self.assertIn("尚无已判定", out["details"])

    def test_quote_axes_are_strict_true_over_all_rows(self):
        reqs = [
            _req("R1", "经验", 1, "met", 1.0, jd=True, ev=True),
            _req("R2", "经验", 1, "met", 1.0, jd=True, ev=True),
            _req("R3", "经验", 1, "unknown", None, jd=1, ev=True),        # 1 不算 JD；True 算个人
            _req("R4", "经验", 1, "unknown", None, jd="true", ev="true"),  # 字符串都不算
            _req("R5", "经验", 1, "unknown", None, jd=False, ev=False),
            {"id": "R6", "category": "经验", "weight": 1, "status": "unknown", "match": None},  # 字段缺失不算
        ]
        out = self._coverage({"job_id": "t", "requirements": reqs})
        jd, ev = out["axes"][4], out["axes"][5]
        self.assertEqual((jd["numerator"], jd["denominator"]), (2, 6))
        self.assertEqual(jd["pctText"], "33.3%")
        self.assertEqual(jd["idsText"], "核到 R1、R2；未核到 R3、R4、R5、R6")
        self.assertEqual((ev["numerator"], ev["denominator"]), (3, 6))
        self.assertEqual(ev["pctText"], "50%")
        self.assertEqual(ev["idsText"], "核到 R1、R2、R3；未核到 R4、R5、R6")
        # 分母是全部有效要求数（含其它类别）；缺列不在这里发生
        self.assertEqual(out["total"], 6)
        # 三行 unknown 仍在经验权重分母里
        self.assertEqual((out["axes"][0]["numerator"], out["axes"][0]["denominator"]), (2, 6))

    def test_other_categories_count_in_n_but_not_in_four_weight_axes(self):
        reqs = [
            _req("R1", "经验", 5, "met", 1.0),
            _req("R7", "其他", 1, "met", 1.0),
        ]
        out = self._coverage({"job_id": "t", "requirements": reqs})
        self.assertEqual(out["total"], 2)
        self.assertEqual(out["allIds"], ["R1", "R7"])
        self.assertEqual(out["otherCount"], 1)
        self.assertEqual(out["otherIds"], ["R7"])
        a = out["axes"][0]
        self.assertEqual((a["numerator"], a["denominator"]), (5, 5))
        self.assertEqual(a["pct"], 100)
        for i in (1, 2, 3):
            self.assertEqual(out["axes"][i]["state"], "na")
        # 引文轴：N 含其它类别
        self.assertEqual((out["axes"][4]["numerator"], out["axes"][4]["denominator"]), (2, 2))
        self.assertIn("其它类别 1 条（R7）", out["details"])
        self.assertIn("本次要求 N = 2 条（R1、R7）", out["details"])
        self.assertIn("其它类别计入 N，但不计入四类权重。", out["details"])

    def test_legacy_missing_columns_are_unavailable_not_zero(self):
        legacy = []
        for r in gold_requirements():
            r = dict(r)
            r.pop("category", None)
            r.pop("jd_quote_verified", None)
            r.pop("evidence_verified", None)
            legacy.append(r)
        out = self._coverage({"job_id": "t", "requirements": legacy})
        self.assertEqual(out["state"], "ready")
        self.assertEqual(out["valued"], 0)
        for a in out["axes"]:
            self.assertEqual(a["state"], "unavailable")
            self.assertEqual(a["valueText"], "不可用")
            self.assertIsNone(a["pct"])
            self.assertIn("旧格式", a["why"])
            self.assertIn("不按 0 计", a["why"])
        self.assertIn("没有 category 字段（旧格式）", out["axes"][0]["why"])
        self.assertIn("没有 jd_quote_verified 字段（旧格式）", out["axes"][4]["why"])
        self.assertIn("没有 evidence_verified 字段（旧格式）", out["axes"][5]["why"])
        self.assertEqual(out["svg"], "")
        self.assertNotIn("<svg", out["card"])                     # 不画面积
        self.assertIn("已有评估，但六项里没有可画的数值", out["card"])
        self.assertIn("不拿 0 代替", out["card"])
        self.assertNotIn("0%", out["card"])                       # 不出假 0
        self.assertIn('data-valued="0"', out["card"])
        self.assertIn("不可用", out["details"])
        self.assertIn("要求 R1、R2、R3、R4、R5、R6（未分类，旧格式）", out["details"])

    def test_single_missing_column_only_disables_that_axis(self):
        mixed = []
        for r in gold_requirements():
            r = dict(r)
            r.pop("jd_quote_verified", None)
            mixed.append(r)
        out = self._coverage({"job_id": "t", "requirements": mixed})
        self.assertEqual(out["axes"][0]["pct"], 71.4)
        self.assertEqual(out["axes"][4]["state"], "unavailable")
        self.assertEqual(out["axes"][5]["pct"], 66.7)
        self.assertEqual(out["valued"], 5)
        self.assertEqual(out["segments"], [{"closed": False, "indices": [5, 0, 1, 2, 3]}])
        svg = out["svg"]
        self.assertNotIn('<polygon class="fd-cov-area"', svg)   # 网格多边形不算；数据区不闭合
        self.assertIn('<polyline class="fd-cov-area is-open"', svg)
        self.assertIn("未绘制的轴：JD 引文（不可用）", svg)
        self.assertNotIn("未绘制的轴：经验", svg)


# ——————————————————————————————————————————————————————————————
# 2) 图形形状：缺轴不闭合、不跨缺轴连线；无值不画；文案状态
# ——————————————————————————————————————————————————————————————
@SKIP_NO_NODE
class CoverageShapeAndCopyTests(_NodeCase):
    def _mask_requirements(self):
        """保留 R1(经验)、R2(能力)、R5(经验)、R6(能力)，删除职责/技能，加一条其它类别 R7。"""
        gold = {r["id"]: r for r in gold_requirements()}
        reqs = [dict(gold[k]) for k in ("R1", "R2", "R5", "R6")]
        reqs.append(_req("R7", "其他", 1, "met", 1.0))
        return reqs

    def test_missing_axes_do_not_close_or_bridge(self):
        out = self._coverage({"job_id": "t", "requirements": self._mask_requirements()})
        self.assertEqual(out["state"], "ready")
        self.assertEqual(out["valued"], 4)
        self.assertEqual(out["total"], 5)
        self.assertEqual([a["key"] for a in out["axes"] if a["state"] == "na"], ["duty", "skill"])
        self.assertEqual(out["segments"], [{"closed": False, "indices": [4, 5, 0, 1]}])
        self.assertEqual([(a["numerator"], a["denominator"], a["valueText"]) for a in out["axes"][:2]],
                         [(5, 7, "71.4%"), (4, 6, "66.7%")])
        self.assertEqual(out["axes"][2]["valueText"], "— 不适用")
        self.assertEqual(out["axes"][3]["valueText"], "— 不适用")
        self.assertIsNone(out["axes"][2]["pct"])
        self.assertEqual((out["axes"][4]["numerator"], out["axes"][4]["denominator"]), (5, 5))
        self.assertEqual((out["axes"][5]["numerator"], out["axes"][5]["denominator"]), (3, 5))
        self.assertEqual(out["axes"][5]["valueText"], "60%")

        svg = out["svg"]
        self.assertNotIn('<polygon class="fd-cov-area"', svg)    # 缺轴绝不闭合（网格多边形不算）
        self.assertEqual(svg.count('<polyline class="fd-cov-area is-open"'), 1)
        self.assertEqual(svg.count('class="fd-cov-dot"'), 4)    # 只给 4 个有效轴画点
        self.assertEqual(svg.count('<g class="fd-cov-axis"'), 6)  # 六轴标签都在
        plot = re.search(r'<g class="fd-cov-plot"[^>]*>(.*?)</g>', svg, re.S).group(1)
        self.assertIn('<polyline class="fd-cov-area is-open"', plot)
        self.assertNotIn("<polygon", plot)
        self.assertIn('data-axis="duty" data-axis-state="na"', svg)
        self.assertIn("— 不适用", svg)

        desc = re.search(r'<desc id="fd-cov-svg-d">(.*?)</desc>', svg, re.S).group(1)
        for needle in [
            "岗位证据覆盖（六项）",
            "经验 71.4%（已判定 5 / 7 权重）",
            "能力 66.7%（已判定 4 / 6 权重）",
            "职责 — 不适用（不画数值）",
            "技能 — 不适用（不画数值）",
            "JD 引文 100%（已核到 5 / 5 条）",
            "个人引文 60%（已核到 3 / 5 条）",
            "未绘制的轴：职责（— 不适用）、技能（— 不适用）",
            "缺轴断开留白，不补零、不闭合。",
            "覆盖≠匹配，「已判定不满足」也算已判定；六轴算法不同，不求和不平均、不按面积排名。",
        ]:
            self.assertIn(needle, desc)

        card = out["details"]
        self.assertIn("六项覆盖明细", card)
        self.assertIn("tabindex=\"0\" role=\"list\"", card)
        self.assertEqual(card.count('class="fd-cov-item"'), 6)
        self.assertEqual(card.count('data-axis-state="na"'), 2)
        self.assertIn("本次要求 N = 5 条（R1、R2、R5、R6、R7）；其它类别 1 条（R7）。", card)
        self.assertIn("本类没有要求，不适用", card)
        self.assertIn("本类没有要求，分母为 0；不按 0% 计。", card)
        self.assertIn("计入 R1；待核对 R5", card)
        self.assertIn("已判定 5 / 7 权重", card)
        self.assertIn("已判定 4 / 6 权重", card)
        self.assertIn('data-valued="4"', out["card"])
        self.assertIn("<svg", out["card"])
        # 缺轴不补零：不能出现独立的 0%（"100%" 里的子串不算）
        self.assertIsNone(re.search(r"(?<![\d.])0%", out["card"]))

    def test_cov_segments_never_bridge_missing_axes_for_every_mask(self):
        rows = self._node(
            "const out = [];"
            "for (let mask = 0; mask < 64; mask += 1) {"
            "  const axes = [];"
            "  for (let i = 0; i < 6; i += 1) axes.push({state: ((mask >> i) & 1) ? 'value' : 'na'});"
            "  out.push({mask: mask, segments: app.covSegments({axes: axes})});"
            "}"
            "return out;"
        )
        self.assertEqual(len(rows), 64)
        for row in rows:
            mask, segs = row["mask"], row["segments"]
            valid = [i for i in range(6) if (mask >> i) & 1]
            if not valid:
                self.assertEqual(segs, [], "无有效轴不应画任何线")
                continue
            if len(valid) == 6:
                self.assertEqual(segs, [{"closed": True, "indices": [0, 1, 2, 3, 4, 5]}])
                continue
            self.assertTrue(segs)
            flat = [i for s in segs for i in s["indices"]]
            self.assertEqual(sorted(flat), sorted(valid), "有效轴必须各出现一次")
            self.assertEqual(len(flat), len(set(flat)))
            for seg in segs:
                self.assertFalse(seg["closed"], "缺轴时任何一段都不能闭合")
                idx = seg["indices"]
                for a, b in zip(idx, idx[1:]):
                    self.assertEqual((b - a) % 6, 1, "同一段只能连循环相邻的轴：%r" % (segs,))
                self.assertNotIn((idx[0] - 1) % 6, valid, "段首外侧应是缺轴，不能接到另一段")
                self.assertNotIn((idx[-1] + 1) % 6, valid, "段尾外侧应是缺轴，不能接到另一段")

    def test_two_isolated_axes_draw_dots_only_without_line(self):
        out = self._coverage({"job_id": "t", "requirements": self._mask_requirements()})
        # 直接改一份副本：只留 经验 与 JD 引文 两个不相邻的有效轴
        res = self._node(
            "const c = app.computeEvidenceCoverage(input.assessment);"
            "const a = c.axes;"
            "['ability','duty','skill','evidence'].forEach(function (key) {"
            "  const x = a.filter(function (y) { return y.key === key; })[0];"
            "  x.state = 'na'; x.pct = null; x.ratio = null; x.valueText = '— 不适用';"
            "});"
            "c.valued = 2;"
            "return {segments: app.covSegments(c), svg: app.covSvg(c)};",
            {"assessment": {"job_id": "t", "requirements": self._mask_requirements()}},
        )
        self.assertEqual(res["segments"], [{"closed": False, "indices": [4]}, {"closed": False, "indices": [0]}])
        svg = res["svg"]
        plot = re.search(r'<g class="fd-cov-plot"[^>]*>(.*?)</g>', svg, re.S).group(1)
        self.assertNotIn("<polyline", plot)
        self.assertNotIn("<polygon", plot)
        self.assertEqual(plot.count('class="fd-cov-dot"'), 2)

    def test_full_six_axes_close_polygon_and_announce_it(self):
        out = self._coverage(assessment())
        svg = out["svg"]
        self.assertEqual(svg.count('<polygon class="fd-cov-area"'), 1)
        self.assertNotIn("is-open", svg)
        self.assertEqual(svg.count('class="fd-cov-dot"'), 6)
        self.assertIn("六轴均有数值，多边形闭合。", svg)
        self.assertNotIn("未绘制的轴", svg)
        self.assertIn('role="img" aria-labelledby="fd-cov-svg-t fd-cov-svg-d"', svg)
        self.assertIn('<title id="fd-cov-svg-t">岗位证据覆盖（六项）雷达图</title>', svg)
        self.assertIn('data-axis-state="value"', svg)

    def test_empty_requirements_are_not_applicable_not_zero(self):
        out = self._coverage({"job_id": "t", "requirements": []})
        self.assertEqual(out["state"], "empty")
        self.assertEqual(out["valued"], 0)
        self.assertEqual(out["total"], 0)
        for a in out["axes"]:
            self.assertEqual(a["state"], "na")
            self.assertEqual(a["valueText"], "— 不适用")
            self.assertIsNone(a["pct"])
            self.assertIn("没有逐条要求", a["why"])
            self.assertIn("不按 0% 计", a["why"])
        self.assertEqual(out["segments"], [])
        self.assertEqual(out["svg"], "")
        self.assertNotIn("<svg", out["card"])
        self.assertIn("六项均为「— 不适用」；不画图、不补零。", out["card"])
        self.assertNotIn("%", out["card"])
        self.assertIn("本次要求 N = 0 条；其它类别 0 条", out["details"])
        self.assertNotIn('data-axis-state="value"', out["details"])
        self.assertEqual(out["details"].count('data-axis-state="na"'), 6)

    def test_damaged_record_does_not_zero(self):
        out = self._coverage({"job_id": "t", "requirements": "bad"})
        self.assertEqual(out["state"], "damaged")
        self.assertIn("requirements", out["reason"])
        self.assertEqual(out["svg"], "")
        res = self._node(
            "const c = app.computeEvidenceCoverage(input.assessment);"
            "const h = app.covHTML(input.job, c, '/job/fake-job-01', false);"
            "return {state: c.state, card: h.card, details: h.details};",
            {"assessment": {"job_id": "t", "requirements": "bad"}, "job": {"id": "fake-job-01"}},
        )
        self.assertEqual(res["state"], "damaged")
        self.assertIn("资料不足", res["card"])
        self.assertIn("不按 0 计、不画图、不补零", res["card"])
        self.assertNotIn("<svg", res["card"])
        self.assertNotIn("0%", res["card"])
        self.assertEqual(res["details"], "")
        self.assertIn('data-cov-state="damaged"', res["card"])

    def test_no_assessment_error_loading_cards(self):
        cases = {
            "none": {"state": "none", "axes": [], "valued": 0},
            "error": {"state": "error", "reason": "示例读取失败", "axes": [], "valued": 0},
            "loading": {"state": "loading", "axes": [], "valued": 0},
        }
        res = self._node(
            "const out = {};"
            "out.none = app.covHTML(input.job, {state: 'none', axes: [], valued: 0}, '/job/fake-job-02', true);"
            "out.nonePlain = app.covHTML(input.job, {state: 'none', axes: [], valued: 0}, '/job/fake-job-02', false);"
            "out.error = app.covHTML(input.job, {state: 'error', reason: '示例读取失败', axes: [], valued: 0}, '/job/fake-job-02', true);"
            "out.loading = app.covHTML(input.job, {state: 'loading', axes: [], valued: 0}, '/job/fake-job-02', true);"
            "return out;",
            {"job": {"id": "fake-job-02"}},
        )
        none = res["none"]
        text = strip_tags(none["card"])
        self.assertIn("岗位证据覆盖（六项）", text)
        self.assertIn("尚无岗位证据评估", text)
        self.assertIn("不画覆盖率、不显示数字", text)
        self.assertIn("在完整页查看（只读）", text)
        self.assertIn('href="/job/fake-job-02"', none["card"])
        self.assertIn('data-cov-state="none"', none["card"])
        self.assertNotIn("<svg", none["card"])
        self.assertNotIn("%", text)                       # 不出任何数字/百分比
        self.assertNotIn("data-evidence-retry", none["card"])
        self.assertEqual(none["details"], "")
        self.assertIn("示例数据", none["card"])           # 合成 fixture 的数据标记
        self.assertIn("示例数据", res["error"]["card"])
        self.assertIn("示例数据", res["loading"]["card"])
        self.assertNotIn("示例数据", res["nonePlain"]["card"])
        self.assertNotIn("合成", none["card"] + res["error"]["card"] + res["loading"]["card"])

        err = res["error"]
        etext = strip_tags(err["card"])
        self.assertIn("证据暂时没有读出来", etext)
        self.assertIn("这不代表这一岗没有评估", etext)
        self.assertIn("本页没有写入任何记录", etext)
        self.assertIn("示例读取失败", etext)
        self.assertIn("重新读取证据", etext)
        self.assertIn("data-evidence-retry", err["card"])
        self.assertIn('data-cov-state="error"', err["card"])
        self.assertIn('href="/job/fake-job-02"', err["card"])
        self.assertNotIn("<svg", err["card"])
        self.assertNotIn("%", etext)
        self.assertEqual(err["details"], "")

        loading = res["loading"]
        self.assertIn('data-cov-state="loading"', loading["card"])
        self.assertIn('aria-busy="true"', loading["card"])
        self.assertIn('role="status"', loading["card"])
        self.assertIn("正在读取这一岗的六项覆盖…", loading["card"])
        self.assertNotIn("<svg", loading["card"])
        self.assertNotIn("data-evidence-retry", loading["card"])
        self.assertNotIn("href=", loading["card"])
        self.assertEqual(loading["details"], "")


# ——————————————————————————————————————————————————————————————
# 3) job_id 校验与返回格式（纯函数）
# ——————————————————————————————————————————————————————————————
@SKIP_NO_NODE
class CoverageGuardHelpersTests(_NodeCase):
    def _helpers(self, cases):
        return self._node(
            "const out = {};"
            "out.payload = input.payload.map(function (d) { return app.evidencePayloadOK(d); });"
            "out.match = input.match.map(function (p) { return app.evidenceMatchesJob(p.data, p.jobId); });"
            "out.errorText = app.evidenceErrorText(input.errObj);"
            "out.errorFallback = app.evidenceErrorText(null);"
            "out.mismatchText = app.evidenceMismatchText();"
            "return out;",
            {
                "payload": cases["payload"],
                "match": cases["match"],
                "errObj": {"assessment_error": "x"},
            },
        )

    def test_payload_and_job_id_guards(self):
        good = {"ok": True, "job": {"id": "fake-job-01"}, "assessment": {"job_id": "fake-job-01"}}
        res = self._helpers({
            "payload": [
                good,
                {"ok": True, "assessment": None},
                {"ok": False, "error": "找不到岗位"},
                {"assessment_error": "读取失败"},
                {"assessment_error": "", "assessment": {"job_id": "fake-job-01"}},
                None,
                "oops",
            ],
            "match": [
                {"data": good, "jobId": "fake-job-01"},
                {"data": {"assessment": {"job_id": "fake-job-01"}}, "jobId": "fake-job-01"},
                {"data": {"assessment": {"job_id": "fake-job-02"}}, "jobId": "fake-job-01"},
                {"data": {"assessment": {"job_id": "fake-job-01"}}, "jobId": "fake-job-02"},
                {"data": {"job": {"id": "fake-job-02"}, "assessment": None}, "jobId": "fake-job-01"},
                {"data": {"assessment": {"job_id": "fake-job-01"}}},
                {"data": {"job": {"id": "fake-job-01"}}, "jobId": "fake-job-01"},
                {"data": {"assessment": {}}, "jobId": "fake-job-01"},
                {"data": None, "jobId": "fake-job-01"},
                {"data": {"assessment": None}, "jobId": "fake-job-01"},
            ],
        })
        self.assertEqual(res["payload"], [True, True, False, False, True, False, False])
        self.assertEqual(
            res["match"],
            [True, True, False, False, False, False, True, False, False, True],
        )
        self.assertEqual(res["errorText"], "x")
        self.assertIn("assessment", res["errorFallback"])
        self.assertIn("job_id", res["mismatchText"])
        self.assertIn("串岗", res["mismatchText"])


# ——————————————————————————————————————————————————————————————
# 4) 静态接入：只读 GET、切岗清理、过期响应丢弃、重试、不触评估/写入
# ——————————————————————————————————————————————————————————————
class CoverageWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = APP.read_text(encoding="utf-8")
        cls.css = CSS.read_text(encoding="utf-8")
        cls.html = HTML.read_text(encoding="utf-8")

    def _hero(self):
        start = self.js.index("var hero = '<article class=\"fd-hero-card\"")
        end = self.js.index("els.center.innerHTML = hero", start)
        return self.js[start:end]

    def test_radar_sits_between_title_and_details_in_hero(self):
        hero = self._hero()
        self.assertIn('<div class="fd-ident-row">', hero)
        self.assertIn('<div class="fd-ident-col">', hero)
        self.assertIn('id="fd-job-title"', hero)
        self.assertLess(hero.index('id="fd-job-title"'), hero.index("cov.card"))
        self.assertLess(hero.index("cov.card"), hero.index("cov.details"))
        self.assertLess(hero.index("cov.details"), hero.index("briefHTML(job, summary, jobHref)"))
        self.assertIn("var cov = covHTML(job, coverage, jobHref, covSynthetic);", self.js)
        self.assertIn("return { card: card, details: covDetailsHTML(coverage) };", self.js)
        self.assertIn("var covSynthetic = isSynthetic || /^fake-job-/.test(String(job.id || ''));", self.js)

    def test_six_axis_labels_fractions_ids_missing_copy_present(self):
        for label in ("经验", "能力", "职责", "技能", "JD 引文", "个人引文"):
            self.assertIn(label, self.js)
        self.assertIn("岗位证据覆盖（六项）", self.js)
        self.assertIn("六项覆盖明细", self.js)
        self.assertIn("分子 / 分母 · 要求编号 · 缺失说明", self.js)
        self.assertIn('tabindex="0" role="list"', self.js)
        self.assertIn("aria-labelledby=\"fd-cov-svg-t fd-cov-svg-d\"", self.js)
        self.assertIn("岗位证据覆盖（六项）雷达图", self.js)
        for phrase in (
            "— 不适用", "不可用", "资料不足", "尚无岗位证据评估", "证据暂时没有读出来",
            "正在读取这一岗的六项覆盖…", "重新读取证据", "在完整页查看（只读）",
            "覆盖≠匹配", "不求和不平均、不按面积排名", "不补零、不闭合", "保留在分母、不计入分子",
        ):
            self.assertIn(phrase, self.js)

    def test_switch_clears_previous_evidence_and_stale_responses_are_dropped(self):
        js = self.js
        # 切岗（点击列表 / 地址变化）立即清掉上一岗的评估与错误，显示加载态
        select_start = js.index("function selectJob(")
        select_end = js.index("\n  function ", select_start + 10)
        select_body = js[select_start:select_end]
        for needle in ("state.selectedId = id", "state.assessment = null", "state.evidenceError = ''", "state.evidenceLoading = true"):
            self.assertIn(needle, select_body)
        self.assertLess(select_body.index("state.assessment = null"), select_body.index("renderQueues()"))
        self.assertLess(select_body.index("state.assessment = null"), select_body.index("renderSkeleton()"))
        # loadJob 进入即清空旧评估，并让所有旧请求序号作废
        lj_start = js.index("function loadJob(")
        lj_end = js.index("\n  function ", lj_start + 10)
        lj = js[lj_start:lj_end]
        self.assertIn("var seq = ++state.requestSeq;", lj)
        self.assertIn("state.assessment = null;", lj)
        self.assertIn("state.evidenceLoading = true;", lj)
        self.assertIn("if (seq !== state.requestSeq) { return; }", lj)
        self.assertIn("evidenceMatchesJob(evidence.data, id)", lj)
        # loadEvidence（重试/刷新）只在序号与选中岗位都没变时落地
        le_start = js.index("function loadEvidence(")
        le_end = js.index("\n  function ", le_start + 10)
        le = js[le_start:le_end]
        self.assertIn("var seq = state.requestSeq;", le)
        self.assertIn("state.evidenceError = '';", le)
        self.assertIn("state.evidenceLoading = true;", le)
        self.assertIn("state.assessment = null;", le)
        self.assertGreaterEqual(le.count("if (seq !== state.requestSeq || state.selectedId !== id) { return; }"), 2)
        self.assertIn("evidenceMatchesJob(data, id)", le)
        self.assertIn("evidencePayloadOK(data)", le)

    def test_retry_wiring_is_independent_and_reloads_only_evidence(self):
        # 绑定点：列表区与右侧栏都把点击 [data-evidence-retry] 交给 loadEvidence()
        self.assertIn("var evidenceRetry = event.target.closest('[data-evidence-retry]');", self.js)
        self.assertIn("if (evidenceRetry) {\n          loadEvidence();", self.js)
        le_start = self.js.index("function loadEvidence(")
        le_end = self.js.index("\n  function ", le_start + 10)
        le = self.js[le_start:le_end]
        self.assertEqual(le.count("fetchJSON("), 1)
        self.assertIn("fetchJSON('/api/evidence?job=' + encodeURIComponent(id))", le)
        # 重试不触发评估、不写库、不改选中岗位
        self.assertNotIn("selectedId =", le)
        self.assertNotIn("/api/jobs", le)

    def test_read_only_scope_get_only_three_endpoints_and_no_write_api(self):
        js = self.js
        self.assertEqual(js.count("fetch("), 1)
        fetch_fn = js[js.index("function fetchJSON(url)"):js.index("function loadEvidence()")]
        self.assertIn("fetch(url, { headers: { 'Accept': 'application/json' }, cache: 'no-store' })", fetch_fn)
        self.assertNotIn("method", fetch_fn)
        self.assertNotIn("body:", fetch_fn)
        calls = sorted(set(re.findall(r"fetchJSON\('([^']+)'", js)))
        self.assertEqual(calls, ["/api/evidence?job=", "/api/jobs", "/api/jobs/"])
        for forbidden in (
            "XMLHttpRequest", "sendBeacon", "WebSocket", "EventSource", "localStorage",
            "sessionStorage", "document.cookie", "method:", "/api/evaluate", "/api/assess",
            "/api/jobs/evaluate", "api/evidence/write",
        ):
            self.assertNotIn(forbidden, js)
        self.assertEqual(js.count("/api/evidence?job="), 2)  # loadEvidence + loadJob
        self.assertIn("encodeURIComponent(id)", js)

    def test_static_copy_uses_synthetic_data_marker_not_prototype_words(self):
        for word in ("原型", "合成", "正式版", "PROTOTYPE NOTE", "原型预览"):
            self.assertNotIn(word, self.js, "focus-app.js 不应出现禁用词：%s" % word)
            self.assertNotIn(word, self.css, "focus.css 不应出现禁用词：%s" % word)
            self.assertNotIn(word, self.html, "focus.html 不应出现禁用词：%s" % word)
        self.assertIn("示例数据", self.js)
        # 数据标记只跟数据条件：评估自报 prototype_synthetic 或隔离样例库的 fake-job-*
        self.assertIn("var covSynthetic = isSynthetic || /^fake-job-/.test(String(job.id || ''));", self.js)


# ——————————————————————————————————————————————————————————————
# 5) 样式：标题右侧、1100/700 换行到标题下、手机紧凑、不截断、对比度
# ——————————————————————————————————————————————————————————————
class CoverageStyleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = CSS.read_text(encoding="utf-8")

    def test_desktop_flex_row_beside_title_and_wrap_below_1100(self):
        css = self.css
        self.assertIn(".fd-ident-row { display: flex; align-items: flex-start; gap: 14px; }", css)
        self.assertIn(".fd-cov { flex: 0 0 236px;", css)
        b1100 = _media_block(css, "@media (max-width: 1100px)")
        self.assertIn(".fd-ident-row { flex-wrap: wrap; gap: 12px; }", b1100)
        self.assertIn(".fd-ident-col { flex-basis: 100%; }", b1100)
        self.assertIn(".fd-cov { flex: 1 1 100%; width: 100%;", b1100)
        # 1101–1270 的窄桌面：雷达再收窄，标题字号同步下降，避免挤出单字行
        b1270 = _media_block(css, "@media (max-width: 1270px) and (min-width: 1101px)")
        self.assertIn(".fd-cov { flex-basis: 188px;", b1270)
        self.assertIn(".fd-job-title { font-size: 24px; line-height: 1.3; }", b1270)
        # 1401–1409 标题列仅约 307–311px：44px 会折成三行，这 9px 内沿用 36px（1410 起才回到 44px）
        b1409 = _media_block(css, "@media (max-width: 1409px) and (min-width: 1401px)")
        self.assertIn(".fd-job-title { font-size: clamp(28px, 2.7vw, 36px); }", b1409)
        base = re.search(r"\.fd-job-title \{[^}]*\}", css).group(0)
        self.assertIn("font-size: clamp(32px, 3.3vw, 44px)", base)

    def test_narrow_and_mobile_layout_is_compact_and_stacked(self):
        b700 = _media_block(self.css, "@media (max-width: 700px)")
        self.assertIn(".fd-cov { padding: 9px 11px 8px; }", b700)
        self.assertIn(".fd-cov-body { display: flex; align-items: center; gap: 10px; }", b700)
        self.assertIn(".fd-cov-figure { width: 168px; flex: 0 0 168px; }", b700)
        self.assertIn(".fd-cov-figure svg { max-width: 168px; }", b700)
        self.assertIn(".fd-cov-list { grid-template-columns: 1fr; column-gap: 0; }", b700)
        b370 = _media_block(self.css, "@media (max-width: 370px)")
        self.assertIn(".fd-cov-body { display: block; }", b370)
        self.assertIn(".fd-cov-figure { width: 100%; flex-basis: auto; }", b370)

    def test_title_not_balanced_and_labels_not_clipped(self):
        title = re.search(r"\.fd-job-title \{[^}]*\}", self.css).group(0)
        self.assertIn("text-wrap: wrap", title)
        self.assertIn("overflow-wrap: anywhere", title)
        self.assertNotIn("balance", title)
        cov = re.search(r"\.fd-cov \{[^}]*\}", self.css).group(0)
        self.assertNotIn("ellipsis", cov)
        self.assertNotIn("nowrap", cov)
        title_cov = re.search(r"\.fd-cov-title \{[^}]*\}", self.css).group(0)
        self.assertNotIn("nowrap", title_cov)
        self.assertNotIn("ellipsis", title_cov)
        # 悬停/聚焦都有可见描边，清单可聚焦，链接键盘可达
        self.assertIn(".fd-cov-link:focus-visible, .fd-cov-retry:focus-visible, .fd-cov-list:focus-visible", self.css)
        self.assertNotIn("overflow: hidden", re.search(r"\.fd-cov-figure[^{]*\{[^}]*\}", self.css).group(0))
        # 缺失态不只靠颜色：文字值 + 字重（700）+ data-axis-state 钩子
        self.assertIn('.fd-cov-axis[data-axis-state="na"] .fd-cov-axis-value', self.css)
        self.assertIn("font-weight: 700", self.css)

    def test_key_text_contrast_meets_wcag_aa(self):
        card_bg = "#f7f5ec"
        details_bg = "#fbf8ef"
        detail_bg = _blend_hex((255, 253, 248), 0.7, card_bg)
        pairs = [
            ("标题 #1c3f33 / 卡底", "#1c3f33", card_bg, 7.0),
            ("说明 #4f6258 / 卡底", "#4f6258", card_bg, 4.5),
            ("链接 #1f5344 / 卡底", "#1f5344", card_bg, 4.5),
            ("状态正文 #3d554a / 卡底", "#3d554a", card_bg, 4.5),
            ("错误原因 #6b4a2c / 浅底", "#6b4a2c", detail_bg, 4.5),
            ("重试 #fffaf0 / #144b3d", "#fffaf0", "#144b3d", 4.5),
            ("轴名 #23443a / 卡底", "#23443a", card_bg, 4.5),
            ("轴值 #2f5347 / 卡底", "#2f5347", card_bg, 4.5),
            ("缺失轴值 #7a4a22 / 卡底", "#7a4a22", card_bg, 4.5),
            ("面积描边 #185548 / 卡底", "#185548", card_bg, 4.5),
            ("明细值 #144b3d / 明细底", "#144b3d", details_bg, 4.5),
            ("明细名 #26483a / 明细底", "#26483a", details_bg, 4.5),
            ("明细分数 #294a3d / 明细底", "#294a3d", details_bg, 4.5),
            ("明细编号 #4f6258 / 明细底", "#4f6258", details_bg, 4.5),
            ("明细标签 #6d6451 / 明细底", "#6d6451", details_bg, 4.5),
        ]
        for name, fg, bg, floor in pairs:
            ratio = _contrast(fg, bg)
            self.assertGreaterEqual(ratio, floor, "%s 对比度 %.2f 低于 %.1f" % (name, ratio, floor))
        for color in ("#1c3f33", "#4f6258", "#1f5344", "#3d554a",
                      "#6b4a2c", "#fffaf0", "#144b3d", "#23443a", "#2f5347", "#7a4a22",
                      "#185548", "#26483a", "#294a3d", "#6d6451", "#f7f5ec", "#fbf8ef"):
            self.assertIn(color, self.css, "颜色 %s 应在 focus.css 里" % color)


if __name__ == "__main__":
    unittest.main(verbosity=2)
