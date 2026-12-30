# -*- coding: utf-8 -*-
"""首页 UX 回归测试：岗位库优先的首屏、默认「可看」说明、筛选 aria-pressed 与结果摘要。

不联网、不启动浏览器、不读写真实 data/ 与 profile/。
静态护栏始终运行；行为组用 Node.js 加载真实 ui/dashboard.js（极简 DOM 桩 + 假 fetch），
找不到 Node 时跳过行为组。

运行：cd 求职工作台 && python3 -m unittest tests.test_dashboard_ux -v
"""

import glob
import html as html_lib
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
INDEX = UI / "index.html"
DASHBOARD_JS = UI / "dashboard.js"
DASHBOARD_CSS = UI / "dashboard.css"


def _find_node():
    """优先 PATH 里的 node；没有就用 DSH 自带的 Node，方便在桌面环境直接跑。"""
    candidates = [shutil.which("node") or ""]
    candidates += sorted(glob.glob(os.path.expanduser(
        "~/.dsh/dsh-runtimes/*/dependencies/node/bin/node")))
    candidates += ["/opt/homebrew/bin/node", "/usr/local/bin/node"]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return ""


NODE = _find_node()


def _function_body(source, name):
    """取出顶层 function name(...) { ... } 的函数体（花括号配对；仅用于静态护栏）。"""
    m = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", source)
    if not m:
        raise AssertionError("在 ui/dashboard.js 里找不到函数 %s" % name)
    i = m.end()
    depth = 1
    while i < len(source) and depth:
        ch = source[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        i += 1
    if depth:
        raise AssertionError("函数 %s 的花括号不配平" % name)
    return source[m.end():i - 1]


def _css_decls(css, selector):
    """取某个选择器第一次出现时的声明块（去注释后的原文）。"""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    m = re.search(re.escape(selector) + r"\s*\{([^{}]*)\}", css)
    if not m:
        raise AssertionError("在 ui/dashboard.css 里找不到选择器 %s" % selector)
    return m.group(1)


def _tag_with_id(source, element_id):
    m = re.search(r"<[a-zA-Z][^>]*\bid=\"" + re.escape(element_id) + r"\"[^>]*>", source)
    if not m:
        raise AssertionError("ui/index.html 里找不到 id=%s" % element_id)
    return m.group(0)


def _relative_luminance(hex_color):
    h = hex_color.lstrip("#")
    rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]

    def linear(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(fg, bg):
    high, low = sorted((_relative_luminance(fg), _relative_luminance(bg)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _css_selectors(css):
    """收集 dashboard.css 里所有普通规则的选择器（含 @media 块内），用于作用域护栏。"""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out = []
    i, n = 0, len(css)
    buf = []
    while i < n:
        ch = css[i]
        if ch == "{":
            head = "".join(buf).strip()
            buf = []
            depth = 1
            j = i + 1
            while j < n and depth:
                if css[j] == "{":
                    depth += 1
                elif css[j] == "}":
                    depth -= 1
                j += 1
            body = css[i + 1:j - 1]
            if head.startswith("@"):
                if head.split()[0] in ("@media", "@supports", "@layer"):
                    out.extend(_css_selectors(body))
            else:
                for sel in head.split(","):
                    sel = sel.strip()
                    if sel:
                        out.append(sel)
            i = j
        else:
            buf.append(ch)
            i += 1
    return out


def _media_block(css, width):
    """取出 @media (max-width: Npx) { ... } 的完整块内容（花括号配对）。"""
    m = re.search(r"@media \(max-width: " + str(width) + r"px\)\s*\{", css)
    if not m:
        raise AssertionError("ui/dashboard.css 里找不到 max-width: %spx 的媒体查询" % width)
    i = m.end()
    depth = 1
    while i < len(css) and depth:
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
        i += 1
    if depth:
        raise AssertionError("max-width: %spx 媒体查询的花括号不配平" % width)
    return css[m.end():i - 1]


class DashboardUxSourceGuardTest(unittest.TestCase):
    """静态护栏：A 方向首页外壳、规则/AI 边界、未评估不编分数、aria 与既有功能入口。"""

    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")
        cls.js = DASHBOARD_JS.read_text(encoding="utf-8")
        cls.css = DASHBOARD_CSS.read_text(encoding="utf-8")

    # ---- 首页专用 CSS：只由 index.html 引入，且所有规则限定 body.home ----
    def test_homepage_only_css_is_isolated_from_other_pages(self):
        self.assertTrue(DASHBOARD_CSS.is_file(), "缺少 ui/dashboard.css")
        self.assertIn('<link rel="stylesheet" href="/static/dashboard.css">', self.html)
        css_links = re.findall(r'<link[^>]+rel="stylesheet"[^>]+href="([^"]+)"', self.html)
        self.assertEqual(
            css_links,
            ["/static/style.css", "/static/ux.css", "/static/dashboard.css", "/static/shell.css"],
            "首页样式加载顺序：共享样式在前，首页专用样式与统一外壳样式随后",
        )
        self.assertRegex(self.html, r'<body\s+class="home y-app"')
        # 其他页面不得引入 dashboard.css；共享样式也不得 @import 它。
        for page in sorted(UI.glob("*.html")):
            if page.name == "index.html":
                continue
            self.assertNotIn("dashboard.css", page.read_text(encoding="utf-8"),
                             "%s 不应引入首页专用样式" % page.name)
        for shared in ("style.css", "ux.css", "shell.css"):
            self.assertNotIn("dashboard.css", (UI / shared).read_text(encoding="utf-8"),
                             "%s 不应引用首页专用样式" % shared)

    def test_dashboard_css_rules_are_all_scoped_to_home(self):
        selectors = _css_selectors(self.css)
        self.assertTrue(selectors, "ui/dashboard.css 里没有规则")
        for sel in selectors:
            self.assertTrue(sel.startswith("body.home "),
                            "首页专用 CSS 未限定首页作用域：%r" % sel)

    # ---- 统一 A 外壳：侧栏 → 顶栏 → 二级导航 → 首屏 → 今日下一步 → 队列 → 判断留给你 ----
    def test_direction_a_shell_and_first_screen_order(self):
        self.assertIn('<aside class="yside" aria-label="工作区导航">', self.html)
        self.assertIn('<div class="main-col">', self.html)
        self.assertIn('<header class="topbar">', self.html)
        self.assertIn('<div class="ysubbar"', self.html)
        self.assertIn('<main class="wrap">', self.html)
        self.assertIn('<div class="dash-grid">', self.html)
        self.assertIn('<aside class="rail" aria-label="判断留给你">', self.html)
        self.assertIn('id="next-card"', self.html)
        self.assertIn('id="queue"', self.html)
        sequence = [
            '<aside class="yside"', '<div class="main-col">', '<header class="topbar">',
            '<div class="ysubbar"', '<main class="wrap">', 'id="home-title"', 'id="pace-label"',
            'id="next-card"', 'id="next-title"', 'id="next-facts"', 'id="next-actions"',
            'id="gate-list"', 'id="queue"', 'id="filters"', 'id="search"',
            'id="rule-filters"', 'id="rule-note"', 'id="stats"', 'id="list-summary"', 'id="job-list"',
            'id="howto"', 'id="privacy-note"', 'id="rail-facts"',
        ]
        positions = [self.html.index(token) for token in sequence]
        self.assertEqual(positions, sorted(positions), "首页区块顺序必须是统一 A 外壳下的信息层级")
        # 旧胶囊侧栏的周轨迹/日期已由统一外壳取代，不再保留为死 DOM。
        for old_id in ("week-bars", "week-foot", "side-day", "side-weekday", "side-ym", "nav-queue-count"):
            self.assertNotIn('id="%s"' % old_id, self.html, "旧侧栏钩子 #%s 应已移除" % old_id)
        # 概念稿里的假侧栏入口（AI 研判室等）不能真的搬进来；判断只摆事实，不装成 AI 研判。
        self.assertNotIn("AI 研判室", self.html)
        self.assertNotIn("AI 为什么这样建议", self.html)
        self.assertNotIn("匹配度", self.html.replace("也不代表匹配度", ""))

    def test_side_navigation_keeps_existing_routes(self):
        nav_start = self.html.index('<nav class="yside-nav"')
        nav = self.html[nav_start:self.html.index("</nav>", nav_start)]
        self.assertIn('href="/" aria-current="page"', nav, "当前页「岗位管理」要有 aria-current")
        self.assertEqual(len(re.findall(r'<a class="yside-link\b', nav)), 4,
                         "统一侧栏四个主入口：找工作 / 岗位管理 / 简历 / 求职跟进")
        for href, label in (("/search", "找工作"), ("/", "岗位管理"),
                            ("/resumes", "简历"), ("/tracker", "求职跟进")):
            self.assertIn('href="%s"' % href, nav, "侧栏保留主入口 %s" % href)
            self.assertIn(label, nav)

        sub_start = self.html.index('<nav class="ysubnav"')
        sub = self.html[sub_start:self.html.index("</nav>", sub_start)]
        for href, label in (("/", "岗位库"), ("/evidence", "岗位证据"), ("/trash", "回收站")):
            self.assertIn('href="%s"' % href, sub, "岗位管理组二级导航保留 %s" % href)
            self.assertIn(label, sub)
        self.assertIn('href="/api/export.csv"', self.html, "导出 CSV 入口保留")
        self.assertIn('aria-label="本组导航"', self.html)

        top_start = self.html.index('<nav class="top-actions"')
        topbar = self.html[top_start:self.html.index("</nav>", top_start)]
        self.assertIn('id="open-add"', topbar, "顶栏保留「＋ 收一个岗位」")
        self.assertIn('data-ux-palette', topbar, "顶栏保留快速跳转入口")
        self.assertIn('<details class="tb-settings">', topbar)
        for href in ("/ai", "/browser", "/tools", "/onboarding"):
            self.assertIn('href="%s"' % href, topbar, "设置与工具菜单保留 %s" % href)
        self.assertIn("油墩子", self.html)
        self.assertIn("求职工作台", self.html)

    # ---- 回收站入口：岗位管理组二级导航直达；首屏说明只讲「只可恢复、不设自动期限」 ----
    def test_trash_entry_is_easy_to_find_and_truthfully_explained(self):
        sub_start = self.html.index('<nav class="ysubnav"')
        sub = self.html[sub_start:self.html.index("</nav>", sub_start)]
        self.assertIn('class="ysub-link" href="/trash"', sub, "岗位管理组的二级导航要直接提供回收站入口")
        self.assertIn(">回收站</a>", sub)
        self.assertEqual(self.html.count('href="/trash"'), 1,
                         "首页在岗位管理二级导航提供回收站入口，不重复堆多个链接")

        hero_start = self.html.index('<section class="hero"')
        hero = self.html[hero_start:self.html.index("</section>", hero_start)]
        self.assertIn("回收站只可恢复", hero)
        self.assertIn("不设自动期限", hero)
        self.assertIn("投递由你自己完成", hero)
        for wrong in ("30 天", "自动清空", "自动过期", "过期清空", "彻底删除", "永久删除"):
            self.assertNotIn(wrong, hero, "回收站说明不能编造期限或承诺彻底删除：%s" % wrong)

        shell = (UI / "shell.css").read_text(encoding="utf-8")
        m960 = _media_block(shell, 960)
        self.assertIn(".yside { display: none; }", m960, "窄屏隐藏侧栏，保留顶栏与二级导航")
        self.assertNotIn(".ysubbar { display: none", m960)
        self.assertIn(".ysubnav {", shell)

        trash_html = (UI / "trash.html").read_text(encoding="utf-8")
        for text in ("回收 ≠ 擦除", "只可恢复", "不设自动期限"):
            self.assertIn(text, trash_html, "回收站页要说明真实边界：%s" % text)

    def test_design_system_matches_direction_a(self):
        shell = _css_decls(self.css, "body.home .app-shell")
        self.assertIn("display: grid", shell)
        self.assertIn("grid-template-columns: 242px minmax(0, 1fr)", shell)
        self.assertIn("#f3efe4", shell)
        side = _css_decls(self.css, "body.home .side")
        self.assertIn("position: sticky", side)
        self.assertIn("height: 100vh", side)
        self.assertIn("linear-gradient(176deg, #173f34 0%", side)
        hero = _css_decls(self.css, "body.home .hero")
        self.assertIn("display: flex", hero)
        self.assertIn("align-items: flex-end", hero)
        h1 = _css_decls(self.css, "body.home .hero h1")
        self.assertIn("var(--font-serif)", h1)
        self.assertIn("clamp(34px, 3.6vw, 50px)", h1)
        self.assertIn("margin: 0", h1)
        self.assertIn("#cd5b39", _css_decls(self.css, "body.home .hero h1 em"))
        grid = _css_decls(self.css, "body.home .dash-grid")
        self.assertIn("minmax(0, 1fr) 296px", grid)
        self.assertIn("gap: 22px", grid)
        nextcard = _css_decls(self.css, "body.home .next-card")
        self.assertIn("display: grid", nextcard)
        self.assertIn("minmax(0, 1fr) 214px", nextcard)
        self.assertIn("border-radius: 20px", nextcard)
        gate = _css_decls(self.css, "body.home .gate")
        self.assertIn("border-left: 1px solid #e8e0d0", gate)
        self.assertIn("#f8f2e5", gate)
        queue = _css_decls(self.css, "body.home .queue")
        self.assertIn("border-radius: 20px", queue)
        self.assertIn("#fbf9f3", queue)
        rail = _css_decls(self.css, "body.home .rail")
        self.assertIn("position: sticky", rail)
        self.assertIn("top: 78px", rail)
        self.assertIn("linear-gradient(168deg, #173e33 0%", rail)
        card = _css_decls(self.css, "body.home .job-card")
        self.assertIn("display: grid", card)
        self.assertIn("24px 36px 52px minmax(0, 1fr) 18px", card)
        score = _css_decls(self.css, "body.home .job-score")
        self.assertIn("conic-gradient(#2f7a63", score)
        self.assertIn("--score", score)
        self.assertIn("#e8e2d3", score)
        self.assertIn("#eae4d6", _css_decls(self.css, "body.home .job-score.empty"))
        self.assertIn("#e07a55", _css_decls(self.css, "body.home .week-bar.is-today i"))
        self.assertIn("#8ea797", _css_decls(self.css, "body.home .rail-facts b.is-off"))
        self.assertIn("#6d685a", _css_decls(self.css, "body.home .privacy-note"))
        self.assertIn("#7a6f5c", _css_decls(self.css, "body.home .next-kicker .next-rule"))

    def test_responsive_rules_keep_cockpit_usable(self):
        self.assertIn('name="viewport"', self.html)
        widths = [int(w) for w in re.findall(r"@media \(max-width: (\d+)px\)", self.css)]
        self.assertEqual(widths, [1120, 980, 820, 720, 560], "响应式断点按从宽到窄排列")

        m1120 = _media_block(self.css, 1120)
        self.assertIn("body.home .dash-grid { grid-template-columns: minmax(0, 1fr); }", m1120)
        self.assertIn("body.home .rail { position: static;", m1120)

        m980 = _media_block(self.css, 980)
        self.assertIn("body.home .app-shell { grid-template-columns: 202px minmax(0, 1fr); }", m980)
        self.assertIn("body.home .hero h1 { font-size: clamp(30px, 4vw, 40px); }", m980)

        m820 = _media_block(self.css, 820)
        self.assertIn("body.home .app-shell { display: block; }", m820)
        self.assertIn("position: static; height: auto;", m820)
        self.assertIn("flex-direction: row;", m820)
        self.assertIn("body.home .side-date, body.home .side-week, body.home .side-quote, body.home .side-foot { display: none; }", m820)
        self.assertIn("body.home .side-nav { flex: 1 1 auto; flex-direction: row;", m820)
        self.assertIn("body.home .topbar .brand { display: none; }", m820)

        m720 = _media_block(self.css, 720)
        self.assertIn("body.home .hero { flex-direction: column;", m720)
        self.assertIn("body.home .hero h1 { font-size: 30px; }", m720)
        self.assertIn("body.home .next-card { grid-template-columns: minmax(0, 1fr); }", m720)
        self.assertIn("body.home .gate { border-left: 0; border-top: 1px solid #e8e0d0; }", m720)
        self.assertIn("body.home .stats { grid-template-columns: repeat(2, minmax(0, 1fr));", m720)
        self.assertIn("body.home .job-card { grid-template-columns: 46px minmax(0, 1fr);", m720)
        self.assertIn("body.home .job-rank, body.home .job-avatar, body.home .job-arrow { display: none; }", m720)
        self.assertIn("body.home .howto-grid { grid-template-columns: minmax(0, 1fr); }", m720)
        self.assertIn("body.home .rail { grid-template-columns: minmax(0, 1fr); }", m720)

        m560 = _media_block(self.css, 560)
        self.assertIn("body.home .side { padding: 8px 12px; gap: 8px; }", m560)
        self.assertIn("body.home .top-actions .btn { height: 27px;", m560)
        self.assertIn("body.home .hero h1 { font-size: 26px; }", m560)
        self.assertIn("body.home .next-actions .btn { height: 34px;", m560)
        self.assertIn("body.home .job-card { grid-template-columns: 42px minmax(0, 1fr);", m560)
        self.assertIn("body.home .hero-more summary small { display: none; }", m560)
        self.assertIn("body.home .howto summary .small-note { display: none; }", m560)

        # #queue 锚点要让开 sticky 顶栏：72px = 实测 59px 顶栏（含 1px 边框）+ 13px 呼吸位。
        anchor = _css_decls(self.css, "body.home #queue")
        self.assertIn("scroll-margin-top: 72px", anchor, "#queue 需要 scroll-margin-top 避免被 sticky 顶栏盖住")
        topbar_h = re.search(r"min-height:\s*(\d+)px", _css_decls(self.css, "body.home .topbar-inner"))
        self.assertIsNotNone(topbar_h, "应能读到顶栏最小高度")
        margin_h = re.search(r"scroll-margin-top:\s*(\d+)px", anchor)
        self.assertIsNotNone(margin_h)
        self.assertGreater(int(margin_h.group(1)), int(topbar_h.group(1)) + 1,
                           "滚动留白必须大于顶栏最小高度（含 1px 下边框）")

    # ---- 首屏引导压缩：只在首页收紧 ux.js 注入的上手条与流程条，不改文案/关闭/链接 ----
    def test_homepage_compresses_shared_onboarding_and_flow_without_losing_controls(self):
        onboard = _css_decls(self.css, "body.home .wrap > .ux-onboard")
        for part in ("display: flex", "flex-wrap: wrap", "padding: 7px 12px", "margin: 0 0 8px"):
            self.assertIn(part, onboard, "首页应把 ux.js 注入的上手引导压成紧凑横条：%s" % part)
        self.assertIn("align-items: center", _css_decls(self.css, "body.home .ux-onboard-head"))
        self.assertIn("align-items: baseline", _css_decls(self.css, "body.home .ux-onboard-head > div"))
        self.assertIn("margin: 0", _css_decls(self.css, "body.home .ux-onboard-bar"))
        self.assertIn("flex: 0 0 auto", _css_decls(self.css, "body.home .ux-onboard-actions"))
        self.assertIn("flex-wrap: nowrap", _css_decls(self.css, "body.home .ux-onboard-actions"))

        # 压缩只靠 dashboard.css 的首页作用域覆盖；不隐藏引导文案、链接或关闭按钮，也不改 ux.js。
        for sel in _css_selectors(self.css):
            if "ux-onboard" in sel:
                self.assertNotIn("display: none", _css_decls(self.css, sel),
                                 "首页不能藏掉上手引导或关闭入口：%s" % sel)
        uxjs = (UI / "ux.js").read_text(encoding="utf-8")
        for token in ("查看完整指引", "先不显示", "ux-onboard-dismiss", "ux-onboard-next", "dismissed"):
            self.assertIn(token, uxjs, "ux.js 的引导语义与关闭能力保持原样")

        # 「一条线」不再恢复为大步骤条，改成共享 ux.css 的轻量流程进度线。
        # 首页不再单独覆盖它；三步链接 / 当前步 / 紧凑单行由 ux.js + ux.css 提供。
        uxcss = (UI / "ux.css").read_text(encoding="utf-8")
        flow = _css_decls(uxcss, ".jobflow")
        self.assertIn("display: flex", flow)
        self.assertIn("flex-wrap: wrap", flow)
        self.assertIn("padding: 5px 9px", flow)
        self.assertIn("font-size: 11.5px", _css_decls(uxcss, ".jobflow-text strong"))
        self.assertIn("display: none", _css_decls(uxcss, ".jobflow-text small"),
                      "流程说明折叠进 title，不再用大段步骤说明占面积")
        self.assertNotIn("jobflow", self.css, "首页 CSS 不应再单独保留旧的大步骤条覆盖")

        m560 = _media_block(self.css, 560)
        self.assertIn("body.home .ux-onboard-head { flex: 1 1 100%; justify-content: space-between; }", m560)
        self.assertIn("body.home .ux-onboard-bar { flex: 1 1 100%; }", m560)
        self.assertIn("body.home .ux-onboard-next { flex: 1 1 100%; font-size: 11px; }", m560)

    # ---- 首屏：页面功能标题、节奏条；流程说明默认折叠，不摆营销口号 ----
    def test_hero_is_a_daily_briefing_not_a_marketing_page(self):
        start = self.html.index('<section class="hero"')
        end = self.html.index("</section>", start)
        hero = self.html[start:end]
        self.assertEqual(len(re.findall(r"<h1\b", self.html)), 1, "全页只留一个 h1")
        self.assertIn('<h1 id="home-title">岗位管理</h1>', hero)
        self.assertIn('<p class="hero-sub">岗位库、今日下一步和各岗位状态都在这里；回收站只可恢复，不设自动期限；投递由你自己完成。</p>', hero)
        self.assertIn('id="brief-date"', hero)
        self.assertIn('id="pace-label"', hero)
        self.assertIn('id="pace-track" role="progressbar"', hero)
        self.assertIn('id="pace-fill"', hero)
        self.assertIn('id="pace-note"', hero)
        self.assertRegex(self.html, r'<details class="hero-more">\s*<summary>本页怎么看')
        self.assertNotRegex(self.html, r'<details class="hero-more"[^>]*\bopen\b')
        fold = hero[hero.index('<details class="hero-more">'):]
        self.assertIn("首页只读本地资料，不会自动发起 AI 请求或投递", fold)
        self.assertLess(fold.index("</summary>"), fold.index("首页只读本地资料"),
                        "功能与边界说明应折进 details，而不是压在首屏")
        for step in ("01 采集 JD", "02 评估打分", "03 定制简历", "04 人工投递", "05 记录进度"):
            self.assertIn(step, fold)
        for slogan in ("不替你海投", "把海投，变成", "今天，先看清", "先看清一条岗位"):
            self.assertNotIn(slogan, hero, "首页首屏不应再有旧的营销口号：%s" % slogan)

    # ---- 「今日下一步」必须是规则推导：有分数说分数，没评估就写尚未评估 ----
    def test_next_step_distinguishes_rule_order_from_stored_ai_scores(self):
        m = re.search(r'<h2 id="next-title">(.*?)</h2>', self.html, re.S)
        self.assertIsNotNone(m)
        self.assertIn("正在翻你的岗位记录", m.group(1))
        self.assertNotRegex(m.group(1), r"\d", "初始标题里不能写死示例分数")

        for element_id in ("next-facts", "next-actions"):
            box = re.search(r'<div class="[^"]*" id="' + element_id + r'"[^>]*>(.*?)</div>', self.html, re.S)
            self.assertIsNotNone(box, "缺少 #%s" % element_id)
            self.assertEqual(box.group(1).strip(), "",
                             "#%s 初始必须为空：等真实记录到了再写，不能先摆示例" % element_id)

        # 概念稿里的示例公司/分数绝不能进交付页面或脚本。
        for fake in ("澄川", "木棉", "原野智能", "砾石", "澄川科技", "匹配度 92", "推荐指数"):
            self.assertNotIn(fake, self.html + self.js, "不能把概念稿示例当真实数据：%s" % fake)
        for score in ("92", "86", "81", "78"):
            self.assertNotRegex(self.html, r">\s*" + score + r"\s*<", "不能写死概念稿分数 %s" % score)

        # 规则推导 vs 已存 AI 评分：标题旁与说明行都要讲清。
        next_card = self.html[self.html.index('id="next-card"'):self.html.index('id="queue"')]
        self.assertIn("按「状态 → 时间」规则排出 · 不是 AI 评分", next_card)
        self.assertIn("不是 AI 推荐，也不代表匹配度", next_card)
        self.assertIn("排序只看状态与时间", next_card + self.js)
        self.assertIn("结论由你判断", self.js)

        # 只有 score 字段存在才算有分数；缺项写尚未评估，不拿状态/报告冒充分数。
        has_score = _function_body(self.js, "hasScore")
        for part in ("j.score !== null", "j.score !== undefined", "j.score !== ''"):
            self.assertIn(part, has_score)
        eval_label = _function_body(self.js, "evalLabel")
        self.assertIn("if (hasScore(j)) return '已有评分 ' + j.score;", eval_label)
        self.assertIn("if (j.has_report) return '评估报告已出，暂无评分';", eval_label)
        self.assertIn("return '尚未评估';", eval_label)
        card = _function_body(self.js, "renderCard")
        self.assertIn("hasScore(j) ?", card)
        self.assertIn("class=\"job-score empty\"", card)
        self.assertIn("待评分", card)
        self.assertIn("hasScore(j) && isFinite(scoreNum)", card)
        self.assertNotRegex(card, r"score\s*\|\|\s*\d+", "不得给缺评分岗位兜底一个数字")
        self.assertIn("j.has_report) tags.push", card)
        # not_job 链接可能没有 JD 正文，必须先判「不是岗位页」，不能先说「缺 JD」。
        card_jq = card.index("const jq = j.jd_quality || {};")
        card_not_job = card.index("jq.level === 'not_job'", card_jq)
        card_no_jd = card.index("!j.jd_len", card_jq)
        self.assertLess(card_not_job, card_no_jd, "卡片标签应先识别 not_job，再判空正文")
        self.assertIn("不是岗位页", card)
        self.assertIn("（链接不像岗位页，点进去确认）", card)
        self.assertIn("待确认：链接不像岗位页，点进去确认后再决定", card,
                      "not_job 的待确认说明不应沿用服务端的「JD 正文很短」理由")
        rail = _function_body(self.js, "renderRail")
        self.assertIn("hasScore(j) ? (j.score + ' 分') : (j.has_report ? '暂无评分' : '尚未评估')", rail,
                      "有报告但没有分数时，侧栏评分应写「暂无评分」，不能写「尚未评估」")
        for flag in ("j.has_report", "j.has_resume", "j.has_greeting", "j.has_interview"):
            self.assertIn(flag, rail)
        pace = _function_body(self.js, "renderPace")
        self.assertIn("hasScore(j) || j.has_report", pace)
        self.assertIn("const pool = candidates();", pace,
                      "节奏分母必须是「在跟候选」，不能把已拒/不投算作尚未评估")
        self.assertNotIn("state.jobs.filter(isViewable)", pace, "节奏不再用所有可看岗位（含已归档）做分母")
        self.assertIn("' 已有评分/报告'", pace)
        self.assertIn("' 条还没有评分或报告。'", pace,
                      "节奏尾注按「有无评分/报告」说，不拿状态写成「尚未评估」")
        self.assertIn("'还没有在跟候选'", pace)
        self.assertIn("已归档或已排除的岗位不计入队列节奏", pace)
        nxt = _function_body(self.js, "renderNext")
        self.assertIn("evalLabel(j)", nxt)
        have = _function_body(self.js, "evalHave")
        self.assertIn("'评分 ' + j.score", have)
        self.assertIn("'评估报告'", have)
        self.assertIn("尚未评估 — 还没有评分或报告", nxt)
        self.assertIn("已有评估记录（", nxt)
        self.assertIn("目前还没有评估记录", nxt)
        # 待评估但已有分/报告：不得一边标待评估一边说「还没有评估记录」。
        self.assertIn("if (status === '待评估' && evaluated)", nxt)
        self.assertIn("，但记录里已有' + evalHave(j) + '；状态还没更新，要不要改由你决定。", nxt)
        self.assertIn("else if (status === '已评估' && !evaluated)", nxt)
        self.assertIn("但记录里还没有评分或报告；以岗位页为准", nxt)
        self.assertIn("else if (status !== '待评估') sub += ' 目前还没有评估记录。'", nxt)
        self.assertIn("不是 AI 推荐", nxt)
        self.assertNotIn("推荐指数", nxt)
        # 手动评分/报告不叫「AI 评估」；首页决策清单用中性标题「评分/报告」。
        self.assertNotIn("AI 评估", self.html + self.js, "手动评分与报告不应称作 AI 评估")
        # 有/无评分记录共用决策清单里的同一个「评分/报告」条目（文案按 evaluated 切换），不再各写一份。
        self.assertEqual(nxt.count("<b>评分/报告</b>"), 1,
                         "决策清单应只有一处「评分/报告」标题，由 evaluated 分支给出不同说明")
        gate_head = re.search(r"<b>评分/报告</b><small>", nxt)
        self.assertIsNotNone(gate_head, "决策清单条目应为「评分/报告」")
        nxt_jq = nxt.index("const jq = j.jd_quality || {};")
        nxt_not_job = nxt.index("jq.level === 'not_job'", nxt_jq)
        nxt_no_jd = nxt.index("!j.jd_len", nxt_jq)
        self.assertLess(nxt_not_job, nxt_no_jd, "今日下一步应先识别 not_job，再判空正文")
        self.assertIn("看链接不像岗位页", nxt)
        self.assertIn("PRIORITY.indexOf(j.status", _function_body(self.js, "candidates"))
        self.assertIn("updated_at", _function_body(self.js, "candidates"))

    # ---- 隐私与 AI 边界：页面只读；AI 只在点击后由用户发起；不自动投递/联系 ----
    def test_privacy_and_ai_boundary_copy_is_truthful(self):
        m = re.search(r'<p class="privacy-note" id="privacy-note">(.*?)</p>', self.html, re.S)
        self.assertIsNotNone(m)
        note = " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", m.group(1))).split())
        self.assertIn("资料保存在本机", note)
        self.assertIn("使用 AI 时相关内容会发送到你配置的接口", note)
        self.assertIn("不自动投递", note)
        self.assertIn("也不自动联系", note)
        self.assertIn("查看 AI 设置", note)
        for false_claim in ("不上传", "不会上传", "绝不上传", "不共享", "所有数据",
                            "只在本机", "只存在本机", "永远留在本机", "不会离开本机"):
            self.assertNotIn(false_claim, self.html, "隐私说明不能宣称绝不外发：%s" % false_claim)
            self.assertNotIn(false_claim, self.js, "脚本不能宣称绝不外发：%s" % false_claim)

        self.assertIn("本页不会自动发起 AI 请求", self.html)
        self.assertIn("投递与联系，也必须你本人去原平台完成", self.html)
        self.assertIn("AI 只在点击后运行", self.html)
        self.assertIn("不会</b>自动评估、自动投递或联系", self.html)
        self.assertIn("只读本地资料", self.html)

        # 脚本只读本地记录 + 一个用户点「收一个岗位」后的提交；没有 AI / 投递 / 联系调用。
        endpoints = re.findall(r"fetch\(\s*['\"](/[^'\"]*)['\"]", self.js)
        self.assertEqual(sorted(endpoints), ["/api/capture", "/api/config", "/api/jobs"])
        self.assertEqual(endpoints.count("/api/capture"), 1, "唯一的写请求用于用户提交「收一个岗位」")
        self.assertEqual(endpoints.count("/api/config"), 1)
        self.assertEqual(endpoints.count("/api/jobs"), 1)
        methods = re.findall(r"method:\s*['\"]([A-Z]+)['\"]", self.js)
        self.assertTrue(methods, "应能找到采集表单的 POST 方法")
        self.assertEqual(set(methods), {"POST"}, "首页不能有 PUT/DELETE 等其它写方法")
        capture_pos = self.js.index("fetch('/api/capture'")
        self.assertIn("method: 'POST'", self.js[capture_pos:capture_pos + 260])
        self.assertIn("X-Jobkit-Token", self.js[capture_pos:capture_pos + 260])
        self.assertIn("method: 'POST'", _function_body(self.js, "submitAdd"))
        for banned in ("XMLHttpRequest", "sendBeacon", "WebSocket", "EventSource", "setInterval",
                       "/api/ai", "/api/apply", "/api/send"):
            self.assertNotIn(banned, self.js, "首页脚本不应自动发起 AI 请求、投递或联系：%s" % banned)

    # ---- 队列默认视图、筛选 aria、结果摘要与空态 ----
    def test_rule_note_explains_default_view_hides_excluded(self):
        rule_note = re.search(r'<p class="rule-note" id="rule-note">(.*?)</p>', self.html, re.S)
        self.assertIsNotNone(rule_note, "缺少 #rule-note")
        text = re.sub(r"<[^>]+>", "", rule_note.group(1))
        self.assertIn("「可看」", text)
        self.assertIn("隐藏", text)
        self.assertIn("已排除", text)
        self.assertIn("全部", text)

    def test_result_summary_is_a_live_status_and_list_is_named(self):
        self.assertIn('<h2 class="list-title">岗位列表</h2>', self.html)
        tag = _tag_with_id(self.html, "list-summary")
        self.assertIn('role="status"', tag)
        self.assertIn('aria-live="polite"', tag)
        self.assertNotIn('aria-live', _tag_with_id(self.html, "job-list"))
        self.assertIn("renderListSummary(list.length)", _function_body(self.js, "renderJobs"))

    def test_filter_buttons_render_aria_pressed_and_controls(self):
        filters = _function_body(self.js, "renderFilters")
        self.assertIn("aria-pressed", filters)
        self.assertIn("aria-controls", filters)
        self.assertIn('"job-list"', filters)
        rule = _function_body(self.js, "renderRuleFilters")
        self.assertIn("aria-pressed", rule)
        self.assertIn("aria-controls", rule)
        self.assertIn('"job-list"', rule)
        self.assertIn('aria-describedby="rule-note"', self.html)
        self.assertIn('id="filters" role="group"', self.html)
        self.assertIn('id="rule-filters" role="group"', self.html)

    def test_result_summary_logic_and_load_error_copy(self):
        summary = _function_body(self.js, "listSummaryText")
        self.assertIn("粗筛「可看」默认隐藏了", summary)
        self.assertIn("粗筛「可看」当前没有已排除岗位", summary)
        self.assertIn("另按 ", summary)
        self.assertIn("关键词「", summary)
        self.assertIn("岗位库暂无岗位", summary)
        load = _function_body(self.js, "load")
        self.assertIn("Promise.all([fetch('/api/config'), fetch('/api/jobs')])", load)
        self.assertIn("renderNext()", load)
        self.assertIn("renderRail()", load)
        self.assertIn("renderPace()", load)
        error = _function_body(self.js, "renderLoadError")
        self.assertIn("summary.textContent = '岗位库没打开';", error)
        self.assertIn("岗位库没打开", error)
        self.assertIn("重新加载", error)
        self.assertIn("data-action=\"reload\"", error)
        self.assertIn("setText('#next-title', '岗位库没打开');", error)
        self.assertIn("setText('#next-fine', '没有读到记录时，这里不会补写任何评分、证据或计划。');", error)
        self.assertIn("setText('#pace-label', '—');", error)

    def test_empty_state_only_points_to_rule_switch_when_view_can_reveal(self):
        empty = _function_body(self.js, "emptyListCopy")
        self.assertIn("const canReveal = state.rule === 'view' && excluded > 0;", empty)
        self.assertIn("粗筛「可看」默认会隐藏已排除的岗位", empty)
        self.assertIn("或者清空筛选重新看看", empty)
        self.assertIn("data-action=\"clear-filter\"", empty)
        jobs = _function_body(self.js, "renderJobs")
        for text in ("岗位库还是空的", "三步用起来", "收第一个岗位", "招聘平台登录"):
            self.assertIn(text, jobs)
        for flag in ("data-action=\"open-add\"", "data-action=\"clear-filter\"", "data-action=\"reload\"", "data-action=\"next-candidate\""):
            self.assertIn(flag, self.js, "交互按钮保留：%s" % flag)

    # ---- 既有首页功能入口：统计、筛选、搜索、时间/城市、书签、弹窗全部保留 ----
    def test_existing_homepage_behaviour_entry_points_remain(self):
        ids = [
            "stats", "filters", "search", "rule-filters", "time-filter", "city-filter", "city-filter-wrap",
            "job-list", "howto", "bookmarklet", "copy-bookmarklet", "open-add", "add-dialog", "add-form",
            "add-close", "add-cancel", "toast", "next-card", "next-title", "next-sub", "next-facts",
            "next-actions", "next-fine", "gate-list", "gate-stamp", "queue", "queue-title", "queue-count",
            "list-summary", "rail-facts", "pace-label",
            "pace-track", "pace-fill", "pace-note", "brief-date",
            "privacy-note", "home-title",
        ]
        for element_id in ids:
            self.assertIn('id="%s"' % element_id, self.html, "缺少 DOM 钩子 #%s" % element_id)
        for name in ("renderStats", "renderFilters", "renderRuleFilters", "renderCityFilter", "renderJobs",
                     "renderCard", "listSummaryText", "emptyListCopy", "matches", "passesRule", "inTime",
                     "inCity", "buildBookmarklet", "openAdd", "closeAdd", "submitAdd", "bind", "load",
                     "renderChrome", "renderWeek", "renderPace", "renderNext", "renderRail", "candidates",
                     "evalLabel", "hasScore", "nextEmptyLibrary", "nextNoCandidate", "renderQueueCount",
                     "renderLoadError", "renderListSummary", "focusChip"):
            self.assertIn("function " + name + "(", self.js, "缺少函数 %s" % name)
        listeners = [
            "$('#open-add').addEventListener('click', openAdd)",
            "$('#add-close').addEventListener('click', closeAdd)",
            "$('#add-cancel').addEventListener('click', closeAdd)",
            "$('#add-form').addEventListener('submit', submitAdd)",
            "nextCard.addEventListener('click'",
            "$('#filters').addEventListener('click'",
            "$('#rule-filters').addEventListener('click'",
            "$('#time-filter').addEventListener('change'",
            "$('#city-filter').addEventListener('change'",
            "$('#search').addEventListener('input'",
            "$('#job-list').addEventListener('click'",
            "action === 'next-candidate'",
            "action === 'clear-filter'",
            "action === 'open-add'",
        ]
        for listener in listeners:
            self.assertIn(listener, self.js, "缺少事件绑定：%s" % listener)
        # 首页脚本与全局 UX 脚本的加载顺序保持：先渲染首页，再由 ux.js 注入指引。
        self.assertLess(self.html.index('/static/dashboard.js'), self.html.index('/static/ux.js'))
        # 功能指引仍保留（折叠），旧营销口号不再占首屏。
        for text in ("本页怎么看", "三步用起来", "收一个岗位"):
            self.assertIn(text, self.html + self.js)
        for old_slogan in ("把海投，变成", "今天，先看清一条岗位", "不替你海投，也不替你下结论"):
            self.assertNotIn(old_slogan, self.html + self.js)
        # 弹窗表单字段保持原名，提交 payload 兼容后端。
        for name in ("url", "source", "title", "company", "location", "salary", "posted_at", "text"):
            self.assertIn('name="%s"' % name, self.html, "弹窗字段 %s 保留" % name)
        for field in ("f-url", "f-source", "f-title", "f-company", "f-location", "f-salary", "f-posted", "f-text"):
            self.assertIn('id="%s"' % field, self.html)
        # 列表卡片里的各项标记保留（手动放行、待确认、已排除、评估已出、定制简历等）。
        for marker in ("已手动放行", "待确认", "已排除", "评估已出", "定制简历", "开场白"):
            self.assertIn(marker, self.js)


