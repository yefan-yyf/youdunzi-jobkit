/* 求职工作台 · 回收站
 * 只做两件事：列出回收站岗位、恢复岗位。
 * 没有彻底删除 / 自动过期 / 清空调用；动态内容全部用 DOM + textContent 写入，不拼接 HTML。
 */
(function () {
  'use strict';

  var ARTIFACT_LABELS = [
    ['report', '评估报告'],
    ['resume', '定制简历'],
    ['greeting', '开场白'],
    ['interview', '面试准备']
  ];

  // state=conflict_same_id 只说明岗位库里已有同 ID 岗位；后端尚未比较两份内容。
  // 两份内容是否一致要等恢复时由后端比对：相同会幂等恢复，不同才拒绝覆盖。
  var SAME_ID_COMPARE_NOTE = '两份内容是否一致尚未核对。点「恢复」后由系统比对：相同则会按幂等恢复并清理回收站里的副本；不同则不会覆盖岗位库里的那一份，两份都保留。';

  var state = {
    token: '',
    entries: [],
    warnings: [],
    error: '',
    loading: false,
    hasLoaded: false,
    loadedAt: null,
    lastFeedback: null,
    dialog: {
      open: false,
      step: '',
      entry: null,
      seq: 0,
      busy: false,
      lastMode: ''
    }
  };

  var toastTimer = null;

  function $(sel, root) {
    return (root || document).querySelector(sel);
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function asText(value) {
    if (value === null || value === undefined) return '';
    if (typeof value === 'string') return value;
    if (typeof value === 'number' || typeof value === 'boolean') return String(value);
    return '';
  }

  function asList(value) {
    if (!Array.isArray(value)) return [];
    var out = [];
    for (var i = 0; i < value.length; i++) {
      var item = value[i];
      var text = '';
      if (item && typeof item === 'object') {
        text = asText(item.message || item.error || item.title || item.id || '');
      } else {
        text = asText(item);
      }
      text = text.trim();
      if (text) out.push(text);
    }
    return out;
  }

  function getArtifacts(entry) {
    var source = entry && entry.artifacts && typeof entry.artifacts === 'object' ? entry.artifacts : {};
    var out = {};
    for (var i = 0; i < ARTIFACT_LABELS.length; i++) {
      out[ARTIFACT_LABELS[i][0]] = source[ARTIFACT_LABELS[i][0]] === true;
    }
    return out;
  }

  function setText(sel, text) {
    var node = $(sel);
    if (node) node.textContent = text;
  }

  function pad2(n) {
    return n < 10 ? '0' + n : String(n);
  }

  function clock(date) {
    if (!(date instanceof Date)) return '';
    return pad2(date.getHours()) + ':' + pad2(date.getMinutes()) + ':' + pad2(date.getSeconds());
  }

  function showToast(message) {
    var node = $('#toast');
    if (!node || !message) return;
    node.textContent = String(message);
    node.classList.add('show');
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      node.classList.remove('show');
      toastTimer = null;
    }, 3800);
  }

  async function readJson(response) {
    if (!response || typeof response.json !== 'function') return null;
    try {
      var data = await response.json();
      return data && typeof data === 'object' ? data : null;
    } catch (err) {
      return null;
    }
  }

  /* ---------- 令牌与列表读取 ---------- */

  async function loadToken() {
    try {
      var res = await fetch('/api/config', { cache: 'no-store' });
      if (!res || !res.ok) return state.token;
      var data = await readJson(res);
      if (data && typeof data.capture_token === 'string' && data.capture_token) {
        state.token = data.capture_token;
      }
    } catch (err) {
      /* 令牌读取失败不阻断只读列表；恢复时再试一次 */
    }
    return state.token;
  }

  function setLoading(visible) {
    var node = $('#trash-loading');
    if (node) node.hidden = !visible;
  }

  async function loadTrash() {
    if (state.loading) return;
    state.loading = true;
    var refreshBtn = $('#trash-refresh');
    if (refreshBtn) refreshBtn.disabled = true;
    if (!state.hasLoaded) setLoading(true);
    try {
      var res = await fetch('/api/trash', { cache: 'no-store' });
      var data = await readJson(res);
      if (!res || !res.ok || !data || data.ok !== true) {
        var msg = (data && asText(data.error)) || ('读取回收站失败（HTTP ' + (res ? res.status : '网络错误') + '）');
        throw new Error(msg);
      }
      state.entries = Array.isArray(data.jobs) ? data.jobs.filter(function (x) {
        return x && typeof x === 'object';
      }) : [];
      state.warnings = asList(data.warnings);
      state.error = '';
      state.hasLoaded = true;
      state.loadedAt = new Date();
      state.lastFeedback = null;
    } catch (err) {
      state.error = (err && err.message) ? err.message : String(err);
    } finally {
      state.loading = false;
      if (refreshBtn) refreshBtn.disabled = false;
      setLoading(false);
      render();
    }
  }

  /* ---------- 统计 ---------- */

  function countStats() {
    var counts = { conflict: 0, corrupt: 0, artifacts: 0 };
    for (var i = 0; i < state.entries.length; i++) {
      var entry = state.entries[i];
      if (entry.state === 'conflict_same_id') counts.conflict += 1;
      if (entry.corrupt === true) counts.corrupt += 1;
      var arts = getArtifacts(entry);
      for (var k = 0; k < ARTIFACT_LABELS.length; k++) {
        if (arts[ARTIFACT_LABELS[k][0]]) counts.artifacts += 1;
      }
    }
    return counts;
  }

  function renderStats() {
    var counts = countStats();
    var loaded = state.hasLoaded;
    setText('#stat-total', loaded ? String(state.entries.length) : '—');
    setText('#stat-conflict', loaded ? String(counts.conflict) : '—');
    setText('#stat-corrupt', loaded ? String(counts.corrupt) : '—');
    setText('#stat-artifacts', loaded ? String(counts.artifacts) : '—');
  }

  function renderCountNote() {
    var node = $('#trash-count-note');
    if (!node) return;
    if (!state.hasLoaded) {
      node.textContent = state.error ? '读取失败，未能载入回收站' : '正在读取回收站…';
      return;
    }
    var counts = countStats();
    var bits = ['共 ' + state.entries.length + ' 个岗位在回收站'];
    if (counts.conflict || counts.corrupt) {
      var need = [];
      if (counts.conflict) need.push(counts.conflict + ' 个同 ID 冲突');
      if (counts.corrupt) need.push(counts.corrupt + ' 个文件损坏');
      bits.push(need.join('、') + '，需留意');
    }
    if (state.loadedAt) bits.push('更新于 ' + clock(state.loadedAt));
    if (state.error) bits.push('刷新失败，显示的是上次读取结果');
    node.textContent = bits.join(' · ');
  }

  /* ---------- 顶部提示 ---------- */

  function renderError() {
    var box = $('#trash-error');
    if (!box) return;
    box.textContent = '';
    if (!state.error) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    box.appendChild(el('strong', 'trash-banner-title', '读取回收站失败'));
    box.appendChild(el('span', 'trash-banner-text', state.error + ' 这不代表回收站是空的，请点「刷新列表」重试。'));
  }

  function renderWarnings() {
    var box = $('#trash-warnings');
    if (!box) return;
    box.textContent = '';
    if (!state.warnings.length) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    box.appendChild(el('strong', 'trash-banner-title', '回收站读取提醒（' + state.warnings.length + ' 条）'));
    var ul = el('ul', 'trash-banner-list');
    state.warnings.forEach(function (warning) {
      ul.appendChild(el('li', null, warning));
    });
    box.appendChild(ul);
  }

  function renderFeedback() {
    var box = $('#trash-feedback');
    if (!box) return;
    box.textContent = '';
    var feedback = state.lastFeedback;
    if (!feedback) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    box.appendChild(el('strong', 'trash-banner-title', feedback.text));
    if (feedback.warnings && feedback.warnings.length) {
      var ul = el('ul', 'trash-banner-list');
      feedback.warnings.forEach(function (warning) {
        ul.appendChild(el('li', null, warning));
      });
      box.appendChild(ul);
    }
  }

  /* ---------- 列表 ---------- */

  function buildFlags(entry, corrupt, conflict) {
    var flags = el('div', 'trash-flags');

    if (conflict) {
      var conflictBox = el('div', 'trash-flag warn');
      conflictBox.appendChild(el('strong', 'trash-flag-title', '岗位库里已有同 ID 的岗位'));
      conflictBox.appendChild(el('p', 'trash-flag-text', SAME_ID_COMPARE_NOTE));
      flags.appendChild(conflictBox);
    } else if (entry.active_exists === true) {
      var activeBox = el('div', 'trash-flag info');
      activeBox.appendChild(el('strong', 'trash-flag-title', '岗位库里已有同 ID 的岗位'));
      activeBox.appendChild(el('p', 'trash-flag-text', SAME_ID_COMPARE_NOTE));
      flags.appendChild(activeBox);
    }

    if (corrupt) {
      var corruptBox = el('div', 'trash-flag danger');
      corruptBox.appendChild(el('strong', 'trash-flag-title', '回收站里的岗位文件已损坏'));
      corruptBox.appendChild(el('p', 'trash-flag-text', '这份岗位暂时无法自动恢复；原始文件仍留在回收站中，没有被删除。请先核对原始文件或备份，再决定如何处理。'));
      flags.appendChild(corruptBox);
    }

    var warnings = asList(entry.warnings);
    if (warnings.length) {
      var warnBox = el('div', corrupt ? 'trash-flag danger' : 'trash-flag warn');
      warnBox.appendChild(el('strong', 'trash-flag-title', '这份条目的提醒'));
      var ul = el('ul', 'trash-flag-list');
      warnings.forEach(function (warning) {
        ul.appendChild(el('li', null, warning));
      });
      warnBox.appendChild(ul);
      flags.appendChild(warnBox);
    }

    return flags.childNodes.length ? flags : null;
  }

  function buildItem(entry) {
    var corrupt = entry.corrupt === true;
    var conflict = entry.state === 'conflict_same_id';
    var id = asText(entry.id);
    var title = asText(entry.title).trim() || '（无标题岗位）';
    var li = el('li', 'trash-item');
    li.setAttribute('data-id', id);
    if (corrupt) li.classList.add('is-corrupt');
    if (conflict) li.classList.add('is-conflict');

    var top = el('div', 'trash-item-top');
    var main = el('div', 'trash-item-main');

    var badges = el('div', 'trash-item-badges');
    var status = asText(entry.status).trim();
    if (status) {
      var pill = el('span', 'pill', status);
      pill.setAttribute('data-status', status);
      badges.appendChild(pill);
    }
    var verdict = asText(entry.verdict).trim();
    if (verdict && verdict !== status) badges.appendChild(el('span', 'tag', verdict));
    if (conflict) badges.appendChild(el('span', 'tag warn', '同 ID 冲突'));
    if (corrupt) badges.appendChild(el('span', 'tag warn', '文件损坏'));
    if (!conflict && entry.active_exists === true) badges.appendChild(el('span', 'tag', '岗位库已有同 ID'));
    if (entry.trashed_at_source === 'file_mtime') badges.appendChild(el('span', 'tag', '时间按文件推算'));
    main.appendChild(badges);

    main.appendChild(el('h3', 'trash-item-title', title));

    var subBits = [];
    [entry.company, entry.location, entry.salary].forEach(function (value) {
      var text = asText(value).trim();
      if (text) subBits.push(text);
    });
    if (subBits.length) main.appendChild(el('p', 'trash-item-sub', subBits.join(' · ')));

    var meta = el('div', 'trash-item-meta');
    meta.appendChild(el('span', 'trash-id', 'ID ' + (id || '（未知）')));
    var when = el('span', 'trash-when');
    when.appendChild(el('span', null, '移入时间 '));
    var rawWhen = asText(entry.trashed_at).trim();
    var timeEl = el('time', 'trash-when-value', rawWhen || '未知');
    if (rawWhen) timeEl.setAttribute('datetime', rawWhen);
    when.appendChild(timeEl);
    if (rawWhen && entry.trashed_at_source === 'file_mtime') {
      when.appendChild(el('span', 'trash-when-note', '（按文件修改时间推算）'));
    }
    meta.appendChild(when);
    main.appendChild(meta);
    top.appendChild(main);

    var side = el('div', 'trash-item-side');
    var btnLabel = corrupt ? '条目损坏，无法恢复' : (conflict ? '尝试恢复…' : '恢复岗位');
    var btn = el('button', 'btn btn-small trash-restore-btn', btnLabel);
    btn.type = 'button';
    btn.setAttribute('data-action', 'restore');
    btn.setAttribute('data-id', id);
    if (corrupt) {
      btn.disabled = true;
      btn.setAttribute('aria-disabled', 'true');
      btn.title = '回收站里的岗位文件已损坏，恢复会被拒绝；原始文件仍在回收站，未被删除。';
      side.appendChild(el('span', 'trash-side-note', '文件损坏：不能自动恢复，也不会被删除'));
    } else if (conflict) {
      btn.title = '岗位库里已有同 ID 的岗位；恢复时由系统比对：相同则按幂等恢复，不同则不覆盖';
      side.appendChild(el('span', 'trash-side-note', '恢复时比对：相同则恢复，不同不覆盖'));
    }
    side.appendChild(btn);
    top.appendChild(side);
    li.appendChild(top);

    var arts = el('div', 'trash-artifacts');
    arts.appendChild(el('span', 'trash-artifacts-label', '关联资料仍保留'));
    var artifactMap = getArtifacts(entry);
    ARTIFACT_LABELS.forEach(function (pair) {
      var present = artifactMap[pair[0]] === true;
      var chip = el('span', present ? 'tag teal trash-artifact' : 'tag trash-artifact trash-artifact-missing', present ? pair[1] + ' · 有' : pair[1] + ' · 无');
      chip.title = present ? '该资料仍保存在原处，未随岗位移入回收站而删除' : '回收站记录中未发现这份资料；不代表它被删除';
      arts.appendChild(chip);
    });
    li.appendChild(arts);

    var flags = buildFlags(entry, corrupt, conflict);
    if (flags) li.appendChild(flags);

    return li;
  }

  function renderList() {
    var list = $('#trash-list');
    if (!list) return;
    list.textContent = '';
    state.entries.forEach(function (entry) {
      list.appendChild(buildItem(entry));
    });
    list.hidden = state.entries.length === 0;
  }

  function renderEmpty() {
    var empty = $('#trash-empty');
    if (!empty) return;
    empty.hidden = !(state.hasLoaded && !state.loading && state.entries.length === 0 && !state.error);
  }

  function render() {
    renderStats();
    renderError();
    renderWarnings();
    renderFeedback();
    renderList();
    renderEmpty();
    renderCountNote();
  }

  /* ---------- 对话框 ---------- */

  function getDialog() {
    return $('#restore-dialog');
  }

  function dialogContext() {
    return {
      dlg: getDialog(),
      kicker: $('#restore-dialog-kicker'),
      title: $('#restore-dialog-title'),
      lead: $('#restore-dialog-lead'),
      body: $('#restore-dialog-body'),
      error: $('#restore-dialog-error'),
      actions: $('#restore-dialog-actions')
    };
  }

  function openDialog() {
    var dlg = getDialog();
    if (!dlg) return;
    state.dialog.open = true;
    state.dialog.seq += 1;
    if (typeof dlg.showModal === 'function') {
      if (!dlg.open) dlg.showModal();
    } else {
      dlg.setAttribute('open', '');
    }
  }

  function resetDialogState() {
    state.dialog.open = false;
    state.dialog.step = '';
    state.dialog.entry = null;
    state.dialog.busy = false;
    state.dialog.lastMode = '';
  }

  function closeDialog() {
    var dlg = getDialog();
    state.dialog.seq += 1;
    resetDialogState();
    if (!dlg) return;
    if (typeof dlg.close === 'function') {
      if (dlg.open) dlg.close();
    } else {
      dlg.removeAttribute('open');
    }
  }

  function prepareDialog(kicker, title, lead) {
    var ctx = dialogContext();
    if (!ctx.dlg) return null;
    if (ctx.kicker) ctx.kicker.textContent = kicker || '';
    if (ctx.title) ctx.title.textContent = title || '';
    if (ctx.lead) ctx.lead.textContent = lead || '';
    if (ctx.body) ctx.body.textContent = '';
    if (ctx.error) {
      ctx.error.textContent = '';
      ctx.error.hidden = true;
    }
    if (ctx.actions) ctx.actions.textContent = '';
    return ctx;
  }

  function addAction(ctx, label, role, opts) {
    opts = opts || {};
    var btn = el('button', 'btn' + (opts.primary ? ' btn-primary' : ''), label);
    btn.type = 'button';
    btn.setAttribute('data-role', role);
    if (opts.mode) btn.setAttribute('data-mode', opts.mode);
    if (opts.id) btn.id = opts.id;
    ctx.actions.appendChild(btn);
    return btn;
  }

  function focusNode(node) {
    if (node && typeof node.focus === 'function') {
      try { node.focus(); } catch (err) { /* ignore */ }
    }
  }

  function addFact(dl, label, value) {
    dl.appendChild(el('dt', null, label));
    dl.appendChild(el('dd', null, value));
  }

  function openConfirm(entry) {
    if (!entry || entry.corrupt === true) return;
    var d = state.dialog;
    d.entry = entry;
    d.step = 'confirm';
    d.busy = false;
    d.lastMode = '';
    openDialog();

    var sameIdLookup = entry.state === 'conflict_same_id' || entry.active_exists === true;
    var lead = sameIdLookup
      ? '岗位库里已有同 ID 的岗位。确认后由系统比对内容，再决定是清理回收站里的这份副本，还是两份都保留、不做覆盖。'
      : '恢复后，这份岗位会回到岗位库，回收站里这份随之移除。';
    var ctx = prepareDialog('RESTORE · 恢复确认', '恢复这个岗位？', lead);
    if (!ctx || !ctx.body) return;

    var dl = el('dl', 'trash-dialog-facts');
    addFact(dl, '岗位', asText(entry.title).trim() || '（无标题岗位）');
    addFact(dl, '公司', asText(entry.company).trim() || '未记录');
    addFact(dl, '岗位 ID', asText(entry.id) || '—');
    addFact(dl, '移入时间', asText(entry.trashed_at).trim() || '未知');
    ctx.body.appendChild(dl);

    var artifactMap = getArtifacts(entry);
    var kept = ARTIFACT_LABELS.filter(function (pair) {
      return artifactMap[pair[0]] === true;
    }).map(function (pair) {
      return pair[1];
    });
    ctx.body.appendChild(el('p', 'trash-dialog-note', kept.length
      ? '关联资料仍保留：' + kept.join('、') + '。它们和求职 CRM 记录都不会因恢复或移入回收站而改变。'
      : '这份岗位没有关联的评估报告、定制简历、开场白或面试准备记录；求职 CRM 记录也不会因恢复而改变。'));

    if (sameIdLookup) {
      ctx.body.appendChild(el('p', 'trash-dialog-warning', '岗位库里已有同 ID 的岗位。两份内容是否一致尚未核对：确认后由系统比对——相同则按幂等恢复并清理回收站里的副本，不会改动岗位库里的现有内容；不同则不会覆盖，两份都保留。'));
    }

    ctx.body.appendChild(el('p', 'trash-dialog-note', '这一步只恢复岗位本身。'));

    var cancel = addAction(ctx, '取消', 'cancel');
    addAction(ctx, '确认恢复', 'confirm', { primary: true, mode: 'abort', id: 'restore-confirm-btn' });
    focusNode(cancel);
  }

  function showKeepBoth(entry, data) {
    var d = state.dialog;
    d.step = 'keep_both';
    d.busy = false;

    var ctx = prepareDialog('LINK CONFLICT · 同链接冲突', '要保留两份并恢复吗？', '默认没有恢复：岗位库里已有同一链接的岗位。');
    if (!ctx || !ctx.body) return;

    var serverError = asText(data && data.error);
    // 后端 url_conflict 的 error 可能带 on_conflict=keep_both 这类接口参数；对用户改用清楚的说明，不把参数名当操作指引。
    var linkNotice = '正常岗位里已有同链接的岗位，系统没有自动恢复；原有岗位与回收站这份都保持原样。';
    if (serverError && !/on_conflict|keep_both/i.test(serverError)) linkNotice = serverError;
    ctx.body.appendChild(el('p', 'trash-dialog-warning', linkNotice));

    var conflicts = (data && Array.isArray(data.conflicts)) ? data.conflicts.filter(function (x) {
      return x && typeof x === 'object';
    }) : [];
    if (conflicts.length) {
      ctx.body.appendChild(el('div', 'trash-dialog-label', '岗位库里已有的同链接岗位'));
      var ul = el('ul', 'trash-conflict-list');
      conflicts.forEach(function (conflict) {
        var li = el('li', 'trash-conflict-item');
        li.appendChild(el('strong', 'trash-conflict-id', asText(conflict.id) || '（未知 ID）'));
        var bits = [asText(conflict.title).trim(), asText(conflict.company).trim()].filter(Boolean);
        if (bits.length) li.appendChild(el('span', 'trash-conflict-meta', bits.join(' · ')));
        if (asText(conflict.url).trim()) li.appendChild(el('span', 'trash-conflict-url', asText(conflict.url).trim()));
        ul.appendChild(li);
      });
      ctx.body.appendChild(ul);
    }

    ctx.body.appendChild(el('p', 'trash-dialog-note', '只有你明确点「保留两份并恢复」，才会把回收站这份也加回岗位库。原有岗位不会被覆盖或改动，两份都会保留。'));
    ctx.body.appendChild(el('p', 'trash-dialog-note', '如果不想保留两份，请点取消：回收站条目保持不动，什么也不会改变。'));

    var cancel = addAction(ctx, '取消，不恢复', 'cancel');
    addAction(ctx, '保留两份并恢复', 'confirm', { primary: true, mode: 'keep_both', id: 'restore-keep-both-btn' });
    focusNode(cancel);
  }

  function showBlocked(entry, data) {
    var d = state.dialog;
    d.step = 'blocked';
    d.busy = false;

    var ctx = prepareDialog('BLOCKED · 已阻止覆盖', '未恢复：岗位库里已有同 ID 的另一份岗位', '两份都保留——系统没有覆盖任何一边。');
    if (!ctx || !ctx.body) return;

    var serverError = asText(data && data.error) || '正常列表里已有同 ID 岗位且内容与回收站副本不同，拒绝覆盖；两份都保留，请核对后再处理。';
    ctx.body.appendChild(el('p', 'trash-dialog-danger', serverError));

    var trashTitle = asText(data && data.trash_title).trim() || asText(entry.title).trim() || '（无标题岗位）';
    var trashCompany = asText(data && data.trash_company).trim() || asText(entry.company).trim();
    var dl = el('dl', 'trash-dialog-facts');
    addFact(dl, '回收站这份', trashCompany ? trashTitle + ' · ' + trashCompany : trashTitle);
    addFact(dl, '岗位库里已有', '同 ID 岗位（现有内容保持原样，未被改动）');
    addFact(dl, '岗位 ID', asText(entry.id) || '—');
    ctx.body.appendChild(dl);

    ctx.body.appendChild(el('p', 'trash-dialog-note', '岗位库里的现有岗位未改动，回收站里的这一份也仍在回收站中；没有文件被删除或覆盖。请先到岗位库核对两份内容，再决定如何处理。'));
    ctx.body.appendChild(el('p', 'trash-dialog-note', '同 ID 冲突不会用「保留两份」去绕过，也不会覆盖任何一边。'));

    var link = el('a', 'btn', '去岗位库核对');
    link.setAttribute('href', '/');
    ctx.actions.appendChild(link);
    var closeBtn = addAction(ctx, '知道了', 'cancel', { primary: true });
    focusNode(closeBtn);
  }

  function showFailure(entry, data, status, fallback) {
    var d = state.dialog;
    d.step = 'error';
    d.busy = false;

    var code = asText(data && data.code);
    var message = asText(data && data.error) || fallback || ('恢复失败（HTTP ' + status + '）');
    var title = '恢复没有完成';
    var lead = '回收站条目没有变化。';

    if (code === 'corrupt_trash_job') {
      title = '无法恢复：回收站条目已损坏';
      lead = '文件仍保留在回收站中，没有被删除。';
    } else if (code === 'forbidden') {
      title = '恢复被拒绝：操作令牌不对';
      lead = '请刷新工作台页面后再试；回收站条目没有变化。';
    } else if (code === 'url_conflict' && d.lastMode === 'keep_both') {
      title = '保留两份后仍未恢复';
      lead = '回收站条目没有变化，请刷新后核对。';
    } else if (code === 'not_trashed' || code === 'trash_not_found' || code === 'id_mismatch') {
      title = '恢复没有完成：岗位可能已不在回收站';
      lead = '列表正在刷新，请核对最新状态。';
    }

    var ctx = prepareDialog('NOT RESTORED · 未恢复', title, lead);
    if (!ctx || !ctx.body) return;

    var warnLike = code === 'corrupt_trash_job' || code === 'forbidden';
    ctx.body.appendChild(el('p', warnLike ? 'trash-dialog-warning' : 'trash-dialog-danger', message));

    if (code === 'corrupt_trash_job') {
      ctx.body.appendChild(el('p', 'trash-dialog-note', '原始文件仍在回收站里，没有被删除或改写。请先核对回收站目录中的原始文件或备份，再决定如何处理。'));
    } else if (code === 'forbidden') {
      ctx.body.appendChild(el('p', 'trash-dialog-note', '页面会重新读取操作令牌；请关闭对话框后再点一次「恢复岗位」重试。'));
    } else if (code === 'url_conflict') {
      ctx.body.appendChild(el('p', 'trash-dialog-note', '岗位库里仍有同链接岗位，回收站这份没有恢复；可以关闭后重新点「恢复岗位」再做决定。'));
    } else {
      ctx.body.appendChild(el('p', 'trash-dialog-note', '没有覆盖或删除任何岗位。可以关闭后刷新列表再试。'));
    }

    var closeBtn = addAction(ctx, '关闭', 'cancel', { primary: true });
    focusNode(closeBtn);
  }

  function setActionsBusy(busy, mode) {
    var actions = $('#restore-dialog-actions');
    if (!actions) return;
    var buttons = actions.querySelectorAll('button');
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].disabled = busy;
      if (buttons[i].getAttribute('data-role') === 'confirm') {
        buttons[i].textContent = busy
          ? (mode === 'keep_both' ? '正在保留两份并恢复…' : '正在恢复…')
          : (mode === 'keep_both' ? '保留两份并恢复' : '确认恢复');
      }
    }
  }

  function onRestoreSuccess(entry, data) {
    var id = asText(entry.id);
    state.entries = state.entries.filter(function (item) {
      return asText(item.id) !== id;
    });
    state.loadedAt = new Date();

    var message;
    if (data.already_active === true) {
      message = '岗位库里已有内容相同的同 ID 岗位；已清理回收站里的重复副本，岗位库未改动。';
    } else if (data.on_conflict === 'keep_both' || (Array.isArray(data.url_conflicts) && data.url_conflicts.length)) {
      message = '已恢复到岗位库，并保留两份同链接岗位。';
    } else {
      message = '已恢复到岗位库。';
    }
    state.lastFeedback = { text: message, warnings: asList(data.warnings) };

    closeDialog();
    render();
    showToast(message);
  }

  async function performRestore(mode) {
    var d = state.dialog;
    if (!d || d.busy || !d.entry) return;
    if (mode !== 'abort' && mode !== 'keep_both') return;

    var entry = d.entry;
    var seq = d.seq;
    d.lastMode = mode;
    d.busy = true;
    setActionsBusy(true, mode);

    if (!state.token) {
      await loadToken();
      if (seq !== state.dialog.seq) return;
    }

    var response = null;
    var data = null;
    var networkError = null;
    try {
      var headers = { 'Content-Type': 'application/json' };
      if (state.token) headers['X-Jobkit-Token'] = state.token;
      response = await fetch('/api/jobs/restore', {
        method: 'POST',
        headers: headers,
        body: JSON.stringify({ id: entry.id, on_conflict: mode })
      });
      data = await readJson(response);
    } catch (err) {
      networkError = err;
    }

    if (seq !== state.dialog.seq) return;
    d.busy = false;

    if (networkError) {
      var detail = networkError && networkError.message ? networkError.message : String(networkError);
      showFailure(entry, null, 0, '网络请求失败：' + detail + '。请确认工作台仍在运行后再试；回收站条目没有变化。');
      return;
    }

    if (response && response.ok && data && data.ok === true) {
      onRestoreSuccess(entry, data);
      return;
    }

    var code = data && data.code ? String(data.code) : '';
    if (code === 'url_conflict' && mode === 'abort') {
      showKeepBoth(entry, data || {});
      return;
    }
    if (code === 'active_id_conflict') {
      showBlocked(entry, data || {});
      return;
    }
    if (code === 'forbidden') {
      state.token = '';
      loadToken();
    }

    var status = response && response.status ? response.status : 0;
    showFailure(entry, data, status, '恢复失败（HTTP ' + status + '）');

    if (code === 'not_trashed' || code === 'trash_not_found' || code === 'id_mismatch') {
      loadTrash();
    }
  }

  /* ---------- 事件 ---------- */

  function findEntry(id) {
    for (var i = 0; i < state.entries.length; i++) {
      if (asText(state.entries[i].id) === id) return state.entries[i];
    }
    return null;
  }

  function bindEvents() {
    var refreshBtn = $('#trash-refresh');
    if (refreshBtn) {
      refreshBtn.addEventListener('click', function () {
        if (state.loading) return;
        loadToken();
        loadTrash();
      });
    }

    var list = $('#trash-list');
    if (list) {
      list.addEventListener('click', function (ev) {
        var target = ev && ev.target;
        var btn = target && typeof target.closest === 'function'
          ? target.closest('[data-action="restore"]')
          : null;
        if (!btn || btn.disabled) return;
        var entry = findEntry(btn.getAttribute('data-id'));
        if (!entry || entry.corrupt === true) return;
        openConfirm(entry);
      });
    }

    var dlg = getDialog();
    if (dlg) {
      dlg.addEventListener('click', function (ev) {
        if (ev && ev.target === dlg && !state.dialog.busy) closeDialog();
      });
      dlg.addEventListener('cancel', function (ev) {
        if (state.dialog.busy && ev && typeof ev.preventDefault === 'function') ev.preventDefault();
      });
      dlg.addEventListener('close', function () {
        state.dialog.seq += 1;
        resetDialogState();
      });
    }

    var actions = $('#restore-dialog-actions');
    if (actions) {
      actions.addEventListener('click', function (ev) {
        var target = ev && ev.target;
        var btn = target && typeof target.closest === 'function' ? target.closest('[data-role]') : null;
        if (!btn || btn.disabled) return;
        var role = btn.getAttribute('data-role');
        if (role === 'cancel') {
          if (!state.dialog.busy) closeDialog();
        } else if (role === 'confirm') {
          performRestore(btn.getAttribute('data-mode') || 'abort');
        }
      });
    }
  }

  async function init() {
    bindEvents();
    loadToken();
    await loadTrash();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
