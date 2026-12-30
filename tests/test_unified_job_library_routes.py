# -*- coding: utf-8 -*-
"""单岗位库统一后的路由 / 链接护栏（2026-12-28）。

用户要求：两个岗位库的全部功能统一到新页面 `/`，旧 `/library` 删除；全站左侧导航统一，
不再保留旧岗位库的独立入口或重复入口。

本文件只负责路由与「非 focus 模板」的旧链清理；`ui/focus.*`、`ui/focus-library.*`
由 merge-focus 的测试（`tests/test_focus*`）负责，这里不读取、不修改它们。
HTTP 测试把 `jobkit.UI` 临时指向带标记的 temp 目录，不读取真实 data/，不写文件。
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

# focus 系列归 merge-focus；本文件只检查其余模板与脚本。
FOCUS_PREFIX = "focus"


def _non_focus_templates():
    return sorted(
        p for p in list(UI.glob("*.html")) + list(UI.glob("*.js")) + list(UI.glob("*.css"))
        if not p.name.startswith(FOCUS_PREFIX)
    )


def _strip_tags(fragment):
    return " ".join(re.sub(r"<[^>]+>", " ", fragment).split())


def _is_focus(name):
    return name.startswith(FOCUS_PREFIX)


class _QuietHandler(jobkit.Handler):
    def log_message(self, fmt, *args):
        pass


class UnifiedJobLibraryRouteTests(unittest.TestCase):
    """`/library` 只做 302 -> `/`（保留查询串）；`/` 仍由 focus.html 提供。"""

    MARKERS = {
        "focus.html": "<!-- focus-unified-library-marker -->",
        "index.html": "<!-- retired-old-library-marker -->",
        "job.html": "<!-- old-job-marker -->",
    }

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        ui = Path(cls.tmp.name)
        for name, marker in cls.MARKERS.items():
            (ui / name).write_text(
                "<!doctype html><html><body>%s %s</body></html>" % (name, marker),
                encoding="utf-8",
            )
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
            return res.status, res.getheader("Location"), res.read().decode("utf-8")
        finally:
            conn.close()

    def test_old_library_redirects_to_root_and_preserves_query(self):
        cases = (
            ("/library", "/"),
            ("/library/", "/"),
            ("/library?filter=all", "/?filter=all"),
            ("/library/?filter=all", "/?filter=all"),
            ("/library?status=interview&q=%E8%BF%90%E8%90%A5", "/?status=interview&q=%E8%BF%90%E8%90%A5"),
        )
        for path, expected in cases:
            with self.subTest(path=path):
                status, location, body = self._get(path)
                self.assertIn(status, (302, 308), path)
                self.assertEqual(location, expected, path)
                # 不再返回旧 index.html，也不把旧页内容当重定向正文。
                self.assertNotIn(self.MARKERS["index.html"], body, path)
                self.assertNotIn(self.MARKERS["focus.html"], body, path)
                self.assertEqual(body.strip(), "", "重定向不返回页面正文：%s" % path)

    def test_legacy_index_cannot_be_opened_via_static_path(self):
        # 旧 ui/index.html 保留在磁盘仅作迁移参考；不能绕过 /library 从静态路径打开旧岗位库。
        cases = (
            ("/static/index.html", "/"),
            ("/static/index.html?filter=all", "/?filter=all"),
            ("/static/Index.HTML", "/"),
        )
        for path, expected in cases:
            with self.subTest(path=path):
                status, location, body = self._get(path)
                self.assertIn(status, (302, 308), path)
                self.assertEqual(location, expected, path)
                self.assertNotIn(self.MARKERS["index.html"], body, path)
                self.assertEqual(body.strip(), "", "不再通过静态路径返回旧岗位库正文：%s" % path)

    def test_root_still_serves_new_unified_page(self):
        for path in ("/", "/?from=old-library-bookmark", "/focus", "/focus/"):
            with self.subTest(path=path):
                status, location, body = self._get(path)
                self.assertEqual(status, 200, path)
                self.assertIsNone(location, path)
                self.assertIn(self.MARKERS["focus.html"], body, path)
                self.assertNotIn(self.MARKERS["index.html"], body, path)

    def test_old_job_detail_still_serves_full_job_page(self):
        for path in ("/job/fake-job-01", "/job/fake-job-01?tab=jd"):
            with self.subTest(path=path):
                status, location, body = self._get(path)
                self.assertEqual(status, 200, path)
                self.assertIn(self.MARKERS["job.html"], body, path)

    def test_redirect_does_not_echo_old_index_even_when_ui_is_missing(self):
        """`/library` 分支必须在 read_ui("index.html") 之前返回，旧文件不存在也不 404/500。"""
        ui = Path(self.tmp.name)
        index = ui / "index.html"
        original = index.read_bytes()
        index.unlink()
        try:
            status, location, _ = self._get("/library")
            self.assertEqual(status, 302)
            self.assertEqual(location, "/")
        finally:
            index.write_bytes(original)


class UnifiedJobLibraryTemplateTests(unittest.TestCase):
    """非 focus 模板 / 脚本 / 样式里不再出现旧岗位库链接与旧称呼。"""

    @classmethod
    def setUpClass(cls):
        cls.files = _non_focus_templates()
        cls.texts = {p.name: p.read_text(encoding="utf-8") for p in cls.files}
        cls.html = {p.name: text for p, text in
                    ((p, cls.texts[p.name]) for p in cls.files if p.suffix == ".html")}
        cls.job = cls.texts["job.html"]
        cls.index = cls.texts["index.html"]
        cls.ux = cls.texts["ux.js"]

    def test_no_old_library_href_left_in_non_focus_templates(self):
        patterns = (
            re.compile(r'''href\s*=\s*["']/library(?:[/?#"']|$)'''),
            re.compile(r'''href\s*:\s*["']/library(?:[/?#"']|$)'''),
        )
        offenders = []
        for name, text in self.texts.items():
            for pattern in patterns:
                for match in pattern.finditer(text):
                    line = text.count("\n", 0, match.start()) + 1
                    offenders.append("%s:%s" % (name, line))
        self.assertEqual(offenders, [], "非 focus 模板仍链接旧 /library：%s" % ", ".join(offenders))

    def test_all_library_nav_links_in_non_focus_html_point_to_root(self):
        bad = []
        checked = 0
        for name, s in self.html.items():
            for match in re.finditer(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', s, re.S):
                href, inner = match.group(1), _strip_tags(match.group(2))
                if "岗位库" in inner or "岗位管理" in inner:
                    checked += 1
                    if href != "/":
                        line = s.count("\n", 0, match.start()) + 1
                        bad.append("%s:%s 文本=%r href=%s" % (name, line, inner, href))
        self.assertGreater(checked, 0, "应至少检查到岗位库 / 岗位管理导航链接")
        self.assertEqual(bad, [], "岗位库 / 岗位管理导航应统一指向 /：%s" % "; ".join(bad))

    def test_job_page_library_links_are_root(self):
        self.assertIn('<a class="back" href="/">← 返回岗位库</a>', self.job)
        self.assertIn('<a class="ysub-link is-on" href="/" aria-current="page">岗位库</a>', self.job)
        self.assertIn('<a class="yside-link is-on" href="/" aria-current="page">', self.job)
        self.assertIn('<a class="ybot-link is-on" href="/" aria-current="page">', self.job)
        self.assertIn('<a class="tb-brand" href="/"', self.job)
        self.assertNotIn('href="/library"', self.job)
        # 品牌、返回、二级页签、侧栏、底栏的岗位库入口必须同一目标。
        back = re.search(r'<a class="back" href="([^"]+)">← 返回岗位库</a>', self.job)
        self.assertEqual(back.group(1), "/")
        for label in ("岗位库", "岗位管理"):
            for m in re.finditer(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', self.job, re.S):
                if label in _strip_tags(m.group(2)):
                    self.assertEqual(m.group(1), "/", "job.html 的 %s 链接应指向 /" % label)

    def test_old_library_names_are_gone_from_non_focus_templates(self):
        banned = ("旧岗位库", "完整岗位库", "旧完整岗位库", "旧版岗位库", "旧工作台")
        offenders = []
        for name, text in self.texts.items():
            for phrase in banned:
                if phrase in text:
                    lines = [str(i + 1) for i, line in enumerate(text.splitlines()) if phrase in line]
                    offenders.append("%s:%s %s" % (name, ",".join(lines), phrase))
        self.assertEqual(offenders, [], "旧岗位库称呼仍出现在非 focus 模板：%s" % "; ".join(offenders))

    def test_command_palette_has_one_unified_library_entry(self):
        self.assertNotIn("href: '/library'", self.ux)
        self.assertNotIn("'完整岗位库'", self.ux)
        self.assertNotIn("'定焦首页'", self.ux)
        library_entries = re.findall(r"\{ group: '岗位管理', href: '/', label: '岗位库'", self.ux)
        self.assertEqual(len(library_entries), 1, "命令面板只保留一个「岗位库」入口")
        self.assertIn("href: '/', label: '岗位库'", self.ux)
        self.assertEqual(self.ux.count("href: '/', label: '岗位库'"), 1,
                         "命令面板不应同时存在两个岗位库入口")
        self.assertIn("{ href: '/', no: '3', label: '岗位库'", self.ux, "流程线第 3 步落到唯一岗位库 /")

    def test_legacy_index_file_kept_but_unlinked(self):
        """旧 index.html 仅留作迁移参考，不再被任何模板链接，且自身也不再链 /library。"""
        self.assertTrue((UI / "index.html").is_file(), "旧 index.html 保留，不删除")
        self.assertTrue((UI / "dashboard.js").is_file(), "旧 dashboard.js 保留，不删除")
        self.assertNotIn('href="/library"', self.index)
        self.assertIn('<a class="yside-link is-on" href="/" aria-current="page">', self.index)
        self.assertIn('<a class="ysub-link is-on" href="/" aria-current="page">岗位库</a>', self.index)


if __name__ == "__main__":
    unittest.main()
