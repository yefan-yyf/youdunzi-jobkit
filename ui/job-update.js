/* 岗位库 · 四站更新：
 * 每个站点一个按钮，只在用户点击后读取该站搜索列表、自动去重并写入本地岗位库；
 * 不登录、不点沟通、不投递、不发消息。搜索词/城市沿用「搜岗位」已保存的条件。
 */
(function () {
  'use strict';

  var mount = document.getElementById('job-update-mount');
  if (!mount) return;

  var state = {
    loaded: false,
    loading: true,
    error: '',
    token: '',
    sites: [],
    queries: [],
    city: '',
    last: {},
    busy: '',
    message: '',
    messageError: false,
    focusSite: ''
  };

  function text(v) { return String(v == null ? '' : v).trim(); }
  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function shortTime(v) {
    var m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(text(v));
    return m ? m[2] + '-' + m[3] + ' ' + m[4] + ':' + m[5] : '';
  }
  function lastSummary(rec) {
    if (!rec || typeof rec !== 'object') return '还没更新过 · 点击读取';
    if (rec.ok === false || rec.status === 'error') return '上次失败 · 点击重试';
    var bits = [];
    if (Number(rec.added) > 0) bits.push('新增 ' + Number(rec.added));
    else bits.push('无新增');
    if (Number(rec.existed) > 0) bits.push('已有 ' + Number(rec.existed));
    if (Number(rec.skipped) > 0) bits.push('跳过 ' + Number(rec.skipped));
    var t = shortTime(rec.updated_at);
    return (t ? '上次 ' + t + ' · ' : '') + bits.join(' · ');
  }
  function conditionHtml() {
    var q = state.queries.filter(Boolean);
    if (!q.length) {
      return '还没保存搜索词与城市。<a href="/search">去「搜岗位」填好并保存条件 →</a>';
    }
    return '沿用「搜岗位」已保存条件：<strong>' + esc(q.join(' / ')) + '</strong>' +
      (state.city ? ' · <strong>' + esc(state.city) + '</strong>' : ' · 城市不限') +
      ' <a href="/search">改条件 →</a>';
  }
  function render() {
    if (!mount) return;
    if (state.loading && !state.loaded) {
      mount.innerHTML = '<section class="ju-panel" aria-label="更新岗位"><p class="ju-loading">正在读取四站更新状态…</p></section>';
      return;
    }
    if (state.error && !state.loaded) {
      mount.innerHTML = '<section class="ju-panel" aria-label="更新岗位"><p class="ju-status is-error" role="alert">更新状态读取失败：' +
        esc(state.error) + '</p><p class="ju-note">刷新页面后再试；仍失败时检查本地服务是否正常。</p></section>';
      return;
    }
    var buttons = state.sites.map(function (s) {
      var key = s.key || '';
      var isBusy = state.busy === key;
      var name = s.name || key;
      var rec = state.last && state.last[key];
      var tip = rec && rec.ok === false ? text(rec.error) : '';
      return '<button type="button" class="ju-site" data-site="' + esc(key) + '"' +
        ' aria-label="更新' + esc(name) + '岗位"' +
        (state.busy ? ' disabled' : '') +
        (isBusy ? ' aria-busy="true"' : '') +
        (tip ? ' title="' + esc(tip) + '"' : '') + '>' +
        '<span class="ju-site-top"><span class="ju-name">' + esc(name) + '</span>' +
        '<span class="ju-go">' + (isBusy ? '更新中…' : '更新') + '</span></span>' +
        '<span class="ju-last">' + esc(isBusy ? '正在读取列表并去重入库，可能稍等片刻…' : lastSummary(rec)) + '</span>' +
        '</button>';
    }).join('');
    mount.innerHTML = '<section class="ju-panel" aria-labelledby="ju-title">' +
      '<div class="ju-head"><div><p class="ju-kicker">UPDATE LIBRARY · 四站更新</p>' +
      '<h2 class="ju-title" id="ju-title">一键更新岗位库</h2></div>' +
      '<p class="ju-cond">' + conditionHtml() + '</p></div>' +
      '<div class="ju-grid" role="group" aria-label="每个招聘平台一个更新按钮">' + buttons + '</div>' +
      '<p class="ju-status' + (state.messageError ? ' is-error' : '') + '" role="status" aria-live="polite"' +
      (state.messageError ? ' aria-live="assertive"' : '') + '>' +
      (state.message ? esc(state.message) : '') + (state.message && !state.messageError ? '' : '') +
      '</p>' +
      '<p class="ju-note">每个按钮只在你点击后读取该站当前已登录的搜索列表，按条件去重后写入岗位库。不自动登录、不点「立即沟通」、不投递、不发消息。' +
      'BOSS 会沿用搜索词逐条轮询，把抓到的岗位（不含已标「不合适」的）去重入库；其他三站按当前列表最多读 3 屏 / 80 条。' +
      '</p>' +
      '</section>';
    if (state.focusSite) {
      var b = mount.querySelector('button[data-site="' + state.focusSite.replace(/"/g, '\\"') + '"]');
      if (b && b.focus) b.focus();
      state.focusSite = '';
    }
  }

  function loadToken() {
    return fetch('/api/config', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (cfg) {
      state.token = text(cfg && (cfg.capture_token || cfg.token));
    }).catch(function () { /* 没有 token 时 POST 会收到 403，界面会给出可读提示。 */ });
  }

  function load() {
    state.loading = true;
    state.error = '';
    if (!state.loaded) render();
    return Promise.all([
      fetch('/api/jobs/update', { cache: 'no-store' }).then(function (r) {
        return r.json().then(function (data) { return { ok: r.ok, status: r.status, data: data }; });
      }),
      loadToken()
    ]).then(function (out) {
      var res = out[0], data = res.data || {};
      if (!res.ok || !data.ok) throw new Error(text(data.error) || ('HTTP ' + res.status));
      state.loaded = true;
      state.loading = false;
      state.sites = Array.isArray(data.sites) ? data.sites : [];
      state.queries = Array.isArray(data.queries) ? data.queries : [];
      state.city = text(data.city);
      state.last = data.last && typeof data.last === 'object' ? data.last : {};
      render();
    }).catch(function (err) {
      state.loading = false;
      state.error = (err && err.message) || '读取更新状态失败';
      render();
    });
  }

  function runUpdate(siteKey) {
    if (state.busy) return;
    var site = state.sites.filter(function (s) { return s.key === siteKey; })[0];
    if (!site) return;
    state.busy = siteKey;
    state.message = '正在读取 ' + site.name + ' 的搜索列表，完成后自动去重并入库…';
    state.messageError = false;
    state.focusSite = siteKey;
    render();
    fetch('/api/jobs/update/' + encodeURIComponent(siteKey), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': state.token },
      body: JSON.stringify({ token: state.token })
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) { return { ok: r.ok, status: r.status, data: data }; });
    }).then(function (out) {
      var data = out.data || {};
      state.busy = '';
      if (!out.ok || !data.ok) {
        var msg = text(data.error) || ('HTTP ' + out.status);
        state.message = msg;
        state.messageError = true;
        state.last[siteKey] = { ok: false, status: 'error', error: msg, updated_at: new Date().toISOString() };
        state.focusSite = siteKey;
        render();
        return;
      }
      state.last[siteKey] = data;
      state.message = text(data.message) || (site.name + '：更新完成');
      state.messageError = false;
      state.focusSite = siteKey;
      render();
      try {
        document.dispatchEvent(new CustomEvent('ju:jobs-updated', { detail: { site: siteKey, result: data } }));
        document.dispatchEvent(new CustomEvent('fd:library-changed', { detail: { action: 'update', id: '' } }));
      } catch (err) { /* 老浏览器不支持 CustomEvent 构造时，下一次刷新仍能看到入库结果。 */ }
    }).catch(function (err) {
      state.busy = '';
      state.message = '更新请求没有完成：' + ((err && err.message) || '网络错误');
      state.messageError = true;
      state.focusSite = siteKey;
      render();
    });
  }

  mount.addEventListener('click', function (event) {
    var btn = event.target && event.target.closest ? event.target.closest('button[data-site]') : null;
    if (btn) runUpdate(btn.getAttribute('data-site') || '');
  });

  window.jobUpdateRefresh = load;
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', load);
  else load();
})();
