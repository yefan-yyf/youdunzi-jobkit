# -*- coding: utf-8 -*-
"""单岗决策页（「岗位在找什么」证据对照卡）回归测试。

只读 ui/job.html、ui/job.js、ui/job-decision.css 源码；不联网、不启动浏览器、
不读真实 data/ 或 profile/。静态护栏始终运行；行为组用 Node.js 加载从 ui/job.js
原样截取的纯函数（evReqView / evReqHtml / evGateHtml / evConclusionTrust /
evSnapshotNote），并用最小 DOM 桩真实执行 renderEvidence，验证「只有已通过原文核对
的引文才会展示」「未核对证据降为待核对」「要求降级或统计对不上时隐藏旧总分与结论」
「旧快照提醒始终可见」等规则；找不到 Node 时跳过行为组。

运行：cd 求职工作台 && python3 -m unittest tests.test_job_decision -v
"""

import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
HTML = UI / "job.html"
JOB_JS = UI / "job.js"
CSS = UI / "job-decision.css"


def _find_node():
    """优先 PATH 里的 node；没有就用 DSH 自带的 Node。"""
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
    """取出 function name(...) { ... } 的函数体（花括号配对；仅用于静态护栏）。"""
    m = re.search(
        r"(?m)^\s*(?:async\s+)?function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{",
        source)
    if not m:
        raise AssertionError("在 ui/job.js 里找不到函数 %s" % name)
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


def _css_block(css, selector):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    m = re.search(r"(?m)^" + re.escape(selector) + r"\s*\{([^{}]*)\}", css)
    if not m:
        raise AssertionError("在 ui/job-decision.css 里找不到选择器 %s" % selector)
    return m.group(1)


