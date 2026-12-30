/* 全局体验层：统一导航、⌘K 命令面板、首页上手进度。 */
(function () {
  'use strict';

  var ALL = [
    { group: '找工作', href: '/search', label: '搜岗位', desc: 'BOSS 搜索列表筛选' },
    { group: '找工作', href: '/screening', label: 'AI 初筛', desc: '读列表卡片，按画像分级' },
    { group: '找工作', href: '/platforms', label: '多平台补搜', desc: '猎聘 / 智联 / 前程无忧' },
    { group: '岗位管理', href: '/', label: '岗位库', desc: '岗位列表 / 筛选 / 完整 JD 管理 / 单岗决策' },
    { group: '岗位管理', href: '/evidence', label: '岗位证据评分', desc: 'JD 要求 × 原文证据' },
    { group: '岗位管理', href: '/trash', label: '回收站', desc: '只可恢复 · 不设自动期限' },
    { group: '简历', href: '/resumes', label: '在线简历底稿库', desc: '多份底稿 / 模块编辑' },
    { group: '简历', href: '/review', label: '定制简历工坊', desc: '审阅排版 / 差异 / PDF' },
    { group: '简历', href: '/facts', label: '事实账本', desc: '原文出处 / 本人确认 / 数字核对' },
    { group: '求职跟进', href: '/tracker', label: '跟进工作台', desc: '联系人 / 面试 / 任务 / 待办' },
    { group: '求职跟进', href: '/interview', label: '面试准备', desc: '面试故事库 / 按岗位准备' },
    { group: '求职跟进', href: '/funnel', label: '投递漏斗', desc: '进度统计 / 来源转化' },
    { group: '设置与工具', href: '/ai', label: 'AI 设置', desc: '模型 / 连接测试 / 调用日志' },
    { group: '设置与工具', href: '/browser', label: '平台登录', desc: '受控 Chrome / 只做采集与预填' },
    { group: '设置与工具', href: '/tools', label: '数据与工具', desc: '备份 / MCP / Chrome 扩展' },
    { group: '设置与工具', href: '/onboarding', label: '新手指引', desc: '六步上手进度' },
    { group: '设置与工具', href: '/api/export.csv', label: '导出 CSV', desc: '下载全部岗位' }
  ];

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function isActive(href) {
    var p = location.pathname;
    // 唯一岗位库 `/` 和它的单岗深链（含 /job/<id>）属于「岗位管理」分组。
    if (p === '/focus' || p === '/focus/' || p.indexOf('/focus/job/') === 0) p = '/';
    // 找岗位 / AI 初筛 是「找工作」流程，岗位库 / 岗位详情归「岗位库」。
    if (href === '/search') return p === '/search' || p === '/screening';
    if (href === '/') return p === '/' || p.indexOf('/job/') === 0;
    return p === href || p.indexOf(href + '/') === 0;
  }

  function linkHTML(item, cls, withDesc) {
    return '<a' + (cls ? ' class="' + cls + '"' : '') + ' href="' + esc(item.href) + '"' +
      (isActive(item.href) ? ' aria-current="page"' : '') + ' title="' + esc(item.desc) + '">' +
      '<span class="ux-link-label">' + esc(item.label) + '</span>' +
      (withDesc ? '<span class="ux-link-desc">' + esc(item.desc) + '</span>' : '') +
      '</a>';
  }

  function initShell() {
    Array.prototype.forEach.call(document.querySelectorAll('[data-ux-palette]'), function (btn) {
      btn.addEventListener('click', function (e) { e.preventDefault(); openPalette(); });
    });
    Array.prototype.forEach.call(document.querySelectorAll('.tb-settings'), function (details) {
      details.addEventListener('toggle', function () {
        if (!details.open) return;
        Array.prototype.forEach.call(document.querySelectorAll('.tb-settings'), function (other) {
          if (other !== details) other.open = false;
        });
      });
      document.addEventListener('click', function (e) {
        if (details.open && !details.contains(e.target)) details.open = false;
      });
      details.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') {
          details.open = false;
          var sum = details.querySelector('summary');
          if (sum) sum.focus();
        }
      });
    });
    syncStickyOffset();
    window.addEventListener('resize', syncStickyOffset);
  }

  /* 顶栏与二级标签是 sticky 的；把二级标签的真实高度写回 CSS，页面粘性组件据此避让。 */
  function syncStickyOffset() {
    var sub = document.querySelector('.ysubbar');
    if (!sub) return;
    var rect = sub.getBoundingClientRect ? sub.getBoundingClientRect() : null;
    var h = Math.round((rect && rect.height) || sub.offsetHeight || 0);
    if (h > 0) document.documentElement.style.setProperty('--y-ysub-h', h + 'px');
  }

  var JOB_STEPS = [
    { href: '/search', no: '1', label: '找岗位', desc: '定条件，先筛掉不合适的' },
    { href: '/screening', no: '2', label: 'AI 初筛', desc: '读列表卡片，按画像分级' },
    { href: '/', no: '3', label: '岗位库', desc: '入库，再做完整 JD 评估' }
  ];

  function initJobflow() {
    var p = location.pathname;
    if (p !== '/' && p !== '/search' && p !== '/screening') return;
    var main = document.querySelector('main.wrap');
    if (!main || main.querySelector('.jobflow')) return;
    var current = p === '/search' ? 1 : (p === '/screening' ? 2 : 3);
    var flow = document.createElement('nav');
    flow.className = 'jobflow';
    flow.setAttribute('aria-label', '找工作流程');
    flow.innerHTML =
      '<span class="jobflow-label">找工作流程</span>' +
      '<ol class="jobflow-steps">' +
        JOB_STEPS.map(function (s) {
          return '<li class="jobflow-step">' +
            '<a href="' + s.href + '"' + (p === s.href ? ' aria-current="step"' : '') + ' title="' + esc(s.desc) + '">' +
              '<span class="jobflow-no">' + s.no + '</span>' +
              '<span class="jobflow-text"><strong>' + s.label + '</strong><small>' + s.desc + '</small></span>' +
            '</a></li>';
        }).join('') +
      '</ol>' +
      '<span class="jobflow-now">第 ' + current + ' / ' + JOB_STEPS.length + ' 步</span>';
    main.insertBefore(flow, main.firstChild);
  }

  /* ---------- 命令面板 ---------- */
  var palette = null, pInput = null, pList = null, pIndex = 0, pMatches = [], lastFocus = null;

  function makePalette() {
    if (palette) return;
    palette = document.createElement('div');
    palette.className = 'ux-palette-backdrop';
    palette.hidden = true;
    palette.innerHTML =
      '<div class="ux-palette" role="dialog" aria-modal="true" aria-label="命令面板">' +
        '<input class="ux-palette-input" type="search" autocomplete="off" placeholder="去哪个页面？输入关键词…" aria-label="搜索页面" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="ux-palette-list" aria-haspopup="listbox">' +
        '<div class="ux-palette-hint">↑↓ 选择 · Enter 打开 · Esc 关闭</div>' +
        '<div class="ux-palette-list" id="ux-palette-list" role="listbox" aria-label="可前往的页面"></div>' +
      '</div>';
    document.body.appendChild(palette);
    pInput = palette.querySelector('.ux-palette-input');
    pList = palette.querySelector('.ux-palette-list');
    pInput.addEventListener('input', function () { renderPalette(pInput.value); });
    pInput.addEventListener('keydown', function (e) {
      if (e.isComposing) return;
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        if (!pMatches.length) return;
        pIndex = (pIndex + (e.key === 'ArrowDown' ? 1 : -1) + pMatches.length) % pMatches.length;
        highlightPalette();
      } else if (e.key === 'Enter') {
        e.preventDefault();
        if (pMatches[pIndex]) goPalette(pMatches[pIndex]);
      } else if (e.key === 'Escape') {
        e.preventDefault(); closePalette();
      }
    });
    palette.addEventListener('keydown', function (e) {
      if (palette.hidden) return;
      if (e.key === 'Escape') {
        e.preventDefault();
        closePalette();
        return;
      }
      if (e.key !== 'Tab') return;
      var focusables = palette.querySelectorAll('input, button:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])');
      if (!focusables.length) return;
      var first = focusables[0], last = focusables[focusables.length - 1];
      var active = document.activeElement;
      if (!palette.contains(active)) {
        e.preventDefault(); first.focus(); return;
      }
      if (e.shiftKey && active === first) {
        e.preventDefault(); last.focus();
      } else if (!e.shiftKey && active === last) {
        e.preventDefault(); first.focus();
      }
    });
    palette.addEventListener('mousedown', function (e) {
      if (e.target === palette) closePalette();
    });
    pList.addEventListener('mousemove', function (e) {
      var row = e.target.closest ? e.target.closest('.ux-palette-item') : null;
      if (!row) return;
      var idx = Number(row.getAttribute('data-i'));
      if (idx !== pIndex) { pIndex = idx; highlightPalette(); }
    });
    pList.addEventListener('click', function (e) {
      var row = e.target.closest ? e.target.closest('.ux-palette-item') : null;
      if (!row) return;
      var idx = Number(row.getAttribute('data-i'));
      if (pMatches[idx]) goPalette(pMatches[idx]);
    });
  }

  function openPalette() {
    makePalette();
    lastFocus = document.activeElement;
    palette.hidden = false;
    if (lastFocus && lastFocus.setAttribute && lastFocus.hasAttribute('data-ux-palette')) {
      lastFocus.setAttribute('aria-expanded', 'true');
    }
    document.body.classList.add('ux-modal-open');
    pInput.value = '';
    renderPalette('');
    setTimeout(function () { pInput.focus(); }, 0);
  }

  function closePalette() {
    if (!palette || palette.hidden) return;
    palette.hidden = true;
    if (pInput) {
      pInput.setAttribute('aria-expanded', 'false');
      pInput.removeAttribute('aria-activedescendant');
    }
    document.body.classList.remove('ux-modal-open');
    if (lastFocus && lastFocus.setAttribute && lastFocus.hasAttribute('data-ux-palette')) {
      lastFocus.setAttribute('aria-expanded', 'false');
    }
    if (lastFocus && lastFocus.focus) { try { lastFocus.focus(); } catch (e) {} }
  }

  function renderPalette(q) {
    q = String(q || '').trim().toLowerCase();
    pMatches = ALL.filter(function (x) {
      if (!q) return true;
      return (x.label + ' ' + x.desc + ' ' + x.href).toLowerCase().indexOf(q) !== -1;
    });
    pIndex = 0;
    if (!pMatches.length) {
      pList.innerHTML = '<div class="ux-palette-empty">没有找到匹配的页面</div>';
      pInput.setAttribute('aria-expanded', 'false');
      pInput.removeAttribute('aria-activedescendant');
      return;
    }
    pList.innerHTML = pMatches.map(function (x, i) {
      return '<button type="button" role="option" id="ux-palette-opt-' + i + '" class="ux-palette-item" data-i="' + i + '" aria-selected="' + (i === 0) + '">' +
        '<strong>' + esc(x.label) + '</strong><small>' + esc(x.desc) + '</small></button>';
    }).join('');
    pInput.setAttribute('aria-expanded', 'true');
    highlightPalette();
  }

  function highlightPalette() {
    Array.prototype.forEach.call(pList.querySelectorAll('.ux-palette-item'), function (el, i) {
      el.setAttribute('aria-selected', i === pIndex ? 'true' : 'false');
      if (i === pIndex && el.scrollIntoView) el.scrollIntoView({ block: 'nearest' });
    });
    var active = pList.querySelectorAll('.ux-palette-item')[pIndex];
    if (active) pInput.setAttribute('aria-activedescendant', active.id);
    else pInput.removeAttribute('aria-activedescendant');
  }

  function goPalette(x) {
    closePalette();
    if (x.href === '/api/export.csv') {
      var a = document.createElement('a'); a.href = x.href; a.download = '';
      document.body.appendChild(a); a.click(); a.remove();
    } else {
      location.href = x.href;
    }
  }

  /* ---------- 首页上手进度 ---------- */
  function apiToken() {
    return fetch('/api/config').then(function (r) { return r.json(); }).then(function (j) {
      return (j && (j.capture_token || j.token)) || '';
    }).catch(function () { return ''; });
  }

  function dismissOnboarding(dismissed) {
    return apiToken().then(function (token) {
      return fetch('/api/onboarding/dismiss', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token: token, dismissed: dismissed !== false })
      });
    });
  }

  function showOnboarding(state) {
    if (location.pathname !== '/' || !state) return;
    var main = document.querySelector('main.wrap') || document.querySelector('main');
    if (!main) return;
    if (state.complete) {
      if (state.all_done_dismissed) return;
      var done = document.createElement('section');
      done.className = 'ux-onboard';
      done.innerHTML = '<div class="ux-onboard-head"><div><div class="ux-onboard-kicker">✓ 全流程已走通</div>' +
        '<strong>从找岗位到跟进，六步都已经体验过了。</strong></div>' +
        '<button class="ux-onboard-dismiss" type="button">知道了</button></div>' +
        '<p class="ux-onboard-next">接下来可以到 <a href="/tracker">今日待办</a> 看看跟进安排。</p>';
      main.insertBefore(done, main.firstChild);
      var knownBtn = done.querySelector('.ux-onboard-dismiss');
      knownBtn.addEventListener('click', function () {
        done.remove();
        apiToken().then(function (token) {
          return fetch('/api/onboarding/celebrated', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ token: token }) });
        }).catch(function () {});
      });
      return;
    }
    if (state.dismissed) return;

    var next = (state.steps || []).filter(function (s) { return !s.done; })[0];
    if (!next) return;
    var section = document.createElement('section');
    section.className = 'ux-onboard';
    section.setAttribute('aria-label', '新手指引');
    section.innerHTML =
      '<div class="ux-onboard-head"><div><div class="ux-onboard-kicker">GETTING STARTED</div>' +
      '<strong>上手进度：还差 ' + (state.total - state.done) + ' 步</strong></div>' +
      '<span class="ux-onboard-count">' + state.done + ' / ' + state.total + '</span></div>' +
      '<div class="ux-onboard-bar"><span style="width:' + Number(state.percent || 0) + '%"></span></div>' +
      '<p class="ux-onboard-next">下一步：<a href="' + esc(next.href) + '">' + esc(next.title) + '</a> — ' + esc(next.hint) + '</p>' +
      '<div class="ux-onboard-actions"><a class="btn" href="/onboarding">查看完整指引</a>' +
      '<button class="ux-onboard-dismiss" type="button">先不显示</button></div>';
    main.insertBefore(section, main.firstChild);
    section.querySelector('.ux-onboard-dismiss').addEventListener('click', function () {
      section.remove();
      dismissOnboarding(true).catch(function () {});
    });
  }

  function init() {
    initShell();
    initJobflow();
    document.addEventListener('keydown', function (e) {
      if ((e.metaKey || e.ctrlKey) && (e.key === 'k' || e.key === 'K')) {
        var paletteOpen = !!(palette && !palette.hidden);
        var oxOpen = !!(document.querySelector && document.querySelector('.ox-drawer:not([hidden])'));
        if (oxOpen && !paletteOpen) {
          // 抽屉是当前模态层，禁用全局快速跳转，避免抢焦点 / 叠层。
          e.preventDefault();
          return;
        }
        var t = e.target;
        var inPalette = !!(paletteOpen && t && palette.contains(t));
        if (!inPalette && t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
        e.preventDefault();
        if (palette && !palette.hidden) closePalette(); else openPalette();
      }
    });
    // 2026-12-28 单岗位库统一：新 `/` 暂不注入 6 步上手进度，保留 showOnboarding 与 /onboarding 页，
    // 待新首页确认后再接回；旧 `/library` 已 302，不再轮询。
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
