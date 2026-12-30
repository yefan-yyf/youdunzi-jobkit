/* 需求 / 证据评分页（/evidence）——vanilla JS，无依赖。
   所有用户 / AI 文本一律用 textContent 写入，不使用 innerHTML。 */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };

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

  var state = {
    token: '',
    payload: null,
    jobId: '',
    jobs: [],
    assessment: null,
    filter: 'all',
    busy: false,
    retrying: '',
    toastTimer: null
  };

  var TABS = [
    { key: 'all', label: '全部' },
    { key: 'kind:must', label: '必须' },
    { key: 'kind:nice', label: '加分' },
    { key: 'status:met', label: '已满足' },
    { key: 'status:partial', label: '部分满足' },
    { key: 'status:missing', label: '未满足' },
    { key: 'status:unknown', label: '未知' }
  ];
  var STATUS_LABEL = { met: '已满足', partial: '部分满足', missing: '未满足', unknown: '未知' };
  var KIND_LABEL = { must: '必须', nice: '加分' };

  var STATUS_PILL = {
    met: 'ev-pill-good', partial: 'ev-pill-warn', missing: 'ev-pill-bad', unknown: 'ev-pill-muted'
  };
  var GATE_LABEL = { pass: '通过', fail: '未通过', unknown: '未知' };
  var GATE_PILL = { pass: 'ev-pill-good', fail: 'ev-pill-bad', unknown: 'ev-pill-warn' };
  var VERDICT_PILL = {
    '强烈推荐': 'ev-pill-good', '推荐': 'ev-pill-good', '可尝试': 'ev-pill-warn',
    '机会小': 'ev-pill-bad', '不建议': 'ev-pill-bad', '信息不足': 'ev-pill-muted'
  };

  // ------------------------------------------------------------------ 网络
  function getJson(url) {
    return fetch(url, { headers: { 'Accept': 'application/json' }, cache: 'no-store' })
      .then(function (r) {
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
      })
      .catch(function (err) {
        if (err && err.name === 'TypeError') throw new Error('连接工作台失败：' + (err.message || '网络错误'));
        throw err;
      });
  }

  function postJson(url, body) {
    var payload = Object.assign({}, body, { token: state.token || '' });
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json',
                 'X-Jobkit-Token': state.token || '' },
      body: JSON.stringify(payload)
    }).then(function (r) {
      return r.text().then(function (t) {
        var data = null;
        try { data = t ? JSON.parse(t) : null; } catch (e) { data = null; }
        if (!r.ok) {
          var msg = (data && (data.error || data.message)) || ('请求失败（HTTP ' + r.status + '）');
          throw new Error(msg);
        }
        if (!data || typeof data !== 'object') throw new Error('服务返回的不是 JSON。');
        if (data.ok === false) throw new Error(data.error || '请求失败');
        return data;
      });
    }).catch(function (err) {
      if (err && err.name === 'TypeError') throw new Error('连接工作台失败：' + (err.message || '网络错误'));
      throw err;
    });
  }

  // ------------------------------------------------------------------ 提示
  function setError(msg) {
    var box = $('errorBox');
    if (!box) return;
    if (msg) { box.textContent = msg; box.hidden = false; } else { box.textContent = ''; box.hidden = true; }
  }
  function setNotice(msg) {
    var box = $('noticeBox');
    if (!box) return;
    if (msg) { box.textContent = msg; box.hidden = false; } else { box.textContent = ''; box.hidden = true; }
  }
  function toast(msg) {
    var el = $('toast');
    if (!el) return;
    el.textContent = msg;
    el.hidden = false;
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () { el.hidden = true; }, 2600);
  }
  function setBusy(on, single) {
    state.busy = !!on;
    var btn = $('runBtn');
    btn.disabled = !!on;
    btn.textContent = on ? (single ? '正在重评这一条…' : '正在拆解并核对证据…') : '拆分 JD + 证据评分';
    var del = $('deleteBtn');
    del.disabled = !!on;
    show($('loading'), !!on);
  }

  function fmtTime(s) {
    if (!s) return '—';
    return String(s).replace('T', ' ').replace(/\+\d\d:\d\d$/, '').slice(0, 19);
  }
  function fmtScore(v) {
    if (v === null || v === undefined || v === '') return '—';
    var n = Number(v);
    if (!isFinite(n)) return '—';
    return (Math.round(n * 10) / 10).toString();
  }
  function pct(v) {
    if (v === null || v === undefined || v === '') return '—';
    var n = Number(v);
    if (!isFinite(n)) return '—';
    return (Math.round(n * 10) / 10).toString() + '%';
  }

  // ------------------------------------------------------------------ 顶部状态
  function renderStatus() {
    var p = state.payload || {};
    var ai = p.ai || {};
    var aiBox = $('aiStatus'), aiText = $('aiStatusText'), rBox = $('resumeStatus'), rText = $('resumeStatusText');
    if (p.configured) {
      aiBox.setAttribute('data-state', 'ok');
      aiText.textContent = '已配置' + (ai.model ? ' · ' + ai.model : '');
    } else {
      aiBox.setAttribute('data-state', 'bad');
      aiText.textContent = '未配置';
    }
    var aiLink = $('aiLink');
    aiLink.textContent = p.configured ? 'AI 设置 →' : '去 /ai 配置接口 →';

    if (ai.master_resume_ready) {
      rBox.setAttribute('data-state', 'ok');
      rText.textContent = '已设置' + (ai.master_resume_name ? ' · ' + ai.master_resume_name : '');
    } else {
      rBox.setAttribute('data-state', 'warn');
      rText.textContent = '未设置（只用事实底稿）';
    }

    var job = p.job;
    var hint = $('setupHint');
    if (!job) {
      hint.textContent = '还没有岗位。';
      return;
    }
    var parts = ['共 ' + state.jobs.length + ' 个岗位', '当前 JD ' + (job.jd_chars || 0) + ' 字'];
    parts.push('评分依据（生成时快照）：JD + 事实底稿 + 在线简历' + (job.has_report ? ' + 已有评估报告' : '') +
      '；之后改资料不会自动重算');
    if (!p.configured) parts.push('未配置 AI 时仍可查看或删除旧结果，不能重新拆分');
    hint.textContent = parts.join(' · ');
  }

  // ------------------------------------------------------------------ 岗位选择
  function jobLabel(j) {
    var bits = [j.title || '(无标题)'];
    if (j.company) bits.push(j.company);
    var extra = [];
    if (j.assessment_verdict) {
      extra.push((j.assessment_score === null || j.assessment_score === undefined ? '' : j.assessment_score + '分 ')
                 + j.assessment_verdict);
    }
    return bits.join(' · ') + (extra.length ? '  [' + extra.join('') + ']' : '');
  }

  function renderJobSelect() {
    var sel = $('jobSelect');
    var q = ($('jobFilter').value || '').trim().toLowerCase();
    clear(sel);
    var jobs = state.jobs.slice();
    var filtered = jobs.filter(function (j) {
      if (!q) return true;
      return ((j.title || '') + ' ' + (j.company || '') + ' ' + (j.location || '')).toLowerCase().indexOf(q) >= 0;
    });
    var current = null;
    for (var i = 0; i < jobs.length; i++) if (jobs[i].id === state.jobId) current = jobs[i];
    if (current && filtered.indexOf(current) < 0) filtered.unshift(current);
    if (!filtered.length) {
      var o0 = mk('option', '', '没有匹配的岗位');
      o0.value = '';
      o0.disabled = true;
      o0.selected = true;
      sel.appendChild(o0);
      return;
    }
    filtered.forEach(function (j) {
      var o = mk('option', '', jobLabel(j));
      o.value = j.id;
      if (j.id === state.jobId) o.selected = true;
      sel.appendChild(o);
    });
  }

  function setJobInUrl(jobId) {
    try {
      var u = new URL(window.location.href);
      if (jobId) u.searchParams.set('job', jobId); else u.searchParams.delete('job');
      window.history.replaceState(null, '', u.toString());
    } catch (e) { /* 老浏览器忽略 */ }
  }

  function currentJob() {
    for (var i = 0; i < state.jobs.length; i++) if (state.jobs[i].id === state.jobId) return state.jobs[i];
    return null;
  }

  // ------------------------------------------------------------------ 结果
  function pill(cls, text) { return mk('span', 'ev-pill ' + (cls || 'ev-pill-muted'), text); }

  // 结果只是生成时的资料快照：明确说明哪些变化无法自动发现、单条重评的边界，
  // 并且不给出任何新鲜度保证（本页也不会自动重跑 AI）。
  function renderSnapshotNotice(a) {
    var box = $('snapshotMeta');
    if (!box) return;
    var snap = a && a.source_snapshot;
    snap = (snap && typeof snap === 'object') ? snap : null;
    var gen = fmtTime(a && a.generated_at);
    var job = (state.payload && state.payload.job) || {};
    var curJd = job.jd_chars;
    if (!snap || (snap.jd_chars === undefined && !(Array.isArray(snap.files) && snap.files.length)
                  && !(Array.isArray(snap.missing) && snap.missing.length))) {
      box.textContent = '这份结果' + (gen !== '—' ? '生成于 ' + gen + '，' : '') +
        '没有记录生成时的资料快照（旧版本结果）：无法确认当时读取了哪些资料，也不能判断当前 JD、事实底稿或在线简历是否与当时一致。';
      return;
    }
    var bits = [gen === '—' ? '生成时间未记录' : '结果生成于 ' + gen];
    var sj = Number(snap.jd_chars);
    var cj = Number(curJd);
    if (snap.jd_chars === null || snap.jd_chars === undefined || snap.jd_chars === '' || !isFinite(sj)) {
      bits.push('生成时未记录 JD 字数');
    } else if (curJd === null || curJd === undefined || curJd === '' || !isFinite(cj)) {
      bits.push('生成时 JD ' + sj + ' 字，当前 JD 字数未知，无法比较');
    } else if (sj !== cj) {
      bits.push('生成时 JD ' + sj + ' 字 → 当前 JD ' + cj + ' 字（字数不同，当前 JD 可能已变，结果可能已过时；如需按当前资料核对请手动整份重跑）');
    } else {
      bits.push('生成时 JD ' + sj + ' 字，当前 JD 仍为 ' + cj + ' 字（字数相同不能说明内容未变，同字数改写无法由此识别）');
    }
    var files = Array.isArray(snap.files) ? snap.files : [];
    var miss = Array.isArray(snap.missing) ? snap.missing : [];
    if (files.length) {
      bits.push('生成时记录的资料：' + files.map(function (f) {
        return (f.name || f.kind || '资料') + ' ' + (f.chars || 0) + ' 字';
      }).join('、'));
    }
    if (miss.length) bits.push('生成时缺失：' + miss.join('、'));
    bits.push('当前事实底稿与在线简历的变化未参与比较，不一定能识别');
    box.textContent = bits.join(' · ');
  }

  function renderHeadline(a) {
    var c = a.computed || {};
    var score = c.score;
    if (score === null || score === undefined) score = a.score;
    $('scoreVal').textContent = fmtScore(score);

    var verdict = a.verdict || c.verdict || '信息不足';
    var vp = $('verdictPill');
    vp.className = 'ev-pill ev-pill-lg ' + (VERDICT_PILL[verdict] || 'ev-pill-muted');
    vp.textContent = verdict;

    var cp = $('capPill');
    if (c.cap_applied && c.verdict_before_cap && c.verdict_before_cap !== verdict) {
      cp.className = 'ev-pill ev-pill-lg ev-pill-bad';
      cp.textContent = '封顶：' + c.verdict_before_cap + ' → ' + verdict;
      cp.hidden = false;
    } else if (c.cap) {
      cp.className = 'ev-pill ev-pill-lg ev-pill-muted';
      cp.textContent = '封顶上限：' + c.cap + '（未触发）';
      cp.hidden = false;
    } else { cp.hidden = true; }

    var cov = a.coverage;
    if (cov === null || cov === undefined) cov = c.coverage;
    $('coverageVal').textContent = (cov === null || cov === undefined) ? '—'
      : pct((c.coverage_pct !== undefined ? c.coverage_pct : Number(cov) * 100))
        + '（已判定 ' + fmtScore(c.known_weight) + ' / 总 ' + fmtScore(c.total_weight) + ' 权重）';
    $('weightVal').textContent = (fmtScore(c.known_weight)) + ' / ' + fmtScore(c.unknown_weight) +
      '（总权重 ' + fmtScore(c.total_weight) + '）';
    $('modelScoreVal').textContent = (a.model_score === null || a.model_score === undefined)
      ? '—（模型未给）' : (fmtScore(a.model_score) + (a.model_verdict ? ' · ' + a.model_verdict : ''));
    $('generatedVal').textContent = fmtTime(a.generated_at);
    $('modelVal').textContent = a.model || '—';
    $('summaryText').textContent = a.summary || '（本次没有文字总结，请看下面的要求清单与证据。）';

    var capText = $('capText');
    if (c.cap && Array.isArray(c.cap_reasons) && c.cap_reasons.length) {
      capText.textContent = (c.cap_applied
        ? '硬门槛封顶已生效（结论最高「' + c.cap + '」）：'
        : '硬门槛未通过（结论最高「' + c.cap + '」；分数档已不高于此上限，结论不变）：')
        + c.cap_reasons.join('；');
      capText.hidden = false;
    } else { capText.hidden = true; capText.textContent = ''; }

    $('formulaText').textContent = (c.formula ? '计算口径：' + c.formula + '。' : '') +
      (c.verdict_bands ? '分数档：' + c.verdict_bands + '。' : '') +
      '硬门槛失败只封顶结论，不修改分数；模型参考分不参与结论。';

    var lc = $('lowCoverageText');
    if (c.low_coverage) {
      lc.textContent = '注意：已判定权重只占 ' + pct(c.coverage_pct) + '，未知项偏多，分数与结论仅供参考；请先向 HR 确认下面的问题。';
      lc.hidden = false;
    } else { lc.hidden = true; lc.textContent = ''; }
  }

  function renderGates(gates) {
    var box = $('gateList');
    clear(box);
    gates = Array.isArray(gates) ? gates : [];
    $('gateCount').textContent = gates.length ? '（' + gates.length + ' 项）' : '';
    if (!gates.length) {
      box.appendChild(mk('p', 'ev-hint', '这个结果没有硬门槛记录（可能是旧版本生成的），重跑后会补上。'));
      return;
    }
    gates.forEach(function (g) {
      var st = g.status === 'pass' || g.status === 'fail' ? g.status : 'unknown';
      var row = mk('div', 'ev-gate');
      row.setAttribute('data-status', st);
      var main = mk('div', 'ev-gate-main');
      var title = mk('div', 'ev-gate-title');
      title.appendChild(pill(GATE_PILL[st], GATE_LABEL[st]));
      title.appendChild(mk('span', '', g.label || g.key || '硬门槛'));
      if (st === 'fail' && g.cap) title.appendChild(pill('ev-pill-bad', '封顶：最高「' + g.cap + '」'));
      main.appendChild(title);
      main.appendChild(mk('div', 'ev-gate-detail', g.detail || '（无说明）'));
      if (g.rule) main.appendChild(mk('div', 'ev-gate-rule', '规则：' + g.rule));
      row.appendChild(main);
      box.appendChild(row);
    });
  }

  function reqCounts(reqs) {
    var c = { must: 0, nice: 0, met: 0, partial: 0, missing: 0, unknown: 0 };
    reqs.forEach(function (r) {
      if (r.kind === 'nice') c.nice++; else c.must++;
      if (STATUS_LABEL[r.status] && r.status !== 'must' && r.status !== 'nice') c[r.status]++;
    });
    return c;
  }

  function renderStats(reqs) {
    var box = $('stats');
    clear(box);
    var c = reqCounts(reqs);
    var items = [
      ['必须', c.must], ['加分', c.nice], ['已满足', c.met], ['部分满足', c.partial],
      ['未满足', c.missing], ['未知', c.unknown]
    ];
    items.forEach(function (it) {
      var d = mk('div', 'ev-stat');
      d.appendChild(mk('b', '', it[1]));
      d.appendChild(mk('span', '', it[0]));
      box.appendChild(d);
    });
    $('reqCount').textContent = '（' + reqs.length + ' 条：必须 ' + c.must + ' · 加分 ' + c.nice + '）';
  }

  function matchesFilter(r, filter) {
    if (filter === 'all') return true;
    var parts = filter.split(':');
    return r[parts[0]] === parts[1];
  }

  function renderTabs(reqs) {
    var box = $('tabs');
    clear(box);
    var c = reqCounts(reqs);
    TABS.forEach(function (t) {
      var n;
      if (t.key === 'all') n = reqs.length;
      else {
        var p = t.key.split(':');
        n = c[p[1]] || 0;
      }
      var b = mk('button', 'ev-tab');
      b.type = 'button';
      b.setAttribute('role', 'tab');
      b.setAttribute('data-filter', t.key);
      b.setAttribute('aria-selected', state.filter === t.key ? 'true' : 'false');
      b.appendChild(document.createTextNode(t.label));
      b.appendChild(mk('small', '', String(n)));
      b.addEventListener('click', function () {
        state.filter = t.key;
        renderTabs(reqs);
        renderRequirements();
      });
      box.appendChild(b);
    });
  }

  function renderRequirements() {
    var box = $('reqList');
    clear(box);
    var reqs = (state.assessment && state.assessment.requirements) || [];
    var shown = reqs.filter(function (r) { return matchesFilter(r, state.filter); });
    show($('reqEmpty'), shown.length === 0);
    shown.forEach(function (r) {
      var st = STATUS_LABEL[r.status] ? r.status : 'unknown';
      var card = mk('div', 'ev-req');
      card.setAttribute('data-status', st);

      var head = mk('div', 'ev-req-head');
      head.appendChild(mk('span', 'ev-req-id', r.id || ''));
      head.appendChild(pill(r.kind === 'nice' ? 'ev-pill-purple' : 'ev-pill-info',
        (r.kind === 'nice' ? '加分' : '必须') + '（' + (r.kind === 'nice' ? 'nice' : 'must') + '）'));
      head.appendChild(pill(STATUS_PILL[st], (STATUS_LABEL[st] || st) + '（' + st + '）'));
      if (r.category) head.appendChild(pill('ev-pill-muted', r.category));
      card.appendChild(head);

      card.appendChild(mk('div', 'ev-req-text', r.text || ''));

      var meta = mk('div', 'ev-req-meta');
      var w = mk('span', '', '权重 ');
      w.appendChild(mk('b', '', String(r.weight === undefined ? '—' : r.weight)));
      w.appendChild(document.createTextNode(' / 5'));
      meta.appendChild(w);
      var mm = mk('span', 'ev-meter');
      mm.appendChild(document.createTextNode('匹配度 '));
      if (r.match === null || r.match === undefined) {
        mm.appendChild(mk('b', '', '—（未知，不计入分母）'));
      } else {
        var mv = Math.max(0, Math.min(1, Number(r.match)));
        mm.appendChild(mk('b', '', Math.round(mv * 100) + '%'));
        var bar = mk('span', 'ev-meter-bar');
        var fill = mk('span', 'ev-meter-fill');
        fill.style.width = Math.round(mv * 100) + '%';
        bar.appendChild(fill);
        mm.appendChild(bar);
      }
      meta.appendChild(mm);
      card.appendChild(meta);

      // JD 原句
      if (r.jd_quote) {
        var q = mk('div', 'ev-quote' + (r.jd_quote_verified === false ? ' ev-unverified' : ''));
        q.appendChild(mk('span', 'ev-quote-label', 'JD 原句' + (r.jd_quote_verified === true ? ' · 已在岗位原文中核对' : '')));
        q.appendChild(document.createTextNode('「' + r.jd_quote + '」'));
        card.appendChild(q);
      } else {
        card.appendChild(mk('div', 'ev-hint', 'JD 原句：无（JD 未写明，或模型给的引文未能在原文中核对，已清空）。'));
      }

      // 证据引文
      if (r.evidence) {
        var eq = mk('div', 'ev-quote ev-evidence' + (r.evidence_verified === false ? ' ev-unverified' : ''));
        var lab = '证据原文';
        if (r.evidence_verified === true) lab += ' · 已在资料原文中核对';
        if (r.evidence_verified === false) lab += ' · 未在资料原文中匹配到，已按未知处理';
        eq.appendChild(mk('span', 'ev-quote-label', lab));
        eq.appendChild(document.createTextNode('「' + r.evidence + '」'));
        card.appendChild(eq);
        if (r.source) card.appendChild(mk('div', 'ev-source', '来源：' + r.source));
      } else {
        card.appendChild(mk('div', 'ev-hint', st === 'met' || st === 'partial'
          ? '证据原文：无（按 unknown 处理，不计分）。'
          : '证据原文：暂无。'));
      }

      if (r.reason) card.appendChild(mk('p', 'ev-reason', '原因：' + r.reason));
      if (r.note) card.appendChild(mk('p', 'ev-note', '⚠ ' + r.note));
      var actions = mk('div', 'ev-req-actions');
      var retry = mk('button', 'btn btn-small ev-req-retry',
        state.retrying === r.id ? '正在重评这条…' : '重评这条');
      retry.type = 'button';
      retry.disabled = state.busy;
      retry.setAttribute('data-ev-retry', r.id || '');
      retry.title = '只重评这一条；其它要求、硬门槛与未知问题仍沿用原快照，不会按当前资料重算。';
      retry.addEventListener('click', function () { onRetryRequirement(r.id); });
      actions.appendChild(retry);
      card.appendChild(actions);
      box.appendChild(card);
    });
  }

  function renderUnknowns(a) {
    var box = $('unknownList');
    clear(box);
    var list = Array.isArray(a.unknowns) ? a.unknowns : [];
    $('unknownCount').textContent = list.length ? '（' + list.length + ' 个问题）' : '';
    show($('unknownEmpty'), list.length === 0);
    list.forEach(function (u) {
      var d = mk('div', 'ev-unknown');
      d.appendChild(mk('p', 'ev-unknown-q', u.question || '（没有问题文本）'));
      var meta = mk('div', 'ev-unknown-meta');
      meta.appendChild(pill(u.who === '本人' ? 'ev-pill-info' : 'ev-pill-purple',
        u.who === '本人' ? '问本人确认' : '问 HR'));
      if (u.requirement_id) meta.appendChild(mk('span', '', '对应 ' + u.requirement_id));
      if (u.source === 'gate') meta.appendChild(mk('span', '', '硬门槛信息不足'));
      d.appendChild(meta);
      if (u.text) d.appendChild(mk('div', 'ev-unknown-text', '对应要求：' + u.text));
      box.appendChild(d);
    });
  }

  function renderWarningsAndSources(a) {
    var wbox = $('warningList');
    clear(wbox);
    var warnings = Array.isArray(a.warnings) ? a.warnings : [];
    if (!warnings.length) {
      wbox.appendChild(mk('p', 'ev-hint', '没有额外提示。'));
    } else {
      warnings.forEach(function (w) {
        var d = mk('div', 'ev-warning');
        d.textContent = '⚠ ' + w;
        wbox.appendChild(d);
      });
    }

    var sbox = $('sourceBox');
    clear(sbox);
    var snap = a.source_snapshot || {};
    var files = Array.isArray(snap.files) ? snap.files : [];
    var line = mk('div');
    line.appendChild(mk('b', '', '生成时发送给 AI 的资料（快照记录）：'));
    if (files.length) {
      line.appendChild(document.createTextNode(files.map(function (f) {
        return (f.name || f.kind || '资料') + '（' + (f.chars || 0) + ' 字' +
          (f.sent_chars && f.sent_chars !== f.chars ? '，发送前 ' + f.sent_chars + ' 字' : '') + '）';
      }).join('；')));
    } else {
      line.appendChild(document.createTextNode('（未记录）'));
    }
    sbox.appendChild(line);
    var miss = Array.isArray(snap.missing) ? snap.missing : [];
    if (miss.length) sbox.appendChild(mk('div', '', '缺失 / 未设置：' + miss.join('、')));
    if (snap.jd_chars) sbox.appendChild(mk('div', '', 'JD 原文 ' + snap.jd_chars + ' 字'));
    var cfg = a.config_snapshot || {};
    var cfgBits = [];
    if (Array.isArray(cfg.city_include) && cfg.city_include.length) cfgBits.push('城市 ' + cfg.city_include.join('/'));
    if (cfg.salary_floor_k) cfgBits.push('薪资底线 ' + cfg.salary_floor_k + 'K');
    if (Array.isArray(cfg.exclude_title_keywords) && cfg.exclude_title_keywords.length) {
      cfgBits.push('标题排除词 ' + cfg.exclude_title_keywords.length + ' 个');
    }
    if (cfgBits.length) sbox.appendChild(mk('div', '', '本地硬门槛配置：' + cfgBits.join(' · ') + '（来自 profile/config.json）'));
    sbox.appendChild(mk('div', '', '生成时间 ' + fmtTime(a.generated_at) + ' · 模型 ' + (a.model || '—') +
      ' · 导入 / 耗时 ' + ((a.ai && a.ai.latency_ms) ? (Math.round(a.ai.latency_ms / 100) / 10 + ' 秒') : '—')));

    var hbox = $('historyBox');
    clear(hbox);
    var hist = Array.isArray(a.history) ? a.history : [];
    if (hist.length) {
      hbox.hidden = false;
      hbox.appendChild(mk('div', '', '保留的历史版本（' + hist.length + ' 次，最多保留 5 次；重跑会覆盖当前结果）：'));
      hist.slice().reverse().forEach(function (h, i) {
        var c = h.computed || {};
        hbox.appendChild(mk('div', '', '· ' + fmtTime(h.generated_at) + ' · ' + (h.verdict || c.verdict || '—') +
          ' · ' + fmtScore(c.score) + ' 分 · 覆盖 ' + pct(c.coverage_pct) + ' · ' + (h.model || '—')));
      });
    } else { hbox.hidden = true; }
  }

  function renderResult() {
    var a = state.assessment;
    show($('result'), !!a);
    show($('noResult'), !a);
    if (!a) return;
    renderHeadline(a);
    renderSnapshotNotice(a);
    renderGates(a.gates);
    var reqs = Array.isArray(a.requirements) ? a.requirements : [];
    renderStats(reqs);
    renderTabs(reqs);
    renderRequirements();
    renderUnknowns(a);
    renderWarningsAndSources(a);
  }

  // ------------------------------------------------------------------ 加载
  function load(jobId) {
    var url = '/api/evidence' + (jobId ? '?job=' + encodeURIComponent(jobId) : '');
    return getJson(url).then(function (data) {
      state.payload = data;
      state.jobs = Array.isArray(data.jobs) ? data.jobs : [];
      state.jobId = (data.job && data.job.id) || '';
      state.assessment = data.assessment || null;
      state.filter = 'all';

      renderJobSelect();
      renderStatus();
      show($('empty'), state.jobs.length === 0);
      setJobInUrl(state.jobId);

      var del = $('deleteBtn');
      del.hidden = !state.assessment;
      del.textContent = '删除本岗位评分';

      if (data.assessment_error) setNotice(data.assessment_error + ' 可以删除后重新评分。');
      else if (!data.configured) setNotice('还没有配置 AI 接口，无法拆分 JD。请先到 AI 设置（/ai）填好 Base URL、模型与 API Key 并保存；未配置时仍可查看或删除旧评分。');
      else setNotice('');
      setError('');

      if (state.jobs.length === 0) {
        show($('result'), false);
        show($('noResult'), false);
      } else {
        renderResult();
      }
    }).catch(function (err) {
      setError((err && err.message) || '加载失败');
      show($('empty'), true);
      show($('result'), false);
      show($('noResult'), false);
    });
  }

  function onJobChange() {
    var sel = $('jobSelect');
    if (!sel.value || sel.value === state.jobId) return;
    if (state.busy) { sel.value = state.jobId; return; }
    state.jobId = sel.value;
    setError('');
    setNotice('');
    load(state.jobId);
  }

  function onRun() {
    if (state.busy) return;
    if (!state.jobId) { setError('请先选择一个岗位。'); return; }
    if (!(state.payload && state.payload.configured)) {
      setError('还没有配置 AI 接口，无法拆分 JD。请先到 AI 设置（/ai）填好 Base URL、模型与 API Key 并保存。');
      return;
    }
    setError('');
    setNotice('');
    var old = state.assessment;
    setBusy(true);
    postJson('/api/evidence/run', { job: state.jobId }).then(function (res) {
      setBusy(false);
      var a = res.assessment || res;
      state.assessment = a;
      toast('评分完成，结果已保存');
      return load(state.jobId).then(function () {
        setNotice('新评分已按本次读取的资料整份重算并保存，旧结果已放入历史。下方是本次结果；之后改资料不会自动更新。');
        // 保留服务端最新对象（load 已刷新）
        if (!state.assessment && a) { state.assessment = a; renderResult(); }
      });
    }).catch(function (err) {
      setBusy(false);
      var msg = (err && err.message) || '评分失败';
      setError(msg + (old || state.assessment ? '\n旧结果仍保留在下方，没有被覆盖。' : ''));
      if (state.assessment) renderResult();
    });
  }

  function onRetryRequirement(rid) {
    if (state.busy) return;
    if (!state.jobId || !state.assessment) return;
    var req = null;
    (state.assessment.requirements || []).forEach(function (r) { if (r.id === rid) req = r; });
    if (!req) { setError('找不到这条要求，请刷新后再试。'); return; }
    if (!window.confirm('只重评 ' + rid + ' 这一条？\n\n' + (req.text || '') +
      '\n\n会再调一次 AI，只替换这一条的判断；其它要求、硬门槛与未知问题仍沿用原快照，不会按当前资料重算。总分会本地重新计算，旧版本放入历史。')) return;
    setError('');
    setNotice('');
    state.retrying = rid;
    setBusy(true, true);
    renderRequirements();
    postJson('/api/evidence/retry', { job: state.jobId, requirement_id: rid }).then(function (res) {
      var a = res.assessment || res;
      state.assessment = a;
      state.retrying = '';
      setBusy(false);
      toast('已重评 ' + rid + '，总分已重新计算');
      return load(state.jobId).then(function () {
        setNotice('只重评了 ' + rid + ' 一条，其它要求没有被重新生成，也没有按当前 JD / 简历 / 事实底稿重算；它们仍是原快照。总分为本地重新计算。');
        if (!state.assessment && a) { state.assessment = a; renderResult(); }
      });
    }).catch(function (err) {
      state.retrying = '';
      setBusy(false);
      var msg = (err && err.message) || '重评失败';
      setError(msg + '\n这次重评没有写入，旧结果仍保留在下方。');
      if (state.assessment) renderResult();
    });
  }

  function onDelete() {
    if (state.busy) return;
    if (!state.jobId) return;
    var job = currentJob();
    var name = job ? (job.title || job.id) : state.jobId;
    if (!window.confirm('确定删除这个岗位的证据评分吗？\n\n' + name + '\n\n只删除评分结果，不会删除岗位本身。删除后可以重新评分。')) return;
    setBusy(false);
    postJson('/api/evidence/delete', { job: state.jobId }).then(function (res) {
      toast(res.deleted === false ? '本来就没有保存的评分' : '已删除该岗位的评分');
      state.assessment = null;
      $('deleteBtn').hidden = true;
      return load(state.jobId);
    }).catch(function (err) {
      setError((err && err.message) || '删除失败');
    });
  }

  function bind() {
    $('runBtn').addEventListener('click', onRun);
    $('deleteBtn').addEventListener('click', onDelete);
    $('jobSelect').addEventListener('change', onJobChange);
    $('jobFilter').addEventListener('input', renderJobSelect);
  }

  function init() {
    bind();
    var params = new URL(window.location.href).searchParams;
    var want = params.get('job') || '';
    // 先拿全站 token（用于 POST）；拿不到不阻塞浏览旧结果
    getJson('/api/config').then(function (cfg) {
      state.token = cfg.capture_token || cfg.token || '';
    }).catch(function () {
      state.token = '';
    }).then(function () {
      return load(want);
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
