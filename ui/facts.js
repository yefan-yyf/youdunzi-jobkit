/* 独立事实账本页（/facts）。vanilla JS，无第三方依赖。
   所有用户原文 / 来源 / 模型之外的文本一律用 textContent 写入，不使用 innerHTML。
   依赖（由 jobkit.py 提供）：
     GET  /api/facts           -> jobkit_fact_ledger.ledger_state(job_id)
     POST /api/facts/sync      -> sync_ledger()
     POST /api/facts/confirm   -> confirm_fact(id, confirmed, note)
     POST /api/facts/check     -> text 为空时 check_resume，否则 check_text   */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };

  var state = {
    token: '',
    jobId: '',
    payload: null,
    search: '',
    category: 'all',
    status: 'all',
    checkFilter: 'all',
    checkResult: null,
    checkStale: false,
    textCheck: null,
    textStale: false,
    record: false,
    busy: false,
    toastTimer: null
  };

  var CHECK_META = {
    supported: { label: '底稿支持', pill: 'fact-pill-good' },
    partial: { label: '部分支持', pill: 'fact-pill-warn' },
    resume_only: { label: '仅当前简历', pill: 'fact-pill-info' },
    unverified: { label: '无法判断', pill: 'fact-pill-violet' },
    unsupported: { label: '未找到依据', pill: 'fact-pill-bad' }
  };
  var CHECK_TABS = [
    { key: 'all', label: '全部' },
    { key: 'unsupported', label: '未找到依据' },
    { key: 'unverified', label: '无法判断' },
    { key: 'resume_only', label: '仅当前简历' },
    { key: 'partial', label: '部分支持' },
    { key: 'supported', label: '底稿支持' }
  ];

  // ------------------------------------------------------------ 基础工具
  function mk(tag, cls, text) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined && text !== null) el.textContent = String(text);
    return el;
  }

  function clear(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }

  function show(node, on) { if (node) node.hidden = !on; }

  function num(v) {
    var n = Number(v);
    return isFinite(n) ? n : 0;
  }

  function shortHash(s) {
    s = String(s || '');
    return s ? s.slice(0, 12) : '—';
  }

  function fmtTime(s) {
    s = String(s || '');
    if (!s) return '—';
    return s.replace('T', ' ').slice(0, 19);
  }

  function setError(msg) {
    var box = $('errorBox');
    if (!box) return;
    if (msg) { box.textContent = String(msg); box.hidden = false; }
    else { box.textContent = ''; box.hidden = true; }
  }

  function setNotice(msg) {
    var box = $('noticeBox');
    if (!box) return;
    if (msg) { box.textContent = String(msg); box.hidden = false; }
    else { box.textContent = ''; box.hidden = true; }
  }

  function toast(msg) {
    var box = $('toast');
    if (!box) return;
    box.textContent = String(msg);
    box.hidden = false;
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () { box.hidden = true; }, 4200);
  }

  // ------------------------------------------------------------ 网络
  function parseResponse(r) {
    return r.text().then(function (t) {
      var data = null;
      try { data = t ? JSON.parse(t) : null; } catch (e) { data = null; }
      if (!r.ok) {
        var msg = (data && (data.error || data.message)) || ('请求失败（HTTP ' + r.status + '）');
        throw new Error(msg);
      }
      if (!data || typeof data !== 'object') throw new Error('服务返回的不是 JSON，请确认工作台服务已更新。');
      if (data.ok === false) throw new Error(data.error || '请求失败');
      return data;
    });
  }

  function getJson(url) {
    return fetch(url, { headers: { 'Accept': 'application/json' }, cache: 'no-store' })
      .then(parseResponse)
      .catch(function (err) {
        if (err && err.name === 'TypeError') throw new Error('连接工作台失败：' + (err.message || '网络错误'));
        throw err;
      });
  }

  function postJson(url, body) {
    var payload = Object.assign({}, body || {}, { token: state.token || '' });
    return fetch(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'X-Jobkit-Token': state.token || ''
      },
      body: JSON.stringify(payload)
    }).then(parseResponse)
      .catch(function (err) {
        if (err && err.name === 'TypeError') throw new Error('连接工作台失败：' + (err.message || '网络错误'));
        throw err;
      });
  }

  function factsUrl() {
    var q = state.jobId ? ('?job=' + encodeURIComponent(state.jobId)) : '';
    return '/api/facts' + q;
  }

  function reloadState() {
    return getJson(factsUrl()).then(function (data) { state.payload = data; return data; });
  }

  // ------------------------------------------------------------ 按钮状态
  function refreshButtons() {
    var p = state.payload;
    var ready = !!(p && p.initialized);
    var hasResume = !!(p && p.current_resume && p.current_resume.available);
    if ($('syncBtn')) $('syncBtn').disabled = state.busy;
    if ($('textCheckBtn')) $('textCheckBtn').disabled = state.busy || !ready;
    if ($('checkBtn')) {
      $('checkBtn').disabled = state.busy || !ready || !hasResume;
      $('checkBtn').title = !ready ? '先点「一键同步」生成账本'
        : (!hasResume ? '还没有当前在线简历，请先到简历库设置' : '用当前在线简历逐句核对账本（不会修改简历）');
    }
    Array.prototype.forEach.call(document.querySelectorAll('#factList button.fact-action-btn'), function (b) {
      b.disabled = !!state.busy;
    });
    if ($('recordCheck')) $('recordCheck').disabled = !!state.busy;
  }

  function setBusy(on) {
    state.busy = !!on;
    refreshButtons();
  }

  // ------------------------------------------------------------ 概览
  function renderOverview() {
    var p = state.payload;
    if (!p) return;
    var st = p.stats || {};
    $('statTotal').textContent = num(st.total);
    $('statUsable').textContent = num(st.usable);
    $('statUsable').title = '可作核对依据 ' + num(st.usable) + ' 条；其中可写进简历 ' + num(st.usable_resume) + ' 条';
    $('statConfirmed').textContent = num(st.confirmed);
    $('statConfirmed').title = '本人确认且可作依据 ' + num(st.confirmed) + ' 条；全部已确认 ' + num(st.confirmed_total) + ' 条';
    $('statBlocked').textContent = num(st.blocked);
    $('statBlocked').title = '不可作核对依据 ' + num(st.blocked) + ' 条；另有 ' + num(st.not_for_resume) + ' 条仅面试口径 / 不写简历';

    var pct = num(st.progress_pct);
    if (pct < 0) pct = 0;
    if (pct > 100) pct = 100;
    $('progressFill').style.width = pct + '%';
    $('progressBar').setAttribute('aria-valuenow', String(Math.round(pct)));
    $('progressLabel').textContent = '本人确认进度：' + num(st.confirmed) + ' / ' + num(st.usable)
      + ' 条可作依据的事实（' + pct + '%）。确认只写账本，不改源文档。';

    var meta = '';
    if (p.initialized) {
      meta = '最近同步：' + fmtTime(p.ledger_updated_at) + ' · 账本 ' + (p.ledger_path || 'data/fact_ledger.json')
        + ' · ' + num((p.sources || []).length) + ' 份来源';
    } else {
      meta = '账本尚未初始化。点「一键同步」后，会从事实底稿和当前在线简历生成 ' + (p.ledger_path || 'data/fact_ledger.json') + '。';
    }
    $('ledgerMeta').textContent = meta;

    var resume = p.current_resume || {};
    var hint = '单一事实底稿 + 当前在线简历。';
    if (resume.available) {
      hint += ' 当前在线简历：' + (resume.title || resume.name || '已设置') + '（' + num(resume.chars) + ' 字）。';
    } else {
      hint += ' 还没有当前在线简历；仍可先同步事实底稿，但「用当前简历对账」要等设置简历后才能用。';
    }
    if (p.initialized && p.needs_sync) hint += ' 源文档指纹与账本不一致，请「一键同步」重新索引。';
    $('syncHint').textContent = hint;

    $('syncBtn').textContent = p.needs_sync && p.initialized ? '一键同步 · 有变更' : '一键同步';
    $('uninitBox').hidden = !!p.initialized;
    if (p.needs_sync && p.initialized) {
      setNotice('源文档在账本生成后有变化；重新同步会更新条目，已保存的本人确认和备注会保留。');
    } else {
      setNotice('');
    }
  }

  function renderSources() {
    var mount = $('sourceList');
    clear(mount);
    var p = state.payload;
    if (!p) return;
    var inited = !!p.initialized;
    (p.sources || []).forEach(function (s) {
      var card = mk('div', 'fact-source-card');
      var title = mk('div', 'fact-source-title');
      title.appendChild(mk('span', null, s.title || s.document || s.key || '来源'));
      var changed = inited && !!s.changed;
      var st = mk('span', 'fact-source-state' + (changed ? ' changed' : ''));
      st.appendChild(mk('span', 'fact-source-dot'));
      st.appendChild(document.createTextNode(!inited ? '尚未生成账本' : (changed ? '源文档已变化，待同步' : '已与账本同步')));
      title.appendChild(st);
      card.appendChild(title);
      card.appendChild(mk('div', 'fact-source-path', s.path || ''));
      var meta = (s.kind === 'facts' ? '事实底稿' : (s.kind === 'resume' ? '当前在线简历' : (s.kind || '来源')))
        + ' · ' + num(s.lines) + ' 行 / ' + num(s.chars) + ' 字 · 当前指纹 ' + shortHash(s.fingerprint);
      if (changed && s.initialized !== false) meta += ' · 账本指纹 ' + (s.indexed_fingerprint || '无');
      if (s.resume_id) meta += ' · 简历 ID ' + s.resume_id;
      card.appendChild(mk('p', 'fact-hint', meta));
      if (changed) card.appendChild(mk('p', 'fact-hint', '账本里的条目还是旧索引；点「一键同步」会按当前源文档重新拆条并去重。'));
      mount.appendChild(card);
    });
    (p.removed_sources || []).forEach(function (s) {
      var card = mk('div', 'fact-source-card');
      var title = mk('div', 'fact-source-title');
      title.appendChild(mk('span', null, s.document || s.key || '已移除来源'));
      title.appendChild(mk('span', 'fact-pill fact-pill-warn', '当前找不到'));
      card.appendChild(title);
      card.appendChild(mk('p', 'fact-hint', '重新同步后，这份来源旧的条目会被移除（身份只按来源文档与原文重算）。'));
      mount.appendChild(card);
    });
  }

  function renderCategoryOptions() {
    var sel = $('categoryFilter');
    if (!sel) return;
    var p = state.payload;
    var cats = (p && p.categories) || [];
    clear(sel);
    var all = mk('option', null, '全部类别'); all.value = 'all'; sel.appendChild(all);
    var found = false;
    cats.forEach(function (c) {
      var opt = mk('option', null, c.label + '（' + c.count + '）');
      opt.value = c.key;
      if (c.key === state.category) found = true;
      sel.appendChild(opt);
    });
    if (!found) state.category = 'all';
    sel.value = state.category;
  }

  // ------------------------------------------------------------ 账本条目
  function isUsable(f) {
    if (f.effective_usable !== undefined) return !!f.effective_usable;
    return !!f.usable || f.status === 'confirmed';
  }

  function isResumeAllowed(f) {
    if (f.effective_resume_allowed !== undefined) return !!f.effective_resume_allowed;
    if (f.resume_allowed) return true;
    return f.status === 'confirmed'
      && (f.category === '旧经历（未确认）' || f.category === '未确认清单');
  }

  function factMatches(f, q, category, status) {
    if (category !== 'all' && f.category !== category) return false;
    var confirmed = f.status === 'confirmed';
    if (status === 'confirmed' && !confirmed) return false;
    if (status === 'unconfirmed' && confirmed) return false;
    if (status === 'blocked' && isUsable(f)) return false;
    if (status === 'usable' && !isUsable(f)) return false;
    if (!q) return true;
    var hay = [
      f.text, f.category, f.source_section, f.source_document,
      f.original, f.line_text, f.locator, f.note, f.source_path
    ];
    (f.sources || []).forEach(function (s) {
      hay.push(s.document, s.section, s.original, s.line_text, s.path, s.locator);
    });
    hay = hay.join('\n').toLowerCase();
    var terms = q.toLowerCase().split(/\s+/).filter(function (x) { return !!x; });
    for (var i = 0; i < terms.length; i++) {
      if (hay.indexOf(terms[i]) < 0) return false;
    }
    return true;
  }

  function factSourceNames(f) {
    var names = [];
    (f.sources || []).forEach(function (s) {
      if (s.document && names.indexOf(s.document) < 0) names.push(s.document);
    });
    if (!names.length && f.source_document) names.push(f.source_document);
    return names;
  }

  function renderOrigin(f) {
    var srcs = f.sources || [];
    var d = mk('details', 'fact-origin');
    d.appendChild(mk('summary', null, '查看原文与来源（' + srcs.length + ' 处）'));
    var wrap = mk('div', 'fact-source-lines');
    if (!srcs.length) {
      wrap.appendChild(mk('p', 'fact-hint', '这条事实没有来源定位，按不可核对处理。'));
    }
    srcs.forEach(function (s) {
      var box = mk('div', 'fact-source-line');
      var head = mk('div', 'fact-source-line-head');
      head.appendChild(mk('strong', null, s.document || (s.doc_key === 'facts' ? '事实底稿.md' : '当前在线简历')));
      head.appendChild(mk('span', null, '第 ' + (s.line == null ? '?' : s.line) + ' 行'));
      if (s.section) head.appendChild(mk('span', null, s.section));
      if (s.kind === 'heading') head.appendChild(mk('span', null, '小标题条目'));
      head.appendChild(mk('span', null, '指纹 ' + shortHash(s.fingerprint)));
      if (s.usable === false) head.appendChild(mk('span', 'fact-pill fact-pill-warn', '未确认区'));
      if (s.resume_allowed === false) head.appendChild(mk('span', 'fact-pill fact-pill-info', '不写进简历'));
      box.appendChild(head);
      if (s.path) box.appendChild(mk('div', 'fact-source-path', s.path));
      var original = s.original || s.line_text || '';
      if (original) {
        box.appendChild(mk('div', 'fact-original-label', '原文片段'));
        box.appendChild(mk('p', 'fact-source-line-text', original));
      }
      if (s.line_text && s.line_text !== original) {
        box.appendChild(mk('div', 'fact-original-label', '原始整行'));
        box.appendChild(mk('p', 'fact-source-line-text', s.line_text));
      }
      if (s.char_start != null && s.char_end != null) {
        box.appendChild(mk('div', 'fact-original-label', '该行内字符位置：' + s.char_start + '–' + s.char_end));
      }
      wrap.appendChild(box);
    });
    d.appendChild(wrap);
    return d;
  }

  function factCard(f) {
    var confirmed = f.status === 'confirmed';
    var usable = isUsable(f);
    var item = mk('article', 'fact-item' + (confirmed ? ' is-confirmed' : '') + (!usable ? ' is-blocked' : ''));
    item.setAttribute('data-fact-id', f.id || '');

    var top = mk('div', 'fact-item-top');
    top.appendChild(mk('div', 'fact-item-text', f.text || ''));
    var tags = mk('div', 'fact-item-tags');
    tags.appendChild(mk('span', 'fact-pill fact-pill-neutral', f.category || '其他'));
    var names = factSourceNames(f);
    if (names.length) tags.appendChild(mk('span', 'fact-pill fact-pill-neutral', '来源：' + names.join(' / ')));
    tags.appendChild(mk('span', 'fact-pill ' + (confirmed ? 'fact-pill-good' : 'fact-pill-neutral'),
      confirmed ? '本人已确认' : '未确认'));
    if (!usable) {
      tags.appendChild(mk('span', 'fact-pill fact-pill-warn', '不可作依据（未确认 / 禁写区）'));
    } else if (!isResumeAllowed(f)) {
      tags.appendChild(mk('span', 'fact-pill fact-pill-info', '面试口径 · 不写进简历'));
    } else {
      tags.appendChild(mk('span', 'fact-pill fact-pill-neutral', '可作核对依据'));
    }
    top.appendChild(tags);
    item.appendChild(top);

    var actions = mk('div', 'fact-item-actions');
    var btn = mk('button', 'btn fact-action-btn' + (confirmed ? '' : ' btn-primary'), confirmed ? '取消「本人确认」' : '本人确认');
    btn.type = 'button';
    btn.title = confirmed ? '只取消账本里的确认状态，不改源文档' : '只把这条记为你已确认，不改事实底稿 / 在线简历';
    btn.addEventListener('click', function () { doConfirm(f.id, !confirmed); });
    actions.appendChild(btn);
    item.appendChild(actions);

    var noteRow = mk('div', 'fact-note-row');
    var input = mk('input');
    input.type = 'text';
    input.maxLength = 500;
    input.value = f.note || '';
    input.placeholder = '本人备注（可选，只写账本）';
    input.setAttribute('aria-label', '给这条事实写本人备注');
    var saveNote = mk('button', 'btn fact-action-btn', f.note ? '更新备注' : '保存备注');
    saveNote.type = 'button';
    saveNote.addEventListener('click', function () { doSaveNote(f.id, input); });
    input.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter') { ev.preventDefault(); doSaveNote(f.id, input); }
    });
    noteRow.appendChild(input);
    noteRow.appendChild(saveNote);
    item.appendChild(noteRow);
    item.appendChild(renderOrigin(f));
    return item;
  }

  function renderFacts() {
    var mount = $('factList');
    clear(mount);
    var p = state.payload;
    var facts = (p && p.facts) || [];
    var shown = 0;
    facts.forEach(function (f) {
      if (!factMatches(f, state.search.trim(), state.category, state.status)) return;
      mount.appendChild(factCard(f));
      shown += 1;
    });
    $('factCount').textContent = facts.length
      ? ('共 ' + facts.length + ' 条' + (shown !== facts.length ? ' · 当前 ' + shown + ' 条' : ''))
      : '';
    $('factFilterHint').textContent = facts.length
      ? (shown === facts.length ? '当前显示全部 ' + shown + ' 条。' : '筛选后显示 ' + shown + ' / ' + facts.length + ' 条。')
      : '还没有账本条目。';
    var empty = $('factEmpty');
    empty.hidden = shown > 0;
    empty.textContent = facts.length ? '当前筛选下没有条目，试试清空搜索或切回「全部类别」。' : '还没有账本条目；先点上面的「一键同步」。';
    refreshButtons();
  }

  // ------------------------------------------------------------ 对账结果展示
  function hardItemText(h) {
    var map = { base: '底稿有据', resume: '仅当前简历', ambiguous: '无法判断', missing: '未找到' };
    return (h.label || '') + '（' + (map[h.level] || h.level || '未标注') + '）';
  }

  function evidenceList(list, title) {
    if (!list || !list.length) return null;
    var d = mk('details', 'fact-check-evidence');
    d.appendChild(mk('summary', null, title + '（' + list.length + ' 条）'));
    list.forEach(function (e) {
      var line = mk('div', 'fact-source-line');
      var head = mk('div', 'fact-source-line-head');
      head.appendChild(mk('strong', null, e.basis === 'base' ? '事实底稿' : '当前在线简历'));
      if (e.source_document) head.appendChild(mk('span', null, e.source_document));
      if (e.source_line != null) head.appendChild(mk('span', null, '第 ' + e.source_line + ' 行'));
      if (e.source_section) head.appendChild(mk('span', null, e.source_section));
      if (e.blocked) head.appendChild(mk('span', 'fact-pill fact-pill-warn', '未确认 / 禁写区'));
      if (e.context_mismatch) head.appendChild(mk('span', 'fact-pill fact-pill-warn', '同值但上下文不符'));
      if (e.match) head.appendChild(mk('span', null, '命中：' + e.match));
      if (e.resume_allowed === false) head.appendChild(mk('span', 'fact-pill fact-pill-info', '不写进简历'));
      line.appendChild(head);
      var original = e.line_text || e.original || e.text || '';
      if (original) line.appendChild(mk('p', 'fact-source-line-text', original));
      if (e.line_text && e.text && e.line_text.indexOf(e.text) < 0) {
        line.appendChild(mk('div', 'fact-original-label', '命中的账本条目：' + e.text));
      } else if (!e.line_text && e.text && original !== e.text) {
        line.appendChild(mk('div', 'fact-original-label', '命中的账本条目：' + e.text));
      }
      d.appendChild(line);
    });
    return d;
  }

  function claimCard(c) {
    var meta = CHECK_META[c.status] || { label: c.status || '未分类', pill: 'fact-pill-neutral' };
    var card = mk('article', 'fact-check-item');
    card.setAttribute('data-status', c.status || '');
    var top = mk('div', 'fact-check-top');
    top.appendChild(mk('div', 'fact-check-text', c.text || ''));
    top.appendChild(mk('span', 'fact-pill ' + meta.pill, meta.label));
    card.appendChild(top);
    if (c.reason) card.appendChild(mk('p', 'fact-check-reason', c.reason));
    (c.warnings || []).forEach(function (w) {
      card.appendChild(mk('p', 'fact-check-reason', '提醒：' + w));
    });

    var bits = [];
    if (c.line != null) bits.push('原文第 ' + c.line + ' 行');
    if (c.index != null) bits.push('第 ' + c.index + ' 句');
    if (c.phrase_coverage_base !== undefined) bits.push('底稿措辞覆盖 ' + Math.round(num(c.phrase_coverage_base) * 100) + '%');
    if (c.phrase_coverage_resume !== undefined) bits.push('简历措辞覆盖 ' + Math.round(num(c.phrase_coverage_resume) * 100) + '%');
    if (bits.length) card.appendChild(mk('p', 'fact-check-meta', bits.join(' · ')));

    var hard = c.hard_items || [];
    if (hard.length) {
      var hardLine = mk('p', 'fact-check-meta');
      hardLine.appendChild(document.createTextNode('数字 / 时间 / 专名核对项：'));
      hard.forEach(function (h, i) {
        if (i) hardLine.appendChild(document.createTextNode('；'));
        var cls = h.level === 'missing' ? 'fact-pill-bad'
          : (h.level === 'ambiguous' ? 'fact-pill-warn' : (h.level === 'resume' ? 'fact-pill-info' : 'fact-pill-good'));
        hardLine.appendChild(mk('span', 'fact-pill ' + cls, hardItemText(h)));
      });
      card.appendChild(hardLine);
    }

    var ev = evidenceList(c.evidence || [], '查看依据');
    if (ev) card.appendChild(ev);
    var soft = evidenceList(c.soft_evidence || [], '疑似相关但不能直接当依据');
    if (soft) card.appendChild(soft);
    return card;
  }

  function renderSummary(result, mount) {
    clear(mount);
    mount.hidden = false;
    ['supported', 'partial', 'resume_only', 'unverified', 'unsupported'].forEach(function (key) {
      var count = num(result.summary && result.summary[key]);
      var cell = mk('div', 'fact-check-stat is-' + key);
      cell.appendChild(mk('span', null, CHECK_META[key].label));
      cell.appendChild(mk('strong', null, count));
      mount.appendChild(cell);
    });
  }

  function claimsFor(result, filter) {
    if (!result) return [];
    if (filter === 'all') {
      return Array.isArray(result.claims) ? result.claims : [];
    }
    if (Array.isArray(result[filter])) return result[filter];
    return (result.claims || []).filter(function (c) { return c.status === filter; });
  }

  function renderCheck() {
    var result = state.checkResult;
    var section = $('checkSection');
    if (!result) { section.hidden = true; refreshButtons(); return; }
    section.hidden = false;
    show($('checkStale'), state.checkStale);
    var total = num(result.summary && result.summary.total);
    $('checkBadge').textContent = '共 ' + total + ' 句';
    var ctx = '本地字面 / 数字比对，不是语义证明 · 核对时间 ' + fmtTime(result.checked_at);
    if (state.jobId) ctx += ' · 岗位 ' + state.jobId;
    if (result.recorded_job_id) ctx += ' · 已写入该岗位的账本检查记录（不改岗位状态）';
    ctx += ' · 文本 ' + num(result.text_chars) + ' 字';
    $('checkContext').textContent = ctx;
    renderSummary(result, $('checkSummary'));

    show($('recordWrap'), !!state.jobId);
    if (state.jobId) $('recordCheck').checked = !!state.record;

    var tabs = $('checkTabs');
    clear(tabs);
    CHECK_TABS.forEach(function (t) {
      var count = t.key === 'all' ? total : num(result.summary && result.summary[t.key]);
      var b = mk('button', 'fact-tab', t.label + ' ');
      b.type = 'button';
      b.setAttribute('role', 'tab');
      b.setAttribute('aria-selected', t.key === state.checkFilter ? 'true' : 'false');
      b.setAttribute('aria-controls', 'checkList');
      b.appendChild(mk('small', null, count));
      b.addEventListener('click', function () {
        state.checkFilter = t.key;
        renderCheck();
      });
      tabs.appendChild(b);
    });
    var claims = claimsFor(result, state.checkFilter);
    var list = $('checkList');
    clear(list);
    claims.forEach(function (c) { list.appendChild(claimCard(c)); });
    var empty = $('checkEmpty');
    empty.hidden = claims.length > 0;
    empty.textContent = '这个核对结果分类下没有条目。';
    refreshButtons();
  }

  function renderTextCheck() {
    var result = state.textCheck;
    var mount = $('textCheckSummary');
    var list = $('textCheckList');
    if (!result) {
      mount.hidden = true;
      clear(mount);
      clear(list);
      show($('textCheckStale'), false);
      return;
    }
    show($('textCheckStale'), state.textStale);
    renderSummary(result, mount);
    clear(list);
    (result.claims || []).forEach(function (c) { list.appendChild(claimCard(c)); });
  }

  function renderAll() {
    renderOverview();
    renderSources();
    renderCategoryOptions();
    renderFacts();
    renderCheck();
    renderTextCheck();
    refreshButtons();
  }

  // ------------------------------------------------------------ 用户操作
  function doSync() {
    if (state.busy) return;
    setError('');
    setBusy(true);
    postJson('/api/facts/sync', {}).then(function (data) {
      var changed = !!data.changed;
      state.payload = data;
      if (changed) {
        state.checkResult = null; state.checkStale = false;
        state.textCheck = null; state.textStale = false;
      }
      renderAll();
      toast(changed
        ? '已按当前源文档重新索引；本人确认和备注已保留。'
        : '源文档没有变化，账本未改写。');
    }).catch(setError).then(function () { setBusy(false); });
  }

  function doConfirm(factId, confirmed) {
    if (state.busy) return;
    setError('');
    setBusy(true);
    postJson('/api/facts/confirm', { id: factId, confirmed: confirmed }).then(function (data) {
      state.payload = data;
      if (state.checkResult) state.checkStale = true;
      if (state.textCheck) state.textStale = true;
      renderAll();
      toast(confirmed
        ? '已记为「本人确认」。只改了事实账本，没有改事实底稿或在线简历。'
        : '已取消「本人确认」。只改了事实账本，没有改事实底稿或在线简历。');
    }).catch(setError).then(function () { setBusy(false); });
  }

  function doSaveNote(factId, input) {
    if (state.busy) return;
    var note = input ? input.value : '';
    if (note.length > 500) { setError('备注最多 500 字。'); return; }
    setError('');
    setBusy(true);
    postJson('/api/facts/confirm', { id: factId, note: note }).then(function (data) {
      state.payload = data;
      renderAll();
      toast(note.trim() ? '备注已保存到事实账本。' : '备注已清空。');
    }).catch(setError).then(function () { setBusy(false); });
  }

  function recordChecked() {
    return !!(state.jobId && state.record);
  }

  function doResumeCheck() {
    if (state.busy) return;
    var p = state.payload;
    if (!p || !p.initialized) { setError('事实账本还没有同步过，请先点「一键同步」。'); return; }
    if (!(p.current_resume && p.current_resume.available)) {
      setError('还没有当前在线简历。请先到「在线简历库」上传并设为当前底稿，再回来对账。');
      return;
    }
    setError('');
    setBusy(true);
    postJson('/api/facts/check', {
      job_id: state.jobId || '',
      record: recordChecked()
    }).then(function (result) {
      state.checkResult = result;
      state.checkFilter = 'all';
      state.checkStale = false;
      renderCheck();
      var s = result.summary || {};
      toast('对账完成：' + num(s.total) + ' 句里，未找到依据 ' + num(s.unsupported)
        + ' 句、无法判断 ' + num(s.unverified) + ' 句；未自动改简历。');
      return reloadState().catch(function () { return null; });
    }).then(function () {
      renderAll();
    }).catch(setError).then(function () { setBusy(false); });
  }

  function doTextCheck() {
    if (state.busy) return;
    var input = $('textInput');
    var text = input ? input.value : '';
    if (!text.trim()) { setError('请先在「核对一段文字」里贴入要核对的文字。'); return; }
    if (text.length > 60000) { setError('要核对的文字最多 60000 字。'); return; }
    setError('');
    setBusy(true);
    postJson('/api/facts/check', {
      text: text,
      job_id: state.jobId || '',
      record: recordChecked()
    }).then(function (result) {
      state.textCheck = result;
      state.textStale = false;
      renderTextCheck();
      if (result.recorded_job_id) {
        toast('已把这次核对摘要写入该岗位的账本检查记录。');
      } else {
        var s = result.summary || {};
        toast('核对完成：共 ' + num(s.total) + ' 句；结果只显示在这里。');
      }
      return reloadState().catch(function () { return null; });
    }).then(function () {
      renderAll();
    }).catch(setError).then(function () { setBusy(false); });
  }

  // ------------------------------------------------------------ 初始化
  function bindEvents() {
    $('searchInput').addEventListener('input', function () {
      state.search = this.value || '';
      renderFacts();
    });
    $('categoryFilter').addEventListener('change', function () {
      state.category = this.value || 'all';
      renderFacts();
    });
    $('statusFilter').addEventListener('change', function () {
      state.status = this.value || 'all';
      renderFacts();
    });
    $('syncBtn').addEventListener('click', doSync);
    $('checkBtn').addEventListener('click', doResumeCheck);
    $('textCheckBtn').addEventListener('click', doTextCheck);
    $('recordCheck').addEventListener('change', function () {
      state.record = !!this.checked;
    });
  }

  function init() {
    var params = new URLSearchParams(window.location.search);
    state.jobId = (params.get('job') || '').trim();
    bindEvents();
    refreshButtons();
    setBusy(true);
    getJson('/api/config').then(function (cfg) {
      state.token = cfg.capture_token || cfg.token || '';
      return getJson(factsUrl());
    }).then(function (data) {
      state.payload = data;
      renderAll();
      if (state.jobId) {
        $('checkContext').textContent = '岗位 ' + state.jobId + ' 的对账会在核对后写入账本检查记录。';
      }
    }).catch(setError).then(function () { setBusy(false); });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
