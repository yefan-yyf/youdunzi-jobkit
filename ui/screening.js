/* 求职工作台 · AI 批量初筛（无依赖） */
(function () {
  'use strict';

  const $ = (sel) => document.querySelector(sel);
  const GRADES = ['推荐', '可看', '跳过'];
  const state = {
    token: '', configured: false, model: '', maxLoads: 20,
    tabs: [], browserRunning: false, runs: [], run: null,
    filter: '全部', busy: false, timer: null, tabsBusy: false, deepBusy: false,
  };

  const esc = (value) =>
    String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => (
      { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
    ));

  function toast(msg, ms) {
    const el = $('#toast');
    if (!el) return;
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => el.classList.remove('show'), ms || 2400);
  }

  async function jget(path) {
    const res = await fetch(path);
    let data = null;
    try { data = await res.json(); } catch (err) { /* ignore */ }
    if (!res.ok || !data || data.ok === false) {
      throw new Error((data && data.error) || ('请求失败（HTTP ' + res.status + '）'));
    }
    return data;
  }

  async function jpost(path, payload) {
    const res = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': state.token || '' },
      body: JSON.stringify(payload || {}),
    });
    let data = null;
    try { data = await res.json(); } catch (err) { /* ignore */ }
    if (!res.ok || !data || data.ok === false) {
      throw new Error((data && data.error) || ('请求失败（HTTP ' + res.status + '）'));
    }
    return data;
  }

  function fmtTime(s) {
    if (!s) return '';
    const d = new Date(s);
    if (isNaN(d.getTime())) return String(s).slice(5, 16).replace('T', ' ');
    const p = (n) => String(n).padStart(2, '0');
    return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  function hostOf(url) {
    try { return new URL(url).hostname.replace(/^www\./, ''); } catch (err) { return ''; }
  }

  function runCounts(run) {
    const c = { '推荐': 0, '可看': 0, '跳过': 0, '未判断': 0 };
    (run && run.items || []).forEach((it) => {
      if (GRADES.indexOf(it.grade) >= 0) c[it.grade] += 1; else c['未判断'] += 1;
    });
    return c;
  }

  function statusName(s) {
    return { running: '进行中', done: '完成', partial: '部分完成', error: '中断' }[s] || s || '';
  }

  function renderTabs() {
    const sel = $('#screen-tab');
    if (!sel) return;
    const old = sel.value;
    const tabs = (state.tabs || []).filter((t) => (t.url || '').indexOf(location.origin) !== 0);
    state.externalTabs = tabs;
    sel.innerHTML = '';
    if (!tabs.length) {
      const o = document.createElement('option');
      o.value = '';
      o.textContent = state.browserRunning ? '还没有外部标签页 — 先打开招聘搜索页' : '受控浏览器还没启动';
      sel.appendChild(o);
      sel.disabled = true;
      return;
    }
    sel.disabled = false;
    tabs.forEach((t) => {
      const o = document.createElement('option');
      o.value = t.id;
      let title = String(t.title || '（无标题）').replace(/\s+/g, ' ').slice(0, 42);
      o.textContent = hostOf(t.url) + ' · ' + title;
      if (old && old === t.id) o.selected = true;
      sel.appendChild(o);
    });
    if (!old || !tabs.some((t) => t.id === old)) {
      const search = tabs.find((t) => {
        const u = String(t.url || '');
        const boss = /^https?:\/\/(?:[^/]+\.)?zhipin\.com\/web\/geek\/jobs?(?:[/?#]|$)/i.test(u);
        return boss || /liepin\.com\/zhaopin|zhaopin\.com|51job\.com/.test(u);
      });
      if (search) sel.value = search.id;
    }
  }

  function renderCallout() {
    const box = $('#screen-callout');
    if (!box) return;
    let html = '';
    if (!state.configured) {
      html = '<span>还没有配置 AI 模型。先到「AI 设置」填 Base URL 和模型 ID，并测试连接，再回来做批量初筛。</span>' +
        '<a href="/ai">去 AI 设置 →</a>';
    } else if (!state.browserRunning) {
      html = '<span>受控浏览器还没启动。先到「招聘平台登录」启动 Chrome 并登录，再打开搜索结果列表。</span>' +
        '<a href="/browser">去招聘平台登录 →</a>';
    } else if (!(state.externalTabs || []).length) {
      html = '<span>受控 Chrome 里还没有外部标签页。登录后打开招聘网站的搜索结果列表页，再点「刷新标签页」。</span>' +
        '<a href="/browser">去招聘平台登录 →</a>';
    }
    if (!html) { box.hidden = true; box.innerHTML = ''; return; }
    box.innerHTML = html;
    box.hidden = false;
  }

  function startButtonState() {
    const btn = $('#screen-start-btn');
    if (!btn) return;
    const running = !!(state.run && state.run.status === 'running');
    const hasTabs = !!(state.externalTabs && state.externalTabs.length);
    const disabled = state.busy || running || !state.configured || !hasTabs;
    btn.disabled = disabled;
    btn.textContent = state.busy ? '正在发起…' : (running ? 'AI 初筛进行中…' : '开始 AI 初筛');
  }

  function renderProgress() {
    const section = $('#screen-progress');
    const run = state.run;
    if (!run) { section.hidden = true; return; }
    section.hidden = false;
    const total = (run.items || []).length;
    const graded = run.graded || 0;
    const st = run.status || 'running';
    $('#screen-phase').textContent = run.phase || (st === 'running' ? '正在处理…' : statusName(st));
    $('#screen-status-pill').textContent = statusName(st);
    $('#screen-status-pill').setAttribute('data-status', st === 'done' ? '已评估' : (st === 'error' ? '已拒' : '面试中'));
    $('#screen-run-meta').textContent = '模型 ' + (run.model || '—') + ' · ' + fmtTime(run.created_at) +
      ' · 目标再加载 ' + (run.loads_requested || 0) + ' 批';
    let pct = 0;
    if (st === 'done' || st === 'partial') pct = total ? Math.round(graded / total * 100) : 100;
    else if (st === 'error') pct = total ? Math.round(graded / total * 100) : 0;
    else pct = total ? Math.max(6, Math.round(graded / total * 100)) : 6;
    $('#screen-bar-fill').style.width = pct + '%';
    $('#screen-stat-found').textContent = '发现 ' + total + ' 条';
    $('#screen-stat-graded').textContent = '已判断 ' + graded + ' 条';
    $('#screen-stat-loads').textContent = '已加载 ' + (run.loads_done || 0) + ' 批';
    const note = $('#screen-run-note');
    if (run.note) { note.hidden = false; note.textContent = run.note; } else { note.hidden = true; }
    const err = $('#screen-run-error');
    if (run.error) { err.hidden = false; err.textContent = run.error; } else { err.hidden = true; }
  }

  function sortedItems() {
    const rank = { '推荐': 0, '可看': 1, '跳过': 2, '': 3 };
    return (state.run && state.run.items || []).slice().sort((a, b) => {
      const ra = rank[a.grade] === undefined ? 3 : rank[a.grade];
      const rb = rank[b.grade] === undefined ? 3 : rank[b.grade];
      if (ra !== rb) return ra - rb;
      return (b.fit == null ? -1 : b.fit) - (a.fit == null ? -1 : a.fit);
    });
  }

  function itemHtml(it) {
    const grade = GRADES.indexOf(it.grade) >= 0 ? it.grade : '未判断';
    const salary = it.salary ? it.salary : (it.salary_note ? '薪资未解析' : '薪资未写');
    const meta = [it.company || '公司未写', it.location || '地点未写', salary].join(' · ');
    const tags = (it.tags || []).slice(0, 8).map((t) => '<span class="screen-tag">' + esc(t) + '</span>').join('');
    const linked = it.job_id
      ? '<a class="btn btn-small btn-primary" href="/job/' + encodeURIComponent(it.job_id) + '">去岗位详情 →</a>'
      : '<button class="btn btn-small btn-primary" type="button" data-screen-import="' + esc(it.id) + '">入库为岗位</button>';
    const openBtn = it.url
      ? '<button class="btn btn-small" type="button" data-screen-open="' + esc(it.url) + '">在受控 Chrome 打开</button>'
      : '';
    return '<article class="screen-item">' +
      '<div class="screen-item-top">' +
        '<div class="screen-item-main">' +
          '<h3>' + (it.url ? '<a href="#" data-screen-open="' + esc(it.url) + '">' + esc(it.title || '未命名岗位') + '</a>' : esc(it.title || '未命名岗位')) + '</h3>' +
          '<div class="screen-item-meta">' + esc(meta) + '</div>' +
          '<div class="screen-item-headline"><span class="screen-grade" data-grade="' + grade + '">' + grade + '</span>' +
            (it.fit != null ? '<span class="hint">匹配度 ' + esc(it.fit) + ' / 100</span>' : '') +
          '</div>' +
          '<p class="screen-reason">' + esc(it.reason || 'AI 没有给出理由。') + '</p>' +
          (it.deep_state === 'done'
            ? '<p class="screen-deep-note">完整 JD 复评' +
              (it.deep_jd_chars ? ' · ' + esc(it.deep_jd_chars) + ' 字 JD' : '') +
              (it.deep_risk ? ' · 风险：' + esc(it.deep_risk) : '') + '</p>'
            : (it.deep_state === 'failed'
              ? '<p class="screen-deep-note is-bad">完整 JD 复评失败：' + esc(it.deep_error || '见记录') + '</p>'
              : '')) +
          (tags ? '<div class="screen-tags">' + tags + '</div>' : '') +
          '<p class="screen-snippet">' + esc(String(it.snippet || '').slice(0, 320)) + '</p>' +
        '</div>' +
        '<div class="screen-item-score"><b>' + (it.fit == null ? '—' : esc(it.fit)) + '</b><small>初筛匹配</small></div>' +
      '</div>' +
      '<div class="screen-item-actions">' + openBtn + linked +
        '<span class="note">' + (it.deep_state === 'done' ? '已看完整 JD 并复评' : '初筛仅看列表卡片，不是完整 JD 评估') + '</span>' +
      '</div>' +
    '</article>';
  }

  function renderResult() {
    const section = $('#screen-result');
    const run = state.run;
    if (!run || !(run.items || []).length) { section.hidden = true; return; }
    section.hidden = false;
    const counts = runCounts(run);
    $('#screen-result-meta').textContent = (run.tab && run.tab.title ? run.tab.title.slice(0, 40) : '') +
      ' · ' + fmtTime(run.created_at);
    $('#screen-counts').innerHTML = ['推荐', '可看', '跳过', '未判断'].map((g) =>
      '<span class="screen-count">' + g + ' <b>' + counts[g] + '</b></span>').join('');
    renderDeepBar();
    const filters = ['全部'].concat(GRADES).concat(['未判断']);
    $('#screen-filters').innerHTML = filters.map((f) => {
      const n = f === '全部' ? (run.items || []).length : counts[f];
      return '<button type="button" role="tab" class="screen-filter' + (state.filter === f ? ' is-on' : '') +
        '" data-screen-filter="' + f + '" aria-selected="' + (state.filter === f ? 'true' : 'false') + '">' +
        f + ' <span class="hint">' + n + '</span></button>';
    }).join('');
    let items = sortedItems();
    if (state.filter !== '全部') {
      items = items.filter((it) => (GRADES.indexOf(it.grade) >= 0 ? it.grade : '未判断') === state.filter);
    }
    $('#screen-items').innerHTML = items.length
      ? items.map(itemHtml).join('')
      : '<div class="placeholder">这个分组里没有岗位。</div>';
  }

  function renderRuns() {
    const box = $('#screen-runs');
    if (!box) return;
    if (!(state.runs || []).length) {
      box.innerHTML = '<div class="placeholder">还没有初筛记录。</div>';
      return;
    }
    box.innerHTML = state.runs.map((r) => {
      const on = state.run && state.run.id === r.id;
      const c = r.counts || {};
      const tab = (r.tab && r.tab.title ? r.tab.title.slice(0, 36) : '招聘列表');
      return '<button type="button" class="screen-run-row' + (on ? ' is-on' : '') + '" data-screen-run="' + esc(r.id) + '">' +
        '<span class="screen-run-main"><b>' + esc(tab) + '</b>' +
        '<span>' + fmtTime(r.created_at) + ' · ' + (r.total || 0) + ' 条 · 推荐 ' + (c['推荐'] || 0) +
        ' · 可看 ' + (c['可看'] || 0) + ' · 跳过 ' + (c['跳过'] || 0) + '</span></span>' +
        '<span class="screen-run-side"><span class="screen-run-status" data-status="' + esc(r.status) + '">' +
        statusName(r.status) + '</span></span></button>';
    }).join('');
  }

  function renderAll() {
    renderTabs();
    renderCallout();
    renderProgress();
    renderResult();
    renderRuns();
    startButtonState();
    const st = $('#screen-ai-state');
    if (st) st.textContent = state.configured ? ('AI ' + state.model) : 'AI 未配置';
  }

  async function refreshBrowser() {
    try {
      const data = await jget('/api/browser');
      state.browserRunning = !!data.running;
      state.tabs = data.tabs || [];
      renderAll();
    } catch (err) {
      state.browserRunning = false;
      state.tabs = [];
      renderAll();
    }
  }

  async function refreshRuns() {
    try {
      const data = await jget('/api/screening');
      state.runs = data.runs || [];
      state.configured = !!data.configured;
      state.model = data.model || state.model;
      state.maxLoads = data.max_loads || 20;
      renderRuns();
    } catch (err) { /* 保留下拉和旧记录 */ }
  }

  function stopPolling() {
    if (state.timer) { clearTimeout(state.timer); state.timer = null; }
  }

  function schedulePoll() {
    stopPolling();
    if (state.run && (state.run.status === 'running' || state.run.deep_status === 'running')) {
      state.timer = setTimeout(() => loadRun(state.run.id, true), 1400);
    }
  }

  async function loadRun(id, keepPolling) {
    try {
      const data = await jget('/api/screening/' + encodeURIComponent(id));
      state.run = data.run;
      renderAll();
      if (state.run.status === 'running' || state.run.deep_status === 'running') schedulePoll(); else stopPolling();
    } catch (err) {
      toast('读取初筛记录失败：' + (err.message || err), 3500);
    }
  }

  async function startScreen() {
    if (state.busy) return;
    const formErr = $('#screen-form-error');
    formErr.hidden = true;
    const tabId = $('#screen-tab').value;
    const loads = Number($('#screen-loads').value || 0);
    if (!tabId) { formErr.hidden = false; formErr.textContent = '先在受控 Chrome 里打开招聘搜索结果列表页，并选一个标签页。'; return; }
    if (!Number.isFinite(loads) || loads < 0 || loads > state.maxLoads) {
      formErr.hidden = false; formErr.textContent = '自动加载批数要在 0–' + state.maxLoads + ' 之间。'; return;
    }
    state.busy = true;
    startButtonState();
    try {
      const data = await jpost('/api/screening/start', { tab_id: tabId, loads: Math.round(loads) });
      state.run = data.run;
      state.filter = '全部';
      state.busy = false;
      renderAll();
      schedulePoll();
      toast('已开始 — 会先读当前列表，再自动滚动加载下一批', 3200);
      await refreshRuns();
    } catch (err) {
      state.busy = false;
      formErr.hidden = false;
      formErr.textContent = String(err.message || err);
      startButtonState();
    }
  }

  async function startDeepen() {
    if (!state.run || state.deepBusy) return;
    state.deepBusy = true;
    renderResult();
    try {
      const data = await jpost('/api/screening/deepen', { run_id: state.run.id });
      state.run = data.run;
      state.deepBusy = false;
      renderAll();
      schedulePoll();
      toast('已开始：逐个读取完整 JD，再让 AI 复评「推荐 / 可看」岗位', 3500);
    } catch (err) {
      state.deepBusy = false;
      renderResult();
      toast('完整 JD 复评没启动：' + (err.message || err), 4500);
    }
  }

  function deepCandidates(run) {
    return (run && run.items || []).filter((it) =>
      (it.grade === '推荐' || it.grade === '可看') && it.deep_state !== 'done');
  }

  function renderDeepBar() {
    const run = state.run;
    const btn = $('#screen-deepen-btn');
    const hint = $('#screen-deepen-hint');
    if (!btn || !hint || !run) return;
    const cand = deepCandidates(run);
    const st = run.deep_status || '';
    const running = st === 'running';
    btn.hidden = !cand.length && !running;
    btn.disabled = state.deepBusy || running || !cand.length;
    btn.textContent = state.deepBusy ? '正在发起…'
      : (running ? '完整 JD 复评进行中…' : '补全 JD 并复评（推荐 + 可看 ' + cand.length + ' 条）');
    let txt = '';
    if (running) txt = (run.deep_phase || '正在读取完整 JD') + ' · 已完成 ' + (run.deep_done || 0) + ' / ' + (run.deep_total || cand.length);
    else if (st === 'done') txt = '完整 JD 复评完成 · ' + (run.deep_total || 0) + ' 条';
    else if (st === 'partial') txt = '部分完成 · ' + (run.deep_done || 0) + ' / ' + (run.deep_total || 0) + (run.deep_error ? ' · ' + run.deep_error.slice(0, 80) : '');
    else if (st === 'error') txt = '复评失败 · ' + (run.deep_error || '见记录');
    else txt = '先读完整 JD，再重看一遍；会打开 BOSS 详情页，不点沟通、不投递';
    hint.textContent = txt;
  }

  async function clickImport(btn) {
    if (!state.run) return;
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = '入库中…';
    try {
      const data = await jpost('/api/screening/import', { run_id: state.run.id, item_id: btn.dataset.screenImport });
      state.run = data.run || state.run;
      renderAll();
      toast(data.existed ? '已在岗位库中' : '已入库 — 去岗位详情做完整 AI 评估', 3500);
    } catch (err) {
      toast('入库失败：' + (err.message || err), 4000);
      btn.disabled = false; btn.textContent = old;
    }
  }

  async function openInBrowser(url) {
    try {
      await jpost('/api/browser/open', { url: url });
      toast('已在受控 Chrome 新开标签页', 3000);
    } catch (err) {
      toast('打开失败：' + (err.message || err), 4000);
    }
  }

  function bind() {
    $('#screen-start-btn').addEventListener('click', startScreen);
    $('#screen-deepen-btn').addEventListener('click', startDeepen);
    $('#screen-tab-refresh').addEventListener('click', async () => {
      if (state.tabsBusy) return;
      state.tabsBusy = true;
      await refreshBrowser();
      state.tabsBusy = false;
      toast('标签页已刷新', 1800);
    });
    $('#screen-filters').addEventListener('click', (ev) => {
      const btn = ev.target.closest('[data-screen-filter]');
      if (!btn) return;
      state.filter = btn.dataset.screenFilter;
      renderResult();
    });
    $('#screen-items').addEventListener('click', (ev) => {
      const open = ev.target.closest('[data-screen-open]');
      if (open) { ev.preventDefault(); openInBrowser(open.dataset.screenOpen); return; }
      const imp = ev.target.closest('[data-screen-import]');
      if (imp) clickImport(imp);
    });
    $('#screen-runs').addEventListener('click', (ev) => {
      const row = ev.target.closest('[data-screen-run]');
      if (row) loadRun(row.dataset.screenRun);
    });
    window.addEventListener('focus', () => { refreshBrowser(); refreshRuns(); });
    document.addEventListener('visibilitychange', () => { if (!document.hidden) { refreshBrowser(); refreshRuns(); } });
  }

  async function init() {
    bind();
    try {
      const cfg = await jget('/api/config');
      state.token = cfg.capture_token || '';
    } catch (err) { /* 后续接口会显示错误 */ }
    await Promise.all([refreshBrowser(), refreshRuns()]);
    try {
      const data = await jget('/api/screening');
      const active = data.active || '';
      const pick = active || (data.runs && data.runs[0] && data.runs[0].id) || '';
      if (pick) await loadRun(pick);
      else renderAll();
    } catch (err) { renderAll(); }
  }

  init();
})();