class DashboardUxBehaviourTest(unittest.TestCase):
    """真实 ui/dashboard.js 的行为：DOM 桩 + 假 fetch（无网络、无真实服务、不读写 data）。"""

    SCENARIOS = (
        "default_view",
        "rule_toggle_and_focus",
        "city_search_time",
        "empty_library",
        "empty_state_guidance",
        "load_error",
        "dashboard_overview",
        "dashboard_next_cycle",
        "dashboard_empty",
        "dashboard_no_candidate",
        "dashboard_all_excluded",
        "dashboard_unknown_status",
        "dashboard_review_regressions",
    )

    def test_test_harness_stays_offline_and_does_not_touch_real_data(self):
        self.assertNotIn("127.0.0.1", NODE_HARNESS)
        self.assertNotIn("localhost", NODE_HARNESS)
        self.assertNotIn("require('http')", NODE_HARNESS)
        self.assertNotIn('require("http")', NODE_HARNESS)
        self.assertNotIn("require('https')", NODE_HARNESS)
        self.assertNotIn("fs.writeFile", NODE_HARNESS)
        self.assertNotIn("profile", NODE_HARNESS)
        self.assertNotIn("求职工作台/data", NODE_HARNESS)
        self.assertIn("fetchMock", NODE_HARNESS)

    @unittest.skipUnless(NODE and DASHBOARD_JS.is_file() and INDEX.is_file(),
                         "需要 Node.js 才能运行 ui/dashboard.js 的 DOM 桩测试")
    def test_dashboard_ui_scenarios(self):
        with tempfile.TemporaryDirectory(prefix="dashboard-ux-") as tmp:
            harness = Path(tmp) / "harness.js"
            harness.write_text(NODE_HARNESS, encoding="utf-8")
            for scenario in self.SCENARIOS:
                camel = "".join(p.capitalize() for p in scenario.split("_"))
                with self.subTest(scenario=scenario):
                    self.assertIn("async function scenario" + camel + "()", NODE_HARNESS)
                    proc = subprocess.run(
                        [NODE, str(harness), str(DASHBOARD_JS), str(INDEX), scenario],
                        cwd=str(ROOT), capture_output=True, text=True, timeout=90)
                    output = "STDOUT:\n%s\nSTDERR:\n%s" % (proc.stdout, proc.stderr)
                    self.assertEqual(proc.returncode, 0, output)
                    self.assertIn("PASS " + scenario, proc.stdout, output)


