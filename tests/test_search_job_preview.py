# -*- coding: utf-8 -*-
"""搜索页「岗位速览」回归护栏：点标题在站内看，不直接跳 BOSS 登录页。

只读源码，不访问网络、不启动浏览器、不读写 data/ 与 profile/。
真实浏览器验收另见隔离副本的 E2E 脚本。
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEARCH_JS = ROOT / "ui" / "search.js"
SEARCH_HTML = ROOT / "ui" / "search.html"
SEARCH_CSS = ROOT / "ui" / "search.css"


def _function_body(source, name):
    m = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", source)
    if not m:
        raise AssertionError("在 ui/search.js 里找不到函数 %s" % name)
    i = m.end()
    depth = 1
    while i < len(source) and depth:
        if source[i] == "{":
            depth += 1
        elif source[i] == "}":
            depth -= 1
        i += 1
    if depth:
        raise AssertionError("函数 %s 的花括号不配平" % name)
    return source[m.end():i - 1]


class SearchJobPreviewSourceGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = SEARCH_JS.read_text(encoding="utf-8")
        cls.html = SEARCH_HTML.read_text(encoding="utf-8")
        cls.css = SEARCH_CSS.read_text(encoding="utf-8")

    def test_preview_dialog_markup_and_accessible_name(self):
        for needle in (
            'id="job-preview-dialog"',
            'aria-labelledby="job-preview-title"',
            'id="job-preview-title"',
            'id="job-preview-body"',
            'id="job-preview-close"',
            'id="job-preview-copy"',
            'id="job-preview-external"',
            'id="job-preview-done"',
        ):
            self.assertIn(needle, self.html)
        head = self.html[self.html.index('id="job-preview-dialog"'):]
        head = head[:head.index('</dialog>')]
        self.assertIn('id="job-preview-external"', head)
        external = head[head.index('id="job-preview-external"') - 80:head.index('id="job-preview-external"') + 200]
        self.assertIn('target="_blank"', external)
        self.assertIn('rel="noopener noreferrer"', external)
        self.assertIn('hidden', external)

    def test_safety_copy_explains_in_app_preview_and_login_boundary(self):
        self.assertIn("先在站内速览", self.html)
        self.assertIn("不自动跳到 BOSS", self.html)
        self.assertIn("平台可能要求登录", self.html)
        self.assertIn("不会自动打开或投递", self.html)

    def test_search_and_screen_titles_open_preview_not_external_tab(self):
        render = _function_body(self.js, "renderItem")
        self.assertIn("dataset.jobPreview", render)
        self.assertIn("search-job-open", render)
        self.assertNotIn("target = '_blank'", render)
        self.assertNotIn("target='_blank'", render)

        screen = self.js[self.js.index("function screenItemHtml"):self.js.index("function screenItemHtml") + 2200]
        self.assertIn("data-job-preview", screen)
        self.assertIn("search-job-open", screen)
        self.assertNotIn("target=\"_blank\"", screen)

    def test_preview_content_is_built_as_text_and_external_link_is_explicit(self):
        body = _function_body(self.js, "openJobPreview")
        self.assertIn("safeHttpUrl(item.url)", body)
        self.assertIn("textContent", body)
        self.assertNotIn("innerHTML", body)
        self.assertIn("showModal", body)
        self.assertIn("ext.hidden = false", body)
        self.assertIn("去原平台查看完整 JD", body)
        self.assertIn("可能会要求登录", body)
        self.assertIn("body.scrollTop = 0", body)

    def test_preview_closes_restore_focus_and_require_no_new_window(self):
        bind = _function_body(self.js, "bind")
        self.assertIn("previewOpener", bind)
        self.assertIn("opener.focus()", bind)
        self.assertIn("ev.target === previewDlg", bind)
        self.assertIn("closeJobPreview", bind)
        self.assertNotIn("window.open(", self.js)

    def test_preview_styles_and_mobile_rules_ship_together(self):
        for needle in (
            ".search-job-open",
            ".search-preview-cue",
            ".job-preview-dialog[open]",
            ".job-preview-facts",
            ".job-preview-actions",
            ".job-preview-note",
        ):
            self.assertIn(needle, self.css)
        mobile = self.css[self.css.rindex("@media (max-width: 640px)"):]
        self.assertIn(".search-summary-head .btn { width: 100%; }", mobile)
        self.assertIn(".job-preview-facts {", self.css)
        self.assertIn("grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 9px 18px;", self.css)
        self.assertIn(".job-preview-actions { display: grid;", mobile)
        self.assertIn(".job-preview-actions .btn { width: 100%;", mobile)
        self.assertIn("#job-preview-external, #job-preview-done { grid-column: 1 / -1; }", mobile)


if __name__ == "__main__":
    unittest.main()
