/* 求职工作台 · AI 设置页脚本（无依赖） */
(function () {
  'use strict';

  const $ = (sel) => document.querySelector(sel);
  const esc = (value) => String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
  ));

  const KIND_NAMES = { report: '岗位评估', resume: '定制简历', greeting: '开场白', interview: '面试准备', screen: 'AI 初筛', resume_parse: '在线简历拆分', search_nl: '口语找岗位' };
  const state = { token: '', config: null, log: [], loaded: false, busy: false, keyNotice: '' };

  // 与 jobkit_ai._origin_of 对齐：小写 scheme/host + 显式端口（含默认端口）。
  // 只用于判断“是否同一服务来源”，与浏览器 same-origin 无关。
  function originOf(raw) {
    const text = String(raw || '').trim();
    if (!text) return '';
    let u;
    try { u = new URL(text); } catch (err) { return ''; }
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return '';
    let host = String(u.hostname || '').toLowerCase();
    if (!host) return '';
    if (host.indexOf(':') >= 0 && host.charAt(0) !== '[') host = '[' + host + ']';
    const port = u.port || (u.protocol === 'https:' ? '443' : '80');
    return u.protocol + '//' + host + ':' + port;
  }

  function savedOrigin(cfg) {
    if (!cfg) return '';
    return cfg.origin || originOf(cfg.base_url);
  }

  function ensureKeyHint() {
    let el = document.getElementById('ai-origin-hint');
    if (el) return el;
    const input = $('#ai-key');
    if (!input) return null;
    const field = input.closest('.field');
    const staticHint = field ? field.querySelector('p.field-hint:not(#ai-origin-hint)') : null;
    el = document.createElement('p');
    el.id = 'ai-origin-hint';
    el.className = 'field-hint';
    el.setAttribute('role', 'status');
    if (staticHint) staticHint.insertAdjacentElement('afterend', el);
    else input.insertAdjacentElement('afterend', el);
    return el;
  }

  function updateKeyHint() {
    const cfg = state.config;
    if (!cfg) return;
    const input = $('#ai-base');
    const keyInput = $('#ai-key');
    const formOrigin = originOf(input ? input.value : '');
    const typedKey = keyInput ? keyInput.value.trim() : '';
    const saved = savedOrigin(cfg);
    const label = $('#ai-key-state');
    const hint = ensureKeyHint();
    const suffix = cfg.key_hint ? '（' + cfg.key_hint + '）' : '';
    let msg = '';
    if (cfg.has_key && formOrigin && saved && formOrigin !== saved) {
      if (typedKey) {
        if (label) label.textContent = '已保存 ' + suffix + ' — 将换绑新 Key';
        msg = '已填写新 API Key；保存后会替换旧 Key 并绑定到 ' + formOrigin + '，旧 Key 不会发送到新地址。';
      } else {
        if (label) label.textContent = '已保存 ' + suffix + ' — 换来源需重填';
        msg = '当前 Base URL 与已保存 API Key 绑定的服务来源不同（已保存：' + saved + '；当前：' + formOrigin +
          '）。保存会清除旧 Key，旧 Key 也不会发给新地址；要继续使用新服务，请重新填写 API Key。';
      }
    } else if (cfg.has_key && saved) {
      if (typedKey) {
        if (label) label.textContent = '已保存 ' + suffix + ' — 将更新 Key';
        msg = '将用新填写的 API Key 替换已保存 Key；仍绑定同一服务来源 ' + saved + '。';
      } else {
        if (label) label.textContent = '已保存 ' + suffix + ' — 同来源留空沿用';
        msg = 'API Key 仅绑定已保存来源 ' + saved + '；同一来源内改模型 / 路径可留空沿用，换服务来源须重填。';
      }
    } else {
      if (label) label.textContent = cfg.has_key ? ('已保存 ' + suffix) : '未保存';
      if (state.keyNotice) msg = state.keyNotice;
      else if (formOrigin) msg = '新保存的 API Key 只绑定 ' + formOrigin + '；以后更换服务来源会清除旧 Key 并要求重填。';
      else msg = 'API Key 会绑定保存时的服务来源（scheme + 主机 + 端口）；更换来源会清除旧 Key。';
    }
    if (hint) {
      hint.textContent = msg;
      hint.hidden = !msg;
    }
  }

  // 用后端 public_config.send_policy 覆盖说明卡片（静态 HTML 不改）。
  function renderSendPolicy(cfg) {
    const title = document.getElementById('ai-send-title');
    const section = title ? title.closest('section') : null;
    if (!section || !cfg) return;
    const policy = cfg.send_policy;
    if (!policy || !policy.tasks) return;
    const origin = savedOrigin(cfg);
    const rows = [];
    rows.push('<div class="card-head"><h2 id="ai-send-title">点一次 AI 按钮，会发送什么</h2></div>');
    rows.push('<ul class="ai-send-list">');
    rows.push('<li><b>接收方</b>：' + (origin
      ? '只发送到你保存的服务地址 <code>' + esc(origin) + '</code>' + (cfg.endpoint ? '（实际请求：<code>' + esc(cfg.endpoint) + '</code>）' : '')
      : '尚未保存 Base URL；保存后会在这里显示接收方。') + '</li>');
    rows.push('<li><b>每次都会发送</b>：' + esc(policy.common_fields || '当前岗位信息与 JD') + '。</li>');
    ['report', 'resume', 'greeting', 'interview'].forEach((kind) => {
      const item = policy.tasks[kind];
      if (!item) return;
      rows.push('<li><b>' + esc(item.label || KIND_NAMES[kind] || kind) + '</b>：' +
        esc((item.fields || []).join('；')) + '。</li>');
    });
    rows.push('<li><b>不会发送</b>：' + esc((policy.not_sent || []).join('、')) + '。</li>');
    rows.push('</ul>');
    rows.push('<p class="note">资料会离开这台电脑，发到你填的那个接口所在的服务器。点 AI 按钮前请核对上面的接收方；不想交给第三方的资料不要写进底稿或 JD。</p>');
    section.innerHTML = rows.join('');
  }

  function toast(msg, ms) {
    const el = $('#toast');
    if (!el) return;
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => el.classList.remove('show'), ms || 2600);
  }

  function shortTime(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(iso || '');
    if (!m) return iso || '';
    return m[2] + '-' + m[3] + ' ' + m[4] + ':' + m[5];
  }

  async function parseJson(res) {
    let data = null;
    try { data = await res.json(); } catch (err) { /* ignore */ }
    if (!res.ok || !data || data.ok === false) {
      throw new Error((data && data.error) || ('请求失败（HTTP ' + res.status + '）'));
    }
    return data;
  }

  async function postJson(path, payload) {
    const res = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': state.token || '' },
      body: JSON.stringify(payload || {}),
    });
    return parseJson(res);
  }

  function setPill(text, tone) {
    const el = $('#ai-status');
    if (!el) return;
    el.textContent = text;
    el.className = 'pill ai-pill' + (tone ? ' ' + tone : '');
  }

  function showCallout() {
    const box = $('#ai-callout');
    if (!box || !state.config) return;
    const parts = [];
    const cfg = state.config;
    if (!cfg.configured) {
      parts.push('还没配置完整：填好 Base URL、模型 ID（需要 Key 的服务再填 API Key），保存后就能在岗位详情用 AI 按钮。');
    }
    if (!cfg.master_resume_ready) {
      parts.push('还没有当前在线简历：<b>岗位评估 / 开场白 / 面试准备</b>可以用；<b>定制简历</b>会被拦住。先去<a href="/resumes">简历库</a>上传并设为当前。');
    }
    box.innerHTML = parts.join('<br>');
    box.hidden = parts.length === 0;
  }

  function showResumeState(ready) {
    const el = $('#resume-state');
    if (!el) return;
    const name = state.config && state.config.master_resume_name;
    el.textContent = ready ? ('当前：' + (name || '在线简历')) : '还没有当前在线简历';
    el.className = 'pill ai-pill ' + (ready ? 'ok' : 'warn');
  }

  function applyConfig(cfg) {
    state.config = cfg;
    $('#ai-base').value = cfg.base_url || '';
    $('#ai-model').value = cfg.model || '';
    $('#ai-key').value = '';
    $('#ai-key-state').textContent = cfg.has_key
      ? '已保存 ' + (cfg.key_hint ? '（' + cfg.key_hint + '）' : '') + ' — 留空不改'
      : '未保存';
    $('#ai-clear-key').hidden = !cfg.has_key;
    $('#ai-clear-all').hidden = !cfg.configured && !cfg.has_key && !cfg.base_url && !cfg.model;
    const saved = cfg.updated_at ? '上次保存：' + shortTime(cfg.updated_at) + '。' : '还没有保存过配置。';
    const ep = cfg.endpoint ? ' 实际请求地址：' + cfg.endpoint : '';
    $('#ai-saved-at').textContent = saved + ep;
    if (cfg.configured) setPill('已保存 · 尚未测试', 'ok');
    else setPill('未配置', 'warn');
    const keyInput = $('#ai-key');
    const keyField = keyInput ? keyInput.closest('.field') : null;
    const staticHint = keyField ? keyField.querySelector('p.field-hint:not(#ai-origin-hint)') : null;
    if (staticHint) {
      staticHint.textContent = 'API Key 留空时，只在 Base URL 的服务来源（scheme + 主机 + 端口）与已保存 Key 绑定时沿用；更换服务来源会清除旧 Key 并要求重填。密钥存在本机 data/ai_config.json（文件权限 600），不会进页面 HTML、接口响应或调用日志。';
    }
    updateKeyHint();
    renderSendPolicy(cfg);
    showResumeState(!!cfg.master_resume_ready);
    showCallout();
  }

  function renderLog() {
    const box = $('#ai-log');
    if (!box) return;
    if (!state.log.length) {
      box.innerHTML = '<div class="placeholder">还没有调用记录。到岗位详情点 AI 按钮后，这里会出现一条。</div>';
      return;
    }
    box.innerHTML = state.log.map((e) => {
      const label = KIND_NAMES[e.kind] || e.kind || 'AI 调用';
      let main = '<b>' + esc(label) + '</b>';
      if (e.job_id) {
        main += ' · <a href="/job/' + encodeURIComponent(e.job_id) + '">' + esc(e.job_id) + '</a>';
      }
      if (!e.ok) main += '<div class="err">' + esc(e.error || '调用失败') + '</div>';
      const bits = [];
      if (e.ok) bits.push('<span class="ai-log-ok">成功</span>');
      else bits.push('<span class="ai-log-fail">失败</span>');
      if (e.model) bits.push(esc(e.model));
      if (e.latency_ms != null) bits.push((Number(e.latency_ms) / 1000).toFixed(1) + 's');
      if (e.prompt_tokens != null || e.completion_tokens != null) {
        bits.push(esc(e.prompt_tokens || 0) + ' + ' + esc(e.completion_tokens || 0) + ' tok');
      }
      return '<div class="ai-log-row"><div class="ai-log-time">' + esc(shortTime(e.at)) + '</div>' +
        '<div class="ai-log-main">' + main + '</div>' +
        '<div class="ai-log-meta">' + bits.join(' · ') + '</div></div>';
    }).join('');
  }

  function showResult(html, tone) {
    const box = $('#ai-test-result');
    if (!box) return;
    box.innerHTML = html;
    box.className = 'ai-result' + (tone ? ' ' + tone : '');
    box.hidden = false;
  }

  function readForm() {
    return {
      base_url: $('#ai-base').value.trim(),
      model: $('#ai-model').value.trim(),
      api_key: $('#ai-key').value.trim(),
    };
  }

  function setBusy(btn, busy) {
    if (!btn) return;
    if (busy) {
      btn.dataset.label = btn.textContent;
      btn.disabled = true;
    } else {
      btn.disabled = false;
      if (btn.dataset.label) btn.textContent = btn.dataset.label;
    }
  }

  async function saveSettings(e) {
    if (e) e.preventDefault();
    if (state.busy) return;
    const payload = readForm();
    const btn = $('#ai-save');
    state.busy = true;
    setBusy(btn, true);
    try {
      const data = await postJson('/api/ai/config', payload);
      state.keyNotice = '';
      state.config = data.config;
      applyConfig(data.config);
      state.log = data.log || state.log;
      renderLog();
      const cleared = !!(data.config && data.config.key_cleared);
      let msg = '<b>设置已保存。</b>API Key 不会回显；可以点「测试连接」验证地址、Key 和模型。';
      if (cleared) {
        state.keyNotice = '旧 API Key 已清除：它只绑定原来的服务来源，没有发送到新地址。要用新服务，请重新填写 API Key。';
        updateKeyHint();
        setPill('已保存 · 旧 Key 已清除', 'warn');
        msg = '<b>设置已保存；旧 API Key 已按服务来源变更清除。</b>旧 Key 只绑定原来的服务来源，没有发送到新地址。' +
          '要继续使用新服务，请重新填写 API Key，再点「测试连接」。';
      } else if (payload.api_key) {
        setPill('已保存 · 尚未测试', 'ok');
        msg = '<b>设置已保存。</b>新的 API Key 已绑定到当前服务来源，不会回显。可以点「测试连接」验证地址、Key 和模型。';
      } else if (data.config && data.config.has_key) {
        setPill('已保存 · 尚未测试', 'ok');
        msg = '<b>设置已保存。</b>同一服务来源，沿用已保存的 API Key；可以点「测试连接」验证地址、Key 和模型。';
      } else {
        setPill('已保存 · 尚未测试', 'ok');
        msg = '<b>设置已保存。</b>当前没有保存 API Key（例如本机无 Key 的模型）。可以点「测试连接」验证。';
      }
      showResult(msg, 'ok');
      toast(cleared ? '已保存；旧 API Key 已清除' : '已保存 AI 设置');
    } catch (err) {
      setPill('保存失败', 'bad');
      showResult('<b>没保存上：</b>' + esc(err.message || err), 'bad');
      toast('没保存上：' + (err.message || err), 4000);
    } finally {
      state.busy = false;
      setBusy(btn, false);
    }
  }

  async function testConnection() {
    if (state.busy) return;
    const btn = $('#ai-test');
    state.busy = true;
    setBusy(btn, true);
    const form = readForm();
    const cfg = state.config || {};
    const oldOrigin = savedOrigin(cfg);
    const newOrigin = originOf(form.base_url);
    const withheld = !!(cfg.has_key && !form.api_key && oldOrigin && newOrigin && newOrigin !== oldOrigin);
    const withheldNote = withheld
      ? '<br><b>本次不会发送旧 API Key：</b>新地址与旧 Key 绑定的来源不同；要在新服务认证，请填写新 Key 并保存（保存会清除旧 Key）。'
      : '';
    showResult('正在请求你填写的接口…（最多等 3 分钟，别急）' +
      (form.base_url ? '<br>本次测试只发送连通性 ping，不携带岗位或简历资料。请求地址：<code>' + esc(form.base_url) + '</code>' : '') +
      withheldNote, '');
    try {
      const data = await postJson('/api/ai/test', form);
      const secs = ((data.latency_ms || 0) / 1000).toFixed(1);
      let html = '<b>连接成功。</b> 模型 <code>' + esc(data.model || '') + '</code> 返回了内容，用时 ' + secs + ' 秒。';
      if (data.sample) html += '<br>返回样本：<code>' + esc(data.sample) + '</code>';
      html += '<br>测试不会保存设置，也不会发送岗位 / 简历资料；改完记得点「保存设置」。' + withheldNote;
      showResult(html, 'ok');
      setPill('测试通过', 'ok');
    } catch (err) {
      showResult('<b>连接失败：</b>' + esc(err.message || err) +
        '<br>检查 Base URL 是否到 <code>/v1</code>（或完整 <code>/chat/completions</code>，远程必须 HTTPS）、模型 ID 是否写对、Key 是否有效、网络是否通。' +
        withheldNote, 'bad');
      setPill('测试失败', 'bad');
    } finally {
      state.busy = false;
      setBusy(btn, false);
    }
  }

  async function clearKey() {
    if (!confirm('清除本机已保存的 API Key？Base URL 和模型 ID 会保留。')) return;
    try {
      const data = await postJson('/api/ai/config', { action: 'clear_key' });
      state.keyNotice = '已清除已保存的 API Key；请按需重新填写。';
      applyConfig(data.config);
      setPill('Key 已清除', 'warn');
      showResult('已清除本机保存的 API Key。', 'ok');
      toast('已清除 API Key');
    } catch (err) {
      showResult('<b>没清掉：</b>' + esc(err.message || err), 'bad');
    }
  }

  async function clearAll() {
    if (!confirm('删除本机保存的全部 AI 设置（Base URL、模型 ID、API Key）？')) return;
    try {
      const data = await postJson('/api/ai/config', { action: 'clear' });
      state.keyNotice = '';
      applyConfig(data.config);
      state.log = data.log || [];
      renderLog();
      setPill('未配置', 'warn');
      showResult('已删除全部 AI 设置。', 'ok');
      toast('已删除 AI 设置');
    } catch (err) {
      showResult('<b>没删掉：</b>' + esc(err.message || err), 'bad');
    }
  }

  async function refreshLog() {
    try {
      const res = await fetch('/api/ai/log');
      const data = await parseJson(res);
      state.log = data.log || [];
      renderLog();
    } catch (err) {
      toast('取不到调用记录：' + (err.message || err), 3500);
    }
  }

  async function init() {
    try {
      const [cfgRes, aiRes] = await Promise.all([fetch('/api/config'), fetch('/api/ai/config')]);
      const cfg = await parseJson(cfgRes);
      const data = await parseJson(aiRes);
      state.token = cfg.capture_token || '';
      state.log = data.log || [];
      state.loaded = true;
      applyConfig(data.config);
      renderLog();
    } catch (err) {
      setPill('读取失败', 'bad');
      showResult('<b>读不到设置：</b>' + esc(err.message || err) + ' — 确认工作台服务还在运行，然后刷新。', 'bad');
    }
  }

  $('#ai-form').addEventListener('submit', saveSettings);
  $('#ai-test').addEventListener('click', testConnection);
  $('#ai-clear-key').addEventListener('click', clearKey);
  $('#ai-clear-all').addEventListener('click', clearAll);
  $('#ai-log-refresh').addEventListener('click', refreshLog);
  $('#ai-form').addEventListener('input', () => {
    if (!state.loaded || state.busy) return;
    updateKeyHint();
    setPill('有未保存的修改', 'warn');
  });

  init();
})();
