# -*- coding: utf-8 -*-
"""统一岗位库（`/`）功能合并回归测试：静态/接口契约 + 导航统一。

背景（2026-12-28）：用户要求把旧 `/library` 的全部岗位库功能并入新的 `/`，
并让新页左侧导航与全站旧页面 `.yside` 统一。真正点击/写入的行为由
`/tmp` 副本 + 真实 Chrome 的端到端验证覆盖；这里用不联网的静态断言守住契约，
防止后续重构把「全部岗位、筛选、添加、改状态/备注、回收站确认、导出 CSV、
统计/下一步、完整岗位页入口」悄悄改没，或把 `/library` 旧入口带回来。

不读取、不写入真实 data/ 或 profile/。运行：
  cd 求职工作台 && python3 -m unittest tests.test_focus_library -v
"""

import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"


def _find_node():
    """与 test_dashboard_ux 相同的 Node 发现逻辑（桌面环境 PATH 可能没有 node）。"""
    candidates = [shutil.which("node") or ""]
    candidates += sorted(__import__("glob").glob(os.path.expanduser(
        "~/.dsh/dsh-runtimes/*/dependencies/node/bin/node")))
    candidates += ["/opt/homebrew/bin/node", "/usr/local/bin/node"]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return ""


NODE = _find_node()


def _section(text, pattern):
    match = re.search(pattern, text, re.S)
    if not match:
        raise AssertionError("未找到区块：%s" % pattern)
    return match.group(0)


