# -*- coding: utf-8 -*-
"""定焦首页与单岗深链的全局导航护栏。

只读 ui 静态文件做约束测试；真实浏览器交互验证在隔离报告中。定焦页此前只靠
旧岗位库/简历工坊等小链接离开，不能用「首页极简」换来导航孤岛。
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"


def _section(text, pattern):
    match = re.search(pattern, text, re.S)
    if not match:
        raise AssertionError("缺少导航区块：%s" % pattern)
    return match.group(0)


def _contrast(first, second):
    def luminance(value):
        channels = []
        for i in (1, 3, 5):
            channel = int(value[i:i + 2], 16) / 255.0
            channels.append(channel / 12.92 if channel <= 0.04045
                            else ((channel + 0.055) / 1.055) ** 2.4)
        red, green, blue = channels
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class FocusNavigationGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (UI / "focus.html").read_text(encoding="utf-8")
        cls.css = (UI / "focus.css").read_text(encoding="utf-8")
        cls.js = (UI / "focus-app.js").read_text(encoding="utf-8")
        cls.ux = (UI / "ux.js").read_text(encoding="utf-8")
        cls.primary = _section(cls.html, r'<nav class="yside-nav fd-primarynav"[^>]*>.*?</nav>')
        cls.bottom = _section(cls.html, r'<nav class="fd-botnav"[^>]*>.*?</nav>')
        cls.settings = _section(cls.html, r'<div class="fd-settings-menu"[^>]*>.*?</div>\s*</details>')

    def test_desktop_primary_nav_restores_four_destinations(self):
        links = re.findall(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', self.primary, re.S)
        self.assertEqual([href for href, _ in links], ["/search", "/", "/resumes", "/tracker"],
                         "岗位管理统一指向新的岗位库 /，旧 /library 入口不再出现")
        labels = [re.search(r"<strong>([^<]+)</strong>", inner).group(1) for _, inner in links]
        self.assertEqual(labels, ["找工作", "岗位管理", "简历", "求职跟进"])
        # 四行导航都带图标与副标题，和全站旧 .yside 一致。
        for _, inner in links:
            self.assertIn("yside-ico", inner)
            self.assertIn("yside-txt", inner)
            self.assertIn("<small>", inner)
        self.assertEqual(len(re.findall(r'aria-current="page"', self.primary)), 1,
                         "定焦首页与单岗深链属于岗位管理，且只应高亮一个入口")
        active = re.search(r'<a\b[^>]*class="[^"]*is-on[^"]*"[^>]*href="([^"]+)"', self.primary)
        self.assertIsNotNone(active)
        self.assertEqual(active.group(1), "/")
        self.assertNotIn("/library", self.primary)

    def test_mobile_bottom_nav_has_four_destinations_and_jump(self):
        links = re.findall(r'<a class="fd-bot-link[^"]*" href="([^"]+)"[^>]*>', self.bottom)
        self.assertEqual(links, ["/search", "/", "/resumes", "/tracker"])
        self.assertIn('aria-label="移动端主导航"', self.bottom)
        self.assertEqual(len(re.findall(r'aria-current="page"', self.bottom)), 1)
        self.assertRegex(self.bottom, r'class="fd-bot-link[^"]*fd-bot-jump[^"]*"[^>]*data-ux-palette')
        self.assertRegex(self.bottom, r'data-ux-palette aria-haspopup="dialog" aria-label="快速跳转到其他页面"')
        # 底部栏不是只给首页看的，单岗深链仍由同一个 focus.html 提供导航。
        self.assertIn('class="fd-botnav"', self.html)

    def test_quick_jump_reuses_the_shared_shell_and_settings_exposes_all_tools(self):
        self.assertIn('<script src="/static/ux.js" defer></script>', self.html)
        self.assertLess(self.html.index('/static/ux.js'), self.html.index('/static/focus-app.js'))
        self.assertIn('class="fd-kjump" type="button" data-ux-palette', self.html)
        self.assertEqual(len(re.findall(r'data-ux-palette', self.html)), 3,
                         "标准侧栏快速跳转、桌面顶栏与底栏跳转都应触发同一个命令面板")
        self.assertIn("(e.metaKey || e.ctrlKey)", self.ux)
        self.assertIn("e.key === 'k' || e.key === 'K'", self.ux)
        self.assertIn("openPalette", self.ux)
        links = re.findall(r'<a\b[^>]*href="([^"]+)"[^>]*>\s*<strong>([^<]+)</strong>', self.settings)
        self.assertEqual(links, [("/ai", "AI 设置"), ("/browser", "平台登录"),
                                 ("/tools", "数据与工具"), ("/onboarding", "新手指引")])
        self.assertIn('<details class="tb-settings fd-settings">', self.html)
        self.assertIn('aria-haspopup="menu"', self.html)

    def test_two_keyboard_shortcuts_no_longer_hijack_each_other(self):
        self.assertIn("(e.metaKey || e.ctrlKey)", self.ux)
        self.assertNotIn("String(event.key).toLowerCase() === 'k'", self.js,
                         "定焦页不能再自己抢 Ctrl/Cmd+K 去聚焦队列搜索")
        self.assertNotIn('fd-search-kbd', self.html)
        self.assertIn("var ALL = [", self.ux)
        self.assertIn("label: '岗位库'", self.ux)
        self.assertNotIn("href: '/library'", self.ux)
        self.assertNotIn("'旧岗位库'", self.ux)
        for href in ('href="/review"', 'href="/trash"', 'href="#fd-library"'):
            self.assertIn(href, self.html)
        self.assertIn("if (p === '/focus' || p === '/focus/' || p.indexOf('/focus/job/') === 0) p = '/';", self.ux)

    def test_command_palette_is_a_keyboard_modal_and_ctrl_k_can_toggle_it(self):
        self.assertIn("if (e.key === 'Escape')", self.ux)
        self.assertIn("if (e.key !== 'Tab') return;", self.ux)
        self.assertIn("if (e.shiftKey && active === first)", self.ux)
        self.assertIn("else if (!e.shiftKey && active === last)", self.ux)
        self.assertIn("lastFocus.setAttribute('aria-expanded', 'true')", self.ux)
        self.assertIn("lastFocus.setAttribute('aria-expanded', 'false')", self.ux)
        self.assertIn("palette.contains(t)", self.ux)
        self.assertIn("if (!inPalette && t &&", self.ux)

    def test_navigation_is_not_hidden_at_common_breakpoints(self):
        desktop = re.search(r'@media\s*\(max-width:\s*1100px\)\s*\{(.*?)\n\}', self.css, re.S)
        self.assertIsNotNone(desktop, "缺少 <=1100px 导航断点")
        block = desktop.group(1)
        self.assertIn(".fd-botnav { display: flex; }", block)
        self.assertIn(".fd-kjump { display: none; }", block)
        self.assertIn("padding-bottom: calc(68px + env(safe-area-inset-bottom, 0px))", block)
        self.assertNotIn(".fd-primarynav { display: none; }", block)
        phone = re.search(r'@media\s*\(max-width:\s*700px\)\s*\{(.*?)\n\}', self.css, re.S)
        self.assertIsNotNone(phone, "缺少 <=700px 导航断点")
        self.assertIn(".fd-settings { grid-column: 3; grid-row: 1;", phone.group(1))
        self.assertIn(".fd-settings .fd-set-short { display: inline; }", phone.group(1))
        self.assertNotIn("display: none", self.primary, "四个入口不应在 DOM 里被永久隐藏")
        self.assertIn(".fd-primarynav {", self.css)
        self.assertIn(".fd-botnav {", self.css)

    def test_new_navigation_colors_meet_text_and_focus_contrast(self):
        for foreground, background in [
            ("#e3efe7", "#124437"),  # 侧栏四入口，深绿最亮端
            ("#17372d", "#f5efe2"),  # 当前入口
            ("#596b5f", "#fffdf7"),  # 手机底栏
            ("#123f32", "#e9f1ec"),  # 手机当前入口
            ("#536a5c", "#fffdf8"),  # 设置说明小字
            ("#4c6054", "#fffdf7"),  # 跳转文字
        ]:
            with self.subTest(pair=(foreground, background)):
                self.assertGreaterEqual(_contrast(foreground, background), 4.5)
        self.assertGreaterEqual(_contrast("#ffc28f", "#124437"), 7.0)
        self.assertGreaterEqual(_contrast("#a73e22", "#fffdf7"), 4.5)
        self.assertIn(".fd-primarynav a:focus-visible { outline-color: #ffc28f; outline-offset: 2px; }", self.css)
        self.assertIn(".fd-bot-link:focus-visible { outline-color: #a73e22; outline-offset: -3px;", self.css)


if __name__ == "__main__":
    unittest.main()
