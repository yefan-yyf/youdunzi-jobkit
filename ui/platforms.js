/* 求职工作台 · 多平台只读采集页
 * 只调用本机 /api/*；不读 cookie、不写登录态、不自动登录、不点沟通/投递。
 * 所有从接口或网页来的文字都用 textContent 写入，不拼 innerHTML。
 */
(function () {
  'use strict';

  var API = '/api/platforms';
  var $ = function (id) { return document.getElementById(id); };

  var state = {
    ready: false,
    busy: '',
    fatal: '',
    token: '',
    platforms: [],
    cities: [],
    limits: { max_scrolls: 3, default_scrolls: 1, max_records: 80 },
    runs: [],
    tabs: [],
    tabsLoaded: false,
    tabsError: '',
    browserRunning: true,
    tabChoice: '',
    currentRun: null,
    selected: new Set()
  };

  /* ------------------------------ 基础工具 ------------------------------ */

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function setDisabled(id, disabled) {
    var node = $(id);
    if (node) node.disabled = !!disabled;
  }

  function setHidden(node, hidden) {
    if (node) node.hidden = !!hidden;
  }

  function showMsg(id, text, kind) {
    var node = $(id);
    if (!node) return;
    if (!text) {
      node.hidden = true;
      node.textContent = '';
      node.className = 'pf-msg';
      return;
    }
    node.className = 'pf-msg ' + (kind || 'info');
    node.textContent = String(text);
    node.hidden = false;
  }

  function hideMsg(id) {
    showMsg(id, '', 'info');
  }

  function showBoot(text) {
    var node = $('pf-boot');
    if (!node) return;
    node.className = 'pf-boot is-error';
    node.textContent = String(text);
    node.hidden = false;
  }

  function hideBoot() {
    var node = $('pf-boot');
    if (!node) return;
    node.hidden = true;
    node.textContent = '';
  }

  function describeError(err) {
    if (!err) return '操作没有成功，请稍后重试。';
    var msg = String(err.message || err || '').trim();
    if (!msg) msg = '操作没有成功，请稍后重试。';
    if (err.status === 404 && /not\s*found/i.test(msg)) {
      return '这个接口不存在（404）。如果这是第一次使用多平台采集，需要先把接口接入并重启本地服务。';
    }
    return msg;
  }

  function diagnosticText(err) {
    var diag = err && err.diagnostics;
    if (!diag || typeof diag !== 'object') return '';
    var page = diag.page && typeof diag.page === 'object' ? diag.page : {};
    var bits = [];
    if (page.url) bits.push('当前页面地址（原链接）：' + String(page.url).slice(0, 500));
    if (page.title) bits.push('页面标题：' + shorten(page.title, 120));
    var pageText = String(page.text || '').trim();
    if (pageText) bits.push('页面原文摘录（供你核对自己是否停在搜索结果列表）：\n' + pageText.slice(0, 1600));
    return bits.join('\n');
  }

  function fmtTime(value) {
    var d = new Date(value || '');
    if (!d || isNaN(d.getTime())) return value ? String(value) : '时间未知';
    var p = function (n) { return String(n).padStart(2, '0'); };
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate())
      + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  function shorten(value, n) {
    var s = String(value === undefined || value === null ? '' : value).replace(/\s+/g, ' ').trim();
    if (s.length <= n) return s;
    return s.slice(0, Math.max(1, n - 1)) + '…';
  }

  function toNumber(value, fallback) {
    var n = Number(value);
    return Number.isFinite(n) ? n : fallback;
  }

  /* ------------------------------ 接口请求 ------------------------------ */

  async function requestJson(path, options) {
    var opt = options || {};
    var headers = { 'Accept': 'application/json' };
    var init = { method: opt.method || 'GET', credentials: 'same-origin', headers: headers };
    if (state.token) headers['X-Jobkit-Token'] = state.token;
    if (opt.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opt.body);
    }

    var controller = null;
    var timer = null;
    var timeoutMs = toNumber(opt.timeoutMs, 30000);
    if (timeoutMs > 0 && typeof AbortController !== 'undefined') {
      controller = new AbortController();
      init.signal = controller.signal;
      timer = setTimeout(function () { controller.abort(); }, timeoutMs);
    }

    var res;
    try {
      res = await fetch(path, init);
    } catch (err) {
      if (err && err.name === 'AbortError') {
        throw new Error('请求超时了，请稍后重试（如果页面还在读取，不要重复点击）。');
      }
      throw new Error('连不上本地工作台服务，请确认服务还在运行后重试。');
    } finally {
      if (timer) clearTimeout(timer);
    }

    var text = '';
    try { text = await res.text(); } catch (err) { text = ''; }
    var data = null;
    if (text) {
      try { data = JSON.parse(text); } catch (err) { data = null; }
    }

    if (!res.ok) {
      var message = '';
      if (data && typeof data === 'object') {
        message = String(data.error || data.message || '').trim();
      }
      if (!message && res.status === 404) {
        message = '这个接口不存在（404）。如果这是第一次使用多平台采集，需要先把接口接入并重启本地服务。';
      } else if (!message) {
        message = '请求失败（HTTP ' + res.status + '）。';
      } else if (res.status === 404 && /^not\s*found$/i.test(message)) {
        message = '这个接口不存在（404）。如果这是第一次使用多平台采集，需要先把接口接入并重启本地服务。';
      }
      var httpErr = new Error(message);
      httpErr.status = res.status;
      httpErr.diagnostics = data && typeof data === 'object' ? data.diagnostics : null;
      throw httpErr;
    }

    if (!data || typeof data !== 'object') {
      throw new Error('多平台接口还没有接好：返回的不是 JSON（或服务还没重启）。');
    }
    if (data.ok === false) {
      var apiErr = new Error(String(data.error || data.message || '接口没有成功完成这次操作。'));
      apiErr.status = toNumber(data.status, 400);
      apiErr.diagnostics = data.diagnostics || null;
      throw apiErr;
    }
    return data;
  }

  /* ------------------------------ 平台 / 标签页 ------------------------------ */

  function platformByKey(key) {
    var k = String(key || '');
    for (var i = 0; i < state.platforms.length; i += 1) {
      if (String(state.platforms[i].key) === k) return state.platforms[i];
    }
    return null;
  }

  function currentPlatform() {
    var sel = $('pf-platform');
    return sel ? platformByKey(sel.value) : null;
  }

  function platformDomains(p) {
    if (!p || !Array.isArray(p.domains)) return [];
    return p.domains.map(function (d) { return String(d || '').toLowerCase().replace(/^\.+/, ''); })
      .filter(function (d) { return !!d; });
  }

  function hostAllowed(url, domains) {
    if (!domains || !domains.length) return false;
    var u;
    try { u = new URL(String(url || ''), window.location.origin); } catch (err) { return false; }
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return false;
    var host = String(u.hostname || '').toLowerCase();
    for (var i = 0; i < domains.length; i += 1) {
      var d = domains[i];
      if (host === d || (host.length > d.length && host.slice(-d.length - 1) === '.' + d)) return true;
    }
    return false;
  }

  function safeHref(url, platformKey) {
    var p = platformByKey(platformKey);
    if (!p || !hostAllowed(url, platformDomains(p))) return '';
    try { return new URL(String(url)).href; } catch (err) { return ''; }
  }

  function tabMatches(tab, p) {
    if (!tab || !p) return false;
    return hostAllowed(tab.url, platformDomains(p));
  }

  function matchingTabs(p) {
    if (!p) return [];
    return state.tabs.filter(function (t) { return tabMatches(t, p); });
  }

  function tabLabel(tab) {
    var host = '';
    try { host = new URL(String(tab.url || '')).hostname; } catch (err) { host = ''; }
    var title = shorten(tab.title || '（无标题）', 48);
    return title + (host ? ' · ' + host : '');
  }

  function addOption(select, value, label, selected) {
    var o = document.createElement('option');
    o.value = String(value);
    o.textContent = String(label);
    if (selected) o.selected = true;
    select.appendChild(o);
    return o;
  }

  function updatePlatformNote() {
    var node = $('pf-platform-note');
    if (!node) return;
    var p = currentPlatform();
    if (!p) {
      node.textContent = '平台配置从本地 API 读取。';
      return;
    }
    var parts = [];
    if (p.note) parts.push(String(p.note));
    var cities = Array.isArray(p.supported_cities) ? p.supported_cities : [];
    if (cities.length) parts.push('已收录城市：' + cities.join('、'));
    else parts.push('城市会拼进关键词');
    node.textContent = parts.join(' · ');
  }

  function updateTabHint(matchesCount) {
    var node = $('pf-tab-hint');
    if (!node) return;
    if (state.tabsError) {
      node.textContent = '标签页读取失败：' + state.tabsError + ' 可以点「刷新标签页」重试。';
      node.classList.add('is-error');
      return;
    }
    node.classList.remove('is-error');
    if (!state.tabsLoaded) {
      node.textContent = '正在读取受控 Chrome 的标签页…';
      return;
    }
    var p = currentPlatform();
    if (!state.browserRunning) {
      node.textContent = '受控 Chrome 还没启动或调试端口连不上。先点「打开搜索结果页」，或在「招聘平台登录」里启动受控浏览器。';
      return;
    }
    if (!p) {
      node.textContent = '先选择招聘平台。';
      return;
    }
    if (!matchesCount) {
      node.textContent = '没有发现' + p.name + '的标签页。先在受控 Chrome 里打开并登录' + p.name
        + '搜索结果列表页，再点「刷新标签页」。';
      return;
    }
    node.textContent = '找到 ' + matchesCount + ' 个' + p.name + '标签页。选一个，或让系统按平台自动匹配第一个；读取只用当前页。';
  }

  function renderTabOptions(preferredId) {
    var select = $('pf-tab');
    if (!select) return;
    var p = currentPlatform();
    var tabs = matchingTabs(p);
    var wanted = preferredId !== undefined && preferredId !== null
      ? String(preferredId) : String(state.tabChoice || '');
    var keep = '';
    if (wanted && tabs.some(function (t) { return String(t.id) === wanted; })) keep = wanted;
    state.tabChoice = keep;

    select.textContent = '';
    addOption(select, '', '自动：按所选平台匹配第一个标签页', !keep);
    tabs.forEach(function (t) {
      addOption(select, t.id, tabLabel(t), keep === String(t.id));
    });
    select.value = keep;
    updateTabHint(tabs.length);
  }

  async function fetchTabs(preferredId) {
    try {
      var data = await requestJson('/api/browser', { timeoutMs: 10000 });
      state.browserRunning = data.running !== false;
      var rawTabs = Array.isArray(data.tabs) ? data.tabs : [];
      state.tabs = rawTabs.filter(function (t) {
        return t && typeof t === 'object' && t.id && t.url;
      }).map(function (t) {
        return { id: String(t.id), title: String(t.title || ''), url: String(t.url) };
      });
      state.tabsError = '';
      state.tabsLoaded = true;
    } catch (err) {
      state.tabs = [];
      state.tabsLoaded = true;
      state.tabsError = describeError(err);
      state.browserRunning = true;
    }
    renderTabOptions(preferredId);
  }

  /* ------------------------------ 预览 / 选择 ------------------------------ */

  function currentRecords() {
    var run = state.currentRun;
    if (!run || !Array.isArray(run.records)) return [];
    return run.records.filter(function (r) { return r && typeof r === 'object'; });
  }

  function appendUrlRef(parent, rawUrl, label, platformKey) {
    var url = String(rawUrl || '').trim();
    if (!url) return;
    var href = safeHref(url, platformKey);
    var wrap = document.createElement('span');
    if (href) {
      var a = document.createElement('a');
      a.href = href;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.textContent = label;
      wrap.appendChild(a);
    } else {
      wrap.appendChild(document.createTextNode(label + '（地址需核实，未自动打开）：'));
      wrap.appendChild(el('code', '', shorten(url, 500)));
    }
    parent.appendChild(wrap);
  }

  function buildRecord(rec, index, run) {
    var platformKey = String(rec.platform || run.platform || '');
    var title = String(rec.title || '未命名岗位');
    var href = safeHref(rec.url, platformKey);

    var li = el('li', 'pf-record' + (rec.job_id ? ' is-imported' : ''));
    li.setAttribute('data-record-id', String(rec.id || ''));

    var checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.className = 'pf-rec-check';
    checkbox.setAttribute('data-record-id', String(rec.id || ''));
    checkbox.setAttribute('data-imported', rec.job_id ? '1' : '0');
    var recordId = String(rec.id || '');
    checkbox.setAttribute('aria-label', '选择岗位：' + title);
    checkbox.checked = !!recordId && state.selected.has(recordId);
    checkbox.disabled = !recordId || !!rec.job_id || !state.ready || !!state.busy;
    checkbox.addEventListener('change', function () {
      if (!recordId || rec.job_id) return;
      if (checkbox.checked) state.selected.add(recordId);
      else state.selected.delete(recordId);
      updateSelectionUI();
    });
    li.appendChild(checkbox);

    var main = el('div', 'pf-rec-main');

    var top = el('div', 'pf-rec-top');
    var titleNode = el('h3', 'pf-rec-title');
    if (href) {
      var a = document.createElement('a');
      a.href = href;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.textContent = title;
      a.title = '在新标签页打开原始岗位链接（由你手动点击）';
      titleNode.appendChild(a);
    } else {
      titleNode.textContent = title;
    }
    top.appendChild(titleNode);

    var badges = el('div', 'pf-rec-badges');
    if (rec.job_id) badges.appendChild(el('span', 'pf-badge pf-badge-ok', '已入库'));
    if (!rec.url) badges.appendChild(el('span', 'pf-badge pf-badge-warn', '缺原链接'));
    else if (!href) badges.appendChild(el('span', 'pf-badge pf-badge-warn', '链接需核实'));
    if (badges.childNodes.length) top.appendChild(badges);
    main.appendChild(top);

    var sub = el('div', 'pf-rec-sub');
    sub.appendChild(el('span', 'pf-company', rec.company || '公司未识别'));
    if (rec.location) sub.appendChild(el('span', 'pf-meta-item', rec.location));
    if (rec.salary) sub.appendChild(el('span', 'pf-pay', rec.salary));
    if (rec.experience) sub.appendChild(el('span', 'pf-meta-item', rec.experience));
    if (rec.degree) sub.appendChild(el('span', 'pf-meta-item', rec.degree));
    main.appendChild(sub);

    var tags = Array.isArray(rec.tags) ? rec.tags.map(function (t) { return String(t || '').trim(); })
      .filter(Boolean) : [];
    if (tags.length) {
      var tagBox = el('div', 'pf-tags');
      tags.slice(0, 12).forEach(function (t) { tagBox.appendChild(el('span', 'pf-tag', t)); });
      main.appendChild(tagBox);
    }

    if (rec.summary) {
      var summary = el('p', 'pf-summary', shorten(rec.summary, 600));
      main.appendChild(summary);
    }

    if (rec.raw_text) {
      var raw = document.createElement('details');
      raw.className = 'pf-raw';
      var rawSummary = document.createElement('summary');
      rawSummary.textContent = '查看原文摘录（' + String(rec.raw_text).length + ' 字），对照有没有识别错';
      raw.appendChild(rawSummary);
      var pre = el('pre', 'pf-raw-text', String(rec.raw_text).slice(0, 2000));
      raw.appendChild(pre);
      main.appendChild(raw);
    }

    var links = el('div', 'pf-rec-links');
    var source = rec.source || run.source || run.platform_name || run.platform || '未记录';
    links.appendChild(el('span', '', '来源：' + source));
    if (rec.url) appendUrlRef(links, rec.url, '打开原始链接', platformKey);
    if (rec.raw_url && rec.raw_url !== rec.url) {
      appendUrlRef(links, rec.raw_url, '未规范化原链接', platformKey);
    }
    var also = Array.isArray(rec.also_urls) ? rec.also_urls : [];
    also.forEach(function (u, i) {
      if (u && u !== rec.url) appendUrlRef(links, u, '另一个链接 ' + (i + 1), platformKey);
    });
    if (rec.job_id) links.appendChild(el('span', '', '岗位库 ID：' + rec.job_id));
    main.appendChild(links);

    li.appendChild(main);
    return li;
  }

  function summarizeRun(run) {
    var records = run && Array.isArray(run.records) ? run.records : [];
    var imported = 0;
    records.forEach(function (r) { if (r && r.job_id) imported += 1; });
    return {
      id: String((run && run.id) || ''),
      platform: String((run && run.platform) || ''),
      platform_name: String((run && run.platform_name) || ''),
      keyword: String((run && run.keyword) || ''),
      city: String((run && run.city) || ''),
      created_at: String((run && run.created_at) || ''),
      updated_at: String((run && run.updated_at) || ''),
      count: records.length,
      imported_count: imported,
      page_url: String((run && run.page_url) || ''),
      page_title: String((run && run.page_title) || ''),
      note: String((run && run.note) || '')
    };
  }

  function upsertRunSummary(run) {
    var summary = summarizeRun(run);
    if (!summary.id) return;
    state.runs = [summary].concat(state.runs.filter(function (r) {
      return String(r.id) !== summary.id;
    }));
    state.runs.sort(function (a, b) {
      var ca = String(a.created_at || ''), cb = String(b.created_at || '');
      if (ca === cb) return String(b.id).localeCompare(String(a.id));
      return cb.localeCompare(ca);
    });
    if (state.runs.length > 30) state.runs = state.runs.slice(0, 30);
  }

  function renderPreview() {
    var card = $('pf-preview-card');
    var list = $('pf-records');
    var title = $('pf-run-title');
    var meta = $('pf-run-meta');
    var note = $('pf-run-note');
    if (!card || !list) return;

    var run = state.currentRun;
    if (!run || !Array.isArray(run.records)) {
      card.hidden = true;
      list.textContent = '';
      if (title) title.textContent = '';
      if (meta) meta.textContent = '';
      if (note) { note.hidden = true; note.textContent = ''; }
      updateSelectionUI();
      return;
    }

    var records = currentRecords();
    var validIds = new Set(records.filter(function (r) { return r.id && !r.job_id; })
      .map(function (r) { return String(r.id); }));
    state.selected = new Set(Array.from(state.selected).filter(function (id) { return validIds.has(id); }));

    card.hidden = false;
    if (title) {
      var p = platformByKey(run.platform);
      var name = run.platform_name || (p && p.name) || run.source || '招聘平台';
      var bits = [name];
      if (run.keyword) bits.push(String(run.keyword));
      if (run.city) bits.push(String(run.city));
      title.textContent = bits.join(' · ');
    }
    if (meta) {
      var imported = records.filter(function (r) { return r.job_id; }).length;
      var metaBits = ['共 ' + records.length + ' 条', '已入库 ' + imported + ' 条',
        '读取于 ' + fmtTime(run.created_at)];
      if (toNumber(run.scrolls, 0) > 0) metaBits.push('向下滚动 ' + toNumber(run.scrolls, 0) + ' 次');
      if (run.page_title) metaBits.push('当前页：' + shorten(run.page_title, 70));
      meta.textContent = metaBits.join(' · ');
    }
    if (note) {
      if (run.note) { note.textContent = String(run.note); note.hidden = false; }
      else { note.textContent = ''; note.hidden = true; }
    }

    list.textContent = '';
    var frag = document.createDocumentFragment();
    records.forEach(function (rec, i) { frag.appendChild(buildRecord(rec, i, run)); });
    list.appendChild(frag);
    updateSelectionUI();
  }

  function updateSelectionUI() {
    var records = currentRecords();
    var selectable = records.filter(function (r) { return r && r.id && !r.job_id; });
    var selectedCount = 0;
    var selectableIds = new Set();
    selectable.forEach(function (r) { selectableIds.add(String(r.id)); });
    state.selected.forEach(function (id) { if (selectableIds.has(String(id))) selectedCount += 1; });

    var all = $('pf-select-all');
    if (all) {
      all.checked = selectable.length > 0 && selectedCount === selectable.length;
      all.indeterminate = selectedCount > 0 && selectedCount < selectable.length;
      all.disabled = !!state.busy || !state.ready || selectable.length === 0;
    }

    var boxes = document.querySelectorAll('#pf-records .pf-rec-check');
    for (var i = 0; i < boxes.length; i += 1) {
      var box = boxes[i];
      var rid = box.getAttribute('data-record-id') || '';
      box.checked = !!rid && state.selected.has(rid);
      box.disabled = !!state.busy || !state.ready
        || box.getAttribute('data-imported') === '1' || !rid;
    }

    var imported = records.filter(function (r) { return r && r.job_id; }).length;
    var importBtn = $('pf-import');
    if (importBtn) importBtn.disabled = !!state.busy || !state.ready || selectedCount === 0;
    var hint = $('pf-import-hint');
    if (hint) {
      if (!records.length) hint.textContent = '这次采集没有可预览的岗位。';
      else if (!selectable.length) hint.textContent = '这次采集的岗位都已经保存到岗位库了。';
      else if (!selectedCount) hint.textContent = '先勾选要保存的岗位。';
      else {
        hint.textContent = '已选 ' + selectedCount + ' 条，点按钮后才写入岗位库'
          + (imported ? '（本次采集已入库 ' + imported + ' 条）' : '') + '。';
      }
    }
  }

  function syncUI() {
    var blocked = !!state.busy || !state.ready;
    ['pf-platform', 'pf-keyword', 'pf-city', 'pf-scrolls', 'pf-open', 'pf-collect', 'pf-refresh-tabs']
      .forEach(function (id) { setDisabled(id, blocked); });
    var buttons = document.querySelectorAll('#pf-runs button[data-run-view], #pf-runs button[data-run-del]');
    for (var i = 0; i < buttons.length; i += 1) buttons[i].disabled = blocked;
    updateSelectionUI();
  }

  function renderHistory() {
    var list = $('pf-runs');
    if (!list) return;
    list.textContent = '';
    if (!state.runs.length) {
      var empty = el('li', 'pf-empty', '还没有读到采集记录。');
      list.appendChild(empty);
      return;
    }
    var frag = document.createDocumentFragment();
    state.runs.forEach(function (run) {
      if (!run || !run.id) return;
      var id = String(run.id);
      var p = platformByKey(run.platform);
      var name = run.platform_name || (p && p.name) || '招聘平台';
      var bits = [name];
      if (run.keyword) bits.push(String(run.keyword));
      if (run.city) bits.push(String(run.city));

      var item = el('li', 'pf-run-item');
      item.setAttribute('data-run-id', id);
      var info = el('div');
      info.appendChild(el('div', 'pf-run-name', bits.join(' · ')));
      var count = toNumber(run.count, 0);
      var imported = toNumber(run.imported_count, 0);
      info.appendChild(el('div', 'pf-run-small',
        count + ' 条 · 已入库 ' + imported + ' 条 · ' + fmtTime(run.created_at)));
      item.appendChild(info);

      var actions = el('div', 'pf-run-actions');
      var view = el('button', 'btn btn-small', '查看');
      view.type = 'button';
      view.setAttribute('data-run-view', id);
      view.disabled = !!state.busy || !state.ready;
      actions.appendChild(view);
      var del = el('button', 'btn btn-small pf-run-del', '删除');
      del.type = 'button';
      del.setAttribute('data-run-del', id);
      del.disabled = !!state.busy || !state.ready;
      actions.appendChild(del);
      item.appendChild(actions);
      frag.appendChild(item);
    });
    list.appendChild(frag);
  }

  /* ------------------------------ 元数据 / 操作 ------------------------------ */

  function renderPlatformOptions() {
    var select = $('pf-platform');
    if (!select) return;
    var previous = select.value;
    select.textContent = '';
    state.platforms.forEach(function (p) {
      addOption(select, p.key, p.name || p.key, String(p.key) === previous);
    });
    var exists = state.platforms.some(function (p) { return String(p.key) === previous; });
    if (exists) select.value = previous;
    else if (state.platforms.length) select.value = String(state.platforms[0].key);
    updatePlatformNote();
  }

  function renderCityList() {
    var dl = $('pf-city-list');
    if (!dl) return;
    dl.textContent = '';
    state.cities.forEach(function (city) {
      if (typeof city !== 'string' || !city) return;
      var o = document.createElement('option');
      o.value = city;
      dl.appendChild(o);
    });
  }

  function renderScrollOptions() {
    var select = $('pf-scrolls');
    if (!select) return;
    var previous = select.value;
    var max = Math.floor(toNumber(state.limits.max_scrolls, 3));
    if (max < 0) max = 0;
    if (max > 6) max = 6;
    var def = Math.floor(toNumber(state.limits.default_scrolls, 1));
    if (def < 0) def = 0;
    if (def > max) def = max;

    select.textContent = '';
    addOption(select, '0', '不滚动（只读当前屏）');
    for (var i = 1; i <= max; i += 1) addOption(select, String(i), '滚动 ' + i + ' 次');
    var wanted = previous;
    if (!wanted || !Array.prototype.some.call(select.options, function (o) { return o.value === wanted; })) {
      wanted = String(def);
    }
    select.value = wanted;
  }

  async function loadMeta() {
    var cfg = await requestJson('/api/config', { timeoutMs: 10000 });
    if (!cfg || typeof cfg.capture_token !== 'string' || !cfg.capture_token) {
      throw new Error('没有读到本地访问令牌（/api/config 的 capture_token 为空）。请刷新页面重试。');
    }
    state.token = cfg.capture_token;

    var payload = await requestJson(API, { timeoutMs: 15000 });
    var platforms = Array.isArray(payload.platforms) ? payload.platforms.filter(function (p) {
      return p && typeof p === 'object' && p.key && p.name;
    }) : [];
    if (!platforms.length) {
      throw new Error('多平台接口没有返回平台清单（/api/platforms）。请确认已经接入多平台采集接口并重启服务。');
    }
    state.platforms = platforms;
    state.cities = Array.isArray(payload.cities)
      ? payload.cities.filter(function (c) { return typeof c === 'string' && c; }) : [];
    state.limits = Object.assign({ max_scrolls: 3, default_scrolls: 1, max_records: 80 },
      (payload.limits && typeof payload.limits === 'object') ? payload.limits : {});
    state.runs = Array.isArray(payload.runs) ? payload.runs.filter(function (r) {
      return r && typeof r === 'object' && r.id;
    }) : [];

    renderPlatformOptions();
    renderCityList();
    renderScrollOptions();
    renderHistory();
  }

  async function runAction(part, messageId, task) {
    if (state.busy) return;
    state.busy = part;
    hideMsg(messageId);
    syncUI();
    try {
      await task();
    } catch (err) {
      var reviewText = diagnosticText(err);
      showMsg(messageId, describeError(err) + (reviewText ? '\n\n' + reviewText : ''), 'error');
    } finally {
      state.busy = '';
      syncUI();
    }
  }

  async function loadRun(runId) {
    var data = await requestJson(API + '/run?id=' + encodeURIComponent(runId), { timeoutMs: 20000 });
    var run = data && data.run ? data.run : data;
    if (!run || typeof run !== 'object' || !Array.isArray(run.records)) {
      throw new Error('采集记录格式不完整，可能已经损坏。');
    }
    return run;
  }

  function takeRun(run) {
    state.currentRun = run;
    state.selected = new Set();
    renderPreview();
    upsertRunSummary(run);
    renderHistory();
    syncUI();
  }

  /* ------------------------------ 事件处理 ------------------------------ */

  async function onOpenSubmit(ev) {
    ev.preventDefault();
    if (state.busy) return;
    if (!state.ready) {
      showMsg('pf-open-msg', '页面还没准备好。请等页面加载完，或刷新本页后再试。', 'error');
      return;
    }
    var platformSel = $('pf-platform');
    var keywordInput = $('pf-keyword');
    var cityInput = $('pf-city');
    var platform = platformSel ? platformSel.value : '';
    var keyword = keywordInput ? String(keywordInput.value || '').trim() : '';
    var city = cityInput ? String(cityInput.value || '').trim() : '';
    if (!platformByKey(platform)) {
      showMsg('pf-open-msg', '先选择一个招聘平台。', 'error');
      return;
    }
    if (!keyword) {
      showMsg('pf-open-msg', '先填一个搜索关键词（一次一个）。', 'error');
      if (keywordInput) keywordInput.focus();
      return;
    }

    await runAction('open', 'pf-open-msg', async function () {
      showMsg('pf-open-msg', '正在受控 Chrome 里打开搜索结果页…', 'info');
      var data = await requestJson(API + '/open', {
        method: 'POST', timeoutMs: 45000,
        body: { platform: platform, keyword: keyword, city: city, token: state.token }
      });
      var tabId = data && data.tab && data.tab.id ? String(data.tab.id) : '';
      var p = platformByKey(platform) || { name: platform };
      var label = [p.name, keyword, city].filter(Boolean).join(' · ');
      showMsg('pf-open-msg', '已在受控 Chrome 打开 ' + label
        + ' 的搜索结果页。请在 Chrome 里自己登录/完成验证码，确认停在结果列表页后，回到本页点「读取当前页」。', 'ok');
      await fetchTabs(tabId || '');
    });
  }

  async function onCollectClick() {
    if (!state.ready || state.busy) return;
    var platformSel = $('pf-platform');
    var keywordInput = $('pf-keyword');
    var cityInput = $('pf-city');
    var tabSel = $('pf-tab');
    var scrollSel = $('pf-scrolls');
    var platform = platformSel ? platformSel.value : '';
    var keyword = keywordInput ? String(keywordInput.value || '').trim() : '';
    var city = cityInput ? String(cityInput.value || '').trim() : '';
    var tabId = tabSel ? String(tabSel.value || '') : '';
    var scrolls = toNumber(scrollSel && scrollSel.value, 1);
    if (scrolls < 0 || scrolls > 6) scrolls = 1;
    if (!platformByKey(platform)) {
      showMsg('pf-collect-msg', '先选择一个招聘平台。', 'error');
      return;
    }
    if (!keyword) {
      showMsg('pf-collect-msg', '先在 STEP 01 填搜索关键词，让页面知道你在找什么（只用于这次记录）。', 'error');
      if (keywordInput) keywordInput.focus();
      return;
    }

    await runAction('collect', 'pf-collect-msg', async function () {
      showMsg('pf-collect-msg', '正在读取当前页：只读列表文字，最多向下滚动 ' + scrolls
        + ' 次。请不要切换或关闭那个标签页。', 'info');
      var data = await requestJson(API + '/collect', {
        method: 'POST', timeoutMs: 150000,
        body: {
          platform: platform, tab_id: tabId, keyword: keyword, city: city,
          scrolls: scrolls, token: state.token
        }
      });
      var run = data && data.run ? data.run : data;
      if (!run || typeof run !== 'object' || !Array.isArray(run.records) || !run.records.length) {
        throw new Error('接口没有返回可预览的采集记录，请稍后重试。');
      }
      takeRun(run);
      showMsg('pf-collect-msg', '读到 ' + run.records.length
        + ' 条岗位候选（已自动去重）。请检查下面的预览，勾选后再保存。', 'ok');
      var card = $('pf-preview-card');
      if (card && typeof card.scrollIntoView === 'function') card.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  }

  async function onImportClick() {
    if (!state.ready || state.busy) return;
    var run = state.currentRun;
    if (!run || !run.id) {
      showMsg('pf-import-msg', '先读取当前页并检查预览，再勾选保存。', 'error');
      return;
    }
    var ids = Array.from(state.selected);
    if (!ids.length) {
      showMsg('pf-import-msg', '先勾选要保存的岗位。', 'error');
      return;
    }

    await runAction('import', 'pf-import-msg', async function () {
      showMsg('pf-import-msg', '正在把选中的 ' + ids.length + ' 条保存到岗位库…', 'info');
      var data = await requestJson(API + '/import', {
        method: 'POST', timeoutMs: 60000,
        body: { run_id: String(run.id), ids: ids, token: state.token }
      });
      var added = toNumber(data.added, 0);
      var existed = toNumber(data.existed, 0);
      var updated = data.run && data.run.id ? data.run : null;
      if (updated && updated.id === run.id) {
        state.currentRun = updated;
        state.selected = new Set();
        renderPreview();
        upsertRunSummary(updated);
        renderHistory();
        syncUI();
      } else {
        // 兼容 handler 只回 {added, existed} 的情况：再取一次完整 run，让「已入库」标记能显示。
        try {
          var fresh = await loadRun(run.id);
          takeRun(fresh);
        } catch (err) {
          state.selected = new Set();
          updateSelectionUI();
        }
      }
      showMsg('pf-import-msg', '已保存到岗位库：新增 ' + added + ' 条，已存在 ' + existed
        + ' 条。岗位库里的 JD 仍是列表摘要，需要时再逐条补全。', 'ok');
    });
  }

  async function onViewRun(runId) {
    if (!state.ready || state.busy) return;
    await runAction('view', 'pf-history-msg', async function () {
      showMsg('pf-history-msg', '正在读取这次采集记录…', 'info');
      var run = await loadRun(runId);
      takeRun(run);
      hideMsg('pf-history-msg');
      var card = $('pf-preview-card');
      if (card && typeof card.scrollIntoView === 'function') card.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  }

  async function onDeleteRun(runId) {
    if (!state.ready || state.busy) return;
    var confirmed = false;
    try {
      confirmed = window.confirm('删除这次采集预览？\n只会删除 data/platform_runs/ 里的这次采集记录；已经保存到岗位库的岗位不受影响。');
    } catch (err) { confirmed = false; }
    if (!confirmed) return;

    await runAction('delete', 'pf-history-msg', async function () {
      showMsg('pf-history-msg', '正在删除这次采集预览…', 'info');
      var data = await requestJson(API + '/delete', {
        method: 'POST', timeoutMs: 20000,
        body: { run_id: String(runId), token: state.token }
      });
      var deleted = !(data && data.deleted === false);
      state.runs = state.runs.filter(function (r) { return String(r.id) !== String(runId); });
      if (state.currentRun && String(state.currentRun.id) === String(runId)) {
        state.currentRun = null;
        state.selected = new Set();
        renderPreview();
      }
      renderHistory();
      syncUI();
      showMsg('pf-history-msg', deleted ? '已删除这次采集预览。岗位库里的岗位不受影响。'
        : '这条采集预览已经不存在（可能刚被删除）。', deleted ? 'ok' : 'warn');
    });
  }

  function onHistoryClick(ev) {
    var target = ev.target && typeof ev.target.closest === 'function' ? ev.target.closest('button') : null;
    if (!target) return;
    var viewId = target.getAttribute('data-run-view');
    var delId = target.getAttribute('data-run-del');
    if (viewId) onViewRun(viewId);
    else if (delId) onDeleteRun(delId);
  }

  function bindEvents() {
    var form = $('pf-search-form');
    if (form) form.addEventListener('submit', onOpenSubmit);

    var platformSel = $('pf-platform');
    if (platformSel) platformSel.addEventListener('change', function () {
      updatePlatformNote();
      state.tabChoice = '';
      renderTabOptions('');
      syncUI();
    });

    var tabSel = $('pf-tab');
    if (tabSel) tabSel.addEventListener('change', function () {
      state.tabChoice = tabSel.value ? String(tabSel.value) : '';
    });

    var refresh = $('pf-refresh-tabs');
    if (refresh) refresh.addEventListener('click', function () {
      if (!state.ready || state.busy) return;
      runAction('tabs', 'pf-collect-msg', async function () {
        await fetchTabs();
        if (state.tabsError) throw new Error('标签页刷新失败：' + state.tabsError);
        var p = currentPlatform();
        var n = matchingTabs(p).length;
        showMsg('pf-collect-msg', '标签页已刷新：找到 ' + n + ' 个' + (p ? p.name : '') + '标签页。',
          n ? 'ok' : 'warn');
      });
    });

    var collect = $('pf-collect');
    if (collect) collect.addEventListener('click', onCollectClick);

    var selectAll = $('pf-select-all');
    if (selectAll) selectAll.addEventListener('change', function () {
      var records = currentRecords();
      var ids = records.filter(function (r) { return r && r.id && !r.job_id; })
        .map(function (r) { return String(r.id); });
      if (selectAll.checked) ids.forEach(function (id) { state.selected.add(id); });
      else ids.forEach(function (id) { state.selected.delete(id); });
      updateSelectionUI();
    });

    var importBtn = $('pf-import');
    if (importBtn) importBtn.addEventListener('click', onImportClick);

    var runs = $('pf-runs');
    if (runs) runs.addEventListener('click', onHistoryClick);
  }

  /* ------------------------------ 启动 ------------------------------ */

  async function init() {
    try {
      bindEvents();
      syncUI();
      await loadMeta();
      await fetchTabs();
      state.ready = true;
      state.fatal = '';
      hideBoot();
      syncUI();
    } catch (err) {
      state.ready = false;
      var detail = describeError(err);
      var hint = err && err.status === 404
        ? '可能还没接入多平台采集接口（GET /api/platforms）。请确认已按 README「多平台」配置并重启本地服务。'
        : '请刷新重试；如果刚接入多平台功能，请确认已重启本地服务。';
      showBoot('多平台采集页暂时用不了：' + detail + '\n' + hint + '\n本页不会读取或改动岗位库。');
      syncUI();
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { void init(); }, { once: true });
  } else {
    void init();
  }
})();
