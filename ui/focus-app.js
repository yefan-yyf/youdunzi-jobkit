/* 油墩子求职工作台 · 单岗决策 (只读；不修改岗位状态，不自动投递) */
(function () {
  'use strict';

  var state = {
    jobs: [],
    selectedId: null,
    job: null,
    assessment: null,
    query: '',
    loading: false,
    error: '',
    evidenceError: '',
    evidenceLoading: false,
    focusAfterLoadId: null,
    requestSeq: 0
  };
  var els = {};

  function $(id) { return document.getElementById(id); }
  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
  }
  function pad2(value) { return String(value).padStart(2, '0'); }
  function asNumber(value) {
    if (typeof value !== 'number' && typeof value !== 'string') { return null; }
    if (typeof value === 'string' && !value.trim()) { return null; }
    var n = Number(value);
    return Number.isFinite(n) ? n : null;
  }
  function fmtScore(value) {
    var n = asNumber(value);
    if (n === null) { return '—'; }
    return Math.round(n * 10) / 10 % 1 === 0 ? String(Math.round(n)) : n.toFixed(1);
  }
  function fmtDate(value) {
    if (!value) { return ''; }
    var d = new Date(value);
    if (isNaN(d.getTime())) { return ''; }
    return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }
  function announce(message) {
    if (!els.live) { return; }
    els.live.textContent = '';
    window.setTimeout(function () { els.live.textContent = message; }, 30);
  }
  function errorMessage(error, fallback) {
    if (error && error.message) { return String(error.message); }
    if (typeof error === 'string' && error) { return error; }
    return fallback || '读取失败，请稍后重试。';
  }
  function focusElement(element) {
    if (!element) { return; }
    try { element.focus({ preventScroll: true }); } catch (_err) { element.focus(); }
  }
  function focusJobTitle() {
    focusElement($('fd-job-title'));
  }
  function focusEvidenceHeading() {
    focusElement($('fd-ev-title') || $('fd-ev-error-title') || els.right);
  }
  function titleHTML(value) {
    return esc(value == null ? '' : value).replace(/（[^（）]{1,6}）/g, function (part) {
      return '<span class="fd-nowrap">' + part + '</span>';
    });
  }

  // —— Status / evidence vocabulary ——
  var STATUS_CLASS = {
    '待评估': 'is-pending', '已评估': 'is-eval', '已投递': 'is-sent', '已回复': 'is-reply',
    '面试中': 'is-interview', 'Offer': 'is-offer', '已拒': 'is-paused', '不投': 'is-paused'
  };
  var EVIDENCE_LABEL = { met: '有原文', partial: '部分有据', unknown: '待核对', missing: '未见证据' };
  var EVIDENCE_CLASS = { met: 'fd-ev-meta', partial: 'fd-ev-partial', unknown: 'fd-ev-unknown', missing: 'fd-ev-missing' };

  function statusChip(status) {
    var text = status || '待评估';
    return '<span class="fd-status ' + (STATUS_CLASS[text] || 'is-pending') + '">' + esc(text) + '</span>';
  }
  function evidenceBadge(status) {
    var key = EVIDENCE_LABEL[status] ? status : 'unknown';
    return '<span class="fd-evbadge ' + EVIDENCE_CLASS[key] + '"><span class="fd-ev-dot" aria-hidden="true"></span>' + EVIDENCE_LABEL[key] + '</span>';
  }
  function toneClass(jobId) {
    var idx = state.jobs.findIndex(function (j) { return j.id === jobId; });
    return 'fd-tone-' + Math.abs(idx < 0 ? 0 : idx) % 4;
  }
  function initialOf(text) {
    var characters = Array.from(String(text || '岗').trim());
    return characters.length ? characters[0] : '岗';
  }
  function validId(id) {
    return state.jobs.some(function (j) { return j.id === id; });
  }

  // —— Location, queue, selection ——
  function idFromLocation() {
    var prefix = '/focus/job/';
    if (location.pathname.indexOf(prefix) !== 0) { return ''; }
    var raw = location.pathname.slice(prefix.length).replace(/\/+$/, '');
    try { return decodeURIComponent(raw); } catch (_err) { return raw; }
  }
  function defaultJobId() {
    var pool = state.jobs.filter(function (j) { return j.status !== '已拒' && j.status !== '不投'; });
    if (!pool.length) { pool = state.jobs.slice(); }
    pool.sort(function (a, b) {
      var sa = asNumber(a.score);
      var sb = asNumber(b.score);
      var va = sa === null ? -1 : sa;
      var vb = sb === null ? -1 : sb;
      if (vb !== va) { return vb - va; }
      return String(b.updated_at || '').localeCompare(String(a.updated_at || ''));
    });
    return pool.length ? pool[0].id : '';
  }
  function jobStage(status) {
    if (status === '已拒' || status === '不投') { return 'paused'; }
    if (['已投递', '已回复', '面试中', 'Offer'].indexOf(status) >= 0) { return 'moved'; }
    return 'pending';
  }
  function groupsFor(jobs) {
    var buckets = { pending: [], moved: [], paused: [] };
    (Array.isArray(jobs) ? jobs : []).forEach(function (job) {
      buckets[jobStage(job.status)].push(job);
    });
    return [
      { key: 'pending', label: '待你判断', items: buckets.pending },
      { key: 'moved', label: '已推进', items: buckets.moved },
      { key: 'paused', label: '已放后', items: buckets.paused }
    ];
  }
  function orderedJobs(jobs) {
    var ordered = [];
    groupsFor(jobs).forEach(function (group) { ordered = ordered.concat(group.items); });
    return ordered;
  }
  function matchesQuery(job, query) {
    var q = String(query || '').trim().toLowerCase();
    if (!q) { return true; }
    var haystack = [job.title, job.company, job.location, job.source].concat(Array.isArray(job.tags) ? job.tags : []).join(' ').toLowerCase();
    return haystack.indexOf(q) >= 0;
  }
  function filteredJobsFor(jobs, query) {
    return orderedJobs(jobs).filter(function (job) { return matchesQuery(job, query); });
  }
  function filteredJobs() {
    return filteredJobsFor(state.jobs, state.query);
  }
  function navigationJobsFor(jobs, query, selectedId) {
    var ordered = orderedJobs(jobs);
    var visible = ordered.filter(function (job) { return matchesQuery(job, query); });
    if (selectedId && !visible.some(function (job) { return job.id === selectedId; })) {
      var current = ordered.some(function (job) { return job.id === selectedId; });
      if (current) {
        visible = ordered.filter(function (job) { return matchesQuery(job, query) || job.id === selectedId; });
      }
    }
    return visible;
  }
  function navigationJobs() {
    return navigationJobsFor(state.jobs, state.query, state.selectedId);
  }
  function nextJobIdFor(jobs, query, selectedId) {
    var visible = navigationJobsFor(jobs, query, selectedId);
    if (visible.length < 2) { return null; }
    var idx = visible.findIndex(function (job) { return job.id === selectedId; });
    if (idx < 0) { idx = 0; }
    return visible[(idx + 1) % visible.length].id;
  }
  function evidencePayloadOK(data) {
    return !!(data && typeof data === 'object' && !data.assessment_error &&
      Object.prototype.hasOwnProperty.call(data, 'assessment'));
  }
  function evidenceErrorText(data) {
    if (data && data.assessment_error) { return String(data.assessment_error); }
    return '证据接口返回格式异常（缺少 assessment 字段）。';
  }
  function scoreAria(score, isSynthetic) {
    if (score === null) { return '尚无证据评分'; }
    return isSynthetic
      ? '示例证据评分 ' + fmtScore(score) + '，示例数据，非 AI 实际评估'
      : '证据评分 ' + fmtScore(score) + '，按逐条证据加权计算';
  }
  function scoreNoteText(jobScore, evidenceScore) {
    if (evidenceScore !== null && jobScore !== null && jobScore !== evidenceScore) {
      return '口径独立：「岗位分」' + fmtScore(jobScore) + ' 是岗位记录里的 job.score；这里「证据分」' + fmtScore(evidenceScore) + ' 由已保存的逐条证据加权计算。两者分别保留，不互相替代。';
    }
    if (evidenceScore !== null && jobScore !== null) {
      return '口径独立：「岗位分」来自岗位记录里的 job.score，「证据分」由逐条证据加权计算；数值相同也分别保留。';
    }
    if (evidenceScore !== null) {
      return '口径：这里只展示「证据分」，由已保存的逐条证据加权计算；岗位记录没有岗位分。';
    }
    if (jobScore !== null) {
      return '证据评分缺失；「岗位分」' + fmtScore(jobScore) + ' 是岗位记录里的 job.score，不拿来代替证据评分。';
    }
    return '';
  }
  function jobScoreValue(job) {
    return asNumber(job ? job.score : null);
  }
  function queueScoreChip(job) {
    var score = jobScoreValue(job);
    return score !== null
      ? '<span class="fd-qchip is-positive"><span class="fd-chip-dot" aria-hidden="true"></span>岗位分 ' + esc(fmtScore(score)) + '</span>'
      : '<span class="fd-qchip">尚无岗位分</span>';
  }
  function scoreLabelled(job) {
    var score = jobScoreValue(job);
    return score !== null ? fmtScore(score) : '未填写';
  }
  function scoreNumber(job) {
    var score = jobScoreValue(job);
    return score !== null ? fmtScore(score) : '尚无';
  }
  function isSyntheticAssessment(assessment) {
    return !!(assessment && assessment.prototype_synthetic === true);
  }
  function queueItemHTML(job) {
    var active = job.id === state.selectedId;
    return '<button type="button" class="fd-qitem' + (active ? ' is-active' : '') + '" data-job-id="' + esc(job.id) + '"' + (active ? ' aria-current="true"' : '') + '>' +
      '<span class="fd-qavatar ' + toneClass(job.id) + '" aria-hidden="true">' + esc(initialOf(job.company || job.title)) + '</span>' +
      '<span class="fd-qbody">' +
        '<span class="fd-qtitle">' + esc(job.title || '未命名岗位') + '</span>' +
        '<span class="fd-qcompany">' + esc(job.company || '公司未填写') + '</span>' +
        '<span class="fd-qmeta"><span>' + esc(job.location || '地点未填写') + '</span><span class="fd-dotsep" aria-hidden="true">·</span><span>' + esc(job.salary || '薪资未填写') + '</span></span>' +
        '<span class="fd-qchips">' + statusChip(job.status) + queueScoreChip(job) + '</span>' +
      '</span>' +
      '<span class="fd-qarrow" aria-hidden="true">›</span>' +
      '</button>';
  }
  function mobileQueueItemHTML(job) {
    var active = job.id === state.selectedId;
    return '<button type="button" class="fd-mobile-qitem' + (active ? ' is-active' : '') + '" data-job-id="' + esc(job.id) + '"' + (active ? ' aria-current="true"' : '') + '>' +
      '<span class="fd-qavatar ' + toneClass(job.id) + '" aria-hidden="true">' + esc(initialOf(job.company || job.title)) + '</span>' +
      '<span class="fd-mq-label">' + esc(job.title || '未命名岗位') + '</span></button>';
  }
  function renderQueues() {
    if (!els.queue) { return; }
    var jobs = filteredJobs();
    var groups = groupsFor(jobs);
    var html = '';
    groups.forEach(function (group) {
      if (!group.items.length) { return; }
      html += '<div class="fd-qgroup">' +
        '<div class="fd-qgroup-head"><strong>' + group.label + '</strong><span class="fd-qcount">' + pad2(group.items.length) + '</span></div>' +
        group.items.map(queueItemHTML).join('') + '</div>';
    });
    if (!html) {
      html = '<p class="fd-qempty">' +
        (state.query.trim() ? '没有匹配“' + esc(state.query.trim()) + '”的岗位。<br>按 Esc 清除搜索。' : '岗位队列还是空的。在下方<a href="#fd-library" data-open-library="add">「岗位库」</a>点「＋ 添加岗位」收进第一条，再回来。') +
        '</p>';
    }
    els.queue.innerHTML = html;
    if (els.mobilePicker) {
      var pickerJobs = navigationJobs();
      var pickerGroups = groupsFor(pickerJobs);
      var pickerHtml = '';
      pickerGroups.forEach(function (group) {
        if (!group.items.length) { return; }
        pickerHtml += '<optgroup label="' + group.label + ' · ' + pad2(group.items.length) + '">' +
          group.items.map(function (job) {
            var current = job.id === state.selectedId;
            var score = jobScoreValue(job);
            var label = (job.title || '未命名岗位') + ' · ' + (job.status || '待评估') +
              (score !== null ? ' · 岗位分 ' + fmtScore(score) : ' · 尚无岗位分') +
              (current ? '（当前）' : '');
            return '<option value="' + esc(job.id) + '"' + (current ? ' selected' : '') + '>' + esc(label) + '</option>';
          }).join('') + '</optgroup>';
      });
      els.mobilePicker.innerHTML = pickerHtml || '<option value="">' + (state.query.trim() ? '没有匹配的岗位' : '岗位队列为空') + '</option>';
      els.mobilePicker.disabled = !pickerJobs.length;
      var selectedOption = pickerJobs.some(function (j) { return j.id === state.selectedId; });
      if (selectedOption) { els.mobilePicker.value = state.selectedId; }
    }
  }

  function syncURL(id, push) {
    var next = '/focus/job/' + encodeURIComponent(id);
    if (push) {
      if (location.pathname !== next) { history.pushState({ jobId: id }, '', next); }
    } else if (location.pathname === '/' || location.pathname === '/focus' || location.pathname === '/focus/') {
      history.replaceState({ jobId: id }, '', location.pathname);
    }
  }
  function notifyLibrarySelected(id) {
    try {
      document.dispatchEvent(new CustomEvent('fd:job-selected', { detail: { id: String(id) } }));
    } catch (_err) { /* 不支持构造 CustomEvent 时，仅缺少岗位库当前行高亮。 */ }
  }
  function selectJob(id, options) {
    options = options || {};
    if (!validId(id)) { return; }
    state.selectedId = id;
    state.assessment = null;
    state.evidenceError = '';
    state.evidenceLoading = true;
    syncURL(id, options.push !== false);
    notifyLibrarySelected(id);
    renderQueues();
    renderSkeleton();
    loadJob(id, { focus: options.focus !== false });
    if (options.scroll) {
      try { window.scrollTo({ top: 0, behavior: 'auto' }); } catch (_err) { window.scrollTo(0, 0); }
    }
  }
  function nextJobId() {
    return nextJobIdFor(state.jobs, state.query, state.selectedId);
  }
  function onLocationChange() {
    var requested = idFromLocation();
    if (requested && !validId(requested)) { renderNotFound(requested); return; }
    var id = requested || defaultJobId();
    if (!id) { renderEmpty(); return; }
    state.selectedId = id;
    state.error = '';
    state.evidenceError = '';
    state.evidenceLoading = true;
    state.assessment = null;
    renderQueues();
    renderSkeleton();
    loadJob(id, { focus: false });
  }

  // —— Fetching (GET only) ——
  function fetchJSON(url) {
    return fetch(url, { headers: { 'Accept': 'application/json' }, cache: 'no-store' }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) {
          var error = new Error(data.error || data.message || ('读取失败（' + res.status + '）'));
          error.status = res.status;
          throw error;
        }
        return data;
      });
    });
  }
  function loadEvidence() {
    var id = state.selectedId;
    if (!id || !state.job) { return; }
    var seq = state.requestSeq;
    state.evidenceError = '';
    state.evidenceLoading = true;
    state.assessment = null;
    renderDetail();
    els.right.innerHTML = '<div class="fd-skeleton-card fd-skeleton-side" role="status"><span class="fd-spinner" aria-hidden="true"></span><p>正在重新读取证据…</p></div>';
    fetchJSON('/api/evidence?job=' + encodeURIComponent(id)).then(function (data) {
      if (seq !== state.requestSeq || state.selectedId !== id) { return; }
      if (!evidencePayloadOK(data)) { throw new Error(evidenceErrorText(data)); }
      if (!evidenceMatchesJob(data, id)) { throw new Error(evidenceMismatchText()); }
      state.assessment = data.assessment || null;
      state.evidenceError = '';
      state.evidenceLoading = false;
      state.loading = false;
      renderDetail();
      focusEvidenceHeading();
      announce('证据与建议已重新读取。');
    }).catch(function (error) {
      if (seq !== state.requestSeq || state.selectedId !== id) { return; }
      state.assessment = null;
      state.evidenceError = errorMessage(error, '证据读取失败');
      state.evidenceLoading = false;
      state.loading = false;
      renderDetail();
      focusEvidenceHeading();
      announce('证据与建议仍然没有读出来，可以再次重试。');
    });
  }
  function loadJob(id, options) {
    options = options || {};
    var seq = ++state.requestSeq;
    state.loading = true;
    state.error = '';
    state.evidenceError = '';
    state.evidenceLoading = true;
    state.assessment = null;
    state.focusAfterLoadId = options.focus === false ? null : id;
    var encoded = encodeURIComponent(id);
    Promise.all([
      fetchJSON('/api/jobs/' + encoded),
      fetchJSON('/api/evidence?job=' + encoded).then(function (data) { return { ok: true, data: data }; }, function (error) { return { ok: false, error: error }; })
    ]).then(function (results) {
      if (seq !== state.requestSeq) { return; }
      var detail = results[0] || {};
      var evidence = results[1] || {};
      if (!detail.job) { throw new Error('岗位不存在，或已经移入回收站。'); }
      state.job = detail.job;
      if (evidence.ok && evidencePayloadOK(evidence.data)) {
        if (evidenceMatchesJob(evidence.data, id)) {
          state.assessment = evidence.data.assessment || null;
          state.evidenceError = '';
        } else {
          state.assessment = null;
          state.evidenceError = evidenceMismatchText();
        }
      } else {
        state.assessment = null;
        state.evidenceError = evidence.ok ? evidenceErrorText(evidence.data) : errorMessage(evidence.error, '证据读取失败');
      }
      state.evidenceLoading = false;
      state.loading = false;
      renderDetail();
      document.title = (state.job.title || '岗位') + ' · 油墩子求职工作台';
      announce('已打开 ' + (state.job.title || '岗位') + '，共 ' + state.jobs.length + ' 个岗位。');
      if (state.focusAfterLoadId === id) {
        state.focusAfterLoadId = null;
        focusJobTitle();
      }
    }).catch(function (error) {
      if (seq !== state.requestSeq) { return; }
      state.focusAfterLoadId = null;
      state.loading = false;
      state.error = errorMessage(error, '读取失败，请稍后重试。');
      state.job = null;
      state.assessment = null;
      state.evidenceError = '';
      state.evidenceLoading = false;
      renderDetailError();
      document.title = '读取失败 · 油墩子求职工作台';
    });
  }
  function loadJobs(options) {
    options = options || {};
    state.loading = true;
    state.error = '';
    state.evidenceError = '';
    state.evidenceLoading = false;
    if (els.queue) { els.queue.innerHTML = '<p class="fd-qempty">正在读取岗位队列…</p>'; }
    els.center.innerHTML = '<div class="fd-skeleton-card" role="status"><span class="fd-spinner" aria-hidden="true"></span><p>正在读取岗位队列…</p></div>';
    els.right.innerHTML = '<div class="fd-skeleton-card fd-skeleton-side" role="status"><span class="fd-spinner" aria-hidden="true"></span><p>正在读取已有记录…</p></div>';
    fetchJSON('/api/jobs').then(function (data) {
      state.jobs = Array.isArray(data.jobs) ? data.jobs : [];
      if (!state.jobs.length) {
        state.loading = false;
        renderEmpty();
        return;
      }
      var requested = idFromLocation();
      if (requested && !validId(requested)) {
        state.loading = false;
        renderNotFound(requested);
        return;
      }
      var id = requested || defaultJobId();
      state.selectedId = id;
      state.loading = false;
      notifyLibrarySelected(id);
      renderQueues();
      renderSkeleton();
      loadJob(id, { focus: options.focus === true });
    }).catch(function (error) {
      state.jobs = [];
      state.job = null;
      state.assessment = null;
      state.selectedId = null;
      state.loading = false;
      state.error = errorMessage(error, '岗位队列读取失败');
      state.evidenceError = '';
      renderJobsError();
      document.title = '读取失败 · 油墩子求职工作台';
    });
  }

  // —— Rendering: loading / error / empty ——
  function renderSkeleton() {
    els.center.innerHTML = '<div class="fd-skeleton-card" role="status"><span class="fd-spinner" aria-hidden="true"></span><p>正在整理这一岗的页面…</p></div>';
    els.right.innerHTML = '<div class="fd-skeleton-card fd-skeleton-side" role="status"><span class="fd-spinner" aria-hidden="true"></span><p>正在读取已有记录…</p></div>';
  }
  function renderJobsError() {
    if (els.queue) { els.queue.innerHTML = '<p class="fd-qempty">岗位队列暂时没有读出来。<br>点中间重试，或在下方岗位库重试读取。</p>'; }
    if (els.mobilePicker) {
      els.mobilePicker.innerHTML = '<option value="">队列暂时不可用</option>';
      els.mobilePicker.disabled = true;
    }
    els.center.innerHTML = '<div class="fd-state-card" role="alert">' +
      '<div class="fd-state-icon" aria-hidden="true">!</div>' +
      '<h1>岗位队列暂时没有读出来</h1>' +
      '<p>' + esc(state.error || '岗位队列读取失败，请稍后重试。') + '</p>' +
      '<p class="fd-state-note">这不代表你的岗位库是空的，也没有改动任何记录。</p>' +
      '<div class="fd-state-actions"><button type="button" class="fd-btn-primary" id="fd-retry-jobs">重新读取岗位队列 <span aria-hidden="true">↻</span></button><a class="fd-btn-ghost" href="#fd-library" data-open-library="scroll">查看岗位库</a></div></div>';
    els.right.innerHTML = '<div class="fd-state-card"><div class="fd-state-icon" aria-hidden="true">◌</div><h2>先不急</h2><p>岗位队列没有读出来时，证据与建议和队列分数都先不显示。</p><a class="fd-textlink" href="#fd-library" data-open-library="scroll">查看岗位库 ↗</a></div>';
  }
  function renderDetailError() {
    els.center.innerHTML = '<div class="fd-state-card" role="alert">' +
      '<div class="fd-state-icon" aria-hidden="true">!</div>' +
      '<h1 id="fd-detail-error-title" tabindex="-1">这一岗暂时没有读出来</h1>' +
      '<p>' + esc(state.error || '读取失败，请稍后重试。') + '</p>' +
      '<p class="fd-state-note">这不代表这一岗没有评估；队列里的岗位分仍然保留，也没有改动任何记录。</p>' +
      '<div class="fd-state-actions"><button type="button" class="fd-btn-primary" id="fd-retry-btn">重新读取 <span aria-hidden="true">↻</span></button><a class="fd-btn-ghost" href="/">回到岗位队列</a></div></div>';
    els.right.innerHTML = '<div class="fd-state-card"><div class="fd-state-icon" aria-hidden="true">◌</div><h2>先不急</h2><p>右侧的证据与下一步，等岗位记录读取成功后一起显示。</p><a class="fd-textlink" href="#fd-library" data-open-library="scroll">查看岗位库 ↗</a></div>';
    focusElement($('fd-detail-error-title'));
  }
  function renderNotFound(id) {
    state.requestSeq += 1;
    state.loading = false;
    state.job = null;
    state.assessment = null;
    state.selectedId = null;
    renderQueues();
    els.center.innerHTML = '<div class="fd-state-card">' +
      '<div class="fd-state-icon" aria-hidden="true">?</div>' +
      '<h1>队列里没有找到这一岗</h1>' +
      '<p>岗位编号「' + esc(id || '未填写') + '」不在当前岗位库里。它可能已经移入回收站，或者链接不完整。这里不会替你恢复或删除任何记录。</p>' +
      '<div class="fd-state-actions"><a class="fd-btn-primary" href="/">回到岗位队列 <span aria-hidden="true">→</span></a><a class="fd-btn-ghost" href="/trash">去回收站查看</a></div></div>';
    els.right.innerHTML = '<div class="fd-state-card"><div class="fd-state-icon" aria-hidden="true">↗</div><h2>还是那几件事</h2><p>这里只展示已保存的岗位记录。岗位库、简历工坊和回收站都在本页或站内原处。</p><a class="fd-textlink" href="#fd-library" data-open-library="scroll">查看岗位库 ↗</a></div>';
    document.title = '没有找到岗位 · 油墩子求职工作台';
  }
  function renderEmpty() {
    state.requestSeq += 1;
    state.loading = false;
    state.selectedId = null;
    renderQueues();
    els.center.innerHTML = '<div class="fd-state-card"><div class="fd-state-icon" aria-hidden="true">○</div><h1>岗位队列还是空的</h1><p>先在下方「岗位库」收一个岗位，或者用「搜岗位」开始找；收到后就会显示在左侧队列里。</p><div class="fd-state-actions"><a class="fd-btn-primary" href="/search">去搜岗位 <span aria-hidden="true">→</span></a><a class="fd-btn-ghost" href="#fd-library" data-open-library="add">＋ 添加岗位</a></div></div>';
    els.right.innerHTML = '<div class="fd-state-card"><div class="fd-state-icon" aria-hidden="true">◌</div><h2>先有一岗位，再看一岗</h2><p>这里不创建示例记录，也不自动导入任何岗位。</p></div>';
    document.title = '岗位队列为空 · 油墩子求职工作台';
  }

  // —— Rendering: the job card ——
  // —— 岗位证据覆盖（六项）：只按已存评估字段统计；不复用证据分、不造新匹配分 ——
  var COV_AXES = [
    { key: 'experience', label: '经验', kind: 'weight', category: '经验' },
    { key: 'ability', label: '能力', kind: 'weight', category: '能力' },
    { key: 'duty', label: '职责', kind: 'weight', category: '职责' },
    { key: 'skill', label: '技能', kind: 'weight', category: '技能' },
    { key: 'jd_quote', label: 'JD 引文', kind: 'quote', flag: 'jd_quote_verified' },
    { key: 'evidence', label: '个人引文', kind: 'quote', flag: 'evidence_verified' }
  ];
  var COV_CATEGORY_KEYS = { '经验': 'experience', '能力': 'ability', '职责': 'duty', '技能': 'skill', experience: 'experience', ability: 'ability', duty: 'duty', skill: 'skill' };
  var COV_DECIDED = { met: true, partial: true, missing: true };
  var COV_SIZE = { cx: 92, cy: 82, r: 36, w: 184, h: 172 };
  var COV_LABEL_POS = [
    { x: 92, y: 13, anchor: 'middle' },
    { x: 131, y: 58, anchor: 'start' },
    { x: 131, y: 104, anchor: 'start' },
    { x: 92, y: 146, anchor: 'middle' },
    { x: 53, y: 104, anchor: 'end' },
    { x: 53, y: 58, anchor: 'end' }
  ];
  // 名称与数值两行之间的行距（viewBox 单位）：保证两个文本框不相叠（量得 11.5/10px 两行需要 ≥ 15.6）。
  var COV_VALUE_DY = 17;

  function covHasOwn(obj, key) { return !!obj && Object.prototype.hasOwnProperty.call(obj, key); }
  function covIsObject(value) { return !!value && typeof value === 'object' && !Array.isArray(value); }
  function covIsNum(value) { return typeof value === 'number' && isFinite(value); }
  function covValidWeight(value) { return covIsNum(value) && value >= 0; }
  function covValidMatch(value) { return covIsNum(value) && value >= 0 && value <= 1; }
  function covJoin(ids) { return ids.join('、'); }
  function covPct(pct) { return fmtScore(pct) + '%'; }
  function covDisplayValue(value) {
    if (value === null) { return 'null'; }
    if (value === undefined) { return '缺失'; }
    if (value === true) { return 'true'; }
    if (value === false) { return 'false'; }
    return String(value);
  }
  function covCatKey(raw) {
    if (!raw || raw.category == null) { return ''; }
    return COV_CATEGORY_KEYS[String(raw.category).trim()] || '';
  }
  function covNonValueAxis(def, axisState, valueText, fracText, idsText, why) {
    return {
      key: def.key, label: def.label, kind: def.kind, unit: def.kind === 'weight' ? '权重' : '条',
      state: axisState, pct: null, ratio: null, numerator: null, denominator: null,
      pctText: valueText, valueText: valueText, fracText: fracText, idsText: idsText, why: why,
      countedIds: [], pendingIds: []
    };
  }
  function covNaAxis(def, fracText, why, idsText) {
    return covNonValueAxis(def, 'na', '— 不适用', fracText || '本类没有要求，不适用', idsText || '要求：无', why || '本类没有要求，分母为零，不按 0% 计。');
  }
  function covUnavailableAxis(def, fracText, why, idsText) {
    return covNonValueAxis(def, 'unavailable', '不可用', fracText, idsText || '', why);
  }
  function covInsufficientAxis(def, fracText, why, idsText) {
    return covNonValueAxis(def, 'insufficient', '资料不足', fracText, idsText || '', why);
  }

  function computeEvidenceCoverage(assessment) {
    var base = { state: 'none', reason: '', total: 0, allIds: [], otherCount: 0, otherIds: [], skipped: 0, valued: 0, axes: [] };
    if (assessment == null) { base.reason = '尚无岗位证据评估'; return base; }
    if (!covIsObject(assessment)) {
      base.state = 'damaged';
      base.reason = '这份评估记录不是可识别的对象格式，无法统计六项覆盖。';
      return base;
    }
    if (!Array.isArray(assessment.requirements)) {
      base.state = 'damaged';
      base.reason = '这份评估记录缺少 requirements 列表，无法统计六项覆盖。';
      return base;
    }
    var reqs = [];
    var skipped = 0;
    assessment.requirements.forEach(function (raw, rawIndex) {
      if (!covIsObject(raw)) { skipped += 1; return; }
      var rawId = raw.id != null ? String(raw.id).trim() : '';
      reqs.push({ raw: raw, id: rawId || ('第' + (rawIndex + 1) + '条') });
    });
    base.skipped = skipped;
    base.total = reqs.length;
    base.allIds = reqs.map(function (r) { return r.id; });
    if (reqs.length === 0) {
      if (skipped > 0) {
        base.state = 'damaged';
        base.reason = 'requirements 里没有可识别的要求条目（' + skipped + ' 条格式无法识别），无法统计六项覆盖。';
        return base;
      }
      base.state = 'empty';
      base.reason = '这份评估里还没有逐条要求（N = 0），六项均不适用。';
      base.axes = COV_AXES.map(function (def) {
        return covNaAxis(def, '本次没有逐条要求，不适用', '本次没有逐条要求，六项均不适用；分母为零，不按 0% 计。', '要求：无（N = 0）');
      });
      return base;
    }
    var total = reqs.length;
    var hasCategoryField = reqs.some(function (r) { return covHasOwn(r.raw, 'category'); });
    var hasJdFlag = reqs.some(function (r) { return covHasOwn(r.raw, 'jd_quote_verified'); });
    var hasEvFlag = reqs.some(function (r) { return covHasOwn(r.raw, 'evidence_verified'); });
    base.otherIds = hasCategoryField ? reqs.filter(function (r) { return !covCatKey(r.raw); }).map(function (r) { return r.id; }) : [];
    base.otherCount = base.otherIds.length;
    var axes = [];
    COV_AXES.forEach(function (def) {
      if (def.kind === 'weight') {
        if (!hasCategoryField) {
          axes.push(covUnavailableAxis(def, '旧格式没有 category 字段',
            '这份评估没有 category 字段（旧格式），四类权重无法分类统计；不按 0 计。',
            '要求 ' + covJoin(base.allIds) + '（未分类，旧格式）'));
          return;
        }
        var inCat = reqs.filter(function (r) { return covCatKey(r.raw) === def.key; });
        if (!inCat.length) {
          axes.push(covNaAxis(def, '本类没有要求，不适用', '本类没有要求，分母为 0；不按 0% 计。'));
          return;
        }
        var ids = inCat.map(function (r) { return r.id; });
        var validW = inCat.filter(function (r) { return covValidWeight(r.raw.weight); });
        var invalidW = inCat.filter(function (r) { return !covValidWeight(r.raw.weight); });
        var invalidIds = invalidW.map(function (r) { return r.id; });
        var den = 0;
        validW.forEach(function (r) { den += r.raw.weight; });
        if (!validW.length) {
          axes.push(covInsufficientAxis(def, 'weight 缺失或无效，资料不足',
            covJoin(ids) + ' 的 weight 缺失或无效，无法确定权重分母；资料不足，不按 0 计。',
            '要求 ' + covJoin(ids) + '（weight 无效）'));
          return;
        }
        if (den === 0) {
          axes.push(covNaAxis(def, '权重合计为 0，不适用', '本类要求的有效权重合计为 0，分母为零；不按 0% 计。', '要求 ' + covJoin(ids)));
          return;
        }
        var counted = validW.filter(function (r) { return !!COV_DECIDED[r.raw.status] && covValidMatch(r.raw.match); });
        var pending = validW.filter(function (r) { return counted.indexOf(r) < 0; });
        var num = 0;
        counted.forEach(function (r) { num += r.raw.weight; });
        var pct = Math.round(num / den * 1000) / 10;
        var countedIds = counted.map(function (r) { return r.id; });
        var pendingIds = pending.map(function (r) { return r.id; });
        var pendingNotes = pending.map(function (r) {
          if (!COV_DECIDED[r.raw.status]) {
            var st = r.raw.status == null || r.raw.status === '' ? '缺失' : String(r.raw.status);
            return r.id + ' 状态 ' + st + '，尚未判定';
          }
          return r.id + ' match 缺失或无效';
        });
        var whyParts = [];
        if (pendingNotes.length) { whyParts.push(pendingNotes.join('；') + '；保留在分母、不计入分子。'); }
        if (invalidIds.length) { whyParts.push(covJoin(invalidIds) + ' 的 weight 无效，未计入分母。'); }
        if (!counted.length) { whyParts.push('当前 0% 只表示尚无已判定的要求，不代表能力为 0 分。'); }
        var idsText = '计入 ' + (countedIds.length ? covJoin(countedIds) : '无') + '；待核对 ' + (pendingIds.length ? covJoin(pendingIds) : '无');
        if (invalidIds.length) { idsText += '；weight 无效未计入分母 ' + covJoin(invalidIds); }
        axes.push({
          key: def.key, label: def.label, kind: 'weight', unit: '权重', state: 'value',
          pct: pct, ratio: num / den, numerator: num, denominator: den,
          pctText: covPct(pct), valueText: covPct(pct),
          fracText: '已判定 ' + fmtScore(num) + ' / ' + fmtScore(den) + ' 权重',
          idsText: idsText, why: whyParts.length ? whyParts.join(' ') : '本类要求均已判定，无缺失。',
          countedIds: countedIds, pendingIds: pendingIds
        });
        return;
      }
      var flag = def.flag;
      var flagPresent = flag === 'jd_quote_verified' ? hasJdFlag : hasEvFlag;
      if (!flagPresent) {
        axes.push(covUnavailableAxis(def, '旧格式没有 ' + flag + ' 字段',
          '这份评估没有 ' + flag + ' 字段（旧格式），无法按条核对引文；不按 0 计。',
          '要求 ' + covJoin(base.allIds) + '（无字段，旧格式）'));
        return;
      }
      var hit = reqs.filter(function (r) { return r.raw[flag] === true; });
      var miss = reqs.filter(function (r) { return r.raw[flag] !== true; });
      var hitIds = hit.map(function (r) { return r.id; });
      var missIds = miss.map(function (r) { return r.id; });
      var qPct = Math.round(hit.length / total * 1000) / 10;
      var missText = miss.map(function (r) { return r.id + '（' + covDisplayValue(r.raw[flag]) + '）'; }).join('、');
      var qWhy = miss.length
        ? missText + ' 未核到原文（需 === true），保留在分母、不计入分子。' + (hit.length === 0 ? '当前 0% 只表示还没有核到原文的要求，不代表经历真假。' : '')
        : '全部要求均已核到原文。';
      axes.push({
        key: def.key, label: def.label, kind: 'quote', unit: '条', state: 'value',
        pct: qPct, ratio: hit.length / total, numerator: hit.length, denominator: total,
        pctText: covPct(qPct), valueText: covPct(qPct),
        fracText: '已核到 ' + hit.length + ' / ' + total + ' 条',
        idsText: '核到 ' + (hitIds.length ? covJoin(hitIds) : '无') + '；未核到 ' + (missIds.length ? covJoin(missIds) : '无'),
        why: qWhy, countedIds: hitIds, pendingIds: missIds
      });
    });
    base.axes = axes;
    base.state = 'ready';
    base.valued = axes.filter(function (a) { return a.state === 'value'; }).length;
    return base;
  }

  function covSummaryText(coverage) {
    if (!coverage || coverage.state === 'none') { return '尚无岗位证据评估：不画覆盖率，也不显示数字。'; }
    if (coverage.state === 'loading') { return '正在读取这一岗的六项覆盖。'; }
    if (coverage.state === 'error') { return '岗位证据暂时没有读出来，不画覆盖率。'; }
    if (coverage.state === 'damaged') { return '资料不足，无法统计六项覆盖：' + (coverage.reason || '评估记录格式异常。'); }
    var axes = coverage.axes || [];
    var parts = axes.map(function (a) {
      var tail = a.state === 'value' ? a.fracText : '不画数值';
      return a.label + ' ' + a.valueText + '（' + tail + '）';
    });
    var nonValue = axes.filter(function (a) { return a.state !== 'value'; });
    var text = '岗位证据覆盖（六项）：' + parts.join('；') + '。';
    if (coverage.state === 'empty') {
      text += '本次没有逐条要求，六项均不适用。';
    } else if (nonValue.length) {
      text += '未绘制的轴：' + nonValue.map(function (a) { return a.label + '（' + a.valueText + '）'; }).join('、') + '；缺轴断开留白，不补零、不闭合。';
    } else {
      text += '六轴均有数值，多边形闭合。';
    }
    text += '覆盖≠匹配，「已判定不满足」也算已判定；六轴算法不同，不求和不平均、不按面积排名。';
    return text;
  }

  function covPoint(index, ratio) {
    var angle = (-90 + index * 60) * Math.PI / 180;
    var radius = COV_SIZE.r * Math.max(0, Math.min(1, ratio));
    return { x: COV_SIZE.cx + Math.cos(angle) * radius, y: COV_SIZE.cy + Math.sin(angle) * radius };
  }

  // 全六轴有效 → 一个闭合多边形；有缺轴 → 只把循环相邻的有效轴连成折线，缺轴处断开、绝不闭合。
  function covSegments(coverage) {
    var axes = (coverage && coverage.axes) || [];
    if (!axes.length) { return []; }
    var valid = axes.map(function (a) { return a.state === 'value'; });
    var count = valid.filter(Boolean).length;
    if (!count) { return []; }
    var all = axes.map(function (_, i) { return i; });
    if (count === axes.length) { return [{ closed: true, indices: all }]; }
    var start = valid.indexOf(false);
    var segs = [];
    var cur = [];
    for (var k = 1; k <= axes.length; k += 1) {
      var i = (start + k) % axes.length;
      if (valid[i]) { cur.push(i); } else if (cur.length) { segs.push({ closed: false, indices: cur }); cur = []; }
    }
    if (cur.length) { segs.push({ closed: false, indices: cur }); }
    return segs;
  }

  function covSvg(coverage) {
    if (!coverage || !coverage.valued) { return ''; }
    var axes = coverage.axes;
    var grid = '';
    [1, 2 / 3, 1 / 3].forEach(function (ratio) {
      var pts = axes.map(function (_, i) { var p = covPoint(i, ratio); return p.x.toFixed(1) + ',' + p.y.toFixed(1); }).join(' ');
      grid += '<polygon class="fd-cov-grid' + (ratio === 1 ? ' is-outer' : '') + '" points="' + pts + '"/>';
    });
    axes.forEach(function (_, i) {
      var p = covPoint(i, 1);
      grid += '<line class="fd-cov-spoke" x1="' + COV_SIZE.cx + '" y1="' + COV_SIZE.cy + '" x2="' + p.x.toFixed(1) + '" y2="' + p.y.toFixed(1) + '"/>';
    });
    var plot = '';
    covSegments(coverage).forEach(function (seg) {
      var pts = seg.indices.map(function (i) { var p = covPoint(i, axes[i].ratio); return p.x.toFixed(1) + ',' + p.y.toFixed(1); }).join(' ');
      if (seg.closed) { plot += '<polygon class="fd-cov-area" points="' + pts + '"/>'; }
      else if (seg.indices.length > 1) { plot += '<polyline class="fd-cov-area is-open" points="' + pts + '"/>'; }
    });
    var dots = '';
    axes.forEach(function (a, i) {
      if (a.state !== 'value') { return; }
      var p = covPoint(i, a.ratio);
      dots += '<circle class="fd-cov-dot" cx="' + p.x.toFixed(1) + '" cy="' + p.y.toFixed(1) + '" r="3.1"/>';
    });
    var labels = '';
    axes.forEach(function (a, i) {
      var pos = COV_LABEL_POS[i];
      labels += '<g class="fd-cov-axis" data-axis="' + a.key + '" data-axis-state="' + a.state + '">' +
        '<text class="fd-cov-axis-name" x="' + pos.x + '" y="' + pos.y + '" text-anchor="' + pos.anchor + '">' + esc(a.label) + '</text>' +
        '<text class="fd-cov-axis-value" x="' + pos.x + '" y="' + (pos.y + COV_VALUE_DY) + '" text-anchor="' + pos.anchor + '">' + esc(a.valueText) + '</text>' +
        '</g>';
    });
    return '<svg class="fd-cov-svg" viewBox="0 0 ' + COV_SIZE.w + ' ' + COV_SIZE.h + '" role="img" aria-labelledby="fd-cov-svg-t fd-cov-svg-d">' +
      '<title id="fd-cov-svg-t">岗位证据覆盖（六项）雷达图</title>' +
      '<desc id="fd-cov-svg-d">' + esc(covSummaryText(coverage)) + '</desc>' +
      '<g class="fd-cov-gridg" aria-hidden="true">' + grid + '</g>' +
      '<g class="fd-cov-plot" aria-hidden="true">' + plot + dots + '</g>' +
      '<g class="fd-cov-labels" aria-hidden="true">' + labels + '</g>' +
      '</svg>';
  }

  function covNoteText() {
    return '覆盖≠匹配；「已判定不满足」也算已判定。六轴算法不同，不求和不平均、不按面积排名。';
  }
  function covLinkHTML(jobHref, label) {
    return '<a class="fd-cov-link" href="' + esc(jobHref) + '">' + esc(label) + ' <span aria-hidden="true">↗</span></a>';
  }

  function covDetailsHTML(coverage) {
    var rows = coverage.axes.map(function (a) {
      return '<li class="fd-cov-item" data-axis="' + a.key + '" data-axis-state="' + a.state + '">' +
        '<div class="fd-cov-item-head"><span class="fd-cov-name">' + esc(a.label) + '</span><span class="fd-cov-val">' + esc(a.valueText) + '</span></div>' +
        '<p class="fd-cov-frac">' + esc(a.fracText) + '</p>' +
        '<p class="fd-cov-ids">' + esc(a.idsText || '要求编号：—') + '</p>' +
        '<p class="fd-cov-why"><span class="fd-cov-k">缺失说明</span>' + esc(a.why) + '</p>' +
        '</li>';
    }).join('');
    var foot = '本次要求 N = ' + coverage.total + ' 条';
    if (coverage.allIds.length) { foot += '（' + covJoin(coverage.allIds) + '）'; }
    foot += '；其它类别 ' + coverage.otherCount + ' 条';
    if (coverage.otherCount) { foot += '（' + covJoin(coverage.otherIds) + '）'; }
    foot += '。其它类别计入 N，但不计入四类权重。';
    if (coverage.skipped) { foot += '另有 ' + coverage.skipped + ' 条无法识别的条目未计入。'; }
    foot += '缺轴显示「— 不适用 / 不可用 / 资料不足」，不补零、不闭合；有要求但全部 unknown 时显示 0%，只表示尚未判定，不是能力 0 分。';
    return '<section class="fd-cov-details" id="fd-cov-details" aria-labelledby="fd-cov-details-title">' +
      '<div class="fd-cov-details-head"><h2 id="fd-cov-details-title">六项覆盖明细</h2><p>分子 / 分母 · 要求编号 · 缺失说明</p></div>' +
      '<ul class="fd-cov-list" tabindex="0" role="list" aria-label="六项证据覆盖明细：逐项列出分子、分母、要求编号与缺失说明">' + rows + '</ul>' +
      '<p class="fd-cov-foot">' + esc(foot) + '</p>' +
      '</section>';
  }

  // 返回 { card, details }：封面卡放标题右侧；明细清单紧随其下，独立成带、可键盘阅读。
  function covHTML(job, coverage, jobHref, isSynthetic) {
    coverage = coverage || { state: 'none', axes: [], valued: 0 };
    var covState = coverage.state || 'none';
    var badge = isSynthetic ? '<span class="fd-soft-badge fd-cov-demo">示例数据</span>' : '';
    var head = '<div class="fd-cov-head"><h2 class="fd-cov-title" id="fd-cov-title">岗位证据覆盖（六项）</h2>' + badge + '</div>';
    var card;
    if (covState === 'loading') {
      card = '<aside class="fd-cov" id="fd-cov" data-cov-state="loading" aria-labelledby="fd-cov-title" aria-busy="true">' + head +
        '<p class="fd-cov-state-text" role="status"><span class="fd-spinner fd-cov-spinner" aria-hidden="true"></span>正在读取这一岗的六项覆盖…</p></aside>';
      return { card: card, details: '' };
    }
    if (covState === 'error') {
      card = '<aside class="fd-cov" id="fd-cov" data-cov-state="error" aria-labelledby="fd-cov-title">' + head +
        '<p class="fd-cov-state-title">证据暂时没有读出来</p>' +
        '<p class="fd-cov-state-text">这不代表这一岗没有评估。岗位本身、JD 原文与右侧岗位分仍可查看；本页没有写入任何记录。</p>' +
        '<p class="fd-cov-state-detail">' + esc(coverage.reason || '证据接口读取失败。') + '</p>' +
        '<button type="button" class="fd-cov-retry" data-evidence-retry>重新读取证据 <span aria-hidden="true">↻</span></button>' +
        covLinkHTML(jobHref, '在完整页查看（只读）') +
        '</aside>';
      return { card: card, details: '' };
    }
    if (covState === 'none') {
      card = '<aside class="fd-cov" id="fd-cov" data-cov-state="none" aria-labelledby="fd-cov-title">' + head +
        '<p class="fd-cov-state-title">尚无岗位证据评估</p>' +
        '<p class="fd-cov-state-text">这一岗还没有保存逐条证据评估，所以不画覆盖率、不显示数字。去完整岗位页只会查看；本页不会自动发起评估或写入。</p>' +
        covLinkHTML(jobHref, '在完整页查看（只读）') +
        '</aside>';
      return { card: card, details: '' };
    }
    if (covState === 'damaged') {
      card = '<aside class="fd-cov" id="fd-cov" data-cov-state="damaged" aria-labelledby="fd-cov-title">' + head +
        '<p class="fd-cov-state-title">资料不足</p>' +
        '<p class="fd-cov-state-text">' + esc(coverage.reason || '评估记录格式无法识别，六项覆盖无法统计。') + '不按 0 计、不画图、不补零。</p>' +
        covLinkHTML(jobHref, '在完整页查看全部证据') +
        '</aside>';
      return { card: card, details: '' };
    }
    var fig = coverage.valued > 0 ? covSvg(coverage) : '';
    var note = '<p class="fd-cov-note">' + esc(covNoteText()) + '</p>';
    var body;
    if (fig) {
      body = '<div class="fd-cov-body"><div class="fd-cov-figure">' + fig + '</div><div class="fd-cov-side">' + note + covLinkHTML(jobHref, '在完整页查看全部证据') + '</div></div>';
    } else {
      var noValueText = covState === 'empty'
        ? '这份评估里还没有逐条要求（N = 0），六项均为「— 不适用」；不画图、不补零。'
        : '已有评估，但六项里没有可画的数值（旧格式缺列或字段资料不足）；不画图、不补零，也不拿 0 代替。';
      body = '<div class="fd-cov-body"><div class="fd-cov-side"><p class="fd-cov-state-text">' + esc(noValueText) + '</p>' + note + covLinkHTML(jobHref, '在完整页查看全部证据') + '</div></div>';
    }
    card = '<aside class="fd-cov" id="fd-cov" data-cov-state="' + covState + '" data-valued="' + coverage.valued + '" aria-labelledby="fd-cov-title">' + head + body + '</aside>';
    return { card: card, details: covDetailsHTML(coverage) };
  }

  function evidenceMatchesJob(data, jobId) {
    if (!covIsObject(data)) { return false; }
    var want = String(jobId);
    if (data.job !== undefined && data.job !== null) {
      if (!covIsObject(data.job) || data.job.id == null || String(data.job.id) !== want) { return false; }
    }
    if (data.assessment !== undefined && data.assessment !== null) {
      if (!covIsObject(data.assessment)) { return false; }
      if (data.assessment.job_id == null || String(data.assessment.job_id) !== want) { return false; }
    }
    return true;
  }
  function evidenceMismatchText() {
    return '证据返回的数据不属于当前岗位（job_id 校验未通过），已停止展示，避免串岗。';
  }

  function parseSummary(reportMd) {
    var lines = String(reportMd || '').split(/\r?\n/);
    for (var i = 0; i < lines.length; i += 1) {
      var match = /^\s*>\s?(.+)$/.exec(lines[i]);
      if (match) { return match[1].trim(); }
    }
    return '';
  }
  function reqRowHTML(req, index) {
    var status = req.status || 'unknown';
    var reason = req.reason || (status === 'unknown' ? '资料里还没有可核对的原文，先保留为未知。' : (status === 'met' ? '有原文可对照。' : '原文只能支持其中一部分，先标为部分有据。'));
    var kind = req.kind === 'nice' ? '加分项' : '核心要求';
    return '<li class="fd-req-row">' +
      '<span class="fd-req-no" aria-hidden="true">' + pad2(index + 1) + '</span>' +
      '<div class="fd-req-main"><span class="fd-req-title">' + esc(req.text || '未命名要求') + '</span>' +
      '<p class="fd-req-reason">' + esc(reason) + '</p>' +
      '<span class="fd-req-reference">' + kind + (req.category ? ' · ' + esc(req.category) : '') + '</span></div>' +
      evidenceBadge(status) + '</li>';
  }
  function briefHTML(job, summary, jobHref) {
    if (summary) {
      return '<div class="fd-brief">' +
        '<span class="fd-brief-icon" aria-hidden="true">✦</span>' +
        '<div class="fd-brief-main">' +
          '<p class="fd-brief-label">原报告摘要 <span class="fd-soft-badge">摘自原报告</span></p>' +
          '<p class="fd-brief-text">' + esc(summary) + '</p>' +
          '<p class="fd-brief-hint">摘自岗位记录里的原报告，不改写；原报告与右侧逐条证据评估相互独立。没有摘要时留空。<a href="' + jobHref + '">查看原报告 ↗</a></p>' +
        '</div></div>';
    }
    return '<div class="fd-brief">' +
      '<span class="fd-brief-icon" aria-hidden="true">✦</span>' +
      '<div class="fd-brief-main"><p class="fd-brief-label">原报告摘要 <span class="fd-soft-badge">尚未生成</span></p>' +
      '<p class="fd-brief-text is-empty">这岗还没有可展示的评估摘要。先看下面的 JD 原文；需要时在<a href="' + jobHref + '">完整岗位页</a>发起评估，结果生成后会显示在这里。</p></div></div>';
  }
  function renderDetail() {
    var job = state.job;
    if (!job) { return; }
    var assessment = state.assessment;
    var reqs = assessment && Array.isArray(assessment.requirements)
      ? assessment.requirements.filter(function (r) { return covIsObject(r); })
      : [];
    var coverage = state.evidenceLoading
      ? { state: 'loading', valued: 0, axes: [], reason: '' }
      : (state.evidenceError
        ? { state: 'error', valued: 0, axes: [], reason: state.evidenceError }
        : computeEvidenceCoverage(assessment));
    var summary = parseSummary(job.report_md);
    var jobHref = '/job/' + encodeURIComponent(job.id);
    var reviewHref = '/review?job=' + encodeURIComponent(job.id);
    var ordered = orderedJobs(state.jobs);
    var idx = ordered.findIndex(function (j) { return j.id === job.id; });
    var jobScore = jobScoreValue(job);
    var isSynthetic = isSyntheticAssessment(assessment);
    var outputDate = fmtDate(job.updated_at) || fmtDate(job.first_seen_at) || '未记录';
    var title = titleHTML(job.title || '未命名岗位');
    var company = esc(job.company || '公司未填写');
    var jd = String(job.jd || '').trim();
    var tags = Array.isArray(job.tags) ? job.tags.filter(Boolean) : [];
    var source = job.source || '来源未记录';
    var metaItems = [
      '<li>' + esc(job.location || '地点未填写') + '</li>',
      '<li class="fd-salary">' + esc(job.salary || '薪资未填写') + '</li>',
      '<li class="fd-job-score">岗位分 ' + (jobScore === null ? '未填写' : esc(fmtScore(jobScore))) + '</li>',
      '<li>' + statusChip(job.status) + '</li>',
      '<li>' + esc(source) + '</li>'
    ];
    if (tags.length) { metaItems.push('<li>' + esc(tags.join(' / ')) + '</li>'); }
    // 数据标记只跟数据条件走：评估自报 prototype_synthetic，或隔离样例库的 fake-job-* 记录。
    // 线上库里没有这类记录，因此不会把真实岗位误标；静态页面里也不写“全部是样例”这种概括。
    var covSynthetic = isSynthetic || /^fake-job-/.test(String(job.id || ''));
    var cov = covHTML(job, coverage, jobHref, covSynthetic);
    var requirementsHead = state.evidenceError
      ? '<p>证据暂时不可用</p>'
      : (state.evidenceLoading
        ? '<p>正在读取逐条证据…</p>'
        : (coverage.state === 'damaged'
          ? '<p>评估记录格式无法识别</p>'
          : (reqs.length ? '<p>从 JD 拆成 ' + reqs.length + ' 个关键要求</p>' : '<p>还没有逐条证据对照</p>')));
    var requirementsBody;
    if (state.evidenceError) {
      requirementsBody = '<div class="fd-inline-empty fd-inline-error"><strong>逐条证据暂时没有读出来</strong>' +
        '<p>证据接口这次没有返回可用结果；这不代表这一岗没有评估，也不代表尚未生成。岗位本身、JD 原文和队列里的岗位分仍保留。</p>' +
        '<button type="button" class="fd-textlink-btn" data-evidence-retry>重新读取证据 <span aria-hidden="true">↻</span></button></div>';
    } else if (state.evidenceLoading) {
      requirementsBody = '<div class="fd-inline-empty fd-inline-loading" role="status"><span class="fd-spinner" aria-hidden="true"></span><p>正在读取逐条证据对照…</p></div>';
    } else if (coverage.state === 'damaged') {
      requirementsBody = '<div class="fd-inline-empty fd-inline-error"><strong>评估记录格式无法识别</strong>' +
        '<p>' + esc(coverage.reason || '这份评估的 requirements 不是可识别的列表。') + '六项覆盖也不按 0 计；可以到完整岗位页查看原始记录。</p>' +
        '<a href="' + jobHref + '">到完整岗位页查看 →</a></div>';
    } else if (reqs.length) {
      requirementsBody = '<ol class="fd-req-list">' + reqs.map(reqRowHTML).join('') + '</ol>';
    } else {
      requirementsBody = '<div class="fd-inline-empty"><strong>这一岗还没有可用的逐条证据评分</strong><p>目前只能读 JD 原文，还看不到逐条要求对应的原文依据。可以由你到完整岗位页发起评估；本页只读，不会自动调用 AI，也不会把未知写成已知。</p><a href="' + jobHref + '">到完整岗位页了解 →</a></div>';
    }

    var hero = '<article class="fd-hero-card" aria-labelledby="fd-job-title">' +
      '<div class="fd-hero-top">' +
        '<span class="fd-ord">岗位 <b>' + pad2(idx < 0 ? 1 : idx + 1) + '</b><span>/ ' + pad2(state.jobs.length) + '</span></span>' +
        '<span class="fd-focus-pill">待你决策</span>' +
        '<span class="fd-hero-top-spacer"></span>' +
        '<a class="fd-ev-jump" href="#fd-right">查看证据与建议 <span aria-hidden="true">↓</span></a>' +
        '<a class="fd-hero-link" href="' + jobHref + '">完整页 <span aria-hidden="true">↗</span></a>' +
      '</div>' +
      '<div class="fd-ident-row">' +
        '<div class="fd-ident-col">' +
          '<div class="fd-ident">' +
            '<span class="fd-ident-avatar ' + toneClass(job.id) + '" aria-hidden="true">' + esc(initialOf(job.company || job.title)) + '</span>' +
            '<div class="fd-ident-main"><p class="fd-company-line"><strong>' + company + '</strong><span>内容运营方向 · 记录于 ' + esc(fmtDate(job.first_seen_at) || '未记录') + '</span></p>' +
            '<h1 class="fd-job-title" id="fd-job-title" data-job-id="' + esc(job.id) + '" tabindex="-1">' + title + '</h1></div>' +
          '</div>' +
          '<ul class="fd-facts">' + metaItems.join('') + '</ul>' +
        '</div>' +
        cov.card +
      '</div>' +
      cov.details +
      briefHTML(job, summary, jobHref) +
      '<section class="fd-section" aria-labelledby="fd-req-heading">' +
        '<div class="fd-section-head"><h2 id="fd-req-heading">岗位在找什么</h2>' +
        requirementsHead +
        '</div>' +
        requirementsBody +
      '</section>' +
      '<details class="fd-jd"' + (jd ? ' open' : '') + '>' +
        '<summary><span class="fd-jd-summary-title"><span aria-hidden="true">▤</span>招聘方原文' + (isSynthetic ? ' <span class="fd-soft-badge">示例数据 JD</span>' : '') + '</span><span class="fd-jd-toggle">大纲与全文</span></summary>' +
        '<div class="fd-jd-body"><p class="fd-jd-note">逐字展示记录里的 JD，不改写、不补全；缺口仍以原文为准。</p>' +
        '<pre class="fd-jd-text">' + (jd ? esc(jd) : '还没有抓到 JD 原文。可以到完整岗位页补全后再评估。') + '</pre></div>' +
      '</details>' +
      '<div class="fd-hero-foot"><span>记录更新于 ' + esc(outputDate) + '</span><span><a href="' + jobHref + '">在完整岗位页打开 ↗</a></span></div>' +
      '</article>';

    els.center.innerHTML = hero;
    els.right.innerHTML = rightHTML(job, assessment, reqs, jobHref, reviewHref);
    // 玄学小参考只依赖岗位 id 与该岗标题；右栏每次重绘后重新挂载，避免证据刷新吞掉卡片。
    if (window.Oracle && typeof window.Oracle.mount === 'function') {
      try { window.Oracle.mount(job); } catch (_err) { /* 排盘模块异常不影响岗位主内容 */ }
    }
  }

  function verdictHeading(verdict) {
    return ({ '强烈推荐': '值得优先推进', '推荐': '值得进入下一步', '可尝试': '可尝试了解，先确认关键项', '机会小': '先补齐关键证据', '不建议': '暂不建议优先投入', '信息不足': '先补证据，再看结论' })[verdict] || '先补证据，再看结论';
  }
  function countBy(items, status) {
    return items.filter(function (r) { return r.status === status; }).length;
  }
  function stageOf(status) {
    if (['已投递', '已回复', '面试中', 'Offer'].indexOf(status) >= 0) { return 'advanced'; }
    if (['已拒', '不投'].indexOf(status) >= 0) { return 'passed'; }
    return 'open';
  }
  function confirmHTML(job, hasEvidence) {
    var stage = stageOf(job.status);
    var stateLabel = job.status || '待评估';
    var kicker = '<div class="fd-confirm-kicker"><span class="fd-confirm-kicker-left"><span class="fd-cd" aria-hidden="true"></span>' +
      (stage === 'open' ? '最后确认 · 待你操作' : '最后确认 · 记录中的状态') +
      '</span><span class="fd-confirm-chip">只读 · 未写入</span></div>';
    var foot = '<p class="fd-confirm-foot">本页只读，不会自动修改岗位状态、投递或发送消息；也不会改动事实底稿。</p>';
    var jobHref = '/job/' + encodeURIComponent(job.id);
    if (stage === 'advanced') {
      return '<section class="fd-confirm" aria-labelledby="fd-confirm-title">' + kicker +
        '<h2 id="fd-confirm-title">这一岗已在推进中</h2>' +
        '<p class="fd-confirm-text">记录里的状态是「' + esc(stateLabel) + '」。下一步请到完整岗位页查看跟进时间线、联系人或补记；本页只读，不会修改状态、写入提醒，也不会发送任何消息。</p>' +
        '<div class="fd-confirm-actions"><button type="button" class="fd-btn-ghost" id="fd-skip-btn">看下一岗</button>' +
        '<a class="fd-btn-primary" href="' + jobHref + '">去完整岗位页跟进 <span aria-hidden="true">→</span></a></div>' + foot + '</section>';
    }
    if (stage === 'passed') {
      return '<section class="fd-confirm" aria-labelledby="fd-confirm-title">' + kicker +
        '<h2 id="fd-confirm-title">这一岗已放后</h2>' +
        '<p class="fd-confirm-text">记录里的状态是「' + esc(stateLabel) + '」。你仍可回看证据和 JD；如需重新考虑，请到完整岗位页由你手动调整状态。本页只读，不会修改记录或发送消息。</p>' +
        '<div class="fd-confirm-actions"><button type="button" class="fd-btn-ghost" id="fd-skip-btn">看下一岗</button>' +
        '<a class="fd-btn-primary" href="' + jobHref + '">打开完整岗位页 <span aria-hidden="true">→</span></a></div>' + foot + '</section>';
    }
    if (hasEvidence) {
      return '<section class="fd-confirm" aria-labelledby="fd-confirm-title">' + kicker +
        '<h2 id="fd-confirm-title">加入投递计划？</h2>' +
        '<p class="fd-confirm-text">证据已经摆在上面，下一步由你决定。若要登记推进状态，请到完整岗位页由你确认后操作；本页只读，不会自动修改岗位状态或发送任何消息。</p>' +
        '<div class="fd-confirm-actions"><button type="button" class="fd-btn-ghost" id="fd-skip-btn">先不加入</button>' +
        '<a class="fd-btn-primary" href="' + jobHref + '">去完整岗位页登记状态 <span aria-hidden="true">→</span></a></div>' + foot + '</section>';
    }
    return '<section class="fd-confirm" aria-labelledby="fd-confirm-title">' + kicker +
      '<h2 id="fd-confirm-title">先了解，再决定？</h2>' +
      '<p class="fd-confirm-text">这一岗还缺证据对照。建议先读 JD、补评估，再由你判断要不要加入投递计划。本页只读，不会修改状态，也不会发送任何消息。</p>' +
      '<div class="fd-confirm-actions"><button type="button" class="fd-btn-ghost" id="fd-skip-btn">先不加入</button>' +
      '<a class="fd-btn-primary" href="' + jobHref + '">到完整岗位页 <span aria-hidden="true">→</span></a></div>' + foot + '</section>';
  }
  function evidenceErrorHTML(jobHref) {
    return '<section class="fd-evidence fd-evidence-error" role="alert" aria-labelledby="fd-ev-error-title">' +
      '<div class="fd-ev-head"><h2 class="fd-ev-title" id="fd-ev-error-title" tabindex="-1"><span class="fd-ev-title-icon" aria-hidden="true">!</span>证据与建议暂时没有读出来</h2><span class="fd-soft-badge">读取失败</span></div>' +
      '<p class="fd-evid-error-text">证据接口这次没有返回可用结果。岗位本身、JD 原文和队列里的岗位分仍可查看；这不代表「没有评估」，也没有改动任何记录。</p>' +
      '<p class="fd-evid-error-detail">具体原因：' + esc(state.evidenceError || '证据接口读取失败。') + '</p>' +
      '<div class="fd-ev-actions"><button type="button" class="fd-btn-primary" id="fd-evidence-retry" data-evidence-retry>重新读取证据 <span aria-hidden="true">↻</span></button><a class="fd-textlink" href="' + jobHref + '">去完整岗位页查看 ↗</a></div>' +
      '<p class="fd-suggest-foot">本页只读，不会自动修改岗位状态或投递。</p>' +
      '</section>';
  }
  function rightHTML(job, assessment, reqs, jobHref, reviewHref) {
    if (state.evidenceError) { return evidenceErrorHTML(jobHref); }
    var confirm = confirmHTML(job, !!(assessment && reqs.length));
    if (assessment && reqs.length) {
      var computed = assessment.computed || {};
      var score = asNumber(computed.score);
      var angle = score === null ? 0 : Math.max(0, Math.min(100, score)) * 3.6;
      var verdict = assessment.verdict || computed.verdict || '信息不足';
      var must = reqs.filter(function (r) { return r.kind === 'must'; });
      var rightItems = must.length ? must : reqs;
      var knownCounts = {
        met: countBy(must.length ? must : reqs, 'met'),
        partial: countBy(must.length ? must : reqs, 'partial'),
        unknown: countBy(must.length ? must : reqs, 'unknown')
      };
      var allUnknown = reqs.filter(function (r) { return r.status === 'unknown' || r.status === 'missing'; });
      var unknownMap = {};
      (Array.isArray(assessment.unknowns) ? assessment.unknowns : []).forEach(function (u) { unknownMap[u.requirement_id] = u; });
      var subParts = [];
      if (knownCounts.met) { subParts.push(knownCounts.met + ' 项有原文'); }
      if (knownCounts.partial) { subParts.push(knownCounts.partial + ' 项部分有据'); }
      subParts.push(knownCounts.unknown ? knownCounts.unknown + ' 项待核对' : '核心项已逐条判定');
      var summary = String(assessment.summary || '').trim();
      var warnings = Array.isArray(assessment.warnings) ? assessment.warnings.filter(Boolean) : [];
      var isSynthetic = isSyntheticAssessment(assessment);
      var jobScore = jobScoreValue(job);
      var scoreNote = scoreNoteText(jobScore, score);

      var evidenceItems = rightItems.map(function (req, index) {
        var status = EVIDENCE_LABEL[req.status] ? req.status : 'unknown';
        var evidence = String(req.evidence || '').trim();
        var reason = String(req.reason || '').trim() || '暂无补充说明。';
        var source = String(req.source || '').trim();
        var jdQuote = String(req.jd_quote || '').trim();
        var toggleId = 'fd-reason-' + index;
        var quoteHTML = evidence
          ? '<blockquote class="fd-evid-quote">“' + esc(evidence) + '”</blockquote>'
          : '<p class="fd-evid-quote">尚未找到可核对的原文，先保留为' + (status === 'missing' ? '未见证据' : '待核对') + '。</p>';
        return '<li class="fd-evid-item">' +
          '<div class="fd-evid-top"><span class="fd-evid-no" aria-hidden="true">' + pad2(index + 1) + '</span>' +
          '<span class="fd-evid-text">' + esc(req.text || '未命名要求') + '</span>' + evidenceBadge(status) + '</div>' +
          quoteHTML +
          '<div class="fd-evid-source">' + (source ? '<span>依据 <strong>' + esc(source) + '</strong></span>' : '<span>尚无原文出处</span>') +
          '<button type="button" class="fd-req-toggle" data-toggle-id="' + toggleId + '" aria-expanded="false" aria-controls="' + toggleId + '">判断说明 +</button></div>' +
          '<div class="fd-evid-more" id="' + toggleId + '" hidden><strong>为什么是这个状态：</strong>' + esc(reason) +
          (jdQuote ? '<br><strong>对应 JD：</strong>' + esc(jdQuote) : '') +
          (req.evidence_verified === true ? '<br>引文已通过本地原文核对。' : '') + '</div>' +
          '</li>';
      }).join('');

      var suggestionItems = allUnknown.slice(0, 3).map(function (req, index) {
        var u = unknownMap[req.id] || {};
        var text = String(u.question || '').trim() || ('先确认「' + (req.text || '未命名要求') + '」是否有原文依据。');
        return '<li><span class="fd-sug-no" aria-hidden="true">' + pad2(index + 1) + '</span><span>' + esc(text) + '</span></li>';
      }).join('');
      if (!suggestionItems) {
        suggestionItems = '<li><span class="fd-sug-no" aria-hidden="true">01</span><span>当前要求都有原文或已判定，下一步可人工核对简历表述与岗位重点。</span></li>';
      }

      var evidenceCard = '<section class="fd-evidence" aria-labelledby="fd-ev-title">' +
        '<div class="fd-ev-head"><h2 class="fd-ev-title" id="fd-ev-title" tabindex="-1"><span class="fd-ev-title-icon" aria-hidden="true">✦</span>证据与建议 <span class="fd-ev-title-tail">· 最后确认</span></h2>' +
        '<span class="fd-soft-badge">' + (isSynthetic ? '示例数据 · 非 AI 实际评估' : '只读分析') + '</span></div>' +
        '<div class="fd-verdict-block">' +
          '<div class="fd-verdict-top"><div class="fd-verdict-main"><p class="fd-verdict-kicker">当前证据判断 · 仅供参考</p>' +
          '<h3 class="fd-verdict-heading">' + esc(verdictHeading(verdict)) + '</h3>' +
          '<p class="fd-verdict-sub">核心要求：' + esc(subParts.join('，')) + '</p></div>' +
          '<div class="fd-score" style="--fd-score-angle:' + angle.toFixed(1) + 'deg" role="img" aria-label="' + esc(scoreAria(score, isSynthetic)) + '">' +
          '<span class="fd-score-inner"><span class="fd-score-num">' + esc(fmtScore(score)) + '</span><span class="fd-score-label">' + (isSynthetic ? '示例证据分' : '证据分') + '</span></span></div></div>' +
          (summary ? '<p class="fd-verdict-summary">' + esc(summary) + '</p>' : '') +
          '<div class="fd-verdict-counts"><span>' + knownCounts.met + ' 项有原文</span><span>' + knownCounts.partial + ' 项部分有据</span><span class="fd-count-muted">' + knownCounts.unknown + ' 项待核对</span></div>' +
        '</div>' +
        (scoreNote ? '<p class="fd-score-note fd-score-note-light">' + esc(scoreNote) + '</p>' : '') +
        '<details class="fd-evid-fold"><summary class="fd-evid-fold-summary"><span>证据对照（' + rightItems.length + ' 项核心要求）</span><span class="fd-evid-fold-hint">展开原文与下一步</span></summary><div class="fd-evid-fold-body">' +
        '<div class="fd-evid-section"><div class="fd-evid-section-head"><h3>证据对照</h3><span>JD 要求 ↔ 已有原文 · 仅核心项</span></div>' +
        '<ol class="fd-evid-list">' + evidenceItems + '</ol></div>' +
        '<div class="fd-suggest"><p class="fd-suggest-title"><span class="fd-spark" aria-hidden="true">✦</span>' + (allUnknown.length ? '下一步，先确认这 ' + allUnknown.length + ' 件事' : '下一步，按已有证据推进') + '</p>' +
        '<ul class="fd-suggest-list">' + suggestionItems + '</ul>' +
        '<p class="fd-suggest-foot">未知项不会自动写成经历；确认前不补写事实。' + (warnings.length ? ' 另有 ' + warnings.length + ' 条提醒，见完整岗位页。' : '') + '</p></div>' +
        '</div></details>' +
        '</section>';

      return '<div class="fd-decision-card">' + evidenceCard + confirm + '</div>';
    }

    // Honest no-assessment state; never fabricates a score or a match.
    var noEvidenceCard = '<section class="fd-evidence" aria-labelledby="fd-ev-title">' +
      '<div class="fd-ev-head"><h2 class="fd-ev-title" id="fd-ev-title" tabindex="-1"><span class="fd-ev-title-icon" aria-hidden="true">✦</span>证据与建议 <span class="fd-ev-title-tail">· 最后确认</span></h2><span class="fd-soft-badge">尚无证据评分</span></div>' +
      '<div class="fd-verdict-block"><div class="fd-verdict-top"><div class="fd-verdict-main"><p class="fd-verdict-kicker">当前证据判断 · 暂无</p>' +
      '<h3 class="fd-verdict-heading">先补证据，再看结论</h3><p class="fd-verdict-sub">这一岗还没有可用的逐条证据评分。</p></div>' +
      '<div class="fd-score" style="--fd-score-angle:0deg" role="img" aria-label="尚无证据评分"><span class="fd-score-inner"><span class="fd-score-num">—</span><span class="fd-score-label">证据分</span></span></div></div></div>' +
      (jobScoreValue(job) !== null ? '<p class="fd-score-note fd-score-note-light">岗位记录里有「岗位分」' + esc(fmtScore(jobScoreValue(job))) + '（原 job.score）；它不是证据评分，这里不用它替代证据分。</p>' : '') +
      '<div class="fd-evid-section"><p class="fd-evid-empty">目前只能读左侧的 JD 原文，不能凭空给你编“匹配度”或“有原文”。需要时，由你到完整岗位页发起证据评分；结果生成后，右侧会自动按现有引用展示。</p>' +
      '<div class="fd-ev-actions"><a class="fd-btn-primary" href="' + jobHref + '">去完整岗位页发起评估 <span aria-hidden="true">→</span></a><a class="fd-textlink" href="' + reviewHref + '">打开简历工坊 ↗</a></div></div>' +
      '<div class="fd-suggest"><p class="fd-suggest-title"><span class="fd-spark" aria-hidden="true">✦</span>下一步，先确认这岗值不值得花时间</p>' +
      '<ul class="fd-suggest-list"><li><span class="fd-sug-no" aria-hidden="true">01</span><span>先读左侧 JD 原文，核对职责、要求和地点是否对得上。</span></li><li><span class="fd-sug-no" aria-hidden="true">02</span><span>没有证据对照前，不把未知当成已满足，也不急着定制简历。</span></li></ul>' +
      '<p class="fd-suggest-foot">这里不会自动调用 AI，也不会替你投递或联系。' + (job.status === '已评估' && !job.has_report ? ' 已经标记为「已评估」但没有报告文件时，请以完整岗位页为准。' : '') + '</p></div></section>';

    return '<div class="fd-decision-card">' + noEvidenceCard + confirm + '</div>';
  }

  // —— Navigation helpers, events, dialog ——
  var dialogOpener = null;
  function jumpToEvidence() {
    if (!els.right) { return; }
    var reduce = false;
    try { reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch (_err) { reduce = false; }
    try {
      els.right.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
    } catch (_err) {
      if (typeof els.right.scrollIntoView === 'function') { els.right.scrollIntoView(); }
    }
    focusEvidenceHeading();
    try {
      history.replaceState(history.state, '', location.pathname + location.search + '#fd-right');
    } catch (_err) { /* hash is optional; scroll + focus already worked */ }
    announce('已跳到证据与建议。');
  }
  function infoDialogFocusable() {
    if (!els.infoDialog) { return []; }
    return Array.prototype.slice.call(els.infoDialog.querySelectorAll('a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])')).filter(function (element) {
      return !element.hidden && element.getClientRects().length > 0;
    });
  }
  function openInfoDialog(opener) {
    if (!els.infoDialog) { return; }
    dialogOpener = opener || document.activeElement;
    if (typeof els.infoDialog.showModal === 'function') {
      if (!els.infoDialog.open) { els.infoDialog.showModal(); }
    } else {
      els.infoDialog.setAttribute('open', '');
    }
    focusElement(els.dialogClose || infoDialogFocusable()[0]);
  }
  function restoreDialogFocus() {
    var opener = dialogOpener;
    dialogOpener = null;
    if (opener && typeof opener.focus === 'function' && document.body.contains(opener)) { focusElement(opener); }
  }
  function closeInfoDialog() {
    if (!els.infoDialog) { return; }
    if (typeof els.infoDialog.close === 'function' && els.infoDialog.open) {
      els.infoDialog.close();
    } else {
      els.infoDialog.removeAttribute('open');
      restoreDialogFocus();
    }
  }
  function jumpToLibrary(mode, anchor) {
    var panel = $('fd-library');
    if (!panel) { return; }
    var toggle = $('fl-toggle');
    if (toggle && toggle.getAttribute('aria-expanded') === 'false') { toggle.click(); }
    try { panel.scrollIntoView({ block: 'start' }); } catch (_err) { panel.scrollIntoView(); }
    var add = $('fl-open-add');
    if (mode === 'add' && add) { add.click(); return; }
    var list = $('fl-job-list');
    if (list && list.focus) { list.focus({ preventScroll: true }); }
  }
  function onOpenLibrary(event) {
    var trigger = event.target && event.target.closest ? event.target.closest('[data-open-library]') : null;
    if (!trigger) { return false; }
    event.preventDefault();
    jumpToLibrary(trigger.getAttribute('data-open-library') || 'scroll', trigger);
    return true;
  }
  function bindEvents() {
    [els.queue, els.mobileQueue].forEach(function (container) {
      if (!container) { return; }
      container.addEventListener('click', function (event) {
        var button = event.target.closest ? event.target.closest('[data-job-id]') : null;
        if (!button) { return; }
        selectJob(button.getAttribute('data-job-id'), { scroll: true });
      });
    });
    if (els.mobilePicker) {
      if (els.queue) {
        els.queue.addEventListener('click', function (event) {
          onOpenLibrary(event);
        });
      }
      els.mobilePicker.addEventListener('change', function () {
        if (els.mobilePicker.value) { selectJob(els.mobilePicker.value, { scroll: true }); }
      });
    }
    if (els.searchForm) {
      els.searchForm.addEventListener('submit', function (event) {
        event.preventDefault();
        var jobs = filteredJobs();
        if (!jobs.length) {
          announce('没有匹配的岗位，按 Esc 清除搜索。');
          return;
        }
        selectJob(jobs[0].id, { scroll: true });
      });
    }
    if (els.searchInput) {
      els.searchInput.addEventListener('input', function () {
        state.query = els.searchInput.value || '';
        renderQueues();
      });
      els.searchInput.addEventListener('keydown', function (event) {
        if (event.key === 'Escape') {
          if (els.searchInput.value) {
            els.searchInput.value = '';
            state.query = '';
            renderQueues();
            announce('已清除岗位队列搜索。');
          } else {
            els.searchInput.blur();
          }
        }
      });
    }
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && state.query && els.searchInput &&
          document.activeElement !== els.searchInput &&
          !(els.infoDialog && els.infoDialog.open)) {
        els.searchInput.value = '';
        state.query = '';
        renderQueues();
        announce('已清除岗位队列搜索。');
      }
    });
    if (els.center) {
      els.center.addEventListener('click', function (event) {
        if (!event.target.closest) { return; }
        if (onOpenLibrary(event)) { return; }
        var jump = event.target.closest('.fd-ev-jump');
        if (jump) {
          event.preventDefault();
          jumpToEvidence();
          return;
        }
        var evidenceRetry = event.target.closest('[data-evidence-retry]');
        if (evidenceRetry) {
          loadEvidence();
          return;
        }
        var retryJobs = event.target.closest('#fd-retry-jobs');
        if (retryJobs) {
          loadJobs({ focus: true });
          return;
        }
        var retry = event.target.closest('#fd-retry-btn');
        if (retry && state.selectedId) {
          renderSkeleton();
          loadJob(state.selectedId, { focus: true });
        }
      });
    }
    if (els.right) {
      els.right.addEventListener('click', function (event) {
        if (!event.target.closest) { return; }
        if (onOpenLibrary(event)) { return; }
        var evidenceRetry = event.target.closest('[data-evidence-retry]');
        if (evidenceRetry) {
          loadEvidence();
          return;
        }
        var toggle = event.target.closest('.fd-req-toggle');
        if (toggle) {
          var id = toggle.getAttribute('data-toggle-id');
          var detail = id ? $(id) : null;
          if (detail) {
            var isOpen = toggle.getAttribute('aria-expanded') === 'true';
            toggle.setAttribute('aria-expanded', isOpen ? 'false' : 'true');
            detail.hidden = isOpen;
            toggle.textContent = isOpen ? '判断说明 +' : '收起说明 −';
          }
          return;
        }
        var skip = event.target.closest('#fd-skip-btn');
        if (skip) {
          var next = nextJobId();
          if (!next) {
            announce('队列里只有这一岗，未写入任何跳过状态。');
            return;
          }
          selectJob(next, { push: true, scroll: true });
          announce('已切到下一岗。本页只读，不会写入跳过状态。');
        }
      });
    }
    document.addEventListener('fd:library-changed', function (event) {
      var detail = (event && event.detail) || {};
      if (detail.action === 'trash' && state.selectedId && String(detail.id) === String(state.selectedId)) {
        try { history.replaceState({}, '', '/'); } catch (_err) { /* 读取失败时页面会给出回队列链接。 */ }
      }
      loadJobs({ focus: false });
    });
    window.addEventListener('popstate', function () {
      onLocationChange();
    });

    if (els.infoDialog) {
      Array.prototype.forEach.call(document.querySelectorAll('[data-info-open]'), function (button) {
        button.addEventListener('click', function (event) {
          event.preventDefault();
          openInfoDialog(button);
        });
      });
      [els.dialogClose, els.dialogDone].forEach(function (button) {
        if (!button) { return; }
        button.addEventListener('click', function () { closeInfoDialog(); });
      });
      els.infoDialog.addEventListener('click', function (event) {
        if (event.target === els.infoDialog) { closeInfoDialog(); }
      });
      els.infoDialog.addEventListener('close', restoreDialogFocus);
      els.infoDialog.addEventListener('keydown', function (event) {
        if (event.key === 'Escape') {
          event.preventDefault();
          closeInfoDialog();
          return;
        }
        if (event.key !== 'Tab') { return; }
        var items = infoDialogFocusable();
        if (!items.length) { return; }
        var first = items[0];
        var last = items[items.length - 1];
        var active = document.activeElement;
        if (event.shiftKey) {
          if (active === first || !els.infoDialog.contains(active)) {
            event.preventDefault();
            focusElement(last);
          }
        } else if (active === last || !els.infoDialog.contains(active)) {
          event.preventDefault();
          focusElement(first);
        }
      });
    }
  }

  function updateKbdHint() {
    var kbd = els.searchForm ? els.searchForm.querySelector('.fd-kbd') : null;
    if (!kbd) { return; }
    var isApple = /Mac|iPhone|iPad|iPod/.test(navigator.platform || navigator.userAgent || '');
    kbd.textContent = isApple ? '⌘K' : 'Ctrl K';
  }

  function init() {
    els.queue = $('fd-queue');
    els.mobileQueue = $('fd-mobile-queue');
    els.mobilePicker = $('fd-mobile-picker');
    els.center = $('fd-center');
    els.right = $('fd-right');
    els.searchForm = $('fd-search-form');
    els.searchInput = $('fd-search-input');
    els.live = $('fd-live');
    els.infoBtn = $('fd-info-btn');
    els.infoDialog = $('fd-info-dialog');
    els.dialogClose = $('fd-dialog-close');
    els.dialogDone = $('fd-dialog-done');
    updateKbdHint();
    bindEvents();
    loadJobs();
  }

  var exported = {
    asNumber: asNumber,
    fmtScore: fmtScore,
    titleHTML: titleHTML,
    jobStage: jobStage,
    groupsFor: groupsFor,
    orderedJobs: orderedJobs,
    filteredJobsFor: filteredJobsFor,
    navigationJobsFor: navigationJobsFor,
    nextJobIdFor: nextJobIdFor,
    evidencePayloadOK: evidencePayloadOK,
    evidenceErrorText: evidenceErrorText,
    evidenceMatchesJob: evidenceMatchesJob,
    evidenceMismatchText: evidenceMismatchText,
    computeEvidenceCoverage: computeEvidenceCoverage,
    covSummaryText: covSummaryText,
    covSegments: covSegments,
    covSvg: covSvg,
    covDetailsHTML: covDetailsHTML,
    covHTML: covHTML,
    covNoteText: covNoteText,
    scoreAria: scoreAria,
    scoreNoteText: scoreNoteText,
    queueScoreChip: queueScoreChip
  };
  if (typeof module !== 'undefined' && module.exports) { module.exports = exported; }
  if (typeof document === 'undefined') { return; }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