# 行为测试用的 Node 脚本（Node 内置模块；DOM / fetch / 定时器全部是桩，不发起任何真实请求）。
NODE_HARNESS = r''''use strict';
/* Minimal DOM + mock fetch harness for ui/dashboard.js (no network, no browser, no real data). */
const fs = require('fs');
const vm = require('vm');

const dashboardJsPath = process.argv[2];
const htmlPath = process.argv[3];
const scenario = process.argv[4] || 'default_view';
const jsSrc = fs.readFileSync(dashboardJsPath, 'utf8');
const html = fs.readFileSync(htmlPath, 'utf8');

function fail(msg) { throw new Error('ASSERT: ' + msg); }
function assert(cond, msg) { if (!cond) fail(msg); }
function eq(actual, expected, msg) {
  if (actual !== expected) fail((msg || 'eq') + ': expected ' + JSON.stringify(expected) + ' got ' + JSON.stringify(actual));
}
function includes(hay, needle, msg) {
  const h = String(hay == null ? '' : hay);
  if (h.indexOf(needle) < 0) fail((msg || 'includes') + ': expected ' + JSON.stringify(h.slice(0, 800)) + ' to include ' + JSON.stringify(needle));
}
function excludes(hay, needle, msg) {
  const h = String(hay == null ? '' : hay);
  if (h.indexOf(needle) >= 0) fail((msg || 'excludes') + ': did not expect ' + JSON.stringify(needle) + ' in ' + JSON.stringify(h.slice(0, 800)));
}
function norm(s) { return String(s == null ? '' : s).replace(/\s+/g, ' ').trim(); }

/* ---------------- tiny DOM ---------------- */

let DOCUMENT = null;

function camel(name) { return String(name).replace(/-([a-z])/g, function (m, c) { return c.toUpperCase(); }); }

const VOID_TAGS = {
  AREA: 1, BASE: 1, BR: 1, COL: 1, EMBED: 1, HR: 1, IMG: 1, INPUT: 1,
  LINK: 1, META: 1, PARAM: 1, SOURCE: 1, TRACK: 1, WBR: 1,
};

function decodeEntities(s) {
  return String(s == null ? '' : s).replace(/&(#x[0-9a-fA-F]+|#\d+|amp|lt|gt|quot|apos|#39|nbsp);/g, function (m, e) {
    if (e === 'amp') return '&';
    if (e === 'lt') return '<';
    if (e === 'gt') return '>';
    if (e === 'quot') return '"';
    if (e === 'apos' || e === '#39') return "'";
    if (e === 'nbsp') return ' ';
    if (e.charAt(0) === '#') {
      const code = e.charAt(1).toLowerCase() === 'x' ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10);
      return isNaN(code) ? m : String.fromCharCode(code);
    }
    return m;
  });
}

class FakeElement {
  constructor(tag) {
    this.tagName = String(tag || 'div').toUpperCase();
    this.nodeType = 1;
    this.id = '';
    this.attrs = Object.create(null);
    this.children = [];
    this.parentNode = null;
    this._text = '';
    this._html = '';
    this._classes = new Set();
    this._listeners = Object.create(null);
    this.dataset = Object.create(null);
    this.hidden = false;
    this.disabled = false;
    this.open = false;
    this.value = '';
    this.style = {};
  }
  get className() { return Array.from(this._classes).join(' '); }
  set className(v) { this._classes = new Set(String(v == null ? '' : v).split(/\s+/).filter(Boolean)); }
  get classList() {
    const self = this;
    return {
      add: function () { Array.prototype.slice.call(arguments).forEach(function (c) { if (c) self._classes.add(String(c)); }); },
      remove: function () { Array.prototype.slice.call(arguments).forEach(function (c) { self._classes.delete(String(c)); }); },
      contains: function (c) { return self._classes.has(String(c)); },
      toggle: function (c) { if (self._classes.has(String(c))) self._classes.delete(String(c)); else self._classes.add(String(c)); },
    };
  }
  get firstChild() { return this.children[0] || null; }
  get lastChild() { return this.children[this.children.length - 1] || null; }
  get isConnected() { return true; }
  get textContent() {
    if (this.children.length) return this.children.map(function (c) { return c.textContent; }).join('');
    return this._text;
  }
  set textContent(v) {
    this.children = [];
    this._html = '';
    this._text = v == null ? '' : String(v);
  }
  get innerHTML() { return this._html; }
  set innerHTML(v) {
    this._html = v == null ? '' : String(v);
    this.children = [];
    this._text = '';
    if (this._html) parseInto(this, this._html);
  }
  appendChild(child) {
    if (!child) return child;
    if (child.parentNode && child.parentNode !== this) child.parentNode.removeChild(child);
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  removeChild(child) {
    const i = this.children.indexOf(child);
    if (i >= 0) { this.children.splice(i, 1); child.parentNode = null; }
    return child;
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  setAttribute(name, value) { setAttr(this, name, value); }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, String(name).toLowerCase()) ? this.attrs[String(name).toLowerCase()] : null; }
  removeAttribute(name) { delete this.attrs[String(name).toLowerCase()]; }
  hasAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, String(name).toLowerCase()); }
  addEventListener(type, fn) { (this._listeners[type] || (this._listeners[type] = [])).push(fn); }
  removeEventListener(type, fn) {
    const list = this._listeners[type] || [];
    const i = list.indexOf(fn);
    if (i >= 0) list.splice(i, 1);
  }
  dispatchEvent(ev) {
    if (!ev) ev = {};
    if (!ev.target) ev.target = this;
    if (!ev.preventDefault) ev.preventDefault = function () {};
    if (!ev.stopPropagation) ev.stopPropagation = function () { ev._stopped = true; };
    let node = this;
    while (node) {
      ev.currentTarget = node;
      const list = (node._listeners && node._listeners[ev.type]) ? node._listeners[ev.type].slice() : [];
      for (let i = 0; i < list.length; i++) list[i].call(node, ev);
      if (ev._stopped) break;
      node = node.parentNode || null;
    }
    return true;
  }
  click() {
    if (DOCUMENT) DOCUMENT.activeElement = this;
    this.dispatchEvent({ type: 'click', target: this });
  }
  focus() { if (DOCUMENT) DOCUMENT.activeElement = this; }
  scrollIntoView() {}
  showModal() { this.open = true; }
  close() { this.open = false; }
  matches(sel) { return simpleMatch(this, sel); }
  closest(sel) {
    let node = this;
    while (node && node.nodeType === 1) {
      if (simpleMatch(node, sel)) return node;
      node = node.parentNode;
    }
    return null;
  }
  querySelector(sel) { return queryWithin(this, sel)[0] || null; }
  querySelectorAll(sel) { return queryWithin(this, sel); }
}

function setAttr(el, name, value) {
  name = String(name).toLowerCase();
  el.attrs[name] = String(value);
  if (name === 'id') el.id = String(value);
  else if (name === 'class') el.className = value;
  else if (name === 'hidden') el.hidden = true;
  else if (name === 'disabled') el.disabled = true;
  else if (name === 'open') el.open = true;
  else if (name === 'value') el.value = value;
  else if (name === 'type') el.type = value;
  else if (name === 'href') el.href = value;
  else if (name === 'title') el.title = value;
  if (name.indexOf('data-') === 0) el.dataset[camel(name.slice(5))] = String(value);
}

function parseAttrs(text) {
  const attrs = Object.create(null);
  const re = /([^\s=\/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
  let m;
  while ((m = re.exec(text))) {
    if (!m[1]) continue;
    const val = m[2] != null ? m[2] : (m[3] != null ? m[3] : (m[4] != null ? m[4] : ''));
    attrs[m[1].toLowerCase()] = decodeEntities(val);
  }
  return attrs;
}

function appendText(parent, text) {
  if (!text) return;
  parent.children.push({ nodeType: 3, textContent: String(text), parentNode: parent });
}

function parseInto(root, source) {
  const tagRe = /<!--[\s\S]*?-->|<!doctype[^>]*>|<\/\s*([a-zA-Z][\w-]*)\s*>|<([a-zA-Z][\w-]*)((?:"[^"]*"|'[^']*'|[^>"'])*)>/gi;
  const stack = [root];
  let last = 0;
  let m;
  while ((m = tagRe.exec(source))) {
    if (m.index > last) {
      const text = source.slice(last, m.index);
      if (text) appendText(stack[stack.length - 1], decodeEntities(text));
    }
    last = tagRe.lastIndex;
    if (m[1]) {
      const closeTag = m[1].toUpperCase();
      for (let i = stack.length - 1; i > 0; i--) {
        if (stack[i].tagName === closeTag) { stack.length = i; break; }
      }
    } else if (m[2]) {
      const tag = m[2];
      const attrsText = m[3] || '';
      const el = new FakeElement(tag);
      const attrs = parseAttrs(attrsText);
      Object.keys(attrs).forEach(function (k) { setAttr(el, k, attrs[k]); });
      stack[stack.length - 1].appendChild(el);
      const selfClosing = /\/\s*$/.test(attrsText);
      if (!VOID_TAGS[el.tagName] && !selfClosing) stack.push(el);
    }
  }
  if (last < source.length) appendText(stack[stack.length - 1], decodeEntities(source.slice(last)));
}

function descendants(root) {
  const out = [];
  (function walk(n) {
    (n.children || []).forEach(function (c) {
      if (c.nodeType !== 1) return;
      out.push(c);
      walk(c);
    });
  })(root);
  return out;
}

function simpleMatch(el, sel) {
  sel = String(sel || '').trim();
  if (!sel || !el || el.nodeType !== 1) return false;
  if (sel.charAt(0) === '#') return el.id === sel.slice(1);
  let m = sel.match(/^([a-zA-Z][\w-]*)?(?:\.([\w-]+))?\[data-([\w-]+)(?:="([^"]*)")?\]$/);
  if (m) {
    if (m[1] && el.tagName !== m[1].toUpperCase()) return false;
    if (m[2] && !el.classList.contains(m[2])) return false;
    if (!Object.prototype.hasOwnProperty.call(el.dataset, camel(m[3]))) return false;
    return m[4] == null || el.dataset[camel(m[3])] === m[4];
  }
  m = sel.match(/^([a-zA-Z][\w-]*)?\.([\w-]+)$/);
  if (m) {
    if (m[1] && el.tagName !== m[1].toUpperCase()) return false;
    return el.classList.contains(m[2]);
  }
  return el.tagName === sel.toUpperCase();
}

function queryWithin(root, sel) {
  const s = String(sel || '').trim();
  if (!s || s.indexOf(' ') >= 0) return [];
  return descendants(root).filter(function (el) { return simpleMatch(el, s); });
}

function buildDom() {
  const doc = {
    _listeners: Object.create(null),
    activeElement: null,
    documentElement: null,
    querySelector: function (sel) { return doc.querySelectorAll(sel)[0] || null; },
    querySelectorAll: function (sel) {
      const s = String(sel || '').trim();
      if (!s) return [];
      const parts = s.split(/\s+/);
      if (parts.length === 1) return descendants(doc.documentElement).filter(function (el) { return simpleMatch(el, s); });
      if (parts.length === 2 && parts[0].charAt(0) === '#') {
        const root = doc.getElementById(parts[0].slice(1));
        if (!root) return [];
        return queryWithin(root, parts[1]);
      }
      return [];
    },
    getElementById: function (id) {
      const all = descendants(doc.documentElement);
      for (let i = 0; i < all.length; i++) if (all[i].id === id) return all[i];
      return null;
    },
    createElement: function (tag) { return new FakeElement(tag); },
    addEventListener: function (type, fn) { (doc._listeners[type] || (doc._listeners[type] = [])).push(fn); },
    removeEventListener: function (type, fn) {
      const list = doc._listeners[type] || [];
      const i = list.indexOf(fn);
      if (i >= 0) list.splice(i, 1);
    },
  };
  doc.documentElement = new FakeElement('html');
  doc.documentElement.parentNode = doc;
  return doc;
}

/* ---------------- fixtures (fictional sample data; no real candidate records) ---------------- */

const STATUSES = ['待评估', '已评估', '已投递', '已回复', '面试中', '已拒', 'Offer', '不投'];

function isoDay(offset) {
  const d = new Date();
  d.setDate(d.getDate() - (offset || 0));
  const p = function (n) { return String(n).padStart(2, '0'); };
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate());
}

function makeJob(id, title, status, decision, opts) {
  const o = opts || {};
  return {
    id: id,
    title: title,
    status: status,
    company: o.company || ('示例公司' + id),
    location: o.location || '上海·浦东',
    salary: o.salary || '20-30K',
    source: 'BOSS直聘',
    score: o.score === undefined ? null : o.score,
    verdict: o.verdict || '',
    tags: o.tags || ['抖音运营'],
    has_report: !!o.has_report,
    has_resume: !!o.has_resume,
    has_greeting: !!o.has_greeting,
    has_interview: !!o.has_interview,
    jd_len: o.jd_len === undefined ? 500 : o.jd_len,
    jd_quality: o.jd_quality || { level: 'ok', label: '完整' },
    jd_preview: o.preview !== undefined ? o.preview : ('这是 ' + title + ' 的岗位描述预览，负责抖音账号与千川投放。'),
    posted_at: o.posted_at || isoDay(0),
    first_seen_at: isoDay(0),
    created_at: isoDay(0) + 'T09:00:00',
    updated_at: isoDay(0) + 'T09:00:00',
    screen: {
      decision: decision,
      reasons: decision === 'exclude' ? ['时间：发布超过 30 天'] : [],
      warnings: o.warnings || (decision === 'review' ? ['薪资：范围低于底线'] : []),
      hits: [],
      overridden: !!o.overridden,
    },
    dups: [],
  };
}

function jobsFixture() {
  return [
    makeJob('j1', '抖音运营主管', '待评估', 'pass', { location: '上海·浦东', score: 82, has_report: true }),
    makeJob('j2', '抖音运营专员', '待评估', 'review', { location: '上海·徐汇' }),
    makeJob('j3', '抖音运营主管（杭州已排除）', '已投递', 'exclude', { location: '杭州·滨江' }),
    makeJob('j4', '直播运营主管', '已评估', 'pass', { location: '上海·静安', score: 76 }),
    makeJob('j5', '千川投手', '已评估', 'review', { location: '杭州·余杭', posted_at: isoDay(60), has_report: true }),
    makeJob('j6', '内容运营负责人', '面试中', 'pass', { location: '上海·黄浦', overridden: true }),
  ];
}

function configFixture() {
  return {
    capture_token: 'test-token',
    statuses: STATUSES,
    verdicts: ['推荐', '可看'],
    city_include: ['上海', '杭州'],
  };
}

/* ---------------- app loader ---------------- */

function flush(n) {
  const out = [];
  for (let i = 0; i < (n || 30); i++) out.push(new Promise(function (r) { setImmediate(r); }));
  return Promise.all(out);
}
function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

async function makeApp() {
  const document = buildDom();
  DOCUMENT = document;
  parseInto(document.documentElement, html);
  const calls = [];
  async function fetchMock(url, opts) {
    const path = String(url).split('?')[0];
    calls.push({ path: path, method: (opts && opts.method) || 'GET' });
    if (path === '/api/config') return { status: 200, data: configFixture() };
    if (path === '/api/jobs') {
      if (scenario === 'load_error') return { status: 500, data: { ok: false, error: '测试读取失败' } };
      if (scenario === 'empty_library') return { status: 200, data: { ok: true, jobs: [] } };
      if (scenario === 'empty_state_guidance') {
        return { status: 200, data: { ok: true, jobs: jobsFixture().filter(function (j) { return j.screen.decision !== 'exclude'; }) } };
      }
      if (scenario === 'dashboard_empty') return { status: 200, data: { ok: true, jobs: [] } };
      if (scenario === 'dashboard_no_candidate') {
        return { status: 200, data: { ok: true, jobs: [
          makeJob('j1', '抖音运营主管', '不投', 'pass', { score: 82 }),
          makeJob('j2', '抖音运营专员', '已拒', 'review'),
          makeJob('j3', '抖音运营主管（杭州已排除）', '已投递', 'exclude', { location: '杭州·滨江' }),
        ] } };
      }
      if (scenario === 'dashboard_all_excluded') {
        return { status: 200, data: { ok: true, jobs: [
          makeJob('e1', '抖音运营主管（已排除）', '待评估', 'exclude', { location: '杭州·滨江' }),
          makeJob('e2', '千川投手（已排除）', '待评估', 'exclude', { location: '北京·朝阳' }),
          makeJob('e3', '内容运营（已排除）', '待评估', 'exclude', { location: '广州·天河' }),
        ] } };
      }
      if (scenario === 'dashboard_unknown_status') {
        return { status: 200, data: { ok: true, jobs: [makeJob('u1', '海外投放负责人', '待跟进', 'pass', { company: '示例海外公司' })] } };
      }
      if (scenario === 'dashboard_review_regressions') {
        return { status: 200, data: { ok: true, jobs: [
          makeJob('r1', '抖音运营（链接是搜索页）', '面试中', 'review', {
            location: '上海·黄浦', jd_len: 0, preview: '',
            warnings: ['JD 正文很短，可能没抓全 — 建议编辑补充'],
            jd_quality: { level: 'not_job', label: '这看起来是招聘首页 / 搜索页，不是岗位详情页' } }),
          makeJob('r2', '千川投手（有报告暂无分）', '已评估', 'pass', { has_report: true }),
          makeJob('r3', '直播运营负责人（手动评分）', '已评估', 'pass', { score: 77 }),
          makeJob('r6', '内容运营（状态已评估但无记录）', '已评估', 'pass'),
          makeJob('r4', '内容运营主管（待评估但有记录）', '待评估', 'pass', { score: 91, has_report: true }),
          makeJob('r5', '短视频运营（待评估无记录）', '待评估', 'review'),
          makeJob('r7', '已拒岗位（不计节奏）', '已拒', 'pass', { score: 60 }),
          makeJob('r8', '不投岗位（不计节奏）', '不投', 'pass'),
        ] } };
      }
      return { status: 200, data: { ok: true, jobs: jobsFixture() } };
    }
    throw new Error('unexpected fetch in harness: ' + path);
  }
  const context = {
    document: document,
    location: { origin: 'http://jobkit.test', href: 'http://jobkit.test/', pathname: '/', reload: function () {} },
    fetch: async function (url, opts) {
      const out = await fetchMock(url, opts);
      return {
        ok: out.status >= 200 && out.status < 300,
        status: out.status,
        json: async function () { return out.data; },
        text: async function () { return JSON.stringify(out.data); },
      };
    },
    setTimeout: setTimeout,
    clearTimeout: clearTimeout,
    console: { error: function () {}, log: console.log, warn: console.warn },
    encodeURIComponent: encodeURIComponent,
    decodeURIComponent: decodeURIComponent,
    encodeURI: encodeURI,
    decodeURI: decodeURI,
    navigator: {},
    Promise: Promise,
  };
  vm.createContext(context);
  vm.runInContext(jsSrc, context, { filename: 'ui/dashboard.js' });
  await flush(40);
  return { document: document, calls: calls };
}

function byId(app, id) { return app.document.getElementById(id); }
function all(app, hostId, sel) { return byId(app, hostId).querySelectorAll(sel); }
function findBtn(app, hostId, key, value) {
  return all(app, hostId, 'button[data-' + key + ']').filter(function (b) { return b.dataset[key] === value; })[0] || null;
}
function summaryText(app) { return norm(byId(app, 'list-summary').textContent); }
function listText(app) { return norm(byId(app, 'job-list').textContent); }
function cards(app) { return all(app, 'job-list', '.job-card'); }
function chipText(btn) { return norm(btn.textContent); }

function assertPressedState(app, hostId, key, expected) {
  const btns = all(app, hostId, 'button[data-' + key + ']');
  assert(btns.length > 0, hostId + ' 没有按钮');
  btns.forEach(function (b) {
    assert(b.hasAttribute('aria-pressed'), hostId + ' 按钮缺少 aria-pressed：' + chipText(b));
    eq(b.getAttribute('aria-pressed'), b.classList.contains('on') ? 'true' : 'false',
       hostId + ' 的 aria-pressed 与 .on 选中态应一致：' + chipText(b));
    eq(b.getAttribute('aria-controls'), 'job-list', hostId + ' 按钮应 aria-controls=job-list');
  });
  const pressed = btns.filter(function (b) { return b.getAttribute('aria-pressed') === 'true'; });
  eq(pressed.length, 1, hostId + ' 应恰好只有一个已按下按钮');
  eq(pressed[0].dataset[key], expected, hostId + ' 选中的应是 ' + expected);
  return btns;
}

/* ---------------- scenarios ---------------- */

async function scenarioDefaultView() {
  const app = await makeApp();
  const doc = app.document;

  // 1) 默认状态筛选：全部选中，所有按钮都有 aria-pressed / aria-controls。
  const filterBtns = assertPressedState(app, 'filters', 'filter', '全部');
  eq(filterBtns.length, 1 + STATUSES.length, '状态筛选按钮数');
  const ftext = filterBtns.map(chipText);
  includes(ftext.join(' | '), '全部6', '全部计数');
  includes(ftext.join(' | '), '待评估2', '待评估计数');
  includes(ftext.join(' | '), '已评估2', '已评估计数');
  includes(ftext.join(' | '), '已投递1', '已投递计数');
  includes(ftext.join(' | '), '面试中1', '面试中计数');

  // 2) 默认粗筛：可看选中；可看 5（含待确认 2 + 手动放行），已排除 1。
  const ruleBtns = assertPressedState(app, 'rule-filters', 'rule', 'view');
  eq(ruleBtns.length, 4, '粗筛按钮数');
  const rtext = ruleBtns.map(chipText);
  includes(rtext.join(' | '), '全部6', '粗筛全部计数');
  includes(rtext.join(' | '), '可看5', '默认可看计数应排除已排除');
  includes(rtext.join(' | '), '待确认2', '待确认计数');
  includes(rtext.join(' | '), '已排除1', '已排除计数');
  assert(ruleBtns[1].getAttribute('title').indexOf('未被排除') >= 0, '可看按钮保留提示');

  // 3) 默认只显示可看：已排除岗位不出现，但要有一行文字说明被隐藏了多少。
  const shown = cards(app);
  eq(shown.length, 5, '默认可看应显示 5 条');
  const shownText = listText(app);
  excludes(shownText, '抖音运营主管（杭州已排除）', '默认视图不应出现已排除岗位');
  includes(shownText, '抖音运营主管', '可看岗位应出现');
  includes(shownText, '抖音运营专员', '待确认岗位应出现在可看里');
  includes(shownText, '内容运营负责人', '已手动放行的岗位应出现在可看里');
  includes(shownText, '已手动放行', '手动放行标记保留');
  eq(summaryText(app), '显示 5 / 6 个岗位 · 粗筛「可看」默认隐藏了 1 个已排除岗位');

  // 4) 统计仍按全量岗位计算，四格与底线颜色保留。
  const stats = all(app, 'stats', '.stat');
  eq(stats.length, 4, '统计四格');
  eq(stats.map(function (s) { return norm(s.querySelector('.n').textContent); }).join(','), '2,2,1,1', '统计数字');
  includes(norm(stats[0].textContent), '待评估 · 等你发起');
  includes(norm(stats[3].textContent), '面试中 / Offer');
  eq(norm(stats[0].querySelector('.l-more').textContent), '· 等你发起', '统计长后缀可单独在窄屏隐藏');
  eq(stats[3].querySelector('.l-more'), null, '本来就没有后缀的第四格不包 span');
  stats.forEach(function (s) { assert(s.getAttribute('style').indexOf('--bar:') >= 0, '统计底线颜色保留'); });

  // 5) 播报：结果摘要 role=status；整列不再 aria-live；加载的占位已被替换。
  const summary = byId(app, 'list-summary');
  eq(summary.getAttribute('role'), 'status');
  eq(summary.getAttribute('aria-live'), 'polite');
  eq(byId(app, 'job-list').getAttribute('aria-live'), null, '整列不再 aria-live，避免逐条播报');
  excludes(listText(app), '正在打开你的岗位库', '加载占位应被替换');

  // 6) 书签按钮与城市筛选初始化未被破坏。
  includes(byId(app, 'bookmarklet').getAttribute('href'), 'javascript:', '书签代码仍生成');
  eq(byId(app, 'city-filter-wrap').hidden, false, '有城市配置时显示城市筛选');
  eq(byId(app, 'city-filter').value, '', '城市默认全部');
  includes(byId(app, 'city-filter').innerHTML, '<option value="上海">上海</option>');
  console.log('PASS default_view');
}

async function scenarioRuleToggleAndFocus() {
  const app = await makeApp();
  const doc = app.document;

  // 键盘/点击切到「已排除」：重绘后焦点留在新按钮上。
  const oldExclude = findBtn(app, 'rule-filters', 'rule', 'exclude');
  oldExclude.click();
  const exclude = findBtn(app, 'rule-filters', 'rule', 'exclude');
  assert(exclude && exclude !== oldExclude, '粗筛按钮应随状态重绘');
  assertPressedState(app, 'rule-filters', 'rule', 'exclude');
  eq(exclude.getAttribute('aria-pressed'), 'true');
  eq(exclude.classList.contains('on'), true);
  eq(findBtn(app, 'rule-filters', 'rule', 'view').getAttribute('aria-pressed'), 'false');
  eq(doc.activeElement, exclude, '焦点应移到重绘后的「已排除」按钮');
  let list = cards(app);
  eq(list.length, 1, '已排除只显示 1 条');
  includes(listText(app), '抖音运营主管（杭州已排除）');
  includes(listText(app), '已排除');
  excludes(listText(app), '直播运营主管');
  eq(summaryText(app), '显示 1 / 6 个岗位 · 当前粗筛：已排除');

  // 切到「全部」：6 条都在，已排除卡片仍带 is-excluded 弱化样式。
  findBtn(app, 'rule-filters', 'rule', 'all').click();
  const allBtn = findBtn(app, 'rule-filters', 'rule', 'all');
  assertPressedState(app, 'rule-filters', 'rule', 'all');
  eq(doc.activeElement, allBtn, '焦点应留在「全部」按钮');
  list = cards(app);
  eq(list.length, 6, '全部应显示 6 条');
  const excludedCard = list.filter(function (c) { return c.textContent.indexOf('杭州已排除') >= 0; })[0];
  assert(excludedCard, '全部视图里应能找到已排除卡片');
  assert(excludedCard.classList.contains('is-excluded'), '已排除卡片保留弱化样式');
  eq(summaryText(app), '显示 6 / 6 个岗位 · 当前粗筛：全部');

  // 切回「可看」：又只剩 5 条，说明默认隐藏行为可逆、状态可发现。
  findBtn(app, 'rule-filters', 'rule', 'view').click();
  assertPressedState(app, 'rule-filters', 'rule', 'view');
  eq(doc.activeElement, findBtn(app, 'rule-filters', 'rule', 'view'));
  eq(cards(app).length, 5);
  eq(summaryText(app), '显示 5 / 6 个岗位 · 粗筛「可看」默认隐藏了 1 个已排除岗位');

  // 状态筛选：待评估 2 条；aria-pressed 更新、焦点保持、摘要叠加说明。
  findBtn(app, 'filters', 'filter', '待评估').click();
  const pendingBtn = findBtn(app, 'filters', 'filter', '待评估');
  assertPressedState(app, 'filters', 'filter', '待评估');
  eq(doc.activeElement, pendingBtn, '焦点应留在重绘后的状态按钮');
  eq(findBtn(app, 'filters', 'filter', '全部').getAttribute('aria-pressed'), 'false');
  eq(cards(app).length, 2, '待评估 2 条');
  eq(summaryText(app), '显示 2 / 6 个岗位 · 粗筛「可看」默认隐藏了 1 个已排除岗位 · 另按 状态「待评估」筛选');

  // 选「已投递」：该状态唯一岗位被默认「可看」隐藏，空状态要定向建议切粗筛栏。
  findBtn(app, 'filters', 'filter', '已投递').click();
  assertPressedState(app, 'filters', 'filter', '已投递');
  eq(cards(app).length, 0, '可看 + 已投递 应为空');
  includes(listText(app), '这一格是空的');
  includes(listText(app), '粗筛「可看」默认会隐藏已排除的岗位');
  includes(listText(app), '切到上方粗筛栏的「全部」或「已排除」');
  includes(listText(app), '清空筛选');
  eq(summaryText(app), '显示 0 / 6 个岗位 · 粗筛「可看」默认隐藏了 1 个已排除岗位 · 另按 状态「已投递」筛选');

  // 在「已投递」下切「全部」：唯一一条出现，摘要注明当前范围与状态条件。
  findBtn(app, 'rule-filters', 'rule', 'all').click();
  assertPressedState(app, 'rule-filters', 'rule', 'all');
  eq(cards(app).length, 1, '全部 + 已投递 = 1 条');
  includes(listText(app), '抖音运营主管（杭州已排除）');
  eq(summaryText(app), '显示 1 / 6 个岗位 · 当前粗筛：全部 · 另按 状态「已投递」筛选');

  // 状态回到「全部」：6 条。
  findBtn(app, 'filters', 'filter', '全部').click();
  assertPressedState(app, 'filters', 'filter', '全部');
  eq(cards(app).length, 6);
  eq(summaryText(app), '显示 6 / 6 个岗位 · 当前粗筛：全部');

  // 清空筛选按钮只在空状态出现；换到 全部+不投（0 条）点它，应回到默认可看 5 条。
  // 此时当前粗筛不是可看，空状态不该再建议切换粗筛，只提示放宽状态/时间/城市。
  findBtn(app, 'filters', 'filter', '不投').click();
  eq(cards(app).length, 0);
  includes(listText(app), '这一格是空的');
  includes(listText(app), '可以换个状态、时间或城市条件');
  excludes(listText(app), '切到上方粗筛栏', '当前粗筛是全部，空状态不应建议切换粗筛');
  excludes(listText(app), '粗筛「可看」默认会隐藏', '当前粗筛不是可看，不该出现默认隐藏解释');
  const clear = byId(app, 'job-list').querySelector('[data-action="clear-filter"]');
  assert(clear, '空状态应提供清空筛选');
  clear.click();
  assertPressedState(app, 'rule-filters', 'rule', 'view');
  assertPressedState(app, 'filters', 'filter', '全部');
  eq(cards(app).length, 5, '清空筛选后回到默认可看');
  eq(summaryText(app), '显示 5 / 6 个岗位 · 粗筛「可看」默认隐藏了 1 个已排除岗位');
  console.log('PASS rule_toggle_and_focus');
}

async function scenarioCitySearchTime() {
  const app = await makeApp();
  const doc = app.document;

  // 城市：上海（可看中 4 条）。
  const city = byId(app, 'city-filter');
  city.value = '上海';
  city.dispatchEvent({ type: 'change', target: city });
  eq(cards(app).length, 4, '上海（可看）4 条');
  includes(listText(app), '抖音运营主管');
  excludes(listText(app), '千川投手', '杭州岗位应被城市筛选过滤');
  eq(summaryText(app), '显示 4 / 6 个岗位 · 粗筛「可看」默认隐藏了 1 个已排除岗位 · 另按 城市「上海」筛选');
  city.value = '';
  city.dispatchEvent({ type: 'change', target: city });
  eq(cards(app).length, 5, '城市恢复全部');

  // 关键词：主管 → 可看中 j1、j4；已排除的 j3 不出现。
  const search = byId(app, 'search');
  search.value = '主管';
  search.dispatchEvent({ type: 'input', target: search });
  await sleep(180);
  eq(cards(app).length, 2, '关键词 主管（可看）2 条');
  const kwList = listText(app);
  includes(kwList, '抖音运营主管');
  includes(kwList, '直播运营主管');
  excludes(kwList, '抖音运营主管（杭州已排除）', '搜索不应绕过默认可看');
  eq(summaryText(app), '显示 2 / 6 个岗位 · 粗筛「可看」默认隐藏了 1 个已排除岗位 · 另按 关键词「主管」筛选');
  search.value = '';
  search.dispatchEvent({ type: 'input', target: search });
  await sleep(180);
  eq(cards(app).length, 5, '清空关键词恢复 5 条');

  // 时间：30 天内发布 → j5（60 天前，待确认）被过滤；可看剩 4 条。
  const time = byId(app, 'time-filter');
  time.value = 'post30';
  time.dispatchEvent({ type: 'change', target: time });
  eq(cards(app).length, 4, '30 天内发布（可看）4 条');
  excludes(listText(app), '千川投手', '超期岗位应被时间筛选过滤');
  includes(listText(app), '抖音运营专员');
  eq(summaryText(app), '显示 4 / 6 个岗位 · 粗筛「可看」默认隐藏了 1 个已排除岗位 · 另按 时间筛选');
  time.value = '';
  time.dispatchEvent({ type: 'change', target: time });
  eq(cards(app).length, 5, '时间恢复不限');

  // 条件叠加：城市上海 + 关键词 主管 → 2 条，摘要列出两个条件。
  city.value = '上海';
  city.dispatchEvent({ type: 'change', target: city });
  search.value = '主管';
  search.dispatchEvent({ type: 'input', target: search });
  await sleep(180);
  eq(cards(app).length, 2, '上海 + 主管 2 条');
  eq(summaryText(app), '显示 2 / 6 个岗位 · 粗筛「可看」默认隐藏了 1 个已排除岗位 · 另按 关键词「主管」、城市「上海」筛选');
  console.log('PASS city_search_time');
}

async function scenarioEmptyLibrary() {
  const app = await makeApp();
  const doc = app.document;
  eq(cards(app).length, 0);
  eq(summaryText(app), '岗位库暂无岗位');
  includes(listText(app), '岗位库还是空的');
  includes(listText(app), '页尾「三步用起来」');
  includes(listText(app), '＋ 收第一个岗位');
  const stats = all(app, 'stats', '.stat');
  eq(stats.map(function (s) { return norm(s.querySelector('.n').textContent); }).join(','), '0,0,0,0');
  assertPressedState(app, 'filters', 'filter', '全部');
  assertPressedState(app, 'rule-filters', 'rule', 'view');
  const ftext = all(app, 'filters', 'button[data-filter]').map(chipText).join(' | ');
  includes(ftext, '全部0');
  const rtext = all(app, 'rule-filters', 'button[data-rule]').map(chipText).join(' | ');
  includes(rtext, '全部0');
  includes(rtext, '可看0');
  includes(rtext, '已排除0');
  console.log('PASS empty_library');
}

async function scenarioEmptyStateGuidance() {
  const app = await makeApp();
  const doc = app.document;
  // 样本里没有已排除岗位：默认可看 5 条，摘要说明当前没有已排除岗位。
  eq(cards(app).length, 5, '无已排除岗位时可看应显示全部 5 条');
  includes(summaryText(app), '粗筛「可看」当前没有已排除岗位');

  // 可看 + 不投（0 条）且没有已排除岗位：即使当前是可看，也不该建议切到全部/已排除。
  findBtn(app, 'filters', 'filter', '不投').click();
  eq(cards(app).length, 0, '可看 + 不投（无已排除）应为空');
  includes(listText(app), '这一格是空的');
  includes(listText(app), '可以换个状态、时间或城市条件');
  includes(listText(app), '清空筛选');
  excludes(listText(app), '切到上方粗筛栏', '没有已排除岗位时，可看也不该建议切到全部/已排除');
  excludes(listText(app), '粗筛「可看」默认会隐藏', '没有已排除岗位时不该解释默认隐藏');

  // 当前粗筛为「已排除」且为空：不是可看，同样只给通用建议。
  findBtn(app, 'rule-filters', 'rule', 'exclude').click();
  assertPressedState(app, 'rule-filters', 'rule', 'exclude');
  eq(cards(app).length, 0, '无已排除岗位时粗筛「已排除」为空');
  includes(listText(app), '这一格是空的');
  includes(listText(app), '可以换个状态、时间或城市条件');
  excludes(listText(app), '切到上方粗筛栏', '当前粗筛不是可看，空状态不应建议切换粗筛');

  // 当前粗筛为「全部」且为空：同样不出现粗筛切换建议。
  findBtn(app, 'rule-filters', 'rule', 'all').click();
  assertPressedState(app, 'rule-filters', 'rule', 'all');
  eq(cards(app).length, 0, '无已排除岗位时，全部 + 不投 仍为空');
  includes(listText(app), '可以换个状态、时间或城市条件');
  excludes(listText(app), '切到上方粗筛栏');
  console.log('PASS empty_state_guidance');
}

async function scenarioLoadError() {
  const app = await makeApp();
  const doc = app.document;
  eq(summaryText(app), '岗位库没打开');
  includes(listText(app), '岗位库没打开');
  includes(listText(app), '测试读取失败');
  includes(listText(app), '重新加载');
  assert(byId(app, 'job-list').querySelector('[data-action="reload"]'), '错误态保留重新加载按钮');
  eq(all(app, 'stats', '.stat').length, 0, '错误时不残留加载中的占位统计');
  eq(byId(app, 'filters').children.length, 0, '错误时不渲染状态筛选');
  eq(byId(app, 'list-summary').getAttribute('role'), 'status');
  console.log('PASS load_error');
}

/* ---------------- 今日驾驶舱（A 方向）场景 ---------------- */

function dashText(app, id) { return norm(byId(app, id).textContent); }

async function scenarioDashboardOverview() {
  const app = await makeApp();

  // 首屏只读本地配置与岗位，不碰 AI / 投递 / 联系。
  eq(app.calls.map(function (c) { return c.method + ' ' + c.path; }).join(','),
     'GET /api/config,GET /api/jobs', '首屏只读取本地配置与岗位');

  // 日期用真实当天，不写死概念稿的「12 月 26 日」。
  const now = new Date();
  const week = '日一二三四五六'.charAt(now.getDay());
  includes(dashText(app, 'brief-date'), (now.getMonth() + 1) + ' 月 ' + now.getDate() + ' 日 · 周' + week);

  // 旧胶囊侧栏的周轨迹/日期已由统一 A 外壳取代，不再保留死 DOM。
  eq(byId(app, 'week-bars'), null, '统一外壳已移除旧侧栏周轨迹');
  eq(byId(app, 'nav-queue-count'), null, '统一外壳已移除旧侧栏队列计数');

  // 节奏口径：在跟候选 5 条（可看且未归档）；有评分/报告的 3 条（j1 82+报告、j4 76、j5 仅报告）。
  eq(dashText(app, 'pace-label'), '3 / 5 已有评分/报告');
  eq(byId(app, 'pace-fill').style.width, '60%');
  eq(byId(app, 'pace-track').getAttribute('aria-valuenow'), '60');
  eq(byId(app, 'pace-track').getAttribute('aria-valuetext'), '3 / 5 条已有评分或报告');
  includes(dashText(app, 'pace-note'), '在跟候选 5 条：3 条已有评分或报告（60%）');
  includes(dashText(app, 'pace-note'), '其余 2 条还没有评分或报告');

  // 今日下一步第一条：面试中的 j6 —— 没有评分、没有报告，必须说尚未评估。
  includes(dashText(app, 'next-title'), '内容运营负责人');
  excludes(dashText(app, 'next-title'), '92', '不能出现概念稿的分数');
  const sub = dashText(app, 'next-sub');
  includes(sub, '它现在在「面试中」');
  includes(sub, '目前还没有评估记录');
  includes(sub, '记录更新于 ');
  const facts = dashText(app, 'next-facts');
  includes(facts, '示例公司j6');
  includes(facts, '上海·黄浦');
  includes(facts, '20-30K');
  includes(facts, 'BOSS直聘');
  includes(facts, '评估尚未评估');
  excludes(facts, '已有评分');
  const actions = byId(app, 'next-actions');
  includes(norm(actions.textContent), '打开岗位准备面试 →');
  includes(norm(actions.textContent), '候选 1 / 5');
  eq(actions.querySelector('.next-go').getAttribute('href'), '/job/j6');
  assert(actions.querySelector('.next-swap'), '候选多于 1 条时提供换一条');
  eq(dashText(app, 'next-fine'), '排序只看状态与时间，不是 AI 推荐，也不代表匹配度。');
  const kicker = norm(byId(app, 'next-card').querySelector('.next-kicker').textContent);
  includes(kicker, '按「状态 → 时间」规则排出');
  includes(kicker, '不是 AI 评分');

  // 决策前检查单 + 印章：没评估就写没评估，不编证据。
  const gate = dashText(app, 'gate-list');
  includes(gate, '缺的会留空');
  includes(gate, '尚未评估 — 还没有评分或报告');
  includes(gate, '没有自动投递或联系入口');
  includes(dashText(app, 'gate-stamp'), '尚未评估');
  includes(dashText(app, 'gate-stamp'), '没有评分与报告');

  // 右栏「当前这条」五项都照实说没有。
  eq(all(app, 'rail-facts', '.is-on').length, 0, 'j6 没有评分/报告/简历/开场白/面试准备');
  eq(all(app, 'rail-facts', '.is-off').length, 5);
  includes(dashText(app, 'rail-facts'), '评分尚未评估');
  includes(dashText(app, 'rail-facts'), '评估报告暂无');
  includes(dashText(app, 'rail-facts'), '定制简历暂无');
  includes(dashText(app, 'rail-facts'), '开场白暂无');
  includes(dashText(app, 'rail-facts'), '面试准备暂无');

  // 队列：可看 5 张卡；缺评分的卡显示「— 待评分」，不编数字。
  eq(all(app, 'job-list', '.job-card').length, 5, '默认只显示 5 条可看岗位');
  const cardTitles = cards(app).map(function (c) { return norm(c.querySelector('h3').textContent); });
  includes(cardTitles.join(' | '), '内容运营负责人');
  excludes(cardTitles.join(' | '), '杭州已排除', '默认不显示已排除岗位');
  const noScore = cards(app).filter(function (c) {
    const s = c.querySelector('.job-score');
    return !!(s && s.classList.contains('empty'));
  });
  eq(noScore.length, 3, 'j2 / j5 / j6 缺评分应显示待评分');
  includes(norm(noScore[0].textContent), '—待评分');
  const scored = cards(app).filter(function (c) {
    const s = c.querySelector('.job-score');
    return !!(s && !s.classList.contains('empty'));
  });
  eq(scored.length, 2, '有分数的只有 j1 / j4');
  const j1card = cards(app).filter(function (c) { return c.getAttribute('href') === '/job/j1'; })[0];
  assert(j1card, '应能定位到 j1 卡片');
  eq(norm(j1card.querySelector('.job-score').textContent), '82分');
  includes(listText(app), '评估已出');
  eq(dashText(app, 'queue-count'), '5 条在跟');
  console.log('PASS dashboard_overview');
}

async function scenarioDashboardNextCycle() {
  const app = await makeApp();
  const doc = app.document;
  function swap() { return byId(app, 'next-actions').querySelector('.next-swap'); }
  function go() { return byId(app, 'next-actions').querySelector('.next-go'); }
  function count() { return norm(byId(app, 'next-actions').querySelector('.next-count').textContent); }

  // 初始：面试中 j6 → 无评分无报告
  includes(dashText(app, 'next-title'), '内容运营负责人');
  eq(count(), '候选 1 / 5');

  // 换一条 → j4：有评分 76、无报告
  const firstBtn = swap();
  firstBtn.click();
  includes(dashText(app, 'next-title'), '直播运营主管');
  includes(dashText(app, 'next-sub'), '已有评估记录（已有评分 76）');
  includes(dashText(app, 'next-facts'), '已有评分 76');
  includes(dashText(app, 'gate-stamp'), '已有记录');
  includes(dashText(app, 'gate-list'), '已有评分 76 — 只是参考，结论由你判断');
  const rail1 = dashText(app, 'rail-facts');
  includes(rail1, '评分76 分');
  includes(rail1, '评估报告暂无');
  eq(all(app, 'rail-facts', '.is-on').length, 1, 'j4 只有评分一项为已有');
  eq(go().getAttribute('href'), '/job/j4');
  eq(count(), '候选 2 / 5');
  eq(doc.activeElement, swap(), '换一条后焦点应回到新的按钮');

  // 再换 → j5：有评估报告但无评分（不能拿状态冒充分数）
  swap().click();
  includes(dashText(app, 'next-title'), '千川投手');
  includes(dashText(app, 'next-sub'), '已有评估记录（评估报告已出，暂无评分）');
  includes(dashText(app, 'next-sub'), '状态标为已评估');
  const rail2 = dashText(app, 'rail-facts');
  includes(rail2, '评分暂无评分');
  excludes(rail2, '评分尚未评估', '有报告无评分时不能写「尚未评估」');
  includes(rail2, '评估报告已生成');
  eq(all(app, 'rail-facts', '.is-on').length, 1, 'j5 只有报告一项为已有');
  includes(dashText(app, 'gate-stamp'), '已有记录');
  eq(count(), '候选 3 / 5');

  // 再换 → j1：有评分 82 + 评估报告
  swap().click();
  includes(dashText(app, 'next-title'), '抖音运营主管');
  includes(dashText(app, 'next-sub'), '它现在在「待评估」，但记录里已有评分 82、评估报告；状态还没更新，要不要改由你决定。');
  excludes(dashText(app, 'next-sub'), '还没有评估记录', '已有 82 分和报告时不能再说还没有评估记录');
  const rail3 = dashText(app, 'rail-facts');
  includes(rail3, '评分82 分');
  includes(rail3, '评估报告已生成');
  eq(all(app, 'rail-facts', '.is-on').length, 2, 'j1 有评分与报告两项');
  eq(count(), '候选 4 / 5');

  // 再换 → j2：待评估、无分数
  swap().click();
  includes(dashText(app, 'next-title'), '抖音运营专员');
  includes(dashText(app, 'next-sub'), '它现在在「待评估」：还没有评估记录，打开 JD 再决定要不要发起评估。');
  excludes(dashText(app, 'next-sub'), '目前还没有评估记录', '待评估无记录时不要重复说两遍没有评估记录');
  eq(all(app, 'rail-facts', '.is-on').length, 0);
  eq(count(), '候选 5 / 5');

  // 循环回第一条
  swap().click();
  includes(dashText(app, 'next-title'), '内容运营负责人');
  eq(count(), '候选 1 / 5');
  eq(doc.activeElement, swap(), '最后一轮焦点仍在新的按钮');
  eq(app.calls.length, 2, '换一条只读本地状态，不发起任何 AI 或写请求');
  eq(app.calls.map(function (c) { return c.method; }).join(','), 'GET,GET');
  console.log('PASS dashboard_next_cycle');
}

async function scenarioDashboardEmpty() {
  const app = await makeApp();
  eq(dashText(app, 'next-title'), '先收一条岗位，再谈下一步。');
  includes(dashText(app, 'next-sub'), '岗位库还是空的');
  eq(byId(app, 'next-facts').children.length, 0, '空库不摆任何假事实');
  const act = norm(byId(app, 'next-actions').textContent);
  includes(act, '＋ 收第一个岗位');
  includes(act, '看怎么用');
  const gate = dashText(app, 'gate-list');
  includes(gate, '没记录，就不摆出来');
  includes(gate, '尚未评估 — 还没有评分或报告');
  includes(dashText(app, 'gate-stamp'), '还不急');
  eq(all(app, 'rail-facts', '.is-off').length, 5, '空库右栏五项都应是—');
  eq(all(app, 'rail-facts', '.is-on').length, 0);
  eq(dashText(app, 'pace-label'), '还没有在跟候选');
  eq(byId(app, 'pace-fill').style.width, '0%');
  eq(byId(app, 'pace-track').getAttribute('aria-valuenow'), '0');
  eq(byId(app, 'pace-track').getAttribute('aria-valuetext'), '暂无在跟候选');
  includes(dashText(app, 'pace-note'), '还没有可看的岗位记录');
  eq(dashText(app, 'queue-count'), '还没有岗位');
  // 空库的「今日下一步」按钮真的能打开收岗位弹窗。
  byId(app, 'next-actions').querySelector('button[data-action="open-add"]').click();
  eq(byId(app, 'add-dialog').open, true, '空库首页的「收第一个岗位」应打开弹窗');
  console.log('PASS dashboard_empty');
}

async function scenarioDashboardNoCandidate() {
  const app = await makeApp();
  eq(dashText(app, 'next-title'), '队列里暂时没有要推进的岗位。');
  const sub = dashText(app, 'next-sub');
  includes(sub, '可看队列里还有 2 条');
  includes(sub, '都已归档（已拒 / 不投）');
  const actions = byId(app, 'next-actions');
  includes(norm(actions.textContent), '去岗位队列看看 ↓');
  eq(actions.querySelector('a').getAttribute('href'), '#queue');
  excludes(norm(actions.textContent), '换一条看', '没有候选时不提供换一条');
  includes(dashText(app, 'gate-stamp'), '暂时没有在跟的');
  eq(all(app, 'rail-facts', '.is-off').length, 5);
  eq(all(app, 'rail-facts', '.is-on').length, 0);
  // 节奏只算「在跟候选」：已拒 / 不投即使有分有报告，也不进分母、不算「尚未评估」。
  eq(dashText(app, 'pace-label'), '还没有在跟候选', '只剩已归档岗位时，在跟候选为 0，不能把已拒/不投当尚未评估');
  eq(byId(app, 'pace-track').getAttribute('aria-valuenow'), '0');
  eq(byId(app, 'pace-track').getAttribute('aria-valuetext'), '暂无在跟候选');
  const noCandNote = dashText(app, 'pace-note');
  includes(noCandNote, '当前没有在跟候选；已归档或已排除的岗位不计入队列节奏。');
  excludes(noCandNote, '尚未评估', '已归档岗位不能被算作尚未评估');
  excludes(noCandNote, '已有评分或评估报告', '已归档岗位的评分/报告不计入节奏');
  eq(dashText(app, 'queue-count'), '0 条在跟');
  eq(all(app, 'job-list', '.job-card').length, 2, '已归档的岗位仍留在队列列表里');
  includes(listText(app), '不投');
  console.log('PASS dashboard_no_candidate');
}

async function scenarioDashboardAllExcluded() {
  const app = await makeApp();
  eq(dashText(app, 'next-title'), '队列里暂时没有要推进的岗位。');
  const sub = dashText(app, 'next-sub');
  includes(sub, '3 条岗位都被粗筛排除了');
  includes(sub, '切到「全部」或「已排除」');
  excludes(sub, '可看队列里还有');
  eq(byId(app, 'next-actions').querySelector('a').getAttribute('href'), '#queue');
  eq(all(app, 'rail-facts', '.is-off').length, 5);
  eq(dashText(app, 'pace-label'), '还没有在跟候选');
  includes(dashText(app, 'pace-note'), '当前没有在跟候选；已归档或已排除的岗位不计入队列节奏。');
  excludes(dashText(app, 'pace-note'), '尚未评估', '被粗筛排除的岗位不能算作尚未评估');
  eq(byId(app, 'pace-track').getAttribute('aria-valuenow'), '0');
  eq(dashText(app, 'queue-count'), '0 条在跟');
  console.log('PASS dashboard_all_excluded');
}

async function scenarioDashboardUnknownStatus() {
  const app = await makeApp();
  includes(dashText(app, 'next-title'), '海外投放负责人');
  const sub = dashText(app, 'next-sub');
  includes(sub, '它现在在「待跟进」');
  includes(sub, '按你的节奏推进就好');
  includes(sub, '目前还没有评估记录');
  const actions = byId(app, 'next-actions');
  includes(norm(actions.textContent), '打开岗位 →');
  eq(actions.querySelector('.next-go').getAttribute('href'), '/job/u1');
  assert(!actions.querySelector('.next-swap'), '只有一条候选时不显示换一条');
  includes(dashText(app, 'gate-stamp'), '尚未评估');
  eq(all(app, 'rail-facts', '.is-off').length, 5);
  eq(dashText(app, 'pace-label'), '0 / 1 已有评分/报告');
  eq(byId(app, 'pace-track').getAttribute('aria-valuetext'), '0 / 1 条已有评分或报告');
  includes(dashText(app, 'pace-note'), '在跟候选 1 条还没有评分或报告；要不要评估，点开岗位后由你决定。');
  includes(listText(app), '待跟进');
  console.log('PASS dashboard_unknown_status');
}

/* 审核回归：状态与记录不一致、报告无分、手动分命名、节奏分母、not_job 优先。 */
async function scenarioDashboardReviewRegressions() {
  const app = await makeApp();
  function swap() { return byId(app, 'next-actions').querySelector('.next-swap'); }

  // 在跟候选 6 条（r7 已拒 / r8 不投不算）；有评分/报告的 3 条（r2 报告、r3 77、r4 91+报告）。
  eq(dashText(app, 'pace-label'), '3 / 6 已有评分/报告');
  eq(byId(app, 'pace-fill').style.width, '50%');
  eq(byId(app, 'pace-track').getAttribute('aria-valuenow'), '50');
  eq(byId(app, 'pace-track').getAttribute('aria-valuetext'), '3 / 6 条已有评分或报告');
  eq(dashText(app, 'pace-note'), '在跟候选 6 条：3 条已有评分或报告（50%），其余 3 条还没有评分或报告。');
  eq(dashText(app, 'queue-count'), '6 条在跟');

  // 1) not_job 链接即使 jd_len=0，也先说「看链接不像岗位页」，而不是「缺 JD 正文」。
  includes(dashText(app, 'next-title'), '抖音运营（链接是搜索页）');
  includes(dashText(app, 'next-sub'), '目前还没有评估记录');
  const facts1 = dashText(app, 'next-facts');
  includes(facts1, '看链接不像岗位页');
  excludes(facts1, '缺 JD 正文', 'not_job 优先说明不是岗位页，不误报缺正文');
  const r1card = cards(app).filter(function (c) { return c.getAttribute('href') === '/job/r1'; })[0];
  assert(r1card, '应能定位 r1 卡片');
  includes(norm(r1card.textContent), '不是岗位页');
  excludes(norm(r1card.textContent), '缺 JD', 'not_job 卡片不应再挂「缺 JD」标签');
  const r1preview = norm(r1card.querySelector('.job-preview').textContent);
  includes(r1preview, '链接不像岗位页，点进去确认');
  excludes(r1preview, '没有 JD 正文');
  // 服务端因空正文给了「JD 很短」的待确认警告，但卡片必须先按 not_job 解释，不能沿用「正文很短」的理由。
  const r1note = norm(r1card.querySelector('.screen-note').textContent);
  eq(r1note, '待确认：链接不像岗位页，点进去确认后再决定');
  excludes(norm(r1card.textContent), 'JD 正文很短', 'not_job 卡片不应再显示「JD 正文很短」的待确认理由');

  // 2) 有报告、无分数：侧栏评分写「暂无评分」而不是「尚未评估」；决策清单用「评分/报告」。
  swap().click();
  includes(dashText(app, 'next-title'), '有报告暂无分');
  includes(dashText(app, 'next-sub'), '已有评估记录（评估报告已出，暂无评分）');
  const rail2 = dashText(app, 'rail-facts');
  includes(rail2, '评分暂无评分');
  excludes(rail2, '评分尚未评估', '有报告无分数不能把评分写成尚未评估');
  includes(rail2, '评估报告已生成');
  eq(all(app, 'rail-facts', '.is-on').length, 1, '有报告无分数只亮报告一项');
  let gate = dashText(app, 'gate-list');
  includes(gate, '评分/报告');
  includes(gate, '评估报告已出，暂无评分 — 只是参考，结论由你判断');
  excludes(gate, 'AI 评估');
  includes(dashText(app, 'gate-stamp'), '已有记录');

  // 3) 手动评分 77：只叫「评分」，不叫 AI 评估；没有报告时仍写明只是参考。
  swap().click();
  includes(dashText(app, 'next-title'), '手动评分');
  includes(dashText(app, 'next-sub'), '已有评估记录（已有评分 77）');
  gate = dashText(app, 'gate-list');
  includes(gate, '评分/报告');
  includes(gate, '已有评分 77 — 只是参考，结论由你判断');
  excludes(gate, 'AI 评估', '手动分不能叫 AI 评估');
  includes(dashText(app, 'rail-facts'), '评分77 分');
  includes(dashText(app, 'rail-facts'), '评估报告暂无');

  // 4) 状态已评估但既无评分也无报告：明确说记录里还没有，不拿状态冒充分数。
  swap().click();
  includes(dashText(app, 'next-title'), '状态已评估但无记录');
  let sub = dashText(app, 'next-sub');
  includes(sub, '它现在在「已评估」，但记录里还没有评分或报告；以岗位页为准。');
  excludes(sub, '已有评估记录');
  gate = dashText(app, 'gate-list');
  includes(gate, '评分/报告');
  includes(gate, '尚未评估 — 还没有评分或报告');
  includes(dashText(app, 'gate-stamp'), '尚未评估');
  includes(dashText(app, 'rail-facts'), '评分尚未评估');
  eq(all(app, 'rail-facts', '.is-off').length, 5);

  // 5) 待评估但已有评分 91 + 报告：先摆记录，不能一边标待评估一边说「还没有评估记录」。
  swap().click();
  includes(dashText(app, 'next-title'), '待评估但有记录');
  sub = dashText(app, 'next-sub');
  includes(sub, '它现在在「待评估」，但记录里已有评分 91、评估报告；状态还没更新，要不要改由你决定。');
  excludes(sub, '还没有评估记录', '已有分/报告时不得再写还没有评估记录');
  gate = dashText(app, 'gate-list');
  includes(gate, '评分/报告');
  includes(gate, '已有评分 91 — 只是参考，结论由你判断');
  excludes(gate, 'AI 评估');
  includes(dashText(app, 'gate-stamp'), '已有记录');
  const rail4 = dashText(app, 'rail-facts');
  includes(rail4, '评分91 分');
  includes(rail4, '评估报告已生成');
  eq(all(app, 'rail-facts', '.is-on').length, 2);

  // 6) 待评估且确实没有记录：同义句只说一次。
  swap().click();
  includes(dashText(app, 'next-title'), '待评估无记录');
  sub = dashText(app, 'next-sub');
  includes(sub, '它现在在「待评估」：还没有评估记录，打开 JD 再决定要不要发起评估。');
  excludes(sub, '目前还没有评估记录');
  includes(dashText(app, 'rail-facts'), '评分尚未评估');
  eq(all(app, 'rail-facts', '.is-on').length, 0);
  includes(dashText(app, 'gate-list'), '尚未评估 — 还没有评分或报告');

  // 切筛选不改变节奏口径：仍是「在跟候选 6 条」，不把已拒/不投算成尚未评估。
  findBtn(app, 'filters', 'filter', '不投').click();
  eq(cards(app).length, 1, '「不投」筛选应列出 r8 这一条已归档岗位');
  eq(dashText(app, 'pace-label'), '3 / 6 已有评分/报告', '切筛选不改变在跟候选的节奏口径');
  eq(dashText(app, 'pace-note'), '在跟候选 6 条：3 条已有评分或报告（50%），其余 3 条还没有评分或报告。');
  eq(app.calls.length, 2, '换一条与筛选都只读本地状态，不发起网络/AI 请求');

  console.log('PASS dashboard_review_regressions');
}

(async function main() {
  try {
    if (scenario === 'default_view') await scenarioDefaultView();
    else if (scenario === 'rule_toggle_and_focus') await scenarioRuleToggleAndFocus();
    else if (scenario === 'city_search_time') await scenarioCitySearchTime();
    else if (scenario === 'empty_library') await scenarioEmptyLibrary();
    else if (scenario === 'empty_state_guidance') await scenarioEmptyStateGuidance();
    else if (scenario === 'load_error') await scenarioLoadError();
    else if (scenario === 'dashboard_overview') await scenarioDashboardOverview();
    else if (scenario === 'dashboard_next_cycle') await scenarioDashboardNextCycle();
    else if (scenario === 'dashboard_empty') await scenarioDashboardEmpty();
    else if (scenario === 'dashboard_no_candidate') await scenarioDashboardNoCandidate();
    else if (scenario === 'dashboard_all_excluded') await scenarioDashboardAllExcluded();
    else if (scenario === 'dashboard_unknown_status') await scenarioDashboardUnknownStatus();
    else if (scenario === 'dashboard_review_regressions') await scenarioDashboardReviewRegressions();
    else throw new Error('unknown scenario: ' + scenario);
  } catch (err) {
    console.error(err && err.stack ? err.stack : String(err));
    process.exit(1);
  }
})();
'''


if __name__ == "__main__":
    unittest.main(verbosity=2)
