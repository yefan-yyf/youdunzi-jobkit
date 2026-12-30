# -*- coding: utf-8 -*-
"""本轮四模块升级的 UI 静态回归：新增控件、提交字段与盘面展示。"""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
ORACLE_JS = (ROOT / "ui" / "oracle.js").read_text(encoding="utf-8")


class OracleUpgradeUiTests(unittest.TestCase):
    def test_bazi_transit_controls_exist(self):
        for ident in ("ox-bazi-transit-year", "ox-bazi-transit-month",
                      "ox-bazi-liuri-start", "ox-bazi-liuri-days"):
            self.assertIn(ident, ORACLE_JS, ident)
        self.assertIn("流年（可选，公历 1900–2100）", ORACLE_JS)
        self.assertIn("流月（可选，需先填流年）", ORACLE_JS)
        self.assertIn("流日区间（可选，起始日期需先填流年）", ORACLE_JS)
        self.assertIn("排流月 / 流日需先填写流年", ORACLE_JS)
        # 字段名与后端白名单一致。
        for key in ("transit_year", "transit_month", "liuri_start", "liuri_days"):
            self.assertIn(key, ORACLE_JS, key)

    def test_ziwei_school_and_target_year_controls_exist(self):
        self.assertIn("ox-ziwei-school", ORACLE_JS)
        self.assertIn("ox-ziwei-target-year", ORACLE_JS)
        self.assertIn("中州派四化（戊科太阳、庚科天府、壬科天府）", ORACLE_JS)
        self.assertIn("河洛四化（默认，含飞星自化）", ORACLE_JS)
        # 默认河洛不显式传 school，只有选非默认时才带上。
        self.assertIn("if (zwSchool.value && zwSchool.value !== 'heluo') input.school = zwSchool.value;", ORACLE_JS)
        self.assertIn("input.target_year = tyv;", ORACLE_JS)
        self.assertIn("运限叠宫把大限与流年命宫叠到本命十二宫上", ORACLE_JS)

    def test_qimen_pan_controls_exist_and_only_non_defaults_are_sent(self):
        for ident in ("ox-qimen-pan-type", "ox-qimen-pan-style"):
            self.assertIn(ident, ORACLE_JS, ident)
        for label in ("时盘（默认，按当值时辰起局）", "日盘（按日柱当值干支起局）",
                      "月盘（按月柱当值干支起局）", "年盘（按年柱当值干支起局）",
                      "转盘（默认）", "飞盘（九星八门奇仪飞布）"):
            self.assertIn(label, ORACLE_JS, label)
        self.assertIn("if (ptsel.value && ptsel.value !== 'hour') qinput.pan_type = ptsel.value;", ORACLE_JS)
        self.assertIn("if (pssel.value && pssel.value !== 'zhuan') qinput.pan_style = pssel.value;", ORACLE_JS)
        self.assertIn("qinput", ORACLE_JS)

    def test_board_renders_new_pan_fields_and_ziwei_algorithm(self):
        self.assertIn("function qimenPanTypeLabel(board)", ORACLE_JS)
        self.assertIn("function qimenPanStyleLabel(board)", ORACLE_JS)
        self.assertIn("盘种", ORACLE_JS)
        self.assertIn("盘式", ORACLE_JS)
        self.assertIn("当值干支", ORACLE_JS)
        self.assertIn("排盘口径", ORACLE_JS)
        # professional 所有节（含六爻应期候选、八字岁运、紫微运限、奇门格局）走通用渲染。
        self.assertIn("data-prof-section", ORACLE_JS)
        self.assertIn("function renderProfessional(", ORACLE_JS)

    def test_ziwei_chart_is_clickable_four_by_four(self):
        # 紫微方盘：十二宫固定在地支位（巳在左上、亥在右下），中宫放命盘信息或选中宫位详情。
        for ident in ("ox-zchart", "ox-zchart-wrap", "ox-zcenter", "is-selected",
                      "is-related", "三方四正", "返回命盘", "data-branch",
                      "addEventListener('click'", "'巳': [1, 1]", "'亥': [4, 4]"):
            self.assertIn(ident, ORACLE_JS, ident)
        css = (ROOT / "ui" / "oracle.css").read_text(encoding="utf-8")
        for selector in (".ox-zchart", ".ox-zcenter", ".ox-zcell.is-selected", ".ox-zcell.is-related"):
            self.assertIn(selector, css, selector)
        self.assertIn("grid-template-columns: repeat(4, minmax(0, 1fr))", css)

    def test_bazi_pillars_are_clickable_and_show_relations(self):
        # 八字四柱卡：点击柱卡显示该柱完整信息与柱间关系，再点已选柱或“返回命盘”回总览。
        for ident in ("ox-bchart", "ox-bpillar", "data-pillar", "aria-pressed",
                      "ox-bchar", "ox-bw-", "ox-bhide", "ox-bdetail",
                      "与其他三柱的柱间关系", "天干五合", "六冲", "六害", "相刑",
                      "返回命盘", "if (selectedKey === key) renderOverview();",
                      "else renderDetail(key, label, pobj);"):
            self.assertIn(ident, ORACLE_JS, ident)
        for key in ("year", "month", "day", "time"):
            self.assertIn("'%s'" % key, ORACLE_JS, key)
        css = (ROOT / "ui" / "oracle.css").read_text(encoding="utf-8")
        for selector in (".ox-bchart", ".ox-bpillar", ".ox-bpillar.is-selected",
                         ".ox-bchar", ".ox-bw-mu", ".ox-bhide",
                         ".ox-bdetail", ".ox-binfo-grid", ".ox-brel"):
            self.assertIn(selector, css, selector)

    def test_no_new_auto_ai_or_network_calls(self):
        self.assertNotIn("enabled: on", ORACLE_JS)
        self.assertEqual(len(re.findall(r"apiWrite\('POST', '/readings/' \+ id \+ '/ai', \{ enabled: true \}\)", ORACLE_JS)), 1)

    def test_new_controls_placed_before_ask_fields(self):
        ziwei_block = ORACLE_JS.index("ox-ziwei-school")
        bazi_block = ORACLE_JS.index("ox-bazi-transit-year")
        qimen_block = ORACLE_JS.index("ox-qimen-pan-type")
        self.assertLess(bazi_block, ORACLE_JS.index("n.appendChild(makeAskFields(module));"))
        self.assertLess(ziwei_block, ORACLE_JS.index("n.appendChild(makeAskFields(module));"))
        self.assertLess(qimen_block, ORACLE_JS.index("doCreateReading('qimen', qinput);", qimen_block))


if __name__ == "__main__":
    unittest.main()
