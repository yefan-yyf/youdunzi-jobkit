/* 岗位库（统一到 `/`）：全部岗位、筛选、搜索、添加、状态/备注、移入回收站、CSV 导出与下一步。
 * 只读写现有本地 API；所有写操作只在用户点击保存/确认后发出一次，不自动投递、不改其它记录。
 * 该文件独立于 focus-app.js（单岗共读/证据/雷达/玄学），通过 `fd:library-changed` 通知其刷新队列。 */
(function () {
  'use strict';

  var ARCHIVED = ['已拒', '不投'];
  var PRIORITY = ['已回复', '面试中', 'Offer', '已评估', '待评估', '已投递'];
  var FALLBACK_STATUSES = ['待评估', '已评估', '已投递', '已回复', '面试中', 'Offer', '已拒', '不投'];
  var RULE_LABELS = { all: '全部', view: '可看', review: '待确认', exclude: '已排除' };
  var RULE_HINTS = {
    all: '粗筛前后全部显示',
    view: '未被排除的都在这里（含待确认）',
    review: '命中提醒，需要你确认',
    exclude: '被规则硬条件挡住'
  };
  var TRASH_COPY = {
    forbidden: { title: '未移入：操作令牌不对', note: '请刷新工作台页面后再试；岗位和关联资料都没有变化。' },
    not_found: { title: '未移入：找不到这个岗位', note: '岗位可能已经被移走。请先刷新岗位列表或到回收站核对；本次没有删除任何资料。' },
    trash_conflict: { title: '未移入：回收站里已有同 ID 岗位', note: '岗位库与回收站各有一份同 ID 数据，系统没有覆盖任何一边。请先核对两份数据，再决定怎么处理。' },
    corrupt_job: { title: '未移入：岗位文件损坏', note: '系统没有移动这个岗位，也没有改动任何关联资料。请先核对原始文件或备份。' },
    id_mismatch: { title: '未移入：岗位文件与 ID 不一致', note: '系统拒绝移动；没有删除或改动任何资料，请先核对原始数据。' },
    trash_failed: { title: '未移入：移动失败', note: '岗位文件没有被移走。可以稍后重试，或检查本机数据目录的权限。' }
  };
  var state = {
    jobs: [], statuses: FALLBACK_STATUSES.slice(), verdicts: [], cities: [], token: '',
    loaded: false, loadError: '',
    filter: '全部', q: '', rule: 'all', time: '', city: '',
    nextIndex: 0, open: true, currentId: '',
    editingId: null, editNotes: null, editLoading: false, editError: '', editBusy: false,
    addBusy: false, addTrigger: null,
    trashTarget: null, trashBusy: false, trashTrigger: null
  };
  var els = {};
  var searchTimer = null;
  var toastTimer = null;
  var clickGuardUntil = 0;

  function $(id) { return document.getElementById(id); }
  function text(value) { return String(value == null ? '' : value).trim(); }
  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function hasScore(j) { return !!j && j.score !== null && j.score !== undefined && j.score !== ''; }
  function shortDay(value) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(value || '');
    return m ? m[1] + '-' + m[2] + '-' + m[3] : '未知';
  }
  function shortTime(value) {
    var m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(value || '');
    if (!m) return shortDay(value) === '未知' ? '' : shortDay(value);
    return m[1] + '-' + m[2] + '-' + m[3] + ' ' + m[4] + ':' + m[5];
  }
  function screenOf(j) {
    return (j && j.screen) || { decision: 'pass', reasons: [], warnings: [], hits: [], overridden: false };
  }
  function isViewable(j) { return (screenOf(j).decision || 'pass') !== 'exclude'; }
  function isArchived(j) { return ARCHIVED.indexOf(j.status || '') !== -1; }
  function evalLabel(j) {
    if (hasScore(j)) return '已有评分 ' + j.score;
    if (j.has_report) return '评估报告已出，暂无评分';
    return '尚未评估';
  }
  function parseDay(value) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(value || '');
    if (!m) return null;
    return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  }
  function withinDays(value, n) {
    var d = parseDay(value);
    if (!d) return false;
    var now = new Date();
    var today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    var diff = Math.floor((today - d) / 86400000);
    return diff >= 0 && diff <= n;
  }
  function inTime(j) {
    if (!state.time) return true;
    var kind = state.time.slice(0, 4);
    var n = Number(state.time.slice(4));
    return withinDays(kind === 'post' ? j.posted_at : (j.first_seen_at || j.created_at), n);
  }
  function inCity(j) {
    if (!state.city) return true;
    return String(j.location || '').indexOf(state.city) !== -1;
  }
  function passesRule(j) {
    var d = screenOf(j).decision || 'pass';
    if (state.rule === 'view') return d !== 'exclude';
    if (state.rule === 'review') return d === 'review';
    if (state.rule === 'exclude') return d === 'exclude';
    return true;
  }
  function matches(j) {
    var q = state.q.trim().toLowerCase();
    if (!q) return true;
    var hay = [j.title, j.company, j.location, j.salary, j.verdict, j.source,
      (j.tags || []).join(' '), j.jd_preview].join(' ').toLowerCase();
    return q.split(/\s+/).every(function (part) { return hay.indexOf(part) !== -1; });
  }
  function filteredJobs() {
    return state.jobs.filter(function (j) {
      return (state.filter === '全部' || j.status === state.filter) && passesRule(j) &&
        inTime(j) && inCity(j) && matches(j);
    });
  }
  function countBy(status) {
    return state.jobs.filter(function (j) { return j.status === status; }).length;
  }
  function candidates() {
    function rank(j) {
      var idx = PRIORITY.indexOf(j.status || '待评估');
      return idx === -1 ? PRIORITY.length : idx;
    }
    return state.jobs.filter(function (j) { return isViewable(j) && !isArchived(j); }).sort(function (a, b) {
      var ra = rank(a), rb = rank(b);
      if (ra !== rb) return ra - rb;
      var ua = String(a.updated_at || a.created_at || '');
      var ub = String(b.updated_at || b.created_at || '');
      if (ua !== ub) return ua < ub ? 1 : -1;
      return String(a.id) < String(b.id) ? -1 : 1;
    });
  }
  function errorOf(data, fallback) {
    return (data && (data.error || data.message)) || fallback;
  }

  function toast(html, isError) {
    if (!els.toast) return;
    els.toast.innerHTML = html;
    els.toast.classList.toggle('is-error', !!isError);
    els.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { els.toast.hidden = true; }, 7000);
  }
  function notifyChanged(action, id) {
    try {
      document.dispatchEvent(new CustomEvent('fd:library-changed', { detail: { action: action, id: id || '' } }));
    } catch (err) { /* 老浏览器不支持 CustomEvent 构造时，单岗区只是不即时刷新。 */ }
  }

  /* ===== 读取：config（状态/令牌/城市）与全部岗位 ===== */
  function loadConfig() {
    return fetch('/api/config', { cache: 'no-store' }).then(function (res) {
      return res.json().then(function (data) { return { ok: res.ok, data: data }; });
    }).then(function (out) {
      // `/api/config` 直接返回配置对象（没有 ok 字段）；只看 HTTP 状态与对象形状。
      var cfg = (out.ok && out.data && typeof out.data === 'object' && !Array.isArray(out.data)) ? out.data : null;
      if (!cfg) return;
      if (Array.isArray(cfg.statuses) && cfg.statuses.length) {
        state.statuses = cfg.statuses.map(function (s) { return String(s); });
      }
      if (Array.isArray(cfg.verdicts)) state.verdicts = cfg.verdicts.map(function (v) { return String(v); });
      if (Array.isArray(cfg.city_include)) state.cities = cfg.city_include.map(function (c) { return String(c); });
      state.token = cfg.capture_token || cfg.token || '';
    }).catch(function () { /* 配置读不到时仍用兜底状态列表，岗位列表照常读。 */ });
  }
  function refreshJobs(options) {
    var opts = options || {};
    return fetch('/api/jobs', { cache: 'no-store' }).then(function (res) {
      return res.json().then(function (data) { return { ok: res.ok, status: res.status, data: data }; });
    }).then(function (out) {
      if (!out.ok || !out.data || !out.data.ok || !Array.isArray(out.data.jobs)) {
        throw new Error(errorOf(out.data, '岗位列表暂时没有读出来（HTTP ' + out.status + '）'));
      }
      state.jobs = out.data.jobs;
      state.loaded = true;
      state.loadError = '';
      if (state.filter !== '全部' && state.statuses.indexOf(state.filter) === -1 && !state.jobs.some(function (j) { return j.status === state.filter; })) {
        state.filter = '全部';
      }
      renderAll();
      if (!opts.silent) syncCurrent();
    }).catch(function (err) {
      state.loadError = (err && err.message) || '岗位列表暂时没有读出来，请重试。';
      renderAll();
    });
  }

  /* ===== 渲染：统计 / 下一步 / 筛选 / 摘要 / 列表 ===== */
  function renderStats() {
    if (!els.stats) return;
    if (!state.loaded) {
      if (state.loadError) els.stats.innerHTML = '<span class="fl-stat-skeleton">岗位统计暂不可用：' + esc(state.loadError) + '</span>';
      else els.stats.innerHTML = '<span class="fl-stat-skeleton">正在统计岗位库…</span>';
      return;
    }
    var rows = [
      { n: countBy('待评估'), l: '待评估', more: ' · 等你发起' },
      { n: countBy('已评估'), l: '已评估', more: ' · 等投递' },
      { n: countBy('已投递'), l: '已投递', more: ' · 等回复' },
      { n: countBy('面试中') + countBy('Offer'), l: '面试中 / Offer', more: '' }
    ];
    els.stats.innerHTML = rows.map(function (r) {
      return '<div class="fl-stat"><strong>' + r.n + '</strong><span>' + esc(r.l) + (r.more ? '<small>' + esc(r.more) + '</small>' : '') + '</span></div>';
    }).join('');
  }

  function renderNext() {
    if (!els.next) return;
    if (!state.loaded) { els.next.innerHTML = ''; return; }
    if (!state.jobs.length) {
      els.next.innerHTML = '<div class="fl-next-main"><p class="fl-next-kicker">TODAY\'S NEXT STEP</p><p class="fl-next-title">先收一条岗位，再谈下一步。</p><p class="fl-next-sub">岗位库还是空的。点上方「＋ 添加岗位」收进第一条，或去「搜岗位」找一片再回来。</p></div><div class="fl-next-actions"><button class="fl-btn fl-btn-primary" type="button" data-action="open-add">＋ 添加岗位</button><a class="fl-btn" href="/search">去搜岗位 →</a></div>';
      return;
    }
    var list = candidates();
    if (!list.length) {
      var viewable = state.jobs.filter(isViewable).length;
      var why = viewable
        ? '可看队列里还有 ' + viewable + ' 条，但都已归档（已拒 / 不投）。'
        : state.jobs.length + ' 条岗位都被粗筛排除了。切到粗筛「全部」或「已排除」，看看它们为什么被挡下。';
      els.next.innerHTML = '<div class="fl-next-main"><p class="fl-next-kicker">TODAY\'S NEXT STEP</p><p class="fl-next-title">队列里暂时没有要推进的岗位。</p><p class="fl-next-sub">' + esc(why) + '</p></div><div class="fl-next-actions"><button class="fl-btn" type="button" data-rule-jump="all">看全部岗位</button><button class="fl-btn" type="button" data-action="open-add">＋ 添加岗位</button></div>';
      return;
    }
    if (state.nextIndex >= list.length || state.nextIndex < 0) state.nextIndex = 0;
    var j = list[state.nextIndex];
    var id = encodeURIComponent(j.id);
    var when = shortTime(j.updated_at || j.created_at);
    els.next.innerHTML = '<div class="fl-next-main"><p class="fl-next-kicker">TODAY\'S NEXT STEP · ' + (state.nextIndex + 1) + ' / ' + list.length + '</p>' +
      '<p class="fl-next-title">先看「<a href="/focus/job/' + id + '">' + esc(j.title || '未命名岗位') + '</a>」这一条。</p>' +
      '<p class="fl-next-sub">' + esc((j.company || '公司未记录') + ' · 状态「' + (j.status || '待评估') + '」· ' + evalLabel(j) + (when ? ' · 更新 ' + when : '')) + '</p></div>' +
      '<div class="fl-next-actions"><a class="fl-btn fl-btn-primary" href="/focus/job/' + id + '">去单岗共读</a><a class="fl-btn" href="/job/' + id + '">完整岗位页 ↗</a><button class="fl-btn" type="button" data-action="next-candidate">换一条</button></div>';
  }

  function renderFilters() {
    if (els.statusFilters) {
      var tabs = ['全部'].concat(state.statuses);
      els.statusFilters.innerHTML = tabs.map(function (name) {
        var n = name === '全部' ? state.jobs.length : countBy(name);
        var on = state.filter === name;
        return '<button type="button" class="fl-chip' + (on ? ' is-on' : '') + '" data-filter="' + esc(name) + '" aria-pressed="' + (on ? 'true' : 'false') + '" aria-controls="fl-job-list">' + esc(name) + ' <b>' + n + '</b></button>';
      }).join('');
    }
    if (els.ruleFilters) {
      var view = 0, review = 0, exclude = 0;
      state.jobs.forEach(function (j) {
        var d = screenOf(j).decision || 'pass';
        if (d === 'exclude') exclude += 1;
        else { view += 1; if (d === 'review') review += 1; }
      });
      var counts = { all: state.jobs.length, view: view, review: review, exclude: exclude };
      els.ruleFilters.innerHTML = ['all', 'view', 'review', 'exclude'].map(function (key) {
        var on = state.rule === key;
        return '<button type="button" class="fl-chip' + (on ? ' is-on' : '') + '" data-rule="' + key + '" aria-pressed="' + (on ? 'true' : 'false') + '" aria-controls="fl-job-list" title="' + esc(RULE_HINTS[key]) + '">' + esc(RULE_LABELS[key]) + ' <b>' + counts[key] + '</b></button>';
      }).join('');
    }
    if (els.citySelect) {
      if (state.cities.indexOf(state.city) === -1) state.city = '';
      els.citySelect.innerHTML = '<option value="">全部城市</option>' + state.cities.map(function (c) {
        return '<option value="' + esc(c) + '">' + esc(c) + '</option>';
      }).join('');
      els.citySelect.value = state.city;
    }
    if (els.timeSelect) els.timeSelect.value = state.time;
  }

  function listSummaryText(shown) {
    var total = state.jobs.length;
    if (!total) return '岗位库暂无岗位';
    var excluded = state.jobs.filter(function (j) { return (screenOf(j).decision || 'pass') === 'exclude'; }).length;
    var out = '显示 ' + shown + ' / ' + total + ' 个岗位';
    if (state.rule === 'view') {
      out += excluded ? ' · 粗筛「可看」默认隐藏了 ' + excluded + ' 个已排除岗位' : ' · 粗筛「可看」当前没有已排除岗位';
    } else {
      out += ' · 当前粗筛：' + (RULE_LABELS[state.rule] || state.rule);
    }
    var extra = [];
    if (state.filter !== '全部') extra.push('状态「' + state.filter + '」');
    if (state.q.trim()) extra.push('关键词「' + state.q.trim() + '」');
    if (state.time) extra.push('时间');
    if (state.city) extra.push('城市「' + state.city + '」');
    if (extra.length) out += ' · 另按 ' + extra.join('、') + '筛选';
    return out;
  }
  function hasActiveFilters() {
    return state.filter !== '全部' || !!state.q.trim() || state.rule !== 'view' || !!state.time || !!state.city;
  }
  function emptyState(icon, title, body, actions) {
    return '<div class="fl-empty"><div class="fl-empty-glyph" aria-hidden="true">' + icon + '</div><h3>' + esc(title) + '</h3><p>' + esc(body) + '</p>' +
      (actions ? '<div class="fl-empty-actions">' + actions + '</div>' : '') + '</div>';
  }
  function editForm(j) {
    if (state.editingId !== j.id) return '';
    if (state.editLoading) return '<div class="fl-edit" role="status"><span class="fl-spinner" aria-hidden="true"></span> 正在读取这一岗的备注…</div>';
    if (state.editError) {
      return '<div class="fl-edit" role="alert"><p class="fl-form-error">读取备注失败：' + esc(state.editError) + '</p><div class="fl-edit-actions"><button class="fl-btn" type="button" data-action="edit-job" data-job-id="' + esc(j.id) + '">重试</button><button class="fl-btn" type="button" data-action="cancel-edit">取消</button></div></div>';
    }
    var statuses = state.statuses.slice();
    var current = j.status || '待评估';
    if (statuses.indexOf(current) === -1) statuses.unshift(current);
    return '<form class="fl-edit" data-edit-form data-job-id="' + esc(j.id) + '" aria-label="' + esc('修改「' + (j.title || '未命名岗位') + '」的状态与备注') + '">' +
      '<label>状态<select name="status">' + statuses.map(function (s) {
        return '<option value="' + esc(s) + '"' + (s === current ? ' selected' : '') + '>' + esc(s) + '</option>';
      }).join('') + '</select></label>' +
      '<label>备注<textarea name="notes" rows="3" placeholder="记录你自己的判断、沟通进展或待办；只保存在这一岗的备注里。">' + esc(state.editNotes == null ? '' : state.editNotes) + '</textarea></label>' +
      '<div class="fl-edit-actions"><button class="fl-btn fl-btn-primary" type="submit" data-action="save-job">保存</button><button class="fl-btn" type="button" data-action="cancel-edit">取消</button><span class="fl-edit-msg" role="status"></span></div>' +
      '</form>';
  }
  function renderCard(j, index) {
    var scr = screenOf(j);
    var excluded = scr.decision === 'exclude' && !scr.overridden;
    var score = hasScore(j)
      ? '<span class="fl-score"><b>' + esc(j.score) + '</b> 分</span>'
      : '<span class="fl-score is-empty">— 待评分</span>';
    var metaBits = [j.company, j.location, j.salary, j.source].filter(Boolean).map(esc);
    var when = shortTime(j.updated_at || j.created_at);
    if (when) metaBits.push('更新 ' + when);
    var tags = [];
    if (scr.overridden) tags.push('<span class="fl-tag is-ok">已手动放行</span>');
    else if (scr.decision === 'exclude') tags.push('<span class="fl-tag is-warn">已排除</span>');
    else if (scr.decision === 'review') tags.push('<span class="fl-tag is-warn">待确认</span>');
    if (j.verdict) tags.push('<span class="fl-tag">' + esc(j.verdict) + '</span>');
    (j.tags || []).slice(0, 5).forEach(function (t) { tags.push('<span class="fl-tag">' + esc(t) + '</span>'); });
    if (j.has_report) tags.push('<span class="fl-tag is-ok">评估已出</span>');
    if (j.has_resume) tags.push('<span class="fl-tag">定制简历</span>');
    if (j.has_greeting) tags.push('<span class="fl-tag">开场白</span>');
    if ((j.dups || []).length) tags.push('<span class="fl-tag is-warn" title="' + esc(j.dups.join(' ')) + '">疑似重复 ×' + j.dups.length + '</span>');
    var jq = j.jd_quality || {};
    if (jq.level === 'not_job') tags.push('<span class="fl-tag is-warn" title="' + esc(jq.label || '') + '">不是岗位页</span>');
    else if (!j.jd_len) tags.push('<span class="fl-tag is-warn">缺 JD</span>');
    else if (jq.level && jq.level !== 'ok') tags.push('<span class="fl-tag is-warn" title="' + esc(jq.label || '') + '">JD 可能只有标题</span>');
    var screenNote = '';
    if (scr.overridden) screenNote = '已手动放行';
    else if (scr.decision === 'exclude') screenNote = '排除：' + ((scr.reasons || [])[0] || '被粗筛规则排除');
    else if (scr.decision === 'review') {
      screenNote = jq.level === 'not_job'
        ? '待确认：链接不像岗位页，点进去确认后再决定'
        : '待确认：' + ((scr.warnings || [])[0] || '');
    }
    var previewText = j.jd_preview || (jq.level === 'not_job' ? '（链接不像岗位页，点进去确认）' : '（没有 JD 正文，点进去补一下）');
    var idAttr = esc(String(j.id == null ? '' : j.id));
    var idUrl = encodeURIComponent(j.id);
    var titleText = String(j.title || '未命名岗位');
    var isCurrent = state.currentId === String(j.id);
    return '<article class="fl-card' + (excluded ? ' is-excluded' : '') + (isCurrent ? ' is-current' : '') + '" data-job-id="' + idAttr + '">' +
      '<div class="fl-card-top"><div class="fl-card-heading"><span class="fl-rank" aria-hidden="true">' + (index < 9 ? '0' : '') + (index + 1) + '</span>' +
        '<a class="fl-card-title" href="/focus/job/' + idUrl + '">' + esc(titleText) + '</a>' +
        '<span class="fl-pill" data-status="' + esc(j.status || '') + '">' + esc(j.status || '待评估') + '</span>' + score + '</div></div>' +
      (metaBits.length ? '<p class="fl-meta">' + metaBits.join('<span aria-hidden="true"> · </span>') + '</p>' : '') +
      (screenNote ? '<p class="fl-note' + (excluded ? ' is-bad' : '') + '">' + esc(screenNote) + '</p>' : '') +
      '<p class="fl-preview">' + esc(previewText) + '</p>' +
      '<p class="fl-dates">发布 ' + esc(j.posted_at || '未知') + ' · 首次采集 ' + esc(shortDay(j.first_seen_at)) + '</p>' +
      (tags.length ? '<div class="fl-tags">' + tags.join('') + '</div>' : '') +
      '<div class="fl-card-actions">' +
        '<a class="fl-mini" href="/job/' + idUrl + '" aria-label="' + esc('打开完整岗位页：' + titleText) + '">完整岗位页 ↗</a>' +
        '<button class="fl-mini" type="button" data-action="edit-job" data-job-id="' + idAttr + '" aria-expanded="' + (state.editingId === j.id ? 'true' : 'false') + '" aria-controls="' + esc('fl-edit-' + j.id) + '">' + (state.editingId === j.id ? '收起编辑' : '编辑状态 / 备注') + '</button>' +
        '<button class="fl-mini fl-mini-trash" type="button" data-action="trash-job" data-job-id="' + idAttr + '" aria-label="' + esc('移入回收站：' + titleText) + '">移入回收站</button>' +
      '</div>' +
      editForm(j) +
      '</article>';
  }
  function renderList() {
    if (!els.list) return;
    if (!state.loaded) {
      els.list.innerHTML = state.loadError
        ? '<div class="fl-empty"><div class="fl-empty-glyph" aria-hidden="true">!</div><h3>岗位库暂时没有读出来</h3><p>' + esc(state.loadError) + '</p><div class="fl-empty-actions"><button class="fl-btn fl-btn-primary" type="button" data-action="retry-jobs">重试读取</button></div></div>'
        : '<div class="fl-empty"><div class="fl-empty-glyph" aria-hidden="true">…</div><h3>正在读取岗位库…</h3><p>稍等片刻，全部岗位会显示在这里。</p></div>';
      if (els.summary) els.summary.textContent = state.loadError ? '岗位库读取失败' : '正在读取岗位库…';
      if (els.clear) els.clear.hidden = true;
      return;
    }
    var list = filteredJobs();
    if (els.summary) els.summary.textContent = listSummaryText(list.length);
    if (els.clear) els.clear.hidden = !hasActiveFilters();
    if (!state.jobs.length) {
      els.list.innerHTML = emptyState('◎', '岗位库还是空的', '从一条 JD 开始：点「＋ 添加岗位」贴链接或正文；也可以先到「搜岗位」/search 找一片再导入。', '<button class="fl-btn fl-btn-primary" type="button" data-action="open-add">＋ 添加第一个岗位</button><a class="fl-btn" href="/search">去搜岗位 →</a>');
      return;
    }
    if (!list.length) {
      var excluded = state.jobs.filter(function (j) { return (screenOf(j).decision || 'pass') === 'exclude'; }).length;
      var copy = state.rule === 'view' && excluded > 0
        ? '没有符合当前筛选的岗位。粗筛「可看」默认会隐藏已排除的岗位；要看到它们，可切到上方粗筛栏的「全部」或「已排除」，或换个状态、时间、城市。'
        : '没有符合当前筛选的岗位。可以换个状态、时间或城市条件，或者清空筛选重新看看。';
      els.list.innerHTML = emptyState('∅', '这一格是空的', copy, '<button class="fl-btn fl-btn-primary" type="button" data-action="clear-filter">清空筛选</button>');
      return;
    }
    els.list.innerHTML = list.map(renderCard).join('');
  }
  function renderAll() {
    renderStats();
    renderNext();
    renderFilters();
    renderList();
  }
  function syncCurrent() {
    // 单岗区选中事件比标题重绘更早发出，因此优先用事件里的当前岗位 id，标题属性仅作兜底。
    var active = document.querySelector('#fd-job-title[data-job-id]');
    var id = state.currentId || (active ? active.getAttribute('data-job-id') : '');
    state.currentId = id;
    var cards = document.querySelectorAll('#fl-job-list .fl-card[data-job-id]');
    for (var i = 0; i < cards.length; i += 1) {
      cards[i].classList.toggle('is-current', !!id && cards[i].getAttribute('data-job-id') === id);
    }
  }

  /* ===== 添加岗位 ===== */
  function openAdd(trigger) {
    if (!els.addDialog || state.addBusy) return;
    state.addTrigger = trigger || document.activeElement || els.openAdd;
    if (els.addError) { els.addError.hidden = true; els.addError.textContent = ''; }
    if (typeof els.addDialog.showModal === 'function') {
      if (!els.addDialog.open) els.addDialog.showModal();
    } else {
      els.addDialog.setAttribute('open', '');
    }
    setTimeout(function () { if (els.addForm && els.addForm.elements.url) els.addForm.elements.url.focus(); }, 40);
  }
  function closeAdd() {
    if (state.addBusy || !els.addDialog) return;
    if (typeof els.addDialog.close === 'function') els.addDialog.close(); else els.addDialog.removeAttribute('open');
  }
  function setAddBusy(busy) {
    state.addBusy = busy;
    if (!els.addForm) return;
    var submit = els.addForm.querySelector('button[type="submit"]');
    if (submit) {
      submit.disabled = busy;
      submit.textContent = busy ? '正在收进…' : '收进岗位库';
      if (busy) submit.setAttribute('aria-busy', 'true'); else submit.removeAttribute('aria-busy');
    }
    var cancel = $('fl-add-cancel');
    if (cancel) cancel.disabled = busy;
    var close = $('fl-add-close');
    if (close) close.disabled = busy;
  }
  function submitAdd(event) {
    if (event) event.preventDefault();
    if (state.addBusy || !els.addForm) return;
    var f = els.addForm;
    var payload = {
      url: text(f.elements.url.value), title: text(f.elements.title.value), company: text(f.elements.company.value),
      location: text(f.elements.location.value), salary: text(f.elements.salary.value),
      posted_at: f.elements.posted_at ? f.elements.posted_at.value : '',
      source: text(f.elements.source.value), text: text(f.elements.text.value)
    };
    if (els.addError) { els.addError.hidden = true; els.addError.textContent = ''; }
    if (!payload.text && !payload.url) {
      if (els.addError) { els.addError.textContent = '至少贴一段 JD 正文，或者贴一个岗位链接。'; els.addError.hidden = false; }
      f.elements.text.focus();
      return;
    }
    var noText = !payload.text;
    setAddBusy(true);
    fetch('/api/capture', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': state.token },
      body: JSON.stringify(payload)
    }).then(function (res) {
      return res.json().catch(function () { return null; }).then(function (data) { return { res: res, data: data }; });
    }).then(function (out) {
      if (!out.res.ok || !out.data || !out.data.ok) {
        throw new Error((out.data && (out.data.error || out.data.message)) || ('保存失败（HTTP ' + out.res.status + '）'));
      }
      var job = out.data.job || {};
      var jobId = text(job.id);
      var label = String(job.title || payload.title || '岗位');
      f.reset();
      setAddBusy(false);
      if (typeof els.addDialog.close === 'function') els.addDialog.close();
      state.nextIndex = 0;
      var linkHtml = jobId
        ? ' <a href="/job/' + encodeURIComponent(jobId) + '">打开完整岗位页 ↗</a>'
        : '';
      toast((noText ? '已收进岗位库：' : '已保存：') + '<strong>' + esc(label) + '</strong>' + (out.data.existed ? '（已有记录已更新）' : '') + linkHtml);
      notifyChanged('add', jobId);
      refreshJobs({ silent: true });
      if (els.addTrigger && els.addTrigger.isConnected) els.addTrigger.focus();
    }).catch(function (err) {
      setAddBusy(false);
      if (els.addError) {
        els.addError.textContent = (err && err.message) || '保存失败，岗位还没有收进去；请稍后重试。';
        els.addError.hidden = false;
      }
    });
  }

  /* ===== 编辑状态与备注（先读当前备注，再由用户保存） ===== */
  function openEdit(id) {
    if (!id) return;
    if (state.editingId === id && !state.editError) { state.editingId = null; state.editNotes = null; state.editError = ''; state.editLoading = false; renderList(); return; }
    state.editingId = id;
    state.editNotes = null;
    state.editError = '';
    state.editLoading = true;
    renderList();
    var card = document.querySelector('#fl-job-list .fl-card[data-job-id="' + id.replace(/"/g, '\\"') + '"]');
    var cardEl = card;
    fetch('/api/jobs/' + encodeURIComponent(id), { cache: 'no-store' }).then(function (res) {
      return res.json().catch(function () { return null; }).then(function (data) { return { ok: res.ok, data: data }; });
    }).then(function (out) {
      if (state.editingId !== id) return;
      if (!out.ok || !out.data || !out.data.ok || !out.data.job) {
        throw new Error(errorOf(out.data, '读取岗位详情失败'));
      }
      state.editLoading = false;
      state.editNotes = out.data.job.notes == null ? '' : String(out.data.job.notes);
      renderList();
      var form = document.querySelector('#fl-job-list form[data-edit-form][data-job-id="' + id.replace(/"/g, '\\"') + '"]');
      if (form && form.elements.notes) form.elements.notes.focus({ preventScroll: true });
      if (cardEl && cardEl.scrollIntoView) cardEl.scrollIntoView({ block: 'nearest' });
    }).catch(function (err) {
      if (state.editingId !== id) return;
      state.editLoading = false;
      state.editError = (err && err.message) || '读取岗位详情失败，请重试。';
      renderList();
    });
  }
  function cancelEdit() {
    if (state.editBusy) return;
    state.editingId = null;
    state.editNotes = null;
    state.editError = '';
    state.editLoading = false;
    renderList();
  }
  function saveEdit(form, id) {
    if (state.editBusy || !form) return;
    var status = form.elements.status.value;
    var notes = form.elements.notes.value;
    var msg = form.querySelector('.fl-edit-msg');
    var submit = form.querySelector('button[type="submit"]');
    state.editBusy = true;
    if (msg) msg.textContent = '正在保存…';
    if (submit) { submit.disabled = true; submit.setAttribute('aria-busy', 'true'); }
    fetch('/api/jobs/' + encodeURIComponent(id), {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': state.token },
      body: JSON.stringify({ status: status, notes: notes })
    }).then(function (res) {
      return res.json().catch(function () { return null; }).then(function (data) { return { ok: res.ok, status: res.status, data: data }; });
    }).then(function (out) {
      if (!out.ok || !out.data || !out.data.ok) {
        throw new Error(errorOf(out.data, '保存失败（HTTP ' + out.status + '）'));
      }
      var job = out.data.job || {};
      state.editBusy = false;
      state.editingId = null;
      state.editNotes = null;
      state.editError = '';
      state.editLoading = false;
      var label = String(job.title || id);
      toast('已保存 <strong>' + esc(label) + '</strong> 的状态与备注：' + esc(status) + ' <a href="/focus/job/' + encodeURIComponent(id) + '">在单岗共读中查看</a>');
      notifyChanged('save', id);
      refreshJobs({ silent: true });
    }).catch(function (err) {
      state.editBusy = false;
      if (form.isConnected) {
        if (submit) { submit.disabled = false; submit.removeAttribute('aria-busy'); }
        if (msg) msg.textContent = '保存失败：' + ((err && err.message) || '请稍后重试');
      } else if (els.toast) {
        toast('保存失败：' + esc((err && err.message) || '请稍后重试'), true);
      }
    });
  }

  /* ===== 移入回收站（确认后只发一次请求；取消/Esc 不写） ===== */
  function setTrashError(title, message, note) {
    if (!els.trashError) return;
    els.trashError.innerHTML = '<strong>' + esc(title || '没有移入回收站') + '</strong>' + (message ? '<span>' + esc(message) + '</span>' : '') + (note ? '<small>' + esc(note) + '</small>' : '');
    els.trashError.hidden = false;
  }
  function clearTrashError() {
    if (!els.trashError) return;
    els.trashError.hidden = true;
    els.trashError.textContent = '';
  }
  function setTrashBusy(busy) {
    state.trashBusy = busy;
    if (els.trashConfirm) {
      els.trashConfirm.disabled = busy;
      els.trashConfirm.textContent = busy ? '正在移入…' : '确认移入回收站';
      if (busy) els.trashConfirm.setAttribute('aria-busy', 'true'); else els.trashConfirm.removeAttribute('aria-busy');
    }
    if (els.trashCancel) els.trashCancel.disabled = busy;
    if (els.trashClose) els.trashClose.disabled = busy;
  }
  function openTrash(job, trigger) {
    if (!job || state.trashBusy || !els.trashDialog) return;
    state.trashTarget = { id: String(job.id == null ? '' : job.id), title: String(job.title || '未命名岗位'), company: String(job.company || '未记录') };
    state.trashTrigger = trigger || null;
    if (els.trashJobTitle) els.trashJobTitle.textContent = state.trashTarget.title;
    if (els.trashJobCompany) els.trashJobCompany.textContent = state.trashTarget.company;
    if (els.trashJobId) els.trashJobId.textContent = state.trashTarget.id || '未记录';
    clearTrashError();
    setTrashBusy(false);
    if (typeof els.trashDialog.showModal === 'function') {
      if (!els.trashDialog.open) els.trashDialog.showModal();
    } else {
      els.trashDialog.setAttribute('open', '');
    }
    if (els.trashCancel) els.trashCancel.focus();
  }
  function closeTrash() {
    if (state.trashBusy || !els.trashDialog) return;
    if (typeof els.trashDialog.close === 'function') els.trashDialog.close(); else els.trashDialog.removeAttribute('open');
    clearTrashError();
    state.trashTarget = null;
  }
  function refreshAfterTrash(id, removed) {
    return fetch('/api/jobs', { cache: 'no-store' }).then(function (res) {
      return res.json().then(function (data) { return { ok: res.ok, data: data }; });
    }).then(function (out) {
      if (!out.ok || !out.data || !out.data.ok || !Array.isArray(out.data.jobs)) throw new Error('refresh failed');
      state.jobs = out.data.jobs.filter(function (j) { return String(j.id) !== String(id); });
      state.loaded = true;
      return true;
    }).catch(function () {
      if (removed) state.jobs = state.jobs.filter(function (j) { return String(j.id) !== String(id); });
      return false;
    });
  }
  function confirmTrash() {
    if (state.trashBusy || !state.trashTarget) return;
    if (Date.now() < clickGuardUntil) return;
    var target = { id: state.trashTarget.id, title: state.trashTarget.title };
    var trigger = state.trashTrigger;
    state.trashBusy = true;
    clearTrashError();
    setTrashBusy(true);
    fetch('/api/jobs/trash', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': state.token },
      body: JSON.stringify({ id: target.id })
    }).then(function (res) {
      return res.json().catch(function () { return null; }).then(function (data) { return { status: res.status, data: data }; });
    }).then(function (out) {
      var body = out.data && typeof out.data === 'object' ? out.data : null;
      if (!body) {
        setTrashBusy(false);
        setTrashError('没有读到服务器的明确确认。', '移入回收站的结果还不确定。', '请先到回收站核对，或刷新岗位列表后再决定是否重试；如果它已经在回收站里，重试不会重复移动。');
        return;
      }
      var code = body.code ? String(body.code) : '';
      var ok = out.status >= 200 && out.status < 300 && body.ok === true;
      var already = !ok && code === 'already_trashed';
      if (!ok && !already) {
        setTrashBusy(false);
        var copy = TRASH_COPY[code] || { title: '没有移入回收站', note: '岗位与关联资料保持原样。可以重试，或刷新岗位列表核对。' };
        setTrashError(copy.title, body.error ? String(body.error) : ('移入回收站失败（HTTP ' + out.status + '）'), copy.note);
        return;
      }
      state.trashTrigger = null;
      state.trashTarget = null;
      if (typeof els.trashDialog.close === 'function') els.trashDialog.close(); else els.trashDialog.removeAttribute('open');
      clearTrashError();
      clickGuardUntil = Date.now() + 450;
      refreshAfterTrash(target.id, false).then(function () {
        state.nextIndex = 0;
        setTrashBusy(false);
        renderAll();
        syncCurrent();
        notifyChanged('trash', target.id);
        var label = target.title.length > 18 ? target.title.slice(0, 18) + '…' : target.title;
        var nextTarget = document.querySelector('#fl-job-list .fl-card-title') || els.openAdd;
        if (nextTarget && nextTarget.focus) nextTarget.focus({ preventScroll: true });
        if (already) toast('「' + esc(label) + '」已经在回收站里了。<a href="/trash">去回收站查看 / 恢复 ↗</a>');
        else toast('已把「' + esc(label) + '」移入回收站。<a href="/trash">去回收站查看 / 恢复 ↗</a>');
        if (!state.jobs.length) { /* 空态按钮已由 renderAll 渲染 */ }
      });
    }).catch(function () {
      setTrashBusy(false);
      setTrashError('网络异常，没有收到服务器的确认。', '岗位可能已经移入，也可能没有。', '请先到回收站核对，或再点一次确认；如果它已经在回收站里，重试不会重复移动。');
    });
  }

  /* ===== 筛选 / 折叠 / 事件 ===== */
  function setFilter(name) {
    state.filter = name;
    state.nextIndex = 0;
    renderList();
    renderFilters();
    var host = els.statusFilters;
    if (host) {
      var btns = host.querySelectorAll('button[data-filter]');
      for (var i = 0; i < btns.length; i += 1) if (btns[i].getAttribute('data-filter') === name) { btns[i].focus(); break; }
    }
  }
  function setRule(rule) {
    state.rule = rule;
    state.nextIndex = 0;
    renderList();
    renderFilters();
    var btns = els.ruleFilters ? els.ruleFilters.querySelectorAll('button[data-rule]') : [];
    for (var i = 0; i < btns.length; i += 1) if (btns[i].getAttribute('data-rule') === rule) { btns[i].focus(); break; }
  }
  function clearFilters() {
    state.filter = '全部'; state.q = ''; state.rule = 'all'; state.time = ''; state.city = '';
    if (els.search) els.search.value = '';
    renderList();
    renderFilters();
    if (els.search) els.search.focus();
  }
  function setLibraryOpen(open, scroll) {
    state.open = !!open;
    if (els.body) els.body.hidden = !state.open;
    if (els.toggle) {
      els.toggle.setAttribute('aria-expanded', state.open ? 'true' : 'false');
      els.toggle.textContent = state.open ? '收起岗位库 ▴' : '展开岗位库 ▾';
    }
    if (state.open && scroll) {
      setTimeout(function () {
        if (els.panel && els.panel.scrollIntoView) els.panel.scrollIntoView({ block: 'start' });
        if (els.list && els.list.focus) els.list.focus({ preventScroll: true });
      }, 30);
    }
  }
  function onDocumentClick(event) {
    if (Date.now() < clickGuardUntil) {
      clickGuardUntil = 0;
      if (event.detail > 0) { event.preventDefault(); event.stopPropagation(); return; }
    }
    var jump = event.target.closest ? event.target.closest('[data-rule-jump]') : null;
    if (jump) { event.preventDefault(); setRule(jump.getAttribute('data-rule-jump')); return; }
    var btn = event.target.closest ? event.target.closest('[data-action]') : null;
    if (!btn) return;
    var action = btn.getAttribute('data-action');
    if (action === 'open-add') { event.preventDefault(); openAdd(btn); return; }
    if (action === 'clear-filter') { event.preventDefault(); clearFilters(); return; }
    if (action === 'next-candidate') {
      event.preventDefault();
      var list = candidates();
      if (list.length) state.nextIndex = (state.nextIndex + 1) % list.length;
      renderNext();
      var again = els.next ? els.next.querySelector('[data-action="next-candidate"]') : null;
      if (again && again.focus) again.focus();
      return;
    }
    if (action === 'retry-jobs') { event.preventDefault(); state.loadError = ''; state.loaded = false; renderAll(); refreshJobs(); return; }
    if (action === 'edit-job') { event.preventDefault(); openEdit(btn.getAttribute('data-job-id') || ''); return; }
    if (action === 'cancel-edit') { event.preventDefault(); cancelEdit(); return; }
    if (action === 'trash-job') {
      event.preventDefault();
      var id = btn.getAttribute('data-job-id');
      var job = state.jobs.filter(function (j) { return String(j.id) === String(id); })[0];
      if (job) openTrash(job, btn);
      return;
    }
  }
  function onListSubmit(event) {
    var form = event.target.closest ? event.target.closest('form[data-edit-form]') : null;
    if (!form) return;
    event.preventDefault();
    saveEdit(form, form.getAttribute('data-job-id') || '');
  }
  function bind() {
    els = {
      panel: $('fd-library'), body: $('fl-body'), title: $('fl-title'),
      stats: $('fl-stats'), next: $('fl-next'), statusFilters: $('fl-status-filters'), ruleFilters: $('fl-rule-filters'),
      search: $('fl-search'), timeSelect: $('fl-time-filter'), citySelect: $('fl-city-filter'), clear: $('fl-clear'),
      summary: $('fl-list-summary'), list: $('fl-job-list'),
      toggle: $('fl-toggle'), openAdd: $('fl-open-add'), exportLink: $('fl-export-link'),
      addDialog: $('fl-add-dialog'), addForm: $('fl-add-form'), addError: $('fl-add-error'),
      trashDialog: $('fl-trash-dialog'), trashError: $('fl-trash-error'), trashConfirm: $('fl-trash-confirm'), trashCancel: $('fl-trash-cancel'), trashClose: $('fl-trash-close'),
      trashJobTitle: $('fl-trash-job-title'), trashJobCompany: $('fl-trash-job-company'), trashJobId: $('fl-trash-job-id'),
      toast: $('fl-toast')
    };
    if (!els.panel || !els.list) return;

    if (els.openAdd) els.openAdd.addEventListener('click', function () { openAdd(els.openAdd); });
    if (els.toggle) els.toggle.addEventListener('click', function () { setLibraryOpen(!state.open, false); });
    if (els.search) els.search.addEventListener('input', function () {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(function () {
        state.q = els.search.value || '';
        state.nextIndex = 0;
        renderList();
      }, 140);
    });
    if (els.search) els.search.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && els.search.value) {
        event.preventDefault(); els.search.value = ''; state.q = ''; state.nextIndex = 0; renderList();
      }
    });
    if (els.timeSelect) els.timeSelect.addEventListener('change', function () { state.time = els.timeSelect.value; state.nextIndex = 0; renderList(); });
    if (els.citySelect) els.citySelect.addEventListener('change', function () { state.city = els.citySelect.value; state.nextIndex = 0; renderList(); });
    if (els.statusFilters) els.statusFilters.addEventListener('click', function (event) {
      var b = event.target.closest ? event.target.closest('button[data-filter]') : null;
      if (b) setFilter(b.getAttribute('data-filter'));
    });
    if (els.ruleFilters) els.ruleFilters.addEventListener('click', function (event) {
      var b = event.target.closest ? event.target.closest('button[data-rule]') : null;
      if (b) setRule(b.getAttribute('data-rule'));
    });
    document.addEventListener('click', onDocumentClick);

    if (els.list) els.list.addEventListener('submit', onListSubmit);
    if (els.list) els.list.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && state.editingId && event.target.closest && event.target.closest('form[data-edit-form]')) {
        event.preventDefault();
        cancelEdit();
        var b = document.querySelector('#fl-job-list .fl-card[data-job-id="' + state.editingId + '"] [data-action="edit-job"]');
        if (b && b.focus) b.focus();
      }
    });

    if (els.addForm) els.addForm.addEventListener('submit', submitAdd);
    var addCancel = $('fl-add-cancel'), addClose = $('fl-add-close');
    if (addCancel) addCancel.addEventListener('click', closeAdd);
    if (addClose) addClose.addEventListener('click', closeAdd);
    if (els.addDialog) {
      els.addDialog.addEventListener('click', function (event) { if (event.target === els.addDialog) closeAdd(); });
      els.addDialog.addEventListener('cancel', function (event) { if (state.addBusy) event.preventDefault(); });
      els.addDialog.addEventListener('close', function () {
        if (els.addError) { els.addError.hidden = true; els.addError.textContent = ''; }
        if (els.addForm && !state.addBusy) els.addForm.reset();
        if (state.addTrigger && state.addTrigger.isConnected) state.addTrigger.focus();
        state.addTrigger = null;
      });
    }
    if (els.trashConfirm) els.trashConfirm.addEventListener('click', confirmTrash);
    if (els.trashCancel) els.trashCancel.addEventListener('click', closeTrash);
    if (els.trashClose) els.trashClose.addEventListener('click', closeTrash);
    if (els.trashDialog) {
      els.trashDialog.addEventListener('click', function (event) { if (event.target === els.trashDialog) closeTrash(); });
      els.trashDialog.addEventListener('cancel', function (event) {
        if (state.trashBusy) { event.preventDefault(); return; }
        clearTrashError();
      });
      els.trashDialog.addEventListener('close', function () {
        if (state.trashBusy) return;
        var trigger = state.trashTrigger;
        state.trashTrigger = null;
        state.trashTarget = null;
        clearTrashError();
        setTrashBusy(false);
        if (trigger && trigger.isConnected) trigger.focus();
      });
    }
    var dialogLibrary = $('fd-dialog-library');
    if (dialogLibrary) dialogLibrary.addEventListener('click', function (event) {
      event.preventDefault();
      var dlg = $('fd-info-dialog');
      if (dlg && dlg.open && typeof dlg.close === 'function') dlg.close();
      setLibraryOpen(true, true);
    });
    document.addEventListener('fd:job-selected', function (event) {
      if (event && event.detail && event.detail.id) state.currentId = String(event.detail.id);
      syncCurrent();
    });
    document.addEventListener('ju:jobs-updated', function () {
      refreshJobs();
    });
    document.addEventListener('keydown', function (event) {
      if ((event.metaKey || event.ctrlKey) && !event.shiftKey && !event.altKey && (event.key === 'e' || event.key === 'E')) {
        /* 不接管浏览器/其它快捷键；保留原生行为。 */
      }
    });
  }

  function init() {
    bind();
    if (!els.list) return;
    setLibraryOpen(true, false);
    renderAll();
    loadConfig().then(function () {
      renderFilters();
      return refreshJobs();
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
