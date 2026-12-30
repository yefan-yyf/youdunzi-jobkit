import pathlib
import re
import unittest


ROOT = pathlib.Path(__file__).resolve().parent.parent
FOCUS_HTML = (ROOT / "ui" / "focus.html").read_text(encoding="utf-8")
FOCUS_JS = (ROOT / "ui" / "focus-app.js").read_text(encoding="utf-8")
FOCUS_CSS = (ROOT / "ui" / "focus.css").read_text(encoding="utf-8")
ORACLE_JS = (ROOT / "ui" / "oracle.js").read_text(encoding="utf-8")
ORACLE_CSS = (ROOT / "ui" / "oracle.css").read_text(encoding="utf-8")


class OracleUiStaticTests(unittest.TestCase):
    def test_regenerate_confirms_before_clearing_followups(self):
        self.assertIn("重新生成白话初读会清空已有的", ORACLE_JS)
        self.assertIn("条追问记录，确定继续吗？", ORACLE_JS)
        self.assertIn("if (followups.length && !window.confirm(", ORACLE_JS)
        # Confirm guard runs before the request queue is armed.
        self.assertLess(ORACLE_JS.index("if (followups.length && !window.confirm("),
                        ORACLE_JS.index("rec.genQueued = true;", ORACLE_JS.index("function onGenerateAI(")))

    def test_focus_only_loads_oracle_and_in_the_right_order(self):
        self.assertIn('href="/static/oracle.css"', FOCUS_HTML)
        self.assertIn('src="/static/oracle.js"', FOCUS_HTML)
        self.assertLess(FOCUS_HTML.index("oracle.js"), FOCUS_HTML.index("focus-app.js"))
        self.assertLess(FOCUS_HTML.index("ux.js"), FOCUS_HTML.index("oracle.js"))
        for page in ("job.html", "index.html", "search.html", "resumes.html", "tracker.html"):
            source = (ROOT / "ui" / page).read_text(encoding="utf-8")
            self.assertNotIn("oracle.js", source, page)
            self.assertNotIn("oracle.css", source, page)

    def test_mount_is_scoped_to_focus_detail_and_has_card_handle(self):
        self.assertRegex(FOCUS_JS, r"window\.Oracle\.mount\(job\)")
        self.assertIn("right.appendChild(state.root)", ORACLE_JS)
        self.assertIn("if (!job) return;", ORACLE_JS)
        self.assertIn("if (!right) return;", ORACLE_JS)
        self.assertIn("fd-decision-card", FOCUS_JS)
        self.assertIn("fd-evid-fold", FOCUS_JS)
        self.assertIn("fd-evid-fold", ORACLE_CSS)
        # A native <details> without open: evidence is available but starts folded.
        self.assertRegex(FOCUS_JS, r"<details class=\"fd-evid-fold\">")

    def test_four_modules_and_no_static_fortune_table(self):
        for label in ("六爻", "八字", "紫微", "奇门"):
            self.assertIn(label, ORACLE_JS)
        for forbidden in ("火水未济", "雷火丰", "山天大畜", "乾为天"):
            self.assertNotIn(forbidden, ORACLE_JS)
        self.assertNotIn("Math.random", ORACLE_JS)
        self.assertIn("fetch(", ORACLE_JS)

    def test_ai_is_opt_in_and_toggle_does_not_call_model(self):
        self.assertIn("AI 白话（默认关）", ORACLE_JS)
        self.assertIn("未开启 · 开启后需手动点「生成白话解读」才会调用 AI", ORACLE_JS)
        self.assertIn("开关只改本页", ORACLE_JS)
        self.assertIn("if (on) return;", ORACLE_JS)
        self.assertNotIn("enabled: on", ORACLE_JS)
        # Only the explicit generate action posts enabled:true.
        self.assertEqual(len(re.findall(r"apiWrite\('POST', '/readings/' \+ id \+ '/ai', \{ enabled: true \}\)", ORACLE_JS)), 1)
        self.assertEqual(len(re.findall(r"onGenerateAI\(", ORACLE_JS)), 2)
        self.assertIn("genBtn.dataset.busy = '1'", ORACLE_JS)
        self.assertIn("genBtn.setAttribute('aria-busy', 'true')", ORACLE_JS)
        self.assertNotIn("genBtn.disabled = true", ORACLE_JS)
        self.assertIn("生成中…", ORACLE_JS)

    def test_history_and_module_panels_cannot_overlap(self):
        self.assertIn("p.hidden = state.view !== 'module' ||", ORACLE_JS)
        self.assertIn("if (body) body.scrollTop = 0;", ORACLE_JS)
        self.assertIn("scrollIntoView", ORACLE_JS)

    def test_form_labels_are_associated_with_controls(self):
        for marker in ("tlab.htmlFor = 'ox-liuyao-time'", "pickLab.htmlFor = 'ox-profile-pick-'", "qlab.htmlFor = 'ox-qimen-time'"):
            self.assertIn(marker, ORACLE_JS)
        self.assertIn("lab.htmlFor = fieldId", ORACLE_JS)
        self.assertRegex(ORACLE_JS, r"input\.id = fieldId")
        self.assertRegex(ORACLE_JS, r"sel\.id = fieldId")
        self.assertIn("tinput.id = 'ox-liuyao-time'", ORACLE_JS)
        self.assertIn("tinput.id = 'ox-qimen-time'", ORACLE_JS)

    def test_modal_accessibility_and_mobile_behaviour(self):
        self.assertIn("e.key === 'Tab'", ORACLE_JS)
        self.assertIn("e.key === 'Escape'", ORACLE_JS)
        self.assertIn("removeOracle", ORACLE_JS)
        self.assertIn("ox-open", ORACLE_JS)
        self.assertIn("@media (max-width: 700px)", ORACLE_CSS)
        self.assertIn("@media (max-width: 420px)", ORACLE_CSS)
        self.assertIn("prefers-reduced-motion", ORACLE_CSS)
        self.assertIn("max-height: calc(100vh - 60px)", ORACLE_CSS)

    def test_share_canvas_draws_full_board_question_and_interpretation(self):
        # PNG 是完整长图：问题 / 盘面（四模块） / 本地解读 / AI 白话（有成功文本时） / 免责声明。
        self.assertIn("drawShareCanvas(reading, share).then(function (dataUrl)", ORACLE_JS)
        self.assertNotIn("drawShareCanvas(share).then", ORACLE_JS)
        self.assertIn("function paintShareCanvas(ctx, W, P, reading, share, imgs)", ORACLE_JS)
        for fn in ("shareChartLiuyao", "shareChartBazi", "shareChartZiwei", "shareChartQimen", "shareDrawLocal", "shareDrawAI"):
            self.assertIn("function %s(" % fn, ORACLE_JS)
        self.assertIn("var qText = String(reading.question || '').trim();", ORACLE_JS)
        self.assertIn("shareLines(ctx, qText, qColW, 30, '700', SHARE_SERIF)", ORACLE_JS)
        self.assertIn("reading.ai.status === 'ok' && reading.ai.text && reading.ai.text.summary", ORACLE_JS)
        self.assertIn("var lines = (primary.lines || []).slice().sort(function (a, b) {", ORACLE_JS)
        self.assertIn("var changed = chart.changed || null;", ORACLE_JS)
        self.assertIn("shareDrawCoin(ctx, imgs, c, coinsStart + j * 34, top + 12, 30)", ORACLE_JS)
        self.assertIn("var cells = order.map(function (n) { return byNum[n] || null; });", ORACLE_JS)
        self.assertIn("var order = [4, 9, 2, 3, 5, 7, 8, 1, 6];", ORACLE_JS)
        self.assertIn("canvas.height = Math.ceil(endY);", ORACLE_JS)
        self.assertIn("temp.height = 16000;", ORACLE_JS)
        self.assertIn("shareDrawDisclaimer(ctx, W, P, y, inner)", ORACLE_JS)
        self.assertIn("DISCLAIMER, inner - 36, 17, '400', SHARE_SANS", ORACLE_JS)
        self.assertIn("包含岗位信息（默认关）", ORACLE_JS)
        # 用户明确要求去掉斜向「内部娱乐参考」水印；保留固定免责声明，且新画布不旋转画水印。
        draw_start = ORACLE_JS.index("function shareSetFont(")
        draw_end = ORACLE_JS.index("function triggerDownload(", draw_start)
        self.assertNotIn("WATERMARK", ORACLE_JS[draw_start:draw_end])
        self.assertNotIn("ctx.rotate", ORACLE_JS[draw_start:draw_end])
        self.assertIn("WATERMARK", ORACLE_JS)

    def test_liuyao_result_uses_one_hexagram_diagram_and_share_canvas_redraws_it(self):
        # 六爻结果只保留一张「卦象」图（替代旧的两张摘要卡），原有逐爻铜钱表仍保留。
        self.assertIn("renderLiuyaoGua(primary, changed)", ORACLE_JS)
        self.assertNotIn("ox-hex", ORACLE_JS)
        self.assertNotIn("hexBlock", ORACLE_JS)
        self.assertNotIn(".ox-hex", ORACLE_CSS)
        self.assertIn("var gua = renderLiuyaoGua(primary, changed);\n    if (gua) n.appendChild(gua);", ORACLE_JS)
        self.assertIn("var lines = (primary.lines || []).slice().sort(function (a, b) {", ORACLE_JS)

        # 长图导出复用同一套卦象字段：本卦→变卦、六神/六亲/纳甲/世应/空亡/伏神、动爻。
        self.assertIn("function shareDrawLiuyaoGua(ctx, x, y, inner, primary, changed)", ORACLE_JS)
        self.assertIn("function shareGuaByPosition(hex)", ORACLE_JS)
        self.assertIn("function shareGuaStrokeCanvas(ctx, line, moving, x, top, width, height)", ORACLE_JS)
        self.assertIn("y = shareDrawLiuyaoGua(ctx, x, y, inner, primary, changed);", ORACLE_JS)
        self.assertNotIn("var cards = [{ label: '本卦', h: primary }];", ORACLE_JS)
        canvas_start = ORACLE_JS.index("function shareDrawLiuyaoGua(")
        canvas_end = ORACLE_JS.index("function shareChartLiuyao(", canvas_start)
        canvas = ORACLE_JS[canvas_start:canvas_end]
        for phrase in ("六神 · 六亲 · 纳甲 · 世应 · 动爻", "shareGuaWhoParts(primary)", "shareGuaWhoParts(changed)",
                       "shareGuaStrokeCanvas(ctx, line, !!line.moving", "hidden.liuqin", "line.shiYing",
                       "cLine.void", "line.void", "'动→'"):
            self.assertIn(phrase, canvas)
        # 导出仍保留原有逐爻铜钱表，不清空已有盘面信息，不触发重排。
        chart_start = ORACLE_JS.index("function shareChartLiuyao(")
        chart_end = ORACLE_JS.index("function shareChartBazi(", chart_start)
        chart = ORACLE_JS[chart_start:chart_end]
        self.assertLess(chart.index("shareDrawLiuyaoGua("), chart.index("var lines = (primary.lines || []).slice().sort"))
        self.assertIn("shareDrawCoin(ctx, imgs, c, coinsStart + j * 34, top + 12, 30)", chart)

    def test_share_uses_latest_reading_and_can_exclude_ai(self):
        # 先点 AI 生成再点分享时，必须从当前结果读取；可关闭 AI 选项且无 AI 时不显示。
        for marker in (
            "function shareAiAvailable(reading)",
            "function latestShareReading(reading)",
            "function shareReadingWithoutAI(reading)",
            "function refreshShareAiOption(reading)",
            "var aiHas = shareAiAvailable(reading);",
            "'包含 AI 解读（默认开）'",
            "aiLab.hidden = !aiHas;",
            "aiCb.disabled = !aiHas;",
            "onShare(reading, cb.checked, aiCb.checked)",
        ):
            self.assertIn(marker, ORACLE_JS)
        share_render = ORACLE_JS[ORACLE_JS.index("function renderShare(reading)"):ORACLE_JS.index("function shareTextContent(")]
        self.assertIn("已生成 AI 白话时可按下方勾选是否加入", share_render)
        share_on = ORACLE_JS[ORACLE_JS.index("function onShare(reading, includeJob, includeAI)"):ORACLE_JS.index("function onShareText(")]
        self.assertIn("reading = latestShareReading(reading);", share_on)
        self.assertIn("if (!(includeAI && shareAiAvailable(reading))) reading = shareReadingWithoutAI(reading);", share_on)
        no_ai = ORACLE_JS[ORACLE_JS.index("function shareReadingWithoutAI(reading)"):ORACLE_JS.index("function refreshShareAiOption(reading)")]
        self.assertIn("status: 'share_excluded_by_user'", no_ai)
        self.assertIn("text: null", no_ai)
        # 拉取 AI 成功后的原地刷新末尾接上分享选项刷新；已有用户选择不被重置。
        ai_refresh = ORACLE_JS[ORACLE_JS.index("function refreshAISection(reading)"):ORACLE_JS.index("function aiHasInitialSummary(reading)")]
        self.assertIn("refreshShareAiOption(reading);", ai_refresh)
        self.assertIn("else if (wasHidden) input.checked = true;", ORACLE_JS)

    def test_ui_copy_does_not_claim_entertainment_results_are_decisions(self):
        for phrase in ("只读参考", "不自动调用 AI", "传统文化", "不构成职业决策"):
            self.assertIn(phrase, ORACLE_JS)
        for stale in ("静态预览", "合成演示", "非真实排盘"):
            self.assertNotIn(stale, ORACLE_JS)
            self.assertNotIn(stale, FOCUS_HTML)

    def test_ai_toggle_only_replaces_ai_section_and_keeps_focus_in_dialog(self):
        self.assertIn("function refreshAISection(reading)", ORACLE_JS)
        self.assertIn("if (input) input.checked = !!ai.enabled;", ORACLE_JS)
        self.assertIn("appendAIBody(body, reading);", ORACLE_JS)
        self.assertNotIn("old.parentNode.replaceChild(next, old)", ORACLE_JS)
        self.assertNotIn("reRenderCurrentResult", ORACLE_JS)
        self.assertIn("document.addEventListener('keydown', onDocumentKeydown)", ORACLE_JS)
        self.assertIn("state.drawer.contains(document.activeElement)", ORACLE_JS)

    def test_history_review_reveals_result_header_before_old_history_position(self):
        self.assertIn("function revealResult(panel)", ORACLE_JS)
        self.assertIn("renderReadingResult(panel, r);\n        revealResult(panel);", ORACLE_JS)
        self.assertIn("head.tabIndex = -1", ORACLE_JS)
        self.assertIn("state.drawer.scrollIntoView({ block: 'start' })", ORACLE_JS)
        self.assertIn("body.scrollTop = 0", ORACLE_JS)

    def test_drawer_tabs_have_valid_ids_and_roving_keyboard_selection(self):
        self.assertIn("t.id = 'ox-tab-' + m", ORACLE_JS)
        self.assertIn("p.setAttribute('aria-labelledby', 'ox-tab-' + m)", ORACLE_JS)
        self.assertIn("tabs.setAttribute('role', 'group')", ORACLE_JS)
        self.assertIn("t.setAttribute('aria-pressed', m === state.currentModule ? 'true' : 'false')", ORACLE_JS)
        self.assertIn("tabs.addEventListener('keydown', function (e) { onTabbarKey(e, tabs); })", ORACLE_JS)
        self.assertIn("tabbar.querySelectorAll('.ox-tab, .ox-mini-tab')", ORACLE_JS)
        self.assertIn("t.tabIndex = on ? 0 : -1", ORACLE_JS)

    def test_drawer_is_clipped_not_an_extra_focus_scroll_container(self):
        self.assertIn("/* 只让 .ox-body 滚动", ORACLE_CSS)
        self.assertIn(".ox-drawer { overflow: clip; }", ORACLE_CSS)

    def test_question_is_required_for_all_four_modules_with_accessible_fields(self):
        self.assertIn("function makeAskFields(module) {", ORACLE_JS)
        self.assertIn("n.appendChild(makeAskFields('liuyao'));", ORACLE_JS)
        self.assertIn("n.appendChild(makeAskFields('qimen'));", ORACLE_JS)
        self.assertIn("所问事项（必填，最多 200 字）", ORACLE_JS)
        self.assertIn("ta.maxLength = 200", ORACLE_JS)
        self.assertIn("ta.setAttribute('aria-required', 'true')", ORACLE_JS)
        self.assertIn("qlab.htmlFor = 'ox-' + module + '-question'", ORACLE_JS)
        self.assertIn("qf.appendChild(qerr)", ORACLE_JS)
        self.assertIn("请先填写想占问的事情（最多 200 字）", ORACLE_JS)
        self.assertIn("if (!requireQuestion('liuyao')) return;", ORACLE_JS)
        self.assertIn("if (!requireQuestion('qimen')) return;", ORACLE_JS)
        # Bazi / ziwei forms also include the question field; doCreateReading
        # persists the question and job context for all four modules.
        bazi_start = ORACLE_JS.index("function renderProfileModule(")
        bazi_end = ORACLE_JS.index("function renderQimen(", bazi_start)
        profile_block = ORACLE_JS[bazi_start:bazi_end]
        self.assertIn("n.appendChild(makeAskFields(module));", profile_block)
        create_start = ORACLE_JS.index("function doCreateReading(")
        create_end = ORACLE_JS.index("function renderProfileModule(", create_start)
        create_block = ORACLE_JS[create_start:create_end]
        self.assertNotIn("if (module === 'liuyao' || module === 'qimen') {", create_block)
        self.assertIn("payload.question = question;", create_block)
        self.assertIn("var chosen = resolveAskJob();", create_block)

    def test_question_locks_after_first_toss_until_reset(self):
        self.assertIn("state.liuyaoAsking = true;", ORACLE_JS)
        self.assertIn("updateAskLock('liuyao')", ORACLE_JS)
        self.assertIn("var lock = module === 'liuyao' && (state.liuyaoAsking || state.coinBuffer.length > 0);", ORACLE_JS)
        self.assertIn("n.disabled = lock", ORACLE_JS)
        self.assertIn("本次起卦已锁定所问事项与岗位；要修改请先点「重新起卦」。", ORACLE_JS)
        self.assertIn("state.liuyaoAsking = false;", ORACLE_JS)
        # Reset asks for confirmation before unlocking a partially cast reading.
        self.assertIn("重新起卦会清掉当前摇卦记录，确定吗？", ORACLE_JS)
        self.assertIn("state.coinBuffer = [];\n    state.currentReading = null;\n    state.liuyaoAsking = false;", ORACLE_JS)

    def test_question_job_select_defaults_to_current_and_supports_unassigned(self):
        self.assertIn("state.questionJobId = (job && job.id) ? String(job.id) : '';", ORACLE_JS)
        self.assertIn("sel.appendChild(opt('', '不指定岗位'));", ORACLE_JS)
        self.assertIn("if (state.job && String(state.job.id) === id)", ORACLE_JS)
        self.assertIn("var payload = { module: module, input: input };", ORACLE_JS)
        self.assertIn("payload.question = question;", ORACLE_JS)
        self.assertIn("if (chosen) {", ORACLE_JS)
        self.assertNotIn("localStorage", ORACLE_JS)
        self.assertNotIn("sessionStorage", ORACLE_JS)

    def test_results_and_history_show_question_and_selected_job_safely(self):
        self.assertIn("var askContext = renderAskContext(reading);", ORACLE_JS)
        self.assertIn("if (askContext) wrap.appendChild(askContext);", ORACLE_JS)
        self.assertIn("旧记录未填写所问事项。", ORACLE_JS)
        self.assertIn("只作本次解读的语境，不改变盘面，也不预测成败或录用结果。", ORACLE_JS)
        self.assertIn("if (r.job_label) info.appendChild(el('div', 'ox-hitem-ask', '岗位：' + r.job_label));", ORACLE_JS)
        self.assertIn("'所问：' + String(r.question)", ORACLE_JS)
        self.assertIn("box.appendChild(el('p', 'ox-ask-context-q', q));", ORACLE_JS)
        # History shows the full question instead of a hover-only truncation.
        self.assertNotIn("shortText(r.question, 46)", ORACLE_JS)
        # Share path remains its own whitelist content; never adds question.
        share_start = ORACLE_JS.index("function shareTextContent(")
        share_end = ORACLE_JS.index("function ", share_start + 10)
        self.assertNotIn("question", ORACLE_JS[share_start:share_end])
        self.assertNotIn("question", ORACLE_JS[ORACLE_JS.index("function renderShare("):share_start])

    def test_p2_accessibility_meta_and_watermark_regressions(self):
        self.assertIn("el('h2', 'ox-drawer-title', CARD_TITLE)", ORACLE_JS)
        self.assertIn("closeBtn.setAttribute('aria-label', '关闭玄学小参考')", ORACLE_JS)
        self.assertIn("(p.gender === 'male' ? '男' : '女') + ' · ' +", ORACLE_JS)
        self.assertIn("lineLabel.htmlFor = sel.id", ORACLE_JS)
        self.assertIn("body.setAttribute('aria-live', 'polite')", ORACLE_JS)
        self.assertIn("err.setAttribute('role', 'alert')", ORACLE_JS)
        self.assertIn("loading.setAttribute('role', 'status')", ORACLE_JS)
        # 分享入口说明图片含所问事项，提醒确认后再发送；岗位仍默认不带。
        self.assertIn("PNG 长图会带上所问事项、盘面与本地解读；已生成 AI 白话时可按下方勾选是否加入。所问可能包含个人信息，请确认后再发送；岗位默认不带，勾选后才显示。", ORACLE_JS)
        self.assertIn("分享图（含盘面与解读）", ORACLE_JS)
        self.assertIn(".ox-share-note {", ORACLE_CSS)

    def test_detailed_ai_summary_renders_section_titles_without_html_passthrough(self):
        self.assertIn("appendAISummary(body, ai.text.summary);", ORACLE_JS)
        self.assertIn("function appendAISummary(body, summary) {", ORACLE_JS)
        self.assertIn("text.split(/\\n{2,}/)", ORACLE_JS)
        self.assertIn("block.match(/^(【[^】]{1,24}】)\\s*([\\s\\S]*)$/)", ORACLE_JS)
        self.assertIn("p.appendChild(document.createTextNode(", ORACLE_JS)
        self.assertIn(".ox-ai-sections { display: flex;", ORACLE_CSS)
        self.assertIn("white-space: pre-line", ORACLE_CSS)
        self.assertIn(".ox-ai-para-title { display: block;", ORACLE_CSS)
        self.assertIn("font-size: 12.5px; line-height: 1.9;", ORACLE_CSS)

    def test_liuyao_rows_are_displayed_bottom_up_and_coin_buffer_grows_from_bottom(self):
        self.assertIn("var LIUYAO_LINE_NAMES = ['初爻', '二爻', '三爻', '四爻', '五爻', '上爻'];", ORACLE_JS)
        self.assertIn("return (n >= 1 && n <= 6 && Math.floor(n) === n) ? LIUYAO_LINE_NAMES[n - 1] : ('第' + position + '爻');", ORACLE_JS)
        board_start = ORACLE_JS.index("// 六爻：数据按初爻→上爻存储")
        board_end = ORACLE_JS.index("if (primary.hidden && primary.hidden.length)", board_start)
        board = ORACLE_JS[board_start:board_end]
        self.assertIn("卦象自下而上显示：初爻在最下，上爻在最上。", board)
        self.assertIn("return { line: line, position: Number(line.position) || (index + 1) };", board)
        self.assertIn(".sort(function (a, b) { return b.position - a.position; });", board)
        self.assertIn("row.setAttribute('data-position', String(position));", board)
        self.assertIn("liuyaoLineName(position) + (line.shiYing ? '·' + line.shiYing : '')", board)
        self.assertNotIn("(primary.lines || []).forEach", board)
        self.assertNotIn("'第' + line.position + '爻'", board)

        coin_start = ORACLE_JS.index("function renderCoinBuffer()")
        coin_end = ORACLE_JS.index("function onCoins(", coin_start)
        coin = ORACLE_JS[coin_start:coin_end]
        self.assertIn("for (var i = state.coinBuffer.length - 1; i >= 0; i -= 1)", coin)
        self.assertIn("liuyaoLineName(i + 1)", coin)
        self.assertIn("row.setAttribute('data-position', String(i + 1));", coin)
        self.assertIn(".ox-lines-note {", ORACLE_CSS)

    def test_liuyao_coin_art_faces_and_both_data_shapes(self):
        # 字＝正面（墩子通宝），背＝背面（双猫）；逐次摇卦的数字与历史盘面的中文都要认。
        for face in ("front", "back"):
            asset = ROOT / "ui" / ("liuyao-coin-%s.png" % face)
            self.assertTrue(asset.exists(), asset)
            self.assertGreater(asset.stat().st_size, 10000)
            self.assertEqual(asset.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertIn("function coinIsBack(c) { return c === 1 || c === '1' || c === true || c === '背'; }", ORACLE_JS)
        self.assertIn("isBack ? '/static/liuyao-coin-back.png' : '/static/liuyao-coin-front.png'", ORACLE_JS)
        self.assertIn("字＝墩子通宝面（阴），背＝双猫面（阳）", ORACLE_JS)
        self.assertIn("coins.appendChild(coinFaceNode(c));", ORACLE_JS)
        self.assertIn("line.coins.forEach(function (c) { cs.appendChild(coinFaceNode(c)); });", ORACLE_JS)
        self.assertIn("host.setAttribute('role', 'img');", ORACLE_JS)
        self.assertIn("img.alt = '';", ORACLE_JS)
        self.assertNotIn("c ? '背' : '字'", ORACLE_JS)
        # 仍是真实图片按钮前的可访问名称，且不再用纯色圆片替代金属浮雕。
        self.assertIn(".ox-coin-img { display: block; width: 100%; height: 100%; object-fit: contain;", ORACLE_CSS)
        self.assertIn(".ox-coin { display: inline-flex; align-items: center; justify-content: center; flex: none; width: 56px; height: 56px; padding: 0; border: 0; border-radius: 50%; background: transparent;", ORACLE_CSS)
        self.assertIn(".ox-coins-sm .ox-coin { width: 56px; height: 56px; }", ORACLE_CSS)
        self.assertIn(".ox-coins-sm .ox-coin { width: 50px; height: 50px; }", ORACLE_CSS)
        self.assertIn(".ox-coins-sm .ox-coin { width: 48px; height: 48px; }", ORACLE_CSS)
        self.assertIn(".ox-coin-key-img { display: block; flex: none; width: 46px; height: 46px;", ORACLE_CSS)
        self.assertIn(".ox-coins-sm { flex-basis: 100%; justify-content: flex-end; }", ORACLE_CSS)
        self.assertNotIn(".ox-coin-yang { border: 1px solid", ORACLE_CSS)

    def test_liuyao_line_labels_hide_numeric_suffixes_without_changing_values(self):
        # 界面只留爻性与动静；6/7/8/9 作为输入/API/旧读数的数字值保持不变。
        self.assertIn("sel.appendChild(opt('6', '老阴·动'));", ORACLE_JS)
        self.assertIn("sel.appendChild(opt('7', '少阳'));", ORACLE_JS)
        self.assertIn("sel.appendChild(opt('8', '少阴'));", ORACLE_JS)
        self.assertIn("sel.appendChild(opt('9', '老阳·动'));", ORACLE_JS)
        for old in ("opt('6', '老阴 6')", "opt('7', '少阳 7')", "opt('8', '少阴 8')", "opt('9', '老阳 9')"):
            self.assertNotIn(old, ORACLE_JS)
        self.assertIn("一背少阳 · 两背少阴 · 三背老阳·动 · 三字老阴·动。", ORACLE_JS)
        self.assertNotIn("一背少阳 7", ORACLE_JS)
        self.assertIn("row.appendChild(el('span', 'ox-coin-value', coinBufferNature(t)));", ORACLE_JS)
        self.assertNotIn("t.label + ' ' + t.value", ORACLE_JS)
        self.assertIn("replace(/(少阳|少阴|老阳|老阴)\\s*[6789]/g, '$1')", ORACLE_JS)
        self.assertIn("rt.appendChild(el('span', 'ox-tag', stripLineValueNumbers(x)));", ORACLE_JS)
        # 数字值仍原样保存 / 判断：输入选项的 value 与老阴/老阳动爻判断都没有被改掉。
        self.assertIn("if (val === 6) coins.push([0, 0, 0]);", ORACLE_JS)
        self.assertIn("else if (val === 9) coins.push([1, 1, 1]);", ORACLE_JS)
        self.assertIn("var val = +v;", ORACLE_JS)

    def test_liuyao_manual_entry_is_collapsed_by_default_and_yields_to_toss(self):
        # 手动排六爻默认收起，按钮放在摇卦按钮同一行右侧；投币开始时自动收起，避免挡住已摇结果。
        self.assertIn("var manualToggle = btn('ox-btn ox-btn-ghost ox-btn-sm ox-manual-toggle', '手动摇卦 ▾', function () { setManualOpen(manual.hidden); });", ORACLE_JS)
        self.assertIn("manualToggle.setAttribute('aria-expanded', 'false');", ORACLE_JS)
        self.assertIn("manualToggle.setAttribute('aria-controls', 'ox-manual-box');", ORACLE_JS)
        self.assertIn("manual.id = 'ox-manual-box';\n    manual.hidden = true;", ORACLE_JS)
        self.assertIn("manual.hidden = !open;", ORACLE_JS)
        self.assertIn("manualToggle.textContent = open ? '收起手动排六爻 ▴' : '手动摇卦 ▾';", ORACLE_JS)
        self.assertIn("var mt = state.drawer && state.drawer.querySelector('.ox-manual-toggle');", ORACLE_JS)
        self.assertIn("if (mt && mt.getAttribute('aria-expanded') === 'true') mt.click();", ORACLE_JS)
        self.assertIn(".ox-manual[hidden] { display: none; }", ORACLE_CSS)
        self.assertIn(".ox-manual-toggle { margin-left: auto; }", ORACLE_CSS)
        # 手动入口仍只是选择初→上的六个爻性；提交按钮保留。
        self.assertIn("manual.appendChild(btn('ox-btn ox-btn-ghost ox-btn-sm', '用手动六爻起卦', function () { onManual(lineSelects); }));", ORACLE_JS)

    def test_liuyao_coin_spin_shows_while_asking_then_stops_on_result(self):
        # 投币请求期间渲染三枚旋转铜钱占位；结果返回后整行替换为静止的实际铜钱。
        self.assertIn("list.setAttribute('aria-busy', state.liuyaoAsking ? 'true' : 'false');", ORACLE_JS)
        self.assertIn("var asking = el('div', 'ox-coin-row ox-coin-row-asking');", ORACLE_JS)
        self.assertIn("host.classList.add('is-spinning');", ORACLE_JS)
        self.assertIn("var askingText = el('span', 'ox-coin-value is-asking', '摇卦中…');", ORACLE_JS)
        self.assertIn("var remain = Math.max(0, 700 - (Date.now() - startedAt));", ORACLE_JS)
        self.assertIn("if (askingRow && askingRow.scrollIntoView) askingRow.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' });", ORACLE_JS)
        self.assertIn("if (state.liuyaoAsking) return;", ORACLE_JS)
        self.assertIn("state.liuyaoAsking = false;\n      renderCoinBuffer();\n      updateAskLock('liuyao');\n      flashError('摇卦失败：' + e.message);", ORACLE_JS)
        self.assertIn("state.liuyaoAsking = true;\n    renderCoinBuffer();", ORACLE_JS)
        self.assertIn("@keyframes ox-coin-spin { from { transform: rotateY(0deg); } to { transform: rotateY(360deg); } }", ORACLE_CSS)
        self.assertIn(".ox-coin.is-spinning .ox-coin-img { animation: ox-coin-spin .62s linear infinite; }", ORACLE_CSS)
        self.assertIn("@media (prefers-reduced-motion: reduce) { .ox-coin.is-spinning .ox-coin-img { animation: none; } }", ORACLE_CSS)

    def test_liuyao_toss_controls_stop_at_six_and_reset_clears(self):
        # 满六次：两枚投币按钮禁用，且显示“一卦已成”的持久提示；onCoins 另加守卫防止并发/脚本绕过。
        self.assertIn("btn('ox-btn ox-btn-primary ox-toss-once', '摇卦一次（逐次点摇）'", ORACLE_JS)
        self.assertIn("btn('ox-btn ox-btn-ghost ox-toss-six', '一键六次'", ORACLE_JS)
        self.assertIn("var fullNote = el('p', 'ox-coin-complete', '六爻已摇满，一卦已成。请点「生成排盘」查看卦象，或点「重新起卦」重新摇。');", ORACLE_JS)
        self.assertIn("fullNote.id = 'ox-coin-complete';", ORACLE_JS)
        self.assertIn("fullNote.hidden = true;", ORACLE_JS)
        self.assertIn("function syncCoinControls() {", ORACLE_JS)
        self.assertIn("var full = state.coinBuffer.length >= 6;", ORACLE_JS)
        self.assertIn("b.disabled = full;", ORACLE_JS)
        self.assertIn("if (full) b.setAttribute('aria-describedby', 'ox-coin-complete');", ORACLE_JS)
        self.assertIn("if (note) note.hidden = !full;", ORACLE_JS)
        self.assertIn("    if (state.liuyaoAsking) return;\n    if (state.coinBuffer.length >= 6) {\n      syncCoinControls();", ORACLE_JS)
        # 重新起卦沿用现有清空逻辑：补齐 6 个状态后清空缓冲、清掉当前读数和加载态再重绘表单。
        self.assertIn("state.coinBuffer = [];\n    state.currentReading = null;\n    state.liuyaoAsking = false;\n    renderCoinBuffer();\n    refreshCurrent();", ORACLE_JS)
        self.assertIn(".ox-toss-once:disabled, .ox-toss-six:disabled { opacity: .5; cursor: not-allowed; }", ORACLE_CSS)
        self.assertIn(".ox-coin-complete {", ORACLE_CSS)

    def test_ai_client_timeout_is_longer_than_server_ai_timeout(self):
        # 详读版模型可能生成 40–60 秒；服务端 jobkit_ai.TIMEOUT 为 180 秒。
        # 浏览器超时若比服务端短，会先 Abort，服务端随后保存成功但界面不显示。
        server = re.search(r"^TIMEOUT = (\d+)\s*$", (ROOT / "jobkit_ai.py").read_text(encoding="utf-8"), re.M)
        self.assertIsNotNone(server)
        client = re.search(r"var AI_TIMEOUT = (\d+);", ORACLE_JS)
        self.assertIsNotNone(client)
        self.assertGreater(int(client.group(1)), int(server.group(1)) * 1000)

    def test_ai_followup_is_inside_ai_panel_with_accessible_form_and_share_is_separate(self):
        self.assertIn("function renderFollowupSection(reading) {", ORACLE_JS)
        self.assertIn("n.appendChild(renderFollowupSection(reading));", ORACLE_JS)
        self.assertIn("n.appendChild(renderFollowupSection(reading));", ORACLE_JS)
        self.assertIn("function onSendFollowup(reading, ta) {", ORACLE_JS)
        self.assertIn("apiWrite('POST', '/readings/' + reading.id + '/ai/followup', { question: q })", ORACLE_JS)
        self.assertIn("if (!rec || !rec.desired || rec.followupBusy) return;", ORACLE_JS)
        self.assertIn("section.setAttribute('aria-label', '继续追问');", ORACLE_JS)
        self.assertIn("thread.setAttribute('role', 'log');", ORACLE_JS)
        self.assertIn("ta.maxLength = 200;", ORACLE_JS)
        self.assertIn("ta.setAttribute('aria-describedby', 'ox-ai-followup-note-' + reading.id);", ORACLE_JS)
        self.assertIn("追问可能包含个人信息，请确认后再发。", ORACLE_JS)
        self.assertIn("追问最多 200 字，请精简后再试。", ORACLE_JS)
        self.assertIn("rec.followupBusy = true;", ORACLE_JS)
        self.assertIn("syncAIBusyFor(reading.id);", ORACLE_JS)
        self.assertIn("rec.followupError = followupErrorText(e);", ORACLE_JS)
        # 分享只使用原盘/本地摘要/初读上下文，不引入追问文本。
        share_start = ORACLE_JS.index("function drawShareCanvas(reading, share) {")
        share_end = ORACLE_JS.index("function onShare(", share_start) if "function onShare(" in ORACLE_JS[share_start:] else share_start + 1000
        share_block = ORACLE_JS[share_start:share_end]
        self.assertNotIn("followups", share_block)


if __name__ == "__main__":
    unittest.main()
