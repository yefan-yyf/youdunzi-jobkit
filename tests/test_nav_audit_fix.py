# -*- coding: utf-8 -*-
"""2026-12-27 独立审计 P1/P2/P3 修复护栏（离线静态检查）。

覆盖：sticky 组件的统一 top / 实测高度变量；侧栏与菜单小字对比度；深色侧栏焦点环；
移动端快速跳转触控入口；/search /screening / 的紧凑流程进度线和原有关键控件。

运行：cd 求职工作台 && python3 -m unittest tests.test_nav_audit_fix -v
浏览器滚动 / 点击 / 键盘行为由 acceptance/audit-fix/tools/verify-audit-fixes.mjs 实测。
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
HTML_FILES = sorted(UI.glob("*.html"))


def _rule(css, selector):
    """取一个顶层选择器规则的声明体（允许一行或多行；不用于逗号分组规则）。"""
    m = re.search(r"(?m)^" + re.escape(selector) + r"\s*\{([^{}]*)\}", css)
    if not m:
        raise AssertionError("找不到 CSS 规则: " + selector)
    return m.group(1)


def _color(decl):
    m = re.search(r"(?<![-\w])color\s*:\s*(#[0-9a-fA-F]{3,6})", decl)
    if not m:
        raise AssertionError("规则里找不到 color: " + decl[:80])
    return m.group(1)


def _rgb(hex_color):
    h = hex_color.strip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)]


def _mix(fg, bg, alpha):
    f, b = _rgb(fg), _rgb(bg)
    return "#" + "".join("{:02x}".format(round(x * alpha + y * (1 - alpha))) for x, y in zip(f, b))


def _lum(hex_color):
    def channel(v):
        c = v / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = _rgb(hex_color)
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def _ratio(fg, bg):
    a, b = sorted([_lum(fg), _lum(bg)], reverse=True)
    return (a + 0.05) / (b + 0.05)


# 侧栏背景是深绿渐变 + 暖色径向光。取最亮近似值：16% 暖色叠在顶部渐变色上。
# 实际侧栏顶部渐变 #173f34；这是对任意文字的保守（更难达标）背景。
SIDEBAR_WORST = _mix("#d86b4a", "#173f34", 0.16)  # #364638
# 浅色表面最亮近似值：白。任何顶栏 / 菜单 / 白卡上的深色字在白底上达标即可。
LIGHT_WORST = "#ffffff"


class StickyOffsetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = (UI / "shell.css").read_text(encoding="utf-8")
        cls.uxjs = (UI / "ux.js").read_text(encoding="utf-8")

    def test_shared_offset_uses_measured_subbar_height(self):
        self.assertIn("--y-ysub-h: 47px", self.css)
        self.assertIn("--y-sticky-top: calc(var(--y-top) + var(--y-ysub-h) + 8px)", self.css)
        # 媒体查询兜底；JS 加载后会用实测值覆盖。
        self.assertRegex(self.css, r"@media \(max-width: 960px\) \{\s*:root \{[^}]*--y-ysub-h: 43px")
        self.assertIn("--y-ysub-h: 41px", self.css)
        self.assertIn("function syncStickyOffset()", self.uxjs)
        self.assertIn("document.querySelector('.ysubbar')", self.uxjs)
        self.assertIn("setProperty('--y-ysub-h'", self.uxjs)
        self.assertIn("window.addEventListener('resize', syncStickyOffset)", self.uxjs)
        self.assertIn("syncStickyOffset();", self.uxjs)

    def test_all_page_sticky_components_use_shared_top(self):
        scoped = [
            "body.y-app .rv-tabbar",
            "body.y-app .rv-rail-left",
            "body.y-app .tracker-tabs-wrap",
            "body.home.y-app .rail",
            "body.y-app .tools-side",
            "body.y-app .side-col",
            "body.y-app .rv-preview-card",
        ]
        for selector in scoped:
            self.assertIn(selector, self.css, "缺少 sticky 覆盖: " + selector)
        self.assertIn("top: var(--y-sticky-top)", self.css)
        self.assertIn("max-height: calc(100vh - var(--y-sticky-top) - 12px)", self.css)
        # 窄屏 review 左栏回普通流，避免桌面 max-height 在移动裁掉内容。
        self.assertRegex(self.css, r"@media \(max-width: 980px\) \{\s*/\*[^*]*\*/\s*body\.y-app \.rv-rail-left \{ max-height: none; \}")

    def test_old_large_flow_bar_cover_is_gone(self):
        dash = (UI / "dashboard.css").read_text(encoding="utf-8")
        self.assertNotIn("jobflow", dash)

    def test_flow_wiring_and_compact_markup(self):
        ux = self.uxjs
        self.assertIn("initShell();\n    initJobflow();", ux)
        self.assertIn("if (p !== '/' && p !== '/search' && p !== '/screening') return;", ux)
        self.assertIn("var current = p === '/search' ? 1 : (p === '/screening' ? 2 : 3);", ux)
        self.assertIn("{ href: '/', no: '3', label: '岗位库'", ux,
                      "流程线第 3 步应落到单岗位库统一后的唯一岗位库 /")
        self.assertIn("if (location.pathname !== '/' || !state) return;", ux)
        self.assertIn("var flow = document.createElement('nav');", ux)
        self.assertIn("flow.className = 'jobflow';", ux)
        self.assertIn("aria-label", ux)
        self.assertIn("找工作流程", ux)
        self.assertIn('aria-current="step"', ux)
        self.assertIn("jobflow-now", ux)
        self.assertIn("第 ' + current + ' / ' + JOB_STEPS.length + ' 步", ux)
        self.assertNotIn("一条线", ux)

        uxcss = (UI / "ux.css").read_text(encoding="utf-8")
        flow = _rule(uxcss, ".jobflow")
        self.assertIn("display: flex", flow)
        self.assertIn("flex-wrap: wrap", flow)
        self.assertIn("padding: 5px 9px", flow)
        self.assertIn("display: none", _rule(uxcss, ".jobflow-text small"),
                      "旧的大段步骤说明应折叠进 title，不再占据流程线")
        self.assertIn("font-size: 11.5px", _rule(uxcss, ".jobflow-text strong"))
        self.assertIn("display: inline-flex", _rule(uxcss, ".jobflow-step a"))
        self.assertIn("margin-left: auto", _rule(uxcss, ".jobflow-now"))
        mobile = uxcss[uxcss.index("@media (max-width: 560px)", uxcss.index(".jobflow {")):]
        self.assertIn(".jobflow-label { display: none; }", mobile)

    def test_search_screening_flow_stays_discoverable(self):
        search = (UI / "search.html").read_text(encoding="utf-8")
        screening = (UI / "screening.html").read_text(encoding="utf-8")
        index = (UI / "index.html").read_text(encoding="utf-8")
        # 原有关键控件未删 / 未改路由。
        for token in ("id=\"search-form\"", "id=\"nl-parse-btn\"", "id=\"f-queries\"",
                      "id=\"f-city\"", "id=\"search-form-toggle\"", "id=\"screen-btn\"",
                      "id=\"inline-screen\""):
            self.assertIn(token, search)
        self.assertIn('href="/screening"', search)
        for token in ("id=\"screen-tab\"", "id=\"screen-start-btn\"", "id=\"screen-deepen-btn\""):
            self.assertIn(token, screening)
        self.assertIn('href="/search"', screening)
        self.assertIn('href="/search"', index)
        for name, page in (("search.html", search), ("screening.html", screening), ("index.html", index)):
            self.assertIn('src="/static/ux.js"', page, name + " 未加载流程线脚本")
            self.assertIn('href="/static/ux.css"', page, name + " 未加载流程线样式")


class ContrastAndFocusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = ((UI / "shell.css").read_text(encoding="utf-8") + "\n"
                   + (UI / "ux.css").read_text(encoding="utf-8"))
        m = re.search(r"--y-cream:\s*(#[0-9a-fA-F]{3,6})", cls.css)
        cls.cream = m.group(1)

    def _expect(self, selector, expected_hex, bg):
        actual = _color(_rule(self.css, selector))
        self.assertEqual(actual.lower(), expected_hex.lower(), selector)
        ratio = _ratio(actual, bg)
        self.assertGreaterEqual(ratio, 4.5, "{} 对比度 {:.2f} < 4.5".format(selector, ratio))
        return ratio

    def test_sidebar_small_text_contrast(self):
        for selector in (".yside-label small", ".yside-brandtext small", ".yside-txt small",
                         ".yside-kbtn kbd", ".yside-foot small", ".yside-foot strong"):
            actual = _color(_rule(self.css, selector))
            self.assertGreaterEqual(_ratio(actual, SIDEBAR_WORST), 4.5,
                                    "{} 在侧栏最亮近似底 {} 上对比不足 ({:.2f})".format(
                                        selector, SIDEBAR_WORST, _ratio(actual, SIDEBAR_WORST)))
        # 当前侧栏项副标题在米色 active 底上。
        active = _color(_rule(self.css, ".yside-link.is-on .yside-txt small"))
        self.assertEqual(active.lower(), "#475a4d")
        self.assertGreaterEqual(_ratio(active, self.cream), 4.5)

    def test_topbar_and_menu_small_text_contrast(self):
        for selector in (".tb-section", ".tb-kbtn kbd", ".tb-menu-title", ".tb-menu a small",
                         ".tb-menu-foot", ".ysub-auxlink", ".ybot-link", ".ybot-jump"):
            actual = _color(_rule(self.css, selector))
            self.assertGreaterEqual(_ratio(actual, LIGHT_WORST), 4.5,
                                    "{} 在白底近似上对比不足 ({:.2f})".format(
                                        selector, _ratio(actual, LIGHT_WORST)))

    def test_flow_line_text_contrast(self):
        for selector in (".jobflow-label", ".jobflow-step a", ".jobflow-now"):
            actual = _color(_rule(self.css, selector))
            self.assertGreaterEqual(_ratio(actual, LIGHT_WORST), 4.5, selector)

    def test_deep_sidebar_focus_ring_is_light_and_visible(self):
        # 深绿侧栏：米白实线环（≥3:1 非文本对比）。浅色顶栏 / 菜单 / 二级 / 底栏：深绿实线环。
        m = re.search(r"\.yside :focus-visible\s*\{([^}]*)\}", self.css)
        self.assertIsNotNone(m, "缺少深色侧栏 focus-visible 规则")
        self.assertIn("outline: 2px solid #f7f1e3", m.group(1))
        self.assertIn("outline-offset: 2px", m.group(1))
        self.assertGreaterEqual(_ratio("#f7f1e3", SIDEBAR_WORST), 3.0)
        self.assertIn("outline: 2px solid #0b5f4d", self.css)
        self.assertGreaterEqual(_ratio("#0b5f4d", LIGHT_WORST), 3.0)
        for selector in ("body.y-app .tb-brand:focus-visible", "body.y-app .tb-kbtn:focus-visible",
                         "body.y-app .tb-setbtn:focus-visible", "body.y-app .ysub-link:focus-visible",
                         "body.y-app .ysub-auxlink:focus-visible", "body.y-app .tb-menu a:focus-visible",
                         "body.y-app .ybot-link:focus-visible", "body.y-app .ybot-jump:focus-visible"):
            self.assertIn(selector, self.css)


class MobileJumpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = (UI / "shell.css").read_text(encoding="utf-8")
        cls.uxjs = (UI / "ux.js").read_text(encoding="utf-8")

    def test_all_pages_have_one_bottom_jump_button(self):
        for page in HTML_FILES:
            if page.name == "focus.html":
                continue  # 定焦首页是独立的新默认外壳，不沿用旧三栏页的移动端底栏。
            s = page.read_text(encoding="utf-8")
            nav = re.search(r'<nav class="ybotnav"[^>]*>(.*?)</nav>', s, re.S)
            self.assertIsNotNone(nav, page.name)
            inner = nav.group(1)
            self.assertEqual(len(re.findall(r'<a class="ybot-link[^"]*"', inner)), 4,
                             page.name + " 应保留四个主入口")
            self.assertEqual(inner.count('class="ybot-link ybot-jump"'), 1, page.name)
            jump = re.search(r'<button class="ybot-link ybot-jump".*?</button>', inner, re.S)
            self.assertIsNotNone(jump, page.name + " 缺少触控跳转按钮")
            tag = jump.group(0)
            self.assertIn('type="button"', tag)
            self.assertIn("data-ux-palette", tag)
            self.assertIn('aria-label="快速跳转"', tag)
            self.assertIn("<span>跳转</span>", tag)
            self.assertLess(inner.index('class="ybot-link ybot-jump"'),
                            inner.index("</nav>") if "</nav>" in inner else len(inner))
            # 按钮必须在四个主入口之后，不挤占 logo / 设置（顶栏不含 ybot-jump）。
            last_link = inner.rfind('<a class="ybot-link')
            self.assertGreater(inner.index('class="ybot-link ybot-jump"'), last_link, page.name)
            topbar = re.search(r'<header class="topbar".*?</header>', s, re.S)
            self.assertIsNotNone(topbar, page.name)
            self.assertNotIn("ybot-jump", topbar.group(0), page.name + " 不应把跳转塞进顶栏")

    def test_jump_style_is_touch_sized_and_mobile_nav_present(self):
        jump = _rule(self.css, ".ybot-jump")
        self.assertIn("flex: 0 0 58px", jump)
        self.assertIn("min-height: 44px", jump)
        self.assertIn("font-family: inherit", jump)
        self.assertIn("background: transparent", jump)
        # 顶栏快捷入口在移动隐藏（保持 logo/设置空间）；底栏可见。
        self.assertIn(".tb-kbtn { display: none; }", self.css)
        self.assertIn(".ybotnav { display: flex; }", self.css)
        self.assertIn('body.y-app .ybot-jump:focus-visible', self.css)

    def test_palette_binding_and_mobile_behaviour_hooks(self):
        # 复用原命令面板：按钮 [data-ux-palette] → openPalette；input 回车跳转 / Esc 关闭 / 点击列表项跳转。
        self.assertIn("document.querySelectorAll('[data-ux-palette]')", self.uxjs)
        self.assertIn("openPalette()", self.uxjs)
        self.assertIn("var palette = null, pInput = null, pList = null", self.uxjs)
        self.assertIn("data-ux-palette", self.uxjs)
        self.assertIn("if (x.href === '/api/export.csv')", self.uxjs)
        # 不改变既有 Cmd/Ctrl+K 快捷键。
        self.assertIn("(e.metaKey || e.ctrlKey) && (e.key === 'k' || e.key === 'K')", self.uxjs)


if __name__ == "__main__":
    unittest.main()
