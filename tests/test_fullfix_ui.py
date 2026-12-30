"""全改 3/4：AI 意图并发、内联失败提示、弹层键盘层序、对比度、上传外发 opt-in 回归。

只做静态契约和无网络断言；真实交互另见隔离 Chrome e2e（如已运行）。
"""
import pathlib
import re
import unittest


ROOT = pathlib.Path(__file__).resolve().parent.parent
ORACLE_JS = (ROOT / "ui" / "oracle.js").read_text(encoding="utf-8")
ORACLE_CSS = (ROOT / "ui" / "oracle.css").read_text(encoding="utf-8")
UX_JS = (ROOT / "ui" / "ux.js").read_text(encoding="utf-8")
RESUMES_HTML = (ROOT / "ui" / "resumes.html").read_text(encoding="utf-8")
RESUME_JS = (ROOT / "ui" / "resume.js").read_text(encoding="utf-8")
STYLE_CSS = (ROOT / "ui" / "style.css").read_text(encoding="utf-8")
INSIGHTS_CSS = (ROOT / "ui" / "insights.css").read_text(encoding="utf-8")


def _srgb_luminance(hex_color):
    h = hex_color.lstrip("#")
    channels = []
    for i in (0, 2, 4):
        v = int(h[i:i + 2], 16) / 255.0
        channels.append(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast(fg, bg):
    a, b = _srgb_luminance(fg), _srgb_luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def _block(src, start, end):
    i = src.index(start)
    j = src.index(end, i)
    return src[i:j]


class AIIntentAndErrorTests(unittest.TestCase):
    def test_ai_ops_are_keyed_by_reading_and_track_desired_version(self):
        self.assertIn("aiOps: {}", ORACLE_JS)
        for fn in ("function aiRec(reading)", "function adoptAIReading(reading)",
                   "function aiPumpOff(id)", "function aiStartGen(id)",
                   "function aiErrorText(e)", "function renderAIError(aiNode, reading)",
                   "function setAIBusyOnNode(aiNode, reading)", "function syncAIBusyFor(id)"):
            self.assertIn(fn, ORACLE_JS, fn)
        # 每次渲染结果时以服务端返回为基线，仅有在途意图时保持本页 desired。
        self.assertIn("adoptAIReading(reading);", ORACLE_JS)
        self.assertIn("desired: !!((reading.ai || {}).enabled)", ORACLE_JS)
        self.assertIn("gen: null", ORACLE_JS)
        self.assertIn("offInFlight: false", ORACLE_JS)
        self.assertIn("offDirty: false", ORACLE_JS)
        # 开关本身不再 POST anything；关闭走串行 pump，开启只允许手动 generate 发送。
        toggle = _block(ORACLE_JS, "function onToggleAI(reading, on)", "function aiPumpOff(id)")
        self.assertIn("rec.desired = on;", toggle)
        self.assertIn("rec.version++;", toggle)
        self.assertIn("rec.genQueued = false;", toggle)
        self.assertNotIn("apiWrite(", toggle)
        self.assertIn("if (on) return;", toggle)
        self.assertIn("aiPumpOff(reading.id);", toggle)
        # 同一版本在途或已排队时不发第二条请求。
        gen = _block(ORACLE_JS, "function onGenerateAI(reading, genBtn)", "function aiStartGen(id)")
        self.assertIn("if (rec.gen && rec.gen.version === rec.version)", gen)
        self.assertIn("if (rec.genQueued)", gen)
        self.assertIn("aiStartGen(reading.id);", gen)

    def test_stale_success_cannot_flip_switch_or_show_late_text(self):
        gen = _block(ORACLE_JS, "function aiStartGen(id)", "function refreshAISection(reading)")
        self.assertIn("if (cur && rec.desired && rec.version === gen.version)", gen)
        stale = _block(gen, "} else if (cur) {", "if (!rec.desired) {")
        self.assertIn("旧响应作废", stale)
        self.assertNotRegex(stale, r"(?<![A-Za-z])r\.ai\b", "过期成功响应不得把迟到文字合并回当前页")
        self.assertIn("{ enabled: rec.desired }", stale)
        # 关闭后迟到成功：先记 offDirty，再走关闭请求，不能提前恢复按钮。
        self.assertIn("rec.offDirty = true;", gen)
        self.assertIn("aiPumpOff(id);", gen)

    def test_no_concurrent_ai_writes_for_off_then_on_then_generate(self):
        pump = _block(ORACLE_JS, "function aiPumpOff(id)", "function onGenerateAI(reading, genBtn)")
        self.assertIn("rec.offInFlight = true;", pump)
        self.assertIn("if (rec.genQueued && rec.desired && !rec.offInFlight && !rec.gen) aiStartGen(id);", pump)
        start = _block(ORACLE_JS, "function aiStartGen(id)", "}).then(function (body) {")
        self.assertIn("if (rec.offInFlight) { syncAIBusyFor(id); return; }", start)
        self.assertLess(start.index("if (rec.offInFlight)"), start.index("apiWrite('POST'"),
                        "关闭在途时必须先排队 AI 生成，不能并发 POST")
        self.assertEqual(
            len(re.findall(r"apiWrite\('POST', '/readings/' \+ id \+ '/ai', \{ enabled: true \}\)", ORACLE_JS)),
            1, "enabled:true 只能有一个发送点：手动生成")

    def test_ai_errors_are_inline_role_alert_with_timeout_and_offline_copy(self):
        self.assertIn("'AI 生成等待超时，暂未展示白话文本。盘面与本地提醒已保存，可先回看记录，稍后再试。'", ORACLE_JS)
        self.assertIn("'当前设备处于离线状态，AI 暂未生成。盘面与本地提醒已保存，可联网后重试，或先回看记录。'", ORACLE_JS)
        self.assertIn("AI 生成失败：", ORACLE_JS)
        self.assertIn("盘面与本地提醒已保存", ORACLE_JS)
        self.assertIn("name === 'AbortError'", ORACLE_JS)
        self.assertIn("navigator.onLine === false", ORACLE_JS)
        self.assertIn("el('p', 'ox-ai-error', rec.error)", ORACLE_JS)
        self.assertIn("err.setAttribute('role', 'alert')", ORACLE_JS)
        self.assertIn("aiNode.insertBefore(err, body.nextSibling)", ORACLE_JS)
        self.assertNotIn("flashError('AI 生成失败：", ORACLE_JS)
        # 错误条紧贴生成按钮之前、可折行；不能靠 scrollIntoView 暴力卷顶。
        self.assertIn(".ox-ai-error {", ORACLE_CSS)
        self.assertIn("overflow-wrap: anywhere", ORACLE_CSS)
        self.assertIn("role", ORACLE_JS)
        err_fn = _block(ORACLE_JS, "function renderAIError(aiNode, reading)",
                        "function setAIBusyOnNode(aiNode, reading)")
        self.assertNotIn("scrollIntoView", err_fn)
        self.assertNotIn("scrollTop", err_fn)


class AIOffRetainsOldTextTests(unittest.TestCase):
    def test_turn_off_keeps_last_summary_and_marks_it_as_old(self):
        body = _block(ORACLE_JS, "function appendAIBody(body, reading)", "function appendAISummary(")
        # 关闭后旧白话仍显示；只有真正无 summary 时才退回「未开启」空态。
        self.assertIn("var hasSummary = ai.status === 'ok' && ai.text && ai.text.summary;", body)
        self.assertIn("if (hasSummary) {", body)
        self.assertIn("AI 已关闭 · 以下保留上次生成的白话，不再调用 AI", body)
        hint_pos = body.index("AI 已关闭 · 以下保留上次生成的白话")
        summary_pos = body.index("appendAISummary(body, ai.text.summary);")
        self.assertLess(hint_pos, summary_pos)
        off_branch = body[body.rindex("} else {"):]
        self.assertIn("未开启 · 开启后需手动点「生成白话解读」才会调用 AI", off_branch)


class ModalLayerAndPaletteTests(unittest.TestCase):
    def test_drawer_and_palette_only_top_layer_takes_keys(self):
        self.assertIn("function paletteIsOpen()", ORACLE_JS)
        self.assertIn("document.querySelector('.ux-palette-backdrop:not([hidden])')", ORACLE_JS)
        doc = _block(ORACLE_JS, "function onDocumentKeydown(e)", "function refreshCurrent()")
        self.assertIn("if (e.defaultPrevented) return;", doc)
        self.assertIn("if (paletteIsOpen()) return;", doc)
        drawer = _block(ORACLE_JS, "drawer.addEventListener('keydown', function (e) {",
                        "if (e.key === 'Escape')")
        self.assertIn("if (paletteIsOpen()) return;", drawer)
        # ux 的文档级 Ctrl+K 先注册：抽屉开启且命令面板未开时，阻止默认并对 oracle 可感知。
        self.assertIn("if (oxOpen && !paletteOpen) {", UX_JS)
        self.assertIn("e.preventDefault();\n          return;", UX_JS)
        # 命令面板在抽屉之上。
        self.assertIn("body.ox-open .ux-palette-backdrop { z-index: 150; }", ORACLE_CSS)

    def test_palette_combobox_aria_semantics(self):
        for marker in (
            'role="combobox"',
            'aria-autocomplete="list"',
            'aria-expanded="false"',
            'aria-controls="ux-palette-list"',
            'aria-haspopup="listbox"',
            'id="ux-palette-list"',
            'role="listbox"',
            'aria-label="可前往的页面"',
        ):
            self.assertIn(marker, UX_JS)
        self.assertIn('id="ux-palette-opt-\' + i + \'"', UX_JS)
        self.assertIn("pInput.setAttribute('aria-expanded', 'true');", UX_JS)
        self.assertIn("pInput.setAttribute('aria-expanded', 'false');", UX_JS)
        self.assertIn("pInput.setAttribute('aria-activedescendant', active.id);", UX_JS)
        self.assertIn("pInput.removeAttribute('aria-activedescendant');", UX_JS)
        self.assertIn('aria-selected="', UX_JS)


class ContrastTests(unittest.TestCase):
    def test_auxiliary_text_colors_meet_4_5_on_real_backgrounds(self):
        m1 = re.search(r"\.field label \.opt\s*\{[^}]*color:\s*(#[0-9a-fA-F]{6})", STYLE_CSS)
        m2 = re.search(r"\.funnel-metric-hint\s*\{[^}]*color:\s*(#[0-9a-fA-F]{6})", INSIGHTS_CSS)
        self.assertIsNotNone(m1, "style.css .field label .opt")
        self.assertIsNotNone(m2, "insights.css .funnel-metric-hint")
        self.assertEqual(m1.group(1).lower(), "#666156")
        self.assertEqual(m2.group(1).lower(), "#666156")
        self.assertGreaterEqual(_contrast("#666156", "#fffdf9"), 4.5, "表单辅助文字 on 纸白")
        self.assertGreaterEqual(_contrast("#666156", "#f5f2ea"), 4.5, "漏斗辅助文字 on 纸色")
        # 记录实测：6.06:1 / 5.51:1（修复前 2.55 / 2.67）。
        self.assertAlmostEqual(_contrast("#666156", "#fffdf9"), 6.06, places=2)
        self.assertAlmostEqual(_contrast("#666156", "#f5f2ea"), 5.51, places=2)


class ResetCoinsSeqTests(unittest.TestCase):
    def test_reset_increments_seq_before_clearing(self):
        fn = _block(ORACLE_JS, "function onResetCoins()", "function onGenerateLiuyiao(")
        self.assertIn("state.seq++;", fn)
        self.assertLess(fn.index("state.seq++;"), fn.index("state.coinBuffer = [];"))
        self.assertLess(fn.index("state.seq++;"), fn.index("state.currentReading = null;"))
        self.assertIn("state.liuyaoAsking = false;", fn)
        for stale in ("if (seq !== state.seq) return;",):
            self.assertGreaterEqual(ORACLE_JS.count(stale), 3, "迟到 / 失败响应都须按 seq 作废")
        # 收到迟到硬币后不能重新锁住所问：锁只来自当前 asking / buffer 状态。
        on_coins = _block(ORACLE_JS, "function onCoins(count)", "function onManual(selects)")
        self.assertIn("if (seq !== state.seq) return;", on_coins)
        self.assertEqual(on_coins.count("if (seq !== state.seq) return;"), 2,
                         "成功与失败回调都先按 seq 作废")
        first_check = on_coins.index("if (seq !== state.seq) return;")
        self.assertLess(first_check, on_coins.index("var throws = body && body.throws;"),
                        "迟到硬币必须在回填 / 重锁之前被 seq 拦截")


class ResumeUploadOptInTests(unittest.TestCase):
    def test_checkbox_is_unchecked_by_default_and_explains_outbound(self):
        tag = re.search(r'<input id="import-ai-opt"[^>]*>', RESUMES_HTML)
        self.assertIsNotNone(tag, "import-ai-opt checkbox")
        self.assertIn('type="checkbox"', tag.group(0))
        self.assertNotIn("checked", tag.group(0))
        label = _block(RESUMES_HTML, 'class="rs-import-ai-opt"', "</label>")
        self.assertIn("上传后同时用 AI 拆分原文", label)
        self.assertIn("默认不勾", label)
        self.assertIn("提取文本会发送给已配置的 AI", label)
        self.assertIn("默认不发送给 AI", RESUMES_HTML)
        self.assertIn("只有你勾选", RESUMES_HTML)
        self.assertIn("本次提取文本（含文件名）才会发送给", RESUMES_HTML)
        self.assertNotIn("上传后如果已配置 AI，会自动把原文拆成在线简历", RESUMES_HTML)
        self.assertNotIn("<b>只有你点按钮时，原文才会发给已配置的 AI 接口</b>", RESUMES_HTML)

    def test_only_explicit_checked_upload_calls_parse(self):
        imp = _block(RESUME_JS, "async function onImport(ev)", "function bind()")
        self.assertIn("var wantAi = !!(aiOpt && aiOpt.checked && state.aiConfigured);", imp)
        self.assertIn("var willAi = wantAi && state.aiConfigured;", imp)
        self.assertIn("if (willAi) {", imp)
        self.assertNotIn("if (state.aiConfigured) {", imp)
        self.assertIn("if (aiOpt) aiOpt.checked = false;", imp)
        self.assertIn("未发送给 AI：原文只保存在本机", imp)
        # 解析仍可之后手动触发（保留「AI 重新拆分原文」路径）。
        self.assertEqual(RESUME_JS.count("parseCurrent(true)"), 1)
        self.assertIn('id="reparse-btn"', RESUMES_HTML)
        self.assertIn("parseCurrent(false)", RESUME_JS)
        # 未配置 AI 时 checkbox 不可点且自动取消勾选。
        update = _block(RESUME_JS, "function updateAiCopy()", "function setBusy(busy)")
        self.assertIn("aiOpt.disabled = state.busy || !state.aiConfigured;", update)
        self.assertIn("if (!state.aiConfigured) aiOpt.checked = false;", update)
        self.assertIn("默认不外发：不勾选", update)
        busy = _block(RESUME_JS, "function setBusy(busy)", "function fieldHtml(")
        self.assertIn("aiOpt.disabled = state.busy || !state.aiConfigured;", busy)
        self.assertIn(".rs-import-ai-opt", STYLE_CSS)


if __name__ == "__main__":
    unittest.main()