class JobDecisionSourceGuardTest(unittest.TestCase):
    """静态护栏：单页专用样式、旧 DOM/功能保留、只读证据卡的数据来源与展示口径。"""

    @classmethod
    def setUpClass(cls):
        cls.html = HTML.read_text(encoding="utf-8")
        cls.js = JOB_JS.read_text(encoding="utf-8")
        cls.css = CSS.read_text(encoding="utf-8")

    # ---- 只由 job.html 引入、追加在共享样式之后 ----
    def test_css_is_job_only_and_loaded_last(self):
        self.assertTrue(CSS.is_file(), "缺少 ui/job-decision.css")
        links = re.findall(r'<link[^>]+rel="stylesheet"[^>]+href="([^"]+)"', self.html)
        self.assertEqual(links, [
            "/static/style.css", "/static/insights.css", "/static/ai.css",
            "/static/ux.css", "/static/job-decision.css", "/static/shell.css",
        ], "单岗样式应追加在共享样式之后")
        for page in sorted(UI.glob("*.html")):
            if page.name == "job.html":
                continue
            self.assertNotIn("job-decision.css", page.read_text(encoding="utf-8"),
                             "%s 不应引入单岗专用样式" % page.name)
        for shared in ("style.css", "insights.css", "ai.css", "ux.css"):
            self.assertNotIn("job-decision.css", (UI / shared).read_text(encoding="utf-8"),
                             "%s 不应引用单岗专用样式" % shared)
        self.assertRegex(self.html, r'<body\s+class="job-page(?: y-app)?"')
        # 无外部依赖 / 无外链资源。
        self.assertNotRegex(self.css, r"@import|url\(\s*['\"]?https?://")
        self.assertNotRegex(self.html, r'<(?:script|link)[^>]+(?:src|href)="https?://')

    # ---- 既有功能锚点一个不少 ----
    def test_legacy_detail_anchors_are_preserved(self):
        all_ids = re.findall(r'\bid="([^"]+)"', self.html)
        self.assertEqual(len(all_ids), len(set(all_ids)), "ui/job.html 出现重复 id")
        ids = set(all_ids)
        legacy = {
            "head-title", "head-meta", "head-source", "head-id", "head-status", "head-score",
            "head-link", "jd-warning", "jd-warning-btn",
            "jd-card", "jd-text", "jd-count", "fetch-jd-btn",
            "job-form", "save-btn", "ef-title", "ef-company", "ef-notes",
            "prefilter-card", "prefilter-body", "browser-card", "browser-state",
            "browser-page-link", "browser-refresh", "browser-fill", "browser-tab", "browser-result",
            "events-card", "events-list", "agent-card",
            "ai-job-card", "ai-job-pill", "ai-job-hint", "ai-job-message",
            "evidence-link", "facts-link", "review-link",
            "report-card", "report-body", "resume-card", "resume-body",
            "greeting-card", "greeting-body", "interview-card", "interview-body",
            "cmd-eval", "cmd-resume", "cmd-greeting", "cmd-interview", "toast",
        }
        self.assertEqual(legacy - ids, set(), "既有 DOM id 丢失")
        # 表单字段名仍与保存接口一致。
        for name in ("title", "company", "location", "salary", "source", "status", "url",
                     "posted_at", "score", "verdict", "tags", "notes", "rule_override"):
            self.assertIn('name="%s"' % name, self.html)
        # AI 按钮、复制指令、补全 JD、浏览器预填的点击锚点仍在。
        # 旧评估报告的指令锚点是 cmd-eval（沿用既有命名），其余同名。
        for kind, cmd in (("report", "cmd-eval"), ("resume", "cmd-resume"),
                          ("greeting", "cmd-greeting"), ("interview", "cmd-interview")):
            self.assertIn('data-ai-kind="%s"' % kind, self.html)
            self.assertIn('data-copy-from="%s"' % cmd, self.html)
        self.assertIn('id="jd-warning-btn"', self.html)
        self.assertIn('id="browser-fill"', self.html)
        # 新增卡片的无障碍语义。
        self.assertIn('aria-labelledby="decision-title"', self.html)
        self.assertIn('id="decision-body" class="decision-body" aria-live="polite"', self.html)

    def test_decision_card_sits_above_existing_artifacts_in_main_column(self):
        positions = {}
        for anchor in ("decision-card", "report-card", "resume-card", "greeting-card",
                       "interview-card", "jd-card", "ai-job-card", "job-form"):
            positions[anchor] = self.html.index('id="%s"' % anchor)
        self.assertLess(positions["decision-card"], positions["report-card"],
                        "证据对照卡应在旧评估/简历等卡片之前")
        self.assertLess(positions["report-card"], positions["resume-card"])
        self.assertLess(positions["resume-card"], positions["greeting-card"])
        self.assertLess(positions["greeting-card"], positions["interview-card"])
        self.assertLess(positions["interview-card"], positions["jd-card"])
        # 新增卡片在主列（旧产物之前），决策表单仍在右栏。
        main_start = self.html.index('<div class="main-col">')
        side_start = self.html.index('<aside class="side-col">')
        self.assertLess(main_start, positions["decision-card"])
        self.assertLess(positions["decision-card"], side_start)
        self.assertGreater(positions["ai-job-card"], side_start)
        self.assertGreater(positions["job-form"], side_start)

    # ---- 旧渲染管线未被打断 ----
    def test_old_render_pipeline_is_intact(self):
        render = _function_body(self.js, "render")
        for call in ("renderHead();", "renderArtifacts();", "renderPrefilter();",
                     "renderEvents();", "renderEvidence();", "renderAiControls();"):
            self.assertIn(call, render, "render() 缺少 %s" % call)
        for name in ("renderHead", "renderArtifacts", "renderPrefilter", "renderEvents",
                     "renderAiControls", "renderBrowserReport", "runAi", "save",
                     "loadBrowserTabs", "fillWithBrowser", "fetchFullJd"):
            self.assertRegex(self.js, r"function\s+" + name + r"\s*\(")
        load = _function_body(self.js, "load")
        self.assertIn("job = data.job;", load)
        self.assertIn("render();", load)
        self.assertIn("loadEvidence();", load)
        self.assertNotIn("await loadEvidence", load,
                         "证据卡独立加载，不能阻塞旧详情渲染")
        self.assertLess(load.index("render();"), load.index("loadEvidence();"))

    # ---- 只读：只 GET 已保存的证据，不自动调 AI、不写库 ----
    def test_evidence_load_is_read_only_get(self):
        body = _function_body(self.js, "loadEvidence")
        self.assertEqual(body.count("fetch("), 1)
        self.assertIn("fetch('/api/evidence?job=' + encodeURIComponent(job.id))", body)
        self.assertNotRegex(body, r"method\s*:")
        self.assertNotRegex(body, r"POST|PUT|DELETE|PATCH")
        self.assertNotIn("runAi", body)
        self.assertNotIn("/api/ai", body)
        self.assertNotIn("/api/evidence/", body)
        # 整份脚本里只有 loadEvidence 一处真正请求证据接口；没有任何触发分析/重跑的 URL。
        self.assertEqual(self.js.count("fetch('/api/evidence"), 1)
        self.assertNotRegex(self.js, r"/api/evidence/(?:run|retry|analy[sz]e|generate)")
        # 渲染函数不发起请求，也不直接调用 AI。
        render = _function_body(self.js, "renderEvidence")
        self.assertNotIn("fetch(", render)
        self.assertNotIn("runAi", render)
        self.assertNotIn("XMLHttpRequest", render)
        # 点「重新读取」只重读已保存数据，不是重新分析。
        bind = _function_body(self.js, "bind")
        retry = bind[bind.index("data-evidence-retry"):bind.index("data-req-toggle")]
        self.assertIn("loadEvidence();", retry)
        self.assertNotIn("runAi", retry)
        self.assertNotRegex(retry, r"fetch\(|/api/")

    # ---- 只展示已通过原文核对的引文；未核对的降级为「待核对」 ----
    def test_unverified_evidence_is_downgraded_and_hidden(self):
        view = _function_body(self.js, "evReqView")
        self.assertIn("r.evidence_verified === true", view)
        self.assertIn("r.jd_quote_verified === true", view)
        self.assertIn("(raw === 'met' || raw === 'partial') && !evidenceOk", view)
        self.assertIn("status: unverified ? 'unknown' : raw", view)
        self.assertIn("badge: unverified ? '待核对'", view)
        self.assertIn("evidenceText: evidenceOk ? evidenceRaw : ''", view)
        self.assertIn("jdQuote: jdOk ? jdRaw : ''", view)
        render_one = _function_body(self.js, "evReqHtml")
        # 渲染只消费已筛选的 v.evidenceText / v.jdQuote，不直接读原始字段。
        self.assertNotIn("r.evidence", render_one)
        self.assertNotIn("r.jd_quote", render_one)
        self.assertNotIn("a.requirements", render_one)
        self.assertIn("if (v.jdQuote)", render_one)
        self.assertIn("if (v.evidenceText)", render_one)
        self.assertIn("没有通过原文核对的证据支撑", render_one)
        self.assertIn("未能在岗位原文里逐字匹配", render_one)
        self.assertIn("未能在你的资料原文里逐字匹配", render_one)
        # 列表必须经 evReqView 归一化后再渲染。
        render = _function_body(self.js, "renderEvidence")
        self.assertIn("reqsRaw.map(evReqView)", render)
        self.assertIn("reqs.map((r, i) => evReqHtml(r, i, i >= EV_REQ_FOLD))", render)
        self.assertIn("gates.map(evGateHtml)", render)

    # ---- 分数/结论以本地规则重算为准，模型原值只作对照 ----
    def test_local_rule_result_is_primary(self):
        render = _function_body(self.js, "renderEvidence")
        self.assertLess(render.index("computed.verdict"), render.index("a.verdict"))
        self.assertIn("evNumber(computed.score)", render)
        self.assertIn("模型原始建议：", render)
        self.assertIn("这里以本地重算为准", render)
        self.assertIn("硬门槛封顶", render)
        self.assertIn("封顶前：", render)
        self.assertIn("封顶后：", render)
        self.assertIn("证据侧结论 · 本地规则重算", render)
        self.assertNotIn("a.model_score) != null && score", render)  # 仅展示对照，不参与主分数
        # 权重 1–5、匹配度百分数都来自保存的条目；未知项不显示匹配度。
        self.assertIn("'权重 ' + v.weight + ' / 5'", render + _function_body(self.js, "evReqHtml"))
        self.assertIn("v.status !== 'unknown' && v.match != null", _function_body(self.js, "evReqHtml"))

    # ---- 缺资料/过期/损坏/无分析等状态都明确说明，不编造 ----
    def test_gaps_and_states_are_explicit(self):
        render = _function_body(self.js, "renderEvidence")
        for state in ("'loading'", "'error'", "'invalid'", "'none'", "'ready'"):
            self.assertIn("setState(" + state, render)
        self.assertIn("data-evidence-retry", render)
        self.assertIn("不会自动发起分析", render)
        self.assertIn("不会编造证据或打分", render)
        self.assertIn("已保存的证据分析读取失败", render)
        self.assertIn("不会自动重新分析", render)
        self.assertIn("jd_chars", render)
        self.assertIn("分析可能已过期", render)
        self.assertIn("low_coverage", render)
        self.assertIn("cap_applied", render)
        self.assertIn("assessment_error", render)
        self.assertIn("不等于不满足", render)
        self.assertIn("不等于造假", render)
        self.assertIn("分析时缺少资料", render)
        self.assertIn("未计入得分", render)
        self.assertIn("这份分析的边界与提醒", render)
        self.assertEqual(render.count("esc(") > 20, True)
        self.assertIn("model_verdict", render)
        self.assertIn("summary", render)

    # ---- 响应式与打印/减弱动效 ----
    def test_responsive_reduced_motion_and_print(self):
        for query in ("@media (max-width: 980px)", "@media (max-width: 720px)",
                      "@media (prefers-reduced-motion: reduce)", "@media print"):
            self.assertIn(query, self.css)
        self.assertIn("overflow: hidden", _css_block(self.css, ".decision-hero"))
        self.assertIn("grid-template-columns: 1fr", self.css)
        self.assertIn(".job-page .detail-grid { grid-template-columns: 1fr; }", self.css)
        self.assertIn("flex-direction: column", self.css)
        self.assertIn("animation: none", self.css)
        # 长文本折行，避免窄屏溢出。
        self.assertIn("overflow-wrap: anywhere", self.css)

    # ---- 旧结论只在对得上时展示；对不上就藏旧分并明确说明（task-17） ----
    def test_old_conclusion_trust_gate_and_hold_state(self):
        trust = _function_body(self.js, "evConclusionTrust")
        self.assertIn("r.unverified === true", trust)
        self.assertIn("r.invalidStatus === true", trust)
        self.assertIn("comp.verdict", trust)
        self.assertIn("comp.score", trust)
        self.assertIn("comp.counts", trust)
        self.assertIn("staleJd === true", trust)
        self.assertIn("return { ok: reasons.length === 0 && !stale", trust)
        # 只做核对，不重算、不发请求、不写存储。
        self.assertNotRegex(trust, r"\b(computeScore|compute_scores|fetch|localStorage|sessionStorage)\b")
        for forbidden in ("score: ", "verdict: "):
            self.assertNotIn(forbidden, trust, "核对函数不能生成新的分数/结论")
        render = _function_body(self.js, "renderEvidence")
        self.assertIn("const trust = evConclusionTrust(a, reqs, computed, staleJd);", render)
        self.assertIn("if (trust.ok) {", render)
        self.assertIn("if (!trust.ok) {", render)
        self.assertIn("旧总分与结论已隐藏，须重新评估", render)
        self.assertIn("旧分已隐藏，未重算", render)
        self.assertIn('data-level="hold"', render)
        self.assertIn("if (trust.ok && computed.cap_applied)", render)
        self.assertIn("if (!trust.ok) notes.push", render)
        self.assertIn("旧总分与结论未通过一致性核对或 JD 已变化", render)
        # 模型原值 / 摘要 / 封顶说明都只在可信分支里出现，且没有第二条未加 esc 的结论输出。
        self.assertEqual(render.count("esc(verdict)"), 2)
        self.assertLess(render.index("if (trust.ok && computed.cap_applied)"), render.index("if (trust.ok) {\n      const modelVerdict"))
        self.assertLess(render.index("const summary = evText(a.summary);"), render.index("let countHtml"))
        # 新类名在样式里有明确观感（不只靠颜色）。
        self.assertIn(".decision-hero[data-level=\"hold\"]", self.css)
        self.assertIn(".decision-alert-hold", self.css)
        self.assertIn(".decision-snapshot", self.css)

    def test_snapshot_caveat_always_rendered_outside_branches(self):
        note = _function_body(self.js, "evSnapshotNote")
        for phrase in ("旧快照", "同字数", "事实底稿", "当前在线简历", "只重评某一条", "不代表全部要求", "不代表其它岗位"):
            self.assertIn(phrase, note, "旧快照提醒缺少边界：%s" % phrase)
        render = _function_body(self.js, "renderEvidence")
        self.assertEqual(render.count("evSnapshotNote()"), 1, "旧快照提醒应只渲染一次且对每份已保存分析都出现")
        self.assertIn("<b>旧快照提醒：</b>' + esc(evSnapshotNote())", render)
        # 放在「旧总分已隐藏」之后、封顶 / 可信分支之前：无论是否可信都会出现。
        hold = render.index("旧总分与结论已隐藏，须重新评估")
        snap = render.index("evSnapshotNote()")
        cap = render.index("if (trust.ok && computed.cap_applied)")
        self.assertLess(hold, snap)
        self.assertLess(snap, cap)
        # 不把「只重评某一条」说成全部已重算，也不声称字数相同就代表资料未变。
        self.assertNotIn("资料没变", note)
        self.assertIn("无法确认资料未变", note)

    def test_unverified_jd_quote_is_not_a_title_fallback(self):
        view = _function_body(self.js, "evReqView")
        self.assertIn("(jdOk ? jdRaw : '')", view)
        self.assertNotIn("(jdRaw ? jdRaw : '')", view)
        self.assertNotIn("(evidenceOk ? evidenceRaw : '') ||", view)
        # 标题会走 esc(v.text)，所以只要 text 不取自未核对引文，渲染侧就安全。
        self.assertIn("esc(v.text)", _function_body(self.js, "evReqHtml"))

    def test_print_reveals_collapsed_extra_requirements(self):
        print_css = self.css[self.css.index("@media print"):]
        self.assertRegex(print_css,
                         r"\.job-page \.req-item\.is-extra\[hidden\]\s*\{\s*display:\s*grid\s*!important;\s*\}")
        # 屏幕上仍然是折叠的（上面这条只出现在 @media print 内）。
        before_print = self.css[:self.css.index("@media print")]
        self.assertNotIn(".req-item.is-extra[hidden]", before_print)


