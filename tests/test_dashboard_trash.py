# -*- coding: utf-8 -*-
"""首页岗位列表「移入回收站」回归测试：确认弹窗、请求、刷新、失败可重试与静态护栏。

不联网、不启动浏览器、不读写真实 data/ 与 profile/。
静态护栏始终运行；行为组复用 test_dashboard_ux 的 Node.js 极简 DOM 桩与假 fetch，
只加载真实 ui/dashboard.js、ui/index.html 与假数据。

运行：cd 求职工作台 && python3 -m unittest tests.test_dashboard_trash -v
"""

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

try:  # discover -s tests 时以顶层模块导入
    from test_dashboard_ux import (
        DASHBOARD_CSS, DASHBOARD_JS, INDEX, NODE, NODE_HARNESS,
        _css_decls, _contrast_ratio, _function_body, _media_block, _tag_with_id,
    )
except ImportError:  # python -m unittest tests.test_dashboard_trash
    from tests.test_dashboard_ux import (
        DASHBOARD_CSS, DASHBOARD_JS, INDEX, NODE, NODE_HARNESS,
        _css_decls, _contrast_ratio, _function_body, _media_block, _tag_with_id,
    )


def _dialog_html(html):
    m = re.search(r'<dialog[^>]*\bid="trash-dialog".*?</dialog>', html, re.S)
    if not m:
        raise AssertionError("ui/index.html 缺少 #trash-dialog 的完整 <dialog> 标记")
    return m.group(0)


def _visible_text(fragment):
    import html as html_lib
    return re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


