"""完整岗位页的回收站入口可达性回归。

岗位库的列表行一直有回收站按钮；反馈里真正的问题有两个：
1. `/job/<id>` 的「岗位库 / 返回岗位库 / 岗位管理」曾误指向别的页面，用户回不到
   真正带回收站按钮的岗位库列表。2026-12-28 单岗位库统一后，`/`（定焦首页）就是
   唯一岗位库，`/library` 只做 302 -> `/`，所以岗位页这些链接统一指向 `/`。
2. 右栏包含完整决策表单却整栏 sticky；它比视口高，滚到后段时表单中段的
   删除入口被吸顶“吞掉”。顶部另给一个入口，并让右栏在桌面按普通流滚动。
"""

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"


class JobTrashAccessSourceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (UI / "job.html").read_text(encoding="utf-8")
        cls.js = (UI / "job.js").read_text(encoding="utf-8")
        cls.css = (UI / "job-decision.css").read_text(encoding="utf-8")

    def test_job_page_returns_to_actual_library_with_trash_buttons(self):
        self.assertIn('<a class="back" href="/">← 返回岗位库</a>', self.html)
        self.assertIn('<a class="ysub-link is-on" href="/" aria-current="page">岗位库</a>', self.html)
        self.assertIn('<a class="yside-link is-on" href="/" aria-current="page">', self.html)
        self.assertIn('<a class="ybot-link is-on" href="/" aria-current="page">', self.html)
        # 2026-12-28 单岗位库统一：`/` 是唯一岗位库，品牌与岗位库链接都回 `/`。
        self.assertIn('<a class="tb-brand" href="/"', self.html)
        self.assertNotIn('href="/library"', self.html)

    def test_top_trash_entry_is_visible_outside_tall_form_and_wired(self):
        crumb = re.search(r'<div class="detail-crumb">(.*?)</div>', self.html, re.S).group(1)
        self.assertRegex(
            crumb,
            r'<button[^>]*class="[^"]*job-trash-open[^"]*job-trash-top[^"]*"[^>]*'
            r'id="trash-job-btn-top"[^>]*type="button"[^>]*>移入回收站</button>',
        )
        form = self.html[self.html.index('<form class="card" id="job-form"'):self.html.index('</form>')]
        self.assertIn('id="trash-job-btn"', form, "原表单底部入口应保留")
        self.assertNotIn('id="trash-job-btn-top"', form, "顶部入口不能又藏回表单里")
        self.assertIn("const trashTopBtn = $('#trash-job-btn-top');", self.js)
        self.assertIn("if (trashTopBtn) trashTopBtn.addEventListener('click', openTrashDialog);", self.js)
        self.assertIn("function openTrashDialog(event) {", self.js)
        self.assertIn("event && event.currentTarget", self.js)
        # 新入口只复用既有确认弹窗，不新增写接口或自动 POST。
        self.assertEqual(self.js.count("fetch('/api/jobs/trash'"), 1)

    def test_tall_sidebar_is_not_sticky_so_form_middle_is_reachable(self):
        self.assertIn(".job-page .side-col { position: static; }", self.css)
        self.assertIn(".detail-crumb .job-trash-top", self.css)
        # job-decision.css 在 style.css（sticky 定义）之后加载；静态断言防回归。
        order = ['<link rel="stylesheet" href="/static/style.css">',
                 '<link rel="stylesheet" href="/static/job-decision.css">']
        positions = [self.html.index(marker) for marker in order]
        self.assertLess(positions[0], positions[1])


if __name__ == "__main__":
    unittest.main()
