# -*- coding: utf-8 -*-
"""定焦首页转正后的路由与链接护栏。

`/`、`/focus` 应读 focus.html；2026-12-28 单岗位库统一后 `/library` 只做
302 -> `/`（保留查询串），不再读旧 index.html；旧 `/job/<id>` 仍读 job.html。
HTTP 测试把 jobkit.UI 临时指到带标记的 temp 目录，不读取真实 data/，不写文件。
"""

import http.client
import re
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit  # noqa: E402

UI = ROOT / "ui"


def _hex_rgb(value):
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _luminance(value):
    channels = []
    for channel in _hex_rgb(value):
        channels.append(channel / 12.92 if channel <= 0.04045
                        else ((channel + 0.055) / 1.055) ** 2.4)
    red, green, blue = channels
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(first, second):
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class _QuietHandler(jobkit.Handler):
    def log_message(self, fmt, *args):
        pass


class FocusHomeRouteTests(unittest.TestCase):
    """用隔离的标记页验证 Handler 的路由映射，不碰真实 data/ 或 UI。"""

    MARKERS = {
        "focus.html": "<!-- focus-home-marker -->",
        "index.html": "<!-- old-library-marker -->",
        "job.html": "<!-- old-job-marker -->",
    }

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        ui = Path(cls.tmp.name)
        for name, marker in cls.MARKERS.items():
            (ui / name).write_text("<!doctype html><html><body>%s %s</body></html>" % (name, marker),
                                   encoding="utf-8")
        cls.original_ui = jobkit.UI
        jobkit.UI = ui
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        jobkit.UI = cls.original_ui
        cls.tmp.cleanup()

    def _get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", path)
            res = conn.getresponse()
            return res.status, res.getheader("Content-Type", ""), res.read().decode("utf-8")
        finally:
            conn.close()

    def _assert_page(self, path, expected_page):
        status, content_type, body = self._get(path)
        self.assertEqual(status, 200, path)
        self.assertIn("text/html", content_type, path)
        self.assertIn(self.MARKERS[expected_page], body, path)
        for other, marker in self.MARKERS.items():
            if other != expected_page:
                self.assertNotIn(marker, body, "%s 不应返回 %s" % (path, other))

    def test_root_and_focus_alias_serve_focus_home(self):
        for path in ("/", "/?from=old-bookmark", "/focus", "/focus/", "/focus?utm=1"):
            with self.subTest(path=path):
                self._assert_page(path, "focus.html")

    def test_focus_job_preview_route_is_unchanged(self):
        for path in ("/focus/job/fake-job-01", "/focus/job/fake-job-01?tab=evidence",
                     "/focus/job/%E4%B8%AD%E6%96%87-id"):
            with self.subTest(path=path):
                self._assert_page(path, "focus.html")

    def test_library_redirects_to_unified_root(self):
        for path, expected in (("/library", "/"), ("/library/", "/"),
                               ("/library?filter=all", "/?filter=all")):
            with self.subTest(path=path):
                conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
                try:
                    conn.request("GET", path)
                    res = conn.getresponse()
                    body = res.read().decode("utf-8")
                    self.assertIn(res.status, (302, 308), path)
                    self.assertEqual(res.getheader("Location"), expected, path)
                    self.assertNotIn(self.MARKERS["index.html"], body, path)
                finally:
                    conn.close()

    def test_old_job_detail_still_serves_full_job_page(self):
        for path in ("/job/fake-job-01", "/job/fake-job-01?tab=jd",
                     "/job/%E4%B8%AD%E6%96%87-id"):
            with self.subTest(path=path):
                self._assert_page(path, "job.html")


class FocusHomeLinkGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.focus = (UI / "focus.html").read_text(encoding="utf-8")
        cls.focus_js = (UI / "focus-app.js").read_text(encoding="utf-8")
        cls.focus_css = (UI / "focus.css").read_text(encoding="utf-8")
        cls.index = (UI / "index.html").read_text(encoding="utf-8")
        cls.ux = (UI / "ux.js").read_text(encoding="utf-8")

    def test_focus_page_links_to_new_home_library_review_and_trash(self):
        for href in ('href="/"', 'href="/review"', 'href="/trash"'):
            self.assertIn(href, self.focus)
        self.assertNotIn('href="/focus"', self.focus,
                         "定焦页内链应回默认首页 /，不再写死旧预览地址")
        self.assertNotIn('href="/library"', self.focus,
                         "新首页就是唯一的岗位库，不再保留旧 /library 入口")
        self.assertIn('href="/" aria-label="油墩子求职工作台 · 单岗决策首页"', self.focus)
        # 新首页自己加载合并后的岗位库脚本与样式，功能不离开 / 也能用。
        self.assertIn('/static/focus-library.js', self.focus)
        self.assertIn('/static/focus-library.css', self.focus)
        self.assertIn('/static/focus-app.js', self.focus)

    def test_focus_copy_is_read_only_not_prototype_preview(self):
        for name, text in (("focus.html", self.focus), ("focus-app.js", self.focus_js),
                           ("focus.css", self.focus_css)):
            for phrase in ("原型", "合成", "正式版", "PROTOTYPE NOTE", "原型预览"):
                self.assertNotIn(phrase, text, "%s 不应再有静态原型话术：%s" % (name, phrase))
        self.assertIn("本页只读，不会自动修改岗位状态或投递", self.focus)
        self.assertIn("本页只读，不会自动修改岗位状态、投递或发送消息", self.focus_js)
        self.assertIn("data-info-open", self.focus, "只读说明必须可从页脚打开")
        self.assertIn("只读说明", self.focus)

    def test_focus_score_provenance_is_separate_and_null_safe(self):
        # null / undefined / 空白字符串必须是“无分数”，不能经 Number(null) 变成 0。
        self.assertIn("if (typeof value !== 'number' && typeof value !== 'string') { return null; }", self.focus_js)
        self.assertIn("typeof value === 'string' && !value.trim()", self.focus_js)
        for phrase in ("岗位分 ", "尚无岗位分", "证据分", "尚无证据评分", "口径独立", "job.score", "不是证据评分"):
            self.assertIn(phrase, self.focus_js)
        for stale in ("证据匹配分", "已评 0", "已评 86"):
            self.assertNotIn(stale, self.focus_js)

    def test_focus_audit_css_contrast_focus_and_balance(self):
        self.assertNotIn(".fd-body a {", self.focus_css,
                         "不能再用 .fd-body a 把主按钮文字覆盖成 inherit 深色")
        self.assertIn("linear-gradient(180deg, #b04627, #9a371d)", self.focus_css)
        self.assertIn(".fd-btn-primary {", self.focus_css)
        self.assertIn("color: #fffdf6", self.focus_css)
        self.assertNotIn(".fd-btn-primary:focus-visible, .fd-btn-ghost:focus-visible { outline-color: #ffd3a2; }",
                         self.focus_css, "浅底按钮不能再用低对比浅橙焦点环")
        self.assertIn(".fd-confirm .fd-btn-primary:focus-visible", self.focus_css,
                      "深底确认区仍保留浅色焦点环")
        self.assertIn("text-wrap: balance", self.focus_css)
        self.assertIn(".fd-ev-jump", self.focus_css)
        self.assertIn("scroll-margin-top: 86px", self.focus_css)
        self.assertIn(".fd-evidence-error", self.focus_css)

    def test_focus_text_and_focus_ring_contrast_ratios(self):
        """把 P1 对比度写成可回归的数值断言，而不是只查颜色字符串。"""
        primary = re.search(r"\.fd-btn-primary \{[^}]+\}", self.focus_css)
        self.assertIsNotNone(primary, "缺少主按钮基础样式")
        gradient = re.search(
            r"linear-gradient\(180deg, (#[0-9a-fA-F]{6}), (#[0-9a-fA-F]{6})\)",
            primary.group(0),
        )
        self.assertIsNotNone(gradient, "主按钮应为深橘渐变")
        text = re.search(r"color: (#[0-9a-fA-F]{6})", primary.group(0)).group(1)
        for background in gradient.groups():
            self.assertGreaterEqual(
                _contrast(text, background), 4.5,
                "主按钮文字 %s 在渐变端点 %s 上不足 4.5:1" % (text, background),
            )

        self.assertIn(".fd-confirm .fd-btn-primary:focus-visible", self.focus_css)
        self.assertIn(".fd-qitem.is-active:focus-visible { outline-color: #6b2c17;", self.focus_css)
        # 浅底用深橘环、深底用浅杏环；选中队列卡是浅底，环收进卡内。
        ring_pairs = {
            ("#a73e22", "#fffdf8"): "浅底纸面",
            ("#a73e22", "#f4f0e6"): "浅底页面",
            ("#ffd3a2", "#174d3e"): "深底确认区亮端",
            ("#ffd3a2", "#0b352a"): "深底确认区暗端",
            ("#ffc28f", "#0c322a"): "深色侧栏暗端",
            ("#ffc28f", "#0c382c"): "深绿判断区暗端",
            ("#6b2c17", "#f5efe2"): "选中队列卡的卡内环",
            ("#0d6452", "#fbf9f2"): "手机下拉框",
        }
        for (foreground, background), label in ring_pairs.items():
            self.assertIn(foreground, self.focus_css)
            self.assertGreaterEqual(
                _contrast(foreground, background), 3.0,
                "%s 焦点指示 %s / %s 不足 3:1" % (label, foreground, background),
            )

        muted_pairs = {
            ("#4f6259", "#f5efe2"): "选中岗位卡次要文字",
            ("#5f6c63", "#f4f0e6"): "面包屑根节点",
            ("#64736a", "#fffdf8"): "搜索占位符",
            ("#53695c", "#fffdf8"): "章节提示文字",
            ("#4d6457", "#fffdf8"): "证据区小字",
            ("#665a43", "#faf0dc"): "建议区脚注",
        }
        for (foreground, background), label in muted_pairs.items():
            self.assertIn(foreground, self.focus_css)
            self.assertGreaterEqual(
                _contrast(foreground, background), 4.5,
                "%s %s / %s 不足 4.5:1" % (label, foreground, background),
            )

    def test_focus_script_brand_and_fallback_links_use_new_routes(self):
        for href in ('href="/"', 'href="/search"', 'href="/trash"'):
            self.assertIn(href, self.focus_js)
        self.assertNotIn('href="/library"', self.focus_js,
                         "脚本里也不能再把用户送去旧 /library")
        self.assertIn("location.pathname === '/'", self.focus_js)
        self.assertIn("location.pathname === '/focus'", self.focus_js)
        self.assertNotIn('href="/focus"', self.focus_js,
                         "脚本里的回队列/品牌链接不应再指向 /focus 别名")

    def test_old_library_self_links_go_to_library(self):
        # 旧 index.html 只留作迁移参考；它自己的导航也统一指向新的岗位库 /。
        self.assertNotIn('href="/library"', self.index)
        for href in ('<a class="yside-link is-on" href="/" aria-current="page">',
                     '<a class="ysub-link is-on" href="/" aria-current="page">岗位库</a>',
                     '<a class="ybot-link is-on" href="/" aria-current="page">'):
            self.assertIn(href, self.index)
        self.assertIn('src="/static/dashboard.js"', self.index, "旧完整岗位库脚本保留")
        # 品牌仍回新默认首页。
        self.assertIn('<a class="yside-brand" href="/">', self.index)
        self.assertIn('<a class="tb-brand" href="/"', self.index)

    def test_old_workspace_flow_and_palette_point_to_library(self):
        # 命令面板与工作流入口都只保留一个「岗位库」，指向新的 /。
        self.assertIn("{ href: '/', no: '3', label: '岗位库'", self.ux)
        self.assertIn("{ group: '岗位管理', href: '/', label: '岗位库'", self.ux)
        self.assertNotIn("href: '/library'", self.ux)
        self.assertNotIn("label: '完整岗位库'", self.ux)
        self.assertNotIn("label: '定焦首页'", self.ux)
        self.assertNotIn("旧岗位库", self.ux)
        self.assertNotIn("if (p !== '/library' && p !== '/search' && p !== '/screening') return;", self.ux)
        self.assertNotIn("if (location.pathname !== '/library' || !state) return;", self.ux)


if __name__ == "__main__":
    unittest.main()
