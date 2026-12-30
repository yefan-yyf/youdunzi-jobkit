/* 求职工作台 · 求职 CRM / 今日待办
   所有用户输入都经过 esc() 后才进入 innerHTML；需要交互的元素用 data-act / data-form 事件委托。 */
(function () {
  'use strict';

  var TABS = ['today', 'pipeline', 'contacts', 'interviews', 'tasks', 'companies', 'docs'];
  var DEFAULT_STATUSES = ['待评估', '已评估', '已投递', '已回复', '面试中', '已拒', 'Offer', '不投'];
  var DEFAULT_GROUP_LABELS = { overdue: '逾期', today: '今天', next7: '未来 7 天', later: '更远', undated: '待定' };
  var GROUP_DESCS = {
    overdue: '已经过点，先处理这些',
    today: '今天到期，或今天有面试',
    next7: '接下来 7 天',
    later: '更远期的安排',
    undated: '还没定时间，补个日期更好排'
  };
  var GROUP_EMPTY = {
    overdue: '没有逾期的任务。',
    today: '今天还没有到期的任务或面试。',
    next7: '未来 7 天还没有安排。',
    later: '更远的日子还没有安排。',
    undated: '没有待定任务。'
  };
  var TIMELINE_KIND_LABELS = {
    job: '岗位', task: '任务', interview: '面试', contact: '联系人', company: '公司', document: '资料', note: '记录'
  };
  var INTERVIEW_MODES = ['', '电话', '视频', '现场', '其他'];
  var CONTACT_CHANNELS = ['BOSS直聘', '微信', '邮箱', '电话', '脉脉', '领英', '其他'];
  var FALLBACK_ALLOWED_EXTS = ['.pdf', '.doc', '.docx', '.xlsx', '.png', '.jpg', '.jpeg', '.md', '.txt'];

  var state = {
    cfg: null,
    token: '',
    data: null,
    tab: 'today',
    loading: true,
    error: '',
    refreshing: false,
    edit: { contact: null, interview: null, task: null, company: null },
    companyDraft: null,
    taskFilter: 'open',
    contactQuery: '',
    contactCompany: '',
    busyJobs: {},
    dragJob: null
  };

  /* ------------------------------------------------------------------ */
  /* 基础工具                                                             */
  /* ------------------------------------------------------------------ */

  function esc(value) {
    return String(value === null || value === undefined ? '' : value).replace(/[&<>"']/g, function (ch) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
  }

  function pad(n) { return (n < 10 ? '0' : '') + n; }

  function parseWhen(value) {
    if (!value) return null;
    var text = String(value);
    var d;
    if (/^\d{4}-\d{2}-\d{2}$/.test(text)) d = new Date(text + 'T00:00:00');
    else d = new Date(text);
    return isNaN(d.getTime()) ? null : d;
  }

  function dayDiff(d) {
    var now = new Date();
    var a = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    var b = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    return Math.round((b - a) / 86400000);
  }

  function whenLabel(value) {
    if (!value) return '';
    var text = String(value);
    var d = parseWhen(text);
    if (!d) return text;
    var diff = dayDiff(d);
    var now = new Date();
    var day;
    if (diff === 0) day = '今天';
    else if (diff === 1) day = '明天';
    else if (diff === -1) day = '昨天';
    else if (d.getFullYear() === now.getFullYear()) day = (d.getMonth() + 1) + '月' + d.getDate() + '日';
    else day = d.getFullYear() + '年' + (d.getMonth() + 1) + '月' + d.getDate() + '日';
    var hasTime = (text.length > 10 && text.indexOf('T') !== -1) || text.indexOf(':') !== -1;
    if (hasTime) return day + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
    return day;
  }

  function toInputDT(value, defaultHour) {
    if (!value) return '';
    var text = String(value);
    if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
      return text + 'T' + pad(defaultHour === undefined ? 9 : defaultHour) + ':00';
    }
    var d = parseWhen(text);
    if (d) {
      return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) +
        'T' + pad(d.getHours()) + ':' + pad(d.getMinutes());
    }
    return text.slice(0, 16);
  }

  function nextHourInput() {
    var d = new Date(Date.now() + 3600000);
    d.setMinutes(0, 0, 0);
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) +
      'T' + pad(d.getHours()) + ':00';
  }

  function fmtSize(bytes) {
    var n = Number(bytes) || 0;
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(n < 10240 ? 1 : 0) + ' KB';
    return (n / (1024 * 1024)).toFixed(2) + ' MB';
  }

  function messageOf(err) {
    return err && err.message ? err.message : String(err || '未知错误');
  }

  function findBy(list, id) {
    if (!list) return null;
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i];
    return null;
  }

  function findJob(id) { return state.data ? findBy(state.data.jobs, id) : null; }
  function findArchivedJob(id) { return state.data ? findBy(state.data.archived_jobs, id) : null; }
  function findContact(id) { return state.data ? findBy(state.data.contacts, id) : null; }
  function findInterview(id) { return state.data ? findBy(state.data.interviews, id) : null; }
  function findTask(id) { return state.data ? findBy(state.data.tasks, id) : null; }
  function findCompany(id) { return state.data ? findBy(state.data.companies, id) : null; }

  function jobTitleOf(id) {
    var job = findJob(id) || findArchivedJob(id);
    return job ? (job.title || '未命名岗位') : '';
  }

  function jobStateBadge(jobState) {
    if (jobState === 'trashed') return '<span class="badge badge-archived">已回收</span>';
    if (jobState === 'missing') return '<span class="badge badge-missing">已不存在</span>';
    return '';
  }

  /* 岗位引用：active 才是可点进岗位详情的活跃岗位；trashed 只能只读显示为已回收；
     missing 是旧记录指向的岗位文件已不存在。后两种都不会伪装成活跃岗位。 */
  function jobRefHtml(id, label, stateHint) {
    if (!id) return '';
    var active = findJob(id);
    var archived = findArchivedJob(id);
    var jobState = stateHint || (active ? 'active' : (archived ? 'trashed' : 'missing'));
    if (jobState === 'active' && active) {
      return '<a class="job-link" href="/job/' + encodeURIComponent(id) + '">' + esc(label || jobTitleOf(id) || '未命名岗位') + '</a>';
    }
    if (jobState === 'trashed') {
      var title = label || (archived && archived.title) || '已回收岗位';
      return '<span class="job-ref job-ref-archived" data-job-state="trashed">' + esc(title) +
        ' <span class="badge badge-archived">已回收</span></span>';
    }
    return '<span class="job-ref job-ref-missing" data-job-state="missing">' +
      (label ? esc(label) + ' ' : '') + '原关联岗位已不存在' +
      '<span class="job-ref-id">（' + esc(id) + '）</span></span>';
  }

  function jobLinkHtml(id, label) { return jobRefHtml(id, label); }

  function jobOptionsHtml(selectedId, emptyLabel) {
    var html = '<option value="">' + esc(emptyLabel || '不关联岗位') + '</option>';
    var jobs = (state.data && state.data.jobs) || [];
    jobs.forEach(function (job) {
      var label = (job.title || '未命名岗位') + (job.company ? ' · ' + job.company : '');
      html += '<option value="' + esc(job.id) + '"' + (job.id === selectedId ? ' selected' : '') + '>' + esc(label) + '</option>';
    });
    if (selectedId && !findJob(selectedId)) {
      var archived = findArchivedJob(selectedId);
      if (archived) {
        var archivedLabel = (archived.title || '未命名岗位') + (archived.company ? ' · ' + archived.company : '');
        html += '<option value="' + esc(selectedId) + '" selected data-archived="1">（已回收）' + esc(archivedLabel) + '</option>';
      } else {
        html += '<option value="' + esc(selectedId) + '" selected data-missing="1">（原关联岗位已不存在）' + esc(selectedId) + '</option>';
      }
    }
    return html;
  }

  function priorityBadge(p) {
    if (!p) return '';
    var cls = p === '高' ? 'badge-high' : p === '中' ? 'badge-medium' : p === '低' ? 'badge-low' : '';
    return '<span class="badge ' + cls + '">' + esc(p) + '</span>';
  }

  function interviewStatusBadge(status) {
    var cls = 'badge';
    if (status === '待面') cls += ' badge-round';
    else if (status === '通过') cls += ' badge-watch';
    else if (status === '未通过') cls += ' badge-blacklist';
    else if (status === '已面') cls += ' badge-kind';
    return '<span class="' + cls + '">' + esc(status || '') + '</span>';
  }

  function panelHead(title, desc, actions) {
    return '<div class="panel-head"><div><h2>' + esc(title) + '</h2>' +
      (desc ? '<p class="panel-desc">' + esc(desc) + '</p>' : '') + '</div>' +
      (actions ? '<div class="head-actions">' + actions + '</div>' : '') + '</div>';
  }

  function placeholderHtml(title, text, actions) {
    return '<div class="placeholder"><span class="empty-title">' + esc(title) + '</span>' + esc(text) +
      (actions ? '<div class="empty-actions">' + actions + '</div>' : '') + '</div>';
  }

  function websiteHtml(value) {
    var v = String(value || '').trim();
    if (!v) return '';
    if (/^https?:\/\//i.test(v)) {
      return '<a href="' + esc(v) + '" target="_blank" rel="noopener noreferrer">' + esc(v) + '</a>';
    }
    return esc(v);
  }

  function setText(id, value) {
    var el = document.getElementById(id);
    if (el) el.textContent = String(value);
  }

  function focusAfter(selector) {
    window.setTimeout(function () {
      var el = document.querySelector(selector);
      if (!el) return;
      try { el.focus({ preventScroll: true }); } catch (err) { el.focus(); }
      try { el.scrollIntoView({ behavior: 'smooth', block: 'center' }); } catch (err2) { el.scrollIntoView(); }
    }, 40);
  }

  function scrollToTabs() {
    var wrap = document.querySelector('.tracker-tabs-wrap');
    if (!wrap) return;
    try { wrap.scrollIntoView({ behavior: 'smooth', block: 'start' }); } catch (err) { wrap.scrollIntoView(); }
  }

  /* ------------------------------------------------------------------ */
  /* 提示条 / toast / 请求                                                */
  /* ------------------------------------------------------------------ */

  function syncErrorBar() {
    var bar = document.getElementById('error-bar');
    var text = document.getElementById('error-text');
    if (!bar || !text) return;
    if (state.error) {
      text.textContent = state.error;
      bar.hidden = false;
    } else {
      text.textContent = '';
      bar.hidden = true;
    }
  }

  function setError(message) {
    state.error = String(message || '出错了');
    syncErrorBar();
  }

  function clearError() {
    if (!state.error) return;
    state.error = '';
    syncErrorBar();
  }

  function syncWarningBar() {
    var bar = document.getElementById('warning-bar');
    if (!bar) return;
    var warnings = (state.data && state.data.warnings) || [];
    if (!warnings.length) {
      bar.hidden = true;
      bar.textContent = '';
      return;
    }
    bar.hidden = false;
    bar.textContent = '有部分数据未能读取：' + warnings.join('；');
  }

  var toastTimer = null;
  function toast(message) {
    var el = document.getElementById('toast');
    if (!el) return;
    el.textContent = String(message || '');
    el.classList.add('show');
    if (toastTimer) window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () { el.classList.remove('show'); }, 2800);
  }

  async function fetchCrm() {
    var res = await fetch('/api/crm', { cache: 'no-store' });
    var data = null;
    try { data = await res.json(); } catch (err) { data = null; }
    if (!res.ok || !data || data.ok !== true) {
      throw new Error((data && (data.error || data.message)) || ('读取 CRM 失败（HTTP ' + res.status + '）'));
    }
    state.data = data;
    state.loading = false;
    return data;
  }

  async function reloadCrm() {
    var data = await fetchCrm();
    clearError();
    render();
    return data;
  }

  async function loadAll() {
    state.loading = !state.data;
    clearError();
    if (!state.data) render();
    var cfgPromise = fetch('/api/config', { cache: 'no-store' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .catch(function () { return null; });
    try {
      var results = await Promise.all([cfgPromise, fetchCrm()]);
      state.cfg = results[0] || null;
      state.token = (state.cfg && state.cfg.capture_token) || '';
      state.loading = false;
      clearError();
      render();
      return true;
    } catch (err) {
      state.loading = false;
      setError('读取 CRM 数据失败：' + messageOf(err));
      render();
      return false;
    }
  }

  async function doReload() {
    if (state.refreshing) return;
    state.refreshing = true;
    var btn = document.getElementById('refresh-btn');
    if (btn) { btn.disabled = true; btn.textContent = '读取中…'; }
    try {
      await loadAll();
    } finally {
      state.refreshing = false;
      var again = document.getElementById('refresh-btn');
      if (again) { again.disabled = false; again.textContent = '刷新数据'; }
    }
  }

  async function apiPost(path, payload) {
    var body = Object.assign({}, payload || {});
    if (state.token) body.token = state.token;
    var res = await fetch('/api/crm/' + path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    });
    var data = null;
    try { data = await res.json(); } catch (err) { data = null; }
    if (!res.ok || !data || data.ok !== true) {
      throw new Error((data && (data.error || data.message)) || ('请求失败（HTTP ' + res.status + '）'));
    }
    if (data.state) state.data = data.state;
    clearError();
    return data;
  }

  async function withButton(btn, task, busyLabel) {
    if (btn && btn.disabled) return;
    var label = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = busyLabel || '处理中…'; }
    try {
      await task();
      if (btn && document.body.contains(btn)) { btn.disabled = false; btn.textContent = label; }
    } catch (err) {
      if (btn) { btn.disabled = false; btn.textContent = label; }
      var msg = messageOf(err);
      setError(msg);
      toast(msg);
    }
  }

  async function withForm(form, task, busyLabel) {
    if (!form || form.dataset.busy === '1') return;
    var btn = form.querySelector('button[type="submit"]');
    if (btn && btn.disabled) return;
    form.dataset.busy = '1';
    var label = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = busyLabel || '保存中…'; }
    try {
      await task();
      if (document.body.contains(form)) { form.dataset.busy = ''; }
      if (btn && document.body.contains(btn)) { btn.disabled = false; btn.textContent = label; }
    } catch (err) {
      form.dataset.busy = '';
      if (btn) { btn.disabled = false; btn.textContent = label; }
      var msg = messageOf(err);
      setError(msg);
      toast(msg);
    }
  }

  /* ------------------------------------------------------------------ */
  /* 标签页 / 渲染入口                                                    */
  /* ------------------------------------------------------------------ */

  function showTab(tab) {
    if (TABS.indexOf(tab) === -1) return;
    state.tab = tab;
    TABS.forEach(function (t) {
      var btn = document.getElementById('tab-' + t);
      if (btn) {
        btn.setAttribute('aria-selected', t === tab ? 'true' : 'false');
        btn.tabIndex = t === tab ? 0 : -1;
      }
      var panel = document.getElementById('panel-' + t);
      if (panel) panel.hidden = t !== tab;
    });
    try { window.history.replaceState(null, '', '#' + tab); } catch (err) { /* ignore */ }
  }

  function sanitizeEdits() {
    var e = state.edit;
    if (e.contact && e.contact !== 'new' && !findContact(e.contact)) e.contact = null;
    if (e.interview && e.interview !== 'new' && !findInterview(e.interview)) e.interview = null;
    if (e.task && e.task !== 'new' && !findTask(e.task)) e.task = null;
    if (e.company && e.company !== 'new' && !findCompany(e.company)) e.company = null;
    if (e.company !== 'new') state.companyDraft = null;
  }

  function render() {
    syncErrorBar();
    syncWarningBar();
    var loadingEl = document.getElementById('loading');
    if (!state.data) {
      if (loadingEl) {
        loadingEl.hidden = false;
        loadingEl.textContent = state.loading
          ? '正在读取 CRM 数据…'
          : (state.error ? '读取 CRM 数据失败。修好后点右上角「刷新数据」重试。' : '还没有 CRM 数据。');
      }
      document.getElementById('stats').innerHTML = '';
      TABS.forEach(function (t) {
        var panel = document.getElementById('panel-' + t);
        if (panel) panel.hidden = true;
      });
      return;
    }
    if (loadingEl) loadingEl.hidden = true;
    sanitizeEdits();
    renderStats();
    renderTabCounts();
    renderToday();
    renderPipeline();
    renderContacts();
    renderInterviews();
    renderTasks();
    renderCompanies();
    renderDocs();
    showTab(state.tab);
    var up = document.getElementById('updated-at');
    if (up) {
      up.textContent = state.data.generated_at
        ? '读取于 ' + whenLabel(state.data.generated_at)
        : '已读取本地数据';
    }
  }

  function renderTabCounts() {
    var d = state.data;
    var open = 0;
    (d.tasks || []).forEach(function (t) { if (!t.done) open++; });
    setText('count-today', (d.today && d.today.total) || 0);
    setText('count-pipeline', (d.jobs || []).length);
    setText('count-contacts', (d.contacts || []).length);
    setText('count-interviews', (d.interviews || []).length);
    setText('count-tasks', open);
    setText('count-companies', (d.companies || []).length);
    setText('count-docs', (d.documents || []).length + (d.artifacts || []).length);
  }

  function renderStats() {
    var el = document.getElementById('stats');
    if (!el) return;
    var s = state.data.stats || {};
    var by = s.by_status || {};
    function statCard(label, value, sub, tab, extraClass) {
      return '<button type="button" class="stat-card ' + (extraClass || '') + '" data-act="goto" data-tab="' + esc(tab) +
        '" title="查看「' + esc(label) + '」">' +
        '<span class="stat-label">' + esc(label) + '</span>' +
        '<span class="stat-value">' + esc(value) + '</span>' +
        '<span class="stat-sub">' + esc(sub) + '</span></button>';
    }
    var html = '';
    html += statCard('全部岗位', s.total_jobs || 0,
      '已投递 ' + (by['已投递'] || 0) + ' · 面试中 ' + (by['面试中'] || 0) + ' · Offer ' + (by['Offer'] || 0),
      'pipeline', '');
    html += statCard('今日待办', s.today_total || 0, '逾期 ' + (s.overdue_tasks || 0) + ' 个任务',
      'today', (s.overdue_tasks || 0) > 0 ? 'is-warn' : '');
    html += statCard('逾期任务', s.overdue_tasks || 0, '过了截止还没完成',
      'tasks', (s.overdue_tasks || 0) > 0 ? 'is-warn' : 'is-good');
    var nextSub = '还没有排期中的面试';
    if (s.next_interview) {
      nextSub = (s.next_interview.round || '面试') + ' · ' + (s.next_interview.job_title || '未命名岗位') +
        ' · ' + whenLabel(s.next_interview.scheduled_at);
    }
    html += statCard('即将面试', s.upcoming_interviews || 0, nextSub, 'interviews',
      (s.upcoming_interviews || 0) > 0 ? 'is-good' : '');
    html += statCard('无下一步', s.applied_without_next || 0, '已投递 / 已回复，但没排下一步',
      'today', (s.applied_without_next || 0) > 0 ? 'is-warn' : '');
    html += statCard('联系人', s.contacts || 0,
      '公司档案 ' + (s.companies || 0) + ' 家 · 上传资料 ' + (s.documents_uploaded || 0) + ' 份',
      'contacts', '');
    el.innerHTML = html;
  }

  /* ------------------------------------------------------------------ */
  /* 任务表单（Today 快速表单 / 任务页完整表单）                            */
  /* ------------------------------------------------------------------ */

  function taskFieldsHtml(prefix, values, withNotes) {
    values = values || {};
    var priorities = state.data.task_priorities && state.data.task_priorities.length
      ? state.data.task_priorities : ['高', '中', '低'];
    var current = values.priority || '中';
    if (priorities.indexOf(current) === -1) priorities = priorities.concat([current]);
    var options = priorities.map(function (p) {
      return '<option value="' + esc(p) + '"' + (p === current ? ' selected' : '') + '>' + esc(p) + '</option>';
    }).join('');
    var html = '';
    html += '<div class="field full"><label for="' + prefix + '-title">任务标题<span class="req">*</span></label>' +
      '<input id="' + prefix + '-title" name="title" type="text" required maxlength="200" autocomplete="off" ' +
      'placeholder="比如：给 HR 发跟进消息，确认面试时间" value="' + esc(values.title || '') + '"></div>';
    html += '<div class="field"><label for="' + prefix + '-due">截止时间 <span class="opt">可稍后定</span></label>' +
      '<input id="' + prefix + '-due" name="due_at" type="datetime-local" value="' + esc(values.due_at || '') + '"></div>';
    html += '<div class="field"><label for="' + prefix + '-priority">优先级</label>' +
      '<select id="' + prefix + '-priority" name="priority">' + options + '</select></div>';
    html += '<div class="field full"><label for="' + prefix + '-job">关联岗位 <span class="opt">可空</span></label>' +
      '<select id="' + prefix + '-job" name="job_id">' + jobOptionsHtml(values.job_id || '', '不关联岗位') + '</select></div>';
    if (withNotes) {
      html += '<div class="field full"><label for="' + prefix + '-notes">备注 <span class="opt">可空</span></label>' +
        '<textarea id="' + prefix + '-notes" name="notes" maxlength="3000" ' +
        'placeholder="下一步做什么、要问什么、什么时候提醒自己…">' + esc(values.notes || '') + '</textarea></div>';
    }
    return html;
  }

  function quickTaskFormHtml() {
    return '<section class="card today-quick" aria-labelledby="quick-task-heading">' +
      '<div class="card-head"><h2 id="quick-task-heading">快速新增任务</h2>' +
      '<span class="muted-text">写下下一步，Today 会按截止时间自动归位</span></div>' +
      '<form id="today-task-form" data-form="task" class="tform" autocomplete="off">' +
      taskFieldsHtml('today-task', { priority: '中' }, false) +
      '<div class="form-actions"><button class="btn btn-primary" type="submit">＋ 添加任务</button>' +
      '<span class="muted-text">截止时间留空 → 进入「待定」；完成后会留在「任务」页。</span></div>' +
      '</form></section>';
  }

  function taskFormHtml(task) {
    var values = task ? {
      title: task.title || '',
      due_at: toInputDT(task.due_at, 9),
      job_id: task.job_id || '',
      priority: task.priority || '中',
      notes: task.notes || ''
    } : { priority: '中' };
    return '<section class="card form-card" id="task-form-card" aria-labelledby="task-form-heading">' +
      '<div class="card-head"><h2 id="task-form-heading">' + (task ? '编辑任务' : '新增任务') + '</h2></div>' +
      '<form id="task-form" data-form="task" class="tform" autocomplete="off">' +
      taskFieldsHtml('task-form', values, true) +
      '<div class="form-actions"><button class="btn btn-primary" type="submit">' + (task ? '保存任务' : '添加任务') + '</button>' +
      '<button class="btn" type="button" data-act="cancel-task">取消</button></div>' +
      '</form></section>';
  }

  /* ------------------------------------------------------------------ */
  /* Today                                                              */
  /* ------------------------------------------------------------------ */

  function reminderHtml(stats) {
    if (!stats || !stats.applied_without_next) return '';
    var list = stats.applied_without_next_jobs || [];
    var html = '<div class="notice reminder" role="note"><strong>有 ' + esc(stats.applied_without_next) +
      ' 个已投递 / 已回复岗位还没安排下一步。</strong><ul>';
    list.slice(0, 5).forEach(function (job) {
      html += '<li>' + jobLinkHtml(job.id, job.title || '未命名岗位') +
        (job.company ? ' <span class="muted-text">' + esc(job.company) + '</span>' : '') +
        ' <button class="btn" type="button" data-act="followup-job" data-id="' + esc(job.id) + '">建跟进任务</button></li>';
    });
    if (list.length > 5) {
      html += '<li class="muted-text">还有 ' + esc(list.length - 5) + ' 个没有下一步，去 Pipeline 看板慢慢补。</li>';
    }
    html += '</ul></div>';
    return html;
  }

  function todayTaskHtml(item) {
    var title = item.title || '未命名任务';
    var late = item.bucket === 'overdue';
    var due = item.due_at ? whenLabel(item.due_at) : '未定时间';
    var meta = '<span' + (late ? ' class="is-late"' : '') + '>' + esc(due) + (late ? ' · 已逾期' : '') + '</span>';
    meta += priorityBadge(item.priority);
    if (item.job_id) meta += jobRefHtml(item.job_id, item.job_title || '', item.job_state);
    return '<div class="todo-row">' +
      '<input class="todo-check" type="checkbox" data-act="toggle-task" data-id="' + esc(item.id) +
      '" aria-label="完成任务：' + esc(title) + '">' +
      '<div class="todo-main"><div class="todo-title">' + esc(title) + '</div>' +
      '<div class="todo-meta">' + meta + '</div>' +
      (item.notes ? '<p class="todo-notes">' + esc(item.notes) + '</p>' : '') + '</div>' +
      '<div class="todo-actions"><button class="btn" type="button" data-act="edit-task" data-id="' +
      esc(item.id) + '">编辑</button></div></div>';
  }

  function todayInterviewHtml(item) {
    var round = item.round || '面试';
    var late = item.bucket === 'overdue';
    var meta = '';
    if (item.due_at) {
      meta += '<span' + (late ? ' class="is-late"' : '') + '>' + esc(whenLabel(item.due_at)) +
        (late ? ' · 已过时间' : '') + '</span>';
    } else {
      meta += '<span>时间待定</span>';
    }
    if (item.mode) meta += '<span>模式：' + esc(item.mode) + '</span>';
    if (item.interviewer) meta += '<span>面试官：' + esc(item.interviewer) + '</span>';
    if (item.job_id) meta += jobRefHtml(item.job_id, item.job_title || '', item.job_state);
    return '<div class="todo-row"><div class="todo-main">' +
      '<div class="todo-title"><span class="badge badge-round">面试</span> ' + esc(round) + '</div>' +
      '<div class="todo-meta">' + meta + '</div>' +
      (item.notes ? '<p class="todo-notes">' + esc(item.notes) + '</p>' : '') + '</div>' +
      '<div class="todo-actions"><button class="btn" type="button" data-act="edit-interview" data-id="' +
      esc(item.id) + '">编辑面试</button></div></div>';
  }

  function todayGroupHtml(key, items, label) {
    var html = '<section class="today-group group-' + esc(key) + '" aria-label="' + esc(label) + '">' +
      '<div class="group-head"><h3>' + esc(label) + '</h3><span class="group-count">' + items.length + '</span>' +
      (GROUP_DESCS[key] ? '<span class="group-desc">' + esc(GROUP_DESCS[key]) + '</span>' : '') + '</div>';
    if (!items.length) {
      html += '<p class="group-empty">' + esc(GROUP_EMPTY[key] || '这里暂时空着。') + '</p>';
    } else {
      html += '<div class="todo-list">' +
        items.map(function (item) {
          return item.kind === 'interview' ? todayInterviewHtml(item) : todayTaskHtml(item);
        }).join('') + '</div>';
    }
    return html + '</section>';
  }

  function noteFormHtml() {
    return '<form id="note-form" data-form="note" class="note-form" autocomplete="off">' +
      '<div class="field"><label for="note-text">记一条手动备注</label>' +
      '<textarea id="note-text" name="text" required maxlength="3000" rows="2" ' +
      'placeholder="比如：HR 说下周会安排二面。"></textarea></div>' +
      '<div class="field"><label for="note-job">关联岗位 <span class="opt">可空</span></label>' +
      '<select id="note-job" name="job_id">' + jobOptionsHtml('', '不关联岗位') + '</select></div>' +
      '<div class="form-actions"><button class="btn" type="submit">添加到时间线</button></div></form>';
  }

  function timelineItemHtml(e) {
    var kind = e.kind || 'note';
    var label = TIMELINE_KIND_LABELS[kind] || '记录';
    var when = e.at ? whenLabel(e.at) : '时间未知';
    var jt = '';
    if (e.job_id) {
      jt = '<span class="timeline-job">' + jobRefHtml(e.job_id, e.job_title || '', e.job_state) + '</span>';
    }
    return '<li class="timeline-item">' +
      '<time class="timeline-at" datetime="' + esc(e.at || '') + '">' + esc(when) + '</time>' +
      '<div class="timeline-main"><span class="badge badge-kind">' + esc(label) + '</span> ' +
      esc(e.text || '') + jt + '</div></li>';
  }

  function timelineCardHtml() {
    var data = state.data;
    var all = data.timeline || [];
    var entries = all.slice(0, 20);
    var html = '<div class="timeline-card"><section class="card" aria-labelledby="timeline-heading">' +
      '<div class="card-head"><h2 id="timeline-heading">最近动态</h2>' +
      '<span class="note">岗位状态 / 任务 / 面试 / 联系人</span></div>' +
      noteFormHtml();
    if (!entries.length) {
      html += '<p class="group-empty">还没有时间线。岗位更新状态、新增任务或面试之后，这里会出现记录。</p>';
    } else {
      html += '<ol class="timeline">' + entries.map(timelineItemHtml).join('') + '</ol>';
      if (all.length > 20) html += '<p class="timeline-more">只显示最近 20 条。</p>';
    }
    return html + '</section></div>';
  }

  function renderToday() {
    var panel = document.getElementById('panel-today');
    var data = state.data;
    var today = data.today || { groups: {}, group_order: [], group_labels: {}, counts: {}, total: 0 };
    var groups = today.groups || {};
    var order = (today.group_order && today.group_order.length) ? today.group_order : Object.keys(DEFAULT_GROUP_LABELS);
    var labels = Object.assign({}, DEFAULT_GROUP_LABELS, today.group_labels || {});
    var total = today.total || 0;
    var html = panelHead('今日待办',
      '任务和待面面试按截止时间自动归到这里。勾选完成会记下完成时间；逾期会一直留着，直到你处理它。', '');
    html += quickTaskFormHtml();
    html += '<div class="today-layout"><div class="today-main">';
    html += reminderHtml(data.stats || {});
    if (total === 0) {
      html += placeholderHtml('今天没有排队的待办。',
        '下一步：给「已评估」的岗位建一个跟进任务；或者整理一份作品集资料，让下一次投递更从容。',
        '<button class="btn btn-primary" type="button" data-act="suggest-followup">给已评估岗位建跟进任务</button>' +
        '<button class="btn" type="button" data-act="goto" data-tab="tasks">去任务页</button>' +
        '<a class="btn" href="/">去全部岗位</a>');
    } else {
      order.forEach(function (key) {
        html += todayGroupHtml(key, groups[key] || [], labels[key] || key);
      });
    }
    html += '</div><aside class="today-side" aria-label="最近动态">' + timelineCardHtml() + '</aside></div>';
    panel.innerHTML = html;
  }

  function prefillTodayTask(job) {
    var form = document.getElementById('today-task-form');
    if (!form) { toast('先切回 Today 再试。'); return; }
    var title = form.querySelector('input[name="title"]');
    var jobSel = form.querySelector('select[name="job_id"]');
    var due = form.querySelector('input[name="due_at"]');
    var pri = form.querySelector('select[name="priority"]');
    if (title) title.value = '跟进：' + (job.title || '未命名岗位');
    if (jobSel) jobSel.value = job.id;
    if (due) due.value = nextHourInput();
    if (pri) {
      var prios = state.data.task_priorities || [];
      if (prios.length) pri.value = prios.indexOf('高') !== -1 ? '高' : prios[0];
    }
    if (title) {
      try { title.focus({ preventScroll: true }); } catch (err) { title.focus(); }
      try { title.scrollIntoView({ behavior: 'smooth', block: 'center' }); } catch (err2) { title.scrollIntoView(); }
    }
    toast('已填好跟进任务草稿，确认后点「添加任务」');
  }

  function suggestFollowup() {
    var jobs = state.data.jobs || [];
    var pick = jobs.filter(function (j) { return j.status === '已评估'; })[0];
    if (!pick) pick = jobs.filter(function (j) { return j.status === '已投递' || j.status === '已回复'; })[0];
    if (!pick) pick = jobs[0];
    if (!pick) {
      setError('岗位库里还没有岗位。先去「全部岗位」添加或评估一个岗位，再回来安排下一步。');
      toast('岗位库还是空的');
      return;
    }
    prefillTodayTask(pick);
  }

  /* ------------------------------------------------------------------ */
  /* Pipeline                                                           */
  /* ------------------------------------------------------------------ */

  async function setJobStatus(jobId, newStatus) {
    var data = state.data;
    if (!data) return;
    var job = findJob(jobId);
    if (!job) { setError('岗位不存在或已被删除。'); return; }
    if (job.status === newStatus) return;
    if (state.busyJobs[jobId]) return;
    if ((data.statuses || []).indexOf(newStatus) === -1) {
      setError('这个状态不在岗位库的状态列表里。');
      return;
    }
    var oldStatus = job.status;
    var title = job.title || '未命名岗位';
    /* 乐观更新：卡片先移到新列，PUT 失败再回滚 */
    job.status = newStatus;
    state.busyJobs[jobId] = true;
    clearError();
    render();

    var res = null;
    var body = null;
    try {
      res = await fetch('/api/jobs/' + encodeURIComponent(jobId), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: newStatus })
      });
      try { body = await res.json(); } catch (err) { body = null; }
      if (!res.ok || !body || body.ok !== true) {
        throw new Error((body && (body.error || body.message)) || ('更新状态失败（HTTP ' + res.status + '）'));
      }
    } catch (err) {
      delete state.busyJobs[jobId];
      var current = findJob(jobId);
      if (current && current.status === newStatus) current.status = oldStatus;
      setError('状态更新失败，已恢复到「' + oldStatus + '」：' + messageOf(err));
      toast('状态没有保存成功');
      render();
      return;
    }
    delete state.busyJobs[jobId];
    try {
      await reloadCrm();
      toast('已把「' + title + '」更新为「' + newStatus + '」');
    } catch (err) {
      setError('状态已经更新为「' + newStatus + '」，但刷新 CRM 列表失败：' + messageOf(err) + '。请点「刷新数据」。');
      render();
    }
  }

  function pipelineCardHtml(job, statuses) {
    var busy = !!state.busyJobs[job.id];
    var title = job.title || '未命名岗位';
    var score = (job.score === null || job.score === undefined || job.score === '') ? '未评分' : esc(job.score) + ' 分';
    var html = '<article class="pipeline-card' + (busy ? ' is-busy' : '') + '" draggable="' + (busy ? 'false' : 'true') +
      '" data-job-id="' + esc(job.id) + '"' + (busy ? ' aria-busy="true"' : '') + '>' +
      '<h4 class="pipeline-title"><a href="/job/' + encodeURIComponent(job.id) + '">' + esc(title) + '</a></h4>' +
      (job.company ? '<p class="pipeline-company">' + esc(job.company) + '</p>' : '') +
      '<div class="pipeline-meta"><span class="pipeline-score">' + score + '</span>' +
      (job.verdict ? '<span>' + esc(job.verdict) + '</span>' : '') + '</div>';
    if (job.location || job.salary) {
      html += '<div class="pipeline-meta">' + esc([job.location, job.salary].filter(Boolean).join(' · ')) + '</div>';
    }
    html += '<div class="pipeline-updated">更新 ' + esc(job.updated_at ? whenLabel(job.updated_at) : '未知') + '</div>';
    html += '<label class="pipeline-move"><span>改状态</span><select data-act="job-status" data-id="' + esc(job.id) + '"' +
      (busy ? ' disabled' : '') + ' aria-label="修改「' + esc(title) + '」的状态">';
    statuses.forEach(function (st) {
      html += '<option value="' + esc(st) + '"' + (st === job.status ? ' selected' : '') + '>' + esc(st) + '</option>';
    });
    html += '</select></label></article>';
    return html;
  }

  function renderPipeline() {
    var panel = document.getElementById('panel-pipeline');
    var data = state.data;
    var statuses = (data.statuses && data.statuses.length) ? data.statuses : DEFAULT_STATUSES;
    var jobs = data.jobs || [];
    var html = panelHead('Pipeline 看板',
      '拖动卡片到另一列，或用卡片底部的状态下拉（键盘、手机也能改）。状态仍走岗位库原来的接口，不会另存一份。', '');
    if (!jobs.length) {
      html += placeholderHtml('岗位库还是空的。',
        '先去「全部岗位」收一个岗位、做第一次评估，看板会自动出现。',
        '<a class="btn btn-primary" href="/">去全部岗位</a>');
      panel.innerHTML = html;
      return;
    }
    var buckets = {};
    statuses.forEach(function (st) { buckets[st] = []; });
    var extra = [];
    jobs.forEach(function (job) {
      if (Object.prototype.hasOwnProperty.call(buckets, job.status)) buckets[job.status].push(job);
      else extra.push(job);
    });
    html += '<div class="pipeline-board" id="pipeline-board" aria-label="按状态分列的岗位看板">';
    statuses.forEach(function (st) {
      var items = buckets[st];
      html += '<section class="pipeline-col" data-status="' + esc(st) + '" aria-label="' + esc(st) + ' 列">' +
        '<header class="pipeline-col-head"><h3>' + esc(st) + '</h3><span class="col-count">' + items.length + '</span></header>' +
        '<div class="pipeline-col-body">';
      if (!items.length) html += '<p class="pipeline-none">这个阶段还没有岗位</p>';
      else items.forEach(function (job) { html += pipelineCardHtml(job, statuses); });
      html += '</div></section>';
    });
    html += '</div>';
    if (extra.length) {
      html += '<p class="muted-text">还有 ' + extra.length + ' 个岗位的状态不在当前 8 个状态里，暂时没有放进看板：' +
        extra.map(function (j) { return jobLinkHtml(j.id, j.title || '未命名岗位'); }).join('、') + '</p>';
    }
    html += '<p class="muted-text">共 ' + jobs.length + ' 个岗位。拖到另一列即保存；如果保存失败，卡片会回到原来的列并提示原因。</p>';
    panel.innerHTML = html;
  }

  /* ------------------------------------------------------------------ */
  /* 联系人                                                              */
  /* ------------------------------------------------------------------ */

  function contactCompanyNames() {
    var names = [];
    (state.data.contacts || []).forEach(function (c) {
      var n = String(c.company || '').trim();
      if (n && names.indexOf(n) === -1) names.push(n);
    });
    names.sort();
    return names;
  }

  function contactFormHtml(contact) {
    var isEdit = !!contact;
    var c = contact || {
      name: '', title: '', company: '', channel: '', handle: '',
      linked_job_ids: [], notes: '', last_contact_at: ''
    };
    var channels = (c.channel && CONTACT_CHANNELS.indexOf(c.channel) === -1)
      ? CONTACT_CHANNELS.concat([c.channel]) : CONTACT_CHANNELS;
    var channelOptions = '<option value="">选择渠道（可空）</option>' + channels.map(function (ch) {
      return '<option value="' + esc(ch) + '"' + (ch === c.channel ? ' selected' : '') + '>' + esc(ch) + '</option>';
    }).join('');
    var linked = c.linked_job_ids || [];
    var jobChecks = (state.data.jobs || []).map(function (job) {
      var on = linked.indexOf(job.id) !== -1;
      return '<label class="check-item"><input type="checkbox" name="linked_job_ids" value="' + esc(job.id) + '"' +
        (on ? ' data-was-linked="1" checked' : '') + '><span>' + esc(job.title || '未命名岗位') +
        (job.company ? '<small>' + esc(job.company) + '</small>' : '') + '</span></label>';
    }).join('');
    if (!jobChecks) {
      jobChecks = '<p class="check-list-empty">岗位库还没有岗位，可以先不关联；建好档案再回来编辑也行。</p>';
    }
    var activeIds = {};
    (state.data.jobs || []).forEach(function (job) { activeIds[job.id] = true; });
    var staleChecks = linked.filter(function (jid) { return !activeIds[jid]; }).map(function (jid) {
      var archived = findArchivedJob(jid);
      var body;
      var badge;
      if (archived) {
        body = '<span>' + esc(archived.title || '未命名岗位') +
          (archived.company ? '<small>' + esc(archived.company) + '</small>' : '') + '</span>';
        badge = '<span class="badge badge-archived">已回收</span>';
      } else {
        body = '<span>原关联岗位已不存在<small>原岗位 ID：' + esc(jid) + '</small></span>';
        badge = '<span class="badge badge-missing">已不存在</span>';
      }
      return '<label class="check-item check-item-stale">' +
        '<input type="checkbox" name="linked_job_ids" value="' + esc(jid) + '" data-stale="1" checked>' +
        body + ' ' + badge + '</label>';
    }).join('');
    var staleBlock = staleChecks
      ? '<div class="stale-links"><p class="check-list-note">这些是这条联系人原有的关联，不会出现在新关联的候选里。' +
        '保持勾选就会原样保留；只有你取消勾选并保存，才会解除该关联。</p>' +
        '<div class="check-list check-list-stale">' + staleChecks + '</div></div>'
      : '';
    var companies = [];
    (state.data.companies || []).forEach(function (x) { if (x.name && companies.indexOf(x.name) === -1) companies.push(x.name); });
    (state.data.jobs || []).forEach(function (x) { if (x.company && companies.indexOf(x.company) === -1) companies.push(x.company); });
    var datalist = '<datalist id="contact-company-suggestions">' +
      companies.slice(0, 200).map(function (n) { return '<option value="' + esc(n) + '"></option>'; }).join('') +
      '</datalist>';
    return '<section class="card form-card" id="contact-form-card" aria-labelledby="contact-form-heading">' +
      '<div class="card-head"><h2 id="contact-form-heading">' + (isEdit ? '编辑联系人' : '新增联系人') + '</h2></div>' +
      '<form id="contact-form" data-form="contact" class="tform" autocomplete="off">' +
      '<div class="field"><label for="contact-name">姓名<span class="req">*</span></label>' +
      '<input id="contact-name" name="name" type="text" required maxlength="80" value="' + esc(c.name || '') + '"></div>' +
      '<div class="field"><label for="contact-title">职位 / 角色 <span class="opt">可空</span></label>' +
      '<input id="contact-title" name="title" type="text" maxlength="80" placeholder="HR / 用人经理 / 内推人" value="' + esc(c.title || '') + '"></div>' +
      '<div class="field"><label for="contact-company">公司 <span class="opt">可空</span></label>' +
      '<input id="contact-company" name="company" type="text" maxlength="120" list="contact-company-suggestions" value="' + esc(c.company || '') + '">' +
      datalist + '</div>' +
      '<div class="field"><label for="contact-channel">渠道 <span class="opt">可空</span></label>' +
      '<select id="contact-channel" name="channel">' + channelOptions + '</select></div>' +
      '<div class="field"><label for="contact-handle">联系方式 <span class="opt">手机 / 微信 / 邮箱</span></label>' +
      '<input id="contact-handle" name="handle" type="text" maxlength="200" autocomplete="off" spellcheck="false" ' +
      'placeholder="按你日常记录的习惯写" value="' + esc(c.handle || '') + '"></div>' +
      '<div class="field"><label for="contact-last">最近联系 <span class="opt">可空</span></label>' +
      '<input id="contact-last" name="last_contact_at" type="datetime-local" value="' + esc(toInputDT(c.last_contact_at, 9)) + '"></div>' +
      '<fieldset class="field-inline"><legend>关联岗位 <span class="opt">可多选</span></legend>' +
      '<div class="check-list">' + jobChecks + '</div>' + staleBlock + '</fieldset>' +
      '<div class="field full"><label for="contact-notes">备注 <span class="opt">可空</span></label>' +
      '<textarea id="contact-notes" name="notes" maxlength="3000" placeholder="聊了什么、下次该跟进什么…">' + esc(c.notes || '') + '</textarea></div>' +
      '<div class="form-actions"><button class="btn btn-primary" type="submit">' + (isEdit ? '保存联系人' : '添加联系人') + '</button>' +
      '<button class="btn" type="button" data-act="cancel-contact">取消</button>' +
      '<span class="muted-text">联系方式只保存在本机，不会写进日志。</span></div>' +
      '</form></section>';
  }

  function contactCardHtml(c) {
    var links = (c.linked_job_ids || []).map(function (jid) {
      return jobLinkHtml(jid);
    }).join('');
    var html = '<article class="entity-card">' +
      '<div class="entity-head"><h3 class="entity-title">' + esc(c.name || '未命名联系人') +
      (c.title || c.company ? '<span class="entity-sub">' + esc([c.title, c.company].filter(Boolean).join(' · ')) + '</span>' : '') +
      '</h3><div class="entity-actions">' +
      '<button class="btn" type="button" data-act="touch-contact" data-id="' + esc(c.id) + '" title="把最近联系时间记为现在">最近联系</button>' +
      '<button class="btn" type="button" data-act="edit-contact" data-id="' + esc(c.id) + '">编辑</button>' +
      '<button class="btn tbtn-danger" type="button" data-act="delete-contact" data-id="' + esc(c.id) + '">删除</button>' +
      '</div></div><div class="entity-facts">';
    if (c.channel) html += '<div><dt>渠道</dt><dd>' + esc(c.channel) + '</dd></div>';
    html += '<div><dt>联系方式</dt><dd>' + (c.handle ? esc(c.handle) : '<span class="muted-text">未填</span>') + '</dd></div>';
    html += '<div><dt>最近联系</dt><dd>' + (c.last_contact_at ? esc(whenLabel(c.last_contact_at)) : '还没记录') + '</dd></div>';
    html += '</div>';
    if (c.notes) html += '<p class="entity-notes">' + esc(c.notes) + '</p>';
    if (links) html += '<div class="entity-links"><span class="label">关联岗位</span>' + links + '</div>';
    return html + '</article>';
  }

  function renderContactList() {
    var list = document.getElementById('contact-list');
    if (!list) return;
    var contacts = state.data.contacts || [];
    var countEl = document.getElementById('contact-result-count');
    if (!contacts.length) {
      if (countEl) countEl.textContent = '';
      list.innerHTML = placeholderHtml('还没有联系人。',
        '从 HR、内推人到面试官，把联系方式、渠道和聊过什么都记在一处。下次跟进时不用翻聊天记录。',
        '<button class="btn btn-primary" type="button" data-act="new-contact">+ 新增第一位联系人</button>' +
        '<button class="btn" type="button" data-act="goto" data-tab="pipeline">先去看 Pipeline</button>');
      return;
    }
    var q = state.contactQuery.trim().toLowerCase();
    var filtered = contacts.filter(function (c) {
      if (state.contactCompany && String(c.company || '').trim() !== state.contactCompany) return false;
      if (!q) return true;
      var hay = [c.name, c.title, c.company, c.channel, c.handle, c.notes].join('\n').toLowerCase();
      return hay.indexOf(q) !== -1;
    });
    if (countEl) countEl.textContent = '显示 ' + filtered.length + ' / ' + contacts.length + ' 位';
    if (!filtered.length) {
      list.innerHTML = '<div class="placeholder">没有匹配的联系人。可以换个关键词，或者清掉公司筛选。</div>' +
        '<div class="empty-actions"><button class="btn" type="button" data-act="clear-contact-filter">清空搜索和筛选</button></div>';
      return;
    }
    list.innerHTML = filtered.map(contactCardHtml).join('');
  }

  function renderContacts() {
    var panel = document.getElementById('panel-contacts');
    var data = state.data;
    var html = panelHead('联系人',
      '谁在帮你推进？记下渠道、角色和最近联系时间。联系方式只显示在这台电脑的页面上，不会写进日志。',
      '<button class="btn btn-primary" type="button" data-act="new-contact">+ 新增联系人</button>');
    if (state.edit.contact !== null) {
      html += contactFormHtml(state.edit.contact === 'new' ? null : findContact(state.edit.contact));
    }
    var names = contactCompanyNames();
    if (state.contactCompany && names.indexOf(state.contactCompany) === -1) state.contactCompany = '';
    var options = '<option value="">全部公司</option>' + names.map(function (n) {
      return '<option value="' + esc(n) + '"' + (n === state.contactCompany ? ' selected' : '') + '>' + esc(n) + '</option>';
    }).join('');
    html += '<div class="filter-row">' +
      '<input id="contact-search" type="search" placeholder="搜索姓名 / 公司 / 职位 / 渠道 / 备注" aria-label="搜索联系人" ' +
      'autocomplete="off" value="' + esc(state.contactQuery) + '">' +
      '<select id="contact-company-filter" aria-label="按公司筛选联系人">' + options + '</select>' +
      '<span id="contact-result-count" class="muted-text"></span></div>' +
      '<div id="contact-list"></div>';
    panel.innerHTML = html;
    renderContactList();
  }

  /* ------------------------------------------------------------------ */
  /* 面试                                                               */
  /* ------------------------------------------------------------------ */

  function interviewFormHtml(iv) {
    var isEdit = !!iv;
    var v = iv || { job_id: '', round: '', scheduled_at: '', mode: '', interviewer: '', notes: '', status: '待面' };
    var statuses = (state.data.interview_statuses && state.data.interview_statuses.length)
      ? state.data.interview_statuses : ['待面', '已面', '通过', '未通过', '取消'];
    var status = v.status || '待面';
    if (statuses.indexOf(status) === -1) statuses = statuses.concat([status]);
    var statusOptions = statuses.map(function (st) {
      return '<option value="' + esc(st) + '"' + (st === status ? ' selected' : '') + '>' + esc(st) + '</option>';
    }).join('');
    var modes = (v.mode && INTERVIEW_MODES.indexOf(v.mode) === -1) ? INTERVIEW_MODES.concat([v.mode]) : INTERVIEW_MODES;
    var modeOptions = modes.map(function (m) {
      return '<option value="' + esc(m) + '"' + (m === (v.mode || '') ? ' selected' : '') + '>' + esc(m || '选择模式（可空）') + '</option>';
    }).join('');
    return '<section class="card form-card" id="interview-form-card" aria-labelledby="interview-form-heading">' +
      '<div class="card-head"><h2 id="interview-form-heading">' + (isEdit ? '编辑面试' : '新增面试') + '</h2></div>' +
      '<form id="interview-form" data-form="interview" class="tform" autocomplete="off">' +
      '<div class="field"><label for="interview-job">关联岗位<span class="req">*</span></label>' +
      '<select id="interview-job" name="job_id" required>' + jobOptionsHtml(v.job_id || '', '选择岗位') + '</select></div>' +
      '<div class="field"><label for="interview-round">轮次 <span class="opt">可空</span></label>' +
      '<input id="interview-round" name="round" type="text" maxlength="60" placeholder="一面 / 业务面 / HR 面 / 终面" value="' + esc(v.round || '') + '"></div>' +
      '<div class="field"><label for="interview-when">面试时间 <span class="opt">可稍后再定</span></label>' +
      '<input id="interview-when" name="scheduled_at" type="datetime-local" value="' + esc(toInputDT(v.scheduled_at, 10)) + '"></div>' +
      '<div class="field"><label for="interview-mode">形式</label>' +
      '<select id="interview-mode" name="mode">' + modeOptions + '</select></div>' +
      '<div class="field"><label for="interview-interviewer">面试官 <span class="opt">可空</span></label>' +
      '<input id="interview-interviewer" name="interviewer" type="text" maxlength="120" placeholder="姓名 / 角色" value="' + esc(v.interviewer || '') + '"></div>' +
      '<div class="field"><label for="interview-status">结果 / 状态</label>' +
      '<select id="interview-status" name="status">' + statusOptions + '</select></div>' +
      '<div class="field full"><label for="interview-notes">备注 / 复盘 <span class="opt">可空</span></label>' +
      '<textarea id="interview-notes" name="notes" maxlength="3000" placeholder="要问的问题、面试反馈、下一步…">' + esc(v.notes || '') + '</textarea></div>' +
      '<div class="form-actions"><button class="btn btn-primary" type="submit">' + (isEdit ? '保存面试' : '添加面试') + '</button>' +
      '<button class="btn" type="button" data-act="cancel-interview">取消</button></div>' +
      '</form></section>';
  }

  function interviewCardHtml(iv) {
    var when = iv.scheduled_at ? whenLabel(iv.scheduled_at) : '时间待定';
    var late = iv.status === '待面' && iv.bucket === 'overdue';
    var statuses = (state.data.interview_statuses && state.data.interview_statuses.length)
      ? state.data.interview_statuses : ['待面', '已面', '通过', '未通过', '取消'];
    if (statuses.indexOf(iv.status) === -1 && iv.status) statuses = statuses.concat([iv.status]);
    var statusOptions = statuses.map(function (st) {
      return '<option value="' + esc(st) + '"' + (st === iv.status ? ' selected' : '') + '>' + esc(st) + '</option>';
    }).join('');
    var html = '<article class="entity-card">' +
      '<div class="entity-head"><div class="entity-title-wrap">' +
      '<h3 class="entity-title">' + esc(iv.round || '面试') + ' ' +
      interviewStatusBadge(iv.status || '待面') +
      (iv.mode ? ' <span class="badge">' + esc(iv.mode) + '</span>' : '') + '</h3>' +
      '<div class="entity-facts">' +
      '<div><dt>时间</dt><dd><span class="interview-when' + (late ? ' is-late' : '') + (iv.scheduled_at ? '' : ' is-unscheduled') + '">' +
      esc(when) + (late ? ' · 已过时间' : '') + '</span></dd></div>' +
      '<div><dt>岗位</dt><dd>' + (iv.job_id ? jobRefHtml(iv.job_id, iv.job_title || '', iv.job_state) : '<span class="muted-text">未关联岗位</span>') + '</dd></div>' +
      '<div><dt>面试官</dt><dd>' + (iv.interviewer ? esc(iv.interviewer) : '<span class="muted-text">未填</span>') + '</dd></div>' +
      '</div></div>' +
      '<div class="entity-actions">' +
      '<label class="inline-select">状态 <select data-act="interview-status" data-id="' + esc(iv.id) + '" aria-label="修改「' +
      esc((iv.round || '面试') + ' · ' + jobTitleOf(iv.job_id)) + '」的状态">' + statusOptions + '</select></label>' +
      '<button class="btn" type="button" data-act="edit-interview" data-id="' + esc(iv.id) + '">编辑</button>' +
      '<button class="btn tbtn-danger" type="button" data-act="delete-interview" data-id="' + esc(iv.id) + '">删除</button>' +
      '</div></div>';
    if (iv.notes) html += '<p class="entity-notes">' + esc(iv.notes) + '</p>';
    return html + '</article>';
  }

  function renderInterviews() {
    var panel = document.getElementById('panel-interviews');
    var data = state.data;
    var html = panelHead('面试轮次',
      '把每一轮的时间、形式、面试官和状态记下来。待面的面试如果排了时间，会自动出现在 Today。',
      '<button class="btn btn-primary" type="button" data-act="new-interview">+ 新增面试</button>');
    if (state.edit.interview !== null) {
      html += interviewFormHtml(state.edit.interview === 'new' ? null : findInterview(state.edit.interview));
    }
    var sections = data.interview_sections || {};
    var defs = [
      ['upcoming', '即将到来', '已安排时间、等待面试'],
      ['unscheduled', '待定时间', '待面但还没定时间'],
      ['recent', '最近 / 已结束', '已面、已取消，或时间已经过了']
    ];
    var total = 0;
    defs.forEach(function (def) { total += (sections[def[0]] || []).length; });
    if (!total) {
      html += placeholderHtml('还没有面试记录。',
        '收到面试邀约后，记下时间、形式和面试官，Today 会自动提醒你；面试完再回来补状态和复盘。',
        '<button class="btn btn-primary" type="button" data-act="new-interview">+ 记录第一场面试</button>' +
        '<button class="btn" type="button" data-act="goto" data-tab="tasks">先准备面试任务</button>');
    } else {
      defs.forEach(function (def) {
        var items = sections[def[0]] || [];
        if (!items.length) return;
        html += '<div class="group-head"><h3>' + esc(def[1]) + '</h3><span class="group-count">' + items.length + '</span>' +
          '<span class="group-desc">' + esc(def[2]) + '</span></div>' +
          items.map(interviewCardHtml).join('');
      });
    }
    panel.innerHTML = html;
  }

  /* ------------------------------------------------------------------ */
  /* 任务 / 公司                                                          */
  /* ------------------------------------------------------------------ */

  function taskRowHtml(task) {
    var title = task.title || '未命名任务';
    var overdue = !task.done && task.bucket === 'overdue';
    var meta = '';
    if (task.due_at) {
      meta += '<span' + (overdue ? ' class="is-late"' : '') + '>' + esc(whenLabel(task.due_at)) +
        (overdue ? ' · 已逾期' : '') + '</span>';
    } else {
      meta += '<span>未定时间</span>';
    }
    meta += priorityBadge(task.priority);
    if (task.job_id) meta += jobRefHtml(task.job_id, task.job_title || '', task.job_state);
    if (task.done && task.done_at) meta += '<span>完成于 ' + esc(whenLabel(task.done_at)) + '</span>';
    return '<div class="task-row' + (overdue ? ' is-overdue' : '') + '">' +
      '<input class="task-check" type="checkbox" data-act="toggle-task" data-id="' + esc(task.id) + '" ' +
      'aria-label="' + (task.done ? '重新打开任务：' : '完成任务：') + esc(title) + '"' + (task.done ? ' checked' : '') + '>' +
      '<div class="task-main"><div class="task-title' + (task.done ? ' is-done' : '') + '">' + esc(title) + '</div>' +
      '<div class="task-meta">' + meta + '</div>' +
      (task.notes ? '<p class="task-notes">' + esc(task.notes) + '</p>' : '') + '</div>' +
      '<div class="task-actions">' +
      '<button class="btn" type="button" data-act="edit-task" data-id="' + esc(task.id) + '">编辑</button>' +
      '<button class="btn tbtn-danger" type="button" data-act="delete-task" data-id="' + esc(task.id) + '">删除</button>' +
      '</div></div>';
  }

  function renderTasks() {
    var panel = document.getElementById('panel-tasks');
    var data = state.data;
    var tasks = data.tasks || [];
    var all = tasks.length;
    var open = 0;
    tasks.forEach(function (t) { if (!t.done) open++; });
    var html = panelHead('任务与跟进',
      '把下一步写成任务：什么时候做、对应哪个岗位、优先级多高。逾期、今天和未来 7 天的任务会在 Today 自动出现。',
      '<button class="btn btn-primary" type="button" data-act="new-task">+ 新增任务</button>');
    if (state.edit.task !== null) {
      html += taskFormHtml(state.edit.task === 'new' ? null : findTask(state.edit.task));
    }
    html += '<div class="filter-chips" role="group" aria-label="按完成状态筛选任务">';
    [['open', '未完成', open], ['done', '已完成', all - open], ['all', '全部', all]].forEach(function (f) {
      var on = state.taskFilter === f[0];
      html += '<button class="chip' + (on ? ' on' : '') + '" type="button" aria-pressed="' + (on ? 'true' : 'false') +
        '" data-act="task-filter" data-filter="' + f[0] + '">' + f[1] + ' <b>' + f[2] + '</b></button>';
    });
    html += '</div>';
    var filtered = tasks.filter(function (t) {
      if (state.taskFilter === 'open') return !t.done;
      if (state.taskFilter === 'done') return !!t.done;
      return true;
    });
    if (!all) {
      html += placeholderHtml('还没有任务。',
        '把下一步写成任务，Today 会自动接住：逾期、今天、未来 7 天、待定。比如给已评估的岗位发一条跟进消息。',
        '<button class="btn btn-primary" type="button" data-act="new-task">+ 新增任务</button>');
    } else if (!filtered.length) {
      html += '<div class="placeholder">' +
        (state.taskFilter === 'done' ? '还没有已完成的任务。完成一个任务后会出现在这里。' : '没有未完成的任务。') +
        '</div>';
    } else {
      html += '<div class="task-list">' + filtered.map(taskRowHtml).join('') + '</div>';
    }
    panel.innerHTML = html;
  }

  function companyFormHtml(company, draft) {
    var isEdit = !!company;
    var c = company || draft || {};
    var html = '<section class="card form-card" id="company-form-card" aria-labelledby="company-form-heading">' +
      '<div class="card-head"><h2 id="company-form-heading">' + (isEdit ? '编辑公司档案' : '新增公司档案') + '</h2></div>' +
      '<form id="company-form" data-form="company" class="tform" autocomplete="off">' +
      '<div class="field"><label for="company-name">公司名称<span class="req">*</span></label>' +
      '<input id="company-name" name="name" type="text" required maxlength="120" value="' + esc(c.name || '') + '"></div>' +
      '<div class="field"><label for="company-website">官网 <span class="opt">可空</span></label>' +
      '<input id="company-website" name="website" type="text" inputmode="url" maxlength="300" placeholder="https://…" value="' + esc(c.website || '') + '"></div>' +
      '<div class="field"><label for="company-industry">行业 <span class="opt">可空</span></label>' +
      '<input id="company-industry" name="industry" type="text" maxlength="80" placeholder="抖音电商 / 本地生活 / SaaS…" value="' + esc(c.industry || '') + '"></div>' +
      '<div class="field"><label for="company-size">规模 <span class="opt">可空</span></label>' +
      '<input id="company-size" name="size" type="text" maxlength="80" placeholder="比如 100-499 人" value="' + esc(c.size || '') + '"></div>' +
      '<div class="field full"><label for="company-notes">备注 <span class="opt">可空</span></label>' +
      '<textarea id="company-notes" name="notes" maxlength="3000" placeholder="产品、口碑、面试风格、想了解的问题…">' + esc(c.notes || '') + '</textarea></div>' +
      '<fieldset class="field-inline"><legend>标记</legend>' +
      '<label class="check-line" for="company-watch"><input id="company-watch" type="checkbox" name="watch"' + (c.watch ? ' checked' : '') + '> 关注（想继续了解 / 优先跟进）</label>' +
      '<label class="check-line" for="company-blacklist"><input id="company-blacklist" type="checkbox" name="blacklist"' + (c.blacklist ? ' checked' : '') + '> 屏蔽（只做记录）</label>' +
      '<p class="form-note">关注和屏蔽只记在这份档案里，不会自动改任何岗位状态；同一家不能既关注又屏蔽。</p>' +
      '</fieldset>' +
      '<div class="form-actions"><button class="btn btn-primary" type="submit">' + (isEdit ? '保存公司档案' : '添加公司档案') + '</button>' +
      '<button class="btn" type="button" data-act="cancel-company">取消</button></div>' +
      '</form></section>';
    return html;
  }

  function companyCardHtml(c) {
    var html = '<article class="entity-card"><div class="entity-head"><h3 class="entity-title">' + esc(c.name || '未命名公司') +
      '<span class="entity-badges">' +
      (c.watch ? '<span class="badge badge-watch">关注</span>' : '') +
      (c.blacklist ? '<span class="badge badge-blacklist">屏蔽</span>' : '') +
      '</span></h3><div class="entity-actions">' +
      '<button class="btn" type="button" data-act="edit-company" data-id="' + esc(c.id) + '">编辑</button>' +
      '<button class="btn tbtn-danger" type="button" data-act="delete-company" data-id="' + esc(c.id) + '">删除</button>' +
      '</div></div>';
    var facts = '';
    if (c.industry) facts += '<div><dt>行业</dt><dd>' + esc(c.industry) + '</dd></div>';
    if (c.size) facts += '<div><dt>规模</dt><dd>' + esc(c.size) + '</dd></div>';
    if (c.website) facts += '<div><dt>官网</dt><dd>' + websiteHtml(c.website) + '</dd></div>';
    if (facts) html += '<div class="entity-facts">' + facts + '</div>';
    if (c.notes) html += '<p class="entity-notes">' + esc(c.notes) + '</p>';
    var name = String(c.name || '').trim().toLowerCase();
    var linkedJobs = (state.data.jobs || []).filter(function (j) {
      return name && String(j.company || '').trim().toLowerCase() === name;
    });
    if (linkedJobs.length) {
      html += '<div class="entity-links"><span class="label">岗位库里的岗位</span>' +
        linkedJobs.map(function (j) { return jobLinkHtml(j.id); }).join('') + '</div>';
    }
    return html + '</article>';
  }

  function renderCompanies() {
    var panel = document.getElementById('panel-companies');
    var data = state.data;
    var companies = data.companies || [];
    var html = panelHead('公司档案',
      '收藏想继续了解的公司，记下行业、规模和官网。关注 / 屏蔽只在本页做记录，不会自动改岗位状态。',
      '<button class="btn btn-primary" type="button" data-act="new-company">+ 新增公司档案</button>');
    if (state.edit.company !== null) {
      var editing = state.edit.company === 'new' ? null : findCompany(state.edit.company);
      var draft = state.edit.company === 'new' ? state.companyDraft : null;
      html += companyFormHtml(editing, draft);
      if (draft) state.companyDraft = null;
    }
    if (!companies.length) {
      html += placeholderHtml('还没有公司档案。',
        '可以手动新增，也可以从下面岗位库里出现过的公司挑一个开始。屏蔽只做记录，不会自动改任何岗位状态。', '');
    } else {
      html += companies.map(companyCardHtml).join('');
    }
    var suggested = data.suggested_companies || [];
    if (suggested.length) {
      html += '<div class="suggest-box"><h3>岗位库里出现的公司</h3>' +
        '<p>还没建档的 ' + suggested.length + ' 家。点一下把公司名填进表单，行业、规模和备注由你来补。</p>' +
        '<div class="suggest-chips">' + suggested.map(function (x) {
          return '<button type="button" data-act="new-company-from" data-name="' + esc(x.name) + '">' +
            esc(x.name) + ' <span class="muted-text">· ' + esc(x.job_count) + ' 个岗位</span></button>';
        }).join('') + '</div></div>';
    }
    panel.innerHTML = html;
  }

  /* ------------------------------------------------------------------ */
  /* 资料                                                               */
  /* ------------------------------------------------------------------ */

  function docUploadFormHtml() {
    var data = state.data;
    var allowed = (data.allowed_document_exts && data.allowed_document_exts.length)
      ? data.allowed_document_exts : FALLBACK_ALLOWED_EXTS;
    var max = Number(data.max_document_bytes) || 5 * 1024 * 1024;
    var cats = data.document_categories && data.document_categories.length
      ? data.document_categories : ['简历', '作品集', '证书', '评估', '开场白', '面试', '其他'];
    var catOptions = cats.map(function (c, i) {
      return '<option value="' + esc(c) + '"' + (i === 0 ? ' selected' : '') + '>' + esc(c) + '</option>';
    }).join('');
    return '<form id="doc-upload-form" data-form="document" class="tform" autocomplete="off">' +
      '<div class="field full"><label for="doc-file">文件<span class="req">*</span></label>' +
      '<input id="doc-file" type="file" name="file" required accept="' + esc(allowed.join(',')) + '">' +
      '<span class="hint" id="doc-file-hint">单个文件 ≤ ' + esc(fmtSize(max)) + '；支持 ' + esc(allowed.join(' ')) + '。' +
      '<span id="doc-file-name" class="muted-text">未选择文件</span></span></div>' +
      '<div class="field"><label for="doc-category">类别</label>' +
      '<select id="doc-category" name="category">' + catOptions + '</select></div>' +
      '<div class="field"><label for="doc-job">关联岗位 <span class="opt">可空</span></label>' +
      '<select id="doc-job" name="job_id">' + jobOptionsHtml('', '不关联岗位') + '</select></div>' +
      '<div class="field full"><label for="doc-notes">备注 <span class="opt">可空</span></label>' +
      '<textarea id="doc-notes" name="notes" maxlength="3000" placeholder="这版简历针对什么岗位、里面有什么…"></textarea></div>' +
      '<div class="form-actions"><button class="btn btn-primary" type="submit">上传并保存</button>' +
      '<span class="muted-text">文件会保存在本机 data/crm/files/，下载仍走本机接口。</span></div>' +
      '</form>';
  }

  function docCardHtml(d) {
    var ext = String(d.ext || '').replace('.', '').toUpperCase() || 'FILE';
    var url = d.download_url || ('/api/crm/file/' + encodeURIComponent(d.id));
    var html = '<div class="doc-card"><div class="doc-icon" aria-hidden="true">' + esc(ext.slice(0, 5)) + '</div>' +
      '<div class="doc-main"><p class="doc-name"><a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' +
      esc(d.filename || '未命名资料') + '</a></p>' +
      '<div class="doc-meta"><span class="badge">' + esc(d.category || '其他') + '</span>' +
      '<span>' + esc(fmtSize(d.size)) + '</span>' +
      '<span>上传 ' + esc(whenLabel(d.uploaded_at)) + '</span>' +
      (d.job_id ? jobRefHtml(d.job_id, d.job_title || '', d.job_state) : '') + '</div>' +
      (d.notes ? '<p class="doc-notes">' + esc(d.notes) + '</p>' : '') + '</div>' +
      '<div class="doc-actions"><a class="btn" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">下载</a>' +
      '<button class="btn tbtn-danger" type="button" data-act="delete-document" data-id="' + esc(d.id) + '">删除</button>' +
      '</div></div>';
    return html;
  }

  function renderDocs() {
    var panel = document.getElementById('panel-docs');
    var data = state.data;
    var html = panelHead('文档资料',
      '把简历、作品集和证书收在这里；岗位侧的评估报告、定制简历、开场白和面试准备也会自动列出。', '');
    var allowed = (data.allowed_document_exts && data.allowed_document_exts.length)
      ? data.allowed_document_exts : FALLBACK_ALLOWED_EXTS;
    var docs = data.documents || [];
    var artifacts = data.artifacts || [];
    html += '<div class="doc-panel-split">' +
      '<section class="card" aria-labelledby="doc-upload-title">' +
      '<div class="card-head"><h2 id="doc-upload-title">上传自己的资料</h2>' +
      '<span class="note">' + esc(allowed.join(' ')) + '</span></div>' +
      '<p class="form-note">单个文件不超过 ' + esc(fmtSize(Number(data.max_document_bytes) || 5 * 1024 * 1024)) +
      '。可执行文件、网页和脚本会被后端拒绝；文件名会经过安全处理。</p>' +
      docUploadFormHtml() + '</section>' +
      '<section class="card" aria-labelledby="doc-uploaded-title">' +
      '<div class="card-head"><h2 id="doc-uploaded-title">已上传的文档</h2>' +
      '<span class="note">共 ' + docs.length + ' 份</span></div>';
    if (!docs.length) {
      html += placeholderHtml('还没有上传过自己的资料。',
        '简历 PDF、作品集截图、证书都可以传到这里；单个文件 ≤ ' + fmtSize(Number(data.max_document_bytes) || 5 * 1024 * 1024) + '。', '');
    } else {
      html += '<div class="doc-list">' + docs.map(docCardHtml).join('') + '</div>';
    }
    html += '</section></div>';
    html += '<section class="card" aria-labelledby="doc-artifacts-title">' +
      '<div class="card-head"><h2 id="doc-artifacts-title">岗位侧的现有资料</h2>' +
      '<span class="note">评估报告 / 定制简历 / 开场白 / 面试准备 · ' + artifacts.length + ' 份</span></div>';
    if (!artifacts.length) {
      html += placeholderHtml('还没有岗位侧的产物。',
        '在岗位详情页生成评估报告、定制简历、开场白或面试准备后，文件存在时就会自动出现在这里。', '');
    } else {
      html += '<ul class="artifact-list">' + artifacts.map(function (a) {
        return '<li class="artifact-row"><span class="badge badge-kind">' + esc(a.label || a.kind || '资料') + '</span>' +
          '<span class="artifact-job">' + esc(a.job_title || '未命名岗位') +
          (a.job_company ? ' · ' + esc(a.job_company) : '') + '</span>' +
          (a.job_state && a.job_state !== 'active' ? jobStateBadge(a.job_state) : '') +
          '<span class="artifact-time">' + esc(whenLabel(a.mtime) || '') + '</span>' +
          '<a href="' + esc(a.url || '#') + '" target="_blank" rel="noopener noreferrer">打开 ' +
          esc(String(a.ext || '').toUpperCase()) + '</a></li>';
      }).join('') + '</ul>';
    }
    html += '</section>';
    panel.innerHTML = html;
  }

  /* ------------------------------------------------------------------ */
  /* 提交处理                                                            */
  /* ------------------------------------------------------------------ */

  function submitContact(form) {
    withForm(form, async function () {
      var editing = state.edit.contact;
      if (!editing) throw new Error('这个联系人表单已经过期，请取消后重新打开。');
      var fd = new FormData(form);
      var linked = [];
      var removed = [];
      var boxes = form.querySelectorAll('input[name="linked_job_ids"]');
      for (var i = 0; i < boxes.length; i++) {
        if (boxes[i].checked) linked.push(boxes[i].value);
        /* 原先已勾选、现在取消的关联都要显式解除：渲染时已经是 stale 的旧关联
           用 data-stale 标记；打开表单时还是活跃岗位、保存前才被回收的，用
           data-was-linked 标记（那时它还没有 data-stale）。只提交当时没勾选的
           活跃岗位不算取消，不能放进 remove。 */
        else if (boxes[i].getAttribute('data-stale') === '1' ||
                 boxes[i].getAttribute('data-was-linked') === '1') removed.push(boxes[i].value);
      }
      var payload = {
        name: fd.get('name') || '',
        title: fd.get('title') || '',
        company: fd.get('company') || '',
        channel: fd.get('channel') || '',
        handle: fd.get('handle') || '',
        linked_job_ids: linked,
        notes: fd.get('notes') || '',
        last_contact_at: fd.get('last_contact_at') || ''
      };
      /* 取消勾选旧关联才显式解除；保持勾选或未改动时旧关联原样保留，不会自动删。 */
      if (removed.length) payload.remove_linked_job_ids = removed;
      var path = editing === 'new' ? 'contacts' : 'contacts/' + encodeURIComponent(editing);
      await apiPost(path, payload);
      if (editing === 'new') {
        state.contactQuery = '';
        state.contactCompany = '';
      }
      state.edit.contact = null;
      render();
      toast(editing === 'new' ? '联系人已新增' : '联系人已保存');
    });
  }

  function submitInterview(form) {
    withForm(form, async function () {
      var editing = state.edit.interview;
      if (!editing) throw new Error('这个面试表单已经过期，请取消后重新打开。');
      var fd = new FormData(form);
      var payload = {
        job_id: fd.get('job_id') || '',
        round: fd.get('round') || '',
        scheduled_at: fd.get('scheduled_at') || '',
        mode: fd.get('mode') || '',
        interviewer: fd.get('interviewer') || '',
        status: fd.get('status') || '待面',
        notes: fd.get('notes') || ''
      };
      var path = editing === 'new' ? 'interviews' : 'interviews/' + encodeURIComponent(editing);
      await apiPost(path, payload);
      state.edit.interview = null;
      render();
      toast(editing === 'new' ? '面试已添加' : '面试已保存');
    });
  }

  function submitTask(form) {
    withForm(form, async function () {
      /* Today 的快速表单永远新建任务，不复用「任务」页可能正开着的编辑草稿。 */
      var isQuick = form.id === 'today-task-form';
      var editing = isQuick ? 'new' : state.edit.task;
      if (!editing) throw new Error('这个任务表单已经过期，请取消后重新打开。');
      var fd = new FormData(form);
      var payload = {
        title: fd.get('title') || '',
        due_at: fd.get('due_at') || '',
        job_id: fd.get('job_id') || '',
        priority: fd.get('priority') || '中',
        notes: fd.get('notes') || ''
      };
      var path = editing === 'new' ? 'tasks' : 'tasks/' + encodeURIComponent(editing);
      await apiPost(path, payload);
      if (isQuick) {
        /* 保留 Tasks 页里可能正开着的编辑表单，只把筛选切回未完成以便看到新任务。 */
        state.taskFilter = 'open';
      } else {
        state.edit.task = null;
      }
      render();
      toast(editing === 'new' ? '任务已添加' : '任务已保存');
    });
  }

  function submitCompany(form) {
    withForm(form, async function () {
      var editing = state.edit.company;
      if (!editing) throw new Error('这个公司档案表单已经过期，请取消后重新打开。');
      var fd = new FormData(form);
      var watchEl = form.querySelector('input[name="watch"]');
      var blacklistEl = form.querySelector('input[name="blacklist"]');
      var payload = {
        name: fd.get('name') || '',
        website: fd.get('website') || '',
        industry: fd.get('industry') || '',
        size: fd.get('size') || '',
        notes: fd.get('notes') || '',
        watch: !!(watchEl && watchEl.checked),
        blacklist: !!(blacklistEl && blacklistEl.checked)
      };
      var path = editing === 'new' ? 'companies' : 'companies/' + encodeURIComponent(editing);
      await apiPost(path, payload);
      state.edit.company = null;
      state.companyDraft = null;
      render();
      toast(editing === 'new' ? '公司档案已添加' : '公司档案已保存');
    });
  }

  function submitNote(form) {
    withForm(form, async function () {
      var fd = new FormData(form);
      var text = (fd.get('text') || '').trim();
      if (!text) throw new Error('备注内容不能为空。');
      await apiPost('notes', { text: text, job_id: fd.get('job_id') || '' });
      render();
      toast('已记到时间线');
    });
  }

  function submitDocument(form) {
    var fd = new FormData(form);
    var fileInput = form.querySelector('input[type="file"]');
    var file = fileInput && fileInput.files && fileInput.files[0];
    if (!file) {
      setError('请先选择一个要上传的文件。');
      toast('还没有选择文件');
      return;
    }
    var max = Number(state.data.max_document_bytes) || 5 * 1024 * 1024;
    var allowed = (state.data.allowed_document_exts && state.data.allowed_document_exts.length)
      ? state.data.allowed_document_exts.map(function (x) { return String(x).toLowerCase(); })
      : FALLBACK_ALLOWED_EXTS;
    var fname = String(file.name || '');
    var lower = fname.toLowerCase();
    var dot = lower.lastIndexOf('.');
    var ext = dot >= 0 ? lower.slice(dot) : '';
    if (allowed.indexOf(ext) === -1) {
      setError('这个文件类型不能上传。允许：' + allowed.join(' '));
      toast('文件类型不受支持');
      return;
    }
    if (file.size > max) {
      setError('文件太大（' + fmtSize(file.size) + '），单个文件不能超过 ' + fmtSize(max) + '。');
      toast('文件太大');
      return;
    }
    if (/[\\/]/.test(fname) || fname.indexOf('\u0000') !== -1 || /(^|[\\/])\.\.([\\/]|$)/.test(fname) || fname === '.' || fname === '..') {
      setError('文件名里不能有路径或「..」。');
      toast('文件名不安全');
      return;
    }
    withForm(form, async function () {
      var dataUrl = await new Promise(function (resolve, reject) {
        var reader = new FileReader();
        reader.onload = function () { resolve(reader.result); };
        reader.onerror = function () { reject(new Error('读取本地文件失败，请重试。')); };
        reader.readAsDataURL(file);
      });
      if (typeof dataUrl !== 'string' || !/^data:[^,]*;base64,/.test(dataUrl)) {
        throw new Error('读取文件失败，没有拿到可上传的内容。');
      }
      await apiPost('documents', {
        filename: fname,
        content_base64: dataUrl,
        category: fd.get('category') || '',
        job_id: fd.get('job_id') || '',
        notes: fd.get('notes') || ''
      });
      render();
      toast('已上传「' + fname + '」');
    }, '上传中…');
  }

  function updateDocFileLabel(input) {
    var el = document.getElementById('doc-file-name');
    if (!el) return;
    var f = input.files && input.files[0];
    el.textContent = f ? (f.name + ' · ' + fmtSize(f.size)) : '未选择文件';
  }

  /* ------------------------------------------------------------------ */
  /* 单项动作                                                            */
  /* ------------------------------------------------------------------ */

  async function toggleTask(taskId, done, input) {
    var task = findTask(taskId);
    var title = task ? (task.title || '未命名任务') : '任务';
    if (input) input.disabled = true;
    try {
      await apiPost('tasks/' + encodeURIComponent(taskId) + '/toggle', { done: !!done });
      render();
      toast(done ? '已完成：「' + title + '」' : '已重新打开：「' + title + '」');
    } catch (err) {
      if (input) { input.disabled = false; input.checked = !done; }
      setError(messageOf(err));
      toast('任务状态没有保存成功');
    }
  }

  async function updateInterviewStatus(select) {
    var id = select.getAttribute('data-id') || '';
    var iv = findInterview(id);
    if (!iv) return;
    var oldStatus = iv.status;
    var newStatus = select.value;
    if (!newStatus || newStatus === oldStatus) return;
    select.disabled = true;
    try {
      await apiPost('interviews/' + encodeURIComponent(id), { status: newStatus });
      render();
      toast('面试状态已更新为「' + newStatus + '」');
    } catch (err) {
      select.disabled = false;
      select.value = oldStatus;
      setError(messageOf(err));
      toast('面试状态没有保存成功');
    }
  }

  function confirmDelete(btn, kind, id, label, noun) {
    if (!window.confirm('确定删除' + noun + '「' + String(label || '').slice(0, 80) + '」吗？删除后不能恢复。')) return;
    withButton(btn, async function () {
      await apiPost(kind + '/' + encodeURIComponent(id) + '/delete', {});
      if (kind === 'contacts' && state.edit.contact === id) state.edit.contact = null;
      if (kind === 'interviews' && state.edit.interview === id) state.edit.interview = null;
      if (kind === 'tasks' && state.edit.task === id) state.edit.task = null;
      if (kind === 'companies' && state.edit.company === id) state.edit.company = null;
      render();
      toast('已删除' + noun);
    });
  }

  /* ------------------------------------------------------------------ */
  /* 事件委托                                                            */
  /* ------------------------------------------------------------------ */

  function onClick(event) {
    var el = event.target && event.target.closest ? event.target.closest('[data-act]') : null;
    if (!el) return;
    var act = el.getAttribute('data-act') || '';
    var id = el.getAttribute('data-id') || '';
    switch (act) {
      case 'goto': {
        var tabName = el.getAttribute('data-tab');
        if (tabName && TABS.indexOf(tabName) !== -1) {
          showTab(tabName);
          if (el.classList.contains('stat-card')) scrollToTabs();
        }
        break;
      }
      case 'dismiss-error': {
        clearError();
        break;
      }
      case 'reload-all': {
        doReload();
        break;
      }

      case 'new-contact': {
        state.tab = 'contacts';
        state.edit.contact = 'new';
        render();
        focusAfter('#contact-form-card input[name="name"]');
        break;
      }
      case 'cancel-contact': {
        state.edit.contact = null;
        render();
        break;
      }
      case 'edit-contact': {
        state.tab = 'contacts';
        state.edit.contact = id;
        render();
        focusAfter('#contact-form-card input[name="name"]');
        break;
      }
      case 'delete-contact': {
        var c1 = findContact(id);
        if (c1) confirmDelete(el, 'contacts', id, c1.name, '联系人');
        break;
      }
      case 'touch-contact': {
        withButton(el, async function () {
          await apiPost('contacts/' + encodeURIComponent(id) + '/contacted', {});
          render();
          toast('已记录最近联系时间');
        });
        break;
      }
      case 'clear-contact-filter': {
        state.contactQuery = '';
        state.contactCompany = '';
        render();
        focusAfter('#contact-search');
        break;
      }

      case 'new-interview': {
        state.tab = 'interviews';
        state.edit.interview = 'new';
        render();
        focusAfter('#interview-form-card select[name="job_id"]');
        break;
      }
      case 'cancel-interview': {
        state.edit.interview = null;
        render();
        break;
      }
      case 'edit-interview': {
        state.tab = 'interviews';
        state.edit.interview = id;
        render();
        focusAfter('#interview-form-card select[name="job_id"]');
        break;
      }
      case 'delete-interview': {
        var iv1 = findInterview(id);
        if (iv1) confirmDelete(el, 'interviews', id, (iv1.round || '面试') + ' · ' + (jobTitleOf(iv1.job_id) || '未命名岗位'), '面试');
        break;
      }

      case 'new-task': {
        state.tab = 'tasks';
        state.edit.task = 'new';
        render();
        focusAfter('#task-form-card input[name="title"]');
        break;
      }
      case 'cancel-task': {
        state.edit.task = null;
        render();
        break;
      }
      case 'edit-task': {
        state.tab = 'tasks';
        state.edit.task = id;
        render();
        focusAfter('#task-form-card input[name="title"]');
        break;
      }
      case 'delete-task': {
        var t1 = findTask(id);
        if (t1) confirmDelete(el, 'tasks', id, t1.title, '任务');
        break;
      }
      case 'task-filter': {
        var filter = el.getAttribute('data-filter') || 'open';
        state.taskFilter = filter;
        render();
        var focusEl = document.querySelector('.filter-chips [data-act="task-filter"][data-filter="' + filter + '"]');
        if (focusEl) focusEl.focus();
        break;
      }
      case 'suggest-followup': {
        suggestFollowup();
        break;
      }
      case 'followup-job': {
        var job = findJob(id);
        if (!job) { setError('这个岗位已不在岗位库，请刷新后再试。'); break; }
        prefillTodayTask(job);
        break;
      }

      case 'new-company': {
        state.tab = 'companies';
        state.edit.company = 'new';
        state.companyDraft = null;
        render();
        focusAfter('#company-form-card input[name="name"]');
        break;
      }
      case 'new-company-from': {
        state.tab = 'companies';
        state.edit.company = 'new';
        state.companyDraft = { name: el.getAttribute('data-name') || '', watch: false, blacklist: false };
        render();
        focusAfter('#company-form-card input[name="website"]');
        break;
      }
      case 'cancel-company': {
        state.edit.company = null;
        state.companyDraft = null;
        render();
        break;
      }
      case 'edit-company': {
        state.tab = 'companies';
        state.edit.company = id;
        state.companyDraft = null;
        render();
        focusAfter('#company-form-card input[name="name"]');
        break;
      }
      case 'delete-company': {
        var co1 = findCompany(id);
        if (co1) confirmDelete(el, 'companies', id, co1.name, '公司档案');
        break;
      }

      case 'delete-document': {
        var d1 = findBy(state.data.documents, id);
        if (d1) confirmDelete(el, 'documents', id, d1.filename, '资料');
        break;
      }

      default:
        break;
    }
  }

  function onChange(event) {
    var t = event.target;
    if (!t || !t.getAttribute) return;
    if (t.id === 'contact-company-filter') {
      state.contactCompany = t.value;
      renderContactList();
      return;
    }
    if (t.id === 'doc-file') {
      updateDocFileLabel(t);
      return;
    }
    var act = t.getAttribute('data-act');
    if (act === 'job-status') {
      setJobStatus(t.getAttribute('data-id') || '', t.value);
      return;
    }
    if (act === 'toggle-task') {
      toggleTask(t.getAttribute('data-id') || '', !!t.checked, t);
      return;
    }
    if (act === 'interview-status') {
      updateInterviewStatus(t);
      return;
    }
  }

  function onInput(event) {
    var t = event.target;
    if (!t || !t.id) return;
    if (t.id === 'contact-search') {
      state.contactQuery = t.value || '';
      renderContactList();
    }
  }

  function onSubmit(event) {
    var form = event.target;
    if (!form || !form.getAttribute) return;
    var kind = form.getAttribute('data-form');
    if (!kind) return;
    event.preventDefault();
    if (kind === 'contact') submitContact(form);
    else if (kind === 'interview') submitInterview(form);
    else if (kind === 'task') submitTask(form);
    else if (kind === 'company') submitCompany(form);
    else if (kind === 'note') submitNote(form);
    else if (kind === 'document') submitDocument(form);
  }

  function clearDropTargets() {
    var cols = document.querySelectorAll('.pipeline-col.drop-target');
    for (var i = 0; i < cols.length; i++) cols[i].classList.remove('drop-target');
  }

  function onDragStart(event) {
    var card = event.target && event.target.closest ? event.target.closest('.pipeline-card') : null;
    if (!card) return;
    var jobId = card.getAttribute('data-job-id') || '';
    if (!jobId || state.busyJobs[jobId]) {
      event.preventDefault();
      return;
    }
    state.dragJob = jobId;
    card.classList.add('is-dragging');
    try {
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', jobId);
    } catch (err) { /* ignore */ }
  }

  function onDragOver(event) {
    if (!state.dragJob) return;
    var col = event.target && event.target.closest ? event.target.closest('.pipeline-col') : null;
    if (!col) return;
    event.preventDefault();
    try { event.dataTransfer.dropEffect = 'move'; } catch (err) { /* ignore */ }
    var cols = document.querySelectorAll('.pipeline-col.drop-target');
    for (var i = 0; i < cols.length; i++) {
      if (cols[i] !== col) cols[i].classList.remove('drop-target');
    }
    col.classList.add('drop-target');
  }

  function onDragLeave(event) {
    if (!state.dragJob) return;
    var rt = event.relatedTarget;
    var board = event.target && event.target.closest ? event.target.closest('.pipeline-board') : null;
    if (!board) return;
    if (!rt || !rt.closest || !rt.closest('.pipeline-board')) clearDropTargets();
  }

  function onDrop(event) {
    var col = event.target && event.target.closest ? event.target.closest('.pipeline-col') : null;
    if (!state.dragJob || !col) return;
    event.preventDefault();
    var jobId = state.dragJob;
    state.dragJob = null;
    var status = col.getAttribute('data-status') || '';
    clearDropTargets();
    setJobStatus(jobId, status);
  }

  function onDragEnd() {
    state.dragJob = null;
    clearDropTargets();
    var cards = document.querySelectorAll('.pipeline-card.is-dragging');
    for (var i = 0; i < cards.length; i++) cards[i].classList.remove('is-dragging');
  }

  function onKeyDown(event) {
    var t = event.target;
    if (!t || !t.getAttribute) return;
    if (t.getAttribute('role') !== 'tab') return;
    var tab = t.getAttribute('data-tab');
    var idx = TABS.indexOf(tab);
    if (idx === -1) return;
    var next = -1;
    if (event.key === 'ArrowRight') next = (idx + 1) % TABS.length;
    else if (event.key === 'ArrowLeft') next = (idx - 1 + TABS.length) % TABS.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = TABS.length - 1;
    if (next === -1) return;
    event.preventDefault();
    var nextTab = TABS[next];
    showTab(nextTab);
    var btn = document.getElementById('tab-' + nextTab);
    if (btn) btn.focus();
  }

  function onHashChange() {
    var tab = (window.location.hash || '').replace(/^#/, '');
    if (TABS.indexOf(tab) !== -1 && state.data && tab !== state.tab) showTab(tab);
  }

  function init() {
    var hash = (window.location.hash || '').replace(/^#/, '');
    if (TABS.indexOf(hash) !== -1) state.tab = hash;
    document.addEventListener('click', onClick);
    document.addEventListener('change', onChange);
    document.addEventListener('input', onInput);
    document.addEventListener('submit', onSubmit);
    document.addEventListener('dragstart', onDragStart);
    document.addEventListener('dragover', onDragOver);
    document.addEventListener('dragleave', onDragLeave);
    document.addEventListener('drop', onDrop);
    document.addEventListener('dragend', onDragEnd);
    document.addEventListener('keydown', onKeyDown);
    window.addEventListener('hashchange', onHashChange);
    loadAll();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