class DashboardTrashSourceGuardTest(unittest.TestCase):
    """静态护栏：确认弹窗、按钮与卡片同级、可见焦点、窄屏可用、安全请求、错误文案。"""

    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")
        cls.js = DASHBOARD_JS.read_text(encoding="utf-8")
        cls.css = DASHBOARD_CSS.read_text(encoding="utf-8")

    # ---- 确认弹窗标记与诚实文案 ----
    def test_trash_dialog_markup_is_accessible_and_closed_by_default(self):
        tag = re.search(r'<dialog[^>]*\bid="trash-dialog"[^>]*>', self.html).group(0)
        self.assertIn('class="job-trash-dialog"', tag)
        self.assertIn('aria-labelledby="trash-dialog-title"', tag)
        self.assertIn('aria-describedby="trash-dialog-lead"', tag)
        self.assertNotIn(" open", tag, "确认弹窗默认必须关闭")

        for element_id in (
            "trash-dialog-title", "trash-dialog-lead", "trash-job-title", "trash-job-company",
            "trash-job-id", "trash-dialog-error", "trash-error-title", "trash-error-message",
            "trash-error-note", "trash-cancel-btn", "trash-confirm-btn",
        ):
            self.assertIn('id="%s"' % element_id, self.html, "缺少回收站弹窗 DOM 钩子 #%s" % element_id)

        confirm = _tag_with_id(self.html, "trash-confirm-btn")
        self.assertIn('type="button"', confirm)
        self.assertIn('class="btn job-trash-confirm"', confirm)
        self.assertRegex(self.html, r'<button[^>]*id="trash-confirm-btn"[^>]*>确认移入回收站</button>')
        cancel = _tag_with_id(self.html, "trash-cancel-btn")
        self.assertIn('type="button"', cancel)
        self.assertRegex(self.html, r'<button[^>]*id="trash-cancel-btn"[^>]*>取消</button>')

        error = _tag_with_id(self.html, "trash-dialog-error")
        self.assertIn('role="alert"', error)
        self.assertIn('tabindex="-1"', error)
        self.assertIn(" hidden", error, "错误提示初始必须隐藏")

        # 弹窗放在 add-dialog 之外、toast 之前；不会嵌进别的 dialog。
        self.assertLess(self.html.index('id="add-dialog"'), self.html.index('id="trash-dialog"'))
        self.assertLess(self.html.index('id="trash-dialog"'), self.html.index('id="toast"'))
        # 同页两个 dialog 的关闭标签：回收站弹窗必须独立闭合。
        self.assertEqual(len(re.findall(r'id="trash-dialog"', self.html)), 1)

    def test_trash_dialog_copy_is_honest_and_never_promises_permanent_delete(self):
        text = _visible_text(_dialog_html(self.html))
        for phrase in (
            "移入回收站 · 可恢复",
            "把这个岗位移入回收站？",
            "岗位会从岗位库和单岗页移走；关联资料不会删除，之后可以在回收站恢复。",
            "这些关联资料会保留",
            "评估报告、定制简历、开场白、面试准备",
            "求职 CRM 的跟进记录、联系人、面试、任务等关联数据",
            "原始 JD、时间线和岗位文件一起进入回收站；不会自动清空，也不会永久删除。",
            "岗位 ID",
            "公司",
            "取消",
            "确认移入回收站",
        ):
            self.assertIn(phrase, text, "弹窗缺少关键说明：%s" % phrase)
        self.assertNotIn("彻底删除", text)
        self.assertNotIn("立即删除", text)
        self.assertNotIn("清空回收站", text)

    # ---- 行布局与按钮可发现性（紧凑卡片不被撑坏） ----
    def test_row_css_puts_action_beside_link_and_keeps_touch_target(self):
        row = _css_decls(self.css, "body.home .job-row")
        self.assertIn("display: grid", row)
        self.assertIn("grid-template-columns: minmax(0, 1fr) auto", row)
        self.assertIn("body.home .job-row .job-card { min-width: 0; }", self.css)
        self.assertIn("body.home .job-ops { display: flex; align-items: stretch; }", self.css)

        btn = _css_decls(self.css, "body.home .job-trash")
        self.assertIn("width: 62px", btn)
        self.assertIn("min-height: 44px", btn)
        self.assertIn("font-size: 10px", btn)
        self.assertIn("color: #6d6859", btn)
        self.assertIn("background: #fbf7ee", btn)
        hover = _css_decls(self.css, "body.home .job-trash:hover")
        self.assertIn("color: #9c4a34", hover)
        self.assertIn("background: #fbf0e9", hover)
        focus = _css_decls(self.css, "body.home .job-trash:focus-visible")
        self.assertIn("outline: 2px solid", focus)
        self.assertIn("outline-offset: 2px", focus)

        # 颜色对比度达到 WCAG AA（小字 4.5:1）：默认、悬停、确认按钮。
        for fg, bg in (
            ("#6d6859", "#fbf7ee"), ("#9c4a34", "#fbf0e9"), ("#fff9f5", "#a54141"),
        ):
            self.assertGreaterEqual(_contrast_ratio(fg, bg), 4.5, "对比度不足：%s on %s" % (fg, bg))

    def test_trash_dialog_css_is_scoped_to_home_and_responsive(self):
        dialog = _css_decls(self.css, "body.home .job-trash-dialog")
        self.assertIn("width: min(560px, calc(100vw - 28px))", dialog)
        self.assertIn("max-height: min(90vh, 720px)", dialog)
        self.assertIn("overflow: auto", dialog)
        self.assertIn("body.home .job-trash-dialog:not([open]) { display: none; }", self.css)
        backdrop = _css_decls(self.css, "body.home .job-trash-dialog::backdrop")
        self.assertIn("rgba(16, 25, 19, .5)", backdrop)
        confirm = _css_decls(self.css, "body.home .job-trash-confirm")
        self.assertIn("background: #a54141", confirm)
        self.assertIn("color: #fff9f5", confirm)
        self.assertIn("body.home .job-trash-dialog .btn:disabled", self.css)
        self.assertIn("cursor: wait", self.css)

        widths = sorted(int(w) for w in re.findall(r"@media \(max-width: (\d+)px\)", self.css))
        self.assertEqual(widths, [560, 720, 820, 980, 1120], "不能为了新按钮额外堆叠媒体查询")

        m560 = _media_block(self.css, 560)
        self.assertIn("body.home .job-trash { width: 44px; padding: 4px; gap: 0; }", m560)
        self.assertIn("body.home .job-trash-text { display: none; }", m560)
        self.assertIn("body.home .job-trash-dialog-head { padding: 20px 18px 0; }", m560)
        # 桌面宽度里不隐藏文字：窄屏才收成纯图标（aria-label / title 仍在）。
        self.assertNotIn(".job-trash-text { display: none", self.css.split("@media")[0])

    def test_trash_dialog_small_print_contrast_meets_aa(self):
        """features-audit F2：弹窗里 11.5px 小字原用 --muted 只有 3.91 / 4.09，须 ≥4.5:1。"""
        style = (DASHBOARD_CSS.parent / "style.css").read_text(encoding="utf-8")
        tokens = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", style))
        ink2 = tokens["--ink-2"]
        paper = tokens["--paper"]
        self.assertIn("--paper: #f5f2ea", style)
        self.assertIn("--ink-2: #3d4a41", style)

        cases = (
            ("body.home .job-trash-facts dt", paper, "facts dt"),
            ("body.home .job-trash-keep-note", "#fbf7ee", "keep-note"),
        )
        for selector, bg, label in cases:
            decl = _css_decls(self.css, selector)
            self.assertIn("color: var(--ink-2)", decl, "%s 应改用 --ink-2（深色小字）" % label)
            self.assertNotIn("var(--muted)", decl, "%s 在浅底上不能用 --muted" % label)
            self.assertIn("font-size: 11.5px", decl, "%s 仍是 11.5px 小字" % label)
            ratio = _contrast_ratio(ink2, bg)
            self.assertGreaterEqual(ratio, 4.5, "%s 对比度 %.2f:1 应 ≥ 4.5:1" % (label, ratio))
        # 事实面板的实际底色是 var(--paper)；保留框是 #fbf7ee（.job-trash-keep 的 background）。
        keep = _css_decls(self.css, "body.home .job-trash-keep")
        self.assertIn("background: #fbf7ee", keep)
        facts = _css_decls(self.css, "body.home .job-trash-facts")
        self.assertIn("background: var(--paper)", facts)

    # ---- JS 接线：按钮在链接外、只 POST 一次 id、成功原地刷新、不跳转 ----
    def test_render_card_places_trash_button_outside_the_card_link(self):
        card = _function_body(self.js, "renderCard")
        self.assertEqual(card.count('data-action="trash-job"'), 1, "每条岗位恰有一个移入回收站入口")
        a_end = card.index("</a>")
        ops_at = card.index('class="job-ops"')
        button_at = card.index("<button")
        self.assertGreater(ops_at, a_end, "操作区必须排在卡片链接闭合之后")
        self.assertGreater(button_at, a_end, "移入回收站按钮不能嵌在 <a> 里")
        self.assertNotIn('<button', card[:a_end], "卡片链接内部不能出现按钮")
        self.assertNotIn("data-action=\"trash-job\"", card[:a_end])
        self.assertIn('class="job-row', card)
        self.assertIn("data-job-id=", card)
        self.assertIn('aria-label="', card)
        self.assertIn("'移入回收站：' + titleText", card)
        self.assertIn('<span class="job-trash-text">移入回收站</span>', card)
        self.assertIn("移入回收站（可在回收站恢复）", card)
        self.assertIn('class="job-trash-icon"', card)
        self.assertIn('aria-hidden="true"', card)
        self.assertIn('focusable="false"', card)
        self.assertEqual(card.count("<button"), 1, "卡片里只应多出这一个操作按钮")

    def test_bind_delegates_trash_click_and_dialog_events(self):
        bind = _function_body(self.js, "bind")
        self.assertIn("if (action === 'trash-job')", bind)
        self.assertIn("openTrashDialog(job, btn)", bind)
        self.assertIn("trashDlg.addEventListener('cancel'", bind)
        self.assertIn("closeTrashDialog()", bind)
        self.assertIn("trash-confirm-btn", bind)
        self.assertIn("trash-cancel-btn", bind)
        self.assertIn("confirmTrash()", bind)
        self.assertIn("hideTrashError()", bind)

    def test_trash_request_is_token_guarded_id_only_and_never_redirects(self):
        self.assertIn("const TRASH_API = '/api/jobs/trash';", self.js)
        self.assertIn("const JOBS_REFRESH_API = '/api/jobs';", self.js)
        confirm = _function_body(self.js, "confirmTrash")
        self.assertIn("await fetch(TRASH_API", confirm)
        self.assertIn("method: 'POST'", confirm)
        self.assertIn("'Content-Type': 'application/json'", confirm)
        self.assertIn("'X-Jobkit-Token': state.token", confirm)
        self.assertIn("body: JSON.stringify({ id: target.id })", confirm)
        self.assertIn("refreshAfterTrash(target.id)", confirm)
        self.assertIn("renderAfterTrash()", confirm)
        for banned in ("location.href", "location.assign", "location.reload", "window.location", "window.confirm", " alert("):
            self.assertNotIn(banned, confirm, "移入回收站成功后不能跳转/整页刷新/用原生 confirm：%s" % banned)
        self.assertNotIn("DELETE", self.js, "移入回收站不是删除，不能发 DELETE")
        self.assertNotIn('method: \'DELETE\'', self.js)
        # 首页的静态 fetch 目标仍然只有原三个只读/采集接口；回收站走常量，不额外硬编码。
        literal_targets = sorted(re.findall(r"fetch\(\s*'([^']+)'", self.js))
        self.assertEqual(
            literal_targets, sorted(["/api/config", "/api/jobs", "/api/capture"]),
            "首页静态 fetch 目标集合不应改变：%s" % literal_targets)

        refresh = _function_body(self.js, "refreshAfterTrash")
        self.assertIn("fetch(JOBS_REFRESH_API, { cache: 'no-store' })", refresh)
        self.assertIn("data && data.ok && Array.isArray(data.jobs)", refresh)
        self.assertIn("state.jobs = state.jobs.filter((j) => String(j.id) !== String(id));", refresh)
        for banned in ("location", "reload"):
            self.assertNotIn(banned, refresh, "刷新列表不能靠整页刷新：%s" % banned)
        self.assertIn("return synced;", refresh)

    def test_busy_guard_cancel_restore_and_error_copy(self):
        close = _function_body(self.js, "closeTrashDialog")
        self.assertIn("if (trashBusy) return false;", close, "请求进行中不能关闭弹窗")
        self.assertIn("trigger.focus()", close, "取消后应把焦点还给触发按钮")
        self.assertIn("hideTrashDialog()", close)

        opener = _function_body(self.js, "openTrashDialog")
        self.assertIn("if (!job || trashBusy) return;", opener)
        self.assertIn("hideTrashError()", opener)
        self.assertIn("cancelBtn.focus()", opener, "打开弹窗后焦点先落在取消上，避免误触确认")
        self.assertIn("dlg.showModal()", opener)

        busy = _function_body(self.js, "setTrashBusy")
        self.assertIn("confirmBtn.disabled = busy;", busy)
        self.assertIn("confirmBtn.setAttribute('aria-busy', 'true')", busy)
        self.assertIn("cancelBtn.disabled = busy;", busy)
        self.assertIn("'正在移入…'", busy)

        result = _function_body(self.js, "trashResult")
        self.assertIn("code === 'already_trashed'", result)
        self.assertIn("body.ok === true", result)
        self.assertIn("kind: 'success'", result)
        self.assertIn("kind: 'already'", result)
        self.assertIn("kind: 'error'", result)

        errors = _function_body(self.js, "trashErrorCopy")
        for code, title in (
            ("forbidden", "未移入：操作令牌不对"),
            ("not_found", "未移入：找不到这个岗位"),
            ("trash_conflict", "未移入：回收站里已有同 ID 岗位"),
            ("corrupt_job", "未移入：岗位文件损坏"),
            ("id_mismatch", "未移入：岗位文件与 ID 不一致"),
            ("trash_failed", "未移入：移动失败"),
        ):
            self.assertIn("%s:" % code, errors)
            self.assertIn(title, errors, "缺少错误码 %s 的明确标题" % code)
        self.assertIn("没有移入回收站", errors, "未知错误码要有兜底标题")
        self.assertIn("核对", errors, "错误说明要给出核对/重试的方向")
        self.assertIn("刷新工作台页面", errors)

        for phrase in (
            "网络异常，没有收到服务器的确认。",
            "岗位可能已经移入，也可能没有。",
            "请先到回收站核对，或再点一次确认；如果它已经在回收站里，重试不会重复移动。",
            "没有读到服务器的明确确认。",
            "移入回收站的结果还不确定。",
            "请先到回收站核对，或刷新岗位列表后再决定是否重试；如果它已经在回收站里，重试不会重复移动。",
            "这个岗位已经在回收站里，没有重复移动",
            "已把「",
            "移入回收站，可在回收站恢复。",
            "列表刷新失败，请手动刷新核对",
        ):
            self.assertIn(phrase, self.js, "缺少回收站结果文案：%s" % phrase)
        self.assertNotIn("已删除", self.js, "移入回收站不是删除，不能写「已删除」")

    def test_dashboard_js_passes_node_syntax_check(self):
        if not NODE:
            self.skipTest("找不到 node")
        proc = subprocess.run([NODE, "--check", str(DASHBOARD_JS)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, "dashboard.js 语法错误：\n" + (proc.stderr or proc.stdout))


_SCENARIO_NAMES = [
    "trash_controls_and_cancel",
    "trash_success_and_busy",
    "trash_next_candidate_refreshes_main_card",
    "trash_double_click_guard",
    "trash_errors_and_retry",
    "trash_already_and_refresh_fallback",
    "trash_ambiguous_and_retry",
    "trash_xss",
]


def _build_trash_harness():
    """在不改动 test_dashboard_ux.py 的前提下，在其 Node DOM 桩末尾接上回收站场景。"""
    src = NODE_HARNESS

    # task-39：原 DOM 桩的 addEventListener 忽略 capture 参数、dispatchEvent 只走冒泡；
    # 首页成功后的一次性指针守卫跑在 document 捕获阶段，这里只在测试桩内补齐。
    old_el_listener = "  addEventListener(type, fn) { (this._listeners[type] || (this._listeners[type] = [])).push(fn); }"
    assert src.count(old_el_listener) == 1, "test_dashboard_ux 的 FakeElement.addEventListener 变了，需同步回收站桩"
    src = src.replace(
        old_el_listener,
        "  addEventListener(type, fn, opts) { fn._capture = !!(opts === true || (opts && opts.capture)); "
        "(this._listeners[type] || (this._listeners[type] = [])).push(fn); }",
    )

    old_doc_listener = "    addEventListener: function (type, fn) { (doc._listeners[type] || (doc._listeners[type] = [])).push(fn); },"
    assert src.count(old_doc_listener) == 1, "test_dashboard_ux 的 document.addEventListener 变了，需同步回收站桩"
    src = src.replace(
        old_doc_listener,
        "    addEventListener: function (type, fn, opts) { fn._capture = !!(opts === true || (opts && opts.capture)); "
        "(doc._listeners[type] || (doc._listeners[type] = [])).push(fn); },",
    )

    old_dispatch = """  dispatchEvent(ev) {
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
"""
    assert src.count(old_dispatch) == 1, "test_dashboard_ux 的 FakeElement.dispatchEvent 变了，需同步回收站桩"
    new_dispatch = """  dispatchEvent(ev) {
    if (!ev) ev = {};
    if (!ev.target) ev.target = this;
    if (!ev.preventDefault) ev.preventDefault = function () { ev.defaultPrevented = true; };
    if (!ev.stopPropagation) ev.stopPropagation = function () { ev._stopped = true; };
    if (!ev.stopImmediatePropagation) ev.stopImmediatePropagation = function () { ev._stopped = true; };
    if (typeof ev.defaultPrevented !== 'boolean') ev.defaultPrevented = false;
    // task-39: capture -> target -> bubble, so a document capture guard can see a click before #job-list / #filters.
    const path = [];
    let n = this;
    while (n) { path.push(n); n = n.parentNode || null; }
    for (let p = path.length - 1; p >= 0; p--) {
      const node = path[p];
      ev.currentTarget = node;
      const list = (node._listeners && node._listeners[ev.type]) ? node._listeners[ev.type].slice() : [];
      for (let i = 0; i < list.length; i++) {
        if (!list[i]._capture) continue;
        list[i].call(node, ev);
        if (ev._stopped) return true;
      }
    }
    for (let p = 0; p < path.length; p++) {
      const node = path[p];
      ev.currentTarget = node;
      const list = (node._listeners && node._listeners[ev.type]) ? node._listeners[ev.type].slice() : [];
      for (let i = 0; i < list.length; i++) {
        if (list[i]._capture) continue;
        list[i].call(node, ev);
        if (ev._stopped) return true;
      }
    }
    return true;
  }
"""
    src = src.replace(old_dispatch, new_dispatch)

    old_ret = "return { document: document, calls: calls };"
    assert src.count(old_ret) == 1, "test_dashboard_ux 的 makeApp 返回行变了，需同步回收站桩"
    src = src.replace(old_ret, "return { document: document, calls: calls, context: context };")

    old_default = "      return { status: 200, data: { ok: true, jobs: jobsFixture() } };"
    assert src.count(old_default) == 1, "test_dashboard_ux 的默认 jobs 返回行变了，需同步回收站桩"
    xss_branch = """      if (scenario === 'trash_xss') {
        return { status: 200, data: { ok: true, jobs: [
          makeJob('x1', '<img src=x onerror=alert(1)>抖音运营', '待评估', 'pass', {
            company: '<b onmouseover="x()">坏公司</b>',
            location: '上海',
            preview: '"><script>alert(1)</script>',
            tags: ['<svg onload=alert(1)>'],
          }),
          makeJob('x2', '正常岗位', '待评估', 'pass', { company: '正常公司', location: '上海' }),
        ] } };
      }
"""
    src = src.replace(old_default, xss_branch + old_default)

    old_throw = "    else throw new Error('unknown scenario: ' + scenario);"
    assert src.count(old_throw) == 1, "test_dashboard_ux 的场景分发行变了，需同步回收站桩"
    src = src.replace(
        old_throw,
        "    else if (scenario.indexOf('trash_') === 0) await runTrashScenario(scenario);\n" + old_throw,
    )
    return src + _TRASH_SCENARIOS_JS


_TRASH_SCENARIOS_JS = r"""

/* ================= task-28: 首页岗位列表「移入回收站」行为场景 ================= */

function trashButtons(app) {
  return all(app, 'job-list', 'button[data-action="trash-job"]');
}

function trashButtonFor(app, id) {
  const list = trashButtons(app);
  for (let i = 0; i < list.length; i++) if (list[i].dataset.jobId === String(id)) return list[i];
  return null;
}

function trashCalls(app, path, method) {
  return app.calls.filter(function (c) { return c.path === path && c.method === (method || 'GET'); });
}

function jobsMinus(id) {
  return jobsFixture().filter(function (j) { return j.id !== id; });
}

function httpJson(status, data, opts) {
  const o = opts || {};
  return {
    ok: status >= 200 && status < 300,
    status: status,
    json: async function () { if (o.badJson) throw new Error('bad json'); return data; },
    text: async function () { if (o.badJson) throw new Error('bad json'); return JSON.stringify(data); },
  };
}

/* 可编排假 fetch：记录 {path, method, opts}；handler 返回响应对象或抛错。 */
function installTrashFetch(app, handler) {
  app.context.fetch = async function (url, opts) {
    const o = opts || {};
    const path = String(url).split('?')[0];
    const method = o.method || 'GET';
    app.calls.push({ path: path, method: method, opts: o });
    return handler(path, method, o);
  };
}

function installTimers(app) {
  const timers = [];
  app.context.setTimeout = function (fn, ms) { timers.push({ fn: fn, ms: ms }); return timers.length; };
  app.context.clearTimeout = function () {};
  return timers;
}

function trashDialog(app) { return byId(app, 'trash-dialog'); }

function openTrashFor(app, id) {
  const btn = trashButtonFor(app, id);
  assert(btn, '找不到岗位 ' + id + ' 的移入回收站按钮');
  btn.click();
  eq(trashDialog(app).open, true, '点移入回收站后应打开确认弹窗');
  return btn;
}

/* task-39：模拟真实浏览器里的「指针点击」与「链接默认导航」。
   FakeElement.click() 只发 click 且没有 detail；真实指针点击是 pointerdown/mousedown/mouseup/click，
   click.detail 为连续点击数（双击第二击为 2），键盘 Enter/Space 触发的 click.detail 为 0。 */
function pointerClick(el, detail) {
  const d = detail === undefined ? 1 : detail;
  ['pointerdown', 'mousedown', 'mouseup'].forEach(function (type) {
    el.dispatchEvent({ type: type, target: el, button: 0, detail: 1, pointerType: 'mouse' });
  });
  const ev = { type: 'click', target: el, button: 0, detail: d, pointerType: 'mouse' };
  el.dispatchEvent(ev);
  return ev;
}

function installFakePointerBrowser(app) {
  const nav = function (e) {
    if (e.defaultPrevented) return;
    const a = e.target && e.target.closest ? e.target.closest('a') : null;
    if (a && a.getAttribute('href')) app.context.location.pathname = a.getAttribute('href');
  };
  app.document.addEventListener('click', nav);
  return nav;
}

function activeFilter(app) {
  const on = all(app, 'filters', 'button[data-filter]').filter(function (chip) {
    return chip.classList.contains('on');
  });
  return on.map(function (chip) { return chip.dataset.filter; }).join(',');
}

function trashErrorState(app) {
  return {
    hidden: byId(app, 'trash-dialog-error').hidden,
    title: norm(byId(app, 'trash-error-title').textContent),
    message: norm(byId(app, 'trash-error-message').textContent),
    note: norm(byId(app, 'trash-error-note').textContent),
  };
}

function assertTrashButtonsIdle(app) {
  const confirmBtn = byId(app, 'trash-confirm-btn');
  const cancelBtn = byId(app, 'trash-cancel-btn');
  eq(confirmBtn.disabled, false, '请求结束后确认按钮应恢复可点');
  eq(confirmBtn.getAttribute('aria-busy'), null, '请求结束后应移除 aria-busy');
  eq(norm(confirmBtn.textContent), '确认移入回收站', '确认按钮文字应恢复');
  eq(cancelBtn.disabled, false, '请求结束后取消按钮应恢复可点');
}

function assertCardsByIds(app, expectedIds, msg) {
  const ids = cards(app).map(function (c) {
    const row = c.closest('.job-row');
    return row ? row.dataset.jobId : '';
  });
  eq(ids.join(','), expectedIds.join(','), msg || '刷新后的卡片 id 与顺序应正确');
  eq(all(app, 'job-list', '.job-row').length, expectedIds.length, '行数应与卡片数一致');
}

function allListElements(app) {
  const list = byId(app, 'job-list');
  return [list].concat(list.querySelectorAll('*'));
}

function assertNoEventAttrs(list, msg) {
  list.forEach(function (el) {
    Object.keys(el.attrs || {}).forEach(function (k) {
      assert(k.indexOf('on') !== 0, msg + '：<list> 里不应出现内联事件属性 ' + k + '（<' + el.tagName + '>）');
    });
  });
}

async function scenarioTrashControlsAndCancel() {
  const app = await makeApp();
  eq(app.calls.length, 2, '初始只读 config 和 jobs');
  eq(app.calls[0].path, '/api/config');
  eq(app.calls[1].path, '/api/jobs');

  const cards0 = cards(app);
  eq(cards0.length, 5, '默认显示 5 条可看岗位');
  const rows = all(app, 'job-list', '.job-row');
  eq(rows.length, 5, '每条岗位应包一层 .job-row');
  eq(trashButtons(app).length, 5, '每条岗位恰有一个移入回收站按钮');

  const dlg = trashDialog(app);
  assert(dlg, '缺少回收站确认弹窗 #trash-dialog');
  eq(dlg.open, false, '确认弹窗初始关闭');
  eq(dlg.getAttribute('aria-labelledby'), 'trash-dialog-title');
  eq(dlg.getAttribute('aria-describedby'), 'trash-dialog-lead');
  includes(norm(dlg.textContent), '不会自动清空');
  includes(norm(dlg.textContent), '也不会永久删除');
  includes(norm(dlg.textContent), '关联资料');
  eq(byId(app, 'trash-dialog-error').hidden, true, '错误提示初始隐藏');

  rows.forEach(function (row) {
    eq(row.children.length, 2, '行内应只有卡片链接与操作区两块：' + row.dataset.jobId);
    const a = row.children[0];
    const ops = row.children[1];
    assert(a.classList.contains('job-card'), '行内第一块应是岗位卡链接');
    assert(ops.classList.contains('job-ops'), '行内第二块应是独立操作区');
    eq(a.tagName, 'A', '岗位卡仍是整块链接');
    eq(a.getAttribute('href'), '/job/' + row.dataset.jobId, '岗位卡链接地址应保留');
    eq(a.querySelector('button'), null, '链接里不能嵌套按钮');
    eq(a.querySelector('[data-action="trash-job"]'), null, '链接里不能有移入回收站控件');
    const b = ops.querySelector('button[data-action="trash-job"]');
    assert(b, '操作区里应有移入回收站按钮');
    eq(b.closest('a'), null, '移入回收站按钮不能嵌在链接里');
    eq(b.getAttribute('type'), 'button', '按钮 type=button，避免误提交表单');
    eq(b.dataset.jobId, row.dataset.jobId, '按钮 data-job-id 应等于行岗位 ID');
    includes(norm(b.textContent), '移入回收站', '按钮应写出操作名，不能只靠图标');
    const title = norm(row.querySelector('h3').textContent);
    includes(b.getAttribute('aria-label'), '移入回收站');
    includes(b.getAttribute('aria-label'), title, 'aria-label 要带上岗位名');
    const icon = b.querySelector('svg');
    assert(icon, '按钮应带垃圾桶图标');
    eq(icon.getAttribute('aria-hidden'), 'true', '装饰图标对读屏隐藏');
    eq(icon.getAttribute('focusable'), 'false', '装饰图标不进入 Tab 顺序');
  });

  // 打开确认弹窗：标题/公司/ID 来自该行，焦点先落在「取消」。
  const b1 = openTrashFor(app, 'j1');
  eq(norm(byId(app, 'trash-job-title').textContent), '抖音运营主管');
  eq(norm(byId(app, 'trash-job-company').textContent), '示例公司j1');
  eq(norm(byId(app, 'trash-job-id').textContent), 'j1');
  eq(byId(app, 'trash-dialog-error').hidden, true, '打开弹窗时错误提示应隐藏');
  eq(app.document.activeElement, byId(app, 'trash-cancel-btn'), '打开后焦点应在「取消」上');
  eq(app.calls.length, 2, '打开确认弹窗不应发请求');

  // 取消：关闭、焦点回到刚才的按钮、没有请求。
  byId(app, 'trash-cancel-btn').click();
  eq(dlg.open, false, '点取消应关闭弹窗');
  eq(app.document.activeElement, b1, '取消后焦点应回到触发按钮');
  eq(app.calls.length, 2, '取消不应发任何请求');
  eq(byId(app, 'trash-dialog-error').hidden, true);

  // 点图标也能打开（事件委托能从 svg/path 冒泡到按钮）；点遮罩关闭。
  const icon = b1.querySelector('svg');
  icon.click();
  eq(dlg.open, true, '点图标也应打开确认弹窗');
  eq(norm(byId(app, 'trash-job-title').textContent), '抖音运营主管', '图标点击也要正确带上岗位');
  dlg.dispatchEvent({ type: 'click', target: dlg });
  eq(dlg.open, false, '点遮罩应关闭弹窗');
  eq(app.document.activeElement, b1, '点遮罩关闭后焦点应回到触发按钮');

  // Esc（dialog 的 cancel 事件）同样关闭并还焦点，不发请求。
  b1.click();
  eq(dlg.open, true);
  dlg.dispatchEvent({ type: 'cancel', target: dlg });
  eq(dlg.open, false, '按 Esc 应关闭弹窗');
  eq(app.document.activeElement, b1, 'Esc 关闭后焦点应回到触发按钮');
  eq(app.calls.length, 2, '打开/取消/遮罩/Esc 都不能发请求');
  includes(listText(app), '抖音运营主管', '取消后列表不变');

  console.log('PASS trash_controls_and_cancel');
}

async function scenarioTrashSuccessAndBusy() {
  const app = await makeApp();
  const timers = installTimers(app);
  let reloads = 0;
  app.context.location.reload = function () { reloads += 1; };
  const beforeHref = app.context.location.href;
  const beforeCards = cards(app).length;
  const beforeSummary = summaryText(app);
  const beforeQueue = norm(byId(app, 'queue-count').textContent);

  let releasePost = null;
  const postGate = new Promise(function (resolve) { releasePost = resolve; });
  installTrashFetch(app, async function (path, method) {
    if (path === '/api/jobs/trash' && method === 'POST') {
      await postGate;
      return httpJson(200, { ok: true, id: 'j1', trashed: true, trashed_at: '2026-12-27T00:00:00', meta_written: true, entry: 'j1.md', warnings: [] });
    }
    if (path === '/api/jobs' && method === 'GET') return httpJson(200, { ok: true, jobs: jobsMinus('j1') });
    throw new Error('unexpected trash fetch: ' + method + ' ' + path);
  });

  const b1 = openTrashFor(app, 'j1');
  const dlg = trashDialog(app);
  const confirmBtn = byId(app, 'trash-confirm-btn');
  const cancelBtn = byId(app, 'trash-cancel-btn');
  const errorBox = byId(app, 'trash-dialog-error');

  confirmBtn.click();
  await flush(5);
  eq(trashCalls(app, '/api/jobs/trash', 'POST').length, 1, '确认后应只发一次 POST');
  eq(confirmBtn.disabled, true, '请求进行中确认按钮应禁用');
  eq(confirmBtn.getAttribute('aria-busy'), 'true', '请求进行中应有 aria-busy');
  includes(norm(confirmBtn.textContent), '正在移入', '请求进行中按钮应说明正在处理');
  eq(cancelBtn.disabled, true, '请求进行中取消按钮应禁用');
  eq(dlg.open, true, '请求进行中弹窗不能先关闭');
  eq(errorBox.hidden, true, '请求进行中不应显示旧错误');

  confirmBtn.click();
  confirmBtn.click();
  await flush(5);
  eq(trashCalls(app, '/api/jobs/trash', 'POST').length, 1, '繁忙时重复点确认不能重复 POST');

  cancelBtn.click();
  eq(dlg.open, true, '请求进行中取消按钮不应关闭');
  dlg.dispatchEvent({ type: 'cancel', target: dlg });
  eq(dlg.open, true, '请求进行中 Esc 不应关闭');
  dlg.dispatchEvent({ type: 'click', target: dlg });
  eq(dlg.open, true, '请求进行中点击遮罩不应关闭');
  eq(trashCalls(app, '/api/jobs/trash', 'POST').length, 1, '繁忙时的取消/遮罩/Esc 不能发请求');
  eq(app.calls.length, 3, '处理中只有初始 2 次读和 1 次 POST');

  releasePost();
  await flush(140);

  eq(dlg.open, false, '成功后弹窗应关闭');
  assertTrashButtonsIdle(app);
  eq(errorBox.hidden, true);
  eq(trashButtonFor(app, 'j1'), null, '成功后 j1 的行动作应消失');
  assert(trashButtonFor(app, 'j2'), '其他岗位的按钮不能丢失');
  eq(cards(app).length, beforeCards - 1, '成功后列表应少一条');
  assertCardsByIds(app, ['j2', 'j4', 'j5', 'j6'], '移除 j1 后应保留其余可看岗位');
  const hrefs = cards(app).map(function (c) { return c.getAttribute('href'); });
  excludes(hrefs.join(' | '), '/job/j1', '列表里不应再有 j1 的链接');

  const posts = trashCalls(app, '/api/jobs/trash', 'POST');
  eq(posts.length, 1, '成功后不能重复 POST');
  eq(posts[0].opts.method, 'POST', '请求方法应是 POST');
  eq(posts[0].opts.headers['Content-Type'], 'application/json');
  eq(posts[0].opts.headers['X-Jobkit-Token'], 'test-token', '必须带操作令牌');
  eq(JSON.stringify(JSON.parse(posts[0].opts.body)), '{"id":"j1"}', '只提交 id，不把整份岗位写回');

  const seq = app.calls.map(function (c) { return c.method + ' ' + c.path; }).join(' | ');
  eq(seq, 'GET /api/config | GET /api/jobs | POST /api/jobs/trash | GET /api/jobs',
     '成功顺序：POST 确认后重读一次列表');
  eq(app.calls[3].opts.cache, 'no-store', '重读列表不要用缓存');
  eq(reloads, 0, '成功后不能整页跳转/刷新');
  eq(app.context.location.href, beforeHref, '成功后地址不应变化');

  assert(summaryText(app) !== beforeSummary, '列表摘要应随数量更新');
  eq(norm(byId(app, 'queue-count').textContent), '4 条在跟', '在跟队列计数应更新为 4');
  assert(norm(byId(app, 'queue-count').textContent) !== beforeQueue);

  const toastEl = byId(app, 'toast');
  assert(toastEl.classList.contains('show'), '成功后应有 toast 提示');
  const toastText = norm(toastEl.textContent);
  includes(toastText, '已把「抖音运营主管」移入回收站');
  includes(toastText, '可在回收站恢复');
  excludes(toastText, '已删除');
  excludes(toastText, '永久删除');
  eq(timers.filter(function (t) { return t.ms === 4600; }).length, 1, 'toast 应在 4.6 秒后自动收起');

  const nextGo = byId(app, 'next-actions').querySelector('.next-go');
  assert(nextGo, '移除后今日下一步仍应有主按钮');
  eq(app.document.activeElement, nextGo, '成功移除后焦点应落到下一步主按钮，而不是消失');

  console.log('PASS trash_success_and_busy');
}

async function scenarioTrashErrorsAndRetry() {
  const cases = [
    { status: 403, code: 'forbidden', error: '操作令牌不对，请刷新工作台页面后再试',
      title: '未移入：操作令牌不对', noteHas: '刷新工作台页面' },
    { status: 404, code: 'not_found', error: '找不到岗位 j1',
      title: '未移入：找不到这个岗位', noteHas: '核对' },
    { status: 409, code: 'trash_conflict', error: '回收站里已有同 ID 岗位',
      title: '未移入：回收站里已有同 ID 岗位', noteHas: '核对' },
    { status: 500, code: 'corrupt_job', error: '岗位文件损坏，无法移入',
      title: '未移入：岗位文件损坏', noteHas: '核对' },
    { status: 409, code: 'id_mismatch', error: '岗位文件与 id 不一致',
      title: '未移入：岗位文件与 ID 不一致', noteHas: '核对' },
    { status: 500, code: 'trash_failed', error: '移动失败',
      title: '未移入：移动失败', noteHas: '稍后重试' },
    { status: 500, code: 'weird_new_code', error: '服务端说不行',
      title: '没有移入回收站', noteHas: '核对' },
  ];

  const app = await makeApp();
  installTimers(app);
  let phase = 'errors';
  let postCount = 0;
  installTrashFetch(app, async function (path, method) {
    if (path === '/api/jobs/trash' && method === 'POST') {
      postCount += 1;
      if (phase === 'errors') {
        assert(postCount - 1 < cases.length, '错误用例不应超出');
        const c = cases[postCount - 1];
        return httpJson(c.status, { ok: false, code: c.code, error: c.error });
      }
      return httpJson(200, { ok: true, id: 'j1', trashed: true });
    }
    if (path === '/api/jobs' && method === 'GET') return httpJson(200, { ok: true, jobs: jobsMinus('j1') });
    throw new Error('unexpected fetch: ' + method + ' ' + path);
  });

  openTrashFor(app, 'j1');
  const dlg = trashDialog(app);
  const confirmBtn = byId(app, 'trash-confirm-btn');
  const cancelBtn = byId(app, 'trash-cancel-btn');
  const errorBox = byId(app, 'trash-dialog-error');

  for (let i = 0; i < cases.length; i++) {
    const c = cases[i];
    const postsBefore = postCount;
    const getsBefore = trashCalls(app, '/api/jobs', 'GET').length;
    confirmBtn.click();
    await flush(90);
    eq(postCount, postsBefore + 1, '第 ' + (i + 1) + ' 个错误用例应刚发出 1 个 POST');
    eq(dlg.open, true, '出错后弹窗应保持打开：' + c.code);
    const err = trashErrorState(app);
    eq(err.hidden, false, '出错后应显示错误提示：' + c.code);
    eq(err.title, c.title, '错误标题应准确：' + c.code);
    eq(err.message, c.error, '错误消息应保留服务端原文：' + c.code);
    includes(err.note, c.noteHas, '错误说明应给出下一步：' + c.code);
    assert(trashButtonFor(app, 'j1'), '出错后 j1 按钮应还在');
    eq(cards(app).length, 5, '出错后卡片数不应变化');
    eq(trashCalls(app, '/api/jobs', 'GET').length, getsBefore, '出错后不能自动重读列表');
    eq(cancelBtn.disabled, false, '出错后取消按钮应可点');
    assertTrashButtonsIdle(app);
    eq(app.document.activeElement, errorBox, '错误框应获得焦点，读屏能马上读到');
  }

  // 最后一个错误之后直接重试成功：弹窗收尾、列表刷新、toast 正常。
  phase = 'ok';
  const getsBefore = trashCalls(app, '/api/jobs', 'GET').length;
  confirmBtn.click();
  await flush(140);
  eq(postCount, cases.length + 1, '每个错误各 1 次 POST + 最后 1 次成功重试');
  eq(dlg.open, false, '重试成功后弹窗应关闭');
  eq(cards(app).length, 4, '重试成功后 j1 被移除');
  eq(trashButtonFor(app, 'j1'), null);
  eq(errorBox.hidden, true, '收尾成功后错误提示应清除');
  eq(trashCalls(app, '/api/jobs', 'GET').length, getsBefore + 1, '重试成功后重读一次列表');
  assertTrashButtonsIdle(app);
  includes(norm(byId(app, 'toast').textContent), '已把「抖音运营主管」移入回收站');

  console.log('PASS trash_errors_and_retry');
}

async function scenarioTrashAlreadyAndRefreshFallback() {
  // A: 服务端说已经在回收站 → 幂等成功，刷新、关闭、toast 不重复移动。
  let app = await makeApp();
  installTimers(app);
  let postCount = 0;
  installTrashFetch(app, async function (path, method) {
    if (path === '/api/jobs/trash' && method === 'POST') {
      postCount += 1;
      return httpJson(409, { ok: false, code: 'already_trashed', error: '岗位 j1 已经在回收站里' });
    }
    if (path === '/api/jobs' && method === 'GET') return httpJson(200, { ok: true, jobs: jobsMinus('j1') });
    throw new Error('unexpected fetch: ' + method + ' ' + path);
  });
  openTrashFor(app, 'j1');
  byId(app, 'trash-confirm-btn').click();
  await flush(140);
  eq(postCount, 1, 'already 场景只发 1 次 POST');
  eq(trashDialog(app).open, false, 'already_trashed 是幂等成功，弹窗应关闭');
  eq(trashCalls(app, '/api/jobs', 'GET').length, 2, 'already 后应重读一次列表');
  eq(trashButtonFor(app, 'j1'), null, 'already 后 j1 不应留在列表');
  assertCardsByIds(app, ['j2', 'j4', 'j5', 'j6'], 'already 后列表刷新为 4 条');
  assertTrashButtonsIdle(app);
  eq(byId(app, 'trash-dialog-error').hidden, true, 'already 不走错误提示');
  let toastText = norm(byId(app, 'toast').textContent);
  includes(toastText, '已经在回收站里');
  includes(toastText, '没有重复移动');
  includes(toastText, '列表已刷新');
  excludes(toastText, '已把「');

  // B: POST 成功但重读列表 500 → 仍关闭弹窗、按 id 本地移除、toast 提示手动刷新核对。
  app = await makeApp();
  installTimers(app);
  postCount = 0;
  installTrashFetch(app, async function (path, method) {
    if (path === '/api/jobs/trash' && method === 'POST') {
      postCount += 1;
      return httpJson(200, { ok: true, id: 'j1', trashed: true });
    }
    if (path === '/api/jobs' && method === 'GET') return httpJson(500, { ok: false, error: '读取失败' });
    throw new Error('unexpected fetch: ' + method + ' ' + path);
  });
  openTrashFor(app, 'j1');
  byId(app, 'trash-confirm-btn').click();
  await flush(140);
  eq(postCount, 1);
  eq(trashDialog(app).open, false, '刷新失败也不能把已确认成功的弹窗留着');
  assertCardsByIds(app, ['j2', 'j4', 'j5', 'j6'], '刷新失败时按已确认的 id 本地移除');
  eq(trashButtonFor(app, 'j1'), null);
  assertTrashButtonsIdle(app);
  toastText = norm(byId(app, 'toast').textContent);
  includes(toastText, '已把「抖音运营主管」移入回收站');
  includes(toastText, '列表刷新失败，请手动刷新核对');
  eq(trashCalls(app, '/api/jobs', 'GET').length, 2, '失败后仍只重读一次');

  // C: 重读列表网络抛错 → 同样本地兜底，不把已成功的操作说成失败。
  app = await makeApp();
  installTimers(app);
  postCount = 0;
  installTrashFetch(app, async function (path, method) {
    if (path === '/api/jobs/trash' && method === 'POST') {
      postCount += 1;
      return httpJson(200, { ok: true, id: 'j1', trashed: true });
    }
    if (path === '/api/jobs' && method === 'GET') throw new Error('network down');
    throw new Error('unexpected fetch: ' + method + ' ' + path);
  });
  openTrashFor(app, 'j1');
  byId(app, 'trash-confirm-btn').click();
  await flush(140);
  eq(postCount, 1);
  eq(trashDialog(app).open, false);
  assertCardsByIds(app, ['j2', 'j4', 'j5', 'j6'], '重读列表网络失败时也要本地移除 j1');
  toastText = norm(byId(app, 'toast').textContent);
  includes(toastText, '已把「抖音运营主管」移入回收站');
  includes(toastText, '列表刷新失败，请手动刷新核对');

  console.log('PASS trash_already_and_refresh_fallback');
}

async function scenarioTrashAmbiguousAndRetry() {
  const app = await makeApp();
  installTimers(app);
  let mode = 'network';
  let postCount = 0;
  installTrashFetch(app, async function (path, method) {
    if (path === '/api/jobs/trash' && method === 'POST') {
      postCount += 1;
      if (mode === 'network') throw new Error('network down');
      if (mode === 'badjson') return httpJson(200, null, { badJson: true });
      if (mode === 'already') return httpJson(409, { ok: false, code: 'already_trashed', error: '岗位 j1 已经在回收站里' });
      throw new Error('unexpected mode ' + mode);
    }
    if (path === '/api/jobs' && method === 'GET') return httpJson(200, { ok: true, jobs: jobsMinus('j1') });
    throw new Error('unexpected fetch: ' + method + ' ' + path);
  });

  openTrashFor(app, 'j1');
  const dlg = trashDialog(app);
  const confirmBtn = byId(app, 'trash-confirm-btn');
  const errorBox = byId(app, 'trash-dialog-error');

  // 1) 网络异常：结果不确定，不能关闭、不能移除、不能自动刷新。
  confirmBtn.click();
  await flush(90);
  eq(postCount, 1);
  eq(dlg.open, true, '网络异常时不能假设失败并关闭');
  eq(cards(app).length, 5, '网络异常时列表不能先减少');
  assert(trashButtonFor(app, 'j1'), '网络异常后 j1 按钮应还在');
  eq(trashCalls(app, '/api/jobs', 'GET').length, 1, '网络异常时不要自动重读列表');
  let err = trashErrorState(app);
  eq(err.hidden, false);
  eq(err.title, '网络异常，没有收到服务器的确认。');
  eq(err.message, '岗位可能已经移入，也可能没有。');
  includes(err.note, '请先到回收站核对');
  includes(err.note, '重试不会重复移动');
  assertTrashButtonsIdle(app);
  eq(app.document.activeElement, errorBox);

  // 2) 重试返回 200 但 JSON 读不出来：仍是不确定，不能断言成功/失败。
  mode = 'badjson';
  confirmBtn.click();
  await flush(90);
  eq(postCount, 2, '重试应重新发 POST');
  eq(dlg.open, true, '没有明确确认时弹窗保持打开');
  eq(cards(app).length, 5);
  assert(trashButtonFor(app, 'j1'), '结果不确定时 j1 按钮应还在');
  eq(trashCalls(app, '/api/jobs', 'GET').length, 1);
  err = trashErrorState(app);
  eq(err.hidden, false);
  eq(err.title, '没有读到服务器的明确确认。');
  eq(err.message, '移入回收站的结果还不确定。');
  includes(err.note, '刷新岗位列表后再决定是否重试');
  includes(err.note, '重试不会重复移动');
  assertTrashButtonsIdle(app);

  // 3) 再重试返回 already_trashed：按幂等成功收尾，刷新列表、toast 不重复移动。
  mode = 'already';
  confirmBtn.click();
  await flush(140);
  eq(postCount, 3);
  eq(dlg.open, false, 'already 后应收尾关闭');
  assertCardsByIds(app, ['j2', 'j4', 'j5', 'j6'], '最终收尾后列表为 4 条');
  eq(trashButtonFor(app, 'j1'), null);
  assertTrashButtonsIdle(app);
  eq(errorBox.hidden, true, '收尾成功后错误提示应清除');
  const toastText = norm(byId(app, 'toast').textContent);
  includes(toastText, '已经在回收站里');
  includes(toastText, '没有重复移动');

  console.log('PASS trash_ambiguous_and_retry');
}

async function scenarioTrashXss() {
  const app = await makeApp();
  installTimers(app);
  eq(cards(app).length, 2, '恶意数据场景应显示 2 条岗位');
  const evilTitle = '<img src=x onerror=alert(1)>抖音运营';
  const evilCompany = '<b onmouseover="x()">坏公司</b>';
  const list = byId(app, 'job-list');
  eq(list.querySelector('img'), null, '岗位字段里的 <img> 不能被解析成元素');
  eq(list.querySelector('script'), null, '岗位字段里的 <script> 不能被解析成元素');
  eq(list.querySelector('b'), null, '岗位字段里的 <b> 不能被解析成元素');
  const listEls = allListElements(app);
  assertNoEventAttrs(listEls, '恶意数据');
  listEls.forEach(function (el) {
    if (el.tagName === 'SCRIPT' || el.tagName === 'IMG') fail('列表里不应产生 ' + el.tagName + ' 元素');
  });

  const x1 = cards(app).filter(function (c) { return c.getAttribute('href') === '/job/x1'; })[0];
  assert(x1, '应渲染 x1 岗位');
  eq(norm(x1.querySelector('h3').textContent), evilTitle, '恶意标题应原样作为文本显示');
  includes(norm(x1.textContent), evilCompany, '恶意公司名应原样作为文本显示');
  includes(norm(x1.textContent), '<svg onload=alert(1)>', '恶意标签字段应原样作为文本显示');
  includes(norm(x1.textContent), '"><script>alert(1)</script>', '恶意 JD 预览应原样作为文本显示');

  const b1 = trashButtonFor(app, 'x1');
  assert(b1, '恶意标题岗位也要有移入回收站按钮');
  includes(b1.getAttribute('aria-label'), '移入回收站：');
  includes(b1.getAttribute('aria-label'), evilTitle, 'aria-label 里应包含原始岗位标题');
  b1.click();
  const dlg = trashDialog(app);
  eq(dlg.open, true);
  eq(norm(byId(app, 'trash-job-title').textContent), evilTitle, '弹窗标题要用 textContent 安全填充');
  eq(norm(byId(app, 'trash-job-company').textContent), evilCompany, '弹窗公司名要用 textContent 安全填充');
  eq(dlg.querySelector('img'), null, '弹窗里不能注入 img');
  eq(dlg.querySelector('b'), null, '弹窗里不能注入 b 元素');
  eq(dlg.querySelector('script'), null, '弹窗里不能注入 script');
  assertNoEventAttrs([dlg].concat(dlg.querySelectorAll('*')), '恶意数据弹窗');

  installTrashFetch(app, async function (path, method) {
    if (path === '/api/jobs/trash' && method === 'POST') return httpJson(200, { ok: true, id: 'x1', trashed: true });
    if (path === '/api/jobs' && method === 'GET') {
      return httpJson(200, { ok: true, jobs: [makeJob('x2', '正常岗位', '待评估', 'pass', { company: '正常公司', location: '上海' })] });
    }
    throw new Error('unexpected fetch: ' + method + ' ' + path);
  });
  byId(app, 'trash-confirm-btn').click();
  await flush(140);
  assertCardsByIds(app, ['x2'], '刷新后只剩 x2');
  eq(dlg.open, false, '成功后弹窗关闭');
  const toastEl = byId(app, 'toast');
  eq(toastEl.querySelector('img'), null, 'toast 不能把标题当 HTML 解析');
  eq(toastEl.querySelector('b'), null);
  const toastText = norm(toastEl.textContent);
  includes(toastText, '已把「');
  includes(toastText, '移入回收站');
  includes(toastText, '…', '长标题在 toast 里应截断');

  console.log('PASS trash_xss');
}

async function scenarioTrashNextCandidateRefreshesMainCard() {
  const app = await makeApp();
  installTimers(app);
  includes(dashText(app, 'next-title'), '内容运营负责人', '默认主卡应显示当前在跟的面试中岗位');
  const nextGoBefore = byId(app, 'next-actions').querySelector('.next-go');
  assert(nextGoBefore, '默认主卡应有下一步主按钮');
  eq(nextGoBefore.getAttribute('href'), '/job/j6', '删除前主按钮应指向 j6');
  includes(dashText(app, 'next-sub'), '面试中');
  const beforeSummary = summaryText(app);
  const beforePace = dashText(app, 'pace-label');
  const beforeQueue = norm(byId(app, 'queue-count').textContent);

  let postCount = 0;
  installTrashFetch(app, async function (path, method) {
    if (path === '/api/jobs/trash' && method === 'POST') {
      postCount += 1;
      return httpJson(200, { ok: true, id: 'j6', trashed: true });
    }
    if (path === '/api/jobs' && method === 'GET') {
      // 服务端最新列表：j6 已被移走；j4 也被另一处改动移出了可见范围。
      // 因此刷新后的列表、计数、主卡都必须以这次重读结果为准，不能只靠旧 state 本地推算。
      return httpJson(200, { ok: true, jobs: jobsMinus('j6').filter(function (j) { return j.id !== 'j4'; }) });
    }
    throw new Error('unexpected fetch: ' + method + ' ' + path);
  });

  openTrashFor(app, 'j6');
  eq(norm(byId(app, 'trash-job-title').textContent), '内容运营负责人', '弹窗应展示当前主卡岗位');
  eq(norm(byId(app, 'trash-job-id').textContent), 'j6');
  byId(app, 'trash-confirm-btn').click();
  await flush(140);

  eq(postCount, 1, '成功移走当前 next 只应发一次 POST');
  eq(trashDialog(app).open, false, '成功后弹窗应关闭');
  assertCardsByIds(app, ['j1', 'j2', 'j5'], '列表与计数应以刷新后的服务端列表为准');
  eq(trashButtonFor(app, 'j6'), null, 'j6 的行与按钮应消失');
  const hrefsAfter = cards(app).map(function (c) { return c.getAttribute('href'); }).join(' | ');
  excludes(hrefsAfter, '/job/j6');
  excludes(hrefsAfter, '/job/j4', '刷新后的列表里不应再有 j4');

  // 主卡（今日下一步）必须一起刷新：新 next 是刷新列表里的 j5，不是旧 state 的 j6，也不是旧列表的 j4。
  const nextText = dashText(app, 'next-title');
  includes(nextText, '千川投手', '移走当前 next 后，主卡应换成刷新列表中的下一个候选');
  excludes(nextText, '内容运营负责人', '主卡不能继续显示已移入回收站的岗位');
  excludes(nextText, '直播运营主管', '主卡应使用刷新后的列表，而不是旧列表');
  const nextGo = byId(app, 'next-actions').querySelector('.next-go');
  assert(nextGo, '刷新主卡后仍应有下一步主按钮');
  eq(nextGo.getAttribute('href'), '/job/j5', '主按钮应指向新的 next（j5）');
  eq(norm(byId(app, 'next-actions').querySelector('.next-count').textContent), '候选 1 / 3',
     '主卡候选进度应按刷新后的候选池更新');
  includes(dashText(app, 'next-sub'), '已有评估记录（评估报告已出，暂无评分）', '主卡说明应换成新岗位的记录');
  const actionHrefs = byId(app, 'next-actions').querySelectorAll('a').map(function (a) {
    return a.getAttribute('href') || '';
  }).join(' | ');
  includes(actionHrefs, '/job/j5', '主卡链接应指向新的 next');
  excludes(actionHrefs, '/job/j6', '主卡里不能残留 j6 的链接');
  excludes(actionHrefs, '/job/j4', '主卡里不能残留刷新后已不存在的 j4 链接');

  // 摘要、队列计数、节奏条、焦点都随新的列表更新。
  assert(summaryText(app) !== beforeSummary, '列表摘要应更新');
  includes(summaryText(app), '显示 3 / 4 个岗位', '摘要应反映刷新后的 4 条记录中显示 3 条');
  eq(norm(byId(app, 'queue-count').textContent), '3 条在跟', '在跟队列计数应更新为 3');
  assert(norm(byId(app, 'queue-count').textContent) !== beforeQueue);
  includes(dashText(app, 'pace-label'), '2 / 3 已有评分/报告', '节奏条应随新的候选池更新');
  assert(dashText(app, 'pace-label') !== beforePace);
  eq(app.document.activeElement, nextGo, '成功移走后焦点应落到新的下一步主按钮');
  const toastText = norm(byId(app, 'toast').textContent);
  includes(toastText, '已把「内容运营负责人」移入回收站');
  includes(toastText, '可在回收站恢复');

  const seq = app.calls.map(function (c) { return c.method + ' ' + c.path; }).join(' | ');
  eq(seq, 'GET /api/config | GET /api/jobs | POST /api/jobs/trash | GET /api/jobs',
     '顺序：初始两次只读 → 一次 POST → 重读一次列表');

  console.log('PASS trash_next_candidate_refreshes_main_card');
}

async function scenarioTrashDoubleClickGuard() {
  /* (1) 15ms 级快双击：第二击落在刷新后的新岗位卡上，不能导航到 /job/j2。 */
  {
    const app = await makeApp();
    installFakePointerBrowser(app);
    installTimers(app);
    installTrashFetch(app, async function (path, method) {
      if (path === '/api/jobs/trash' && method === 'POST') {
        return httpJson(200, { ok: true, id: 'j1', trashed: true });
      }
      if (path === '/api/jobs' && method === 'GET') return httpJson(200, { ok: true, jobs: jobsMinus('j1') });
      throw new Error('unexpected trash fetch: ' + method + ' ' + path);
    });
    openTrashFor(app, 'j1');
    byId(app, 'trash-confirm-btn').click();
    await flush(140);
    assertCardsByIds(app, ['j2', 'j4', 'j5', 'j6'], '第一击成功后应刷新列表');
    eq(app.context.location.pathname, '/', '第一次确认本身不应跳转');
    eq(trashCalls(app, '/api/jobs/trash', 'POST').length, 1, '第一击只发一次 POST');

    const freshRow = all(app, 'job-list', '.job-row').filter(function (r) { return r.dataset.jobId === 'j2'; })[0];
    assert(freshRow, '刷新后新首行岗位行应存在');
    const freshFirst = freshRow.querySelector('.job-card');
    assert(freshFirst, '刷新后新首行岗位卡应可被第二击命中');
    const second = pointerClick(freshFirst, 2);
    eq(second.defaultPrevented, true, '成功后紧接着的第二击应被捕获阶段 preventDefault');
    eq(app.context.location.pathname, '/', '快双击的第二击不能穿透导航到新岗位');
    eq(trashCalls(app, '/api/jobs/trash', 'POST').length, 1, '双击不能多发 POST');
    eq(cards(app).length, 4, '双击后列表应仍是 4 行');

    // 一次性守卫：吞掉这一击后即撤防，下一次普通单击（筛选）应立即恢复。
    const chip = all(app, 'filters', 'button[data-filter]').filter(function (c) { return c.dataset.filter === '已投递'; })[0];
    assert(chip, '应有「已投递」筛选 chip');
    pointerClick(chip, 1);
    eq(activeFilter(app), '已投递', '守卫撤下后，后续正常单击筛选应立即生效');
    eq(app.context.location.pathname, '/', '点筛选不应导航');
  }

  /* (2) 120ms 级双击：第二击落在刷新后同坐标的筛选 chip（不投）上，不能改筛选。 */
  {
    const app = await makeApp();
    installFakePointerBrowser(app);
    installTimers(app);
    installTrashFetch(app, async function (path, method) {
      if (path === '/api/jobs/trash' && method === 'POST') return httpJson(200, { ok: true, id: 'j1', trashed: true });
      if (path === '/api/jobs' && method === 'GET') return httpJson(200, { ok: true, jobs: jobsMinus('j1') });
      throw new Error('unexpected trash fetch: ' + method + ' ' + path);
    });
    openTrashFor(app, 'j1');
    byId(app, 'trash-confirm-btn').click();
    await flush(140);
    eq(activeFilter(app), '全部', '初始筛选应是「全部」');
    eq(app.context.location.pathname, '/', '确认成功后 pathname 应仍为根路径');
    const beforeHrefs = cards(app).map(function (c) { return c.getAttribute('href'); }).join('|');
    const beforeSummary = summaryText(app);
    const notInterested = all(app, 'filters', 'button[data-filter]').filter(function (c) { return c.dataset.filter === '不投'; })[0];
    assert(notInterested, '应有「不投」筛选 chip');
    const second = pointerClick(notInterested, 2);
    eq(second.defaultPrevented, true, '120ms 后的第二击应被一次性守卫吞掉');
    eq(activeFilter(app), '全部', '第二击不能把筛选切成「不投」');
    eq(cards(app).map(function (c) { return c.getAttribute('href'); }).join('|'), beforeHrefs, '穿透被吞后列表不应变化');
    eq(summaryText(app), beforeSummary, '穿透被吞后摘要不应变化');
    eq(app.context.location.pathname, '/', '筛选穿透被吞后 pathname 仍为根路径');
    eq(trashCalls(app, '/api/jobs/trash', 'POST').length, 1, '120ms 双击仍只发一次 POST');
    eq(app.calls.map(function (c) { return c.method + ' ' + c.path; }).join(' | '),
       'GET /api/config | GET /api/jobs | POST /api/jobs/trash | GET /api/jobs',
       '双击不能多发刷新或其它请求');
  }

  /* (3) 键盘不被阻：成功后焦点落在下一步主按钮；Enter 触发的 click(detail=0) 照常导航。
         同时验证 450ms 超时后自动撤防，普通单击恢复。 */
  {
    const app = await makeApp();
    installFakePointerBrowser(app);
    const timers = installTimers(app);
    installTrashFetch(app, async function (path, method) {
      if (path === '/api/jobs/trash' && method === 'POST') return httpJson(200, { ok: true, id: 'j1', trashed: true });
      if (path === '/api/jobs' && method === 'GET') return httpJson(200, { ok: true, jobs: jobsMinus('j1') });
      throw new Error('unexpected trash fetch: ' + method + ' ' + path);
    });
    openTrashFor(app, 'j1');
    byId(app, 'trash-confirm-btn').click();
    await flush(140);
    const nextGo = byId(app, 'next-actions').querySelector('.next-go');
    assert(nextGo, '成功后今日下一步应有主按钮');
    eq(app.document.activeElement, nextGo, '成功后焦点应落在下一步主按钮');
    eq(app.context.location.pathname, '/', '成功确认本身不跳转');
    const keyboardClick = { type: 'click', target: nextGo, button: 0, detail: 0 };
    nextGo.dispatchEvent(keyboardClick);
    eq(keyboardClick.defaultPrevented, false, '键盘 Enter/Space 触发的 click(detail=0) 不能被守卫拦截');
    eq(app.context.location.pathname, nextGo.getAttribute('href'), '键盘激活下一步链接应照常导航');
    const guardTimers = timers.filter(function (t) { return t.ms === 450; });
    eq(guardTimers.length, 1, '成功后应只装一个 450ms 一次性点击守卫定时器');
    eq(timers.filter(function (t) { return t.ms === 4600; }).length, 1, 'toast 定时器不受影响');

    // 回到列表页再验证超时撤防后的普通单击：筛选应恢复可用。
    app.context.location.pathname = '/';
    guardTimers[0].fn();
    const evaluated = all(app, 'filters', 'button[data-filter]').filter(function (c) { return c.dataset.filter === '已评估'; })[0];
    assert(evaluated, '应有「已评估」筛选 chip');
    pointerClick(evaluated, 1);
    eq(activeFilter(app), '已评估', '450ms 守卫超时撤防后，普通单击筛选应恢复生效');
    eq(app.context.location.pathname, '/', '点筛选不应导航');
  }

  console.log('PASS trash_double_click_guard');
}

async function runTrashScenario(scenario) {
  if (scenario === 'trash_controls_and_cancel') await scenarioTrashControlsAndCancel();
  else if (scenario === 'trash_success_and_busy') await scenarioTrashSuccessAndBusy();
  else if (scenario === 'trash_next_candidate_refreshes_main_card') await scenarioTrashNextCandidateRefreshesMainCard();
  else if (scenario === 'trash_double_click_guard') await scenarioTrashDoubleClickGuard();
  else if (scenario === 'trash_errors_and_retry') await scenarioTrashErrorsAndRetry();
  else if (scenario === 'trash_already_and_refresh_fallback') await scenarioTrashAlreadyAndRefreshFallback();
  else if (scenario === 'trash_ambiguous_and_retry') await scenarioTrashAmbiguousAndRetry();
  else if (scenario === 'trash_xss') await scenarioTrashXss();
  else throw new Error('unknown trash scenario: ' + scenario);
}
"""


@unittest.skipUnless(NODE, "找不到 node，跳过首页回收站行为测试")
class DashboardTrashBehaviorTest(unittest.TestCase):
    """行为组：Node 加载真实 dashboard.js + 假 DOM/假 fetch/假定时器，不触网、不写盘。"""

    @classmethod
    def setUpClass(cls):
        src = _build_trash_harness()
        cls._tmp = tempfile.TemporaryDirectory(prefix="dsh-trash-test-")
        cls.harness = Path(cls._tmp.name) / "dashboard_trash_harness.js"
        cls.harness.write_text(src, encoding="utf-8")
        chk = subprocess.run([NODE, "--check", str(cls.harness)], capture_output=True, text=True)
        if chk.returncode != 0:
            raise AssertionError("回收站行为桩脚本语法错误：\n" + (chk.stderr or chk.stdout))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _run(self, scenario):
        proc = subprocess.run(
            [NODE, str(self.harness), str(DASHBOARD_JS), str(INDEX), scenario],
            capture_output=True, text=True, timeout=45,
        )
        output = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, "场景 %s 失败：\n%s" % (scenario, output))
        self.assertIn("PASS " + scenario, proc.stdout, "场景没有正常结束：\n" + output)

    def test_controls_outside_link_cancel_inert_and_focus_restored(self):
        self._run("trash_controls_and_cancel")

    def test_success_busy_guard_refresh_toast_and_focus(self):
        self._run("trash_success_and_busy")

    def test_success_refreshes_main_card_counts_and_focus_for_current_next(self):
        self._run("trash_next_candidate_refreshes_main_card")

    def test_double_click_after_success_is_swallowed_once_without_blocking_keyboard(self):
        self._run("trash_double_click_guard")

    def test_server_errors_keep_dialog_retry_and_finally_succeed(self):
        self._run("trash_errors_and_retry")

    def test_already_trashed_and_refresh_fallback_are_consistent(self):
        self._run("trash_already_and_refresh_fallback")

    def test_network_and_unreadable_json_stay_ambiguous_until_retry(self):
        self._run("trash_ambiguous_and_retry")

    def test_malicious_job_fields_stay_text_everywhere(self):
        self._run("trash_xss")


if __name__ == "__main__":
    unittest.main(verbosity=2)
