/* 求职工作台 · 找岗位（无依赖，所有接口文本只用 textContent / DOM 属性写入） */
(function () {
  'use strict';

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.prototype.slice.call(document.querySelectorAll(sel));

  const state = {
    token: '',
    configured: false,
    aiConfigured: false,
    model: '',
    browserRunning: false,
    loaded: false,
    loadFailed: false,
    formCollapsed: false,
    prefs: null,
    run: null,
    runDetailLoaded: false,
    runs: [],
    exclusions: [],
    filter: 'matched',
    selected: new Set(),
    busy: '',
    excludeBusy: false,
    excludeTarget: null,
    pollTimer: null,
    pollFailures: 0,
    pollStopped: false,
    pollError: '',
    pollRetryKind: '',
    pollRetryRunId: '',
    runSeq: 0,
    screenRun: null,
    screenForRunId: '',
    screenPollTimer: null,
    screenImportBusy: false,
    screenSeq: 0,
    screenFailures: 0,
    screenStopped: false,
    screenNotice: '',
    screenTargetId: '',
    previewOpener: null,
    previewItem: null,
  };

  // 轮询节奏：读进度 1.6s 一次；失败后指数退避，连续 5 次失败暂停自动刷新，等用户重试。
  const POLL_MS = 1600;
  const POLL_MAX_MS = 16000;
  const POLL_MAX_FAILURES = 5;
  // 同页 AI 初筛进度：独立于找岗位轮询，同样有限退避、可重试。
  const SCREEN_POLL_MS = 1400;
  const SCREEN_MAX_MS = 20000;
  const SCREEN_MAX_FAILURES = 5;

  const NL_LABELS = {
    search_queries: '搜索词', city_include: '城市', district_include: '区县包含', district_exclude: '区县排除',
    salary_floor_k: '月薪下限', experience_include: '经验', degree_include: '学历', industry_include: '行业',
    scale_include: '公司规模', stage_include: '融资阶段', welfare_include: '福利包含', welfare_exclude: '福利排除',
    exclude_title_keywords: '排除岗位词', company_blacklist: '公司黑名单', exclude_keywords: '排除关键词',
    search_pages: '每轮抓几页', skip_seen: '跳过已有岗位',
  };

  /* ---------- 小工具 ---------- */

  function mk(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function toText(v) {
    if (typeof v === 'string') return v;
    if (typeof v === 'number' || typeof v === 'boolean') return String(v);
    return '';
  }

  function escHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
  }

  function unique(list) {
    const seen = new Set();
    const out = [];
    list.forEach(function (s) {
      if (!seen.has(s)) { seen.add(s); out.push(s); }
    });
    return out;
  }

  // 接口字段容错：数组、单个字符串、null 都能接
  function asList(v) {
    if (Array.isArray(v)) {
      const out = [];
      v.forEach(function (x) {
        const s = toText(x).trim();
        if (s && out.indexOf(s) < 0) out.push(s);
      });
      return out;
    }
    const s = toText(v).trim();
    return s ? [s] : [];
  }

  function splitList(value, mode) {
    const raw = String(value == null ? '' : value);
    // 搜索词一行一个，也接受「抖音运营 / 直播运营」这种斜杠写法
    const parts = mode === 'queries'
      ? raw.split(/[\r\n\/／]+/)
      : raw.split(/[\r\n,，、;；]+/);
    return unique(parts.map(function (s) { return s.trim(); }).filter(Boolean));
  }

  function pad2(n) { return String(n).padStart(2, '0'); }

  function fmtTime(s) {
    if (!s) return '';
    const d = new Date(s);
    if (isNaN(d.getTime())) return String(s).slice(0, 16).replace('T', ' ');
    return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) +
      ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function safeHttpUrl(raw) {
    try {
      const u = new URL(String(raw || ''));
      if (u.protocol === 'http:' || u.protocol === 'https:') return u.href;
    } catch (err) { /* 非法链接就不渲染成可点的 */ }
    return '';
  }

  function toCount(v, fallback) {
    const n = Number(v);
    return (Number.isFinite(n) && n >= 0) ? n : fallback;
  }

  function toast(msg, ms) {
    const el = $('#toast');
    if (!el) return;
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(toast._timer);
    toast._timer = setTimeout(function () { el.classList.remove('show'); }, ms || 2400);
  }

  /* ---------- 接口 ---------- */

  async function getJson(path) {
    const res = await fetch(path, { cache: 'no-store' });
    let data = null;
    try { data = await res.json(); } catch (err) { /* ignore */ }
    if (!res.ok || !data) {
      throw new Error((data && data.error) || ('请求失败（HTTP ' + res.status + '）'));
    }
    if (data.ok === false) throw new Error(data.error || '请求失败');
    return data;
  }

  async function postJson(path, payload) {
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

  /* ---------- run 数据 ---------- */

  function statusLabel(s) {
    return { running: '进行中', done: '完成', error: '出错' }[s] || (s ? String(s) : '尚未运行');
  }

  function itemId(it) { return it && it.id != null ? String(it.id) : ''; }

  function isMatched(it) {
    if (!it) return false;
    if (typeof it.match === 'boolean') return it.match;
    return asList(it.reasons).length === 0;
  }

  function isManual(it) { return !!(it && it.manual_excluded); }

  function runItems(run) { return run && Array.isArray(run.items) ? run.items : []; }
  function getMatchedItems() {
    return runItems(state.run).filter(function (it) { return isMatched(it) && !isManual(it); });
  }
  function getSelectableItems() {
    return runItems(state.run).filter(function (it) { return !isManual(it); });
  }

  function runCounts(run) {
    if (!run) return { fetched: 0, matched: 0, rejected: 0, manual: 0 };
    const items = runItems(run);
    const c = (run.counts && typeof run.counts === 'object') ? run.counts : {};
    if (items.length) {
      const matched = items.filter(function (it) { return isMatched(it) && !isManual(it); }).length;
      const manual = items.filter(isManual).length;
      const rejected = items.filter(function (it) { return !isMatched(it) && !isManual(it); }).length;
      return { fetched: items.length, matched: matched, rejected: rejected, manual: manual };
    }
    return {
      fetched: toCount(c.fetched, toCount(run.fetched, 0)),
      matched: toCount(c.matched, toCount(run.matched, 0)),
      rejected: toCount(c.rejected, toCount(run.rejected, 0)),
      manual: toCount(c.manual_excluded, toCount(run.manual_excluded_count, 0)),
    };
  }

  function setRun(run, resetSelection, detailLoaded) {
    state.run = run || null;
    // 摘要接口不含 items / criteria；只有读到 /api/search/<id> 的完整轮次后才算「详情已加载」。
    state.runDetailLoaded = !!run && (detailLoaded === undefined ? Array.isArray(run.items) : !!detailLoaded);
    // 未通过但未被标为「不合适」的岗位也可以手动勾选；切轮次/轮询时保留这些选择。
    const ids = getSelectableItems().map(itemId).filter(Boolean);
    if (resetSelection) {
      // 不默认全选：先让用户看清命中岗位，再主动「全选命中」或逐条勾选。
      state.selected = new Set();
    } else {
      const keep = new Set();
      state.selected.forEach(function (id) { if (ids.indexOf(id) >= 0) keep.add(id); });
      state.selected = keep;
    }
  }

  function rememberRun(run) {
    if (!run || !run.id) return;
    state.runs = (state.runs || []).filter(function (r) { return r && r.id !== run.id; });
    state.runs.unshift(run);
  }

  /* ---------- 条件表单 ---------- */

  function fillForm(prefs) {
    const p = (prefs && typeof prefs === 'object') ? prefs : {};
    $('#f-queries').value = asList(p.search_queries).join('\n');
    $('#f-city').value = asList(p.city_include).join(', ');
    $('#f-district-in').value = asList(p.district_include).join(', ');
    $('#f-district-out').value = asList(p.district_exclude).join(', ');
    $('#f-salary').value = (p.salary_floor_k === 0 || p.salary_floor_k) ? String(p.salary_floor_k) : '';
    $('#f-experience').value = asList(p.experience_include).join(', ');
    $('#f-degree').value = asList(p.degree_include).join(', ');
    $('#f-industry').value = asList(p.industry_include).join(', ');
    $('#f-scale').value = asList(p.scale_include).join(', ');
    $('#f-stage').value = asList(p.stage_include).join(', ');
    $('#f-welfare-in').value = asList(p.welfare_include).join(', ');
    $('#f-welfare-out').value = asList(p.welfare_exclude).join(', ');
    $('#f-exclude-title').value = asList(p.exclude_title_keywords).join('\n');
    $('#f-company-blacklist').value = asList(p.company_blacklist).join('\n');
    $('#f-exclude-keywords').value = asList(p.exclude_keywords).join('\n');
    const pages = Number(p.search_pages);
    $('#f-pages').value = (Number.isFinite(pages) && pages >= 1 && pages <= 20) ? String(pages) : '3';
    $('#f-skip-seen').checked = (p.skip_seen === undefined || p.skip_seen === null) ? true : !!p.skip_seen;
  }

  function collectPrefs(needQueries) {
    const queries = splitList($('#f-queries').value, 'queries');
    if (queries.length > 3) throw new Error('搜索词最多 3 个，请删掉多余的行再保存。');
    if (needQueries && !queries.length) throw new Error('先填至少 1 个搜索词，再开始找岗位。');

    const pagesRaw = String($('#f-pages').value || '').trim();
    const pages = pagesRaw === '' ? 3 : Number(pagesRaw);
    if (!Number.isInteger(pages) || pages < 1 || pages > 20) {
      throw new Error('「每轮抓几页」要填 1–20 之间的整数。');
    }

    const salaryRaw = String($('#f-salary').value || '').trim();
    const salary = salaryRaw === '' ? 0 : Number(salaryRaw);
    if (!Number.isFinite(salary) || salary < 0) {
      throw new Error('「月薪下限（K）」要填 0 或更大的数字。');
    }

    return {
      search_queries: queries,
      city_include: splitList($('#f-city').value),
      district_include: splitList($('#f-district-in').value),
      district_exclude: splitList($('#f-district-out').value),
      salary_floor_k: salary,
      experience_include: splitList($('#f-experience').value),
      degree_include: splitList($('#f-degree').value),
      industry_include: splitList($('#f-industry').value),
      scale_include: splitList($('#f-scale').value),
      stage_include: splitList($('#f-stage').value),
      welfare_include: splitList($('#f-welfare-in').value),
      welfare_exclude: splitList($('#f-welfare-out').value),
      exclude_title_keywords: splitList($('#f-exclude-title').value),
      company_blacklist: splitList($('#f-company-blacklist').value),
      exclude_keywords: splitList($('#f-exclude-keywords').value),
      search_pages: pages,
      skip_seen: $('#f-skip-seen').checked,
    };
  }

  // 把某一轮实际生效的 criteria 还原成和表单同形的字段，用于和当前表单比较是否一致。
  function prefsFromRun(run) {
    const c = (run && run.criteria && typeof run.criteria === 'object') ? run.criteria : {};
    const queries = asList(run && run.queries).length
      ? asList(run.queries)
      : splitList(c.keywords || '', 'queries');
    return {
      search_queries: queries,
      city_include: c.city ? [toText(c.city)] : [],
      district_include: asList(c.district_include),
      district_exclude: asList(c.district_exclude),
      salary_floor_k: toCount(c.salary_floor_k, 0),
      experience_include: asList(c.experience_include),
      degree_include: asList(c.degree_include),
      industry_include: asList(c.industry_include),
      scale_include: asList(c.scale_include),
      stage_include: asList(c.stage_include),
      welfare_include: asList(c.welfare_include),
      welfare_exclude: asList(c.welfare_exclude),
      exclude_title_keywords: asList(c.exclude_title_keywords),
      company_blacklist: asList(c.company_blacklist),
      exclude_keywords: asList(c.exclude_keywords),
      search_pages: toCount(run && run.pages_requested, toCount(c.search_pages, 3)),
      skip_seen: (c.skip_seen === undefined || c.skip_seen === null) ? true : !!c.skip_seen,
    };
  }

  // 只比较表单里能改动、且真正影响下一轮搜索的字段；城市按后端规则只取第一个。
  function prefsSignature(prefs) {
    const p = (prefs && typeof prefs === 'object') ? prefs : {};
    return JSON.stringify({
      q: asList(p.search_queries),
      city: asList(p.city_include)[0] || '',
      district_in: asList(p.district_include),
      district_out: asList(p.district_exclude),
      salary: toCount(p.salary_floor_k, 0),
      exp: asList(p.experience_include),
      degree: asList(p.degree_include),
      industry: asList(p.industry_include),
      scale: asList(p.scale_include),
      stage: asList(p.stage_include),
      welfare_in: asList(p.welfare_include),
      welfare_out: asList(p.welfare_exclude),
      exclude_title: asList(p.exclude_title_keywords),
      company_blacklist: asList(p.company_blacklist),
      exclude_keywords: asList(p.exclude_keywords),
      pages: toCount(p.search_pages, 3),
      skip_seen: (p.skip_seen === undefined || p.skip_seen === null) ? true : !!p.skip_seen,
    });
  }

  // 折叠摘要只展示最近一轮真正生效的筛选条件（来自该轮保存的 criteria），不回读可能已被改动的表单草稿。
  function renderSearchSummary() {
    const el = $('#search-form-summary');
    if (!el) return;
    const list = $('#search-summary-list');
    const hint = $('#search-summary-hint');
    const pending = $('#search-summary-pending');
    const run = state.run;
    const crit = (run && run.criteria && typeof run.criteria === 'object') ? run.criteria : null;
    if (list) clear(list);

    function addRow(label, value) {
      if (!list) return;
      list.appendChild(mk('dt', '', label));
      list.appendChild(mk('dd', '', value));
    }

    if (!run) {
      if (hint) hint.textContent = '还没有搜索记录；填好条件后点「开始找岗位」。';
      if (list) list.hidden = true;
      if (pending) { pending.hidden = true; pending.textContent = ''; }
      return;
    }
    if (!crit) {
      if (hint) {
        if (!state.runDetailLoaded) {
          hint.textContent = (state.pollStopped || state.pollError)
            ? '这一轮的完整生效条件还没读到；可以点提示里的重试按钮再读一次。'
            : '正在读取这一轮的完整生效条件…';
        } else {
          hint.textContent = '这一轮记录没有保存可展示的筛选条件（可能是较旧的记录）；下面仍是这一轮实际抓取的结果。';
        }
      }
      if (list) list.hidden = true;
      if (pending) { pending.hidden = true; pending.textContent = ''; }
      return;
    }
    if (list) list.hidden = false;

    const qs = asList(run.queries).length ? asList(run.queries) : (toText(crit.keywords).trim() ? [toText(crit.keywords).trim()] : []);
    addRow('搜索词', qs.length ? qs.join(' / ') : '不限');
    addRow('城市', toText(crit.city) || '不限（全国）');

    ['district_include:区县包含', 'district_exclude:区县排除'].forEach(function (spec) {
      const parts = spec.split(':');
      const v = asList(crit[parts[0]]);
      if (v.length) addRow(parts[1], v.join(' / '));
    });
    const salary = toCount(crit.salary_floor_k, 0);
    if (salary > 0) addRow('月薪下限', '≥ ' + salary + 'K');
    [
      ['experience_include', '经验'], ['degree_include', '学历'], ['industry_include', '行业'],
      ['scale_include', '公司规模'], ['stage_include', '融资阶段'],
      ['welfare_include', '福利包含'], ['welfare_exclude', '福利排除'],
      ['must_include_keywords', '必须包含'],
      ['exclude_title_keywords', '排除岗位词'], ['company_blacklist', '公司黑名单'],
      ['exclude_keywords', '排除关键词'],
    ].forEach(function (pair) {
      const v = asList(crit[pair[0]]);
      if (v.length) addRow(pair[1], v.join(' / '));
    });
    const maxAge = toCount(crit.max_post_age_days, 0);
    if (maxAge > 0) addRow('发布时限', '最近 ' + maxAge + ' 天内');
    if (crit.strict_unknown === false) addRow('信息不全的岗位', '保留（不自动排除）');
    const pages = toCount(run.pages_requested, toCount(crit.search_pages, 3));
    addRow('每轮抓取', pages + ' 页');
    addRow('跳过已入库', crit.skip_seen === false ? '否（会重复列出）' : '是');

    if (hint) hint.textContent = '最近一轮实际生效的条件；城市只取第一个，未列出的条件=不限。';

    let pendingText = '';
    try {
      if (prefsSignature(collectPrefs(false)) !== prefsSignature(prefsFromRun(run))) {
        pendingText = '表单里有尚未生效的修改；点「重新搜索」会按表单里的最新条件开始新一轮。';
      }
    } catch (err) {
      pendingText = '表单里有没填对的条件；点「重新搜索」会展开表单并提示怎么改。';
    }
    if (pending) {
      pending.textContent = pendingText;
      pending.hidden = !pendingText;
    }
  }

  function setFormCollapsed(collapsed) {
    state.formCollapsed = !!collapsed;
    const form = $('#search-form');
    const summary = $('#search-form-summary');
    const toggle = $('#search-form-toggle');
    if (form) form.hidden = state.formCollapsed;
    if (summary) summary.hidden = !state.formCollapsed || !state.loaded;
    if (toggle) {
      toggle.textContent = state.formCollapsed ? '展开修改条件' : '收起条件';
      toggle.setAttribute('aria-expanded', state.formCollapsed ? 'false' : 'true');
    }
    if (state.formCollapsed) renderSearchSummary();
  }

  /* ---------- 提示消息 ---------- */

  function showFormError(msg) {
    const el = $('#form-error');
    el.textContent = String(msg == null ? '' : msg);
    el.hidden = false;
    $('#form-note').hidden = true;
  }

  function showFormNote(msg) {
    const el = $('#form-note');
    el.textContent = String(msg == null ? '' : msg);
    el.hidden = false;
    $('#form-error').hidden = true;
  }

  function clearFormMessages() {
    $('#form-error').hidden = true;
    $('#form-error').textContent = '';
    $('#form-note').hidden = true;
    $('#form-note').textContent = '';
    const nlError = $('#nl-error');
    if (nlError) { nlError.hidden = true; nlError.textContent = ''; }
    const nlNote = $('#nl-note');
    if (nlNote) { nlNote.hidden = true; nlNote.textContent = ''; }
  }

  function clearResultMessages() {
    $('#result-error').hidden = true;
    $('#result-error').textContent = '';
    $('#import-success').hidden = true;
    $('#import-success-text').textContent = '';
    $('#screen-success').hidden = true;
    $('#screen-success-text').textContent = '';
  }

  function showResultError(msg) {
    const el = $('#result-error');
    el.textContent = String(msg == null ? '' : msg);
    el.hidden = false;
  }

  /* ---------- 读取进度失败提示（可恢复） ---------- */

  function pollNoticeInfo() {
    if (!state.pollError) return null;
    const hasDetail = !!state.runDetailLoaded;
    if (state.pollRetryKind === 'poll') {
      if (state.pollStopped) {
        return {
          text: '读取搜索进度连续失败 ' + state.pollFailures + ' 次：' + state.pollError +
            '。已暂停自动刷新，' +
            (hasDetail ? '当前显示的是上次成功读到的结果' : '这一轮的岗位结果还没读到') +
            '；可以点「重试读取」继续。',
          btn: '重试读取',
        };
      }
      return {
        text: '读取搜索进度暂时失败：' + state.pollError + '。正在自动重试（第 ' +
          state.pollFailures + ' / ' + POLL_MAX_FAILURES + ' 次）… ' +
          (hasDetail ? '当前显示的是上次成功读到的结果，不用刷新页面。' : '这一轮的岗位结果暂时还没读到，不用刷新页面。'),
        btn: '立即重试',
      };
    }
    const retryId = String(state.pollRetryRunId || '');
    const current = state.run;
    let text = '读取这一轮记录失败：' + state.pollError + '。';
    if (current && String(current.id) !== retryId && current.status === 'running') {
      // 切换目标轮失败时仍停在上一轮；上一轮还在跑，但切换时已停了它的自动刷新，必须说明怎么恢复。
      text += '当前显示的上一轮还在进行中，自动刷新已暂停；点「重试读取」会读取目标轮，点当前这一轮（历史记录中高亮项）可恢复刷新。';
      if (!hasDetail) text += '这一轮的岗位结果目前也还没读到。';
    } else if (!hasDetail) {
      text += '暂时还没读到这一轮的岗位结果；可以点「重试读取」再试一次。';
    } else {
      text += '当前仍显示上次成功读到的结果；可以点「重试读取」再试一次。';
    }
    return { text: text, btn: '重试读取' };
  }

  function renderPollNotice() {
    const box = $('#poll-notice');
    if (!box) return;
    const info = pollNoticeInfo();
    if (!info) { box.hidden = true; return; }
    const text = $('#poll-notice-text');
    if (text) text.textContent = info.text;
    const btn = $('#poll-retry-btn');
    if (btn) {
      btn.textContent = info.btn;
      btn.disabled = !!state.busy;
      btn.hidden = !state.pollRetryRunId;
    }
    box.hidden = false;
  }

  /* ---------- 环境状态 ---------- */

  function renderEnv() {
    const bDot = $('#browser-dot');
    const aDot = $('#ai-dot');
    if (state.loaded) {
      $('#browser-state').textContent = state.browserRunning ? '已启动' : '未启动';
      bDot.setAttribute('data-state', state.browserRunning ? 'ok' : 'warn');
      $('#ai-state').textContent = state.aiConfigured
        ? ('已配置' + (state.model ? ' · ' + state.model : ''))
        : '未配置';
      aDot.setAttribute('data-state', state.aiConfigured ? 'ok' : 'warn');
    } else {
      $('#browser-state').textContent = state.loadFailed ? '状态未知' : '读取中…';
      $('#ai-state').textContent = state.loadFailed ? '状态未知' : '读取中…';
      bDot.setAttribute('data-state', 'idle');
      aDot.setAttribute('data-state', 'idle');
    }
    $('#browser-callout').hidden = !(state.loaded && !state.browserRunning);
    $('#ai-callout').hidden = !(state.loaded && !state.aiConfigured);
  }

  /* ---------- 结果渲染 ---------- */

  function addFact(parent, label, value) {
    const fact = mk('span', 'search-fact');
    fact.appendChild(mk('span', 'search-fact-key', label));
    fact.appendChild(document.createTextNode(String(value)));
    parent.appendChild(fact);
  }

  function placeText(item, extra) {
    const parts = [];
    function push(x) {
      const s = toText(x).trim();
      if (s && parts.indexOf(s) < 0) parts.push(s);
    }
    push(item.location);
    const area = toText(extra.area_district).trim();
    if (area && !parts.some(function (p) { return p.indexOf(area) >= 0; })) parts.push(area);
    const biz = toText(extra.business_district).trim();
    if (biz && !parts.some(function (p) { return p.indexOf(biz) >= 0; })) parts.push(biz);
    return parts.join(' · ');
  }

  /* ---------- 岗位速览（只在工作台内看已抓取的信息，不跳原平台） ---------- */

  function findPreviewItem(id) {
    const key = String(id == null ? '' : id);
    if (!key) return null;
    const current = runItems(state.run);
    for (let i = 0; i < current.length; i++) {
      if (itemId(current[i]) === key) return { item: current[i], kind: 'search' };
    }
    const screened = (state.screenRun && Array.isArray(state.screenRun.items)) ? state.screenRun.items : [];
    for (let j = 0; j < screened.length; j++) {
      const it = screened[j] || {};
      if (String(it.id == null ? '' : it.id) === key) return { item: it, kind: 'screen' };
    }
    return null;
  }

  function previewFact(parent, label, value) {
    const text = toText(value).trim();
    if (!text) return;
    const row = mk('div', 'job-preview-fact');
    row.appendChild(mk('span', 'job-preview-fact-k', label));
    row.appendChild(mk('span', 'job-preview-fact-v', text));
    parent.appendChild(row);
  }

  function previewTags(parent, label, values, isWelfare) {
    const list = asList(values);
    if (!list.length) return;
    const block = mk('div', 'job-preview-tagblock');
    block.appendChild(mk('span', 'job-preview-label', label));
    const tags = mk('div', 'job-preview-tags');
    list.forEach(function (v) {
      tags.appendChild(mk('span', 'job-preview-tag' + (isWelfare ? ' is-welfare' : ''), v));
    });
    block.appendChild(tags);
    parent.appendChild(block);
  }

  function previewList(parent, label, values, className) {
    const list = asList(values);
    if (!list.length) return;
    const block = mk('div', 'job-preview-list ' + (className || ''));
    block.appendChild(mk('div', 'job-preview-label', label));
    const ul = mk('ul', '');
    list.forEach(function (v) { ul.appendChild(mk('li', '', v)); });
    block.appendChild(ul);
    parent.appendChild(block);
  }

  function previewBadge(parent, text, tone) {
    parent.appendChild(mk('span', 'job-preview-badge' + (tone ? ' is-' + tone : ''), text));
  }

  function openJobPreview(id, opener) {
    const found = findPreviewItem(id);
    const dlg = $('#job-preview-dialog');
    if (!found || !dlg) return;
    const item = found.item || {};
    const extra = (item.extra && typeof item.extra === 'object') ? item.extra : {};
    const url = safeHttpUrl(item.url);
    state.previewItem = item;
    state.previewOpener = opener || document.activeElement || null;

    const title = toText(item.title) || '（未命名岗位）';
    const company = toText(item.company) || '公司未写';
    const place = placeText(item, extra) || '地点未写';
    const salary = toText(item.salary) || toText(item.salary_note) || '薪资未写';
    const titleEl = $('#job-preview-title');
    const subEl = $('#job-preview-sub');
    if (titleEl) titleEl.textContent = title;
    if (subEl) {
      subEl.textContent = (found.kind === 'screen' ? 'AI 初筛速览' : '列表速览') +
        ' · ' + [company, place, salary].filter(Boolean).join(' · ');
    }

    const body = $('#job-preview-body');
    clear(body);
    body.scrollTop = 0;

    const badges = mk('div', 'job-preview-badges');
    if (found.kind === 'screen') {
      const grade = (item.grade === '推荐' || item.grade === '可看' || item.grade === '跳过') ? item.grade : '未判断';
      previewBadge(badges, 'AI 初筛：' + grade,
        grade === '推荐' ? 'good' : (grade === '可看' ? 'warn' : 'plain'));
      if (item.fit != null) previewBadge(badges, '初筛匹配度 ' + item.fit + ' / 100', 'plain');
      if (item.deep_state === 'done') previewBadge(badges, '已按完整 JD 复评', 'good');
      else if (item.deep_state === 'failed') previewBadge(badges, '完整 JD 复评失败', 'warn');
    } else {
      previewBadge(badges, isMatched(item) ? '自动筛选：命中' : '自动筛选：未通过',
        isMatched(item) ? 'good' : 'warn');
    }
    if (item.job_id) previewBadge(badges, '已在岗位库', 'good');
    body.appendChild(badges);

    const facts = mk('div', 'job-preview-facts');
    previewFact(facts, '公司', company);
    previewFact(facts, '薪资', salary);
    previewFact(facts, '地点', place);
    previewFact(facts, '经验', toText(item.experience) || '未写');
    previewFact(facts, '学历', toText(item.degree) || '未写');
    if (toText(extra.industry)) previewFact(facts, '行业', extra.industry);
    if (toText(extra.scale)) previewFact(facts, '规模', extra.scale);
    if (toText(extra.stage)) previewFact(facts, '融资', extra.stage);
    const bossBits = [];
    if (toText(extra.boss_name)) bossBits.push(toText(extra.boss_name));
    if (toText(extra.boss_title)) bossBits.push(toText(extra.boss_title));
    if (bossBits.length) previewFact(facts, '招聘者', bossBits.join(' · '));
    body.appendChild(facts);

    if (found.kind === 'screen') {
      const reasonBlock = mk('div', 'job-preview-reason is-ai');
      reasonBlock.appendChild(mk('span', 'job-preview-label', 'AI 初筛理由'));
      reasonBlock.appendChild(mk('p', 'job-preview-text', toText(item.reason) || 'AI 还没有给出理由。'));
      if (toText(item.deep_risk)) {
        reasonBlock.appendChild(mk('p', 'job-preview-text', '完整 JD 复评提示：' + toText(item.deep_risk)));
      }
      if (item.deep_state === 'failed' && toText(item.deep_error)) {
        reasonBlock.appendChild(mk('p', 'job-preview-text', '完整 JD 复评失败：' + toText(item.deep_error)));
      }
      body.appendChild(reasonBlock);
    } else {
      const warnings = asList(item.warnings);
      const reasons = asList(item.reasons);
      if (warnings.length) previewList(body, '提示（未淘汰）', warnings, 'is-warning');
      if (reasons.length) previewList(body, '未通过筛选的原因', reasons, 'is-reason');
    }

    const welfare = asList(extra.welfare);
    const skillList = unique(asList(extra.skills).concat(asList(item.tags)));
    previewTags(body, '福利', welfare, true);
    previewTags(body, '技能 / 标签', skillList, false);

    const snippet = toText(item.snippet);
    if (snippet) {
      const block = mk('div', 'job-preview-snippetblock');
      block.appendChild(mk('span', 'job-preview-label', '列表抓取原文'));
      const text = mk('div', 'job-preview-snippet', snippet);
      block.appendChild(text);
      body.appendChild(block);
    }
    if (toText(item.salary_note) && !toText(item.salary)) {
      const note = mk('p', 'job-preview-salary-note', toText(item.salary_note));
      body.appendChild(note);
    }
    if (url) {
      const urlBlock = mk('div', 'job-preview-urlblock');
      urlBlock.appendChild(mk('span', 'job-preview-label', '原链接'));
      urlBlock.appendChild(mk('code', 'job-preview-url', url));
      body.appendChild(urlBlock);
    }

    const ext = $('#job-preview-external');
    const copy = $('#job-preview-copy');
    const jobLink = $('#job-preview-job');
    if (ext) {
      if (url) {
        ext.hidden = false;
        ext.href = url;
        ext.setAttribute('aria-label', '去原平台查看完整 JD，可能会要求登录');
      } else {
        ext.hidden = true;
        ext.removeAttribute('href');
      }
    }
    if (copy) copy.hidden = !url;
    if (jobLink) {
      if (item.job_id) {
        jobLink.hidden = false;
        jobLink.href = '/job/' + encodeURIComponent(String(item.job_id));
      } else {
        jobLink.hidden = true;
        jobLink.removeAttribute('href');
      }
    }
    if (typeof dlg.showModal === 'function') {
      if (!dlg.open) dlg.showModal();
    } else {
      dlg.setAttribute('open', '');
    }
    const closeBtn = $('#job-preview-close');
    setTimeout(function () { if (closeBtn) closeBtn.focus(); }, 20);
  }

  function closeJobPreview() {
    const dlg = $('#job-preview-dialog');
    if (!dlg) return;
    if (dlg.open && typeof dlg.close === 'function') dlg.close();
    else dlg.removeAttribute('open');
  }

  async function copyPreviewLink() {
    const item = state.previewItem || {};
    const url = safeHttpUrl(item.url);
    if (!url) return;
    let copied = false;
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        await navigator.clipboard.writeText(url);
        copied = true;
      }
    } catch (err) { copied = false; }
    if (!copied) {
      try {
        const ta = document.createElement('textarea');
        ta.value = url;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.top = '-1000px';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        if (typeof ta.select === 'function') ta.select();
        copied = !!(document.execCommand && document.execCommand('copy'));
        document.body.removeChild(ta);
      } catch (err) { copied = false; }
    }
    toast(copied ? '已复制岗位原链接' : '没能自动复制，请长按原链接手动复制', 2600);
  }

  function renderItem(it, matched) {
    const item = (it && typeof it === 'object') ? it : {};
    const extra = (item.extra && typeof item.extra === 'object') ? item.extra : {};
    const id = itemId(item);
    const card = mk('article', 'search-item' + (matched ? '' : ' is-rejected'));
    if (id) card.dataset.itemId = id;

    // 筛选条件只是初筛建议；未通过的岗位也允许用户手动勾选导入或交给 AI 初筛。
    const pick = mk('label', 'search-item-pick');
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.dataset.pick = id;
    cb.checked = !!id && state.selected.has(id);
    if (!id) cb.disabled = true;
    cb.setAttribute('aria-label', '选择：' + (toText(item.title) || '未命名岗位') +
      (matched ? '' : '（未通过，可手动入库）'));
    pick.appendChild(cb);
    card.appendChild(pick);

    const body = mk('div', 'search-item-body');

    const head = mk('div', 'search-item-head');
    const titleWrap = mk('h3', 'search-item-title');
    const titleText = toText(item.title) || '（未命名岗位）';
    if (id) {
      const preview = mk('button', 'search-job-open');
      preview.type = 'button';
      preview.dataset.jobPreview = id;
      preview.setAttribute('aria-haspopup', 'dialog');
      preview.setAttribute('aria-label', '查看「' + titleText + '」的已抓取信息');
      preview.title = '在工作台内查看已抓取的信息，不跳转原平台';
      preview.appendChild(document.createTextNode(titleText));
      preview.appendChild(mk('span', 'search-preview-cue', '速览'));
      titleWrap.appendChild(preview);
    } else {
      titleWrap.textContent = titleText;
    }
    head.appendChild(titleWrap);
    head.appendChild(mk('strong', 'search-item-salary', toText(item.salary) || '薪资未写'));
    body.appendChild(head);

    const facts = mk('div', 'search-item-facts');
    addFact(facts, '公司', toText(item.company) || '公司未写');
    addFact(facts, '地点', placeText(item, extra) || '地点未写');
    addFact(facts, '经验', toText(item.experience) || '未写');
    addFact(facts, '学历', toText(item.degree) || '未写');
    if (toText(extra.industry)) addFact(facts, '行业', toText(extra.industry));
    if (toText(extra.scale)) addFact(facts, '规模', toText(extra.scale));
    if (toText(extra.stage)) addFact(facts, '融资', toText(extra.stage));
    body.appendChild(facts);

    const bossBits = [];
    if (toText(extra.boss_name)) bossBits.push(toText(extra.boss_name));
    if (toText(extra.boss_title)) bossBits.push(toText(extra.boss_title));
    if (bossBits.length) body.appendChild(mk('p', 'search-boss', '招聘者：' + bossBits.join(' · ')));

    const welfare = asList(extra.welfare);
    const skillList = unique(asList(extra.skills).concat(asList(item.tags)));
    if (welfare.length || skillList.length) {
      const tags = mk('div', 'search-item-tags');
      if (welfare.length) {
        const row = mk('div', 'search-tagrow');
        row.appendChild(mk('span', 'search-tagrow-label', '福利'));
        welfare.forEach(function (w) { row.appendChild(mk('span', 'search-tag is-welfare', w)); });
        tags.appendChild(row);
      }
      if (skillList.length) {
        const row = mk('div', 'search-tagrow');
        row.appendChild(mk('span', 'search-tagrow-label', '技能 / 标签'));
        skillList.forEach(function (s) { row.appendChild(mk('span', 'search-tag', s)); });
        tags.appendChild(row);
      }
      body.appendChild(tags);
    }

    const snippet = toText(item.snippet);
    if (snippet) {
      const p = mk('p', 'search-snippet', snippet);
      p.title = snippet;
      body.appendChild(p);
    }

    if (matched) {
      const warnings = asList(item.warnings);
      if (warnings.length) {
        const box = mk('div', 'search-warnings');
        box.appendChild(mk('span', 'search-warn-label', '提示（未淘汰）'));
        const ul = mk('ul', '');
        warnings.forEach(function (w) { ul.appendChild(mk('li', '', w)); });
        box.appendChild(ul);
        body.appendChild(box);
      }
    } else {
      const reasons = asList(item.reasons);
      const box = mk('div', 'search-reasons');
      box.appendChild(mk('span', 'search-reasons-label', '未通过原因'));
      if (reasons.length) {
        const ul = mk('ul', '');
        reasons.forEach(function (r) { ul.appendChild(mk('li', '', r)); });
        box.appendChild(ul);
      } else {
        box.appendChild(mk('span', 'search-reason-empty', '（后台没有给出原因）'));
      }
      body.appendChild(box);
    }

    const foot = mk('div', 'search-item-foot');
    if (item.job_id) {
      const a = mk('a', 'search-job-link', '已在岗位库 · 查看 →');
      a.href = '/job/' + encodeURIComponent(String(item.job_id));
      foot.appendChild(a);
    }
    if (id && !isManual(item)) {
      const exBtn = mk('button', 'search-exclude-btn', '不合适');
      exBtn.type = 'button';
      exBtn.dataset.excludeItem = id;
      exBtn.title = '标记不合适并记下原因，以后找岗位不再出现';
      exBtn.setAttribute('aria-label', '标记「' + titleText + '」不合适');
      foot.appendChild(exBtn);
    }
    if (foot.firstChild) {
      body.appendChild(foot);
    }

    card.appendChild(body);
    return card;
  }

  function renderResult() {
    const run = state.run;
    const allItems = runItems(run);
    const items = allItems.filter(function (it) { return !isManual(it); });
    const matched = items.filter(isMatched);
    const rejected = items.filter(function (it) { return !isMatched(it); });
    const counts = runCounts(run);

    $('#count-fetched').textContent = counts.fetched;
    $('#count-matched').textContent = counts.matched;
    $('#count-rejected').textContent = counts.rejected;
    const manualCount = $('#count-manual');
    if (manualCount) manualCount.textContent = counts.manual || 0;
    const manualWrap = $('#manual-count-wrap');
    if (manualWrap) manualWrap.hidden = !counts.manual;

    const pill = $('#run-status-pill');
    pill.textContent = statusLabel(run && run.status);
    pill.setAttribute('data-status', (run && run.status) || 'idle');

    const meta = [];
    if (run && run.created_at) meta.push('创建 ' + fmtTime(run.created_at));
    if (run && run.pages_requested != null) meta.push('请求 ' + toText(run.pages_requested) + ' 页');
    $('#result-meta').textContent = run ? (meta.join(' · ') || '本轮结果') : '还没有运行记录';

    const phase = $('#run-phase');
    if (run && run.status === 'running' && run.phase) {
      phase.textContent = toText(run.phase);
      phase.hidden = false;
    } else {
      phase.textContent = '';
      phase.hidden = true;
    }

    const runError = $('#run-error');
    let errText = '';
    if (run) {
      errText = toText(run.error);
      if (!errText && run.status === 'error') errText = '本轮找岗位出错，后台没有给出更多信息。';
    }
    runError.textContent = errText;
    runError.hidden = !errText;

    const qEl = $('#run-queries');
    if (run) {
      const parts = [];
      const qs = asList(run.queries);
      if (qs.length) parts.push('搜索词：' + qs.join(' / '));
      const city = toText(run.city);
      if (city) parts.push('城市：' + city);
      qEl.textContent = parts.join(' · ');
      qEl.hidden = !parts.length;
    } else {
      qEl.textContent = '';
      qEl.hidden = true;
    }

    const itemsEl = $('#result-items');
    clear(itemsEl);
    const rejectedEl = $('#rejected-items');
    clear(rejectedEl);

    const tools = $('#result-tools');
    const batch = $('#result-batch');
    const details = $('#rejected-details');
    const empty = $('#result-empty');

    tools.hidden = !items.length;
    batch.hidden = !items.length;
    details.hidden = !(state.filter === 'matched' && rejected.length > 0);
    $('#filter-matched-btn').setAttribute('aria-pressed', state.filter === 'matched' ? 'true' : 'false');
    $('#filter-all-btn').setAttribute('aria-pressed', state.filter === 'all' ? 'true' : 'false');
    $('#rejected-summary').textContent = rejected.length ? '（' + rejected.length + ' 条）' : '';

    let emptyTitle = '';
    let emptyText = '';
    if (!run) {
      emptyTitle = '还没有找岗位记录';
      emptyText = '填好上面的条件，点「开始找岗位」。只会读取 BOSS 搜索列表，不会点开职位或投递。';
    } else if (!state.runDetailLoaded) {
      // 只拿到轮次摘要（或详情读取失败）时，不能把「还没读到」说成「没有抓到岗位」。
      emptyTitle = '这一轮结果还没读到';
      if (state.pollError) {
        if (state.pollRetryKind === 'poll' && !state.pollStopped) {
          emptyText = '读取这一轮记录暂时失败，正在自动重试（第 ' + state.pollFailures + ' / ' + POLL_MAX_FAILURES + ' 次）；也可以点上面的「立即重试」。';
        } else {
          emptyText = '读取这一轮记录失败，暂时没有可显示的岗位；可以点上面的「重试读取」再试一次。';
        }
      } else if (state.pollStopped) {
        emptyText = '自动刷新已暂停；可以点上面的「重试读取」再试一次。';
      } else {
        emptyTitle = '正在读取这一轮的岗位列表…';
        emptyText = '稍等片刻，读取完成后这里会自动显示。';
      }
    } else if (!items.length) {
      if (allItems.length) {
        emptyTitle = '这一轮的岗位都不合适';
        emptyText = '你已经把 ' + allItems.length + ' 条标成「不合适」。可以在下面「不合适记录」里撤销；以后找岗位也会自动跳过这些公司和岗位名。';
      } else if (run.status === 'running') {
        emptyTitle = '正在读取 BOSS 搜索列表…';
        emptyText = '搜索完成后这里会自动更新；也可以稍等片刻再回来看。';
      } else if (run.status === 'error') {
        emptyTitle = '这一轮没有拿到结果';
        emptyText = '先看上面的错误信息；修好后可以再运行一轮，或到「招聘平台登录」检查受控 Chrome 状态。';
      } else {
        emptyTitle = '这一轮没有抓到岗位';
        emptyText = '检查受控 Chrome 是否已登录 BOSS、搜索词和城市是否正确，也可以稍后再运行一轮。';
      }
    } else if (state.filter === 'matched' && !matched.length) {
      emptyTitle = counts.manual ? '这一轮没有剩下的命中岗位' : '这一轮没有命中岗位';
      emptyText = (counts.manual ? '你已把 ' + counts.manual + ' 条标成「不合适」。' : '') +
        '条件可能偏紧。可以放宽月薪下限、经验或学历，再运行一轮；切到「全部抓取」可以直接勾选想看的未通过岗位并入库，也可以展开下面的列表查看未通过原因。';
    }

    if (state.filter === 'all' && items.length) {
      matched.forEach(function (it) { itemsEl.appendChild(renderItem(it, true)); });
      rejected.forEach(function (it) { itemsEl.appendChild(renderItem(it, false)); });
    } else if (state.filter === 'matched' && matched.length) {
      matched.forEach(function (it) { itemsEl.appendChild(renderItem(it, true)); });
    }

    if (emptyTitle) {
      $('#result-empty-title').textContent = emptyTitle;
      $('#result-empty-text').textContent = emptyText;
      empty.hidden = false;
    } else {
      empty.hidden = true;
    }

    if (!details.hidden) {
      rejected.forEach(function (it) { rejectedEl.appendChild(renderItem(it, false)); });
    }

    updateSelectionUI();
    renderButtons();
  }

  function renderHistory() {
    const section = $('#history-section');
    const box = $('#run-history');
    clear(box);
    const runs = state.runs || [];
    runs.forEach(function (r) {
      if (!r || !r.id) return;
      const id = String(r.id);
      const c = runCounts(r);
      const on = !!(state.run && state.run.id === r.id);
      const btn = mk('button', 'search-run-row' + (on ? ' is-on' : ''));
      btn.type = 'button';
      btn.dataset.runId = id;
      if (on) btn.setAttribute('aria-current', 'true');

      const main = mk('span', 'search-run-row-main');
      main.appendChild(mk('b', '', fmtTime(r.created_at) || '时间未知'));
      const bits = ['抓取 ' + c.fetched, '命中 ' + c.matched, '未通过 ' + c.rejected];
      if (c.manual) bits.push('不合适 ' + c.manual);
      const qs = asList(r.queries);
      if (qs.length) bits.push(qs.join(' / '));
      main.appendChild(mk('span', '', bits.join(' · ')));
      btn.appendChild(main);

      const st = mk('span', 'search-run-row-status', statusLabel(r.status));
      st.setAttribute('data-status', r.status || 'idle');
      btn.appendChild(st);
      box.appendChild(btn);
    });
    section.hidden = !box.firstChild;
  }

  /* ---------- 按钮 / 选择状态 ---------- */

  function activeRunningRun() {
    if (state.run && state.run.status === 'running') return state.run;
    // 后端同一时间只允许一轮在跑：即使当前看的是已结束的历史轮，也不能再起一轮。
    const list = Array.isArray(state.runs) ? state.runs : [];
    for (let i = 0; i < list.length; i++) {
      if (list[i] && list[i].status === 'running') return list[i];
    }
    return null;
  }

  function runningLockMessage() {
    const current = (state.run && state.run.status === 'running') ? state.run : null;
    if (current) {
      if (state.pollStopped) {
        if (state.pollError && state.pollRetryKind === 'load' &&
            String(state.pollRetryRunId || '') !== String(current.id)) {
          // 切历史失败时「重试读取」指向目标轮，不能用它来恢复当前正在跑的上一轮。
          return '这一轮还在找岗位，但切换失败后自动刷新已暂停；点当前这一轮（历史记录中高亮项）可恢复进度，完成前不能开始新一轮。';
        }
        return '这一轮还在找岗位，但进度读取已暂停；先点「重试读取」恢复，完成前不能开始新一轮。';
      }
      return '这一轮还在找岗位，完成后才能开始新一轮；如果进度长时间没更新，可点「重试读取」恢复。';
    }
    return '还有一轮找岗位在进行中，完成后才能开始新一轮；可点历史记录里「进行中」的那一轮查看或恢复进度。';
  }

  function renderButtons() {
    const busy = state.busy;
    const running = activeRunningRun();
    const currentRunning = !!(running && state.run && String(running.id) === String(state.run.id));
    const lockSearch = !!busy || !!running;
    $('#save-prefs-btn').textContent = busy === 'save' ? '正在保存…' : '保存条件';
    $('#start-search-btn').textContent = busy === 'run'
      ? '正在读取 BOSS 搜索结果……'
      : (running ? '有轮次还在找岗位…' : '开始找岗位');
    const nlBtn = $('#nl-parse-btn');
    if (nlBtn) nlBtn.textContent = busy === 'nl' ? 'AI 正在识别…' : '让 AI 识别条件';
    $('#import-btn').textContent = busy === 'import' ? '正在导入…' : '导入所选到岗位库';
    $('#screen-btn').textContent = busy === 'screen' ? '正在创建初筛记录…' : '交给 AI 初筛';
    $('#save-prefs-btn').disabled = !!busy;
    $('#start-search-btn').disabled = lockSearch;
    if (nlBtn) nlBtn.disabled = !!busy;
    const researchBtn = $('#research-btn');
    if (researchBtn) {
      researchBtn.disabled = lockSearch || !state.run;
      researchBtn.textContent = busy === 'run'
        ? '正在重新搜索…'
        : (running ? (currentRunning ? '当前轮还在找岗位…' : '有轮次还在找岗位…') : '重新搜索');
    }
    const lockMsg = running ? runningLockMessage() : '';
    $('#start-search-btn').title = lockMsg;
    if (researchBtn) researchBtn.title = lockMsg;
    const runningHint = $('#search-running-hint');
    if (runningHint) {
      runningHint.textContent = lockMsg;
      runningHint.hidden = !lockMsg;
    }
    const pollBtn = $('#poll-retry-btn');
    if (pollBtn) pollBtn.disabled = !!busy;
    const screenRetryBtn = $('#inline-screen-retry-btn');
    if (screenRetryBtn) screenRetryBtn.disabled = !!busy;
  }

  function updateSelectionUI() {
    const matchedCount = getMatchedItems().length;
    const count = state.selected.size;
    const selectedRejected = getSelectableItems().filter(function (it) {
      return state.selected.has(itemId(it)) && !isMatched(it);
    }).length;
    $('#selected-count').textContent = '已选 ' + count + ' 条' +
      (selectedRejected ? '（含未通过 ' + selectedRejected + ' 条）' : '');
    $('#select-all-btn').disabled = !!state.busy || matchedCount === 0;
    $('#clear-selection-btn').disabled = !!state.busy || count === 0;
    pickBoxes().forEach(function (cb) {
      cb.disabled = !!state.busy || !cb.dataset.pick;
    });
    $('#import-btn').disabled = !!state.busy || count === 0;
    $('#screen-btn').disabled = !!state.busy || count === 0;
  }

  function setBusy(kind) {
    state.busy = kind || '';
    const form = $('#search-form');
    if (state.busy) form.setAttribute('aria-busy', 'true');
    else form.removeAttribute('aria-busy');
    $('#search-progress').hidden = state.busy !== 'run';
    updateSelectionUI();
    renderButtons();
    renderPollNotice();
    renderScreenNotice();
  }

  function setFilter(f) {
    state.filter = f === 'all' ? 'all' : 'matched';
    renderResult();
  }

  function pickBoxes() {
    return $$('#result-items input[data-pick]').concat($$('#rejected-items input[data-pick]'));
  }

  function syncPickBoxes() {
    pickBoxes().forEach(function (cb) {
      cb.checked = state.selected.has(cb.dataset.pick);
    });
  }

  function selectAllMatched() {
    if (state.busy) return;
    state.selected = new Set(getMatchedItems().map(itemId).filter(Boolean));
    syncPickBoxes();
    updateSelectionUI();
  }

  function clearSelection() {
    if (state.busy) return;
    state.selected = new Set();
    syncPickBoxes();
    updateSelectionUI();
  }

  /* ---------- 读取 / 轮询 ---------- */

  function stopPoll() {
    if (state.pollTimer) {
      clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function resetPollState() {
    stopPoll();
    state.pollFailures = 0;
    state.pollStopped = false;
    state.pollError = '';
    state.pollRetryKind = '';
    state.pollRetryRunId = '';
  }

  function pollBackoff(failures) {
    const n = Math.max(1, Number(failures) || 1);
    return Math.min(POLL_MS * Math.pow(2, n), POLL_MAX_MS);
  }

  function schedulePoll(delay) {
    stopPoll();
    const run = state.run;
    if (!run || run.status !== 'running' || !run.id) return;
    if (state.pollStopped) return;
    const id = run.id;
    const wait = (typeof delay === 'number' && delay > 0) ? delay : POLL_MS;
    state.pollTimer = setTimeout(function () {
      state.pollTimer = null;
      if (!state.run || state.run.id !== id) return;
      loadRun(id, true);
    }, wait);
  }

  async function loadRun(id, preserveSelection) {
    const seq = ++state.runSeq;
    try {
      const data = await getJson('/api/search/' + encodeURIComponent(id));
      // 迟到的旧响应（已切换到别的轮次或重新搜索）直接丢弃。
      if (seq !== state.runSeq) return;
      const run = data.run || null;
      if (!run || String(run.id) !== String(id)) {
        throw new Error('后台返回的记录与所选轮次不一致，请重试。');
      }
      const same = !!(run && state.run && state.run.id === run.id);
      if (!same) {
        state.filter = 'matched';
        clearResultMessages();
      }
      state.pollFailures = 0;
      state.pollStopped = false;
      state.pollError = '';
      state.pollRetryKind = '';
      state.pollRetryRunId = '';
      setRun(run, !(preserveSelection && same), true);
      rememberRun(run);
      renderAll();
      if (run.status === 'running') schedulePoll();
      else stopPoll();
      syncInlineScreenForRun(run.id);
    } catch (err) {
      if (seq !== state.runSeq) return;
      const msg = err.message || String(err);
      const current = !!(state.run && String(state.run.id) === String(id));
      if (current && state.run.status === 'running') {
        // 轮询失败：保留上一次成功读到的结果，有限退避后重试；连续失败到上限才暂停。
        state.pollFailures += 1;
        state.pollError = msg;
        state.pollRetryKind = 'poll';
        state.pollRetryRunId = id;
        if (state.pollFailures >= POLL_MAX_FAILURES) {
          state.pollStopped = true;
          stopPoll();
        } else {
          state.pollStopped = false;
          schedulePoll(pollBackoff(state.pollFailures));
        }
      } else {
        // 切换轮次/初次读取失败：不自动重试，给出明确的「重试读取」入口。
        // 上一轮的结果会继续留在页面上；重新点上一轮或点「重试读取」即可恢复读取。
        stopPoll();
        state.pollStopped = true;
        state.pollError = msg;
        state.pollRetryKind = 'load';
        state.pollRetryRunId = String(id);
      }
      // 失败也要马上刷新结果区/摘要和提示：初始详情读取失败时不能继续显示「正在读取」或误报「没有抓到岗位」。
      renderResult();
      if (state.formCollapsed) renderSearchSummary();
      renderPollNotice();
    }
  }

  async function retryRun() {
    if (state.busy) return;
    const id = state.pollRetryRunId || (state.run && state.run.id) || '';
    if (!id) return;
    stopPoll();
    state.pollError = '';
    state.pollRetryKind = '';
    state.pollStopped = false;
    state.pollFailures = 0;
    renderPollNotice();
    renderButtons();
    await loadRun(id, true);
  }

  // 切换历史轮次：立刻清掉旧轮的 AI 初筛和轮询定时器，并让在途的旧响应失效。
  async function switchRun(id) {
    const target = String(id || '');
    if (!target || state.busy) return;
    // 当前轮正在显示时一般无需重复读取；只有在读取出错（比如切到另一轮失败）时，
    // 再点当前这一轮才需要重新加载，把读取和轮询恢复起来。
    if (state.run && String(state.run.id) === target && !state.pollError) return;
    resetPollState();
    state.runSeq += 1;
    clearResultMessages();
    clearInlineScreen();
    // 新轮次读到之前保留当前结果，避免页面空白；读到后 loadRun 会整体替换。
    await loadRun(target, false);
  }

  /* ---------- 同页 AI 初筛 ---------- */

  function stopScreenPoll() {
    if (state.screenPollTimer) {
      clearTimeout(state.screenPollTimer);
      state.screenPollTimer = null;
    }
  }

  function screenStatusLabel(s) {
    return { running: '进行中', done: '已完成', partial: '部分完成', error: '中断' }[s] || (s ? String(s) : '尚未运行');
  }

  function screenCounts(run) {
    const out = { '推荐': 0, '可看': 0, '跳过': 0, '未判断': 0 };
    const items = (run && run.items) || [];
    const given = (run && run.counts && typeof run.counts === 'object') ? run.counts : null;
    if (!items.length && given) {
      ['推荐', '可看', '跳过', '未判断'].forEach(function (g) { out[g] = toCount(given[g], 0); });
      return out;
    }
    items.forEach(function (it) {
      const g = (it && (it.grade === '推荐' || it.grade === '可看' || it.grade === '跳过')) ? it.grade : '未判断';
      out[g] += 1;
    });
    return out;
  }

  function screenItemHtml(it) {
    const item = (it && typeof it === 'object') ? it : {};
    const grade = (item.grade === '推荐' || item.grade === '可看' || item.grade === '跳过') ? item.grade : '未判断';
    const title = escHtml(item.title || '未命名岗位');
    const titleHTML = item.id
      ? '<button type="button" class="search-job-open screen-job-open" data-job-preview="' + escHtml(item.id) + '" aria-haspopup="dialog" aria-label="查看「' + title + '」的已抓取信息" title="在工作台内查看已抓取的信息，不跳转原平台">' + title + '<span class="search-preview-cue">速览</span></button>'
      : title;
    const meta = [item.company || '公司未写', item.location || '地点未写', item.salary || '薪资未写'].join(' · ');
    const action = item.job_id
      ? '<a class="btn btn-small" href="/job/' + encodeURIComponent(String(item.job_id)) + '">查看岗位 →</a>'
      : '<button class="btn btn-small btn-primary" type="button" data-inline-import="' + escHtml(item.id || '') + '">入库为岗位</button>';
    const deep = item.deep_state === 'done'
      ? '<p class="screen-deep-note">已按完整 JD 复评' + (item.deep_jd_chars ? ' · ' + escHtml(item.deep_jd_chars) + ' 字 JD' : '') + '</p>'
      : '';
    return '<article class="screen-item">' +
      '<div class="screen-item-top">' +
        '<div class="screen-item-main">' +
          '<h3>' + titleHTML + '</h3>' +
          '<div class="screen-item-meta">' + escHtml(meta) + '</div>' +
          '<div class="screen-item-headline"><span class="screen-grade" data-grade="' + grade + '">' + grade + '</span>' +
            (item.fit != null ? '<span class="hint">匹配度 ' + escHtml(item.fit) + ' / 100</span>' : '') +
          '</div>' +
          '<p class="screen-reason">' + escHtml(item.reason || 'AI 还没有给出理由。') + '</p>' + deep +
        '</div>' +
        '<div class="screen-item-score"><b>' + (item.fit == null ? '—' : escHtml(item.fit)) + '</b><small>初筛匹配</small></div>' +
      '</div>' +
      '<div class="screen-item-actions">' + action +
        '<span class="note">初筛只看了列表卡片，不是完整 JD 评估</span>' +
      '</div>' +
    '</article>';
  }

  function screenBackoff(failures) {
    const n = Math.max(1, Number(failures) || 1);
    return Math.min(SCREEN_POLL_MS * Math.pow(2, n), SCREEN_MAX_MS);
  }

  function screenNoticeInfo() {
    if (!state.screenNotice) return null;
    if (state.screenStopped) {
      return {
        text: '读取这一轮的 AI 初筛结果连续失败 ' + state.screenFailures + ' 次：' + state.screenNotice +
          '。已暂停自动刷新，找岗位结果不受影响；可以点「重试读取」继续。',
        btn: '重试读取',
      };
    }
    return {
      text: '读取这一轮的 AI 初筛结果暂时失败：' + state.screenNotice + '。正在自动重试（第 ' +
        state.screenFailures + ' / ' + SCREEN_MAX_FAILURES + ' 次）…',
      btn: '立即重试',
    };
  }

  function renderScreenNotice() {
    const box = $('#inline-screen-notice');
    if (!box) return;
    const info = screenNoticeInfo();
    if (!info) { box.hidden = true; return; }
    const text = $('#inline-screen-notice-text');
    if (text) text.textContent = info.text;
    const btn = $('#inline-screen-retry-btn');
    if (btn) {
      btn.textContent = info.btn;
      btn.disabled = !!state.busy;
      btn.hidden = !state.screenTargetId && !state.screenForRunId;
    }
    box.hidden = false;
  }

  // 清掉上一轮/上一次搜索的 AI 初筛，包括在途请求和定时器，避免旧结果串到新轮次。
  function clearInlineScreen() {
    stopScreenPoll();
    state.screenSeq += 1;
    state.screenRun = null;
    state.screenForRunId = '';
    state.screenTargetId = '';
    state.screenFailures = 0;
    state.screenStopped = false;
    state.screenNotice = '';
    const box = $('#inline-screen-items');
    if (box) box.innerHTML = '';
    const counts = $('#inline-screen-counts');
    if (counts) counts.innerHTML = '';
    const meta = $('#inline-screen-meta');
    if (meta) meta.textContent = '';
    const err = $('#inline-screen-error');
    if (err) { err.textContent = ''; err.hidden = true; }
    renderInlineScreen();
  }

  function renderInlineScreen() {
    const section = $('#inline-screen');
    if (!section) return;
    const run = state.screenRun;
    const notice = screenNoticeInfo();
    if ((!run || !run.id) && !notice) { section.hidden = true; return; }
    section.hidden = false;
    const body = $('#inline-screen-body');
    const pill = $('#inline-screen-status');
    if (!run || !run.id) {
      if (body) body.hidden = true;
      if (pill) {
        pill.textContent = state.screenStopped ? '读取失败' : '读取中…';
        pill.setAttribute('data-status', state.screenStopped ? 'error' : 'running');
      }
      renderScreenNotice();
      return;
    }
    if (body) body.hidden = false;
    const st = run.status || 'running';
    if (pill) {
      pill.textContent = screenStatusLabel(st);
      pill.setAttribute('data-status', st);
    }
    const counts = screenCounts(run);
    $('#inline-screen-counts').innerHTML = ['推荐', '可看', '跳过', '未判断'].map(function (g) {
      return '<span class="screen-count">' + g + ' <b>' + counts[g] + '</b></span>';
    }).join('');
    const total = (run.items || []).length || toCount(run.total, 0);
    const graded = toCount(run.graded, 0);
    const meta = ['已看 ' + graded + ' / ' + total + ' 条', run.model ? '模型 ' + run.model : ''].filter(Boolean);
    if (run.deep_status === 'running') meta.push('完整 JD 复评中 ' + toCount(run.deep_done, 0) + ' / ' + toCount(run.deep_total, 0));
    $('#inline-screen-meta').textContent = meta.join(' · ');
    const err = $('#inline-screen-error');
    if (run.error) { err.textContent = String(run.error); err.hidden = false; }
    else { err.textContent = ''; err.hidden = true; }
    const box = $('#inline-screen-items');
    const items = (run.items || []).filter(function (it) { return it && (it.grade === '推荐' || it.grade === '可看'); });
    items.sort(function (a, b) {
      const ra = a.grade === '推荐' ? 0 : 1;
      const rb = b.grade === '推荐' ? 0 : 1;
      if (ra !== rb) return ra - rb;
      return (b.fit == null ? -1 : b.fit) - (a.fit == null ? -1 : a.fit);
    });
    if (!items.length) {
      box.innerHTML = '';
      const empty = mk('div', 'placeholder', '这轮没有推荐或可看的岗位。' + (st === 'running' ? 'AI 还在逐条看，结果会出现在这里。' : '可以回完整 AI 初筛页看详情，或重新挑岗位。'));
      box.appendChild(empty);
    } else {
      box.innerHTML = items.map(screenItemHtml).join('');
    }
    renderScreenNotice();
  }

  function scheduleScreenPoll(delay) {
    stopScreenPoll();
    const run = state.screenRun;
    const searchId = state.screenForRunId;
    if (!run || !run.id || !searchId) return;
    if (!state.run || state.run.id !== searchId) return;
    if (run.status !== 'running' && run.deep_status !== 'running') return;
    if (state.screenStopped) return;
    const id = run.id;
    const wait = (typeof delay === 'number' && delay > 0) ? delay : SCREEN_POLL_MS;
    state.screenPollTimer = setTimeout(function () {
      state.screenPollTimer = null;
      if (!state.screenRun || state.screenRun.id !== id) return;
      if (!state.run || state.run.id !== searchId) return;
      loadInlineScreen(id);
    }, wait);
  }

  function scheduleScreenRetry(delay) {
    stopScreenPoll();
    const searchId = state.screenForRunId;
    if (!searchId || !state.run || state.run.id !== searchId) return;
    if (state.screenStopped) return;
    const targetId = state.screenTargetId;
    state.screenPollTimer = setTimeout(function () {
      state.screenPollTimer = null;
      if (!state.screenForRunId || !state.run || state.run.id !== state.screenForRunId) return;
      if (targetId) loadInlineScreen(targetId);
      else lookupInlineScreen(searchId);
    }, delay);
  }

  function screenReadFailed(err) {
    state.screenFailures += 1;
    state.screenNotice = err.message || String(err);
    if (state.screenFailures >= SCREEN_MAX_FAILURES) {
      state.screenStopped = true;
      stopScreenPoll();
    } else {
      state.screenStopped = false;
    }
    renderInlineScreen();
    if (!state.screenStopped) {
      // 读取失败的重试不要求初筛仍在 running：已完成的初筛记录也可能只是
      // 这一次请求失败，同样按退避重读；成功后 scheduleScreenPoll 会按实际状态决定是否继续轮询。
      scheduleScreenRetry(screenBackoff(state.screenFailures));
    }
  }

  async function loadInlineScreen(id) {
    const searchId = state.screenForRunId;
    if (!searchId || !state.run || state.run.id !== searchId) return;
    const target = String(id || state.screenTargetId || '');
    if (!target) return;
    state.screenTargetId = target;
    const seq = ++state.screenSeq;
    try {
      const data = await getJson('/api/screening/' + encodeURIComponent(target));
      if (seq !== state.screenSeq || state.screenForRunId !== searchId) return;
      if (!state.run || state.run.id !== searchId) return;
      state.screenFailures = 0;
      state.screenStopped = false;
      state.screenNotice = '';
      state.screenRun = data.run || null;
      renderInlineScreen();
      scheduleScreenPoll();
    } catch (err) {
      if (seq !== state.screenSeq || state.screenForRunId !== searchId) return;
      if (!state.run || state.run.id !== searchId) return;
      screenReadFailed(err);
    }
  }

  async function lookupInlineScreen(searchId) {
    const sid = String(searchId || state.screenForRunId || '');
    if (!sid || !state.run || state.run.id !== sid || state.screenForRunId !== sid) return;
    const seq = ++state.screenSeq;
    try {
      const data = await getJson('/api/screening');
      if (seq !== state.screenSeq || state.screenForRunId !== sid) return;
      if (!state.run || state.run.id !== sid) return;
      const found = (data.runs || []).filter(function (r) {
        return r && r.source === 'search' && String(r.note || '').indexOf(sid) >= 0;
      })[0];
      state.screenFailures = 0;
      state.screenStopped = false;
      state.screenNotice = '';
      if (!found || !found.id) {
        state.screenRun = null;
        state.screenTargetId = '';
        renderInlineScreen();
        return;
      }
      state.screenTargetId = String(found.id);
      await loadInlineScreen(found.id);
    } catch (err) {
      if (seq !== state.screenSeq || state.screenForRunId !== sid) return;
      if (!state.run || state.run.id !== sid) return;
      screenReadFailed(err);
    }
  }

  function syncInlineScreenForRun(searchId) {
    const sid = String(searchId || '');
    if (!sid) { clearInlineScreen(); return; }
    if (state.screenForRunId === sid) return;
    stopScreenPoll();
    state.screenSeq += 1;
    state.screenForRunId = sid;
    state.screenRun = null;
    state.screenTargetId = '';
    state.screenFailures = 0;
    state.screenStopped = false;
    state.screenNotice = '';
    renderInlineScreen();
    lookupInlineScreen(sid);
  }

  function retryInlineScreen() {
    if (state.busy || !state.run) return;
    const searchId = state.screenForRunId;
    if (!searchId || state.run.id !== searchId) return;
    stopScreenPoll();
    state.screenFailures = 0;
    state.screenStopped = false;
    state.screenNotice = '';
    renderInlineScreen();
    renderButtons();
    if (state.screenTargetId) loadInlineScreen(state.screenTargetId);
    else lookupInlineScreen(searchId);
  }

  async function importInlineScreen(btn) {
    if (state.screenImportBusy || !state.screenRun) return;
    const screenId = state.screenRun.id;
    const searchId = state.screenForRunId;
    state.screenImportBusy = true;
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = '入库中…';
    try {
      const data = await postJson('/api/screening/import', { run_id: screenId, item_id: btn.dataset.inlineImport });
      const stillCurrent = state.screenForRunId === searchId && state.screenRun && state.screenRun.id === screenId;
      state.screenImportBusy = false;
      if (stillCurrent) {
        state.screenRun = data.run || state.screenRun;
        renderInlineScreen();
      }
      toast(data.existed ? '这个岗位已经在岗位库里' : '已入库 — 去岗位详情做完整 AI 评估', 3500);
      if (state.run && state.run.id === searchId) loadRun(searchId, true);
    } catch (err) {
      state.screenImportBusy = false;
      if (btn && btn.isConnected !== false) {
        btn.disabled = false;
        btn.textContent = old;
      }
      toast('入库失败：' + (err.message || err), 4200);
    }
  }

  /* ---------- 动作 ---------- */

  async function parseNatural() {
    if (state.busy) return;
    const text = String($('#f-nl').value || '').trim();
    if (!text) {
      const e = $('#nl-error');
      e.textContent = '先写一句你想找什么，再点「让 AI 识别条件」。';
      e.hidden = false;
      return;
    }

    let current;
    try { current = collectPrefs(false); }
    catch (err) { showFormError(err.message || String(err)); return; }

    clearFormMessages();
    setBusy('nl');
    try {
      const data = await postJson('/api/search/nl', { text: text, current: current });
      if (data.prefs) fillForm(data.prefs);
      const changed = Array.isArray(data.changed) ? data.changed : [];
      const names = changed.map(function (k) { return NL_LABELS[k] || k; });
      const note = $('#nl-note');
      note.textContent = names.length
        ? ('已识别并回填：' + names.join('、') + '。请核对下面的表单，再保存条件或开始找岗位。')
        : '没有识别出要改的条件：现在的表单内容已经符合这句话。可以换个说法再试。';
      note.hidden = false;
    } catch (err) {
      const e = $('#nl-error');
      e.textContent = 'AI 没识别成：' + (err.message || String(err));
      e.hidden = false;
    } finally {
      setBusy('');
    }
  }

  async function savePrefs() {
    if (state.busy) return;
    let prefs;
    try { prefs = collectPrefs(false); }
    catch (err) { showFormError(err.message || String(err)); return; }

    clearFormMessages();
    setBusy('save');
    try {
      const data = await postJson('/api/search/prefs', prefs);
      if (data.prefs) {
        state.prefs = data.prefs;
        fillForm(data.prefs);
      }
      const now = new Date();
      $('#prefs-hint').textContent = '上次保存 ' + pad2(now.getHours()) + ':' + pad2(now.getMinutes());
      showFormNote('条件已保存，下次打开会自动填回。');
    } catch (err) {
      showFormError('保存条件失败：' + (err.message || err));
    } finally {
      setBusy('');
    }
  }

  async function startSearch() {
    if (state.busy) return;
    const running = activeRunningRun();
    if (running) {
      // 按钮虽已禁用，表单回车/程序触发仍可能进来；这里再守一次，避免并发轮次和误导性的后端报错。
      toast(runningLockMessage(), 4500);
      return;
    }
    let prefs;
    try { prefs = collectPrefs(true); }
    catch (err) {
      if (state.formCollapsed) setFormCollapsed(false);
      showFormError(err.message || String(err));
      return;
    }

    clearFormMessages();
    clearResultMessages();
    resetPollState();
    state.runSeq += 1;
    clearInlineScreen();
    setBusy('run');
    try {
      const data = await postJson('/api/search/run', { token: state.token, prefs: prefs });
      const run = data.run || null;
      state.filter = 'matched';
      state.pollFailures = 0;
      state.pollStopped = false;
      state.pollError = '';
      state.pollRetryKind = '';
      state.pollRetryRunId = '';
      setRun(run, true, true);
      if (run) rememberRun(run);
      renderAll();
      if (run) {
        setFormCollapsed(true);
        const c = runCounts(run);
        if (run.status === 'running') {
          toast('已开始读取，完成后会自动更新', 3000);
          schedulePoll();
        } else if (run.status === 'error') {
          toast('找岗位出错：' + (toText(run.error) || '后台没有给出原因'), 5000);
        } else {
          toast('读取完成：抓取 ' + c.fetched + ' 条，命中 ' + c.matched + ' 条', 3600);
        }
        if (run.id) syncInlineScreenForRun(run.id);
        const target = $('#result-section');
        if (target && target.scrollIntoView) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    } catch (err) {
      const msg = err.message || String(err);
      if (state.formCollapsed) setFormCollapsed(false);
      showFormError('找岗位失败：' + msg);
      toast('找岗位失败：' + msg, 5000);
      if (state.run) {
        syncInlineScreenForRun(state.run.id);
        if (state.run.status === 'running') schedulePoll();
      }
    } finally {
      setBusy('');
    }
  }

  async function importSelected() {
    if (state.busy || !state.run) return;
    const ids = Array.from(state.selected);
    if (!ids.length) { showResultError('先勾选要导入的岗位。'); return; }

    clearResultMessages();
    setBusy('import');
    try {
      const runId = state.run.id;
      const data = await postJson('/api/search/import', {
        token: state.token,
        run_id: runId,
        ids: ids,
      });
      const added = toCount(data.imported, 0);
      const existed = toCount(data.existed, 0);
      const total = added + existed;

      if (data.run && Array.isArray(data.run.items)) {
        setRun(data.run, false, true);
        rememberRun(data.run);
        renderAll();
      } else {
        await loadRun(runId, true);
      }

      const text = '导入 ' + total + ' 条（新增 ' + added + '，已存在 ' + existed + '）';
      $('#import-success-text').textContent = text;
      $('#import-success').hidden = false;
      toast(text, 4500);
    } catch (err) {
      const msg = err.message || String(err);
      showResultError('导入失败：' + msg);
      toast('导入失败：' + msg, 4500);
    } finally {
      setBusy('');
    }
  }

  async function sendToScreening() {
    if (state.busy || !state.run) return;
    const ids = Array.from(state.selected);
    if (!ids.length) { showResultError('先勾选要交给 AI 初筛的岗位。'); return; }

    clearResultMessages();
    setBusy('screen');
    const runId = state.run.id;
    try {
      const data = await postJson('/api/search/screen', {
        token: state.token,
        run_id: runId,
        ids: ids,
      });
      if (!state.run || state.run.id !== runId) return;
      stopScreenPoll();
      state.screenSeq += 1;
      state.screenForRunId = runId;
      state.screenRun = data.run || null;
      state.screenTargetId = (state.screenRun && state.screenRun.id) ? String(state.screenRun.id) : '';
      state.screenFailures = 0;
      state.screenStopped = false;
      state.screenNotice = '';
      renderInlineScreen();
      if (state.screenTargetId) loadInlineScreen(state.screenTargetId);
      $('#screen-success-text').textContent = '已把选中的 ' + ids.length + ' 条岗位交给 AI 初筛，结果会显示在下面。';
      $('#screen-success').hidden = false;
      toast('已交给 AI 初筛，结果会显示在下面', 3600);
      const inline = $('#inline-screen');
      if (inline && inline.scrollIntoView) inline.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (err) {
      const msg = err.message || String(err);
      showResultError('交给 AI 初筛失败：' + msg);
      toast('交给 AI 初筛失败：' + msg, 4500);
    } finally {
      setBusy('');
    }
  }

  /* ---------- 不合适记录 ---------- */

  function findRunItem(id) {
    return runItems(state.run).filter(function (it) { return itemId(it) === String(id); })[0] || null;
  }

  function openExcludeDialog(id) {
    if (state.excludeBusy) return;
    const it = findRunItem(id);
    const dlg = $('#exclude-dialog');
    if (!it || !dlg) return;
    state.excludeTarget = it;
    $('#exclude-target').textContent = (toText(it.title) || '未命名岗位') +
      (toText(it.company) ? ' · ' + toText(it.company) : '');
    $('#exclude-reason').value = '';
    $('#exclude-error').textContent = '';
    if (typeof dlg.showModal === 'function') {
      if (!dlg.open) dlg.showModal();
    } else {
      dlg.setAttribute('open', '');
    }
    setTimeout(function () { const r = $('#exclude-reason'); if (r) r.focus(); }, 20);
  }

  function closeExcludeDialog() {
    const dlg = $('#exclude-dialog');
    if (dlg && dlg.open) dlg.close();
    state.excludeTarget = null;
    const err = $('#exclude-error');
    if (err) err.textContent = '';
  }

  async function submitExclude(ev) {
    if (ev) ev.preventDefault();
    const item = state.excludeTarget;
    if (!item || state.excludeBusy || !state.run) return;
    const input = $('#exclude-reason');
    const reason = String(input.value || '').trim();
    const errEl = $('#exclude-error');
    errEl.textContent = '';
    if (!reason) {
      errEl.textContent = '先写一下为什么不合适（1–240 字），这样以后 AI 才有记录。';
      input.focus();
      return;
    }
    if (reason.length > 240) {
      errEl.textContent = '原因最多 240 字，缩短一点再保存。';
      input.focus();
      return;
    }
    const btn = $('#exclude-submit');
    state.excludeBusy = true;
    btn.disabled = true;
    btn.textContent = '正在记录…';
    try {
      const data = await postJson('/api/search/exclude', {
        token: state.token,
        run_id: state.run.id,
        item_id: itemId(item),
        reason: reason,
      });
      if (Array.isArray(data.exclusions)) state.exclusions = data.exclusions;
      if (data.run) {
        setRun(data.run, false, true);
        rememberRun(data.run);
      }
      closeExcludeDialog();
      renderAll();
      toast('已记录不合适，这条已从本轮隐藏，以后找岗位也会过滤。', 3800);
    } catch (err) {
      errEl.textContent = '没记上：' + (err.message || String(err));
    } finally {
      state.excludeBusy = false;
      btn.disabled = false;
      btn.textContent = '记录不合适，以后不再出现';
    }
  }

  async function removeExclusion(id) {
    if (state.excludeBusy) return;
    const rec = (state.exclusions || []).filter(function (x) { return String(x.id) === String(id); })[0] || null;
    const name = rec ? (toText(rec.title) || '这个岗位') : '这个岗位';
    if (typeof window.confirm === 'function' &&
        !window.confirm('撤销对「' + name + '」的不合适记录？以后找岗位时它又会参与筛选。')) return;
    state.excludeBusy = true;
    try {
      const data = await postJson('/api/search/exclude/remove', {
        token: state.token,
        exclusion_id: String(id),
        run_id: (state.run && state.run.id) || '',
      });
      if (Array.isArray(data.exclusions)) state.exclusions = data.exclusions;
      if (data.run) {
        setRun(data.run, false, true);
        rememberRun(data.run);
      }
      renderAll();
      toast('已撤销。这条在本轮结果里恢复显示，以后找岗位也不再过滤。', 3800);
    } catch (err) {
      showResultError('撤销失败：' + (err.message || String(err)));
    } finally {
      state.excludeBusy = false;
    }
  }

  function renderExclusions() {
    const section = $('#exclusion-section');
    const box = $('#exclusion-list');
    if (!section || !box) return;
    const rows = Array.isArray(state.exclusions) ? state.exclusions : [];
    clear(box);
    const cnt = $('#exclusion-count');
    if (cnt) cnt.textContent = rows.length ? '（' + rows.length + ' 条）' : '';
    section.hidden = !rows.length;
    rows.forEach(function (ex) {
      if (!ex || typeof ex !== 'object') return;
      const row = mk('div', 'search-exclusion-row');
      const main = mk('div', 'search-exclusion-main');
      main.appendChild(mk('b', 'search-exclusion-title', toText(ex.title) || '（未命名岗位）'));
      const sub = [];
      if (toText(ex.company)) sub.push(toText(ex.company));
      if (toText(ex.location)) sub.push(toText(ex.location));
      if (sub.length) main.appendChild(mk('span', 'search-exclusion-sub', sub.join(' · ')));
      main.appendChild(mk('p', 'search-exclusion-reason', '原因：' + (toText(ex.reason) || '（没写）')));
      row.appendChild(main);
      const side = mk('div', 'search-exclusion-side');
      side.appendChild(mk('span', 'hint', fmtTime(ex.updated_at || ex.created_at || '')));
      if (ex.id) {
        const b = mk('button', 'linklike search-exclusion-undo', '撤销');
        b.type = 'button';
        b.dataset.undoExclusion = String(ex.id);
        b.title = '撤销后，以后找岗位时它又会参与筛选';
        side.appendChild(b);
      }
      row.appendChild(side);
      box.appendChild(row);
    });
  }

  /* ---------- 初始化 ---------- */

  function renderAll() {
    renderEnv();
    renderResult();
    renderInlineScreen();
    renderHistory();
    renderExclusions();
    const toggle = $('#search-form-toggle');
    const summary = $('#search-form-summary');
    if (toggle) toggle.hidden = !state.loaded || !state.run;
    if (summary) {
      summary.hidden = !state.formCollapsed || !state.loaded;
      if (state.formCollapsed && state.loaded) renderSearchSummary();
    }
    renderPollNotice();
    renderButtons();
  }

  async function loadSearch() {
    try {
      const data = await getJson('/api/search');
      state.configured = !!data.configured;
      state.aiConfigured = !!data.ai_configured;
      state.model = toText(data.model);
      state.browserRunning = !!data.browser_running;
      state.prefs = (data.prefs && typeof data.prefs === 'object') ? data.prefs : {};
      fillForm(state.prefs);

      state.loaded = true;
      state.loadFailed = false;
      state.runs = Array.isArray(data.runs) ? data.runs.slice() : [];
      state.exclusions = Array.isArray(data.exclusions) ? data.exclusions.slice() : [];
      state.filter = 'matched';
      resetPollState();
      state.runSeq += 1;
      clearInlineScreen();

      const run = data.latest || null;
      const needsRunDetail = !!(run && run.id && (!Array.isArray(run.items) || !run.criteria));
      setRun(run, true, !needsRunDetail);
      if (run) rememberRun(run);
      $('#prefs-hint').textContent = '已载入本机保存的条件';
      renderAll();

      let detailSeq = 0;
      if (needsRunDetail) {
        // loadRun 会把 runSeq 再 +1；记下这次初始详情读取对应的序号。
        detailSeq = state.runSeq + 1;
        await loadRun(run.id, false);
      } else if (run && run.status === 'running') {
        schedulePoll();
      }
      // await 期间用户可能已切到别的轮次（或开始了新搜索）：旧续体不得再折叠表单/清掉新轮的初筛。
      if (run && run.id && state.run && String(state.run.id) === String(run.id) &&
          (!needsRunDetail || state.runSeq === detailSeq)) {
        setFormCollapsed(true);
        syncInlineScreenForRun(run.id);
      }
    } catch (err) {
      state.loaded = false;
      state.loadFailed = true;
      state.runSeq += 1;
      renderAll();
      showFormError('读取找岗位设置失败：' + (err.message || err));
    }
  }

  function bind() {
    const formToggle = $('#search-form-toggle');
    if (formToggle) formToggle.addEventListener('click', function () {
      setFormCollapsed(!state.formCollapsed);
    });
    $('#search-form').addEventListener('input', function () {
      if (state.formCollapsed) renderSearchSummary();
    });
    $('#search-form').addEventListener('submit', function (ev) {
      ev.preventDefault();
      startSearch();
    });
    const researchBtn = $('#research-btn');
    if (researchBtn) researchBtn.addEventListener('click', function () { startSearch(); });
    const pollRetryBtn = $('#poll-retry-btn');
    if (pollRetryBtn) pollRetryBtn.addEventListener('click', function () { retryRun(); });
    const screenRetryBtn = $('#inline-screen-retry-btn');
    if (screenRetryBtn) screenRetryBtn.addEventListener('click', function () { retryInlineScreen(); });
    $('#save-prefs-btn').addEventListener('click', savePrefs);
    $('#nl-parse-btn').addEventListener('click', parseNatural);
    $('#f-nl').addEventListener('keydown', function (ev) {
      if ((ev.metaKey || ev.ctrlKey) && ev.key === 'Enter') { ev.preventDefault(); parseNatural(); }
    });

    $('#filter-matched-btn').addEventListener('click', function () { setFilter('matched'); });
    $('#filter-all-btn').addEventListener('click', function () { setFilter('all'); });

    $('#select-all-btn').addEventListener('click', selectAllMatched);
    $('#clear-selection-btn').addEventListener('click', clearSelection);

    function onPickChange(ev) {
      const cb = ev.target;
      if (!cb || !cb.matches || !cb.matches('input[data-pick]')) return;
      const id = cb.dataset.pick || '';
      if (!id) return;
      if (cb.checked) state.selected.add(id); else state.selected.delete(id);
      updateSelectionUI();
    }
    $('#result-items').addEventListener('change', onPickChange);
    $('#rejected-items').addEventListener('change', onPickChange);

    $('#import-btn').addEventListener('click', importSelected);
    $('#screen-btn').addEventListener('click', sendToScreening);

    const inlineItems = $('#inline-screen-items');
    if (inlineItems) inlineItems.addEventListener('click', function (ev) {
      const btn = ev.target.closest ? ev.target.closest('[data-inline-import]') : null;
      if (btn) importInlineScreen(btn);
    });

    $('#result-items').addEventListener('click', function (ev) {
      const b = ev.target.closest ? ev.target.closest('[data-exclude-item]') : null;
      if (b) openExcludeDialog(b.dataset.excludeItem);
    });
    $('#rejected-items').addEventListener('click', function (ev) {
      const b = ev.target.closest ? ev.target.closest('[data-exclude-item]') : null;
      if (b) openExcludeDialog(b.dataset.excludeItem);
    });
    $('#exclusion-list').addEventListener('click', function (ev) {
      const b = ev.target.closest ? ev.target.closest('[data-undo-exclusion]') : null;
      if (b) removeExclusion(b.dataset.undoExclusion);
    });

    $('#exclude-form').addEventListener('submit', submitExclude);
    $('#exclude-close').addEventListener('click', closeExcludeDialog);
    $('#exclude-cancel').addEventListener('click', closeExcludeDialog);
    $('#exclude-presets').addEventListener('click', function (ev) {
      const b = ev.target.closest ? ev.target.closest('[data-exclude-reason]') : null;
      if (!b) return;
      const input = $('#exclude-reason');
      input.value = b.dataset.excludeReason || b.textContent || '';
      input.focus();
    });

    function handleJobPreviewClick(ev) {
      const btn = ev.target && ev.target.closest ? ev.target.closest('[data-job-preview]') : null;
      if (!btn) return;
      ev.preventDefault();
      openJobPreview(btn.dataset.jobPreview, btn);
    }
    [$('#result-items'), $('#rejected-items'), $('#inline-screen-items')].forEach(function (box) {
      if (box) box.addEventListener('click', handleJobPreviewClick);
    });
    const previewDlg = $('#job-preview-dialog');
    if (previewDlg) {
      previewDlg.addEventListener('close', function () {
        const opener = state.previewOpener;
        state.previewOpener = null;
        state.previewItem = null;
        if (opener && document.body && document.body.contains && document.body.contains(opener) &&
            typeof opener.focus === 'function') opener.focus();
      });
      previewDlg.addEventListener('click', function (ev) {
        if (ev.target === previewDlg) closeJobPreview();
      });
    }
    const previewClose = $('#job-preview-close');
    if (previewClose) previewClose.addEventListener('click', closeJobPreview);
    const previewDone = $('#job-preview-done');
    if (previewDone) previewDone.addEventListener('click', closeJobPreview);
    const previewCopy = $('#job-preview-copy');
    if (previewCopy) previewCopy.addEventListener('click', copyPreviewLink);

    $('#run-history').addEventListener('click', function (ev) {
      const row = ev.target.closest ? ev.target.closest('[data-run-id]') : null;
      if (!row || state.busy) return;
      switchRun(row.dataset.runId);
    });
  }

  async function init() {
    bind();
    try {
      const cfg = await getJson('/api/config');
      state.token = cfg.capture_token || '';
    } catch (err) {
      showFormError('读取本机配置失败：' + (err.message || err));
    }
    await loadSearch();
  }

  init();
})();
