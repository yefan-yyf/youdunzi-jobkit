/* 简历审阅台。无构建、无第三方依赖；所有服务端文本都用 textContent 写入。 */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };

  var els = {
    job: $('rv-job'), jobLink: $('rv-job-link'), notice: $('rv-notice'),
    loading: $('rv-loading'), error: $('rv-error'), errorMsg: $('rv-error-msg'), retry: $('rv-retry'),
    empty: $('rv-empty'), workspace: $('rv-workspace'), jobmeta: $('rv-jobmeta'),
    previewShell: $('rv-preview-shell'), previewSizer: $('rv-preview-sizer'), frame: $('rv-frame'),
    previewStatus: $('rv-preview-status'),
    pageEstimate: $('rv-page-estimate'), draftTag: $('rv-draft-tag'), versionTag: $('rv-version-tag'),
    viewPreview: $('rv-view-preview'), viewEdit: $('rv-view-edit'), viewDiff: $('rv-view-diff'),
    panelPreview: $('rv-panel-preview'), panelEdit: $('rv-panel-edit'), panelDiff: $('rv-panel-diff'),
    editDot: $('rv-edit-dot'), diffCount: $('rv-diff-count'),
    tplCurrent: $('rv-tpl-current'), tplCount: $('rv-tpl-count'),
    photoPanel: $('rv-photo-panel'), photoToggle: $('rv-photo-toggle'), photoState: $('rv-photo-state'),
    photoLabel: $('rv-photo-toggle-label'), photoNote: $('rv-photo-toggle-note'), photoStatus: $('rv-photo-status'),
    photoThumbWrap: $('rv-photo-thumb-wrap'), photoThumb: $('rv-photo-thumb'), photoName: $('rv-photo-name'),
    photoDetail: $('rv-photo-detail'),
    hlToggle: $('rv-hl-toggle'), zoomOut: $('rv-zoom-out'), zoomIn: $('rv-zoom-in'), zoomFit: $('rv-zoom-fit'), zoomVal: $('rv-zoom-val'),
    templates: $('rv-templates'), resetStyle: $('rv-reset-style'),
    accent: $('rv-accent'), accentHex: $('rv-accent-hex'), swatches: $('rv-swatches'),
    font: $('rv-font'), fontOut: $('rv-font-out'),
    leading: $('rv-leading'), leadingOut: $('rv-leading-out'),
    letterSpacing: $('rv-letter-spacing'), letterSpacingOut: $('rv-letter-spacing-out'),
    paragraphGap: $('rv-paragraph-gap'), paragraphGapOut: $('rv-paragraph-gap-out'),
    margin: $('rv-margin'), marginOut: $('rv-margin-out'), pageSize: $('rv-page-size'),
    exportBtn: $('rv-export'), pdfLink: $('rv-pdf-link'), exportHint: $('rv-export-hint'),
    exportStatus: $('rv-export-status'), settingsStatus: $('rv-settings-status'),
    staleNote: $('rv-stale-note'), staleText: $('rv-stale-text'),
    checkState: $('rv-check-state'), checkTotal: $('rv-check-total'), checkCounts: $('rv-check-counts'), disclaimer: $('rv-disclaimer'),
    summary: $('rv-summary'), keywords: $('rv-keywords'), kwHint: $('rv-kw-hint'), kwChips: $('rv-kw-chips'),
    checkCount: $('rv-check-count'), checks: $('rv-checks'),
    suggestWrap: $('rv-suggest-wrap'), suggestions: $('rv-suggestions'),
    factsState: $('rv-facts-state'), factsSync: $('rv-facts-sync'), factsSummary: $('rv-facts-summary'),
    factsList: $('rv-facts-list'), factsNote: $('rv-facts-note'),
    diffStats: $('rv-diff-stats'), diffMeta: $('rv-diff-meta'), dirtyHint: $('rv-dirty-hint'), diffBody: $('rv-diff-body'),
    editorStatus: $('rv-editor-status'), markdown: $('rv-markdown'), label: $('rv-label'), note: $('rv-note'),
    save: $('rv-save'), discard: $('rv-discard'), saveStatus: $('rv-save-status'),
    versionCount: $('rv-version-count'), versions: $('rv-versions'),
    toast: $('rv-toast'), announce: $('rv-announce')
  };

  var DEFAULT_OPTIONS = {
    accent: '#0f766e', font_size: 10.2, line_height: 1.62, margin: 14,
    letter_spacing: 0, paragraph_gap: 4, page_size: 'A4'
  };
  var HEX = /^#[0-9a-fA-F]{6}$/;
  var VIEWS = ['preview', 'edit', 'diff'];
  // 事实核对的状态文案与色系：有据 / 部分有据 / 仅在线简历 / 待核对 / 未找到出处。
  var FACT_STATUS = {
    supported: { label: '有据', tone: 'ok' },
    partial: { label: '部分有据', tone: 'mod' },
    resume_only: { label: '仅在线简历', tone: 'info' },
    reference: { label: '参考 · 不写进简历', tone: 'ban' },
    unverified: { label: '待核对', tone: 'warn' },
    unsupported: { label: '未找到出处', tone: 'bad' },
    unknown: { label: '未判定', tone: '' }
  };
  var FACT_SUMMARY_ROWS = [
    ['supported', '有据', 'ok'],
    ['partial', '部分有据', 'mod'],
    ['resume_only', '仅在线简历', 'info'],
    ['reference', '参考（不写进简历）', 'ban'],
    ['unverified', '待核对', 'warn'],
    ['unsupported', '未找到出处', 'bad']
  ];
  // 本地规则只做格式 / 完整性自查：不消费后端的 score / grade，也不显示加权数字。
  var CHECK_STATUS_ROWS = [
    ['ok', '通过'], ['warn', '提醒'], ['fail', '需关注']
  ];
  var PREFLIGHT_DISCLAIMER = '本地规则检查只看格式与完整性，不是真实 ATS，不能判断是否通过筛选或拿到面试；结果请本人复核。';

  var session = {
    token: '',
    jobs: [],
    templates: [],
    state: null,
    pdf: { exists: false },
    loading: true,
    busy: false,
    dirty: false,
    metaDirty: false,
    savedText: '',
    ui: { template: 'classic', options: cloneOptions(DEFAULT_OPTIONS), keywordsText: '', showPhoto: true },
    server: { template: 'classic', options: cloneOptions(DEFAULT_OPTIONS), keywords: [], keywords_are_default: true, show_photo: true },
    photo: { available: false, enabled: false, resume_id: '', resume_name: '', sha256: '', mime: '', url: '', bytes: 0 },
    photoThumbSrc: '',
    settingsRev: 0,
    settingsSavedRev: 0,
    keywordsEdited: false,
    loadSeq: 0,
    previewSeq: 0,
    checkSeq: 0,
    view: 'preview',
    highlight: true,
    zoom: 0,
    zoomMode: 'fit',
    settingsTouched: false,
    photoTouched: false,
    factsSeq: 0,
    factsBusy: false,
    factsJobId: '',
    factsData: null,
    factsError: ''
  };

  var previewTimer = null;
  var checkTimer = null;
  var settingsTimer = null;
  var factsTimer = null;
  var toastTimer = null;
  var settingsPromise = null;
  var DIRTY_HINT_TEXT = els.dirtyHint ? els.dirtyHint.textContent : '';
  var META_ONLY_HINT = '版本备注和编辑说明只随新版本保存；正文没有改动，不会生成新版本。请先修改正文再保存，或点「放弃未保存修改」清空备注。';
  var META_DIRTY_HINT = '版本备注/编辑说明还没有随新版本保存：请先修改正文并保存，或放弃这些备注，才能撤回改动或恢复版本。';

  // ------------------------------------------------------------------ 基础工具

  function cloneOptions(source) {
    var src = source || DEFAULT_OPTIONS;
    return {
      accent: String(src.accent || DEFAULT_OPTIONS.accent),
      font_size: Number(src.font_size),
      line_height: Number(src.line_height),
      margin: Number(src.margin),
      letter_spacing: Number(src.letter_spacing == null ? DEFAULT_OPTIONS.letter_spacing : src.letter_spacing),
      paragraph_gap: Number(src.paragraph_gap == null ? DEFAULT_OPTIONS.paragraph_gap : src.paragraph_gap),
      page_size: String(src.page_size || 'A4')
    };
  }

  function hasState() {
    return !!(session.state && session.state.job_found !== false);
  }

  function hasUnsaved() {
    return !!(session.dirty || session.metaDirty);
  }

  // 和服务端 jobkit_resume_review._normalize 保持同一口径：只统一换行符与结尾换行，
  // 用来提前识别“保存时会被判定为同文、从而复用旧版本”的正文。
  function comparableText(text) {
    var s = String(text == null ? '' : text).replace(/\r\n/g, '\n').replace(/\r/g, '\n');
    if (!s.trim()) return '';
    return s.replace(/\n+$/, '') + '\n';
  }

  function metaDirtyFrom(labelValue, noteValue) {
    return String(labelValue == null ? '' : labelValue).trim() !== '' ||
      String(noteValue == null ? '' : noteValue).trim() !== '';
  }

  function setText(el, value) {
    if (el) el.textContent = value == null ? '' : String(value);
  }

  function pad2(n) { return n < 10 ? '0' + n : String(n); }

  function fmtDate(value) {
    if (!value) return '';
    var d = new Date(value);
    if (isNaN(d.getTime())) return String(value);
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function fmtNum(value) {
    var n = Number(value);
    if (!isFinite(n)) return '';
    return String(Math.round(n * 100) / 100);
  }

  function parseKeywords(text) {
    var seen = {};
    var out = [];
    String(text == null ? '' : text).split(/[，,、;；\n\r]+/).forEach(function (piece) {
      var word = piece.trim().slice(0, 48);
      if (!word) return;
      var key = word.toLowerCase();
      if (seen[key]) return;
      seen[key] = true;
      if (out.length < 24) out.push(word);
    });
    return out;
  }

  function closestFrom(target, selector) {
    if (!target || typeof target.closest !== 'function') return null;
    return target.closest(selector);
  }

  function announce(message) {
    setText(els.announce, '');
    window.setTimeout(function () { setText(els.announce, message); }, 30);
  }

  function showToast(message, isError) {
    if (!els.toast) return;
    setText(els.toast, message);
    els.toast.dataset.tone = isError ? 'error' : '';
    els.toast.classList.add('show');
    announce(message);
    if (toastTimer) window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () {
      els.toast.classList.remove('show');
      toastTimer = null;
    }, 3600);
  }

  function cancelTimers() {
    if (previewTimer) { window.clearTimeout(previewTimer); previewTimer = null; }
    if (checkTimer) { window.clearTimeout(checkTimer); checkTimer = null; }
    if (settingsTimer) { window.clearTimeout(settingsTimer); settingsTimer = null; }
    if (factsTimer) { window.clearTimeout(factsTimer); factsTimer = null; }
  }

  // ------------------------------------------------------------------ 视图切换 / 画布缩放

  function setView(view) {
    if (VIEWS.indexOf(view) < 0) view = 'preview';
    session.view = view;
    VIEWS.forEach(function (name) {
      var cap = name.charAt(0).toUpperCase() + name.slice(1);
      var tab = els['view' + cap];
      var panel = els['panel' + cap];
      if (tab) {
        tab.setAttribute('aria-selected', name === view ? 'true' : 'false');
        tab.setAttribute('tabindex', name === view ? '0' : '-1');
      }
      if (panel) panel.hidden = name !== view;
    });
    if (view === 'preview') applyZoom();
  }

  // iframe 里的纸张宽度：A4 210mm ≈ 794px，Letter 215.9mm ≈ 816px；两侧各留 18px 阴影/留白。
  function zoomBaseWidth() {
    var size = session.ui && session.ui.options ? session.ui.options.page_size : 'A4';
    return size === 'Letter' ? 878 : 850;
  }

  function shellMetrics() {
    var w = 720;
    var h = 620;
    try {
      if (els.previewShell && Number(els.previewShell.clientWidth) > 0) w = Number(els.previewShell.clientWidth);
      if (els.previewShell && Number(els.previewShell.clientHeight) > 0) h = Number(els.previewShell.clientHeight);
    } catch (err) { /* 测试环境没有布局信息，用默认值 */ }
    return { w: w, h: h };
  }

  function applyZoom() {
    if (!els.frame) return;
    var base = zoomBaseWidth();
    var m = shellMetrics();
    var z;
    if (session.zoomMode === 'fit') {
      z = Math.max(0.35, Math.min(1.0, (m.w - 22) / base));
    } else {
      z = Number(session.zoom);
      if (!isFinite(z) || z <= 0) z = 1;
      z = Math.max(0.35, Math.min(1.6, z));
    }
    session.zoom = Math.round(z * 100) / 100;
    setText(els.zoomVal, Math.round(session.zoom * 100) + '%');
    var frame = els.frame;
    if (!frame || !frame.style) return;
    var contentH = 0;
    try {
      var doc = frame.contentDocument;
      if (doc && doc.documentElement) contentH = Number(doc.documentElement.scrollHeight) || 0;
    } catch (err) { contentH = 0; }
    if (contentH < 200) contentH = Math.round(m.h / session.zoom);
    if (contentH < m.h / session.zoom) contentH = Math.round(m.h / session.zoom);
    var scaledW = Math.round(base * session.zoom);
    var scaledH = Math.round(contentH * session.zoom);
    frame.style.width = base + 'px';
    frame.style.height = contentH + 'px';
    frame.style.transform = 'scale(' + session.zoom + ')';
    frame.style.transformOrigin = 'top left';
    if (els.previewSizer && els.previewSizer.style) {
      els.previewSizer.style.width = scaledW + 'px';
      els.previewSizer.style.height = scaledH + 'px';
    }
  }

  function stepZoom(delta) {
    if (!hasState()) return;
    var current = session.zoomMode === 'fit' ? (Number(session.zoom) || 0.8) : Number(session.zoom);
    if (!isFinite(current) || current <= 0) current = 1;
    var next = Math.round((current + delta) * 100) / 100;
    next = Math.max(0.35, Math.min(1.6, next));
    session.zoomMode = 'manual';
    session.zoom = next;
    applyZoom();
  }

  function fitWidth() {
    if (!hasState()) return;
    session.zoomMode = 'fit';
    applyZoom();
  }

  // ------------------------------------------------------------------ 网络

  async function loadToken() {
    try {
      var res = await fetch('/api/config', { headers: { 'Accept': 'application/json' } });
      if (!res.ok) return;
      var data = await res.json();
      if (data && typeof data.capture_token === 'string') session.token = data.capture_token;
    } catch (err) {
      session.token = '';
    }
  }

  async function fetchJSON(url, options) {
    var res;
    try {
      res = await fetch(url, options);
    } catch (err) {
      throw new Error('无法连接本地工作台，请确认服务仍在运行后重试。');
    }
    var data = null;
    try { data = await res.json(); } catch (err) { data = null; }
    if (!res.ok || !data || data.ok === false) {
      var message = data && typeof data.error === 'string' ? data.error : '';
      if (res.status === 403) message = '操作令牌已失效，请刷新页面后再试。';
      else if (!message) message = '请求失败（HTTP ' + res.status + '）。';
      var error = new Error(message);
      error.status = res.status;
      throw error;
    }
    return data;
  }

  function postJSON(path, body) {
    var payload = Object.assign({}, body, { token: session.token });
    return fetchJSON(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': session.token },
      body: JSON.stringify(payload)
    });
  }

  function requireState(data) {
    if (!data || !data.state) throw new Error('服务器没有返回最新状态，请刷新页面后重试。');
    return data.state;
  }

  // ------------------------------------------------------------------ 视图切换 / 岗位列表

  function showLoadingView() {
    els.loading.hidden = false;
    els.error.hidden = true;
    els.empty.hidden = true;
    els.workspace.hidden = true;
    els.notice.hidden = true;
  }

  function showFatal(message) {
    els.loading.hidden = true;
    els.workspace.hidden = true;
    els.empty.hidden = true;
    els.notice.hidden = true;
    els.error.hidden = false;
    setText(els.errorMsg, message || '加载失败，请稍后重试。');
  }

  function showNoJobs() {
    els.loading.hidden = true;
    els.error.hidden = true;
    els.workspace.hidden = true;
    els.notice.hidden = true;
    els.empty.hidden = false;
  }

  function fillJobs(list, selectedId) {
    session.jobs = Array.isArray(list) ? list : [];
    els.job.replaceChildren();
    if (!session.jobs.length) {
      var none = document.createElement('option');
      none.value = '';
      none.textContent = '暂无岗位';
      els.job.appendChild(none);
      els.job.disabled = true;
      return;
    }
    var placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = '选择岗位…';
    placeholder.disabled = true;
    els.job.appendChild(placeholder);
    var found = false;
    session.jobs.forEach(function (job) {
      if (!job || typeof job.id !== 'string' || !job.id) return;
      var option = document.createElement('option');
      option.value = job.id;
      var label = job.title || '（未命名岗位）';
      if (job.company) label += ' · ' + job.company;
      label += ' · ' + job.id;
      option.textContent = label;
      els.job.appendChild(option);
      if (job.id === selectedId) found = true;
    });
    els.job.value = found ? selectedId : '';
    els.job.disabled = false;
  }

  async function bootstrap() {
    var seq = ++session.loadSeq;
    cancelTimers();
    session.previewSeq += 1;
    session.checkSeq += 1;
    session.state = null;
    session.loading = true;
    session.busy = false;
    session.dirty = false;
    session.metaDirty = false;
    session.jobs = [];
    els.job.disabled = true;
    showLoadingView();
    try {
      var list = await fetchJSON('/api/review');
      if (seq !== session.loadSeq) return;
      session.jobs = Array.isArray(list.jobs) ? list.jobs : [];
      if (Array.isArray(list.templates)) session.templates = list.templates;
      if (!session.jobs.length) {
        fillJobs([], '');
        session.loading = false;
        showNoJobs();
        syncControls();
        return;
      }
      var query = '';
      try { query = (new URLSearchParams(window.location.search).get('job') || '').trim(); } catch (err) { query = ''; }
      var wanted = query || session.jobs[0].id;
      fillJobs(session.jobs, wanted);
      await loadJob(wanted);
    } catch (err) {
      if (seq !== session.loadSeq) return;
      session.loading = false;
      session.state = null;
      fillJobs([], '');
      showFatal(err.message || '加载岗位列表失败。');
      syncControls();
    }
  }

  async function loadJob(jobId) {
    if (!jobId) return;
    var seq = ++session.loadSeq;
    cancelTimers();
    session.previewSeq += 1;
    session.checkSeq += 1;
    session.state = null;
    session.loading = true;
    session.busy = false;
    session.dirty = false;
    session.metaDirty = false;
    els.job.disabled = true;
    showLoadingView();
    try {
      var data = await fetchJSON('/api/review?job=' + encodeURIComponent(jobId));
      if (seq !== session.loadSeq) return;
      if (Array.isArray(data.templates)) session.templates = data.templates;
      if (Array.isArray(data.jobs)) session.jobs = data.jobs;
      if (!data.state) throw new Error('接口没有返回这个岗位的审阅数据。');
      if (data.state.job_found === false) {
        fillJobs(session.jobs, '');
        session.loading = false;
        session.busy = false;
        session.state = null;
        showFatal('没有找到这个岗位，可能已被删除；请从上方重新选择。');
        syncControls();
        return;
      }
      fillJobs(session.jobs, data.state.job_id || jobId);
      applyState(data.state);
      try {
        window.history.replaceState(null, '', '/review?job=' + encodeURIComponent(jobId));
      } catch (err) { /* history 不可用时不影响功能 */ }
    } catch (err) {
      if (seq !== session.loadSeq) return;
      session.loading = false;
      session.busy = false;
      session.state = null;
      showFatal(err.message || '加载失败，请稍后重试。');
      syncControls();
    }
  }

  async function flushSettings() {
    if (!hasState()) return;
    if (settingsTimer) { window.clearTimeout(settingsTimer); settingsTimer = null; }
    var guard = 0;
    while (hasState() && session.settingsRev !== session.settingsSavedRev && guard < 6) {
      guard += 1;
      if (settingsPromise) await settingsPromise;
      else await doSaveSettings();
    }
    if (hasState() && session.settingsRev !== session.settingsSavedRev) {
      throw new Error('照片/版式设置还没有保存成功，请稍后重试。');
    }
  }

  async function switchJob(jobId) {
    if (session.state && session.state.job_id && session.state.job_id !== jobId) {
      session.busy = true;
      syncControls();
      try { await flushSettings(); }
      catch (err) { showToast('照片/版式设置未能保存：' + err.message, true); }
    }
    await loadJob(jobId);
  }

  async function onJobChange() {
    var id = els.job.value;
    if (!id) return;
    if (session.state && session.state.job_id === id) return;
    if (session.state && hasUnsaved()) {
      var ok = window.confirm('当前岗位有未保存的修改（正文修改或版本备注/编辑说明），切换岗位会丢失这些修改。继续切换吗？');
      if (!ok) { els.job.value = session.state.job_id; return; }
    }
    if (session.busy || session.loading) return;
    await switchJob(id);
  }

  function retryLoad() {
    if (els.job.value) loadJob(els.job.value);
    else bootstrap();
  }

  // ------------------------------------------------------------------ 应用 state

  function applyState(st) {
    cancelTimers();
    session.previewSeq += 1;
    session.checkSeq += 1;
    session.state = st;
    session.loading = false;
    session.busy = false;
    session.dirty = false;
    session.metaDirty = false;
    session.savedText = st.text || '';
    session.settingsRev = 0;
    session.settingsSavedRev = 0;
    session.keywordsEdited = false;
    session.settingsTouched = false;
    session.photoTouched = false;
    session.pdf = st.pdf && st.pdf.exists ? st.pdf : { exists: false };
    session.factsSeq = (session.factsSeq || 0) + 1;
    session.factsBusy = false;
    session.factsData = null;
    session.factsError = '';
    session.factsJobId = '';

    var settings = st.settings || {};
    var photoInfo = st.photo && typeof st.photo === 'object' ? st.photo : {};
    session.photo = {
      available: !!photoInfo.available,
      enabled: !!photoInfo.enabled,
      resume_id: photoInfo.resume_id ? String(photoInfo.resume_id) : '',
      resume_name: photoInfo.resume_name ? String(photoInfo.resume_name) : '',
      sha256: photoInfo.sha256 ? String(photoInfo.sha256) : '',
      mime: photoInfo.mime ? String(photoInfo.mime) : '',
      url: photoInfo.url ? String(photoInfo.url) : '',
      bytes: Number(photoInfo.bytes) || 0
    };
    session.photoThumbSrc = '';
    var showPhotoSaved = settings.show_photo !== false;
    session.server = {
      template: settings.template || 'classic',
      options: cloneOptions(settings.options),
      keywords: Array.isArray(settings.keywords) ? settings.keywords.slice() : [],
      keywords_are_default: !!settings.keywords_are_default,
      show_photo: showPhotoSaved
    };
    session.ui = {
      template: session.server.template,
      options: cloneOptions(settings.options),
      keywordsText: session.server.keywords.join('，'),
      showPhoto: showPhotoSaved
    };

    els.loading.hidden = true;
    els.error.hidden = true;
    els.empty.hidden = true;
    els.workspace.hidden = false;
    els.notice.hidden = true;

    renderJobMeta(st);
    var notice = (st.notice || '').trim();
    els.notice.textContent = notice;
    els.notice.hidden = !notice;

    if (st.job && (st.job.id || st.job_id)) {
      els.jobLink.hidden = false;
      els.jobLink.href = '/job/' + encodeURIComponent(st.job.id || st.job_id);
    } else {
      els.jobLink.hidden = true;
      els.jobLink.removeAttribute('href');
    }

    renderTemplates();
    applyControlValues();
    renderPhoto();

    els.markdown.value = session.savedText;
    els.label.value = '';
    els.note.value = '';
    setSaveStatus('', '');
    setSettingsStatus('', '');
    els.checkState.removeAttribute('data-retry');
    els.checkState.title = '';
    els.previewShell.setAttribute('aria-busy', 'false');
    els.draftTag.hidden = true;
    els.dirtyHint.hidden = true;

    renderPreviewFromState(st);
    renderCheck(st.check);
    renderDiff(st);
    renderVersions(st);
    renderPdf(st);
    updateKeywordHint();
    renderStaleNote();
    setView('preview');
    syncControls();
    loadFacts(false);
  }

  function renderJobMeta(st) {
    var job = st.job || {};
    els.jobmeta.replaceChildren();
    function add(text, cls) {
      if (text == null || text === '') return;
      var span = document.createElement('span');
      if (cls) span.className = cls;
      span.textContent = String(text);
      els.jobmeta.appendChild(span);
    }
    add(job.title || '（未命名岗位）', 'rv-jobmeta-strong');
    [job.company, job.location, job.salary, job.status].forEach(function (value) {
      if (value !== undefined && value !== null && String(value).trim()) add(value);
    });
    if (job.score !== undefined && job.score !== null && job.score !== '') add('评分 ' + job.score, 'rv-jobmeta-score');
    add('岗位编号 ' + (st.job_id || job.id || ''));
    if (st.updated_at) add('更新于 ' + fmtDate(st.updated_at));
  }

  function renderPreviewFromState(st) {
    els.frame.setAttribute('srcdoc', st.preview_html || '');
    els.previewShell.setAttribute('aria-busy', 'false');
    if (st.text) {
      setPreviewStatus(st.has_custom_resume ? '已载入当前版的本地预览' : '已载入在线简历底稿的本地预览', 'ok');
    } else {
      setPreviewStatus('还没有可预览的简历内容', '');
    }
    if (st.current_version) {
      els.versionTag.textContent = st.current_version.id + ' · ' + st.current_version.label;
      els.versionTag.className = 'rv-tag rv-tag-version';
      els.versionTag.hidden = false;
    } else {
      els.versionTag.textContent = '尚无定制版 · 显示在线底稿';
      els.versionTag.className = 'rv-tag rv-tag-draft';
      els.versionTag.hidden = false;
    }
    els.draftTag.hidden = true;
  }

  function setPreviewStatus(text, tone) {
    els.previewStatus.textContent = text || '';
    if (tone) els.previewStatus.dataset.tone = tone;
    else els.previewStatus.removeAttribute('data-tone');
  }

  function applyControlValues() {
    var opt = session.ui.options;
    var limits = (session.state && session.state.limits) || {};

    function bindLimit(input, limit) {
      if (!limit) return;
      if (limit.min !== undefined) input.min = String(limit.min);
      if (limit.max !== undefined) input.max = String(limit.max);
      if (limit.step !== undefined) input.step = String(limit.step);
    }
    bindLimit(els.font, limits.font_size);
    bindLimit(els.leading, limits.line_height);
    bindLimit(els.margin, limits.margin);
    bindLimit(els.letterSpacing, limits.letter_spacing);
    bindLimit(els.paragraphGap, limits.paragraph_gap);

    els.accent.value = opt.accent;
    els.accentHex.value = opt.accent;
    els.font.value = String(opt.font_size);
    els.fontOut.textContent = Number(opt.font_size).toFixed(1) + ' pt';
    els.leading.value = String(opt.line_height);
    els.leadingOut.textContent = Number(opt.line_height).toFixed(2);
    if (els.letterSpacing) {
      els.letterSpacing.value = String(opt.letter_spacing);
      els.letterSpacingOut.textContent = Number(opt.letter_spacing).toFixed(2) + ' em';
    }
    if (els.paragraphGap) {
      els.paragraphGap.value = String(opt.paragraph_gap);
      els.paragraphGapOut.textContent = fmtNum(opt.paragraph_gap) + ' pt';
    }
    els.margin.value = String(opt.margin);
    els.marginOut.textContent = fmtNum(opt.margin) + ' mm';
    els.pageSize.value = opt.page_size;
    els.keywords.value = session.ui.keywordsText;
    updateSwatches();
    updateTemplatePressed();
  }

  function updateSwatches() {
    if (!els.swatches) return;
    var current = String(session.ui.options.accent || '').toLowerCase();
    Array.prototype.forEach.call(els.swatches.querySelectorAll('.rv-swatch'), function (swatch) {
      if (String(swatch.dataset.color || '').toLowerCase() === current) swatch.setAttribute('data-active', 'true');
      else swatch.removeAttribute('data-active');
    });
  }

  // 从色卡或色值输入统一更新强调色；预览、预检、版式自动保存走同一条路。
  function applyAccentValue(value) {
    var hex = String(value || '').trim().toLowerCase();
    if (!HEX.test(hex) || !hasState()) return;
    session.ui.options.accent = hex;
    els.accent.value = hex;
    els.accentHex.value = hex;
    updateSwatches();
    onSettingsChanged();
  }

  function updateKeywordHint() {
    if (!hasState()) return;
    if (session.keywordsEdited || !session.server.keywords_are_default) {
      els.kwHint.textContent = '关键词会高亮预览里的对应文字，并用于本地覆盖预检；不会写入简历正文。';
    } else if (session.server.keywords.length) {
      els.kwHint.textContent = '默认从岗位字段、标签和原评估报告里提取；预览里的黄色底纹即关键词命中。可自行修改，多个用逗号或换行分隔。';
    } else {
      els.kwHint.textContent = '没有自动提取到关键词；可手动输入，多个用逗号或换行分隔，预览会高亮命中的文字。';
    }
  }

  // ------------------------------------------------------------------ 模板和版式

  // 模板缩略图：纯 CSS 画的小纸张，六款用 data-tpl 切不同的版式结构（不加载任何外部图片）。
  function buildTemplateThumb() {
    var thumb = document.createElement('span');
    thumb.className = 'rv-thumb';
    thumb.setAttribute('aria-hidden', 'true');
    var rows = [
      ['rv-thumb-name', ''],
      ['rv-thumb-role', ''],
      ['rv-thumb-rule', ''],
      ['rv-thumb-sec', ''],
      ['rv-thumb-line', 'w85'],
      ['rv-thumb-line', ''],
      ['rv-thumb-line', 'w60'],
      ['rv-thumb-sec', ''],
      ['rv-thumb-line', ''],
      ['rv-thumb-line', 'w70'],
      ['rv-thumb-line', 'w45']
    ];
    rows.forEach(function (row) {
      var span = document.createElement('span');
      span.className = row[0] + (row[1] ? ' ' + row[1] : '');
      thumb.appendChild(span);
    });
    return thumb;
  }

  function renderTemplates() {
    els.templates.replaceChildren();
    session.templates.forEach(function (tpl) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'rv-tpl-card';
      button.dataset.tpl = tpl.id;
      button.title = tpl.desc || tpl.name || tpl.id;
      button.setAttribute('aria-pressed', tpl.id === session.ui.template ? 'true' : 'false');
      var swatch = document.createElement('span');
      swatch.className = 'rv-tpl-swatch';
      swatch.setAttribute('aria-hidden', 'true');
      swatch.appendChild(buildTemplateThumb());
      var copy = document.createElement('span');
      copy.className = 'rv-tpl-copy';
      var name = document.createElement('span');
      name.className = 'rv-tpl-name';
      name.textContent = tpl.name || tpl.id;
      var desc = document.createElement('span');
      desc.className = 'rv-tpl-desc';
      desc.textContent = tpl.desc || '';
      copy.appendChild(name);
      copy.appendChild(desc);
      button.appendChild(swatch);
      button.appendChild(copy);
      els.templates.appendChild(button);
    });
  }

  function updateTemplatePressed() {
    Array.prototype.forEach.call(els.templates.querySelectorAll('.rv-tpl-card'), function (button) {
      button.setAttribute('aria-pressed', button.dataset.tpl === session.ui.template ? 'true' : 'false');
    });
    if (els.tplCount) els.tplCount.textContent = session.templates.length ? '共 ' + session.templates.length + ' 款' : '';
    if (els.tplCurrent) {
      var match = null;
      session.templates.forEach(function (tpl) { if (tpl.id === session.ui.template) match = tpl; });
      els.tplCurrent.textContent = match ? (match.name || match.id) : session.ui.template;
    }
  }

  function selectTemplate(id) {
    if (!hasState() || session.busy || !id || id === session.ui.template) return;
    session.ui.template = id;
    updateTemplatePressed();
    onSettingsChanged();
  }

  function onAccentColorPick() {
    applyAccentValue(els.accent.value);
  }

  function onAccentHexInput() {
    if (!hasState()) return;
    var value = els.accentHex.value.trim().toLowerCase();
    if (!HEX.test(value)) return;
    applyAccentValue(value);
  }

  function normalizeAccentHex() {
    if (!hasState()) return;
    if (!HEX.test(els.accentHex.value.trim())) els.accentHex.value = session.ui.options.accent;
  }

  function resetStyleDefaults() {
    if (!hasState() || session.busy) return;
    var defaults = session.state.defaults || {};
    if (defaults.template) session.ui.template = defaults.template;
    if (defaults.options) session.ui.options = cloneOptions(defaults.options);
    applyControlValues();
    onSettingsChanged();
    showToast('已恢复默认模板与版式。');
  }

  // ------------------------------------------------------------------ 照片开关
  // 每份底稿一张照片；工坊只开关「本岗位是否显示」，照片内容与文件始终归底稿库。
  // 预览与导出都以服务端当前快照为准：开关只是设置，不会改动底稿，也不进入正文与关键词高亮。

  function renderPhoto() {
    var info = session.photo || { available: false };
    var show = !!(session.ui && session.ui.showPhoto);
    var on = !!(info.available && show);
    if (els.photoToggle) {
      els.photoToggle.checked = on;
      els.photoToggle.disabled = !hasState() || !!session.busy || !info.available;
      els.photoToggle.setAttribute('aria-checked', on ? 'true' : 'false');
    }
    if (els.photoPanel) els.photoPanel.dataset.enabled = on ? 'true' : 'false';
    if (els.photoPanel) els.photoPanel.dataset.available = info.available ? 'true' : 'false';
    if (els.photoState) {
      els.photoState.textContent = !info.available
        ? '未配照片'
        : (show ? '预览与 PDF 显示中' : '已隐藏');
    }
    if (els.photoLabel) {
      els.photoLabel.textContent = !info.available
        ? '当前底稿未配置照片'
        : (show ? '在预览与 PDF 中显示照片' : '照片已隐藏，不进入预览与 PDF');
    }
    if (els.photoNote) {
      els.photoNote.textContent = info.available
        ? '照片来自底稿「' + (info.resume_name || '当前底稿') + '」，只影响本岗位排版，不改底稿。'
        : '先到「在线简历底稿库」给当前底稿上传照片，再回来打开。';
    }
    if (els.photoStatus) {
      els.photoStatus.textContent = !info.available
        ? '没有照片时开关不可用，预览与 PDF 照常排版。'
        : (show
          ? '照片按当前模板的相框置于简历页首，保持原比例完整显示，不拉伸、不裁切。'
          : '已关闭本岗位的照片显示；重新打开后预览与 PDF 会同步显示。');
    }
    if (els.photoName) {
      els.photoName.textContent = info.available
        ? '当前底稿：' + (info.resume_name || '未命名底稿')
        : '当前底稿未配照片';
    }
    if (els.photoDetail) {
      els.photoDetail.textContent = info.available
        ? (info.bytes ? Math.max(1, Math.round(info.bytes / 1024)) + ' KB · ' : '')
          + (info.mime || 'image') + (info.updated_at ? ' · 更新于 ' + fmtDate(info.updated_at) : '')
        : '';
    }
    if (els.photoThumb && els.photoThumbWrap) {
      if (info.available && info.url && session.token) {
        var src = info.url + '?t=' + encodeURIComponent(session.token) + '&v=' + encodeURIComponent(info.sha256 || '');
        if (session.photoThumbSrc !== src) {
          session.photoThumbSrc = src;
          els.photoThumb.setAttribute('src', src);
        }
        els.photoThumb.setAttribute('alt', '底稿「' + (info.resume_name || '当前底稿') + '」的照片');
        els.photoThumbWrap.hidden = false;
      } else {
        session.photoThumbSrc = '';
        els.photoThumb.removeAttribute('src');
        els.photoThumbWrap.hidden = true;
      }
    }
  }

  function onPhotoToggle() {
    if (!hasState() || session.busy || !session.photo || !session.photo.available) {
      renderPhoto();
      return;
    }
    var next = !!els.photoToggle.checked;
    if (next === !!session.ui.showPhoto) return;
    session.ui.showPhoto = next;
    onSettingsChanged('photo');
    // 照片开关是明确的一次操作：不等待版式滑块那套 650ms 防抖，立即重绘并尽快保存。
    schedulePreview(0);
    scheduleSettingsSave(120);
    renderPhoto();
    announce(next
      ? '已开启照片显示：预览按草稿重绘，已导出的 PDF 需要重新导出。'
      : '已关闭照片显示：预览按草稿重绘，已导出的 PDF 需要重新导出。');
  }

  function onSettingsChanged(kind) {
    if (!hasState()) return;
    session.settingsRev += 1;
    schedulePreview(130);
    scheduleCheck(430);
    scheduleSettingsSave(650);
    if (session.pdf && session.pdf.exists) {
      session.settingsTouched = true;
      session.photoTouched = kind === 'photo';
      setSettingsStatus(kind === 'photo'
        ? '照片显示已调整，已导出的 PDF 需要重新导出才会更新。'
        : '版式已调整，已导出的 PDF 需要重新导出才会更新。', '');
    } else if (els.settingsStatus.dataset.tone === 'error') {
      setSettingsStatus('', '');
    }
    renderStaleNote();
    renderPhoto();
    if (session.view === 'preview') applyZoom();
  }

  function schedulePreview(delay) {
    if (previewTimer) window.clearTimeout(previewTimer);
    previewTimer = window.setTimeout(function () {
      previewTimer = null;
      requestPreview();
    }, typeof delay === 'number' ? delay : 140);
  }

  function requestPreview() {
    if (!hasState() || session.busy) return;
    var seq = ++session.previewSeq;
    var jobId = session.state.job_id;
    var payload = {
      job: jobId,
      template: session.ui.template,
      options: cloneOptions(session.ui.options),
      text: els.markdown.value,
      keywords: session.highlight ? parseKeywords(session.ui.keywordsText) : [],
      show_photo: !!session.ui.showPhoto
    };
    els.previewShell.setAttribute('aria-busy', 'true');
    setPreviewStatus('正在排版预览…', 'busy');
    postJSON('/api/review/preview', payload).then(function (data) {
      if (seq !== session.previewSeq || !session.state || session.state.job_id !== jobId) return;
      if (typeof data.html === 'string') els.frame.setAttribute('srcdoc', data.html);
      els.previewShell.setAttribute('aria-busy', 'false');
      setPreviewStatus(session.dirty ? '已按草稿重绘 · 尚未保存' : '已按当前文字重绘', 'ok');
    }).catch(function (err) {
      if (seq !== session.previewSeq || !session.state || session.state.job_id !== jobId) return;
      els.previewShell.setAttribute('aria-busy', 'false');
      setPreviewStatus('预览失败：' + err.message, 'error');
    });
  }

  function scheduleCheck(delay) {
    if (checkTimer) window.clearTimeout(checkTimer);
    checkTimer = window.setTimeout(function () {
      checkTimer = null;
      requestCheck();
    }, typeof delay === 'number' ? delay : 420);
  }

  function requestCheck() {
    if (!hasState() || session.busy) return;
    var seq = ++session.checkSeq;
    var jobId = session.state.job_id;
    var payload = {
      job: jobId,
      template: session.ui.template,
      options: cloneOptions(session.ui.options),
      text: els.markdown.value,
      keywords: parseKeywords(session.ui.keywordsText)
    };
    els.checkState.textContent = '检查中…';
    els.checkState.dataset.tone = 'busy';
    els.checkState.removeAttribute('data-retry');
    els.checkState.removeAttribute('role');
    els.checkState.removeAttribute('tabindex');
    els.checkState.title = '';
    postJSON('/api/review/check', payload).then(function (data) {
      if (seq !== session.checkSeq || !session.state || session.state.job_id !== jobId) return;
      if (!data.check) throw new Error('接口没有返回检查结果。');
      renderCheck(data.check);
    }).catch(function (err) {
      if (seq !== session.checkSeq || !session.state || session.state.job_id !== jobId) return;
      renderCheckError(err.message || '未知错误');
    });
  }

  function scheduleSettingsSave(delay) {
    if (settingsTimer) window.clearTimeout(settingsTimer);
    settingsTimer = window.setTimeout(function () {
      settingsTimer = null;
      autoSaveSettings();
    }, typeof delay === 'number' ? delay : 650);
  }

  function autoSaveSettings() {
    if (!hasState()) return;
    if (session.settingsRev === session.settingsSavedRev) return;
    if (settingsPromise) return;
    doSaveSettings().catch(function () { /* 错误已展示在设置区，不弹全局错误 */ });
  }

  function doSaveSettings() {
    if (!hasState()) return Promise.resolve();
    if (settingsPromise) return settingsPromise;
    var jobId = session.state.job_id;
    var sentRev = session.settingsRev;
    var sentTemplate = session.ui.template;
    var sentOptions = cloneOptions(session.ui.options);
    var sentShowPhoto = !!session.ui.showPhoto;
    var includeKeywords = session.keywordsEdited || !session.server.keywords_are_default;
    var body = { job: jobId, template: sentTemplate, options: sentOptions, show_photo: sentShowPhoto };
    var sentKeywords = null;
    if (includeKeywords) {
      sentKeywords = parseKeywords(session.ui.keywordsText);
      body.keywords = sentKeywords;
    }
    var promise = postJSON('/api/review/settings', body).then(function (data) {
      if (!session.state || session.state.job_id !== jobId) return;
      session.server.template = sentTemplate;
      session.server.options = cloneOptions(sentOptions);
      session.server.show_photo = sentShowPhoto;
      if (session.state && session.state.settings) session.state.settings.show_photo = sentShowPhoto;
      if (includeKeywords) {
        session.server.keywords = sentKeywords.slice();
        session.server.keywords_are_default = false;
        updateKeywordHint();
      }
      session.settingsSavedRev = Math.max(session.settingsSavedRev, sentRev);
      // 设置保存成功后，服务端返回的 pdf 判定是基于「已保存」设置重算的。
      // 把它同步回来，改版式又改回 / 恢复默认后就不会残留本地假 stale。
      if (data && data.state && data.state.job_id === jobId && data.state.pdf) {
        session.state.pdf = data.state.pdf;
        session.pdf = data.state.pdf;
        session.settingsTouched = session.settingsRev > session.settingsSavedRev &&
          !!(session.pdf && session.pdf.exists);
        if (session.settingsRev === session.settingsSavedRev) session.photoTouched = false;
        renderPdfLink();
        renderStaleNote();
      }
      if (session.settingsRev > session.settingsSavedRev) scheduleSettingsSave(160);
    }).catch(function (err) {
      if (session.state && session.state.job_id === jobId) {
        setSettingsStatus('照片/版式设置未能保存：' + err.message, 'error');
      }
      throw err;
    }).finally(function () {
      if (settingsPromise === promise) settingsPromise = null;
    });
    settingsPromise = promise;
    return promise;
  }

  // ------------------------------------------------------------------ 预检

  function setCheckState(text, tone) {
    els.checkState.textContent = text || '';
    if (tone) els.checkState.dataset.tone = tone;
    else els.checkState.removeAttribute('data-tone');
  }

  function renderCheck(check) {
    if (!check || typeof check !== 'object') return;
    setCheckState('本地规则已完成', 'ok');
    els.checkState.removeAttribute('data-retry');
    els.checkState.removeAttribute('role');
    els.checkState.removeAttribute('tabindex');
    els.checkState.title = '';

    // 只呈现本地规则的检查项与分类计数；后端即使返回 score / grade 也不在界面显示。
    setText(els.disclaimer, PREFLIGHT_DISCLAIMER);
    els.checkState.title = '本地规则只做格式与完整性自查：不是真实 ATS，也不能判断投递结果。';

    var sm = check.summary || {};
    var parts = [];
    parts.push('约 ' + (sm.estimated_pages != null ? sm.estimated_pages : '--') + ' 页');
    parts.push((sm.chars != null ? sm.chars : 0) + ' 字（中文 ' + (sm.cjk_chars != null ? sm.cjk_chars : 0) + '）');
    parts.push((sm.bullets != null ? sm.bullets : 0) + ' 条 bullet，其中 ' + (sm.quantified_bullets != null ? sm.quantified_bullets : 0) + ' 条带数字');
    parts.push((sm.date_count != null ? sm.date_count : 0) + ' 个日期');
    parts.push('关键词命中 ' + (sm.keyword_hits != null ? sm.keyword_hits : 0) + '/' + (sm.keyword_total != null ? sm.keyword_total : 0));
    els.summary.textContent = parts.join(' · ');
    if (sm.estimated_pages != null) {
      els.pageEstimate.textContent = '约 ' + sm.estimated_pages + ' 页（按当前文字与版式估算）';
    } else {
      els.pageEstimate.textContent = '';
    }

    els.kwChips.replaceChildren();
    var keywordRows = Array.isArray(sm.keywords) ? sm.keywords : [];
    keywordRows.forEach(function (row) {
      if (!row || row.word == null) return;
      var chip = document.createElement('span');
      chip.className = 'rv-kw-chip';
      chip.dataset.hit = row.hit ? 'true' : 'false';
      chip.textContent = String(row.word) + (row.hit ? ' ✓' : ' ×');
      chip.title = row.hit ? '已在正文中出现' : '未在正文中出现';
      els.kwChips.appendChild(chip);
    });

    var list = Array.isArray(check.checks) ? check.checks : [];
    var statusText = { ok: '通过', warn: '提醒', fail: '需关注' };
    var markText = { ok: '✓', warn: '!', fail: '×' };
    var counts = { ok: 0, warn: 0, fail: 0 };
    list.forEach(function (item) {
      if (!item) return;
      var st = item.status === 'fail' ? 'fail' : item.status === 'warn' ? 'warn' : 'ok';
      counts[st] += 1;
    });
    els.checkTotal.textContent = String(list.length);
    els.checkCounts.replaceChildren();
    CHECK_STATUS_ROWS.forEach(function (row) {
      var chip = document.createElement('span');
      chip.className = 'rv-co-item';
      chip.dataset.status = row[0];
      chip.textContent = row[1] + ' ' + counts[row[0]];
      els.checkCounts.appendChild(chip);
    });
    els.checkCount.textContent = list.length ? list.length + ' 项规则' : '';
    els.checks.replaceChildren();
    list.forEach(function (item) {
      if (!item) return;
      var status = item.status === 'fail' ? 'fail' : item.status === 'warn' ? 'warn' : 'ok';
      var li = document.createElement('li');
      li.className = 'rv-check-item';
      li.dataset.status = status;
      var mark = document.createElement('span');
      mark.className = 'rv-check-mark';
      mark.setAttribute('aria-hidden', 'true');
      mark.textContent = markText[status];
      var main = document.createElement('div');
      var top = document.createElement('div');
      top.className = 'rv-check-top';
      var name = document.createElement('span');
      name.className = 'rv-check-name';
      name.textContent = item.label || item.id || '检查项';
      var state = document.createElement('span');
      state.className = 'rv-check-status';
      state.textContent = statusText[status];
      top.appendChild(name);
      top.appendChild(state);
      var detail = document.createElement('p');
      detail.className = 'rv-check-detail';
      detail.textContent = item.detail || '';
      main.appendChild(top);
      main.appendChild(detail);
      li.appendChild(mark);
      li.appendChild(main);
      els.checks.appendChild(li);
    });

    var suggestions = Array.isArray(check.suggestions) ? check.suggestions : [];
    els.suggestions.replaceChildren();
    suggestions.forEach(function (text) {
      var li = document.createElement('li');
      li.textContent = text == null ? '' : String(text);
      els.suggestions.appendChild(li);
    });
    els.suggestWrap.hidden = suggestions.length === 0;
  }

  function renderCheckError(message) {
    setCheckState('检查失败 · 点此重试', 'error');
    els.checkState.dataset.retry = '1';
    els.checkState.setAttribute('role', 'button');
    els.checkState.tabIndex = 0;
    els.checkState.title = message || '本地预检失败';
    els.checkTotal.textContent = '--';
    els.checkCounts.replaceChildren();
    els.disclaimer.textContent = '本地规则检查暂时不可用，不影响预览、保存和版本恢复。';
    els.summary.textContent = message || '请稍后重试。';
    els.kwChips.replaceChildren();
    els.checks.replaceChildren();
    els.checkCount.textContent = '';
    els.suggestions.replaceChildren();
    els.suggestWrap.hidden = true;
    els.pageEstimate.textContent = '';
  }

  // ------------------------------------------------------------------ 事实依据（只读）

  function setFactsState(text, tone) {
    if (!els.factsState) return;
    els.factsState.textContent = text || '';
    if (tone) els.factsState.dataset.tone = tone;
    else els.factsState.removeAttribute('data-tone');
  }

  function scheduleFacts(delay) {
    if (factsTimer) window.clearTimeout(factsTimer);
    factsTimer = window.setTimeout(function () {
      factsTimer = null;
      loadFacts(false);
    }, typeof delay === 'number' ? delay : 800);
  }

  // 只读：/api/review/facts 只比对事实账本，不写账本/简历；/api/review/facts-sync 只在
  // 用户点「同步账本」时重建索引（与 /facts 的「一键同步」同一能力），同样不改正文。
  function loadFacts(sync) {
    if (!hasState()) return;
    if (sync && (session.factsBusy || session.busy)) return;
    var jobId = session.state.job_id;
    var seq = ++session.factsSeq;
    var wasData = !!(session.factsData && session.factsJobId === jobId);
    if (sync) session.factsBusy = true;
    if (sync || !wasData) {
      setFactsState(sync ? '正在同步事实账本（只重建索引，不改简历）…' : '正在核对事实依据…', 'busy');
      if (!wasData) {
        if (els.factsSummary) els.factsSummary.replaceChildren();
        if (els.factsList) els.factsList.replaceChildren();
        if (els.factsNote) els.factsNote.textContent = '';
      }
    }
    if (els.factsSync) els.factsSync.disabled = true;
    var payload = { job: jobId, text: els.markdown.value };
    var url = sync ? '/api/review/facts-sync' : '/api/review/facts';
    postJSON(url, payload).then(function (data) {
      if (seq !== session.factsSeq || !session.state || session.state.job_id !== jobId) return;
      session.factsBusy = false;
      session.factsData = data || {};
      session.factsJobId = jobId;
      session.factsError = '';
      if (els.factsSync) els.factsSync.disabled = false;
      if (sync) showToast('事实账本已同步（只重建索引，没有改动任何简历或事实底稿）。');
      renderFacts();
    }).catch(function (err) {
      if (seq !== session.factsSeq || !session.state || session.state.job_id !== jobId) return;
      session.factsBusy = false;
      session.factsError = (err && err.message) ? err.message : '读取失败';
      session.factsData = null;
      if (els.factsSync) els.factsSync.disabled = false;
      renderFacts();
    });
  }

  function factsSourceLabel(ev) {
    var name = ev.source_document || (ev.basis === 'resume' ? '当前在线简历' : '事实底稿');
    if (ev.source_line !== undefined && ev.source_line !== null && ev.source_line !== '') name += ' · L' + ev.source_line;
    if (ev.soft) name += ' · 参考';
    if (ev.resume_allowed === false && !ev.soft) name += ' · 不写进简历（仅参考）';
    if (ev.blocked) name += ' · 不可用于简历';
    if (ev.context_mismatch) name += ' · 上下文需核对';
    return name;
  }

  function renderFactEvidence(claim) {
    var evs = Array.isArray(claim.evidence) ? claim.evidence : [];
    if (!evs.length) return null;
    var details = document.createElement('details');
    details.className = 'rv-claim-evidence';
    var summary = document.createElement('summary');
    summary.textContent = '依据 ' + evs.length + ' 条 · 点开看出处';
    details.appendChild(summary);
    var ul = document.createElement('ul');
    evs.forEach(function (ev) {
      if (!ev) return;
      var li = document.createElement('li');
      var src = document.createElement('span');
      src.className = 'rv-ev-src';
      src.textContent = factsSourceLabel(ev);
      var text = document.createElement('span');
      text.className = 'rv-ev-text';
      text.textContent = ev.line_text || ev.text || '';
      li.appendChild(src);
      li.appendChild(text);
      ul.appendChild(li);
    });
    details.appendChild(ul);
    return details;
  }

  function buildClaim(claim, index) {
    var status = FACT_STATUS[claim.status] ? claim.status : 'unknown';
    var meta = FACT_STATUS[status];
    var article = document.createElement('article');
    article.className = 'rv-claim';
    article.dataset.status = status;

    var top = document.createElement('div');
    top.className = 'rv-claim-top';
    var no = document.createElement('span');
    no.className = 'rv-claim-no';
    no.textContent = pad2(index + 1);
    var badge = document.createElement('span');
    badge.className = 'rv-claim-badge';
    badge.textContent = meta.label;
    top.appendChild(no);
    top.appendChild(badge);
    if (claim.line !== undefined && claim.line !== null && claim.line !== '') {
      var line = document.createElement('span');
      line.className = 'rv-claim-line';
      line.textContent = 'L' + claim.line;
      top.appendChild(line);
    }
    article.appendChild(top);

    // 有「业务判断 / 不写进简历」依据的句子：必须一眼能看出不能直接写进简历。
    var restricted = claim.not_for_resume === true ||
      (Array.isArray(claim.warnings) && claim.warnings.length > 0);
    if (restricted) {
      article.dataset.restricted = 'true';
      var ban = document.createElement('div');
      ban.className = 'rv-claim-ban';
      ban.setAttribute('role', 'note');
      var banTitle = document.createElement('strong');
      banTitle.className = 'rv-claim-ban-title';
      banTitle.textContent = '不写进简历 · 仅作面试口径参考';
      ban.appendChild(banTitle);
      var warnings = Array.isArray(claim.warnings) ? claim.warnings : [];
      warnings.forEach(function (w) {
        if (!w) return;
        var wp = document.createElement('p');
        wp.className = 'rv-claim-ban-text';
        wp.textContent = String(w);
        ban.appendChild(wp);
      });
      if (!warnings.length) {
        var fallback = document.createElement('p');
        fallback.className = 'rv-claim-ban-text';
        fallback.textContent = '这句的依据被标为「业务判断 / 不写进简历」，请勿直接写进简历；仅作面试口径参考。';
        ban.appendChild(fallback);
      }
      article.appendChild(ban);
    }

    var text = document.createElement('p');
    text.className = 'rv-claim-text';
    text.textContent = claim.text || '';
    article.appendChild(text);

    if (claim.reason) {
      var reason = document.createElement('p');
      reason.className = 'rv-claim-reason';
      reason.textContent = claim.reason;
      article.appendChild(reason);
    }

    var evidence = renderFactEvidence(claim);
    if (evidence) article.appendChild(evidence);

    var actions = document.createElement('div');
    actions.className = 'rv-claim-actions';
    var jump = document.createElement('button');
    jump.type = 'button';
    jump.className = 'rv-claim-jump';
    jump.textContent = '在正文中定位 →';
    jump.title = '打开「编辑正文」并选中这一句（如果这句话已被改写，会按原文查找）';
    jump.addEventListener('click', function () { jumpToClaim(claim); });
    actions.appendChild(jump);
    article.appendChild(actions);
    return article;
  }

  // 点击「在正文中定位」：切到编辑正文，按逐句核对的 char_start/char_end 选中该句。
  // 若正文后来被改写、偏移对不上，再按原文找一次；找不到就如实提示，不改正文。
  function jumpToClaim(claim) {
    if (!hasState() || !claim || session.busy) return;
    var text = els.markdown.value || '';
    var start = Number(claim.char_start);
    var end = Number(claim.char_end);
    var want = String(claim.text || '');
    var found = false;
    if (isFinite(start) && isFinite(end) && start >= 0 && end > start && end <= text.length) {
      if (!want || text.slice(start, end) === want) found = true;
    }
    if (!found && want) {
      var at = text.indexOf(want);
      if (at >= 0) { start = at; end = at + want.length; found = true; }
    }
    if (!found) {
      showToast('没有在编辑区当前正文里找到这句话；可能已经被改写或删除。', true);
      return;
    }
    setView('edit');
    var ta = els.markdown;
    try { ta.focus(); } catch (err) { /* 忽略 */ }
    if (typeof ta.setSelectionRange === 'function') {
      try { ta.setSelectionRange(start, end); } catch (err) { /* 忽略 */ }
    }
    var lineStart = text.lastIndexOf('\n', Math.max(0, start - 1)) + 1;
    var lineNo = text.slice(0, lineStart).split('\n').length;
    if (typeof ta.scrollTop === 'number') ta.scrollTop = Math.max(0, (lineNo - 4) * 22);
    showToast('已定位到第 ' + lineNo + ' 行，并在编辑区选中了这句话。');
  }

  function renderFacts() {
    if (!els.factsList || !els.factsSummary) return;
    els.factsSummary.replaceChildren();
    els.factsList.replaceChildren();
    if (els.factsNote) els.factsNote.textContent = '';
    if (els.factsSync) els.factsSync.hidden = false;

    if (session.factsError) {
      setFactsState('事实依据暂时读不到：' + session.factsError, 'error');
      if (els.factsSync) els.factsSync.hidden = true;
      return;
    }
    var data = session.factsData || {};
    var ledger = data.ledger;
    if (typeof ledger !== 'object' || ledger === null) {
      setFactsState('接口没有返回事实账本状态，暂时无法核对出处。', '');
      if (els.factsSync) els.factsSync.hidden = true;
      return;
    }
    var check = data.check;
    var stats = ledger.stats || {};
    var updated = ledger.ledger_updated_at ? ' · 账本更新于 ' + fmtDate(ledger.ledger_updated_at) : '';
    var draftNote = session.dirty ? '（按编辑区未保存的草稿核对）' : '';

    if (data.reason === 'facts_file_missing' || data.reason === 'facts_file_empty') {
      setFactsState(data.message || '还没有可用的事实底稿，暂时无法核对出处。', 'error');
      if (els.factsSync) els.factsSync.hidden = true;
      if (els.factsNote) els.factsNote.textContent = '事实核对只读「事实底稿.md」与当前在线简历；不会改动它们。';
      return;
    }

    if (!ledger.ready) {
      var msg = ledger.initialized
        ? '事实底稿或在线简历有更新，需要先同步事实账本，才能逐句核对。'
        : '事实账本还没建立，先同步事实账本，才能逐句核对。';
      setFactsState(msg + '点「同步账本」，只重建索引，不改简历。' + updated, 'busy');
      if (els.factsNote) els.factsNote.textContent = data.note || '';
      return;
    }

    // 「可用」不等于「适合写进简历」：业务判断 / 不写进简历的条目只作参考，单独计数。
    var usableResume = stats.usable_resume != null ? stats.usable_resume : 0;
    var referenceFacts = stats.not_for_resume != null ? stats.not_for_resume : 0;
    var base = '事实账本已就绪：' + usableResume + ' 条事实可用于简历';
    if (referenceFacts > 0) base += '；另有 ' + referenceFacts + ' 条参考项（不写进简历，只能参考）';
    base += updated + '。';
    if (data.reason === 'no_text' || data.reason === 'empty_text') {
      setFactsState(base + '编辑区还没有正文，先写点内容再核对。', 'ok');
      if (els.factsNote) els.factsNote.textContent = data.note || '';
      return;
    }
    if (!check || typeof check !== 'object') {
      setFactsState(base + '暂时没有核对结果，请稍后重试。', 'ok');
      return;
    }

    var summary = check.summary || {};
    var claims = Array.isArray(check.claims) ? check.claims : [];
    var total = Number(summary.total);
    if (!isFinite(total)) total = claims.length;

    if (total > 0) {
      FACT_SUMMARY_ROWS.forEach(function (row) {
        var n = Number(summary[row[0]] || 0);
        if (!n) return;
        var chip = document.createElement('span');
        chip.className = 'rv-fchip';
        chip.dataset.tone = row[2];
        chip.textContent = row[1] + ' ' + n;
        els.factsSummary.appendChild(chip);
      });
      var totalChip = document.createElement('span');
      totalChip.className = 'rv-fchip';
      totalChip.textContent = '共 ' + total + ' 句';
      els.factsSummary.appendChild(totalChip);
    }

    var needCheck = (Number(summary.unsupported) || 0) + (Number(summary.unverified) || 0);
    var partialCount = Number(summary.partial) || 0;
    var referenceClaims = Number(summary.reference) || 0;
    if (total > 0 && needCheck === 0 && partialCount === 0 && referenceClaims === 0) {
      setFactsState(base + '按本地字面核对，本版没有「待核对」或「未找到出处」的句子' + draftNote + '；仍请本人通读确认。', 'ok');
    } else if (needCheck > 0) {
      setFactsState(base + '有 ' + needCheck + ' 句需要你本人核对' +
        (referenceClaims > 0 ? '；另有 ' + referenceClaims + ' 句的依据被标为「业务判断 / 不写进简历」，只能作为参考，不能当作「有据」' : '') +
        draftNote + '。', 'busy');
    } else if (referenceClaims > 0) {
      var lead = (partialCount === 0
        ? '按本地字面核对，本版没有「待核对」或「未找到出处」的句子'
        : '共核对 ' + total + ' 句') + draftNote;
      setFactsState(base + lead + '；但其中 ' + referenceClaims +
        ' 句的依据被标为「业务判断 / 不写进简历」，只能作为参考，不能当作普通「有据」直接写进简历。', 'busy');
    } else {
      setFactsState(base + '共核对 ' + total + ' 句' + draftNote + '。', 'ok');
    }

    if (!claims.length) {
      var empty = document.createElement('p');
      empty.className = 'rv-facts-empty';
      empty.textContent = '当前正文里没有可逐句核对的陈述（可能只有标题或空行）。';
      els.factsList.appendChild(empty);
    } else {
      var frag = document.createDocumentFragment();
      claims.forEach(function (claim, index) {
        if (!claim) return;
        frag.appendChild(buildClaim(claim, index));
      });
      els.factsList.appendChild(frag);
    }

    var note = data.note || check.note || '';
    if (check.engine) note += (note ? ' ' : '') + '引擎：' + check.engine + '（本地规则）';
    if (check.checked_at) note += ' · 核对时间 ' + fmtDate(check.checked_at);
    if (els.factsNote) els.factsNote.textContent = note;
  }

  // ------------------------------------------------------------------ diff

  function addStat(cls, text) {
    var span = document.createElement('span');
    span.className = 'rv-stat ' + cls;
    span.textContent = text;
    els.diffStats.appendChild(span);
  }

  function renderDiff(st) {
    var diff = st.diff || {};
    var stats = diff.stats || {};
    els.diffStats.replaceChildren();
    addStat('rv-stat-add', '新增 ' + (stats.add || 0) + ' 行');
    addStat('rv-stat-del', '删除 ' + (stats.del || 0) + ' 行');
    addStat('rv-stat-mod', '修改 ' + (stats.replace || 0) + ' 处');
    addStat('rv-stat-same', '未变 ' + (stats.same || 0) + ' 行');
    els.diffMeta.textContent = '对比：' + (diff.from_label || '基准') + ' → ' + (diff.to_label || '当前');
    var changedBlocks = 0;
    (Array.isArray(diff.changes) ? diff.changes : []).forEach(function (change) {
      if (change && change.type && change.type !== 'same') changedBlocks += 1;
    });
    if (els.diffCount) els.diffCount.textContent = diff.has_current && changedBlocks ? String(changedBlocks) : '';

    var body = els.diffBody;
    body.replaceChildren();

    function empty(text) {
      var box = document.createElement('p');
      box.className = 'rv-diff-empty';
      box.textContent = text;
      body.appendChild(box);
    }

    if (!diff.has_current) {
      empty('尚未保存定制版。左侧目前显示在线简历底稿；保存第一份定制版后，这里会按块列出相对基准的新增、删除和修改。');
      return;
    }
    if (!diff.changed) {
      empty('当前版与在线简历基准一致，没有待审阅的改动。');
      return;
    }
    var changes = Array.isArray(diff.changes) ? diff.changes : [];
    if (!changes.length) {
      empty('没有可显示的改动块，请刷新页面后重试。');
      return;
    }
    var fragment = document.createDocumentFragment();
    changes.forEach(function (change) {
      if (!change || !change.type) return;
      var node = change.type === 'same' ? buildSameDelta(change) : buildChangedDelta(change);
      if (node) fragment.appendChild(node);
    });
    body.appendChild(fragment);
  }

  function countTextLines(text) {
    if (text === null || text === undefined) return 0;
    if (text === '') return 0;
    return String(text).split('\n').length;
  }

  function buildLines(text, kind) {
    var wrap = document.createElement('div');
    wrap.className = 'rv-delta-lines';
    var lines = String(text == null ? '' : text).split('\n');
    var markChar = kind === 'old' ? '−' : kind === 'new' ? '+' : ' ';
    lines.forEach(function (line) {
      var row = document.createElement('div');
      row.className = 'rv-delta-line is-' + kind;
      var mark = document.createElement('span');
      mark.className = 'rv-delta-mark';
      mark.setAttribute('aria-hidden', 'true');
      mark.textContent = markChar;
      var code = document.createElement('span');
      code.className = 'rv-delta-code';
      code.textContent = line === '' ? ' ' : line;
      row.appendChild(mark);
      row.appendChild(code);
      wrap.appendChild(row);
    });
    return wrap;
  }

  function buildDeltaPart(label, text, kind) {
    var part = document.createElement('div');
    part.className = 'rv-delta-part';
    var caption = document.createElement('div');
    caption.className = 'rv-delta-part-label';
    caption.textContent = label;
    part.appendChild(caption);
    part.appendChild(buildLines(text, kind));
    return part;
  }

  function buildChangedDelta(change) {
    var type = change.type;
    if (type !== 'add' && type !== 'del' && type !== 'replace') return null;
    var article = document.createElement('article');
    article.className = 'rv-delta rv-delta-' + type;
    article.dataset.changeId = change.id || '';

    var head = document.createElement('header');
    head.className = 'rv-delta-head';
    var sign = document.createElement('span');
    sign.className = 'rv-delta-sign';
    sign.setAttribute('aria-hidden', 'true');
    sign.textContent = type === 'add' ? '+' : type === 'del' ? '−' : '±';
    var label = document.createElement('span');
    label.className = 'rv-delta-label';
    label.textContent = change.label || (type === 'add' ? '新增' : type === 'del' ? '删除' : '修改');
    var count = document.createElement('span');
    count.className = 'rv-delta-count';
    if (type === 'add') count.textContent = '+' + countTextLines(change.new_text) + ' 行';
    else if (type === 'del') count.textContent = '−' + countTextLines(change.old_text) + ' 行';
    else count.textContent = countTextLines(change.old_text) + ' 行 → ' + countTextLines(change.new_text) + ' 行';
    head.appendChild(sign);
    head.appendChild(label);
    head.appendChild(count);

    if (change.rejectable) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn btn-small rv-reject-btn';
      button.dataset.reject = change.id || '';
      button.textContent = '撤回这处修改';
      button.title = '把这一块改回基准版本，并自动保存为新版本';
      button.disabled = session.busy || hasUnsaved();
      head.appendChild(button);
    }
    article.appendChild(head);

    var body = document.createElement('div');
    body.className = 'rv-delta-body';
    if (type === 'add') {
      body.appendChild(buildLines(change.new_text, 'new'));
    } else if (type === 'del') {
      body.appendChild(buildLines(change.old_text, 'old'));
    } else {
      body.appendChild(buildDeltaPart('改前 · 基准', change.old_text, 'old'));
      body.appendChild(buildDeltaPart('改后 · 当前', change.new_text, 'new'));
    }
    article.appendChild(body);
    return article;
  }

  function buildSameDelta(change) {
    var details = document.createElement('details');
    details.className = 'rv-delta rv-delta-same';
    var summary = document.createElement('summary');
    summary.textContent = '未变更 ' + (change.line_count != null ? change.line_count : countTextLines(change.text)) + ' 行';
    details.appendChild(summary);
    var body = document.createElement('div');
    body.className = 'rv-delta-body';
    body.appendChild(buildLines(change.text, 'same'));
    details.appendChild(body);
    return details;
  }

  // ------------------------------------------------------------------ 版本历史

  function renderVersions(st) {
    var versions = Array.isArray(st.versions) ? st.versions : [];
    els.versionCount.textContent = versions.length ? '共 ' + versions.length + ' 个版本' : '暂无版本';
    els.versions.replaceChildren();
    if (!versions.length) {
      var empty = document.createElement('li');
      empty.className = 'rv-hint';
      empty.textContent = '还没有版本记录。';
      els.versions.appendChild(empty);
      return;
    }
    versions.forEach(function (version) {
      if (!version) return;
      var li = document.createElement('li');
      li.className = 'rv-version' + (version.is_current ? ' is-current' : '');
      var main = document.createElement('div');
      main.className = 'rv-version-main';

      var head = document.createElement('div');
      head.className = 'rv-version-head';
      var vid = document.createElement('span');
      vid.className = 'rv-version-id';
      vid.textContent = version.id || '';
      var label = document.createElement('span');
      label.className = 'rv-version-label';
      label.textContent = version.label || '未命名版本';
      head.appendChild(vid);
      head.appendChild(label);
      if (version.is_current) {
        var current = document.createElement('span');
        current.className = 'rv-version-badge badge-current';
        current.textContent = '当前';
        head.appendChild(current);
      }
      if (version.is_base) {
        var base = document.createElement('span');
        base.className = 'rv-version-badge badge-base';
        base.textContent = '基准';
        head.appendChild(base);
      }

      var meta = document.createElement('div');
      meta.className = 'rv-version-meta';
      var metaParts = [version.source_label || version.source || '版本'];
      if (version.created_at) metaParts.push(fmtDate(version.created_at));
      if (version.chars != null) metaParts.push(version.chars + ' 字');
      if (version.model) metaParts.push('模型 ' + version.model);
      meta.textContent = metaParts.join(' · ');
      main.appendChild(head);
      main.appendChild(meta);

      if (version.note) {
        var note = document.createElement('p');
        note.className = 'rv-version-note';
        note.textContent = '备注：' + version.note;
        main.appendChild(note);
      }
      if (version.preview) {
        var preview = document.createElement('p');
        preview.className = 'rv-version-preview';
        preview.textContent = '正文：' + String(version.preview).replace(/\s+/g, ' ');
        preview.title = version.preview;
        main.appendChild(preview);
      }

      var side = document.createElement('div');
      side.className = 'rv-version-side';
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn btn-small rv-version-restore';
      button.dataset.vid = version.id || '';
      button.dataset.current = version.is_current ? '1' : '0';
      button.textContent = version.is_current ? '当前版本' : '以此版本恢复';
      if (version.is_current) button.title = '这是当前生效的版本';
      else button.title = '把 ' + (version.id || '这个版本') + ' 设为当前定制版，可随时再换回';
      button.disabled = version.is_current || session.busy || hasUnsaved();
      side.appendChild(button);

      li.appendChild(main);
      li.appendChild(side);
      els.versions.appendChild(li);
    });
  }

  async function restoreVersion(vid) {
    if (!hasState() || session.busy || hasUnsaved() || !vid) return;
    var jobId = session.state.job_id;
    session.busy = true;
    syncControls();
    try {
      await flushSettings();
      var data = await postJSON('/api/review/restore', { job: jobId, vid: vid });
      applyState(requireState(data));
      showToast('已恢复到 ' + vid + '，并设为当前定制版。');
    } catch (err) {
      session.busy = false;
      syncControls();
      showToast('恢复失败：' + err.message, true);
    }
  }

  // ------------------------------------------------------------------ PDF

  function setSettingsStatus(text, tone) {
    [els.settingsStatus, els.exportStatus].forEach(function (el) {
      if (!el) return;
      el.textContent = text || '';
      if (tone) el.dataset.tone = tone;
      else el.removeAttribute('data-tone');
    });
  }

  // 导出按钮文字随 PDF 是否过期切换：过期时明确写「重新导出 PDF」。
  function updateExportLabel() {
    if (!els.exportBtn) return;
    var pdf = (session.state && session.state.pdf) || session.pdf || {};
    var stale = !!(pdf.exists && (pdf.stale === true || session.settingsTouched || session.dirty));
    els.exportBtn.textContent = stale ? '重新导出 PDF' : '导出 PDF';
  }

  // 旧 PDF 过期提示。服务端在每次 /api/review/state 里都会用导出记录重新判定 stale，
  // 所以刷新页面、换模板后重新打开，旧 PDF 仍然会被明确标为旧版；这里的本地条件只是
  // 补上「刚改了版式 / 草稿还没保存」的即时提示，不承担跨刷新的判断。
  function renderStaleNote() {
    if (!els.staleNote) return;
    var pdf = session.state && session.state.pdf ? session.state.pdf : null;
    var exists = !!(pdf && pdf.exists);
    var reasons = [];
    if (exists && Array.isArray(pdf.stale_reasons)) {
      pdf.stale_reasons.forEach(function (item) { if (item) reasons.push(String(item)); });
    }
    if (exists && session.settingsTouched) {
      reasons.push(session.photoTouched ? '照片显示刚刚调整，尚未重新导出' : '模板或版式刚刚调整，尚未重新导出');
    }
    if (exists && session.dirty) reasons.push('编辑区有未保存的修改，尚未保存并重新导出');
    var stale = exists && (pdf.stale === true || session.settingsTouched || session.dirty);
    if (!stale) {
      els.staleNote.hidden = true;
      if (els.staleText) els.staleText.textContent = '';
      updateExportLabel();
      return;
    }
    var lead = [];
    if (pdf.exported_template_name) lead.push('导出时版式「' + pdf.exported_template_name + '」');
    if (pdf.exported_at) lead.push('导出于 ' + fmtDate(pdf.exported_at));
    var text = lead.length ? lead.join(' · ') + '。' : '';
    if (reasons.length) text += reasons.join('；') + '。';
    else text += '无法确认这份 PDF 是否仍与当前一致；请重新导出后再投递。';
    text += ' 旧 PDF 仍保留，可点下方链接查看；确认前请不要把它当作最新版投递。';
    if (els.staleText) els.staleText.textContent = text;
    els.staleNote.hidden = false;
    updateExportLabel();
  }

  function renderPdf(st) {
    session.pdf = st && st.pdf ? st.pdf : { exists: false };
    renderPdfLink();
    renderStaleNote();
    var stale = !!(session.pdf && session.pdf.exists && session.pdf.stale === true);
    els.exportHint.textContent = st && st.has_custom_resume
      ? (stale
        ? '当前这份 PDF 与现在的正文或版式不一致（见上方原因）；请重新导出后再投递。'
        : 'PDF 导出的是已保存的当前版；更改文字或版式后请重新导出。')
      : '先保存一份定制版简历，再导出 PDF。';
  }

  function renderPdfLink() {
    var pdf = session.pdf || {};
    if (pdf.exists && typeof pdf.url === 'string' && pdf.url.indexOf('/api/file/') === 0) {
      var tag = '';
      if (pdf.stale === true) tag = '旧版' + (pdf.source_unknown === true ? ' · 来源未知' : '') + ' · ';
      els.pdfLink.hidden = false;
      els.pdfLink.href = pdf.url;
      els.pdfLink.textContent = '打开已导出的 PDF（' + tag + (pdf.name || 'resume.pdf') + '）↗';
      els.pdfLink.title = pdf.updated_at ? '导出时间：' + fmtDate(pdf.updated_at) : '';
    } else {
      els.pdfLink.hidden = true;
      els.pdfLink.removeAttribute('href');
      els.pdfLink.textContent = '';
      els.pdfLink.removeAttribute('title');
    }
    updateExportLabel();
  }

  async function exportPdf() {
    if (!hasState() || session.busy || session.dirty) return;
    if (!session.state.has_custom_resume) {
      setSettingsStatus('请先保存一份定制版简历，再导出 PDF。', 'error');
      return;
    }
    var jobId = session.state.job_id;
    var sentShowPhoto = !!session.ui.showPhoto;
    session.busy = true;
    syncControls();
    els.exportBtn.textContent = '正在导出 PDF…';
    setSettingsStatus('正在调用本机 Chrome 生成 PDF，通常需要几秒钟…', 'busy');
    try {
      await flushSettings();
      var data = await postJSON('/api/review/export', {
        job: jobId,
        template: session.ui.template,
        options: cloneOptions(session.ui.options),
        show_photo: sentShowPhoto
      });
      var pdf = (data.state && data.state.pdf) || data.result || { exists: false };
      if (!pdf.exists && data.result && data.result.url) pdf = data.result;
      session.pdf = pdf;
      if (session.state) session.state.pdf = pdf;
      session.server.show_photo = sentShowPhoto;
      if (session.state && session.state.settings) session.state.settings.show_photo = sentShowPhoto;
      session.settingsTouched = false;
      session.photoTouched = false;
      renderPdfLink();
      renderStaleNote();
      renderPhoto();
      if (pdf && pdf.exists !== false) {
        els.exportHint.textContent = 'PDF 导出的是已保存的当前版；更改文字或版式后请重新导出。';
        setSettingsStatus('PDF 已导出：' + (pdf.name || 'resume.pdf') + (pdf.updated_at ? ' · ' + fmtDate(pdf.updated_at) : ''), 'ok');
        showToast('PDF 已导出，可点击「打开已导出的 PDF」查看。');
      } else {
        setSettingsStatus('导出已完成，但没有找到 PDF 文件，请检查本机 Chrome 是否可用后重试。', 'error');
      }
    } catch (err) {
      setSettingsStatus('PDF 导出失败：' + err.message, 'error');
      showToast('PDF 导出失败：' + err.message, true);
    } finally {
      session.busy = false;
      syncControls();
      updateExportLabel();
    }
  }

  // ------------------------------------------------------------------ 编辑 / 保存 / 撤回

  function updateDirty() {
    if (!hasState()) {
      session.dirty = false;
      session.metaDirty = false;
      syncControls();
      return;
    }
    session.dirty = els.markdown.value !== session.savedText;
    session.metaDirty = metaDirtyFrom(els.label.value, els.note.value);
    syncControls();
    renderStaleNote();
  }

  function onTextInput() {
    if (!hasState()) return;
    setSaveStatus('', '');
    updateDirty();
    if (session.metaDirty && !session.dirty) setSaveStatus(META_ONLY_HINT, '');
    schedulePreview(160);
    scheduleCheck(450);
    // 逐句核对跟着草稿走：停顿 0.8 秒后按未保存的正文重新比对（服务端只读，不写账本）。
    scheduleFacts(800);
  }

  function onMetaInput() {
    if (!hasState()) return;
    setSaveStatus('', '');
    updateDirty();
    if (session.metaDirty && !session.dirty) setSaveStatus(META_ONLY_HINT, '');
  }

  function setSaveStatus(text, tone) {
    els.saveStatus.textContent = text || '';
    if (tone) els.saveStatus.dataset.tone = tone;
    else els.saveStatus.removeAttribute('data-tone');
  }

  async function saveNewVersion() {
    if (!hasState() || session.busy) return;
    var text = els.markdown.value;
    if (!text.trim()) {
      setSaveStatus('简历内容为空，未保存。', 'error');
      els.markdown.focus();
      return;
    }
    var label = els.label.value.trim();
    var note = els.note.value.trim();
    if (!session.dirty || comparableText(text) === comparableText(session.savedText)) {
      // 版本备注/编辑说明是版本记录的元数据，只在生成新版本时写入；同文复用旧版本时会被忽略。
      setSaveStatus('正文与当前版本一致（或仅有末尾换行或换行符格式差异），不会生成新版本；' +
        (label || note ? '版本备注和编辑说明只随新版本保存，请先修改正文再保存。' : '请先修改正文再保存。'), 'error');
      return;
    }
    var jobId = session.state.job_id;
    var hadMeta = !!(label || note);
    session.busy = true;
    syncControls();
    setSaveStatus('正在保存…', '');
    try {
      await flushSettings();
      var data = await postJSON('/api/review/save', {
        job: jobId,
        text: text,
        label: label,
        note: note
      });
      var result = data.result || {};
      applyState(requireState(data));
      var current = session.state.current_version;
      var message;
      var warn = false;
      if (result.reused) {
        message = '内容与已有版本一致，已复用' + (current ? ' ' + current.id : '现有版本') + '，未新增版本。';
        if (hadMeta) {
          // 服务端复用旧版本时会忽略 label/note；把输入保留回来，避免备注被静默清空。
          els.label.value = label;
          els.note.value = note;
          updateDirty();
          message += ' 版本备注和编辑说明只随新版本保存，本次没有保存，已保留在输入框里。';
          warn = true;
        }
      } else {
        message = '已保存为' + (current ? ' ' + current.id : '新版本') + '，并设为当前成品。';
      }
      setSaveStatus(message, warn ? 'error' : 'ok');
      showToast(message, warn);
    } catch (err) {
      session.busy = false;
      syncControls();
      setSaveStatus('保存失败：' + err.message, 'error');
      showToast('保存失败：' + err.message, true);
    }
  }

  function discardChanges() {
    if (!hasState() || session.busy || !hasUnsaved()) return;
    var parts = [];
    if (session.dirty) parts.push('正文修改');
    if (session.metaDirty) parts.push('版本备注/编辑说明');
    if (!window.confirm('确定放弃未保存的' + parts.join('和') + '吗？放弃后不能撤销。')) return;
    var hadBody = session.dirty;
    els.markdown.value = session.savedText;
    els.label.value = '';
    els.note.value = '';
    setSaveStatus(hadBody ? '已放弃未保存的正文修改。' : '已放弃未保存的版本备注/编辑说明。', '');
    updateDirty();
    if (hadBody) {
      schedulePreview(0);
      scheduleCheck(0);
      scheduleFacts(0);
    }
  }

  async function rejectChange(changeId) {
    if (!hasState() || session.busy || hasUnsaved() || !changeId) return;
    var jobId = session.state.job_id;
    session.busy = true;
    syncControls();
    try {
      await flushSettings();
      var data = await postJSON('/api/review/reject', { job: jobId, change_id: changeId });
      applyState(requireState(data));
      var current = session.state.current_version;
      showToast('已把这一块改回基准' + (current ? '，当前版本 ' + current.id : '') + '；可在版本历史里恢复。');
    } catch (err) {
      session.busy = false;
      syncControls();
      showToast('撤回失败：' + err.message, true);
    }
  }

  // ------------------------------------------------------------------ 控件状态

  function syncControls() {
    var st = session.state;
    var busy = !!(session.busy || session.loading);
    var visible = !!(st && st.job_found !== false && !session.loading);
    els.job.disabled = busy || session.jobs.length === 0;
    if (els.factsSync) els.factsSync.disabled = busy || !!session.factsBusy;
    if (els.photoToggle) els.photoToggle.disabled = busy || !visible || !(session.photo && session.photo.available);
    if (!visible) {
      if (els.dirtyHint) els.dirtyHint.hidden = true;
      return;
    }
    var unsaved = hasUnsaved();
    var controls = [els.resetStyle, els.accent, els.accentHex, els.font, els.leading, els.letterSpacing, els.paragraphGap, els.margin, els.pageSize, els.keywords, els.label, els.note];
    controls.forEach(function (control) { if (control) control.disabled = busy; });
    Array.prototype.forEach.call(els.templates.querySelectorAll('.rv-tpl-card'), function (button) {
      button.disabled = busy;
    });
    els.markdown.readOnly = busy;
    els.save.disabled = busy || !session.dirty;
    els.discard.disabled = busy || !unsaved;
    els.exportBtn.disabled = busy || session.dirty || !st.has_custom_resume;
    var rejectButtons = els.diffBody.querySelectorAll('.rv-reject-btn');
    Array.prototype.forEach.call(rejectButtons, function (button) {
      button.disabled = busy || unsaved;
    });
    var restoreButtons = els.versions.querySelectorAll('.rv-version-restore');
    Array.prototype.forEach.call(restoreButtons, function (button) {
      button.disabled = busy || unsaved || button.dataset.current === '1';
    });

    if (session.dirty) els.editorStatus.textContent = '有未保存修改';
    else if (session.metaDirty) els.editorStatus.textContent = '备注尚未保存';
    else els.editorStatus.textContent = '与当前版本一致';
    els.editorStatus.dataset.dirty = unsaved ? 'true' : 'false';
    els.draftTag.hidden = !session.dirty;
    if (els.editDot) els.editDot.hidden = !unsaved;
    if (els.dirtyHint) {
      els.dirtyHint.hidden = !unsaved;
      els.dirtyHint.textContent = session.metaDirty && !session.dirty ? META_DIRTY_HINT : DIRTY_HINT_TEXT;
    }
  }

  // ------------------------------------------------------------------ 事件

  function onBeforeUnload(event) {
    if (!hasUnsaved()) return undefined;
    event.preventDefault();
    event.returnValue = '';
    return '';
  }

  function bindEvents() {
    window.addEventListener('beforeunload', onBeforeUnload);
    els.job.addEventListener('change', onJobChange);
    els.retry.addEventListener('click', retryLoad);
    els.templates.addEventListener('click', function (event) {
      var button = closestFrom(event.target, '.rv-tpl-card');
      if (!button || button.disabled || session.busy) return;
      selectTemplate(button.dataset.tpl || '');
    });
    els.resetStyle.addEventListener('click', resetStyleDefaults);
    if (els.photoToggle) els.photoToggle.addEventListener('change', onPhotoToggle);
    if (els.photoThumb) {
      els.photoThumb.addEventListener('error', function () {
        if (els.photoThumbWrap) els.photoThumbWrap.hidden = true;
        if (els.photoStatus) els.photoStatus.textContent = '照片缩略图没能载入；若预览里也没有照片，请刷新页面或到「在线简历底稿库」重新上传。';
      });
    }
    els.accent.addEventListener('input', onAccentColorPick);
    els.accentHex.addEventListener('input', onAccentHexInput);
    els.accentHex.addEventListener('blur', normalizeAccentHex);
    els.accentHex.addEventListener('change', normalizeAccentHex);
    els.swatches.addEventListener('click', function (event) {
      var swatch = closestFrom(event.target, '.rv-swatch');
      if (!swatch || !hasState() || session.busy) return;
      applyAccentValue(swatch.dataset.color || '');
    });

    VIEWS.forEach(function (name) {
      var cap = name.charAt(0).toUpperCase() + name.slice(1);
      var tab = els['view' + cap];
      if (tab) tab.addEventListener('click', function () { setView(name); });
    });

    if (els.hlToggle) {
      els.hlToggle.addEventListener('click', function () {
        if (!hasState() || session.busy) return;
        session.highlight = !session.highlight;
        els.hlToggle.setAttribute('aria-pressed', session.highlight ? 'true' : 'false');
        els.hlToggle.textContent = session.highlight ? '关键词高亮' : '高亮已关';
        showToast(session.highlight ? '预览已开启关键词高亮。' : '预览已关闭关键词高亮（预检的关键词覆盖仍照常计算）。');
        requestPreview();
      });
    }
    if (els.zoomOut) els.zoomOut.addEventListener('click', function () { stepZoom(-0.1); });
    if (els.zoomIn) els.zoomIn.addEventListener('click', function () { stepZoom(0.1); });
    if (els.zoomFit) els.zoomFit.addEventListener('click', function () { fitWidth(); });
    if (els.frame && typeof els.frame.addEventListener === 'function') {
      els.frame.addEventListener('load', function () { applyZoom(); });
    }
    if (els.factsSync) {
      els.factsSync.addEventListener('click', function () {
        if (!hasState() || session.factsBusy || session.busy) return;
        loadFacts(true);
      });
    }
    window.addEventListener('resize', function () {
      if (session.state && session.view === 'preview' && session.zoomMode === 'fit') applyZoom();
    });

    els.font.addEventListener('input', function () {
      if (!hasState() || session.busy) return;
      var value = parseFloat(els.font.value);
      if (!isFinite(value)) return;
      session.ui.options.font_size = value;
      els.fontOut.textContent = value.toFixed(1) + ' pt';
      onSettingsChanged();
    });
    els.leading.addEventListener('input', function () {
      if (!hasState() || session.busy) return;
      var value = parseFloat(els.leading.value);
      if (!isFinite(value)) return;
      session.ui.options.line_height = value;
      els.leadingOut.textContent = value.toFixed(2);
      onSettingsChanged();
    });
    els.margin.addEventListener('input', function () {
      if (!hasState() || session.busy) return;
      var value = parseFloat(els.margin.value);
      if (!isFinite(value)) return;
      session.ui.options.margin = value;
      els.marginOut.textContent = fmtNum(value) + ' mm';
      onSettingsChanged();
    });
    els.pageSize.addEventListener('change', function () {
      if (!hasState() || session.busy) return;
      if (els.pageSize.value !== 'A4' && els.pageSize.value !== 'Letter') return;
      session.ui.options.page_size = els.pageSize.value;
      onSettingsChanged();
    });
    if (els.letterSpacing) {
      els.letterSpacing.addEventListener('input', function () {
        if (!hasState() || session.busy) return;
        var value = parseFloat(els.letterSpacing.value);
        if (!isFinite(value)) return;
        session.ui.options.letter_spacing = value;
        els.letterSpacingOut.textContent = value.toFixed(2) + ' em';
        onSettingsChanged();
      });
    }
    if (els.paragraphGap) {
      els.paragraphGap.addEventListener('input', function () {
        if (!hasState() || session.busy) return;
        var value = parseFloat(els.paragraphGap.value);
        if (!isFinite(value)) return;
        session.ui.options.paragraph_gap = value;
        els.paragraphGapOut.textContent = fmtNum(value) + ' pt';
        onSettingsChanged();
      });
    }

    els.exportBtn.addEventListener('click', exportPdf);
    els.checkState.addEventListener('click', function () {
      if (els.checkState.dataset.retry === '1' && !session.busy) scheduleCheck(0);
    });
    els.checkState.addEventListener('keydown', function (event) {
      if (els.checkState.dataset.retry === '1' && !session.busy && (event.key === 'Enter' || event.key === ' ')) {
        event.preventDefault();
        scheduleCheck(0);
      }
    });
    els.keywords.addEventListener('input', function () {
      if (!hasState() || session.busy) return;
      session.ui.keywordsText = els.keywords.value;
      session.keywordsEdited = true;
      session.settingsRev += 1;
      updateKeywordHint();
      schedulePreview(160);
      scheduleCheck(380);
      scheduleSettingsSave(800);
    });

    els.markdown.addEventListener('input', onTextInput);
    els.markdown.addEventListener('keydown', function (event) {
      if ((event.ctrlKey || event.metaKey) && (event.key === 's' || event.key === 'S')) {
        event.preventDefault();
        if (!els.save.disabled) saveNewVersion();
      }
    });
    els.label.addEventListener('input', onMetaInput);
    els.note.addEventListener('input', onMetaInput);
    els.save.addEventListener('click', saveNewVersion);
    els.discard.addEventListener('click', discardChanges);

    els.diffBody.addEventListener('click', function (event) {
      var button = closestFrom(event.target, '.rv-reject-btn');
      if (!button || button.disabled || !hasState() || session.busy) return;
      if (hasUnsaved()) {
        showToast('请先保存或放弃编辑区的未保存修改，再撤回改动。', true);
        return;
      }
      var id = button.dataset.reject || '';
      if (id) rejectChange(id);
    });

    els.versions.addEventListener('click', function (event) {
      var button = closestFrom(event.target, '.rv-version-restore');
      if (!button || button.disabled || !hasState() || session.busy) return;
      if (hasUnsaved()) {
        showToast('请先保存或放弃编辑区的未保存修改，再恢复版本。', true);
        return;
      }
      var vid = button.dataset.vid || '';
      if (vid) restoreVersion(vid);
    });
  }

  async function init() {
    bindEvents();
    setView('preview');
    await loadToken();
    await bootstrap();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