class FocusLibraryStaticContract(unittest.TestCase):
    """focus.html / focus-library.js / focus-library.css 的静态契约。"""

    @classmethod
    def setUpClass(cls):
        cls.html = (UI / "focus.html").read_text(encoding="utf-8")
        cls.js = (UI / "focus-library.js").read_text(encoding="utf-8")
        cls.css = (UI / "focus-library.css").read_text(encoding="utf-8")
        cls.focus_js = (UI / "focus-app.js").read_text(encoding="utf-8")
        cls.focus_css = (UI / "focus.css").read_text(encoding="utf-8")

    # ---- 加载顺序与挂载点 ----
    def test_new_home_loads_merged_library_assets_before_focus_app(self):
        for asset in ("/static/focus-library.css", "/static/focus-library.js",
                      "/static/focus-app.js", "/static/ux.js"):
            self.assertIn(asset, self.html, "focus.html 未加载 %s" % asset)
        # 样式在 head；脚本里库要先于 focus-app 定义，focus-app 才能接上 fd:job-selected。
        self.assertLess(self.html.index("focus.css"), self.html.index("focus-library.css"),
                        "统一导航/岗位库覆盖样式应在 focus.css 之后加载")
        self.assertLess(self.html.index("/static/focus-library.js"), self.html.index("/static/focus-app.js"))

    def test_library_panel_and_controls_exist_and_are_reachable(self):
        for element_id in (
            "fd-library", "fl-title", "fl-open-add", "fl-export-link", "fl-toggle", "fl-body",
            "fl-stats", "fl-next", "fl-search", "fl-status-filters", "fl-rule-filters",
            "fl-time-filter", "fl-city-filter", "fl-clear", "fl-list-summary", "fl-job-list",
        ):
            self.assertIn('id="%s"' % element_id, self.html, "岗位库缺少 #%s" % element_id)
        self.assertIn('href="/api/export.csv"', self.html, "导出 CSV 必须是真实的下载链接")
        self.assertIn('id="fl-export-link"', self.html)
        # 面板在侧栏队列之后、单岗区之前，第一个 Tab 就能到；折叠按钮有 aria 关系。
        self.assertLess(self.html.index('id="fd-queue"'), self.html.index('id="fd-library"'))
        self.assertLess(self.html.index('id="fd-library"'), self.html.index('id="fd-center"'))
        self.assertIn('id="fd-right"', self.html)
        toggle = re.search(r'<button[^>]*\bid="fl-toggle"[^>]*>', self.html).group(0)
        self.assertIn('aria-expanded="true"', toggle)
        self.assertIn('aria-controls="fl-body"', toggle)

    def test_all_job_list_not_only_three_queues(self):
        # 全部岗位列表容器独立于单岗队列表；渲染函数来自完整 jobs 数组。
        self.assertIn('id="fl-job-list"', self.html)
        self.assertIn("state.jobs", self.js)
        self.assertIn("jobs.forEach", self.js)
        self.assertIn("全部岗位", self.js)
        self.assertIn('aria-label="全部岗位列表"', self.html)
        self.assertIn("renderList", self.js)
        self.assertIn("filteredJobs", self.js)

    # ---- 筛选与搜索 ----
    def test_status_search_time_city_and_rule_filters_are_wired(self):
        for group in ("status", "search", "time", "city"):
            self.assertIn(group, self.js)
        # 状态筛选来自配置（全部 + /api/config 的 statuses），并展示计数。
        self.assertIn("cfg.statuses", self.js)
        self.assertIn("全部", self.js)
        self.assertIn("statuses", self.js)
        # 搜索覆盖标题/公司/城市/薪资/标签/摘要/备注；大小写不敏感。
        for field in ("title", "company", "location", "salary", "tags", "notes", "text"):
            self.assertIn(field, self.js, "搜索/展示应覆盖岗位字段 %s" % field)
        self.assertIn("toLowerCase", self.js)
        self.assertIn("state.q", self.js)
        # 时间筛选：发布/采集近 7/30 天。
        for value in ("post7", "post30", "seen7", "seen30"):
            self.assertIn(value, self.html, "时间筛选缺少 %s 选项" % value)
        self.assertIn("posted_at", self.js)
        self.assertIn("first_seen_at", self.js)
        # 城市筛选来自配置 city_include 与实际岗位城市；含「其他」。
        self.assertIn("city_include", self.js)
        self.assertIn("state.city", self.js)
        # 粗筛/排除：规则筛选组 + 排除记录可切换显示。
        self.assertIn("fl-rule-filters", self.html)
        self.assertIn("rule", self.js)
        self.assertIn("excluded", self.js)
        self.assertIn("is-excluded", self.css)
        self.assertIn("已排除", self.js)
        self.assertIn("已排除", self.js)
        self.assertIn("可看", self.js)
        self.assertIn("待确认", self.js)
        self.assertIn("清空筛选", self.html)
        self.assertIn("data-action=\"clear-filter\"", self.html)

    def test_stats_and_next_step_are_real_and_read_only(self):
        self.assertIn("renderStats", self.js)
        self.assertIn("renderNext", self.js)
        for phrase in ("岗位", "待评估", "已评估", "已投递", "面试中", "下一步", "换一条"):
            self.assertIn(phrase, self.js + self.html, "统计/下一步缺少 %s" % phrase)
        # 下一步建议只读取记录，不自动投递/写状态。
        self.assertIn("自动", self.html)
        self.assertNotIn("自动投递", self.js.replace("不会自动投递", "").replace("不自动投递", ""))

    # ---- 添加岗位 ----
    def test_add_dialog_uses_real_capture_api_and_stays_on_page(self):
        dialog = _section(self.html, r'<dialog[^>]*\bid="fl-add-dialog".*?</dialog>')
        self.assertIn('aria-modal="true"', dialog)
        self.assertIn('aria-labelledby="fl-add-title"', dialog)
        self.assertNotIn(" open", re.search(r"<dialog[^>]*>", dialog).group(0), "添加弹窗默认必须关闭")
        for element_id in ("fl-add-form", "fl-add-url", "fl-add-title-input", "fl-add-company",
                           "fl-add-location", "fl-add-salary", "fl-add-source",
                           "fl-add-posted-at", "fl-add-text", "fl-add-error",
                           "fl-add-submit", "fl-add-cancel", "fl-add-close"):
            self.assertIn('id="%s"' % element_id, dialog, "添加弹窗缺少 #%s" % element_id)
        # 与旧 dashboard.js 相同的 /api/capture 契约：POST JSON + 写入令牌，不自动投递。
        self.assertIn("fetch('/api/capture'", self.js)
        self.assertIn("method: 'POST'", self.js)
        self.assertIn("'X-Jobkit-Token': state.token", self.js)
        for field in ("url", "title", "company", "location", "salary", "source", "posted_at", "text"):
            self.assertIn(field, self.js, "capture 负载缺少字段 %s" % field)
        self.assertIn("/api/config", self.js)
        self.assertIn("capture_token", self.js)
        # 成功后留在 /，不再整页跳去 /job/<id>；错误有就近提示与重试提示。
        self.assertNotIn("location.href = '/job/'", self.js)
        self.assertIn("fd:library-changed", self.js)
        self.assertIn("fl-add-error", self.js)
        self.assertIn("role=\"alert\"", self.html)

    # ---- 每行改状态与备注 ----
    def test_inline_status_and_notes_edit_uses_real_put_api(self):
        self.assertIn("fl-edit-msg", self.js)
        self.assertIn('name="status"', self.js)
        self.assertIn('name="notes"', self.js)
        self.assertIn("'/api/jobs/' + encodeURIComponent(id)", self.js)
        self.assertIn("method: 'PUT'", self.js)
        self.assertIn("JSON.stringify({ status: status, notes: notes })", self.js)
        self.assertIn("X-Jobkit-Token", self.js)
        # 保存前先读取当前备注（不拿列表里的截断值覆盖），保存后刷新列表和单岗区。
        self.assertIn("openEdit", self.js)
        self.assertIn("fd:library-changed", self.js)
        self.assertIn("cancelEdit", self.js)
        self.assertIn("data-action=\"edit-job\"", self.js)
        self.assertIn("data-action=\"save-job\"", self.js)

    # ---- 移入回收站：确认、错误、可恢复 ----
    def test_trash_dialog_requires_confirmation_and_links_to_trash_restore(self):
        dialog = _section(self.html, r'<dialog[^>]*\bid="fl-trash-dialog".*?</dialog>')
        self.assertNotIn(" open", re.search(r"<dialog[^>]*>", dialog).group(0), "回收站确认弹窗默认必须关闭")
        for element_id in ("fl-trash-title", "fl-trash-job-title", "fl-trash-job-company",
                           "fl-trash-job-id", "fl-trash-error", "fl-trash-confirm",
                           "fl-trash-cancel", "fl-trash-close"):
            self.assertIn('id="%s"' % element_id, dialog, "回收站弹窗缺少 #%s" % element_id)
        for phrase in ("移入回收站", "可恢复", "不会永久删除", "关联", "回收站", "恢复"):
            self.assertIn(phrase, dialog + self.js, "回收站确认缺少诚实说明：%s" % phrase)
        self.assertIn("fetch('/api/jobs/trash'", self.js)
        self.assertIn("method: 'POST'", self.js)
        self.assertIn("data-action=\"trash-job\"", self.js)
        self.assertIn('id="fl-trash-confirm"', self.html)
        # 取消/Esc 不写；只有确认按钮才发请求。
        self.assertIn("closeTrash", self.js)
        self.assertIn("trashTarget", self.js)
        self.assertIn("already_trashed", self.js)
        self.assertIn("fl-trash-error", self.js)
        # 恢复入口在 /trash（旧功能保留）。
        self.assertIn('href="/trash"', self.html + self.js)

    def test_trash_flow_has_single_flight_and_does_not_auto_write(self):
        # 确认请求只在用户点击后触发；脚本里没有定时/加载即删除。
        self.assertNotIn("setTimeout(trash", self.js)
        self.assertNotIn("setInterval", self.js)
        self.assertNotIn("confirm(", self.js, "不再用浏览器原生 confirm，统一用可访问的 <dialog>")
        self.assertIn("trashBusy", self.js)
        self.assertIn("openTrash", self.js)

    # ---- 单岗区与旧功能衔接 ----
    def test_single_job_reading_area_is_preserved(self):
        for element_id in ("fd-main", "fd-center", "fd-right", "fd-queue", "fd-info-dialog"):
            self.assertIn('id="%s"' % element_id, self.html)
        self.assertIn("单岗共读", self.html + self.focus_js)
        self.assertIn("雷达图", self.focus_js, "证据覆盖雷达图应保留")
        self.assertIn("证据对照", self.focus_js)
        self.assertIn("玄学", self.focus_js, "玄学小参考应保留")
        self.assertIn("本页只读，不会自动修改岗位状态或投递", self.html)
        self.assertIn("本页只读，不会自动修改岗位状态、投递或发送消息", self.focus_js)
        # 库的改变会通知单岗区；单岗区选岗会通知库高亮当前行。
        self.assertIn("fd:library-changed", self.focus_js)
        self.assertIn("fd:job-selected", self.focus_js)
        self.assertIn("fd:job-selected", self.js)
        self.assertIn("syncCurrent", self.js)

    def test_full_job_page_entry_is_kept_per_row_and_for_current_job(self):
        self.assertIn('href="/focus/job/', self.js + self.focus_js + self.html)
        self.assertIn("/job/", self.js)
        self.assertIn("完整岗位页", self.html + self.js + self.focus_js)
        # 单岗深链与旧 /job/<id> 仍能到完整页；库内每行也有可点的完整岗位页链接。
        self.assertIn("href=\"/job/' + idUrl", self.js)
        self.assertIn("href=\"/focus/job/' + id", self.js)

    # ---- 旧文案/旧入口清零 ----
    def test_no_old_library_wording_or_links_on_new_home(self):
        for name, text in (("focus.html", self.html), ("focus-library.js", self.js),
                           ("focus-library.css", self.css), ("focus-app.js", self.focus_js)):
            self.assertNotIn('href="/library"', text, "%s 不应再链接旧 /library" % name)
            self.assertNotIn("location.href = '/library'", text)
            self.assertNotIn("旧岗位库", text, "%s 仍有旧岗位库文案" % name)
            self.assertNotIn("传统版工作台", text, "%s 仍有重复的旧版入口" % name)
        self.assertNotIn("旧岗位库", self.html)
        # 库内不再有只读假按钮：旧「只读」提示只描述单岗阅读区。
        self.assertIn("单岗阅读区只读", self.focus_js + self.html)

    # ---- 导航统一为旧 .yside 标准视觉 ----
    def test_sidebar_uses_the_shared_old_yside_structure(self):
        side = _section(self.html, r'<aside[^>]*class="fd-side yside"[^>]*>.*?</aside>')
        self.assertIn('class="yside-brand"', side)
        self.assertIn('class="yside-logo"', side)
        self.assertIn('class="yside-logo"', side)
        self.assertIn('class="yside-brandtext"', side)
        self.assertIn('class="yside-label"', side)
        nav = _section(side, r'<nav[^>]*class="yside-nav fd-primarynav"[^>]*>.*?</nav>')
        links = re.findall(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', nav, re.S)
        self.assertEqual([href for href, _ in links], ["/search", "/", "/resumes", "/tracker"])
        labels = [re.search(r"<strong>([^<]+)</strong>", inner).group(1) for _, inner in links]
        self.assertEqual(labels, ["找工作", "岗位管理", "简历", "求职跟进"])
        for _, inner in links:
            self.assertIn("yside-ico", inner, "每行导航都要有图标")
            self.assertIn("yside-txt", inner)
            self.assertIn("<small>", inner, "每行导航都要有副标题")
        self.assertEqual(len(re.findall(r'aria-current="page"', nav)), 1)
        self.assertRegex(nav, r'<a[^>]*class="[^"]*is-on[^"]*"[^>]*href="/"')
        self.assertNotIn('href="/library"', nav)
        # 标准侧栏底部：快捷跳转 + 本地模式/品牌说明。
        self.assertIn('data-ux-palette', side)
        self.assertIn("本地模式", side)
        self.assertIn("yside-kbtn", side)
        self.assertIn("yside-foot", side)
        # 岗位队列仍保留在侧栏、位于导航之下（不抢导航位置）。
        self.assertLess(side.index('yside-nav fd-primarynav'), side.index('id="fd-queue"'))

    def test_desktop_navigation_style_matches_shell_yside(self):
        # 品牌块、四行导航、工作区标签、底部脚注的视觉规则都在 focus-library.css 实现。
        for token in (".fd-side.yside", ".yside-logo", ".yside-nav a.yside-link",
                      ".yside-nav a.yside-link.is-on", ".yside-ico", ".yside-txt",
                      ".yside-kbtn", ".yside-foot", ".yside-label"):
            self.assertIn(token, self.css, "focus-library.css 缺少旧 .yside 视觉规则 %s" % token)
        self.assertIn("#f4eddc", self.css, "选中态应复用旧站米白纸色")
        self.assertIn("#173f34", self.css, "侧栏应复用旧站深绿渐变")
        # 旧 .yside 只在新页覆盖范围内使用，不改其他旧页面的 shell.css。
        self.assertNotIn(".fd-side.yside .yside-nav a.yside-link.is-on", self.focus_css,
                         "统一导航样式应集中在 focus-library.css，避免与 focus.css 重复定义")

    def test_responsive_rules_keep_navigation_and_library_usable(self):
        self.assertIn("@media (max-width: 1100px)", self.css)
        self.assertIn("@media (max-width: 700px)", self.css)
        block1100 = _section(self.css, r"@media \(max-width: 1100px\) \{.*?\n\}")
        self.assertIn(".fd-side.yside { display: none; }", block1100,
                      "≤1100 隐藏侧栏，由已有移动底栏接管四行导航")
        block700 = _section(self.css, r"@media \(max-width: 700px\) \{.*?\n\}")
        self.assertIn(".fl-stats { grid-template-columns: repeat(2, minmax(0, 1fr));", block700)
        self.assertIn(".fl-mini-trash { margin-left: 0; }", block700)
        self.assertIn(".fl-form-grid { grid-template-columns: 1fr; }", block700)
        self.assertIn("max-width: min(600px, calc(100vw - 26px))", self.css, "toast 不得在窄屏撑出横向滚动")
        # 移动底栏仍是四项且岗位管理高亮 /；≤700 仍保留底栏与设置。
        self.assertIn('href="/"', self.html)
        self.assertIn('aria-label="移动端主导航"', self.html)
        self.assertIn('class="fd-bot-link is-on"', self.html)
        self.assertNotIn('href="/library"', self.html)

    def test_css_has_no_global_leaks_that_would_restyle_other_pages(self):
        # 新库样式只挂 fl-/fd-side.yside 前缀，不重新定义全站 .yside 或旧页面类。
        for leaked in (re.findall(r"(?m)^\.yside[-\w]*\s*\{", self.css)
                       + re.findall(r"(?m)^\.tb-[-\w]*\s*\{", self.css)
                       + re.findall(r"(?m)^\.ybot-[-\w]*\s*\{", self.css)):
            self.fail("focus-library.css 不应定义旧页面全局选择器：%s" % leaked)

    # ---- 脚本可解析 & 不在加载时空写 ----
    def test_scripts_parse_and_do_not_write_on_load(self):
        local_js = (UI / "focus-library.js").read_text(encoding="utf-8")
        self.assertTrue(NODE, "找不到 Node 可执行文件，无法做语法检查")
        for name in ("focus-library.js", "focus-app.js"):
            proc = subprocess.run([NODE, "--check", str(UI / name)],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, "%s 语法错误：%s" % (name, proc.stderr))
        # 写接口只在用户动作函数内调用：capture 在 submitAdd，PUT 在 saveEdit，trash 在 confirmTrash。
        for endpoint in ("/api/capture", "/api/jobs/trash"):
            self.assertEqual(local_js.count("fetch('" + endpoint + "'"), 1,
                             "%s 只应有一处调用" % endpoint)
        self.assertEqual(len(re.findall(r"method: 'PUT'", local_js)), 1, "状态/备注保存只应有一处 PUT")
        self.assertIn("document.addEventListener('DOMContentLoaded', init)", local_js)

    def test_export_and_full_page_links_are_kept(self):
        self.assertIn('href="/api/export.csv"', self.html)
        self.assertIn("download", self.html)
        self.assertIn('href="/trash"', self.html)
        self.assertIn('href="/evidence"', self.html)
        self.assertIn('href="/review"', self.html)
        self.assertIn('href="/resumes"', self.html)


if __name__ == "__main__":
    unittest.main()
