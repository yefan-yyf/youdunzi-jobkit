/* 求职工作台 · 招聘平台登录页（受控浏览器，无依赖） */
(function () {
  'use strict';

  const $ = (sel) => document.querySelector(sel);
  let token = '';
  let linkedJob = null;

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

  function authHeaders() {
    return { 'Content-Type': 'application/json', 'X-Jobkit-Token': token || '' };
  }

  async function api(path, options) {
    const res = await fetch(path, options || {});
    let data = null;
    try { data = await res.json(); } catch (err) { /* ignore */ }
    if (!res.ok || !data || !data.ok) {
      const err = new Error((data && data.error) || ('请求失败（HTTP ' + res.status + '）'));
      // 保留后端安全确认字段：只有标准启动失败且明确 can_retry_compat 时才显示兼容模式入口。
      err.status = res.status;
      err.code = (data && data.code) || '';
      err.data = data || null;
      err.canRetryCompat = !!(data && data.can_retry_compat === true);
      throw err;
    }
    return data;
  }

  function showCompatPrompt(message) {
    const box = $('#browser-compat');
    const detail = $('#browser-compat-detail');
    if (!box) return;
    if (detail) {
      // 后端错误可能已带「标准模式启动失败」等多句诊断；保留原文，不再重复加前缀。
      const reason = String(message || '未知错误').replace(/[。\s]+$/, '');
      detail.innerHTML = esc(reason) +
        '。兼容模式会加 <code>--no-sandbox</code> 参数，降低 Chrome 的沙箱隔离；' +
        '只在你确认后本次重试一次，失败不会自动重试。';
    }
    box.hidden = false;
  }

  function hideCompatPrompt() {
    const box = $('#browser-compat');
    if (box) box.hidden = true;
  }

  function renderSandboxWarning(data) {
    const warn = $('#browser-sandbox-warn');
    if (!warn) return;
    const disabled = !!(data && (data.launch_mode === 'no-sandbox' || data.sandbox_disabled === true));
    warn.hidden = !disabled;
    if (disabled) {
      warn.innerHTML = '<strong>兼容模式运行中：已禁用沙箱（--no-sandbox）。</strong>' +
        '仅本次启动生效；用完请关闭受控 Chrome，下次启动仍先尝试标准模式。';
    }
  }

  function renderTabs(tabs) {
    const list = $('#tab-list');
    const count = $('#tab-count');
    count.textContent = tabs.length ? tabs.length + ' 个' : '';
    if (!tabs.length) {
      list.innerHTML = '<div class="placeholder">还没有外部标签页。<br>在受控 Chrome 里登录并打开一个岗位页或申请页，再点「刷新标签页」。</div>';
      return;
    }
    list.innerHTML = tabs.map((t) =>
      '<article class="browser-tab">' +
        '<div class="browser-tab-main">' +
          '<div class="browser-tab-title">' + esc(t.title || '（无标题）') + '</div>' +
          '<div class="browser-tab-url">' + esc(t.url) + '</div>' +
        '</div>' +
        '<button class="btn btn-small btn-primary" type="button" data-capture="' + esc(t.id) + '">读 JD 入库</button>' +
      '</article>').join('');
    Array.prototype.forEach.call(list.querySelectorAll('button[data-capture]'), (btn) => {
      btn.addEventListener('click', () => captureTab(btn.dataset.capture, btn));
    });
  }

  function siteHost(url) {
    try { return new URL(url).hostname.replace(/^www\./, ''); } catch (err) { return ''; }
  }

  function renderSites(sites, tabs) {
    const host = $('#browser-sites');
    if (!host) return;
    if (!sites || !sites.length) {
      host.innerHTML = '<div class="placeholder">还没有配置登录入口。可以在 <code>profile/browser_sites.json</code> 里添加。</div>';
      return;
    }
    const opened = {};
    (tabs || []).forEach((t) => {
      const h = siteHost(t.url || '');
      if (h) opened[h] = true;
    });
    host.innerHTML = sites.map((site) => {
      const isOpen = !!opened[siteHost(site.url)];
      return '<article class="browser-site' + (isOpen ? ' is-open' : '') + '">' +
        '<div class="browser-site-top"><strong>' + esc(site.name) + '</strong>' +
          '<span class="browser-site-flag">' + (isOpen ? '标签页已打开' : '未打开') + '</span></div>' +
        (site.note ? '<p class="note">' + esc(site.note) + '</p>' : '') +
        '<button class="btn btn-small" type="button" data-open-site="' + esc(site.url) + '">打开并登录</button>' +
      '</article>';
    }).join('');
    Array.prototype.forEach.call(host.querySelectorAll('button[data-open-site]'), (btn) => {
      btn.addEventListener('click', () => openSite(btn.dataset.openSite, btn));
    });
  }

  async function openSite(url, btn) {
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = '正在打开…';
    try {
      await api('/api/browser/open', {
        method: 'POST',
        headers: authHeaders(),
        body: JSON.stringify({ url: url }),
      });
      toast('已新开标签页。请在受控 Chrome 里自己登录', 3500);
      await refreshStatus();
      setTimeout(refreshStatus, 1200);
    } catch (err) {
      toast('打开失败：' + (err.message || err), 4000);
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  }

  async function refreshStatus() {
    const status = $('#browser-status');
    const hint = $('#browser-hint');
    if (!status || !hint) return;
    try {
      const data = await api('/api/browser');
      renderSandboxWarning(data);
      if (!data.running) {
        status.textContent = '没启动';
        hint.textContent = data.note || '点右上角「启动受控浏览器」。首次会打开一个专用的 Chrome 窗口；里面的登录状态会保留在本机。';
        renderTabs([]);
        renderSites(data.sites || [], []);
        return;
      }
      const tabs = (data.tabs || []).filter((t) => (t.url || '').indexOf(location.origin) !== 0);
      const compat = !!(data.launch_mode === 'no-sandbox' || data.sandbox_disabled === true);
      status.textContent = '运行中 · 调试端口 ' + data.port + (compat ? ' · 兼容模式' : '');
      hint.textContent = tabs.length
        ? '在受控 Chrome 里登录并打开岗位页或申请页，然后在下面点「读 JD 入库」。'
        : '浏览器已启动。在里面打开一个岗位页或申请页，再点「刷新标签页」。';
      renderTabs(tabs);
      renderSites(data.sites || [], tabs);
    } catch (err) {
      status.textContent = '状态没取到';
      hint.textContent = String(err.message || err);
    }
  }

  async function captureTab(tabId, btn) {
    const box = $('#capture-result');
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = '读取中…';
    try {
      const data = await api('/api/browser/capture', {
        method: 'POST',
        headers: authHeaders(),
        body: JSON.stringify({ tab_id: tabId }),
      });
      const j = data.job || {};
      box.hidden = false;
      box.innerHTML =
        '<p><strong>' + (data.existed ? '已在库中，JD 已刷新' : '已存入岗位库') + '</strong>：' +
        esc(j.title || '未命名岗位') + ' <span class="hint">' + esc(j.id || '') + '</span> ' +
        (j.jd_len ? '<span class="hint">· ' + esc(j.jd_len) + ' 字</span>' : '') + '</p>' +
        '<p class="browser-result-actions"><a class="btn btn-small btn-primary" href="/job/' +
        encodeURIComponent(j.id || '') + '">去岗位详情，再评估 →</a></p>';
      toast('已入库 — 去详情页评估这个岗位', 3500);
    } catch (err) {
      box.hidden = false;
      box.innerHTML = '<p class="browser-report-bad">读取失败：' + esc(err.message || err) + '</p>';
      toast('读取失败：' + (err.message || err), 4000);
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  }

  async function startBrowser(allowNoSandbox) {
    const allow = allowNoSandbox === true;
    const btn = $('#browser-start');
    const compatBtn = $('#browser-compat-start');
    const cancelBtn = $('#browser-compat-cancel');
    const old = btn.textContent;
    btn.disabled = true;
    if (compatBtn) compatBtn.disabled = true;
    if (cancelBtn) cancelBtn.disabled = true;
    btn.textContent = allow ? '正在尝试兼容模式…' : '正在启动…';
    try {
      // 只有用户点了「兼容模式启动（需确认）」才带 allow_no_sandbox；标准启动绝不自动降级。
      const data = await api('/api/browser/start', {
        method: 'POST',
        headers: authHeaders(),
        body: JSON.stringify(allow ? { allow_no_sandbox: true } : {}),
      });
      hideCompatPrompt();
      if (data && (data.launch_mode === 'no-sandbox' || data.sandbox_disabled === true)) {
        toast('已用兼容模式启动受控 Chrome；已禁用沙箱，仅本次生效', 5000);
      } else {
        toast('受控 Chrome 已就绪', 3000);
      }
      await refreshStatus();
    } catch (err) {
      const hint = $('#browser-hint');
      const msg = err.message || String(err);
      if (!allow && err.canRetryCompat) {
        // 后端标准失败文案已说明原因与未自动降级；原样展示可避免重复前缀。
        if (hint) hint.textContent = msg;
        showCompatPrompt(msg);
        toast('标准模式启动失败，请在页面确认是否以兼容模式重试一次', 5000);
      } else {
        hideCompatPrompt();
        if (allow) {
          if (hint) hint.textContent = '兼容模式启动也未成功：' + msg + '。不会自动再重试；请按提示排查后重新点「启动受控浏览器」。';
          toast('兼容模式启动失败：' + msg, 5000);
        } else {
          if (hint) hint.textContent = '启动失败：' + msg;
          toast('启动失败：' + msg, 5000);
        }
      }
    } finally {
      btn.disabled = false;
      btn.textContent = old;
      if (compatBtn) compatBtn.disabled = false;
      if (cancelBtn) cancelBtn.disabled = false;
    }
  }

  async function loadLinkedJob() {
    const m = /[#&]job=([^&]+)/.exec(location.hash || '');
    const card = $('#job-open-card');
    if (!m) {
      card.hidden = true;
      linkedJob = null;
      return;
    }
    try {
      const id = decodeURIComponent(m[1]);
      const data = await api('/api/jobs/' + encodeURIComponent(id));
      linkedJob = data.job;
      $('#job-open-title').textContent = (linkedJob.title || '未命名岗位') +
        (linkedJob.company ? ' · ' + linkedJob.company : '');
      const btn = $('#job-open');
      if (/^https?:\/\//i.test(linkedJob.url || '')) {
        btn.disabled = false;
        btn.textContent = '在受控 Chrome 里打开这个岗位';
        $('#job-open-note').textContent = '会新开一个标签页。如果浏览器还没启动，会先启动它。';
      } else {
        btn.disabled = true;
        btn.textContent = '这个岗位没有原链接';
        $('#job-open-note').textContent = '请先回岗位详情页，把原链接补上。';
      }
      card.hidden = false;
    } catch (err) {
      card.hidden = true;
    }
  }

  async function openLinkedJob() {
    if (!linkedJob) return;
    const btn = $('#job-open');
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = '正在打开…';
    try {
      await api('/api/browser/open', {
        method: 'POST',
        headers: authHeaders(),
        body: JSON.stringify({ id: linkedJob.id }),
      });
      toast('已在受控 Chrome 新开标签页', 3000);
      await refreshStatus();
    } catch (err) {
      $('#job-open-note').textContent = '打开失败：' + (err.message || err);
      toast('打开失败：' + (err.message || err), 4000);
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  }

  function bind() {
    $('#browser-start').addEventListener('click', () => startBrowser(false));
    const compatBtn = $('#browser-compat-start');
    if (compatBtn) compatBtn.addEventListener('click', () => startBrowser(true));
    const cancelBtn = $('#browser-compat-cancel');
    if (cancelBtn) cancelBtn.addEventListener('click', () => {
      hideCompatPrompt();
      const start = $('#browser-start');
      if (start) start.focus();
    });
    $('#tab-refresh').addEventListener('click', refreshStatus);
    $('#job-open').addEventListener('click', openLinkedJob);
    window.addEventListener('focus', refreshStatus);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshStatus(); });
    window.addEventListener('hashchange', loadLinkedJob);
  }

  async function init() {
    bind();
    try {
      const res = await fetch('/api/config');
      const cfg = await res.json();
      token = cfg.capture_token || '';
    } catch (err) { /* 状态刷新时会显示 */ }
    await refreshStatus();
    await loadLinkedJob();
  }

  init();
})();