class JobTrashEntrySourceGuardTest(unittest.TestCase):
    """静态护栏：移入回收站只在确认后 POST；关联资料保留；旧评分改名为「原岗位评估分」。"""

    @classmethod
    def setUpClass(cls):
        cls.html = HTML.read_text(encoding="utf-8")
        cls.js = JOB_JS.read_text(encoding="utf-8")
        cls.css = CSS.read_text(encoding="utf-8")

    def test_entry_and_dialog_markup_are_explicit(self):
        for anchor in ("trash-job-btn", "trash-dialog", "trash-cancel-btn", "trash-confirm-btn",
                       "trash-job-title", "trash-job-company", "trash-job-id",
                       "trash-dialog-error", "trash-error-title", "trash-error-message"):
            self.assertIn('id="%s"' % anchor, self.html)
        form = self.html[self.html.index('<form class="card" id="job-form"'):self.html.index('</form>')]
        self.assertIn('id="trash-job-btn"', form, "回收站入口应在岗位表单内，但必须 type=button")
        self.assertRegex(self.html, r'<button[^>]*id="trash-job-btn"[^>]*type="button"')
        self.assertRegex(self.html, r'<button[^>]*id="trash-confirm-btn"[^>]*type="button"')
        self.assertRegex(self.html, r'<button[^>]*id="trash-cancel-btn"[^>]*type="button"')
        dlg_tag = re.search(r'<dialog[^>]*id="trash-dialog"[^>]*>', self.html).group(0)
        self.assertNotRegex(dlg_tag, r"\bopen\b", "确认框默认不能自动打开")
        self.assertIn('aria-labelledby="trash-dialog-title"', dlg_tag)
        self.assertIn('role="alert"', self.html)
        # 确认框必须把岗位身份和「资料保留 / 可恢复 / 不自动清空」说清楚。
        for text in ("关联资料不会删除", "可以在回收站恢复", "评估报告、定制简历、开场白、面试准备",
                     "求职 CRM 的跟进记录、联系人、面试、任务", "不会自动清空",
                     "不会永久删除", "未保存的表单修改不会写入", "确认移入回收站"):
            self.assertIn(text, self.html)

    def test_only_explicit_confirm_posts_and_double_click_is_guarded(self):
        bind = _function_body(self.js, "bind")
        confirm = _function_body(self.js, "confirmTrash")
        open_dialog = _function_body(self.js, "openTrashDialog")
        close_dialog = _function_body(self.js, "closeTrashDialog")
        self.assertIn("trashBtn.addEventListener('click', openTrashDialog)", bind)
        self.assertIn("trashConfirm.addEventListener('click', confirmTrash)", bind)
        self.assertIn("trashCancel.addEventListener('click', closeTrashDialog)", bind)
        self.assertEqual(self.js.count("fetch('/api/jobs/trash'"), 1)
        self.assertEqual(self.js.count("confirmTrash"), 2,
                         "confirmTrash 只能定义一次，并被确认按钮绑定一次")
        self.assertIn("fetch('/api/jobs/trash'", confirm)
        self.assertIn("method: 'POST'", confirm)
        self.assertIn("'X-Jobkit-Token': config.capture_token || ''", confirm)
        self.assertIn("'Content-Type': 'application/json'", confirm)
        self.assertIn("body: JSON.stringify({ id: job.id })", confirm)
        self.assertNotRegex(confirm, r"\bDELETE\b|\bPATCH\b|\bPUT\b")
        self.assertNotIn("fetch(", open_dialog)
        for name in ("render", "load", "renderHead", "renderArtifacts", "renderEvidence"):
            body = _function_body(self.js, name)
            self.assertNotIn("/api/jobs/trash", body, "%s 不应自动调用回收站接口" % name)
            self.assertNotIn("confirmTrash", body, "%s 不应自动确认" % name)
        # 先上锁再发请求；成功/已在回收站都去 /trash；重复点击被 trashBusy / trashDone 挡住。
        self.assertIn("if (!job || trashBusy || trashDone) return;", confirm)
        self.assertLess(confirm.index("trashBusy = true;"), confirm.index("await fetch("))
        self.assertIn("setTrashBusy(true, '正在移入…')", confirm)
        self.assertIn("trashDone = true;", confirm)
        self.assertIn("window.location.assign('/trash')", confirm)
        self.assertIn("if (!job || trashBusy || trashDone) return;", open_dialog)
        self.assertIn("if (trashBusy) return;", close_dialog)
        # Esc / 取消 / 遮罩都只关闭，不提交；忙碌时 Esc 被拦住。
        self.assertIn("if (trashBusy) {", bind)
        self.assertIn("e.preventDefault();", bind)
        self.assertIn("if (e.target === trashDlg && !trashBusy) closeTrashDialog();", bind)

    def test_outcomes_and_errors_are_explained_without_false_success(self):
        confirm = _function_body(self.js, "confirmTrash")
        result = _function_body(self.js, "trashResult")
        copy = _function_body(self.js, "trashErrorCopy")
        self.assertIn("status >= 200 && status < 300 && body.ok === true", result)
        self.assertIn("code === 'already_trashed'", result)
        self.assertIn("kind: 'already'", result)
        self.assertIn("out.kind === 'success' || out.kind === 'already'", confirm)
        self.assertIn("showTrashError(out.code, out.message, '')", confirm)
        self.assertIn("catch (err)", confirm)
        self.assertIn("网络异常，没有收到服务器的确认", confirm)
        self.assertIn("请先到回收站核对", confirm)
        for code in ("forbidden", "trash_conflict", "not_found", "corrupt_job",
                     "id_mismatch", "trash_failed"):
            self.assertIn(code + ":", copy)
        self.assertIn("岗位与关联资料保持原样", copy)
        self.assertIn("没有覆盖任何一边", copy)
        self.assertIn("job-trash-error", self.html)
        self.assertIn("aria-busy", self.js)

    def test_original_score_does_not_claim_ai_as_its_only_source(self):
        self.assertIn('<label for="ef-score">原岗位评估分', self.html)
        self.assertIn("此分数可手动填写，也可能由岗位评估回写", self.html)
        self.assertNotIn('<label for="ef-score">评分 ', self.html)
        head = _function_body(self.js, "renderHead")
        self.assertIn("原岗位评估分", head)
        self.assertIn("head-score-label", head)
        self.assertIn("head-score-main", head)
        self.assertIn("此分数可手动填写，也可能由岗位评估回写", head)
        render = _function_body(self.js, "renderEvidence")
        self.assertIn("与页头的「原岗位评估分」口径不同", render)
        self.assertNotIn("与页头的岗位评估分", self.js)
        self.assertIn(".job-page .head-score-label", self.css)
        self.assertIn("flex-direction: column", _css_block(self.css, ".job-page .head-score"))
        self.assertIn(".job-page .head-score-main", self.css)

    def test_dialog_styles_and_mobile_rules_exist(self):
        dlg_css = _css_block(self.css, ".job-page .job-trash-dialog")
        self.assertIn("width: min(560px, calc(100vw - 28px))", dlg_css)
        self.assertIn("max-height: min(90vh, 720px)", dlg_css)
        self.assertIn("overflow: auto", dlg_css)
        self.assertIn(".job-page .job-trash-dialog::backdrop", self.css)
        self.assertIn(".job-page .job-trash-dialog:not([open]) { display: none; }", self.css)
        self.assertIn(".job-page .job-trash-confirm", self.css)
        self.assertIn(".job-page .job-danger-zone", self.css)
        self.assertIn("overflow-wrap: anywhere", _css_block(self.css, ".job-page .job-trash-facts dd"))
        mobile = self.css[self.css.index("@media (max-width: 720px)"):]
        self.assertIn(".job-page .job-trash-dialog-head", mobile)
        self.assertIn(".job-page .job-danger-zone", mobile)


NODE_HARNESS = r"""
'use strict';
const api = require('./pure.js');
const checks = [];
function check(name, ok, detail) {
  checks.push({ name: name, ok: !!ok, detail: detail === undefined ? '' : String(detail) });
}
function base(extra) {
  return Object.assign({
    text: '要求：3 年以上抖音运营经验',
    kind: 'must', status: 'met', weight: 5, match: 1,
    evidence: '做过 3 年抖音运营', evidence_verified: true,
    jd_quote: '3 年以上抖音运营经验', jd_quote_verified: true,
    source: '资料 A', reason: '模型说明', note: ''
  }, extra || {});
}

// 1. 已核对：正常展示，权重 / 匹配度均为保存值。
const v1 = api.evReqView(base());
const h1 = api.evReqHtml(v1, 0, false);
check('met+verified stays met', v1.status === 'met' && v1.badge === '已满足' && v1.unverified === false);
check('met+verified keeps quotes', v1.evidenceText === '做过 3 年抖音运营' && v1.jdQuote === '3 年以上抖音运营经验' && v1.source === '资料 A');
check('html shows verified labels', h1.includes('已在资料原文核对') && h1.includes('已在 JD 原文核对') && h1.includes('来源：资料 A'));
check('html shows must + weight 5/5 + match 100%', h1.includes('必须') && h1.includes('权重 5 / 5') && h1.includes('匹配度 100%'));

// 2. met 但证据未核对：降级为 unknown / 待核对，证据和 JD 引文都不展示。
const v2 = api.evReqView(base({ evidence: '这段引文未通过原文核对，不应展示', evidence_verified: false,
  jd_quote: '模型编的 JD 原句', jd_quote_verified: null }));
const h2 = api.evReqHtml(v2, 1, false);
check('met+unverified downgraded to unknown/待核对', v2.status === 'unknown' && v2.badge === '待核对' && v2.unverified === true && v2.raw === 'met');
check('unverified view keeps no quotes', v2.evidenceText === '' && v2.jdQuote === '' && v2.evidenceDropped === true && v2.jdDropped === true);
check('unverified html hides evidence and jd text', !h2.includes('不应展示') && !h2.includes('模型编的 JD 原句'));
check('unverified html has caution + 待核对 + no match%', h2.includes('没有通过原文核对的证据支撑') && h2.includes('待核对') && !h2.includes('匹配度'));

// 3. partial 但 evidence_verified 为 null：同样降级。
const v3 = api.evReqView(base({ status: 'partial', evidence: '未验证依据', evidence_verified: null }));
check('partial+null downgraded', v3.status === 'unknown' && v3.badge === '待核对' && v3.unverified === true && v3.evidenceText === '');

// 4. evidence_verified 为 true 但文本为空 / 仅空白：不能算已核对。
const v4 = api.evReqView(base({ evidence: '   ', evidence_verified: true }));
check('verified flag with empty evidence downgraded', v4.status === 'unknown' && v4.unverified === true && v4.evidenceText === '');

// 5. unknown 条目上的未核对引文也不展示；权重/加分仍显示，匹配度不显示。
const v5 = api.evReqView(base({ status: 'unknown', kind: 'nice', weight: 3, match: null,
  evidence: '未知项上的一段引文', evidence_verified: false, jd_quote: '', jd_quote_verified: null }));
const h5 = api.evReqHtml(v5, 2, false);
check('unknown keeps unknown without unverified flag', v5.status === 'unknown' && v5.badge === '未知' && v5.unverified === false);
check('unknown hides unverified evidence', v5.evidenceText === '' && !h5.includes('未知项上的一段引文') && h5.includes('已不采信'));
check('unknown html shows 加分 + weight 3/5, no match%', h5.includes('加分') && h5.includes('权重 3 / 5') && !h5.includes('匹配度'));

// 6. missing：未满足，不展示匹配度；该条计入缺失数由页面统计（这里只测单条）。
const v6 = api.evReqView(base({ status: 'missing', evidence: '', evidence_verified: null, jd_quote: '', jd_quote_verified: null }));
const h6 = api.evReqHtml(v6, 3, false);
check('missing stays missing', v6.status === 'missing' && v6.badge === '未满足' && h6.includes('未满足'));

// 7. 所有输出都转义（需求文字 / 证据 / JD / 说明 / 来源 / 备注）。
const vx = api.evReqView(base({ text: '<img src=x onerror=alert(1)>', reason: '<i>r</i>', note: '<em>n</em>',
  evidence: '<script>alert(2)</script> 已核对', evidence_verified: true,
  jd_quote: '<b onclick=1>x</b>', jd_quote_verified: true, source: '<u>s</u>' }));
const hx = api.evReqHtml(vx, 4, true);
check('xss escaped in html', !hx.includes('<img') && !hx.includes('<script') && !hx.includes('<b onclick') && !hx.includes('<i>r') && !hx.includes('<u>s') && !hx.includes('<em>n'));
check('xss escaped entities present', hx.includes('&lt;img') && hx.includes('&lt;script&gt;') && hx.includes('&lt;b onclick') && hx.includes('&lt;i&gt;r'));
check('extra item gets is-extra + hidden', hx.includes('req-item is-extra') && hx.includes(' hidden>'));

// 8. 缺字段 / 空对象 / null 不抛错，也不编造内容。
const ve = api.evReqView(null);
check('null requirement falls back to unknown', ve.status === 'unknown' && ve.badge === '未知' && ve.text === '（这条要求没有文字描述）');
const vf = api.evReqView({ status: 'missing', requirement: '备用文本' });
check('requirement fallback text used', vf.text === '备用文本');
const strange = api.evReqView({ status: 'bogus', evidence: 'x', evidence_verified: true });
check('unknown status value becomes unknown', strange.status === 'unknown' && strange.badge === '未知');

// 9. 硬门槛：只按保存的状态展示；通过时不重复展示规则，失败/未知时展示规则；内容转义。
const gp = api.evGateHtml({ status: 'pass', label: '城市', detail: '上海', rule: '只考虑上海岗位' });
check('gate pass shows 通过 + detail, hides rule', gp.includes('通过') && gp.includes('上海') && !gp.includes('规则：'));
const gf = api.evGateHtml({ status: 'fail', label: '城市', detail: '岗位 base 杭州', rule: '只考虑上海岗位' });
check('gate fail shows 未通过 + rule', gf.includes('未通过') && gf.includes('规则：只考虑上海岗位'));
const gu = api.evGateHtml({ status: 'unknown', label: '<b>门槛</b>', detail: '<span>x</span>', rule: 'r' });
check('gate unknown shows 未知 and escapes', gu.includes('未知') && !gu.includes('<b>') && !gu.includes('<span>'));
const gnull = api.evGateHtml(null);
check('null gate does not throw', gnull.includes('门槛') && gnull.includes('未知'));

// 10. 移入回收站：只有 2xx + ok:true 才算成功；已在回收站可安全打开；其他错误不假装成功。
const tOk = api.trashResult(200, { ok: true, id: 'job-1', trashed: true });
check('trash success only on 2xx + ok:true', tOk.kind === 'success' && tOk.message === '岗位已移入回收站');
const tAlready = api.trashResult(409, { ok: false, code: 'already_trashed', error: '岗位 job-1 已经在回收站里' });
check('trash already goes to /trash branch', tAlready.kind === 'already' && tAlready.code === 'already_trashed' && tAlready.message.includes('已经在回收站'));
const tConflict = api.trashResult(409, { ok: false, code: 'trash_conflict', error: '回收站里已有同 ID 岗位' });
check('trash conflict is error with server message', tConflict.kind === 'error' && tConflict.code === 'trash_conflict' && tConflict.message === '回收站里已有同 ID 岗位');
const tForbidden = api.trashResult(403, { ok: false, code: 'forbidden', error: '操作令牌不对' });
check('trash forbidden is error with code', tForbidden.kind === 'error' && tForbidden.code === 'forbidden' && tForbidden.message === '操作令牌不对');
const tFakeOk = api.trashResult(200, null);
check('HTTP 200 without JSON is not success', tFakeOk.kind === 'error' && tFakeOk.message.includes('HTTP 200'));
const tBady = api.trashResult(200, { ok: false, code: 'x', error: 'no' });
check('ok:false is not success', tBady.kind === 'error' && tBady.message === 'no');
const t500 = api.trashResult(500, null);
check('HTTP 500 explains status', t500.kind === 'error' && t500.message.includes('HTTP 500'));
const cF = api.trashErrorCopy('forbidden');
check('forbidden copy tells token + refresh', cF.title.includes('操作令牌') && cF.note.includes('刷新'));
const cC = api.trashErrorCopy('trash_conflict');
check('conflict copy says nothing overwritten', cC.title.includes('同 ID') && cC.note.includes('没有覆盖'));
const cN = api.trashErrorCopy('not_found');
const cCorrupt = api.trashErrorCopy('corrupt_job');
const cMismatch = api.trashErrorCopy('id_mismatch');
const cFailed = api.trashErrorCopy('trash_failed');
check('every trash error copy says 未移入 and explains next step', [cN, cCorrupt, cMismatch, cFailed].every(function (c) {
  return c.title.includes('未移入') && c.note.length > 8;
}));
const cUnknown = api.trashErrorCopy('weird');
check('unknown error copy is generic and preserves data', cUnknown.title.includes('没有移入') && cUnknown.note.includes('保持原样'));

// 11. 旧结论只在「逐条要求 + 保存的重算结果 + 当前 JD」对得上时展示；
//     对不上就隐藏旧总分 / 结论 / 模型摘要，绝不重算或编新分。
const goodCounts = { must: 1, nice: 0, met: 1, partial: 0, missing: 0, unknown: 0 };
const unkCounts = { must: 1, nice: 0, met: 0, partial: 0, missing: 0, unknown: 1 };
function assessment(extra) {
  return Object.assign({
    generated_at: '2026-12-26T10:00:00+08:00',
    verdict: '推荐',
    requirements: [base()],
    gates: [], unknowns: [], warnings: [],
    computed: { verdict: '推荐', score: 80, coverage_pct: 100, counts: goodCounts },
    source_snapshot: { jd_chars: 100, files: [], missing: [] },
    model_verdict: '推荐', model_score: 80, summary: '模型摘要旧快照'
  }, extra || {});
}
const jb = { id: 'job-1', jd: 'x'.repeat(100) };
const goodTrust = api.evConclusionTrust(assessment(), [api.evReqView(base())], assessment().computed, false);
check('consistent saved analysis is trusted', goodTrust.ok === true && goodTrust.reasons.length === 0 && goodTrust.demoted === 0 && goodTrust.invalid === 0 && goodTrust.stale === false);
check('trust helper never returns a new score', Object.prototype.hasOwnProperty.call(goodTrust, 'score') === false);

const goodR = api.__renderEvidence(jb, { assessment: assessment() });
check('trusted render shows verdict + score + snapshot caveat', goodR.state === 'ready' && goodR.html.includes('证据侧结论 · 本地规则重算') && goodR.html.includes('推荐') && goodR.html.includes('80') && goodR.html.includes('旧快照提醒') && goodR.html.includes('同字数') && goodR.html.includes('只重评某一条') && goodR.html.includes('不代表其它岗位'));
check('trusted render has no stale/hold alert', !goodR.html.includes('旧总分与结论已隐藏') && !goodR.html.includes('需重新评估') && !goodR.html.includes('data-level="hold"'));
check('snapshot caveat is rendered even when trusted', goodR.html.includes(api.evSnapshotNote().replace(/&/g, '&amp;').slice(0, 30)));

// 硬门槛封顶（可信）：封顶说明可展示，且必须用封顶后的结论。
const capA = assessment({
  verdict: '可尝试',
  computed: { verdict: '可尝试', verdict_before_cap: '推荐', score: 76, coverage_pct: 100, cap_applied: true,
    cap_reasons: ['硬门槛未通过：未提供期望薪资'], counts: goodCounts },
  model_verdict: '可尝试', model_score: 76
});
const capR = api.__renderEvidence(jb, { assessment: capA });
check('trusted capped verdict shows cap explanation', capR.state === 'ready' && capR.html.includes('硬门槛封顶') && capR.html.includes('封顶前：推荐，封顶后：可尝试') && capR.html.includes('76'));

// 11a. 证据被降级 → 旧结论不可信，旧分 / 旧结论 / 模型摘要全部不出现。
const demotedA = assessment({
  requirements: [base({ evidence_verified: false })],
  computed: { verdict: '推荐', score: 83, coverage_pct: 100, counts: { must: 1, nice: 0, met: 0, partial: 0, missing: 0, unknown: 1 } },
  model_verdict: '强烈推荐', model_score: 96, summary: '旧摘要文字'
});
const demotedTrust = api.evConclusionTrust(demotedA, demotedA.requirements.map(api.evReqView), demotedA.computed, false);
check('demoted evidence invalidates saved conclusion', demotedTrust.ok === false && demotedTrust.demoted === 1 && demotedTrust.reasons.join(' ').includes('没有通过原文核对'));
const demotedR = api.__renderEvidence(jb, { assessment: demotedA });
check('demotion hides old score/verdict/summary', demotedR.state === 'stale' && demotedR.stateLabel === '需重新评估' && !demotedR.html.includes('83') && !demotedR.html.includes('96') && !demotedR.html.includes('强烈推荐') && !demotedR.html.includes('旧摘要文字') && !demotedR.html.includes('模型原始建议') && !demotedR.html.includes('模型摘要'));
check('demotion explains why and keeps caveat', demotedR.html.includes('旧总分与结论已隐藏') && demotedR.html.includes('旧分已隐藏，未重算') && demotedR.html.includes('没有通过原文核对') && demotedR.html.includes('待核对') && demotedR.html.includes('旧快照提醒') && demotedR.html.includes('只重评某一条'));

// 11b. 状态值无法识别 → 按未知处理后旧结论不可信。
const invalidReq = api.evReqView({ text: '陌生状态', kind: 'must', status: 'weird', weight: 5, match: 1, evidence: '', jd_quote: '', jd_quote_verified: null });
check('invalid status is flagged and treated as unknown', invalidReq.invalidStatus === true && invalidReq.status === 'unknown');
const invalidTrust = api.evConclusionTrust({ verdict: '建议尝试' }, [invalidReq], { verdict: '建议尝试', score: 71, counts: { must: 1, nice: 0, met: 0, partial: 0, missing: 0, unknown: 1 } }, false);
check('invalid status invalidates saved conclusion', invalidTrust.ok === false && invalidTrust.invalid === 1 && invalidTrust.reasons.join(' ').includes('状态无法识别'));

// 11c. 保存统计 / 结论 / 分数 / 重算结果不完整 → 不可信。
const mismatchTrust = api.evConclusionTrust(assessment(), [api.evReqView(base())], { verdict: '推荐', score: 88, counts: { must: 1, nice: 0, met: 0, partial: 0, missing: 0, unknown: 1 } }, false);
check('count mismatch invalidates saved conclusion', mismatchTrust.ok === false && mismatchTrust.reasons.join(' ').includes('对不上'));
const declTrust = api.evConclusionTrust({ verdict: '强烈推荐' }, [api.evReqView(base())], { verdict: '推荐', score: 88, counts: goodCounts }, false);
check('declared verdict mismatch invalidates saved conclusion', declTrust.ok === false && declTrust.reasons.join(' ').includes('不一致'));
const noCompTrust = api.evConclusionTrust(assessment(), [api.evReqView(base())], null, false);
check('missing computed result is not trusted', noCompTrust.ok === false && noCompTrust.reasons.join(' ').includes('没有可核对'));
const noCountsTrust = api.evConclusionTrust(assessment(), [api.evReqView(base())], { verdict: '推荐', score: 80 }, false);
check('missing counts are not trusted', noCountsTrust.ok === false && noCountsTrust.reasons.join(' ').includes('缺少判定统计'));
const noScoreTrust = api.evConclusionTrust(assessment(), [api.evReqView(base())], { verdict: '推荐', score: null, counts: goodCounts }, false);
check('non-info verdict without score is not trusted', noScoreTrust.ok === false && noScoreTrust.reasons.join(' ').includes('缺少分数'));
const infoWithScore = api.evConclusionTrust({ verdict: '信息不足' }, [invalidReq], { verdict: '信息不足', score: 42, counts: unkCounts }, false);
check('信息不足 verdict carrying a score is not trusted', infoWithScore.ok === false && infoWithScore.reasons.join(' ').includes('却带有分数'));

const mismatchA = assessment({ computed: { verdict: '推荐', score: 88, coverage_pct: 100, counts: { must: 1, nice: 0, met: 0, partial: 0, missing: 0, unknown: 1 } } });
const mismatchR = api.__renderEvidence(jb, { assessment: mismatchA });
check('count mismatch hides old score and explains', mismatchR.state === 'stale' && !mismatchR.html.includes('88') && mismatchR.html.includes('对不上') && mismatchR.html.includes('旧总分与结论已隐藏'));
const declA = assessment({ verdict: '强烈推荐', computed: { verdict: '推荐', score: 89, coverage_pct: 100, counts: goodCounts } });
const declR = api.__renderEvidence(jb, { assessment: declA });
check('declared mismatch hides old score/verdict', declR.state === 'stale' && !declR.html.includes('89') && !declR.html.includes('强烈推荐') && declR.html.includes('不一致'));
const noCompR = api.__renderEvidence(jb, { assessment: assessment({ computed: null }) });
check('missing computed does not throw or show a score', noCompR.state === 'stale' && !noCompR.html.includes('80') && noCompR.html.includes('没有可核对') && noCompR.html.includes('旧分已隐藏'));

// 11d. 分析时的 JD 字数与当前不一致 → 旧结论不可信，并说明字数差。
const staleR = api.__renderEvidence({ id: 'job-1', jd: 'x'.repeat(120) }, { assessment: assessment() });
check('JD length change hides old score/verdict', staleR.state === 'stale' && !staleR.html.includes('80') && !staleR.html.includes('推荐') && !staleR.html.includes('模型摘要旧快照') && staleR.html.includes('分析可能已过期') && staleR.html.includes('当前岗位 JD 是 120 字') && staleR.html.includes('旧总分与结论已隐藏') && staleR.html.includes('旧快照提醒'));

// 11e. 信息不足 + 全部未知 + 无分数：这是可信的保存结论，不能误伤。
const unknownReq = base({ status: 'unknown', match: null, evidence: '', evidence_verified: null, jd_quote: '', jd_quote_verified: null });
const unknownA = assessment({
  verdict: '信息不足', requirements: [unknownReq],
  computed: { verdict: '信息不足', score: null, coverage_pct: 0, counts: unkCounts },
  model_verdict: '信息不足', model_score: null, summary: '资料不足时的旧摘要'
});
const unknownR = api.__renderEvidence(jb, { assessment: unknownA });
check('信息不足 + all-unknown + no score is trusted (not falsely stale)', unknownR.state === 'ready' && unknownR.stateLabel === '已保存分析' && unknownR.html.includes('信息不足') && unknownR.html.includes('资料不足，未评分') && unknownR.html.includes('旧快照提醒') && !unknownR.html.includes('旧总分与结论已隐藏'));

// 11f. 未通过原文核对的 jd_quote 不能拿来当要求标题（防止绕过「只展示已核对引文」）。
const vTitle = api.evReqView({ status: 'unknown', text: '', jd_quote: '未经核对的 JD 标题', jd_quote_verified: null, evidence: '', evidence_verified: null });
check('unverified jd_quote is never used as title fallback', vTitle.text === '（这条要求没有文字描述）' && vTitle.jdQuote === '' && vTitle.jdDropped === true);
const titleReq = { status: 'met', kind: 'must', weight: 5, match: 1, text: '', evidence: '已核对证据句', evidence_verified: true, jd_quote: '未核对标题原文', jd_quote_verified: false };
const titleA = assessment({ requirements: [titleReq] });
const titleR = api.__renderEvidence(jb, { assessment: titleA });
check('render never shows unverified jd_quote as title', titleR.state === 'ready' && !titleR.html.includes('未核对标题原文') && titleR.html.includes('（这条要求没有文字描述）') && titleR.html.includes('已不采信'));
const verifiedTitleReq = { status: 'unknown', kind: 'must', weight: 5, text: '', evidence: '', evidence_verified: null, jd_quote: '3 年以上经验（JD 原句）', jd_quote_verified: true };
const verifiedTitleA = assessment({
  verdict: '信息不足', requirements: [verifiedTitleReq],
  computed: { verdict: '信息不足', score: null, coverage_pct: 0, counts: unkCounts },
  model_verdict: '信息不足', model_score: null, summary: ''
});
const verifiedTitleR = api.__renderEvidence(jb, { assessment: verifiedTitleA });
check('verified jd_quote may be used as title fallback', verifiedTitleR.state === 'ready' && verifiedTitleR.html.includes('3 年以上经验（JD 原句）') && verifiedTitleR.html.includes('已在 JD 原文核对'));

// 11g. 新增的结论区同样全部转义。
const xssA = assessment({
  verdict: '<img src=x onerror=alert(1)>',
  requirements: [base({ text: '<b>要求</b>', evidence: '<script>alert(2)</script> 已核对', jd_quote: '<i>jd</i>', jd_quote_verified: true })],
  computed: { verdict: '<img src=x onerror=alert(1)>', score: 80, coverage_pct: 100, counts: goodCounts },
  model_verdict: '<img src=x onerror=alert(1)>', model_score: 80,
  summary: '</div><script>alert(3)</script>'
});
const xssR = api.__renderEvidence(jb, { assessment: xssA });
check('trusted render escapes verdict, requirement and summary', xssR.state === 'ready' && !xssR.html.includes('<img') && !xssR.html.includes('<script') && !xssR.html.includes('<b>要求</b>') && !xssR.html.includes('<i>jd</i>') && !xssR.html.includes('</div><script>') && xssR.html.includes('&lt;img') && xssR.html.includes('&lt;script&gt;'));

process.stdout.write(JSON.stringify({ checks: checks }, null, 2));
"""


class JobDecisionBehaviorTest(unittest.TestCase):
    """行为组：用 Node 运行从 ui/job.js 原样截取的纯函数，不启动服务、不联网。"""

    @classmethod
    def setUpClass(cls):
        if not NODE:
            raise unittest.SkipTest("需要 Node.js 才能运行证据视图纯函数测试")
        source = JOB_JS.read_text(encoding="utf-8")
        esc_start = source.index("  const esc = (value) =>")
        esc_end = source.index("  function toast(")
        const_start = source.index("  const EV_STATUS = {")
        const_end = source.index("  function evidenceUrl()")
        pure_start = source.index("  function evText(value)")
        pure_end = source.index("  function renderEvidence()")
        render_end = source.index("  async function loadEvidence()")
        runner = "\n".join([
            "// Node 测试用最小 DOM 桩：真实执行 renderEvidence（只读已保存数据、不发请求）。",
            "function __renderEvidence(jobArg, evArg) {",
            "  job = jobArg;",
            "  evidence = evArg;",
            "  const bodyEl = { innerHTML: '' };",
            "  const stateEl = { dataset: {}, textContent: '' };",
            "  const metaEl = { textContent: '' };",
            "  const linkEl = { href: '', textContent: '' };",
            "  els = {",
            "    '#decision-body': bodyEl, '#decision-state': stateEl,",
            "    '#decision-meta': metaEl, '#decision-full-link': linkEl,",
            "  };",
            "  renderEvidence();",
            "  return { html: bodyEl.innerHTML, state: stateEl.dataset.state, stateLabel: stateEl.textContent,",
            "           meta: metaEl.textContent, linkText: linkEl.textContent, linkHref: linkEl.href };",
            "}",
        ])
        pure = "\n".join([
            "let job = null;",
            "let evidence = null;",
            "let els = {};",
            "const $ = (sel) => els[sel] || null;",
            source[esc_start:esc_end],
            source[const_start:const_end],
            source[const_end:pure_start],
            source[pure_start:pure_end],
            source[pure_end:render_end],
            runner,
            "module.exports = { evReqView: evReqView, evReqHtml: evReqHtml, evGateHtml: evGateHtml, "
            "evConclusionTrust: evConclusionTrust, evSnapshotNote: evSnapshotNote, "
            "trashResult: trashResult, trashErrorCopy: trashErrorCopy, __renderEvidence: __renderEvidence };",
        ])
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        (tmp / "pure.js").write_text(pure, encoding="utf-8")
        (tmp / "harness.js").write_text(NODE_HARNESS, encoding="utf-8")
        proc = subprocess.run([NODE, str(tmp / "harness.js")], cwd=str(tmp),
                              capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            raise AssertionError("Node 行为测试失败：%s\n%s" % (proc.stdout, proc.stderr))
        cls.result = json.loads(proc.stdout)

    @classmethod
    def tearDownClass(cls):
        tmp = getattr(cls, "_tmp", None)
        if tmp is not None:
            tmp.cleanup()

    def test_all_behavior_checks(self):
        checks = self.result.get("checks") or []
        self.assertGreaterEqual(len(checks), 15)
        failed = [c for c in checks if not c.get("ok")]
        self.assertEqual(failed, [], "证据视图行为断言失败：%s" % json.dumps(failed, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
