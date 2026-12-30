/*
 * oracle.js —— 油墩子求职工作台 · 单岗「换个角度 · 玄学小参考」前端模块
 *
 * 只读参考：四模块（六爻/八字/紫微/奇门）真实排盘、档案管理、历史记录、AI 白话（默认关）、
 * 脱敏 PNG 分享。所有排盘/档案/历史/分享都走真实后端 /api/oracle/*，本文件不含任何静态占位盘面。
 *
 * 安全边界：
 *  - 服务端数据一律 textContent 插入，绝不用 innerHTML 拼服务器返回文本。
 *  - AI 默认关闭，仅在用户手动点「生成白话解读」后才 POST /readings/<id>/ai {enabled:true}；
 *    切 tab / 回看 / 翻页 / 滚动 / 页面加载 / 摇卦 / 分享 都不会触发 AI。
 *  - 写请求（POST/DELETE）带 X-Jobkit-Token（取自 /api/config 的 capture_token）。
 *  - 分享 PNG 在本地 Canvas 2D 绘制，不联网、不引外部库；不含姓名/出生日期/seed/coins/档案 id。
 */
(function () {
  'use strict';
  if (typeof window === 'undefined') return;

  var MODULES = ['liuyao', 'bazi', 'ziwei', 'qimen'];
  var MODULE_LABELS = { liuyao: '六爻', bazi: '八字', ziwei: '紫微', qimen: '奇门' };
  var DISCLAIMER = '本内容为传统文化趣味改编，仅供内部娱乐参考，不构成职业决策或录取预测。';
  var WATERMARK = '内部娱乐参考';
  var APP_NAME = '油墩子求职工作台';
  var CARD_TITLE = '换个角度 · 玄学小参考';
  var LIUYAO_LINE_NAMES = ['初爻', '二爻', '三爻', '四爻', '五爻', '上爻'];

  // 六爻卦象自下而上：初爻在最下，上爻在最上；骰币 / 录入 / 数据仍按初爻→上爻。
  function liuyaoLineName(position) {
    var n = Number(position);
    return (n >= 1 && n <= 6 && Math.floor(n) === n) ? LIUYAO_LINE_NAMES[n - 1] : ('第' + position + '爻');
  }

  var CITY_LONGITUDE = {
    '北京': 116.4074, '上海': 121.4737, '广州': 113.2644, '深圳': 114.0579, '杭州': 120.1551,
    '南京': 118.7969, '成都': 104.0665, '武汉': 114.3055, '西安': 108.9398, '重庆': 106.5516,
    '苏州': 120.5853, '天津': 117.2000, '长沙': 112.9388, '郑州': 113.6254, '青岛': 120.3826,
    '沈阳': 123.4291, '厦门': 118.0894, '昆明': 102.8329, '哈尔滨': 126.5349, '乌鲁木齐': 87.6168,
    '香港': 114.1694, '台北': 121.5654,
  };

  var GET_TIMEOUT = 15000;
  // 服务端 jobkit_ai.TIMEOUT 为 180 秒。客户端必须更宽，否则长文已生成成功，
  // 但浏览器会先 Abort，界面只看到「啥也没有」；留 20 秒缓冲。
  var AI_TIMEOUT = 200000;

  var state = {
    token: '',
    tokenReady: null, // Promise
    job: null,
    currentModule: 'liuyao',
    view: 'module', // 'module' | 'profiles' | 'history'
    profiles: [],
    readings: {}, // module -> [summary]
    currentReading: null, // full reading object
    coinBuffer: [], // liuyao accumulated throws
    liuyaoTimeTouched: false,
    questionDraft: { liuyao: '', bazi: '', ziwei: '', qimen: '' }, // 本次填写，不存到浏览器持久层
    questionProfile: { liuyao: 'general', bazi: 'general', ziwei: 'general', qimen: 'general' }, // 问事口径：内核默认通用问事
    questionJobId: '', // 默认当前岗位；空字符串表示明确不指定
    shareShowPersonal: false, // 分享图是否显示个人信息；每次渲染默认关
    jobs: [], // 仅用于可选岗位列表
    jobsLoading: false,
    liuyaoAsking: false, // 掷币请求中，也在首次掷币时锁定所问
    seq: 0,
    root: null,
    card: null,
    drawer: null,
    backdrop: null,
    lastFocus: null,
    fieldSeq: 0,
    docKeysBound: false,
    aiOps: {}, // reading id -> 在途 / 意图版本（关闭后迟到响应不得反转开关）
  };

  // ---------------------------------------------------------------------------
  // DOM helpers
  // ---------------------------------------------------------------------------

  function $(sel, root) { return (root || document).querySelector(sel); }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }

  function btn(cls, text, handler) {
    var b = el('button', cls, text);
    b.type = 'button';
    if (handler) b.addEventListener('click', handler);
    return b;
  }

  function clear(n) { while (n && n.firstChild) n.removeChild(n.firstChild); }

  // ---------------------------------------------------------------------------
  // 网络
  // ---------------------------------------------------------------------------

  function fetchJson(url, options, timeoutMs) {
    var ms = timeoutMs || GET_TIMEOUT;
    var ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = null;
    if (ctrl) {
      timer = setTimeout(function () { ctrl.abort(); }, ms);
    }
    var opts = options || {};
    if (ctrl) opts.signal = ctrl.signal;
    opts.headers = opts.headers || {};
    opts.headers.Accept = 'application/json';
    return fetch(url, opts).then(function (res) {
      return res.json().catch(function () { return null; }).then(function (body) {
        if (!res.ok) {
          var err = new Error((body && body.error) || ('请求失败（' + res.status + '）'));
          err.status = res.status;
          throw err;
        }
        return body;
      });
    }).finally(function () { if (timer) clearTimeout(timer); });
  }

  function apiGet(path, query) {
    var qs = '';
    if (query) {
      qs = '?' + Object.keys(query).map(function (k) {
        return encodeURIComponent(k) + '=' + encodeURIComponent(query[k]);
      }).join('&');
    }
    return fetchJson('/api/oracle' + path + qs);
  }

  function apiWrite(method, path, body) {
    var headers = { 'Content-Type': 'application/json' };
    if (state.token) headers['X-Jobkit-Token'] = state.token;
    return fetchJson('/api/oracle' + path, {
      method: method,
      headers: headers,
      body: JSON.stringify(body || {}),
    }, method === 'POST' && /\/ai(?:\/followup)?$/.test(path) ? AI_TIMEOUT : GET_TIMEOUT);
  }

  function ensureToken() {
    if (!state.tokenReady) {
      state.tokenReady = fetchJson('/api/config').then(function (cfg) {
        state.token = (cfg && (cfg.capture_token || cfg.token)) || '';
        return state.token;
      }).catch(function () { state.token = ''; return ''; });
    }
    return state.tokenReady;
  }

  function writeGuard() {
    return ensureToken().then(function (tok) {
      if (!tok) throw new Error('未读到本地访问令牌，请刷新工作台页面后再试');
    });
  }

  function nowShanghaiParts() {
    var s = new Date().toLocaleString('sv-SE', { timeZone: 'Asia/Shanghai', hour12: false });
    // "2026-12-27 11:30:45"
    var m = s.match(/^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})/);
    if (!m) return { year: 2026, month: 12, day: 27, hour: 12, minute: 0 };
    return { year: +m[1], month: +m[2], day: +m[3], hour: +m[4], minute: +m[5] };
  }

  function nowShanghaiDateTimeLocal() {
    var p = nowShanghaiParts();
    return pad(p.year) + '-' + pad(p.month) + '-' + pad(p.day) + 'T' + pad(p.hour) + ':' + pad(p.minute);
  }

  function pad(n) { return (n < 10 ? '0' : '') + n; }

  function parseDateTimeLocal(v) {
    var m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(v || '');
    if (!m) return null;
    return { year: +m[1], month: +m[2], day: +m[3], hour: +m[4], minute: +m[5] };
  }

  function fmtDateTime(iso) {
    if (!iso) return '';
    return String(iso).replace('T', ' ').slice(0, 16);
  }

  function moduleLabel(m) { return MODULE_LABELS[m] || m; }

  // ---------------------------------------------------------------------------
  // 挂载 API（focus-app.js 调用）
  // ---------------------------------------------------------------------------

  function mount(job) {
    state.seq++;
    state.job = job || null;
    state.currentModule = 'liuyao';
    state.view = 'module';
    state.currentReading = null;
    state.coinBuffer = [];
    state.liuyaoTimeTouched = false;
    state.questionDraft = { liuyao: '', bazi: '', ziwei: '', qimen: '' };
    state.questionProfile = { liuyao: 'general', bazi: 'general', ziwei: 'general', qimen: 'general' };
    state.questionJobId = (job && job.id) ? String(job.id) : '';
    state.jobs = [];
    state.jobsLoading = false;
    state.liuyaoAsking = false;
    state.profiles = [];
    state.readings = {};
    removeOracle();
    if (!job) return;
    var right = document.getElementById('fd-right');
    if (!right) return;
    state.root = el('div', 'ox');
    state.card = buildCard();
    state.root.appendChild(state.card);
    right.appendChild(state.root);
    loadJobs();
    ensureToken();
  }

  function removeOracle() {
    if (typeof document !== 'undefined' && document.body) document.body.classList.remove('ox-open');
    if (state.root && state.root.parentNode) state.root.parentNode.removeChild(state.root);
    state.root = null; state.card = null; state.drawer = null; state.backdrop = null; state.lastFocus = null;
  }

  // ---------------------------------------------------------------------------
  // 小卡（默认收起）
  // ---------------------------------------------------------------------------

  function buildCard() {
    var card = el('div', 'ox-card');
    var head = el('div', 'ox-card-head');
    var title = el('div', 'ox-card-title-wrap');
    title.appendChild(el('span', 'ox-card-title', CARD_TITLE));
    title.appendChild(el('span', 'ox-card-sub', '只读参考 · 不自动调用 AI · 不替投递'));
    head.appendChild(title);
    head.appendChild(el('span', 'ox-badge', WATERMARK));
    card.appendChild(head);

    var tabs = el('div', 'ox-card-tabs');
    tabs.setAttribute('role', 'group');
    tabs.setAttribute('aria-label', '玄学模块');
    MODULES.forEach(function (m) {
      var t = el('button', 'ox-mini-tab', moduleLabel(m));
      t.type = 'button';
      t.setAttribute('data-ox-module', m);
      t.setAttribute('aria-pressed', m === state.currentModule ? 'true' : 'false');
      t.setAttribute('aria-selected', m === state.currentModule ? 'true' : 'false');
      t.tabIndex = m === state.currentModule ? 0 : -1;
      t.addEventListener('click', function () { selectModule(m); });
      tabs.appendChild(t);
    });
    tabs.addEventListener('keydown', function (e) { onTabbarKey(e, tabs); });
    card.appendChild(tabs);

    card.appendChild(el('p', 'ox-card-summary', cardSummaryFor(state.currentModule)));
    var open = btn('ox-card-open', '展开细看 ▸', openDrawer);
    card.appendChild(open);
    return card;
  }

  function cardSummaryFor(m) {
    var map = {
      liuyao: '起一卦看看状态提示：摇 6 次硬币或手动排六爻，看本卦/变卦与求职信号。',
      bazi: '用出生档案排四柱，看十神/藏干/纳音/大运与喜用，作文化参考。',
      ziwei: '用出生档案排十二宫，看命宫/身宫/主星/四化与大限分布。',
      qimen: '按当下时间起奇门九宫，看局数/门星神与求职策略方向。',
    };
    return map[m] || '';
  }

  function updateCardSummary() {
    if (!state.card) return;
    var s = $('.ox-card-summary', state.card);
    if (s) s.textContent = cardSummaryFor(state.currentModule);
    var tabs = state.card.querySelectorAll('.ox-mini-tab');
    tabs.forEach(function (t) {
      var on = t.getAttribute('data-ox-module') === state.currentModule;
      t.setAttribute('aria-selected', on ? 'true' : 'false');
      t.setAttribute('aria-pressed', on ? 'true' : 'false');
      t.tabIndex = on ? 0 : -1;
      t.classList.toggle('is-active', on);
    });
  }

  // ---------------------------------------------------------------------------
  // 抽屉（展开）
  // ---------------------------------------------------------------------------

  function buildDrawer() {
    var backdrop = el('div', 'ox-backdrop');
    backdrop.addEventListener('click', closeDrawer);
    state.backdrop = backdrop;
    state.root.appendChild(backdrop);

    var drawer = el('div', 'ox-drawer');
    drawer.setAttribute('role', 'dialog');
    drawer.setAttribute('aria-modal', 'true');
    drawer.setAttribute('aria-label', CARD_TITLE);

    var head = el('div', 'ox-drawer-head');
    var headL = el('div', 'ox-drawer-head-l');
    headL.appendChild(el('h2', 'ox-drawer-title', CARD_TITLE));
    headL.appendChild(el('p', 'ox-drawer-sub', '只读 · 不自动调用 AI · 不替投递 · 数据为传统文化趣味改编'));
    head.appendChild(headL);
    var closeBtn = btn('ox-close', '✕', closeDrawer);
    closeBtn.setAttribute('aria-label', '关闭玄学小参考');
    head.appendChild(closeBtn);
    drawer.appendChild(head);

    var tabbar = el('div', 'ox-tabbar');
    tabbar.setAttribute('role', 'tablist');
    tabbar.setAttribute('aria-label', '玄学模块');
    MODULES.forEach(function (m) {
      var t = el('button', 'ox-tab', moduleLabel(m));
      t.type = 'button';
      t.id = 'ox-tab-' + m;
      t.setAttribute('role', 'tab');
      t.setAttribute('data-ox-module', m);
      t.setAttribute('aria-controls', 'ox-panel-' + m);
      t.setAttribute('aria-selected', m === state.currentModule ? 'true' : 'false');
      t.tabIndex = m === state.currentModule ? 0 : -1;
      t.addEventListener('click', function () { selectModule(m); });
      tabbar.appendChild(t);
    });
    drawer.appendChild(tabbar);

    var nav = el('div', 'ox-nav');
    var navProfiles = el('button', 'ox-nav-btn', '我的档案');
    navProfiles.type = 'button';
    navProfiles.addEventListener('click', function () { selectView('profiles'); });
    var navHistory = el('button', 'ox-nav-btn', '历史记录');
    navHistory.type = 'button';
    navHistory.addEventListener('click', function () { selectView('history'); });
    nav.appendChild(navProfiles);
    nav.appendChild(navHistory);
    nav.appendChild(el('span', 'ox-nav-note', 'AI 白话默认关闭 · 需手动开启'));
    drawer.appendChild(nav);

    var body = el('div', 'ox-body');
    MODULES.forEach(function (m) {
      var p = el('section', 'ox-panel');
      p.id = 'ox-panel-' + m;
      p.setAttribute('role', 'tabpanel');
      p.setAttribute('aria-labelledby', 'ox-tab-' + m);
      p.setAttribute('data-ox-panel', m);
      p.hidden = m !== state.currentModule;
      body.appendChild(p);
    });
    var profPanel = el('section', 'ox-view');
    profPanel.setAttribute('data-ox-view', 'profiles');
    profPanel.hidden = true;
    body.appendChild(profPanel);
    var histPanel = el('section', 'ox-view');
    histPanel.setAttribute('data-ox-view', 'history');
    histPanel.hidden = true;
    body.appendChild(histPanel);

    drawer.appendChild(body);
    drawer.appendChild(el('p', 'ox-disclaimer', DISCLAIMER));
    state.drawer = drawer;
    state.root.appendChild(drawer);

    if (!state.docKeysBound && typeof document !== 'undefined') {
      state.docKeysBound = true;
      document.addEventListener('keydown', onDocumentKeydown);
    }

    drawer.addEventListener('keydown', function (e) {
      if (paletteIsOpen()) return;
      if (e.key === 'Escape') { e.preventDefault(); closeDrawer(); }
      if (e.key === 'Tab') {
        var focusable = Array.prototype.slice.call(drawer.querySelectorAll(
          'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
        )).filter(function (n) { return !n.hidden && n.getClientRects().length > 0; });
        if (focusable.length) {
          var first = focusable[0], last = focusable[focusable.length - 1];
          if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
          else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
        }
      }
      onTabbarKey(e, tabbar);
    });
  }

  function openDrawer() {
    state.lastFocus = document.activeElement;
    if (!state.drawer) buildDrawer();
    state.backdrop.hidden = false;
    state.drawer.hidden = false;
    document.body.classList.add('ox-open');
    syncDrawer();
    refreshCurrent();
    var close = $('.ox-close', state.drawer);
    if (close) close.focus();
    if (typeof window !== 'undefined' && window.innerWidth <= 700) {
      // ≤700px 抽屉在卡片下方内联展开：把它滚到可见处，别让用户以为按钮没反应。
      window.requestAnimationFrame(function () {
        if (state.drawer && !state.drawer.hidden) state.drawer.scrollIntoView({ block: 'start' });
      });
    }
  }

  function closeDrawer() {
    if (!state.drawer) return;
    state.drawer.hidden = true;
    state.backdrop.hidden = true;
    document.body.classList.remove('ox-open');
    if (state.lastFocus && state.lastFocus.focus) state.lastFocus.focus();
  }

  function syncDrawer() {
    if (!state.drawer) return;
    var tabs = state.drawer.querySelectorAll('.ox-tab');
    tabs.forEach(function (t) {
      var on = t.getAttribute('data-ox-module') === state.currentModule;
      t.setAttribute('aria-selected', on ? 'true' : 'false');
      t.tabIndex = on ? 0 : -1;
      t.classList.toggle('is-active', on);
    });
    var panels = state.drawer.querySelectorAll('.ox-panel');
    panels.forEach(function (p) {
      // 档案/历史是独立视图；不先隐藏盘面会把结果留在历史列表上方。
      p.hidden = state.view !== 'module' || p.getAttribute('data-ox-panel') !== state.currentModule;
    });
    var views = state.drawer.querySelectorAll('.ox-view');
    views.forEach(function (v) {
      v.hidden = v.getAttribute('data-ox-view') !== state.view;
    });
    var navBtns = state.drawer.querySelectorAll('.ox-nav-btn');
    navBtns.forEach(function (b) {
      var v = b.textContent === '我的档案' ? 'profiles' : 'history';
      b.classList.toggle('is-active', v === state.view);
    });
  }

  function selectModule(m) {
    state.currentModule = m;
    state.view = 'module';
    state.currentReading = null;
    var body = state.drawer && $('.ox-body', state.drawer);
    if (body) body.scrollTop = 0;
    updateCardSummary();
    syncDrawer();
    if (state.drawer && !state.drawer.hidden) refreshCurrent();
  }

  function selectView(v) {
    state.view = v;
    state.currentReading = null;
    var body = state.drawer && $('.ox-body', state.drawer);
    if (body) body.scrollTop = 0;
    syncDrawer();
    if (state.drawer && !state.drawer.hidden) refreshCurrent();
  }

  // 键盘：tablist 左右键/Home/End
  function onTabbarKey(e, tabbar) {
    if (!tabbar) return;
    var tabs = Array.prototype.slice.call(tabbar.querySelectorAll('.ox-tab, .ox-mini-tab'));
    if (!tabs.length) return;
    var idx = tabs.indexOf(document.activeElement);
    if (idx < 0) return;
    var next = -1;
    if (e.key === 'ArrowRight') next = (idx + 1) % tabs.length;
    else if (e.key === 'ArrowLeft') next = (idx - 1 + tabs.length) % tabs.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = tabs.length - 1;
    if (next >= 0) { e.preventDefault(); tabs[next].focus(); tabs[next].click(); }
  }

  // 抽屉打开时焦点若被重渲染或背景交互带走，Esc 仍能关闭，Tab 先拉回弹层。
  // 焦点本来就在抽屉内时由抽屉自己的 keydown 处理（含首尾循环）。
  function paletteIsOpen() {
    return typeof document !== 'undefined' && !!document.querySelector('.ux-palette-backdrop:not([hidden])');
  }

  function onDocumentKeydown(e) {
    if (!state.drawer || state.drawer.hidden) return;
    if (e.defaultPrevented) return;
    if (paletteIsOpen()) return;
    if (state.drawer.contains(document.activeElement)) return;
    if (e.key === 'Escape') { e.preventDefault(); closeDrawer(); return; }
    if (e.key === 'Tab') {
      var focusable = Array.prototype.slice.call(state.drawer.querySelectorAll(
        'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
      )).filter(function (n) { return !n.hidden && n.getClientRects().length > 0; });
      if (!focusable.length) return;
      e.preventDefault();
      focusable[e.shiftKey ? focusable.length - 1 : 0].focus();
    }
  }

  // ---------------------------------------------------------------------------
  // 数据刷新
  // ---------------------------------------------------------------------------

  function refreshCurrent() {
    if (!state.drawer) return;
    if (state.view === 'profiles') { loadProfiles().then(renderProfiles); return; }
    if (state.view === 'history') { renderHistoryLoading(); loadAllReadings().then(renderHistory); return; }
    // module view
    var panel = state.drawer.querySelector('[data-ox-panel="' + state.currentModule + '"]');
    if (!panel) return;
    if (state.currentModule === 'liuyao') renderLiuyiao(panel);
    else if (state.currentModule === 'bazi') { loadProfiles().then(function () { renderProfileModule(panel, 'bazi'); }); }
    else if (state.currentModule === 'ziwei') { loadProfiles().then(function () { renderProfileModule(panel, 'ziwei'); }); }
    else if (state.currentModule === 'qimen') renderQimen(panel);
  }

  function loadProfiles() {
    return apiGet('/profiles').then(function (body) {
      state.profiles = (body && body.profiles) || [];
    }).catch(function (e) {
      state.profiles = [];
      throw e;
    });
  }

  function loadReadings(module) {
    return apiGet('/readings', { module: module }).then(function (body) {
      state.readings[module] = (body && body.readings) || [];
      return state.readings[module];
    }).catch(function () {
      state.readings[module] = [];
      return [];
    });
  }

  function loadAllReadings() {
    return apiGet('/readings').then(function (body) {
      var list = (body && body.readings) || [];
      MODULES.forEach(function (m) { state.readings[m] = list.filter(function (r) { return r.module === m; }); });
      return list;
    }).catch(function () { return []; });
  }

  // ---------------------------------------------------------------------------
  // 六爻 / 奇门：所问事项与可选岗位
  // ---------------------------------------------------------------------------

  function jobOptionLabel(j) {
    var t = String((j && (j.title || j.name)) || '未命名岗位');
    var c = String((j && j.company) || '');
    return (c && t.indexOf(c) < 0) ? (t + ' · ' + c) : t;
  }

  function loadJobs() {
    if (state.jobsLoading) return Promise.resolve(state.jobs);
    state.jobsLoading = true;
    var seq = state.seq;
    return fetchJson('/api/jobs').then(function (body) {
      if (seq !== state.seq) return state.jobs;
      state.jobs = (body && Array.isArray(body.jobs)) ? body.jobs : [];
      patchAskJobSelects();
      return state.jobs;
    }).catch(function () {
      // 岗位列表不可用时仍可解读，且不默认关联未知岗位。
      return state.jobs;
    }).finally(function () {
      if (seq === state.seq) state.jobsLoading = false;
    });
  }

  function fillAskJobSelect(sel) {
    clear(sel);
    sel.appendChild(opt('', '不指定岗位'));
    var seen = {};
    function add(j) {
      if (!j || !j.id || seen[String(j.id)]) return;
      seen[String(j.id)] = true;
      sel.appendChild(opt(String(j.id), jobOptionLabel(j)));
    }
    add(state.job);
    (state.jobs || []).forEach(add);
    sel.value = state.questionJobId || '';
    if (sel.value !== (state.questionJobId || '')) {
      sel.value = (state.job && state.job.id) ? String(state.job.id) : '';
      state.questionJobId = sel.value;
    }
  }

  function patchAskJobSelects() {
    if (!state.drawer) return;
    state.drawer.querySelectorAll('select.ox-ask-job').forEach(function (sel) {
      fillAskJobSelect(sel);
    });
  }

  function onAskJobChange(sel) {
    state.questionJobId = sel.value || '';
    if (state.drawer) {
      state.drawer.querySelectorAll('select.ox-ask-job').forEach(function (other) {
        if (other !== sel) other.value = state.questionJobId;
      });
    }
  }

  function resolveAskJob() {
    var id = String(state.questionJobId || '');
    if (!id) return null;
    if (state.job && String(state.job.id) === id) {
      return { id: id, label: String(state.job.title || state.job.name || '') };
    }
    var found = (state.jobs || []).filter(function (j) { return String(j.id) === id; })[0];
    if (!found) return null;
    return { id: id, label: String(found.title || found.name || '') };
  }

  function cleanQuestionText(v) {
    return String(v == null ? '' : v).replace(/[\u0000-\u001f\u007f]/g, ' ').replace(/\s+/g, ' ').trim();
  }

  function shortText(v, n) {
    var s = String(v == null ? '' : v);
    return s.length > n ? s.slice(0, n) + '…' : s;
  }

  function setAskError(module, text) {
    if (!state.drawer) return;
    var err = state.drawer.querySelector('.ox-ask-error[data-ox-ask-error="' + module + '"]');
    if (!err) return;
    err.textContent = text || '';
    err.hidden = !text;
  }

  function requireQuestion(module) {
    var q = cleanQuestionText(state.questionDraft[module]);
    var input = document.getElementById('ox-' + module + '-question');
    var action = module === 'liuyao' ? '起卦' : (module === 'qimen' ? '起盘' : '排盘');
    if (!q) {
      setAskError(module, '请先填写想占问的事情（最多 200 字），再开始' + action + '。');
      if (input) {
        input.setAttribute('aria-invalid', 'true');
        try { input.focus(); } catch (err) { /* ignore */ }
      }
      return '';
    }
    if (q.length > 200) {
      setAskError(module, '所问事项最多 200 字，请精简后再' + action + '。');
      if (input) input.setAttribute('aria-invalid', 'true');
      return '';
    }
    state.questionDraft[module] = q;
    if (input) {
      input.value = q;
      input.removeAttribute('aria-invalid');
    }
    setAskError(module, '');
    return q;
  }

  function resolveQuestionProfile(module) {
    var v = state.questionProfile[module];
    return v === 'job' ? 'job' : 'general';
  }

  function requireQuestionProfile(module) {
    var sel = document.getElementById('ox-' + module + '-profile');
    var v = sel ? sel.value : state.questionProfile[module];
    if (v !== 'job' && v !== 'general') v = 'general';
    state.questionProfile[module] = v;
    return v;
  }

  function makeAskFields(module) {
    var wrap = el('div', 'ox-ask');
    var qf = el('div', 'ox-field ox-ask-question-field');
    var qlab = el('label', 'ox-label', '所问事项（必填，最多 200 字）');
    qlab.htmlFor = 'ox-' + module + '-question';
    qf.appendChild(qlab);
    var ta = document.createElement('textarea');
    ta.id = 'ox-' + module + '-question';
    ta.className = 'ox-input ox-ask-question';
    ta.rows = 2;
    ta.maxLength = 200;
    var askPlaceholders = {
      liuyao: '例如：这件事我该先从哪里着手？',
      qimen: '例如：这次沟通还有哪些情况需要先确认？',
      bazi: '例如：结合我的盘面，今年该先发挥什么优势？',
      ziwei: '例如：接下来几个月我该优先留意哪些方面？'
    };
    ta.placeholder = askPlaceholders[module] || '例如：这件事我该先从哪里着手？';
    ta.value = state.questionDraft[module] || '';
    ta.setAttribute('aria-required', 'true');
    ta.setAttribute('aria-describedby', 'ox-' + module + '-question-hint');
    ta.addEventListener('input', function () {
      state.questionDraft[module] = ta.value;
      ta.removeAttribute('aria-invalid');
      setAskError(module, '');
    });
    qf.appendChild(ta);
    var qhint = el('p', 'ox-ask-hint', '写一件具体、近期的事；同一问题一事一占。只作语境，不预测成败或录用。只有你手动开启并点「生成白话解读」时，所问文本才会随脱敏盘面发给 AI；默认不发送。');
    qhint.id = 'ox-' + module + '-question-hint';
    qf.appendChild(qhint);
    var qerr = el('p', 'ox-form-error ox-ask-error', '');
    qerr.hidden = true;
    qerr.setAttribute('role', 'alert');
    qerr.setAttribute('data-ox-ask-error', module);
    qf.appendChild(qerr);
    wrap.appendChild(qf);

    var pf = el('div', 'ox-field ox-ask-profile-field');
    var plab = el('label', 'ox-label', '问事口径');
    plab.htmlFor = 'ox-' + module + '-profile';
    pf.appendChild(plab);
    var psel = document.createElement('select');
    psel.id = 'ox-' + module + '-profile';
    psel.className = 'ox-select ox-ask-profile';
    psel.setAttribute('data-ox-ask-profile', module);
    [['general', '通用问事（不限主题，默认）'], ['job', '求职专用']].forEach(function (opt) {
      var o = document.createElement('option');
      o.value = opt[0];
      o.textContent = opt[1];
      psel.appendChild(o);
    });
    psel.value = resolveQuestionProfile(module);
    psel.addEventListener('change', function () {
      state.questionProfile[module] = psel.value === 'job' ? 'job' : 'general';
    });
    pf.appendChild(psel);
    pf.appendChild(el('p', 'ox-ask-hint', '通用问事覆盖财运、工作事业、学业文书、感情、健康、出行、官非、失物、合作竞争等主题；求职专用沿用求职细目。口径只影响取用与解读措辞，不改盘面。'));
    wrap.appendChild(pf);

    var jf = el('div', 'ox-field ox-ask-job-field');
    var jlab = el('label', 'ox-label', '所问岗位（可选）');
    jlab.htmlFor = 'ox-ask-job-' + module;
    jf.appendChild(jlab);
    var sel = document.createElement('select');
    sel.id = 'ox-ask-job-' + module;
    sel.className = 'ox-select ox-ask-job';
    sel.setAttribute('data-ox-ask-job', module);
    fillAskJobSelect(sel);
    sel.addEventListener('change', function () { onAskJobChange(sel); });
    jf.appendChild(sel);
    jf.appendChild(el('p', 'ox-ask-hint', '默认带当前岗位；可选其它已入库岗位，或明确「不指定岗位」。岗位名只用于显示，不发送给 AI。'));
    wrap.appendChild(jf);

    var lockNote = el('p', 'ox-ask-lock-note', '本次起卦已锁定所问事项与岗位；要修改请先点「重新起卦」。');
    lockNote.hidden = !(module === 'liuyao' && (state.liuyaoAsking || state.coinBuffer.length > 0));
    wrap.appendChild(lockNote);
    return wrap;
  }

  function updateAskLock(module) {
    if (!state.drawer) return;
    var panel = state.drawer.querySelector('[data-ox-panel="' + module + '"]');
    if (!panel) return;
    var lock = module === 'liuyao' && (state.liuyaoAsking || state.coinBuffer.length > 0);
    panel.querySelectorAll('.ox-ask-question, .ox-ask-job, .ox-ask-profile').forEach(function (n) { n.disabled = lock; });
    var note = panel.querySelector('.ox-ask-lock-note');
    if (note) note.hidden = !lock;
  }

  function renderAskContext(reading) {
    var box = el('section', 'ox-ask-context');
    box.setAttribute('aria-label', '本次所问');
    var top = el('div', 'ox-ask-context-top');
    top.appendChild(el('span', 'ox-ask-context-label', '本次所问'));
    top.appendChild(el('span', 'ox-ask-context-job', reading.job_label ? ('岗位 · ' + reading.job_label) : '未指定岗位'));
    box.appendChild(top);
    var q = cleanQuestionText(reading.question);
    if (q) box.appendChild(el('p', 'ox-ask-context-q', q));
    else box.appendChild(el('p', 'ox-ask-context-q ox-ask-context-old', '旧记录未填写所问事项。'));
    box.appendChild(el('p', 'ox-ask-context-note', '只作本次解读的语境，不改变盘面，也不预测成败或录用结果。'));
    return box;
  }

  // ---------------------------------------------------------------------------
  // 命主信息（仅八字/紫微，默认打码，眼睛按钮切换；分享图另行默认打码）
  // ---------------------------------------------------------------------------

  var PERSONAL_MASK = '＊＊＊';
  var PERSONAL_ZODIAC = ['鼠', '牛', '虎', '兔', '龙', '蛇', '马', '羊', '猴', '鸡', '狗', '猪'];
  var PERSONAL_SIGNS = ['摩羯座', '水瓶座', '双鱼座', '白羊座', '金牛座', '双子座', '巨蟹座', '狮子座', '处女座', '天秤座', '天蝎座', '射手座', '摩羯座'];
  var PERSONAL_SIGN_STARTS = [20, 19, 21, 20, 21, 22, 23, 23, 23, 24, 23, 22];

  function profileById(id) {
    if (!id) return null;
    for (var i = 0; i < state.profiles.length; i++) {
      if (state.profiles[i] && state.profiles[i].id === id) return state.profiles[i];
    }
    return null;
  }

  function personalName(reading) {
    var p = profileById(reading && reading.profile_id);
    return (p && p.label) || (reading && reading.profile_label) || '';
  }

  function personalGender(value) {
    if (value === 'male') return '男';
    if (value === 'female') return '女';
    return value ? String(value) : '';
  }

  function personalPad2(n) {
    n = Number(n);
    if (!isFinite(n)) return '';
    return n < 10 ? '0' + n : String(n);
  }

  function personalSign(dateText) {
    var m = /^(\d{4})-(\d{1,2})-(\d{1,2})/.exec(String(dateText || ''));
    if (!m) return '';
    var mo = Number(m[2]), da = Number(m[3]);
    if (mo < 1 || mo > 12) return '';
    return da < PERSONAL_SIGN_STARTS[mo - 1] ? PERSONAL_SIGNS[mo - 1] : PERSONAL_SIGNS[mo];
  }

  function personalZodiacOf(reading, board) {
    if (board.zodiac) return String(board.zodiac);
    var lunarYear = board.lunar_year;
    if (!lunarYear && board.raw_dates && board.raw_dates.lunarDate) {
      lunarYear = board.raw_dates.lunarDate.lunarYear;
    }
    if (lunarYear) {
      var n = Number(lunarYear);
      if (isFinite(n) && n) return PERSONAL_ZODIAC[((Math.round(n) - 4) % 12 + 12) % 12] || '';
    }
    var yp = board.pillars && board.pillars.year;
    if (yp && yp.branch) {
      var bi = '子丑寅卯辰巳午未申酉戌亥'.indexOf(yp.branch);
      if (bi >= 0) return PERSONAL_ZODIAC[bi];
    }
    return '';
  }

  function personalSignOf(reading, board) {
    if (reading.module === 'ziwei' && board.sign) return String(board.sign);
    var dateText = reading.module === 'ziwei' ? board.solar_date : (board.civil_datetime || board.solar);
    return personalSign(dateText);
  }

  function personalBirthText(reading, board) {
    if (reading.module === 'bazi') {
      var dt = board.civil_datetime || board.solar || '';
      return String(dt) + (board.lunar ? '（农历 ' + board.lunar + '）' : '');
    }
    if (reading.module === 'ziwei') {
      var tm = '';
      if (board.hour !== undefined && board.hour !== null && board.minute !== undefined && board.minute !== null) {
        tm = personalPad2(board.hour) + ':' + personalPad2(board.minute);
      }
      if (!tm) tm = board.time_range || board.time || '';
      var txt = String(board.solar_date || '') + (tm ? ' ' + tm : '');
      if (board.lunar_date) txt += '（农历 ' + board.lunar_date + '）';
      return txt;
    }
    return '';
  }

  function renderPersonalCard(reading) {
    if (!reading || (reading.module !== 'bazi' && reading.module !== 'ziwei')) return null;
    var board = reading.board || {};
    var profile = profileById(reading.profile_id);
    var name = personalName(reading);
    var gender = personalGender(board.gender || (profile && profile.gender));
    var zodiac = personalZodiacOf(reading, board);
    var sign = personalSignOf(reading, board);
    var birth = personalBirthText(reading, board);
    var n = el('section', 'ox-personal');
    n.setAttribute('aria-label', '命主信息');
    var head = el('div', 'ox-personal-head');
    head.appendChild(el('span', 'ox-personal-title', '命主信息'));
    var eye = el('button', 'ox-eye-btn is-off');
    eye.type = 'button';
    var glyph = el('span', 'ox-eye-glyph', '👁');
    glyph.setAttribute('aria-hidden', 'true');
    eye.appendChild(glyph);
    eye.setAttribute('aria-label', '显示个人信息');
    eye.setAttribute('aria-pressed', 'false');
    eye.title = '显示个人信息';
    head.appendChild(eye);
    n.appendChild(head);
    var grid = el('div', 'ox-personal-grid');
    var entries = [];
    function addEntry(label, value, wide) {
      var row = el('div', 'ox-personal-item' + (wide ? ' is-wide' : ''));
      row.appendChild(el('span', 'ox-personal-k', label));
      var val = el('span', 'ox-personal-v', '');
      val.setAttribute('data-ox-private', '1');
      row.appendChild(val);
      grid.appendChild(row);
      var entry = { node: val, value: value ? String(value) : '' };
      entries.push(entry);
      return entry;
    }
    var nameEntry = addEntry('姓名', name);
    addEntry('性别', gender);
    addEntry('生肖', zodiac);
    addEntry('星座', sign);
    addEntry('生辰', birth, true);
    n.appendChild(grid);
    n.appendChild(el('p', 'ox-personal-note', '姓名、性别、生肖、星座、生辰默认打码；点击眼睛显示或隐藏，分享图默认也不显示个人信息。'));
    var revealed = false;
    function paint() {
      entries.forEach(function (entry) {
        if (!entry.value) entry.node.textContent = '—';
        else entry.node.textContent = revealed ? entry.value : PERSONAL_MASK;
      });
      eye.className = 'ox-eye-btn ' + (revealed ? 'is-on' : 'is-off');
      eye.setAttribute('aria-pressed', revealed ? 'true' : 'false');
      eye.setAttribute('aria-label', revealed ? '隐藏个人信息' : '显示个人信息');
      eye.title = revealed ? '隐藏个人信息' : '显示个人信息';
    }
    eye.addEventListener('click', function () { revealed = !revealed; paint(); });
    paint();
    if (!name && reading.profile_id) {
      loadProfiles().then(function () {
        var p = profileById(reading.profile_id);
        if (!p || !p.label) return;
        nameEntry.value = String(p.label);
        paint();
      }).catch(function () {});
    }
    return n;
  }

  // ---------------------------------------------------------------------------
  // 通用结果渲染（AI + 分享 + 本地建议）
  // ---------------------------------------------------------------------------

  function renderReadingResult(panel, reading) {
    clear(panel);
    state.currentReading = reading;
    state.shareShowPersonal = false;
    adoptAIReading(reading);
    var wrap = el('div', 'ox-result');
    wrap.appendChild(resultHeader(reading));
    var askContext = renderAskContext(reading);
    if (askContext) wrap.appendChild(askContext);
    var personal = renderPersonalCard(reading);
    if (personal) wrap.appendChild(personal);
    var board = el('div', 'ox-board');
    var rendered = renderBoard(reading.module, reading.board);
    board.appendChild(rendered.node);
    wrap.appendChild(board);
    // 专业盘解（本地规则推导）只在新读数带 board.professional 时出现；旧读数不渲染空块。
    var professional = renderProfessional(reading);
    if (professional) wrap.appendChild(professional);
    if (reading.warnings && reading.warnings.length) {
      var w = el('div', 'ox-warnings');
      w.appendChild(el('div', 'ox-warnings-title', '排盘说明'));
      reading.warnings.forEach(function (x) { w.appendChild(el('p', 'ox-warning', String(x))); });
      wrap.appendChild(w);
    }
    if (reading.rule_tags && reading.rule_tags.length) {
      var rt = el('div', 'ox-tags');
      reading.rule_tags.forEach(function (x) { rt.appendChild(el('span', 'ox-tag', stripLineValueNumbers(x))); });
      wrap.appendChild(rt);
    }
    wrap.appendChild(renderLocal(reading.local));
    wrap.appendChild(renderAI(reading));
    wrap.appendChild(renderShare(reading));
    panel.appendChild(wrap);
  }

  function resultHeader(reading) {
    var h = el('div', 'ox-result-head');
    var t = el('div', 'ox-result-title-wrap');
    t.appendChild(el('span', 'ox-result-title', reading.title || moduleLabel(reading.module)));
    t.appendChild(el('span', 'ox-result-meta', moduleLabel(reading.module) + ' · ' + fmtDateTime(reading.created_at)));
    h.appendChild(t);
    var actions = el('div', 'ox-result-actions');
    actions.appendChild(btn('ox-btn ox-btn-ghost ox-btn-sm', '再排一次', function () { resetModulePanel(); }));
    h.appendChild(actions);
    return h;
  }

  function resetModulePanel() {
    state.currentReading = null;
    if (state.currentModule === 'liuyao') state.coinBuffer = [];
    refreshCurrent();
  }

  function renderLocal(local) {
    local = local || {};
    var n = el('div', 'ox-local');
    n.appendChild(el('div', 'ox-section-title', '本地提醒（确定性，非命理结论）'));
    var summary = el('p', 'ox-local-summary', local.summary || '');
    n.appendChild(summary);
    function group(title, items, cls) {
      if (!items || !items.length) return;
      var g = el('div', 'ox-local-group ' + cls);
      g.appendChild(el('div', 'ox-local-group-title', title));
      items.forEach(function (x) { g.appendChild(el('p', 'ox-local-item', String(x))); });
      n.appendChild(g);
    }
    group('优势面', local.strengths, 'ox-lg-good');
    group('注意面', local.cautions, 'ox-lg-caution');
    group('面试准备', local.interview_tips, 'ox-lg-tip');
    group('行动建议', local.suggestions, 'ox-lg-suggest');
    return n;
  }

  function renderAI(reading) {
    var n = el('div', 'ox-ai');
    var rec = aiRec(reading);
    var enabled = !!(rec && rec.desired);
    reading.ai = Object.assign({}, reading.ai || {}, { enabled: enabled });
    var head = el('div', 'ox-ai-head');
    var label = el('label', 'ox-switch');
    var input = document.createElement('input');
    input.type = 'checkbox';
    input.checked = enabled;
    input.addEventListener('change', function () { onToggleAI(reading, input.checked); });
    var slider = el('span', 'ox-switch-slider');
    label.appendChild(input);
    label.appendChild(slider);
    head.appendChild(el('span', 'ox-ai-title', 'AI 白话（默认关）'));
    label.appendChild(el('span', 'ox-switch-label', enabled ? '已开启' : '已关闭'));
    head.appendChild(label);
    n.appendChild(head);

    var body = el('div', 'ox-ai-body');
    body.setAttribute('aria-live', 'polite');
    appendAIBody(body, reading);
    n.appendChild(body);
    if (enabled) n.appendChild(makeAIGenBtn(reading));
    renderAIError(n, reading);
    setAIBusyOnNode(n, reading);
    n.appendChild(renderFollowupSection(reading));
    return n;
  }

  function appendAIBody(body, reading) {
    var ai = reading.ai || {};
    var hasSummary = ai.status === 'ok' && ai.text && ai.text.summary;
    if (hasSummary) {
      // 关闭 AI 只停止后续调用，不清除已经生成的白话；保留旧文字并明确标为上次结果。
      if (!ai.enabled) body.appendChild(el('p', 'ox-ai-hint', 'AI 已关闭 · 以下保留上次生成的白话，不再调用 AI'));
      appendAISummary(body, ai.text.summary);
      if (Array.isArray(ai.text.tips)) {
        var ul = el('ol', 'ox-ai-tips');
        ai.text.tips.forEach(function (t) { ul.appendChild(el('li', null, String(t))); });
        body.appendChild(ul);
      }
    } else if (ai.enabled && ai.status === 'fallback') {
      body.appendChild(el('p', 'ox-ai-fallback', ai.error || 'AI 暂不可用，已保留本地文案'));
    } else if (ai.enabled) {
      body.appendChild(el('p', 'ox-ai-hint', '已开启 · 点击「生成白话解读」开始'));
    } else {
      body.appendChild(el('p', 'ox-ai-hint', '未开启 · 开启后需手动点「生成白话解读」才会调用 AI'));
    }
  }

  // 新解读按空行分成四段；旧记录只有一段纯文本，也照常显示。
  function appendAISummary(body, summary) {
    var text = String(summary || '').replace(/\r\n?/g, '\n').trim();
    var blocks = text.split(/\n{2,}/).map(function (b) { return b.trim(); }).filter(Boolean);
    if (blocks.length <= 1) {
      body.appendChild(el('p', 'ox-ai-text', text));
      return;
    }
    var wrap = el('div', 'ox-ai-text ox-ai-sections');
    blocks.forEach(function (block) {
      var m = block.match(/^(【[^】]{1,24}】)\s*([\s\S]*)$/);
      var p = el('p', 'ox-ai-para');
      if (m) {
        p.appendChild(el('strong', 'ox-ai-para-title', m[1]));
        p.appendChild(document.createTextNode(m[2] ? '\n' + m[2] : ''));
      } else {
        p.textContent = block;
      }
      wrap.appendChild(p);
    });
    body.appendChild(wrap);
  }

  function makeAIGenBtn(reading) {
    var genBtn = btn('ox-btn ox-btn-ghost ox-btn-sm ox-ai-gen', '生成白话解读', function () {
      // 不把它 disabled：原生按钮一禁用就会把键盘焦点丢到 body。
      // 用 data 标记防重复提交，焦点留在按钮上，Esc/Tab 的焦点仍留在弹层内。
      if (genBtn.dataset.busy === '1') return;
      genBtn.dataset.busy = '1';
      genBtn.setAttribute('aria-busy', 'true');
      genBtn.textContent = '生成中…';
      onGenerateAI(reading, genBtn);
    });
    genBtn.dataset.busy = '0';
    return genBtn;
  }

  function aiRec(reading) {
    if (!reading || !reading.id) return null;
    var rec = state.aiOps[reading.id];
    if (!rec) {
      rec = state.aiOps[reading.id] = {
        desired: !!((reading.ai || {}).enabled),
        version: 0,
        gen: null, // {version} 正在等待服务端响应
        genQueued: false, // 旧版本在途时新点的生成，等旧请求收尾再发
        offInFlight: false,
        offDirty: false,
        error: '',
        followupBusy: false,
        followupDraft: '',
        followupError: '',
      };
    }
    return rec;
  }

  // 以 reading ID 为键保留意图版本：重开记录时不能被旧响应或服务端旧状态反转开关。
  function adoptAIReading(reading) {
    var rec = aiRec(reading);
    if (!rec) return;
    var busy = !!(rec.gen || rec.genQueued || rec.offInFlight || rec.offDirty);
    if (busy) {
      reading.ai = Object.assign({}, reading.ai || {}, { enabled: rec.desired });
    } else {
      rec.desired = !!((reading.ai || {}).enabled);
      rec.version = (rec.version || 0) + 1;
    }
  }

  function aiBusy(rec) { return !!(rec && (rec.gen || rec.genQueued)); }

  function aiCanGenerate(rec) {
    return !!(rec && rec.desired && !rec.followupBusy && !rec.genQueued &&
      !(rec.gen && rec.gen.version === rec.version));
  }

  function aiErrorText(e) {
    var name = e && e.name;
    var msg = (e && e.message) || '';
    if (name === 'AbortError' || /abort|timed?\s*out|timeout|超时/i.test(msg)) {
      return 'AI 生成等待超时，暂未展示白话文本。盘面与本地提醒已保存，可先回看记录，稍后再试。';
    }
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      return '当前设备处于离线状态，AI 暂未生成。盘面与本地提醒已保存，可联网后重试，或先回看记录。';
    }
    return 'AI 生成失败：' + (msg || '网络异常') + '。盘面与本地提醒已保存，可重试或先回看记录。';
  }

  function renderAIError(aiNode, reading) {
    var old = aiNode.querySelector('.ox-ai-error');
    if (old && old.parentNode) old.parentNode.removeChild(old);
    var rec = state.aiOps[reading.id];
    if (!rec || !rec.error) return;
    var err = el('p', 'ox-ai-error', rec.error);
    err.setAttribute('role', 'alert');
    var body = aiNode.querySelector('.ox-ai-body');
    if (body && body.parentNode === aiNode) aiNode.insertBefore(err, body.nextSibling);
    else aiNode.appendChild(err);
  }

  function setAIBusyOnNode(aiNode, reading) {
    var rec = state.aiOps[reading.id];
    var genBtn = aiNode.querySelector('.ox-ai-gen');
    if (!genBtn) return;
    var busy = aiBusy(rec);
    var can = aiCanGenerate(rec);
    genBtn.dataset.busy = can ? '0' : '1';
    if (busy) genBtn.setAttribute('aria-busy', 'true'); else genBtn.removeAttribute('aria-busy');
    genBtn.textContent = (rec && rec.genQueued) ? '排队中…' : (busy ? '生成中…' : '生成白话解读');
    var body = aiNode.querySelector('.ox-ai-body');
    if (body) body.setAttribute('aria-busy', busy ? 'true' : 'false');
  }

  function syncAIBusyFor(id) {
    if (!state.drawer || !state.currentReading || state.currentReading.id !== id) return;
    var panel = state.drawer.querySelector('[data-ox-panel="' + state.currentModule + '"]');
    var aiNode = panel && panel.querySelector('.ox-ai');
    if (aiNode) setAIBusyOnNode(aiNode, state.currentReading);
  }

  function onToggleAI(reading, on) {
    // 开关只改本页的“是否准备生成”，不调用模型；仅下方「生成白话解读」按钮才 POST enabled:true。
    on = !!on;
    var rec = aiRec(reading);
    if (!rec) return;
    rec.desired = on;
    rec.version++;
    rec.genQueued = false; // 关闭会取消尚未发出的排队生成
    rec.error = '';
    if (on) rec.offDirty = false; else rec.offDirty = true;
    if (state.currentReading && state.currentReading.id === reading.id) {
      state.currentReading.ai = Object.assign({}, state.currentReading.ai || {}, { enabled: !!on });
      refreshAISection(state.currentReading);
    }
    if (on) return;
    aiPumpOff(reading.id);
  }

  function aiPumpOff(id) {
    var rec = state.aiOps[id];
    if (!rec || rec.desired || rec.offInFlight || rec.gen || !rec.offDirty) return;
    rec.offInFlight = true;
    rec.offDirty = false;
    writeGuard().then(function () {
      return apiWrite('POST', '/readings/' + id + '/ai', { enabled: false });
    }).then(function (body) {
      var r = body && body.reading;
      if (!r) throw new Error('AI 响应异常');
      rec.offInFlight = false;
      if (state.currentReading && state.currentReading.id === id && !rec.desired && !rec.gen) {
        state.currentReading.ai = Object.assign({}, state.currentReading.ai || {}, { enabled: false });
        refreshAISection(state.currentReading);
      }
      if (rec.offDirty && !rec.desired && !rec.gen) aiPumpOff(id);
      else if (rec.genQueued && rec.desired && !rec.offInFlight && !rec.gen) aiStartGen(id);
    }).catch(function () {
      rec.offInFlight = false;
      if (!rec.desired) {
        rec.offDirty = true;
        if (state.currentReading && state.currentReading.id === id) {
          rec.error = '关闭状态暂未同步到本机服务，请刷新页面后确认。';
          refreshAISection(state.currentReading);
        }
      }
      if (rec.genQueued && rec.desired && !rec.offInFlight && !rec.gen) aiStartGen(id);
    });
  }

  function onGenerateAI(reading, genBtn) {
    var rec = aiRec(reading);
    if (!rec || !rec.desired || rec.followupBusy) return;
    var followups = (reading.ai && reading.ai.followups) || [];
    if (followups.length && !window.confirm('重新生成白话初读会清空已有的 ' + followups.length + ' 条追问记录，确定继续吗？')) return;
    // 同一意图版本重复点击：忽略，不发起第二条请求，也不提前恢复按钮。
    if (rec.gen && rec.gen.version === rec.version) { syncAIBusyFor(reading.id); return; }
    if (rec.genQueued) { syncAIBusyFor(reading.id); return; }
    rec.genQueued = true;
    rec.error = '';
    if (state.currentReading && state.currentReading.id === reading.id) {
      refreshAISection(state.currentReading); // 清掉上一次错误并进入排队/生成态
    }
    aiStartGen(reading.id);
  }

  function aiStartGen(id) {
    var rec = state.aiOps[id];
    if (!rec || !rec.desired || rec.gen || !rec.genQueued) return;
    // 关闭请求仍在途时先排队：同一 reading 不允许并发两条 AI 写请求。
    if (rec.offInFlight) { syncAIBusyFor(id); return; }
    rec.genQueued = false;
    var gen = { version: rec.version };
    rec.gen = gen;
    rec.error = '';
    syncAIBusyFor(id);
    writeGuard().then(function () {
      return apiWrite('POST', '/readings/' + id + '/ai', { enabled: true });
    }).then(function (body) {
      var r = body && body.reading;
      if (!r) throw new Error('AI 响应异常');
      if (rec.gen !== gen) return;
      rec.gen = null;
      var cur = state.currentReading && state.currentReading.id === id ? state.currentReading : null;
      if (cur && rec.desired && rec.version === gen.version) {
        state.currentReading = r;
        refreshAISection(state.currentReading);
      } else if (cur) {
        // 开关已关或意图版本已更新：旧响应作废，只保留旧文字，绝不反转开关或提前恢复按钮。
        cur.ai = Object.assign({}, cur.ai || {}, { enabled: rec.desired });
        if (rec.desired) refreshAISection(cur);
      }
      if (!rec.desired) {
        rec.offDirty = true;
        if (!rec.gen) aiPumpOff(id);
      } else if (rec.genQueued) {
        aiStartGen(id);
      } else {
        syncAIBusyFor(id);
      }
    }).catch(function (e) {
      if (rec.gen !== gen) return;
      rec.gen = null;
      var valid = rec.desired && rec.version === gen.version;
      if (valid && !rec.genQueued) {
        rec.error = aiErrorText(e);
        if (state.currentReading && state.currentReading.id === id) {
          state.currentReading.ai = Object.assign({}, state.currentReading.ai || {}, { enabled: true });
          refreshAISection(state.currentReading);
        }
      }
      if (!rec.desired) {
        rec.offDirty = true;
        aiPumpOff(id);
      } else if (rec.genQueued) {
        aiStartGen(id);
      } else if (!valid) {
        syncAIBusyFor(id);
      }
    });
  }

  function refreshAISection(reading) {
    // 原地更新 AI 卡里的状态/正文/按钮，不替换开关和输入控件：
    // 保住抽屉 scrollTop、其它区块，以及正在操作开关的键盘/鼠标焦点。
    var panel = state.drawer && state.drawer.querySelector('[data-ox-panel="' + state.currentModule + '"]');
    var aiNode = panel && panel.querySelector('.ox-ai');
    var body = aiNode && aiNode.querySelector('.ox-ai-body');
    if (!aiNode || !body || !reading) return;
    var rec = aiRec(reading);
    var enabled = !!(rec && rec.desired);
    reading.ai = Object.assign({}, reading.ai || {}, { enabled: enabled });
    var ai = reading.ai || {};
    var input = aiNode.querySelector('input[type="checkbox"]');
    if (input) input.checked = !!ai.enabled;
    var switchLabel = aiNode.querySelector('.ox-switch-label');
    if (switchLabel) switchLabel.textContent = enabled ? '已开启' : '已关闭';
    clear(body);
    appendAIBody(body, reading);
    var genBtn = aiNode.querySelector('.ox-ai-gen');
    if (enabled) {
      if (!genBtn) {
        genBtn = makeAIGenBtn(reading);
        aiNode.appendChild(genBtn);
      }
    } else if (genBtn) {
      genBtn.parentNode.removeChild(genBtn);
    }
    renderAIError(aiNode, reading);
    setAIBusyOnNode(aiNode, reading);
    refreshFollowupSection(reading, false);
    refreshShareAiOption(reading);
  }

  // 追问属于同一条 reading 的 AI 线程，但不覆盖初读文本，也不重排盘。
  // 独立放在 .ox-ai 内、初读按钮之后；不进入会被刷新重建的 .ox-ai-body。
  function aiHasInitialSummary(reading) {
    var ai = (reading && reading.ai) || {};
    return ai.status === 'ok' && ai.text && ai.text.summary;
  }

  function followupFormVisible(reading, rec) {
    return !!(rec && rec.desired && aiHasInitialSummary(reading) &&
      !rec.gen && !rec.genQueued && !rec.offInFlight && !rec.offDirty);
  }

  function followupCanSend(reading, rec) {
    return followupFormVisible(reading, rec) && !rec.followupBusy;
  }

  function followupHint(reading, rec) {
    if (!rec || !rec.desired) return 'AI 已关闭 · 开启并生成白话解读后，可继续追问。';
    if (rec.followupBusy) return '正在等待这次追问的回答…';
    if (rec.gen || rec.genQueued) return '正在生成白话解读，完成后可继续追问。';
    if (!aiHasInitialSummary(reading)) return '先点「生成白话解读」完成初读，再继续追问。';
    return '追问只针对这条解读；不会重排盘、重摇六爻或改写所问。';
  }

  function followupErrorText(e) {
    var name = e && e.name;
    var msg = (e && e.message) || '';
    if (name === 'AbortError' || /abort|timed?\s*out|timeout|超时/i.test(msg)) {
      return '追问等待超时，暂未显示回答。原解读和已有追问已保留，可稍后重试。';
    }
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      return '当前设备处于离线状态，追问暂未发送。原解读和已有追问已保留，可联网后重试。';
    }
    return '追问失败：' + (msg || '网络异常') + '。原解读和已有追问已保留，可重试。';
  }

  function renderFollowupThread(thread, reading) {
    var ai = reading.ai || {};
    var list = Array.isArray(ai.followups) ? ai.followups : [];
    list.forEach(function (item) {
      if (!item || !item.question) return;
      var userMsg = el('div', 'ox-ai-msg ox-ai-msg-user');
      userMsg.appendChild(el('div', 'ox-ai-msg-role', '你问'));
      userMsg.appendChild(el('p', 'ox-ai-msg-text', String(item.question)));
      thread.appendChild(userMsg);
      var aMsg = el('div', 'ox-ai-msg ox-ai-msg-assistant');
      aMsg.appendChild(el('div', 'ox-ai-msg-role', 'AI 回答'));
      if (item.status === 'ok' && item.answer && item.answer.summary) {
        var answer = el('div', 'ox-ai-msg-answer');
        appendAISummary(answer, item.answer.summary);
        if (Array.isArray(item.answer.tips) && item.answer.tips.length) {
          var ol = el('ol', 'ox-ai-tips');
          item.answer.tips.forEach(function (t) { ol.appendChild(el('li', null, String(t))); });
          answer.appendChild(ol);
        }
        aMsg.appendChild(answer);
      } else {
        var failed = el('p', 'ox-ai-followup-error', item.error || '这次追问没有生成回答，请稍后重试。');
        failed.setAttribute('role', 'alert');
        aMsg.appendChild(failed);
      }
      thread.appendChild(aMsg);
    });
  }

  function renderFollowupSection(reading) {
    var rec = aiRec(reading);
    var section = el('section', 'ox-ai-followup');
    section.setAttribute('aria-label', '继续追问');
    section.appendChild(el('div', 'ox-ai-followup-title', '继续追问'));
    var hint = el('p', 'ox-ai-followup-hint', followupHint(reading, rec));
    hint.id = 'ox-ai-followup-hint-' + reading.id;
    section.appendChild(hint);
    var thread = el('div', 'ox-ai-thread');
    thread.setAttribute('role', 'log');
    thread.setAttribute('aria-live', 'polite');
    thread.setAttribute('aria-label', 'AI 追问记录');
    renderFollowupThread(thread, reading);
    section.appendChild(thread);
    if (rec.followupError) {
      var err = el('p', 'ox-ai-followup-error', rec.followupError);
      err.setAttribute('role', 'alert');
      section.appendChild(err);
    }
    if (followupFormVisible(reading, rec)) {
      var form = el('div', 'ox-ai-followup-form');
      var label = el('label', 'ox-label', '继续追问（最多 200 字）');
      var inputId = 'ox-ai-followup-input-' + reading.id;
      label.htmlFor = inputId;
      form.appendChild(label);
      var ta = document.createElement('textarea');
      ta.id = inputId;
      ta.className = 'ox-input ox-ai-followup-input';
      ta.rows = 2;
      ta.maxLength = 200;
      ta.placeholder = '例如：那接下来一周，我具体先做哪一步？';
      ta.value = rec.followupDraft || '';
      ta.readOnly = !!rec.followupBusy;
      ta.setAttribute('aria-describedby', 'ox-ai-followup-note-' + reading.id);
      ta.addEventListener('input', function () { rec.followupDraft = ta.value; });
      form.appendChild(ta);
      var note = el('p', 'ox-ai-followup-note', '只发送这条追问、原盘和已有回答；追问可能包含个人信息，请确认后再发。');
      note.id = 'ox-ai-followup-note-' + reading.id;
      form.appendChild(note);
      var canSend = followupCanSend(reading, rec);
      var send = btn('ox-btn ox-btn-primary ox-btn-sm ox-ai-followup-send', rec.followupBusy ? '发送中…' : '发送追问', function () {
        if (send.dataset.busy === '1') return;
        onSendFollowup(reading, ta);
      });
      send.dataset.busy = (rec.followupBusy || !canSend) ? '1' : '0';
      if (rec.followupBusy) send.setAttribute('aria-busy', 'true');
      form.appendChild(send);
      section.appendChild(form);
    }
    return section;
  }

  function refreshFollowupSection(reading, focusInput) {
    if (!state.drawer || !reading) return;
    var panel = state.drawer.querySelector('[data-ox-panel="' + state.currentModule + '"]');
    var aiNode = panel && panel.querySelector('.ox-ai');
    if (!aiNode) return;
    var old = aiNode.querySelector('.ox-ai-followup');
    var activeInside = !!(old && document.activeElement && old.contains(document.activeElement));
    var next = renderFollowupSection(reading);
    if (old && old.parentNode === aiNode) aiNode.replaceChild(next, old);
    else aiNode.appendChild(next);
    if (focusInput || activeInside) {
      var ta = next.querySelector('.ox-ai-followup-input');
      if (ta) {
        try { ta.focus({ preventScroll: true }); }
        catch (e) { try { ta.focus(); } catch (e2) {} }
      }
    }
  }

  function onSendFollowup(reading, ta) {
    var rec = aiRec(reading);
    if (!rec || !rec.desired || rec.followupBusy) return;
    var q = cleanQuestionText(ta && ta.value);
    if (!aiHasInitialSummary(reading)) {
      rec.followupError = '请先点「生成白话解读」完成初读，再继续追问。';
      refreshFollowupSection(reading, true);
      return;
    }
    if (!q) {
      rec.followupError = '请先填写想追问的问题（最多 200 字）。';
      refreshFollowupSection(reading, true);
      return;
    }
    if (q.length > 200) {
      rec.followupError = '追问最多 200 字，请精简后再试。';
      refreshFollowupSection(reading, true);
      return;
    }
    rec.followupDraft = q;
    rec.followupError = '';
    rec.followupBusy = true;
    syncAIBusyFor(reading.id);
    refreshFollowupSection(reading, true);
    writeGuard().then(function () {
      return apiWrite('POST', '/readings/' + reading.id + '/ai/followup', { question: q });
    }).then(function (body) {
      var r = body && body.reading;
      if (!r) throw new Error('追问响应异常');
      rec.followupBusy = false;
      var cur = state.currentReading && state.currentReading.id === reading.id ? state.currentReading : null;
      if (cur) {
        var list = r.ai && Array.isArray(r.ai.followups) ? r.ai.followups : [];
        var latest = list.length ? list[list.length - 1] : null;
        cur.ai = Object.assign({}, r.ai || {}, { enabled: !!rec.desired });
        if (latest && latest.status === 'ok') {
          rec.followupDraft = '';
          rec.followupError = '';
        } else {
          // 服务端已把这次 fallback 作为一条追问回答持久化，线程里会显示
          // 该条错误；不要再在输入框旁重复同一句提示。
          rec.followupError = '';
        }
        refreshFollowupSection(cur, true);
        syncAIBusyFor(reading.id);
      }
    }).catch(function (e) {
      rec.followupBusy = false;
      rec.followupError = followupErrorText(e);
      if (state.currentReading && state.currentReading.id === reading.id) {
        refreshFollowupSection(state.currentReading, true);
        syncAIBusyFor(reading.id);
      }
    });
  }

  function shareAiAvailable(reading) {
    return aiHasInitialSummary(reading);
  }

  function latestShareReading(reading) {
    if (reading && state.currentReading && state.currentReading.id === reading.id) return state.currentReading;
    return reading;
  }

  function shareReadingWithoutAI(reading) {
    var copy = Object.assign({}, reading || {});
    var ai = (reading && reading.ai) || {};
    copy.ai = Object.assign({}, ai, { status: 'share_excluded_by_user', text: null });
    return copy;
  }

  function refreshShareAiOption(reading) {
    // AI 是手动生成后才有的：初读成功后，同一结果页的分享选项要立即出现；
    // 保留用户已经手动作出的勾选，未勾选时图片不画 AI。
    if (!state.drawer) return;
    var panel = state.drawer.querySelector('[data-ox-panel="' + state.currentModule + '"]');
    var opt = panel && panel.querySelector('.ox-share-ai-opt');
    if (!opt) return;
    var hasAi = shareAiAvailable(reading);
    var wasHidden = opt.hidden;
    opt.hidden = !hasAi;
    var input = opt.querySelector('input[type="checkbox"]');
    if (!input) return;
    input.disabled = !hasAi;
    if (!hasAi) input.checked = false;
    else if (wasHidden) input.checked = true;
  }

  function renderShare(reading) {
    state.shareShowPersonal = false;
    var n = el('div', 'ox-share');
    n.appendChild(el('div', 'ox-section-title', '分享图（含盘面与解读）'));
    n.appendChild(el('p', 'ox-share-note', 'PNG 长图会带上所问事项、盘面与本地解读；已生成 AI 白话时可按下方勾选是否加入。所问可能包含个人信息，请确认后再发送；岗位默认不带，勾选后才显示。'));
    n.appendChild(el('p', 'ox-share-note', '姓名、性别、生辰等个人信息默认打码；勾选「分享图显示个人信息」后才会在长图中显示。'));
    var opts = el('div', 'ox-share-opts');
    var aiHas = shareAiAvailable(reading);
    var aiLab = el('label', 'ox-check ox-share-ai-opt');
    aiLab.hidden = !aiHas;
    var aiCb = document.createElement('input');
    aiCb.type = 'checkbox';
    aiCb.className = 'ox-share-ai-cb';
    aiCb.checked = aiHas;
    aiCb.disabled = !aiHas;
    aiLab.appendChild(aiCb);
    aiLab.appendChild(el('span', 'ox-check-box'));
    aiLab.appendChild(el('span', 'ox-check-label', '包含 AI 解读（默认开）'));
    opts.appendChild(aiLab);
    var lab = el('label', 'ox-check');
    var cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = false;
    var mark = el('span', 'ox-check-box');
    lab.appendChild(cb);
    lab.appendChild(mark);
    lab.appendChild(el('span', 'ox-check-label', '包含岗位信息（默认关）'));
    opts.appendChild(lab);
    var pLab = el('label', 'ox-check ox-share-personal-opt');
    var pcb = document.createElement('input');
    pcb.type = 'checkbox';
    pcb.className = 'ox-share-personal-cb';
    pcb.checked = false;
    pcb.addEventListener('change', function () { state.shareShowPersonal = !!pcb.checked; });
    pLab.appendChild(pcb);
    pLab.appendChild(el('span', 'ox-check-box'));
    pLab.appendChild(el('span', 'ox-check-label', '分享图显示个人信息（默认关）'));
    opts.appendChild(pLab);
    n.appendChild(opts);
    var actions = el('div', 'ox-share-actions');
    actions.appendChild(btn('ox-btn ox-btn-primary ox-btn-sm', '生成 PNG 分享图', function () { onShare(reading, cb.checked, aiCb.checked); }));
    actions.appendChild(btn('ox-btn ox-btn-ghost ox-btn-sm', '复制文字摘要', function () { onShareText(reading, cb.checked); }));
    n.appendChild(actions);
    var preview = el('div', 'ox-share-preview');
    preview.hidden = true;
    n.appendChild(preview);
    return n;
  }

  function shareTextContent(reading, includeJob) {
    var local = reading.local || {};
    var lines = [];
    lines.push(APP_NAME + ' · ' + CARD_TITLE);
    lines.push('模块：' + moduleLabel(reading.module));
    lines.push('盘面：' + (reading.title || ''));
    lines.push('时间：' + fmtDateTime(reading.created_at));
    if (includeJob && reading.job_label) lines.push('岗位：' + reading.job_label);
    lines.push('摘要：' + (local.summary || ''));
    (local.interview_tips || []).slice(0, 3).forEach(function (t, i) { lines.push('建议' + (i + 1) + '：' + t); });
    lines.push(DISCLAIMER);
    return lines.join('\n');
  }

  function onShare(reading, includeJob, includeAI) {
    reading = latestShareReading(reading);
    if (!(includeAI && shareAiAvailable(reading))) reading = shareReadingWithoutAI(reading);
    reading = Object.assign({}, reading);
    reading.share_show_personal = !!state.shareShowPersonal;
    writeGuard().then(function () {
      return apiWrite('POST', '/readings/' + reading.id + '/share', { format: 'png', include_job: includeJob });
    }).then(function (body) {
      var share = body && body.share;
      if (!share) throw new Error('分享响应异常');
      drawShareCanvas(reading, share).then(function (dataUrl) {
        triggerDownload(dataUrl, shareFileName(share));
        showSharePreview(share, dataUrl);
      }).catch(function () {
        // Canvas 失败 → 文字摘要 + 复制
        var text = shareTextContent(reading, includeJob);
        copyText(text).then(function () {
          showShareTextFallback(share, 'PNG 生成失败，已复制文字摘要到剪贴板');
        });
      });
    }).catch(function (e) {
      flashError('分享失败：' + e.message);
    });
  }

  function onShareText(reading, includeJob) {
    reading = latestShareReading(reading);
    writeGuard().then(function () {
      return apiWrite('POST', '/readings/' + reading.id + '/share', { format: 'text', include_job: includeJob });
    }).then(function (body) {
      var share = body && body.share;
      if (!share) throw new Error('分享响应异常');
      var text = shareTextContent(reading, includeJob);
      copyText(text).then(function () {
        showShareTextFallback(share, '文字摘要已复制到剪贴板');
      });
    }).catch(function (e) {
      flashError('分享失败：' + e.message);
    });
  }

  function shareFileName(share) {
    var m = share.module || 'oracle';
    var d = String(share.created_at || '').slice(0, 10);
    return 'youdunzi-' + m + '-' + d + '.png';
  }

  function showSharePreview(share, dataUrl) {
    var panel = state.drawer && state.drawer.querySelector('[data-ox-panel="' + state.currentModule + '"]');
    var prev = panel && $('.ox-share-preview', panel);
    if (!prev) return;
    clear(prev);
    var img = document.createElement('img');
    img.className = 'ox-share-img';
    img.src = dataUrl;
    img.alt = '分享图预览';
    prev.appendChild(img);
    prev.appendChild(el('p', 'ox-share-done', '已生成 PNG 分享图（已触发下载）'));
    prev.hidden = false;
  }

  function showShareTextFallback(share, msg) {
    var panel = state.drawer && state.drawer.querySelector('[data-ox-panel="' + state.currentModule + '"]');
    var prev = panel && $('.ox-share-preview', panel);
    if (!prev) return;
    clear(prev);
    prev.appendChild(el('p', 'ox-share-done', msg));
    prev.hidden = false;
  }

  var SHARE_SANS = '"PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Heiti SC", sans-serif';
  var SHARE_SERIF = '"Songti SC", "STSong", "SimSun", serif';
  var SHARE_INK = '#0d3a30';
  var SHARE_TEXT = '#29453b';
  var SHARE_MUTED = '#687568';
  var SHARE_ORANGE = '#c55a38';
  var SHARE_GREEN = '#0d4136';
  var SHARE_STROKE = '#e0d4ba';
  var SHARE_CARD = '#fffaf0';
  var SHARE_LINE = 'rgba(13,58,48,.13)';

  function shareSetFont(ctx, size, weight, family) {
    ctx.font = (weight || '400') + ' ' + size + 'px ' + (family || SHARE_SANS);
  }

  function shareRoundRect(ctx, x, y, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  function shareWrap(ctx, text, maxWidth) {
    var paras = String(text == null ? '' : text).replace(/\r\n?/g, '\n').split('\n');
    var out = [];
    var noLineStart = '，。、；：！？）》」』】〉”’…,.!?;:%)';
    var noLineEnd = '（《「『【〈';
    paras.forEach(function (para) {
      if (!para) { if (out.length) out.push(''); return; }
      var chars = Array.from ? Array.from(para) : para.split('');
      var cur = '';
      chars.forEach(function (ch) {
        if (cur && ctx.measureText(cur + ch).width > maxWidth) {
          if (noLineStart.indexOf(ch) >= 0) { cur += ch; out.push(cur); cur = ''; }
          else if (noLineEnd.indexOf(cur.slice(-1)) >= 0) {
            var opening = cur.slice(-1);
            out.push(cur.slice(0, -1));
            cur = opening + ch;
          } else { out.push(cur); cur = ch; }
        }
        else cur += ch;
      });
      if (cur) out.push(cur);
    });
    // 行首禁则：若下一行以标点开头（包括连续 ”），把它挪回上一行，避免孤零零的标点。
    for (var i = 1; i < out.length; i += 1) {
      var ln = out[i], j = 0;
      while (j < ln.length && noLineStart.indexOf(ln[j]) >= 0) j += 1;
      if (j > 0) {
        out[i - 1] += ln.slice(0, j);
        out[i] = ln.slice(j);
        if (!out[i]) { out.splice(i, 1); i -= 1; }
      }
    }
    return out;
  }

  function shareLines(ctx, text, maxWidth, size, weight, family) {
    shareSetFont(ctx, size, weight, family);
    return shareWrap(ctx, text, maxWidth);
  }

  function shareWrite(ctx, text, x, top, size, color, weight, family) {
    shareSetFont(ctx, size, weight, family);
    ctx.fillStyle = color;
    ctx.textAlign = 'left';
    ctx.fillText(String(text == null ? '' : text), x, top + size);
  }

  function shareBlock(ctx, text, x, top, maxWidth, size, lineH, color, weight, family) {
    var lines = shareLines(ctx, text, maxWidth, size, weight, family);
    shareSetFont(ctx, size, weight, family);
    ctx.fillStyle = color;
    ctx.textAlign = 'left';
    lines.forEach(function (ln, i) { ctx.fillText(ln, x, top + size + i * lineH); });
    return top + lines.length * lineH;
  }

  function shareCard(ctx, x, y, w, h, r, fill, stroke) {
    shareRoundRect(ctx, x, y, w, h, r);
    ctx.fillStyle = fill || SHARE_CARD;
    ctx.fill();
    if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = 1.4; ctx.stroke(); }
  }

  function shareSection(ctx, W, P, y, title, hint) {
    ctx.beginPath();
    ctx.arc(P + 7, y + 15, 6, 0, Math.PI * 2);
    ctx.fillStyle = SHARE_ORANGE;
    ctx.fill();
    shareWrite(ctx, title, P + 24, y + 1, 26, SHARE_INK, '800', SHARE_SANS);
    if (hint) {
      shareSetFont(ctx, 16, '500', SHARE_SANS);
      ctx.fillStyle = SHARE_MUTED;
      ctx.textAlign = 'right';
      ctx.fillText(hint, W - P, y + 22);
      ctx.textAlign = 'left';
    }
    ctx.strokeStyle = SHARE_LINE;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(P, y + 42);
    ctx.lineTo(W - P, y + 42);
    ctx.stroke();
    return y + 56;
  }

  function shareCoinImage(imgs, isBack) {
    if (!imgs) return null;
    return isBack ? imgs.back : imgs.front;
  }

  function shareDrawCoin(ctx, imgs, c, x, y, size) {
    var isBack = coinIsBack(c);
    var img = shareCoinImage(imgs, isBack);
    if (img) {
      ctx.drawImage(img, x, y, size, size);
      return;
    }
    ctx.beginPath();
    ctx.arc(x + size / 2, y + size / 2, size / 2 - 1, 0, Math.PI * 2);
    ctx.fillStyle = isBack ? '#a5782e' : '#b9883c';
    ctx.fill();
    ctx.fillStyle = '#fff2d1';
    ctx.beginPath();
    ctx.arc(x + size / 2, y + size / 2, size * 0.19, 0, Math.PI * 2);
    ctx.fill();
    shareSetFont(ctx, Math.floor(size * 0.52), '700', SHARE_SERIF);
    ctx.textAlign = 'center';
    ctx.fillText(isBack ? '背' : '字', x + size / 2, y + size * 0.64);
    ctx.textAlign = 'left';
  }

  function shareCoinImages(reading) {
    if (!reading || reading.module !== 'liuyao') return Promise.resolve(null);
    function load(src) {
      return new Promise(function (resolve) {
        var im = new Image();
        im.onload = function () { resolve(im); };
        im.onerror = function () { resolve(null); };
        im.src = src;
      });
    }
    return Promise.all([
      load('/static/liuyao-coin-front.png'),
      load('/static/liuyao-coin-back.png')
    ]).then(function (arr) { return { front: arr[0], back: arr[1] }; });
  }

  // 长图里的六爻卦象对照：与页面新增的「卦象」区同一套字段和口径。
  // 只读取已经排好的 primary / changed，不重算、不改写盘面。
  function shareGuaByPosition(hex) {
    var map = {};
    ((hex && hex.lines) || []).forEach(function (line) {
      var pos = Number(line && line.position);
      if (pos >= 1 && pos <= 6) map[pos] = line;
    });
    return map;
  }

  function shareGuaStrokeCanvas(ctx, line, moving, x, top, width, height) {
    var isYang = line && line.yinYang === '阳';
    var color = moving ? SHARE_ORANGE : SHARE_GREEN;
    var barH = 10;
    var by = top + (height - barH) / 2;
    var gap = 14;
    var one = (width - gap) / 2;
    ctx.fillStyle = color;
    if (isYang) {
      shareRoundRect(ctx, x, by, width, barH, 5);
      ctx.fill();
    } else {
      shareRoundRect(ctx, x, by, one, barH, 5);
      ctx.fill();
      shareRoundRect(ctx, x + one + gap, by, one, barH, 5);
      ctx.fill();
    }
  }

  function shareGuaWhoParts(hex) {
    var meta = [];
    if (hex && hex.upperTrigram && hex.lowerTrigram) meta.push('上' + hex.upperTrigram + '下' + hex.lowerTrigram);
    if (hex && hex.palace) meta.push(String(hex.palace) + '宫');
    if (hex && hex.stage) meta.push(String(hex.stage));
    return { name: (hex && hex.name) || '—', meta: meta.join(' · ') };
  }

  function shareGuaWhoMetrics(ctx, label, parts) {
    var gap = 7, gap2 = 8;
    shareSetFont(ctx, 14, '700', SHARE_SANS);
    var lw = ctx.measureText(label).width;
    shareSetFont(ctx, 25, '900', SHARE_SERIF);
    var nw = ctx.measureText(parts.name).width;
    shareSetFont(ctx, 12.5, '500', SHARE_SANS);
    var mw = parts.meta ? ctx.measureText(parts.meta).width : 0;
    return { lw: lw, nw: nw, mw: mw, total: lw + gap + nw + (parts.meta ? gap2 + mw : 0) };
  }

  function shareGuaWhoPaint(ctx, label, parts, m, x, top) {
    var gap = 7, gap2 = 8;
    shareWrite(ctx, label, x, top + 11, 14, '#a14b2b', '700', SHARE_SANS);
    shareWrite(ctx, parts.name, x + m.lw + gap, top, 25, SHARE_INK, '900', SHARE_SERIF);
    if (parts.meta) shareWrite(ctx, parts.meta, x + m.lw + gap + m.nw + gap2, top + 10, 12.5, SHARE_MUTED, '500', SHARE_SANS);
  }

  function shareGuaCenterText(ctx, text, cx, cy, size, color, weight, family) {
    ctx.save();
    shareSetFont(ctx, size, weight || '600', family || SHARE_SANS);
    ctx.fillStyle = color;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(String(text || ''), cx, cy);
    ctx.restore();
  }

  function shareDrawLiuyaoGua(ctx, x, y, inner, primary, changed) {
    var primaryLines = shareGuaByPosition(primary);
    var changedLines = shareGuaByPosition(changed);
    var isSolo = !changed || !Object.keys(changedLines).length;
    var hiddenByPos = {};
    ((primary && primary.hidden) || []).forEach(function (h) {
      var pos = Number(h && h.position);
      if (pos >= 1 && pos <= 6) hiddenByPos[pos] = h;
    });

    // 区块标题与右侧口径说明，沿用页面「卦象」区的层级。
    ctx.beginPath();
    ctx.arc(x + 7, y + 12, 5, 0, Math.PI * 2);
    ctx.fillStyle = SHARE_ORANGE;
    ctx.fill();
    shareWrite(ctx, '卦象', x + 18, y, 21, SHARE_INK, '800', SHARE_SANS);
    shareSetFont(ctx, 13, '500', SHARE_SANS);
    ctx.fillStyle = SHARE_MUTED;
    ctx.textAlign = 'right';
    ctx.fillText('六神 · 六亲 · 纳甲 · 世应 · 动爻', x + inner, y + 17);
    ctx.textAlign = 'left';
    var boardY = y + 32;

    var positions = [6, 5, 4, 3, 2, 1];
    var rowHeights = {};
    var rowsH = 0;
    positions.forEach(function (p) {
      var rh = hiddenByPos[p] ? 44 : 34;
      rowHeights[p] = rh;
      rowsH += rh;
    });
    var headerH = 48;
    var cardH = headerH + rowsH + 5;
    shareCard(ctx, x, boardY, inner, cardH, 16, SHARE_CARD, '#e4d5b9');

    ctx.save();
    shareRoundRect(ctx, x, boardY, inner, cardH, 16);
    ctx.clip();
    ctx.fillStyle = '#f8f1e0';
    ctx.fillRect(x, boardY, inner, headerH);
    ctx.restore();

    var leftStart = x + 18;
    var rightEdge = x + inner - 18;
    var contentW = rightEdge - leftStart;
    var s1X, badgeX, changeX, s2X, rightX;
    if (isSolo) {
      badgeX = rightEdge - 24;
      s1X = badgeX - 8 - 142;
      changeX = 0;
      s2X = 0;
      rightX = rightEdge;
    } else {
      s1X = leftStart + 160 + 8;
      badgeX = s1X + 142 + 6;
      changeX = badgeX + 24 + 6;
      s2X = changeX + 36 + 6;
      rightX = rightEdge;
    }

    var hp = shareGuaWhoParts(primary);
    var hm = shareGuaWhoMetrics(ctx, '本卦', hp);
    var htop = boardY + 9;
    shareGuaWhoPaint(ctx, '本卦', hp, hm, leftStart, htop);
    if (!isSolo) {
      var cp = shareGuaWhoParts(changed);
      var cm = shareGuaWhoMetrics(ctx, '变卦', cp);
      shareGuaWhoPaint(ctx, '变卦', cp, cm, rightEdge - cm.total, htop);
      var arrowX = ((leftStart + hm.total) + (rightEdge - cm.total)) / 2;
      shareGuaCenterText(ctx, '→', arrowX, boardY + 28, 21, SHARE_MUTED, '500', SHARE_SANS);
    }

    var ry = boardY + headerH;
    positions.forEach(function (p, idx) {
      var line = primaryLines[p] || {};
      var cLine = changedLines[p] || null;
      var hidden = hiddenByPos[p];
      var rh = rowHeights[p];
      if (idx % 2 === 1) {
        ctx.fillStyle = '#fbf6ec';
        ctx.fillRect(x + 1, ry, inner - 2, rh);
      }
      if (idx > 0) {
        ctx.strokeStyle = SHARE_LINE;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(x + 12, ry);
        ctx.lineTo(x + inner - 12, ry);
        ctx.stroke();
      }

      var topText = ry + (hidden ? 7 : 8);
      var tx = leftStart;
      var spans = [
        { text: line.liushen || '', color: '#a14b2b', weight: '700' },
        { text: line.liuqin || '', color: SHARE_INK, weight: '700' },
        { text: line.ganzhi || '', color: '#7e5b3a', weight: '500' }
      ];
      spans.forEach(function (sp) {
        if (!sp.text) return;
        shareSetFont(ctx, 14.5, sp.weight, SHARE_SANS);
        ctx.fillStyle = sp.color;
        ctx.fillText(sp.text, tx, topText + 14.5);
        tx += ctx.measureText(sp.text).width + 5;
      });
      if (line.void) {
        var vt = topText - 2;
        shareRoundRect(ctx, tx + 1, vt, 22, 18, 9);
        ctx.fillStyle = '#f8e5d8'; ctx.fill();
        ctx.strokeStyle = '#e4b89e'; ctx.lineWidth = 1; ctx.stroke();
        shareGuaCenterText(ctx, '空', tx + 12, vt + 9.5, 11.5, SHARE_ORANGE, '600', SHARE_SANS);
      }
      if (hidden) {
        var fu = '伏：' + (hidden.liuqin || '') + (hidden.ganzhi ? ' ' + hidden.ganzhi : '');
        shareWrite(ctx, fu, leftStart, ry + 22, 12.5, '#9d5540', '500', SHARE_SANS);
      }

      shareGuaStrokeCanvas(ctx, line, !!line.moving, isSolo ? s1X : s1X, ry, 142, rh);

      var badge = line.shiYing || '';
      if (badge) {
        var bg = badge === '世' ? SHARE_GREEN : '#f8edda';
        var bc = badge === '世' ? '#fffdf3' : '#6e4f31';
        var bstroke = badge === '世' ? SHARE_GREEN : '#bba37b';
        var bty = ry + (rh - 22) / 2;
        shareRoundRect(ctx, badgeX, bty, 24, 22, 7);
        ctx.fillStyle = bg; ctx.fill();
        ctx.strokeStyle = bstroke; ctx.lineWidth = 1; ctx.stroke();
        shareGuaCenterText(ctx, badge, badgeX + 12, bty + 11.5, 13, bc, '800', SHARE_SERIF);
      }

      if (!isSolo) {
        if (line.moving) shareGuaCenterText(ctx, '动→', changeX + 18, ry + rh / 2, 12.5, SHARE_ORANGE, '700', SHARE_SANS);
        shareGuaStrokeCanvas(ctx, cLine || { yinYang: line.yinYang }, !!line.moving, s2X, ry, 142, rh);
        if (cLine) {
          var rp = [];
          if (cLine.liuqin) rp.push({ text: cLine.liuqin, color: SHARE_INK, weight: '700' });
          if (cLine.ganzhi) rp.push({ text: cLine.ganzhi, color: '#7e5b3a', weight: '500' });
          var pillW = cLine.void ? 24 : 0;
          var content = 0;
          rp.forEach(function (sp) {
            shareSetFont(ctx, 14.5, sp.weight, SHARE_SANS);
            content += ctx.measureText(sp.text).width;
          });
          var gapSum = Math.max(0, rp.length - 1) * 5;
          var rx = rightEdge - (content + gapSum + pillW);
          rp.forEach(function (sp, j) {
            shareSetFont(ctx, 14.5, sp.weight, SHARE_SANS);
            ctx.fillStyle = sp.color;
            ctx.fillText(sp.text, rx, topText + 14.5);
            rx += ctx.measureText(sp.text).width + 5;
          });
          if (cLine.void) {
            var vt2 = topText - 2;
            shareRoundRect(ctx, rx, vt2, 22, 18, 9);
            ctx.fillStyle = '#f8e5d8'; ctx.fill();
            ctx.strokeStyle = '#e4b89e'; ctx.lineWidth = 1; ctx.stroke();
            shareGuaCenterText(ctx, '空', rx + 12, vt2 + 9.5, 11.5, SHARE_ORANGE, '600', SHARE_SANS);
          }
        }
      }
      ry += rh;
    });
    return boardY + cardH + 14;
  }

  function shareChartLiuyao(ctx, x, y, inner, reading, imgs) {
    var chart = (reading.board && reading.board.chart) || {};
    var primary = chart.primary || {};
    var changed = chart.changed || null;
    var meta = chart.meta || {};
    var metaParts = [];
    if (meta.dayGanzhi) metaParts.push('日柱 ' + meta.dayGanzhi);
    if (meta.monthBranch) metaParts.push('月建 ' + meta.monthBranch);
    if (metaParts.length) {
      shareWrite(ctx, metaParts.join('   ·   '), x + 2, y, 18, SHARE_MUTED, '500', SHARE_SANS);
      y += 34;
    }

    y = shareDrawLiuyaoGua(ctx, x, y, inner, primary, changed);

    var lines = (primary.lines || []).slice().sort(function (a, b) {
      return (Number(b.position) || 0) - (Number(a.position) || 0);
    });
    if (lines.length) {
      var rowH = 54;
      var tableH = lines.length * rowH + 2;
      shareCard(ctx, x, y, inner, tableH, 16, SHARE_CARD, SHARE_STROKE);
      ctx.save();
      shareRoundRect(ctx, x, y, inner, tableH, 16);
      ctx.clip();
      lines.forEach(function (l, i) {
        if (i % 2 === 1) { ctx.fillStyle = '#f8f2e4'; ctx.fillRect(x, y + i * rowH, inner, rowH); }
      });
      for (var i = 1; i < lines.length; i += 1) {
        ctx.strokeStyle = 'rgba(13,58,48,.07)';
        ctx.beginPath(); ctx.moveTo(x + 14, y + i * rowH); ctx.lineTo(x + inner - 14, y + i * rowH); ctx.stroke();
      }
      ctx.restore();

      var coinsStart = x + inner - 20 - (3 * 30 + 2 * 4);
      lines.forEach(function (l, i) {
        var top = y + i * rowH;
        var pos = liuyaoLineName(Number(l.position)) + (l.shiYing ? '·' + l.shiYing : '');
        shareWrite(ctx, pos, x + 16, top + 16, 18, SHARE_INK, '700', SHARE_SANS);
        shareWrite(ctx, l.ganzhi || '', x + 104, top + 16, 18, SHARE_TEXT, '600', SHARE_SANS);
        shareWrite(ctx, l.liuqin || '', x + 160, top + 16, 17, SHARE_TEXT, '500', SHARE_SANS);
        shareWrite(ctx, l.liushen || '', x + 218, top + 16, 17, SHARE_MUTED, '500', SHARE_SANS);
        var nature = (l.valueName || '') + (l.moving ? '·动' : '');
        shareWrite(ctx, nature, x + 278, top + 16, 18, l.moving ? SHARE_ORANGE : SHARE_INK, '700', SHARE_SANS);
        if (l.void) {
          var vx = x + 374, vy = top + 15, vw = 44, vh = 24;
          shareRoundRect(ctx, vx, vy, vw, vh, 12); ctx.fillStyle = '#f8e5d8'; ctx.fill(); ctx.strokeStyle = '#e4b89e'; ctx.lineWidth = 1; ctx.stroke();
          shareSetFont(ctx, 13, '600', SHARE_SANS); ctx.fillStyle = SHARE_ORANGE; ctx.textAlign = 'center';
          ctx.fillText('空亡', vx + vw / 2, vy + 17); ctx.textAlign = 'left';
        }
        (l.coins || []).forEach(function (c, j) {
          shareDrawCoin(ctx, imgs, c, coinsStart + j * 34, top + 12, 30);
        });
      });
      y += tableH + 14;
    }

    var hidden = primary.hidden || [];
    if (hidden.length) {
      var hid = hidden.map(function (h) {
        return (h.liuqin || '') + '·' + (h.ganzhi || '') + (h.under && h.under.position ? '（伏于' + h.under.position + '爻）' : '');
      }).join('   ·   ');
      y = shareBlock(ctx, '伏神：' + hid, x + 2, y, inner - 4, 17.5, 30, SHARE_MUTED, '500', SHARE_SANS);
      y += 2;
    }
    var use = reading.board && reading.board.analysis && reading.board.analysis.useSpirits;
    if (use) {
      var parts = [];
      ['official', 'parent'].forEach(function (k) {
        var u = use[k];
        if (u && u.liuqin) parts.push(u.liuqin + '·' + ((u.positions || []).join('、') || '—') + '爻');
      });
      if (use.self && use.self.position) parts.push('世·' + use.self.position + '爻');
      if (use.other && use.other.position) parts.push('应·' + use.other.position + '爻');
      if (parts.length) y = shareBlock(ctx, '用神：' + parts.join('   ·   '), x + 2, y, inner - 4, 18, 30, SHARE_TEXT, '500', SHARE_SANS);
    }
    return y;
  }

  function shareChartBazi(ctx, x, y, inner, reading) {
    var b = reading.board || {};
    var pillars = b.pillars || {};
    var maskPersonal = function (v) { return reading.share_show_personal ? (v || '—') : PERSONAL_MASK; };
    var cols = ['year', 'month', 'day', 'time'];
    var labs = ['年柱', '月柱', '日柱', '时柱'];
    var gap = 10;
    var cw = Math.floor((inner - gap * 3) / 4);
    var ch = 222;
    cols.forEach(function (k, i) {
      var p = pillars[k] || {}, cx = x + i * (cw + gap), day = k === 'day';
      shareCard(ctx, cx, y, cw, ch, 18, day ? '#fff7e8' : SHARE_CARD, day ? '#d8a65e' : SHARE_STROKE);
      if (day) { ctx.fillStyle = SHARE_ORANGE; shareRoundRect(ctx, cx + 15, y + 12, 26, 4, 2); ctx.fill(); }
      shareWrite(ctx, labs[i], cx + 15, y + 20, 18, day ? SHARE_ORANGE : SHARE_MUTED, '700', SHARE_SANS);
      var gz = p.ganzhi || '—';
      shareWrite(ctx, gz, cx + 15, y + 46, 36, SHARE_INK, '900', SHARE_SERIF);
      var ty = y + 94;
      shareWrite(ctx, '天干 ' + (p.stem || '') + ' · ' + (p.stem_element || ''), cx + 14, ty, 15.5, SHARE_TEXT, '500', SHARE_SANS); ty += 25;
      shareWrite(ctx, '地支 ' + (p.branch || '') + ' · ' + (p.branch_element || ''), cx + 14, ty, 15.5, SHARE_TEXT, '500', SHARE_SANS); ty += 25;
      shareWrite(ctx, '十神 ' + (p.stem_shi_shen || '—'), cx + 14, ty, 15.5, SHARE_TEXT, '500', SHARE_SANS); ty += 25;
      shareWrite(ctx, '藏干 ' + ((p.hide_gan || []).join(' ') || '—'), cx + 14, ty, 15.5, SHARE_TEXT, '500', SHARE_SANS); ty += 25;
      shareWrite(ctx, '纳音 ' + (p.nayin || '—'), cx + 14, ty, 15.5, SHARE_TEXT, '500', SHARE_SANS);
    });
    y += ch + 16;

    var pName = personalName(reading);
    var pGender = personalGender(b.gender);
    var pZodiac = personalZodiacOf(reading, b);
    var pSign = personalSignOf(reading, b);
    var infoRows = [
      ['姓名', maskPersonal(pName), '性别', maskPersonal(pGender)],
      ['生肖', maskPersonal(pZodiac), '星座', maskPersonal(pSign)],
      ['公历', maskPersonal(b.civil_datetime), '农历', maskPersonal(b.lunar)],
      ['日主', (b.day_master || '') + '（' + (b.day_master_element || '') + '）', '换日口径', b.zi_mode === 'zichu' ? '子初换日 23:00' : '晚子时 24:00'],
      ['命宫', b.ming_gong || '—', '身宫', b.shen_gong || '—'],
      ['胎元', (b.tai_yuan || '—') + (b.tai_yuan_nayin ? '（' + b.tai_yuan_nayin + '）' : ''), '胎息', b.tai_xi || '—']
    ];
    var infoH = infoRows.length * 32 + 24;
    shareCard(ctx, x, y, inner, infoH, 16, '#f8f2e4', SHARE_STROKE);
    var colW = x + inner / 2 + 8;
    infoRows.forEach(function (r, i) {
      var top = y + 14 + i * 32;
      shareWrite(ctx, r[0] + '：' + r[1], x + 18, top, 17.5, SHARE_TEXT, '500', SHARE_SANS);
      shareWrite(ctx, r[2] + '：' + r[3], colW, top, 17.5, SHARE_TEXT, '500', SHARE_SANS);
    });
    y += infoH + 20;

    var fav = b.favorable || {};
    if (fav.verdict || fav.elements) {
      var fPad = 22;
      var reason = fav.reason ? String(fav.reason).replace(/\*\*/g, '') : '';
      var note = fav.note ? String(fav.note).replace(/\*\*/g, '') : '';
      var rLines = reason ? shareLines(ctx, reason, inner - fPad * 2, 16, '400', SHARE_SANS) : [];
      var nLines = note ? shareLines(ctx, note, inner - fPad * 2, 14.5, '400', SHARE_SANS) : [];
      var fh = fPad + 22 + 12 + 38 + 26 + (rLines.length ? 12 + rLines.length * 26 : 0) + (nLines.length ? 8 + nLines.length * 23 : 0) + fPad;
      shareCard(ctx, x, y, inner, fh, 18, SHARE_GREEN, null);
      var fy = y + fPad;
      shareWrite(ctx, '喜用五行 · 简化启发式', x + fPad, fy, 16, '#e7c17a', '600', SHARE_SANS); fy += 22;
      shareWrite(ctx, (fav.verdict || '—') + '  ·  喜用 ' + ((fav.elements || []).join('、') || '—'), x + fPad, fy + 4, 30, '#fff7e5', '800', SHARE_SERIF); fy += 12 + 38;
      shareWrite(ctx, '对应十神：' + ((fav.ten_gods || []).join('、') || '—'), x + fPad, fy, 19, '#cfe0d5', '500', SHARE_SANS); fy += 26;
      if (rLines.length) { fy += 12; fy = shareBlock(ctx, reason, x + fPad, fy, inner - fPad * 2, 16, 26, '#f0e8d7', '400', SHARE_SANS); }
      if (nLines.length) { fy += 8; fy = shareBlock(ctx, note, x + fPad, fy, inner - fPad * 2, 14.5, 23, '#bacfc3', '400', SHARE_SANS); }
      y += fh + 20;
    }

    var yun = b.yun || {};
    var list = yun.list || [];
    if (list.length) {
      var yTitle = '大运（' + (yun.forward ? '顺行' : '逆行') + ' · 起运 ' + (yun.start_text || '—') + '）';
      shareWrite(ctx, yTitle, x + 2, y, 20, SHARE_INK, '700', SHARE_SANS);
      y += 38;
      var yg = 10, ycw = Math.floor((inner - yg * 3) / 4), ych = 82;
      list.forEach(function (it, i) {
        var col = i % 4, row = Math.floor(i / 4), cx = x + col * (ycw + yg), cy = y + row * (ych + yg);
        shareCard(ctx, cx, cy, ycw, ych, 14, SHARE_CARD, SHARE_STROKE);
        shareWrite(ctx, it.ganzhi || '—', cx + 14, cy + 10, 23, SHARE_INK, '800', SHARE_SERIF);
        shareWrite(ctx, (it.start_age != null ? it.start_age : '—') + '–' + (it.end_age != null ? it.end_age : '—') + '岁', cx + 14, cy + 42, 15.5, SHARE_MUTED, '500', SHARE_SANS);
        if (it.start_year != null && it.end_year != null) shareWrite(ctx, it.start_year + '–' + it.end_year, cx + 14, cy + 61, 13.5, SHARE_MUTED, '500', SHARE_SANS);
      });
      y += Math.ceil(list.length / 4) * (ych + yg);
    }
    return y;
  }

  function shareChartZiwei(ctx, x, y, inner, reading) {
    var b = reading.board || {};
    var maskPersonal = function (v) { return reading.share_show_personal ? (v || '—') : PERSONAL_MASK; };
    var palaces = b.palaces || [];
    if (!palaces.length) return y;
    var mutMap = {};
    (b.mutagens || []).forEach(function (m) { mutMap[m.star] = m.mutagen; });
    var pName = personalName(reading);
    var pGender = personalGender(b.gender);
    var pZodiac = personalZodiacOf(reading, b);
    var pSign = personalSignOf(reading, b);
    var basics = [
      ['姓名', maskPersonal(pName), '性别', maskPersonal(pGender)],
      ['生肖', maskPersonal(pZodiac), '星座', maskPersonal(pSign)],
      ['公历', maskPersonal(b.solar_date), '农历', maskPersonal(b.lunar_date)],
      ['命主', b.soul || '—', '身主', b.body || '—'],
      ['命宫地支', b.soul_palace_branch ? b.soul_palace_branch : '—', '身宫地支', b.body_palace_branch ? b.body_palace_branch : '—'],
      ['五行局', b.five_elements_class || '—', '时辰', maskPersonal((b.time || '') + (b.time_range ? '（' + b.time_range + '）' : ''))]
    ];
    var colW = x + inner / 2 + 10;
    basics.forEach(function (r, i) {
      shareWrite(ctx, r[0] + '：' + r[1], x + 2, y + i * 32, 18, SHARE_TEXT, '500', SHARE_SANS);
      shareWrite(ctx, r[2] + '：' + r[3], colW, y + i * 32, 18, SHARE_TEXT, '500', SHARE_SANS);
    });
    y += basics.length * 32 + 4;
    if ((b.mutagens || []).length) {
      shareWrite(ctx, '生年四化：' + b.mutagens.map(function (m) { return m.star + '·' + m.mutagen; }).join('   '), x + 2, y, 18, SHARE_ORANGE, '600', SHARE_SANS);
      y += 38;
    }

    var gap = 10;
    var cw = Math.floor((inner - gap * 3) / 4);
    var cells = palaces.map(function (p) {
      var major = (p.major_stars || []).map(function (s) { return s.name + (mutMap[s.name] ? '·' + mutMap[s.name] : ''); }).join('  ');
      var rest = (p.minor_stars || []).map(function (s) { return s.name; }).concat((p.adjective_stars || []).map(function (s) { return s.name; })).join('  ');
      var majorLines = major ? shareLines(ctx, major, cw - 24, 18, '700', SHARE_SANS) : [];
      var restLines = rest ? shareLines(ctx, rest, cw - 24, 13.5, '400', SHARE_SANS) : [];
      var age = p.decadal && p.decadal.range ? p.decadal.range[0] + '–' + p.decadal.range[1] + '岁' : '';
      var h = 12 + 24 + 5 + Math.max(1, majorLines.length) * 25 + (restLines.length ? 6 + restLines.length * 20 : 0) + 10 + 22 + 10;
      return { p: p, majorLines: majorLines, restLines: restLines, age: age, h: h };
    });
    var rowHeights = [];
    for (var r = 0; r < 3; r += 1) rowHeights[r] = Math.max(cells[r * 4].h, cells[r * 4 + 1].h, cells[r * 4 + 2].h, cells[r * 4 + 3].h);
    var cy = y;
    for (var rr = 0; rr < 3; rr += 1) {
      var rh = rowHeights[rr];
      for (var cc = 0; cc < 4; cc += 1) {
        var cell = cells[rr * 4 + cc];
        if (!cell) continue;
        var p = cell.p, cx = x + cc * (cw + gap);
        var fill = p.is_soul_palace ? '#fff5df' : (p.is_body_palace ? '#eef5ee' : SHARE_CARD);
        var stroke = p.is_soul_palace ? '#d79b47' : (p.is_body_palace ? '#8bb39f' : SHARE_STROKE);
        shareCard(ctx, cx, cy, cw, rh, 14, fill, stroke);
        shareWrite(ctx, p.name || '', cx + 12, cy + 10, 17.5, SHARE_INK, '700', SHARE_SANS);
        shareSetFont(ctx, 14, '500', SHARE_SANS);
        ctx.fillStyle = SHARE_MUTED; ctx.textAlign = 'right';
        ctx.fillText((p.heavenly_stem || '') + (p.earthly_branch || ''), cx + cw - 12, cy + 26);
        ctx.textAlign = 'left';
        var ty = cy + 12 + 24 + 5;
        if (cell.majorLines.length) {
          shareSetFont(ctx, 18, '700', SHARE_SANS); ctx.fillStyle = SHARE_ORANGE;
          cell.majorLines.forEach(function (ln, i) { ctx.fillText(ln, cx + 12, ty + 18 + i * 25); });
          ty += cell.majorLines.length * 25;
        } else {
          shareWrite(ctx, '—', cx + 12, ty, 18, '#a8ad9f', '400', SHARE_SANS);
          ty += 25;
        }
        if (cell.restLines.length) {
          ty += 6;
          shareSetFont(ctx, 13.5, '400', SHARE_SANS); ctx.fillStyle = SHARE_TEXT;
          cell.restLines.forEach(function (ln, i) { ctx.fillText(ln, cx + 12, ty + 13.5 + i * 20); });
          ty += cell.restLines.length * 20;
        }
        shareWrite(ctx, cell.age, cx + 12, cy + rh - 30, 14, SHARE_MUTED, '500', SHARE_SANS);
      }
      cy += rh + gap;
    }
    return cy - gap;
  }

  function shareChartQimen(ctx, x, y, inner, reading) {
    var b = reading.board || {};
    var method = b.method || {};
    var zf = b.zhi_fu || {};
    var zs = b.zhi_shi || {};
    var fp = b.four_pillars || {};
    var fpLine = ['year', 'month', 'day', 'hour'].map(function (k) { return fp[k] || ''; }).filter(Boolean).join(' ');
    var voidDay = (b.void && b.void.day) || [];
    var colW = x + inner / 2 + 10;
    var rows = [
      ['局数', method.dunju || '—', '定局法', method.name || '—'],
      ['值符', (zf.star || '—') + (zf.palace_name ? '·' + zf.palace_name : ''), '值使', (zs.door || '—') + (zs.palace_name ? '·' + zs.palace_name : '')],
      ['四柱', fpLine || '—', '节气', (b.solar_term && b.solar_term.name) || '—'],
      ['起盘时间', b.datetime || '—', '日空', voidDay.join('、') || '—']
    ];
    rows.forEach(function (r, i) {
      shareWrite(ctx, r[0] + '：' + r[1], x + 2, y + i * 32, 18, SHARE_TEXT, '500', SHARE_SANS);
      shareWrite(ctx, r[2] + '：' + r[3], colW, y + i * 32, 18, SHARE_TEXT, '500', SHARE_SANS);
    });
    y += rows.length * 32 + 10;

    var byNum = {};
    (b.palaces || []).forEach(function (p) { byNum[p.palace] = p; });
    var order = [4, 9, 2, 3, 5, 7, 8, 1, 6];
    var cells = order.map(function (n) { return byNum[n] || null; });
    var gap = 10, cw = Math.floor((inner - gap * 2) / 3);
    var prepared = cells.map(function (p) {
      if (!p) return null;
      var notes = (p.notes || []).join(' ');
      var noteLines = notes ? shareLines(ctx, notes, cw - 24, 14.5, '400', SHARE_SANS) : [];
      var h = 12 + 22 + 6 + (p.star ? 28 : 0) + (p.door ? 26 : 0) + (p.deity ? 22 : 0) + 26 + (p.ji_stem ? 22 : 0) + (noteLines.length ? 7 + noteLines.length * 22 : 0) + 12;
      return { p: p, noteLines: noteLines, h: h };
    });
    var cy = y;
    for (var r = 0; r < 3; r += 1) {
      var chunk = prepared.slice(r * 3, r * 3 + 3);
      var rh = Math.max(chunk[0] ? chunk[0].h : 0, chunk[1] ? chunk[1].h : 0, chunk[2] ? chunk[2].h : 0);
      for (var c = 0; c < 3; c += 1) {
        var cell = chunk[c];
        if (!cell) continue;
        var p = cell.p, cx = x + c * (cw + gap);
        var isCenter = p.is_center || p.palace === 5;
        shareCard(ctx, cx, cy, cw, rh, 14, isCenter ? '#fbf2da' : SHARE_CARD, isCenter ? '#d8a65e' : SHARE_STROKE);
        shareWrite(ctx, p.palace + ' · ' + (p.name || ''), cx + 12, cy + 10, 17, SHARE_INK, '700', SHARE_SANS);
        var ty = cy + 12 + 22 + 6;
        if (p.star) { shareWrite(ctx, p.star, cx + 12, ty, 22, SHARE_ORANGE, '700', SHARE_SERIF); ty += 28; }
        if (p.door) { shareWrite(ctx, p.door, cx + 12, ty, 20, SHARE_INK, '700', SHARE_SANS); ty += 26; }
        if (p.deity) { shareWrite(ctx, p.deity, cx + 12, ty, 17, SHARE_TEXT, '500', SHARE_SANS); ty += 22; }
        shareWrite(ctx, '天干 ' + (p.heaven_stem || '—') + '  ·  地干 ' + (p.earth_stem || '—'), cx + 12, ty, 16.5, SHARE_TEXT, '500', SHARE_SANS); ty += 26;
        if (p.ji_stem) { shareWrite(ctx, '寄干 ' + p.ji_stem, cx + 12, ty, 16.5, SHARE_TEXT, '500', SHARE_SANS); ty += 22; }
        if (cell.noteLines.length) {
          ty += 7;
          shareSetFont(ctx, 14.5, '400', SHARE_SANS); ctx.fillStyle = SHARE_MUTED;
          cell.noteLines.forEach(function (ln, i) { ctx.fillText(ln, cx + 12, ty + 14.5 + i * 22); });
        }
      }
      cy += rh + gap;
    }
    return cy - gap;
  }

  function shareDrawLocal(ctx, x, y, inner, reading) {
    var local = reading.local || {};
    if (local.summary) {
      y = shareBlock(ctx, String(local.summary).replace(/\*\*/g, ''), x + 2, y, inner - 4, 22, 36, SHARE_TEXT, '400', SHARE_SANS);
      y += 12;
    }
    var groups = [
      ['优势面', local.strengths, '#2f7b68'],
      ['注意面', local.cautions, SHARE_ORANGE],
      ['面试准备', local.interview_tips, '#2f6e7b'],
      ['行动建议', local.suggestions, '#8a6a2f']
    ];
    groups.forEach(function (g) {
      var arr = (g[1] || []).filter(Boolean);
      if (!arr.length) return;
      y += 10;
      ctx.fillStyle = g[2];
      shareRoundRect(ctx, x + 3, y + 5, 5, 20, 2.5);
      ctx.fill();
      shareWrite(ctx, g[0], x + 20, y, 21, g[2], '700', SHARE_SANS);
      y += 35;
      arr.forEach(function (t) {
        var lines = shareLines(ctx, String(t).replace(/\*\*/g, ''), inner - 34, 20, '400', SHARE_SANS);
        shareSetFont(ctx, 20, '400', SHARE_SANS);
        ctx.fillStyle = SHARE_ORANGE;
        ctx.beginPath();
        ctx.arc(x + 10, y + 15, 3, 0, Math.PI * 2);
        ctx.fill();
        shareSetFont(ctx, 20, '400', SHARE_SANS);
        ctx.fillStyle = SHARE_TEXT;
        lines.forEach(function (ln, i) { ctx.fillText(ln, x + 27, y + 20 + i * 33); });
        y += lines.length * 33 + 6;
      });
    });
    return y;
  }

  function shareDrawAI(ctx, x, y, inner, reading) {
    var ai = reading.ai || {};
    if (!(ai.status === 'ok' && ai.text && ai.text.summary)) return y;
    var summary = String(ai.text.summary || '').replace(/\*\*/g, '');
    var blocks = summary.split(/\n{2,}/).map(function (s) { return s.trim(); }).filter(Boolean);
    blocks.forEach(function (block) {
      var m = block.match(/^(【[^】]{1,24}】)\s*([\s\S]*)$/);
      if (m) {
        shareWrite(ctx, m[1], x + 2, y, 23, SHARE_ORANGE, '800', SHARE_SANS);
        y += 38;
        if (m[2].trim()) {
          y = shareBlock(ctx, m[2].trim(), x + 2, y, inner - 4, 21, 34, SHARE_TEXT, '400', SHARE_SANS);
          y += 14;
        }
      } else if (block) {
        y = shareBlock(ctx, block, x + 2, y, inner - 4, 21, 34, SHARE_TEXT, '400', SHARE_SANS);
        y += 14;
      }
    });
    var tips = ai.text.tips || [];
    if (tips.length) {
      y += 2;
      ctx.fillStyle = SHARE_ORANGE;
      shareRoundRect(ctx, x + 3, y + 5, 5, 20, 2.5);
      ctx.fill();
      shareWrite(ctx, '可执行建议', x + 20, y, 21, SHARE_ORANGE, '700', SHARE_SANS);
      y += 36;
      tips.forEach(function (t, i) {
        var num = (i < 9 ? '0' : '') + (i + 1);
        shareSetFont(ctx, 18, '800', SHARE_SERIF); ctx.fillStyle = SHARE_ORANGE;
        ctx.fillText(num, x + 2, y + 22);
        shareSetFont(ctx, 20, '400', SHARE_SANS); ctx.fillStyle = SHARE_TEXT;
        var lines = shareWrap(ctx, String(t).replace(/\*\*/g, ''), inner - 40);
        lines.forEach(function (ln, j) { shareSetFont(ctx, 20, '400', SHARE_SANS); ctx.fillStyle = SHARE_TEXT; ctx.fillText(ln, x + 38, y + 20 + j * 33); });
        y += lines.length * 33 + 12;
      });
    }
    return y;
  }

  function shareDrawDisclaimer(ctx, W, P, y, inner) {
    var lines = shareLines(ctx, DISCLAIMER, inner - 36, 17, '400', SHARE_SANS);
    var h = 16 + lines.length * 28 + 16;
    shareCard(ctx, P, y, inner, h, 14, '#f2ead8', '#e0d3b9');
    shareSetFont(ctx, 17, '400', SHARE_SANS); ctx.fillStyle = '#6c614d'; ctx.textAlign = 'left';
    lines.forEach(function (ln, i) { ctx.fillText(ln, P + 18, y + 16 + 17 + i * 28); });
    y += h + 18;
    shareWrite(ctx, APP_NAME + ' · 本地生成', P + 2, y, 15, '#857a65', '500', SHARE_SANS);
    shareSetFont(ctx, 15, '500', SHARE_SANS); ctx.fillStyle = '#857a65'; ctx.textAlign = 'right';
    ctx.fillText('github.com/yefan-yyf/youdunzi-jobkit', W - P, y + 15);
    ctx.textAlign = 'left';
    return y + 36;
  }

  function paintShareCanvas(ctx, W, P, reading, share, imgs) {
    reading = reading || {};
    share = share || {};
    var inner = W - P * 2;
    var H = ctx.canvas.height;
    var module = reading.module || share.module || '';
    var title = reading.title || share.title || moduleLabel(module) || '玄学小参考';

    var bg = ctx.createLinearGradient(0, 0, 0, H);
    bg.addColorStop(0, '#fbf7ec'); bg.addColorStop(0.55, '#f8f2e4'); bg.addColorStop(1, '#f2e9d5');
    ctx.fillStyle = bg; ctx.fillRect(0, 0, W, H);
    ctx.save();
    ctx.fillStyle = 'rgba(13,58,48,.035)';
    for (var gx = 14; gx < W; gx += 28) {
      for (var gy = 12; gy < H; gy += 28) { ctx.beginPath(); ctx.arc(gx, gy, 1, 0, Math.PI * 2); ctx.fill(); }
    }
    ctx.restore();

    var bandH = 250;
    ctx.fillStyle = SHARE_GREEN; ctx.fillRect(0, 0, W, bandH);
    ctx.fillStyle = '#d67442'; ctx.fillRect(0, 0, W, 8);
    ctx.save();
    ctx.strokeStyle = 'rgba(250,244,231,.13)'; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.arc(W - 85, 15, 230, 0, Math.PI * 2); ctx.stroke();
    ctx.beginPath(); ctx.arc(W - 85, 15, 315, 0, Math.PI * 2); ctx.stroke();
    ctx.restore();
    shareWrite(ctx, APP_NAME, P, 30, 25, '#fff7e8', '800', SHARE_SANS);
    shareWrite(ctx, 'YOUDUNZI JOBKIT', P + 1, 63, 14, '#e5c78c', '600', SHARE_SANS);
    shareSetFont(ctx, 16, '500', SHARE_SANS); ctx.fillStyle = '#c7d9cd'; ctx.textAlign = 'right';
    ctx.fillText('换个角度 · 玄学小参考', W - P, 50);
    ctx.fillText('本地生成 · 完整长图', W - P, 77);
    ctx.textAlign = 'left';
    var ts = 54;
    shareSetFont(ctx, ts, '900', SHARE_SERIF);
    while (ts > 36 && ctx.measureText(title).width > inner) { ts -= 2; shareSetFont(ctx, ts, '900', SHARE_SERIF); }
    shareWrite(ctx, title, P, 170 - ts, ts, '#fff8e9', '900', SHARE_SERIF);
    shareWrite(ctx, (moduleLabel(module) || '玄学小参考') + '排盘  ·  生成于 ' + fmtDateTime(reading.created_at || share.created_at), P, 205, 18, '#cbdcd0', '500', SHARE_SANS);

    var y = bandH + 28;
    var qText = String(reading.question || '').trim();
    var jobText = share.job_title ? String(share.job_title).trim() : '';
    if (!qText) qText = '旧记录未填写所问事项。';
    if (qText || jobText) {
      var qPad = 26, qColW = inner - qPad * 2;
      var qLines = qText ? shareLines(ctx, qText, qColW, 30, '700', SHARE_SERIF) : [];
      var jLines = jobText ? shareLines(ctx, '所问岗位：' + jobText, qColW, 17, '500', SHARE_SANS) : [];
      var qh = 22 + 26 + 8 + qLines.length * 44 + (jLines.length ? (qLines.length ? 12 : 0) + jLines.length * 28 : 0) + 22;
      shareCard(ctx, P, y, inner, qh, 20, '#fffaf0', '#dccfaf');
      ctx.save();
      shareRoundRect(ctx, P, y, inner, qh, 20); ctx.clip();
      ctx.fillStyle = SHARE_ORANGE; ctx.fillRect(P, y, 7, qh);
      ctx.restore();
      shareWrite(ctx, qText ? '本次所问' : '本次参考岗位', P + qPad, y + 22, 20, SHARE_ORANGE, '700', SHARE_SANS);
      var qy = y + 22 + 26 + 8;
      if (qLines.length) {
        shareSetFont(ctx, 30, '700', SHARE_SERIF); ctx.fillStyle = SHARE_INK; ctx.textAlign = 'left';
        qLines.forEach(function (ln, i) { ctx.fillText(ln, P + qPad, qy + 30 + i * 44); });
        qy += qLines.length * 44;
      }
      if (jLines.length) {
        if (qLines.length) qy += 12;
        shareSetFont(ctx, 17, '500', SHARE_SANS); ctx.fillStyle = SHARE_MUTED; ctx.textAlign = 'left';
        jLines.forEach(function (ln, i) { ctx.fillText(ln, P + qPad, qy + 17 + i * 28); });
      }
      y += qh + 28;
    }

    var hints = { liuyao: '初爻在下 · 上爻在上', bazi: '四柱 · 十神 · 大运', ziwei: '十二宫 · 生年四化', qimen: '九宫 · 八门九星' };
    y = shareSection(ctx, W, P, y, '排盘', hints[module] || '本地规则生成');
    if (module === 'liuyao') y = shareChartLiuyao(ctx, P, y, inner, reading, imgs);
    else if (module === 'bazi') y = shareChartBazi(ctx, P, y, inner, reading);
    else if (module === 'ziwei') y = shareChartZiwei(ctx, P, y, inner, reading);
    else if (module === 'qimen') y = shareChartQimen(ctx, P, y, inner, reading);

    y += 30;
    y = shareSection(ctx, W, P, y, '本地提醒', '确定性 · 非命理结论');
    y = shareDrawLocal(ctx, P, y, inner, reading);

    if (reading.ai && reading.ai.status === 'ok' && reading.ai.text && reading.ai.text.summary) {
      y += 32;
      y = shareSection(ctx, W, P, y, 'AI 白话解读', '已生成 · 仅供参照');
      y = shareDrawAI(ctx, P, y, inner, reading);
    }
    y += 30;
    return shareDrawDisclaimer(ctx, W, P, y, inner);
  }

  function drawShareCanvas(reading, share) {
    return new Promise(function (resolve, reject) {
      shareCoinImages(reading).then(function (imgs) {
        try {
          var W = 800, P = 44;
          var temp = document.createElement('canvas');
          temp.width = W;
          temp.height = 16000;
          var ctx = temp.getContext('2d');
          var endY = paintShareCanvas(ctx, W, P, reading, share, imgs);
          if (!endY || endY > temp.height - 4) throw new Error('分享图过长');
          var canvas = document.createElement('canvas');
          canvas.width = W;
          canvas.height = Math.ceil(endY);
          canvas.getContext('2d').drawImage(temp, 0, 0);
          resolve(canvas.toDataURL('image/png'));
        } catch (e) { reject(e); }
      }).catch(function (e) { reject(e); });
    });
  }

  function triggerDownload(dataUrl, filename) {
    try {
      var a = document.createElement('a');
      a.href = dataUrl;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
    } catch (e) { /* ignore */ }
  }

  function copyText(text) {
    return new Promise(function (resolve, reject) {
      function done() { resolve(); }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, function () { fallbackCopy(text) ? done() : reject(new Error('复制失败')); });
      } else if (fallbackCopy(text)) { done(); }
      else { reject(new Error('复制失败')); }
    });
  }

  function fallbackCopy(text) {
    try {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      var ok = document.execCommand('copy');
      document.body.removeChild(ta);
      return ok;
    } catch (e) { return false; }
  }

  function flashError(msg) {
    if (!state.drawer) return;
    var body = $('.ox-body', state.drawer);
    if (!body) return;
    var existing = $('.ox-flash', state.drawer);
    if (existing) existing.remove();
    var f = el('div', 'ox-flash ox-flash-error', msg);
    f.setAttribute('role', 'alert');
    state.drawer.insertBefore(f, body);
    setTimeout(function () { if (f.parentNode) f.parentNode.removeChild(f); }, 5000);
  }

  // ---------------------------------------------------------------------------
  // 六爻
  // ---------------------------------------------------------------------------

  function renderLiuyiao(panel) {
    clear(panel);
    var n = el('div', 'ox-module');
      n.appendChild(el('p', 'ox-module-intro', '起卦只作状态提示：摇 6 次硬币（或手动排六爻），看本卦/变卦与所问事项的盘面信息，作传统文化参考，不做结果预测。'));
    n.appendChild(makeAskFields('liuyao'));

    // 起卦时间
    var trow = el('div', 'ox-field');
    var tlab = el('label', 'ox-label', '起卦时间（北京时间，留默认即当前）');
    tlab.htmlFor = 'ox-liuyao-time';
    trow.appendChild(tlab);
    var tinput = document.createElement('input');
    tinput.type = 'datetime-local';
    tinput.id = 'ox-liuyao-time';
    tinput.value = nowShanghaiDateTimeLocal();
    tinput.className = 'ox-input';
    tinput.addEventListener('input', function () { state.liuyaoTimeTouched = true; });
    trow.appendChild(tinput);
    n.appendChild(trow);

    // 三种入口
    var modes = el('div', 'ox-modes');
    modes.appendChild(btn('ox-btn ox-btn-primary ox-toss-once', '摇卦一次（逐次点摇）', function () { onCoins(1); }));
    modes.appendChild(btn('ox-btn ox-btn-ghost ox-toss-six', '一键六次', function () { onCoins(6); }));
    var manualToggle = btn('ox-btn ox-btn-ghost ox-btn-sm ox-manual-toggle', '手动摇卦 ▾', function () { setManualOpen(manual.hidden); });
    manualToggle.setAttribute('aria-expanded', 'false');
    manualToggle.setAttribute('aria-controls', 'ox-manual-box');
    modes.appendChild(manualToggle);
    n.appendChild(modes);

    n.appendChild(el('p', 'ox-module-note', '字＝墩子通宝面（阴），背＝双猫面（阳）；一背少阳 · 两背少阴 · 三背老阳·动 · 三字老阴·动。六爻自下而上：初爻 → 上爻。'));
    var key = el('div', 'ox-coin-key');
    [0, 1].forEach(function (isBack) {
      var item = el('span', 'ox-coin-key-item');
      var keyImg = document.createElement('img');
      keyImg.className = 'ox-coin-key-img';
      keyImg.src = coinFaceSrc(isBack);
      keyImg.alt = isBack ? '背面：双猫对望' : '正面：墩子通宝';
      keyImg.width = 29; keyImg.height = 29; keyImg.draggable = false;
      item.appendChild(keyImg);
      item.appendChild(el('span', 'ox-coin-key-text', isBack ? '背 · 双猫面' : '字 · 通宝面'));
      key.appendChild(item);
    });
    key.appendChild(el('span', 'ox-coin-key-hint', '三枚为一爻'));
    n.appendChild(key);

    // 手动六爻：默认收起，按钮和摇卦入口同排；展开时点上方投币会自动收起，给已摇结果腾出位置。
    var manual = el('div', 'ox-manual');
    manual.id = 'ox-manual-box';
    manual.hidden = true;
    manual.appendChild(el('div', 'ox-section-title', '手动排六爻（初爻 → 上爻）'));
    var manualRow = el('div', 'ox-manual-row');
    var lineNames = LIUYAO_LINE_NAMES;
    var lineSelects = [];
    lineNames.forEach(function (nm) {
      var f = el('div', 'ox-manual-cell');
      var sel = document.createElement('select');
      sel.className = 'ox-select';
      sel.id = 'ox-line-' + (lineSelects.length + 1);
      var lineLabel = el('label', 'ox-manual-name', nm);
      lineLabel.htmlFor = sel.id;
      f.appendChild(lineLabel);
      sel.appendChild(opt('', '—'));
      sel.appendChild(opt('6', '老阴·动'));
      sel.appendChild(opt('7', '少阳'));
      sel.appendChild(opt('8', '少阴'));
      sel.appendChild(opt('9', '老阳·动'));
      f.appendChild(sel);
      lineSelects.push(sel);
      manualRow.appendChild(f);
    });
    manual.appendChild(manualRow);
    manual.appendChild(btn('ox-btn ox-btn-ghost ox-btn-sm', '用手动六爻起卦', function () { onManual(lineSelects); }));
    n.appendChild(manual);
    function setManualOpen(open) {
      manual.hidden = !open;
      manualToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
      manualToggle.textContent = open ? '收起手动排六爻 ▴' : '手动摇卦 ▾';
    }

    // 掷币缓冲
    var buf = el('div', 'ox-coins-buf');
    buf.appendChild(el('div', 'ox-section-title', '已摇结果'));
    var fullNote = el('p', 'ox-coin-complete', '六爻已摇满，一卦已成。请点「生成排盘」查看卦象，或点「重新起卦」重新摇。');
    fullNote.id = 'ox-coin-complete';
    fullNote.setAttribute('role', 'status');
    fullNote.hidden = true;
    buf.appendChild(fullNote);
    var list = el('div', 'ox-coins-list');
    buf.appendChild(list);
    n.appendChild(buf);

    var actions = el('div', 'ox-actions');
    actions.appendChild(btn('ox-btn ox-btn-primary', '生成排盘', function () { onGenerateLiuyiao(tinput); }));
    actions.appendChild(btn('ox-btn ox-btn-ghost', '重新起卦', onResetCoins));
    n.appendChild(actions);
    panel.appendChild(n);
    renderCoinBuffer();
    updateAskLock('liuyao');
  }

  function opt(v, label) {
    var o = document.createElement('option');
    o.value = v;
    o.textContent = label;
    return o;
  }

  // 铜钱图案：正面（墩子通宝）对应「字」，背面（双猫）对应「背」。
  // 提示返回两种形态：逐次摇卦是数字 0/1，历史盘面 line.coins 是「字」「背」字符串。
  function coinIsBack(c) { return c === 1 || c === '1' || c === true || c === '背'; }

  // 界面只显示爻性与动静；6/7/8/9 仍保留在数字值、后端和旧读数里，不改数据。
  function stripLineValueNumbers(text) {
    return String(text || '').replace(/(少阳|少阴|老阳|老阴)\s*[6789]/g, '$1');
  }

  function coinBufferNature(t) {
    var val = Number(t.value);
    return String(t.label || '') + ((val === 6 || val === 9 || t.moving) ? '·动' : '');
  }
  function coinFaceSrc(isBack) { return isBack ? '/static/liuyao-coin-back.png' : '/static/liuyao-coin-front.png'; }
  function coinFaceNode(c) {
    var isBack = coinIsBack(c);
    var host = el('span', 'ox-coin ' + (isBack ? 'ox-coin-yang' : 'ox-coin-yin'));
    host.setAttribute('role', 'img');
    host.setAttribute('aria-label', isBack ? '背（双猫面）' : '字（墩子通宝面）');
    host.title = isBack ? '背 · 双猫面' : '字 · 墩子通宝面';
    var img = document.createElement('img');
    img.className = 'ox-coin-img';
    img.src = coinFaceSrc(isBack);
    img.alt = '';
    img.width = 36; img.height = 36; img.draggable = false;
    host.appendChild(img);
    return host;
  }

  // 满六次后冻结投币按钮并给出“一卦已成”的提示；重新起卦清空后由同一函数恢复。
  function syncCoinControls() {
    var full = state.coinBuffer.length >= 6;
    var onceBtn = state.drawer && state.drawer.querySelector('.ox-toss-once');
    var sixBtn = state.drawer && state.drawer.querySelector('.ox-toss-six');
    [onceBtn, sixBtn].forEach(function (b) {
      if (!b) return;
      b.disabled = full;
      if (full) b.setAttribute('aria-describedby', 'ox-coin-complete');
      else b.removeAttribute('aria-describedby');
    });
    var note = state.drawer && state.drawer.querySelector('#ox-coin-complete');
    if (note) note.hidden = !full;
  }

  function renderCoinBuffer() {
    var list = state.drawer && $('.ox-coins-list', state.drawer);
    if (!list) return;
    syncCoinControls();
    clear(list);
    list.setAttribute('aria-busy', state.liuyaoAsking ? 'true' : 'false');
    if (!state.coinBuffer.length && !state.liuyaoAsking) {
      list.appendChild(el('p', 'ox-empty', '尚未摇卦。点击上方按钮开始。'));
      return;
    }
    if (state.liuyaoAsking) {
      // 点击摇卦后先显示三枚正在旋转的铜钱；拿到结果后整行换成静止的实际铜钱。
      var asking = el('div', 'ox-coin-row ox-coin-row-asking');
      asking.appendChild(el('span', 'ox-coin-pos', '摇卦'));
      var askingCoins = el('span', 'ox-coins');
      [0, 1, 0].forEach(function (face) {
        var host = coinFaceNode(face);
        host.classList.add('is-spinning');
        host.setAttribute('aria-hidden', 'true');
        host.removeAttribute('role');
        host.removeAttribute('aria-label');
        host.title = '';
        askingCoins.appendChild(host);
      });
      asking.appendChild(askingCoins);
      var askingText = el('span', 'ox-coin-value is-asking', '摇卦中…');
      askingText.setAttribute('role', 'status');
      asking.appendChild(askingText);
      list.appendChild(asking);
    }
    // 已摇结果按卦象从下往上显示：已摇到几爻，就把最新的一爻放在最上面。
    for (var i = state.coinBuffer.length - 1; i >= 0; i -= 1) {
      var t = state.coinBuffer[i];
      var row = el('div', 'ox-coin-row');
      row.setAttribute('data-position', String(i + 1));
      var name = el('span', 'ox-coin-pos', liuyaoLineName(i + 1));
      row.appendChild(name);
      var coins = el('span', 'ox-coins');
      t.coins.forEach(function (c) {
        coins.appendChild(coinFaceNode(c));
      });
      row.appendChild(coins);
      row.appendChild(el('span', 'ox-coin-value', coinBufferNature(t)));
      list.appendChild(row);
    }
  }

  function onCoins(count) {
    if (!requireQuestion('liuyao')) return;
    if (state.liuyaoAsking) return;
    if (state.coinBuffer.length >= 6) {
      syncCoinControls();
      flashError('六爻已摇满，一卦已成。请点「生成排盘」查看卦象，或点「重新起卦」重新摇。');
      return;
    }
    var mt = state.drawer && state.drawer.querySelector('.ox-manual-toggle');
    if (mt && mt.getAttribute('aria-expanded') === 'true') mt.click();
    var seq = state.seq;
    var startedAt = Date.now();
    state.liuyaoAsking = true;
    renderCoinBuffer();
    var askingRow = state.drawer && state.drawer.querySelector('.ox-coin-row-asking');
    if (askingRow && askingRow.scrollIntoView) askingRow.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' });
    updateAskLock('liuyao');
    writeGuard().then(function () {
      return apiWrite('POST', '/liuyao/coins', { throws: count });
    }).then(function (body) {
      var remain = Math.max(0, 700 - (Date.now() - startedAt));
      return new Promise(function (resolve) { setTimeout(function () { resolve(body); }, remain); });
    }).then(function (body) {
      if (seq !== state.seq) return;
      var throws = body && body.throws;
      if (!throws) throw new Error('掷币响应异常');
      if (count === 6) state.coinBuffer = throws.slice(0, 6);
      else state.coinBuffer = state.coinBuffer.concat(throws).slice(0, 6);
      state.liuyaoAsking = false;
      renderCoinBuffer();
      updateAskLock('liuyao');
    }).catch(function (e) {
      if (seq !== state.seq) return;
      state.liuyaoAsking = false;
      renderCoinBuffer();
      updateAskLock('liuyao');
      flashError('摇卦失败：' + e.message);
    });
  }

  function onManual(selects) {
    if (!requireQuestion('liuyao')) return;
    var lines = selects.map(function (s) { return s.value; });
    if (lines.some(function (v) { return v === ''; })) {
      flashError('请先把六爻都选好（初爻 → 上爻）');
      return;
    }
    var coins = [];
    lines.forEach(function (v) {
      var val = +v;
      // 老阴6=三字[0,0,0] 少阳7=一背[1,0,0] 少阴8=两背[1,1,0] 老阳9=三背[1,1,1]
      if (val === 6) coins.push([0, 0, 0]);
      else if (val === 7) coins.push([1, 0, 0]);
      else if (val === 8) coins.push([1, 1, 0]);
      else if (val === 9) coins.push([1, 1, 1]);
    });
    // 手动只传 lines（后端不会伪造 coins）
    var input = { mode: 'manual', lines: lines.map(Number) };
    state.coinBuffer = [];
    doCreateReading('liuyao', input, coins);
  }

  function onResetCoins() {
    if (state.coinBuffer.length === 0 && !state.currentReading) return;
    if (!window.confirm('重新起卦会清掉当前摇卦记录，确定吗？')) return;
    state.seq++; // 作废仍在途的投币响应，迟到响应不得回填旧行或锁住所问
    state.coinBuffer = [];
    state.currentReading = null;
    state.liuyaoAsking = false;
    renderCoinBuffer();
    refreshCurrent();
  }

  function onGenerateLiuyiao(timeInput) {
    if (state.coinBuffer.length !== 6) {
      flashError('需先摇满 6 次（或用「一键六次」/手动六爻）');
      return;
    }
    if (!requireQuestion('liuyao')) return;
    {
      var input = { mode: 'coins', coin_lines: state.coinBuffer.map(function (t) { return t.coins; }) };
      if (state.coinBuffer.some(function (t) { return t.seed; })) {
        input.seed = state.coinBuffer[0].seed || undefined;
      }
      if (state.liuyaoTimeTouched) {
        var t = parseDateTimeLocal(timeInput.value);
        if (t) input.time = t;
      }
      doCreateReading('liuyao', input);
    }
  }

  function doCreateReading(module, input, manualCoins, extra) {
    var seq = state.seq;
    var payload = { module: module, input: input };
    var question = requireQuestion(module);
    if (!question) return;
    payload.question = question;
    payload.question_profile = requireQuestionProfile(module);
    var chosen = resolveAskJob();
    if (chosen) {
      payload.job_id = chosen.id || null;
      payload.job_label = chosen.label || null;
    }
    if (extra && typeof extra === 'object') {
      Object.keys(extra).forEach(function (key) { payload[key] = extra[key]; });
    }
    writeGuard().then(function () {
      return apiWrite('POST', '/readings', payload);
    }).then(function (body) {
      var r = body && body.reading;
      if (!r) throw new Error('排盘响应异常');
      if (seq !== state.seq) return;
      state.currentReading = r;
      if (module === 'liuyao' && manualCoins) {
        // 手动模式：展示时用后端返回的盘面（后端不伪造 coins）
      }
      var panel = state.drawer && state.drawer.querySelector('[data-ox-panel="' + module + '"]');
      if (panel) renderReadingResult(panel, r);
      loadReadings(module);
    }).catch(function (e) {
      flashError('排盘失败：' + e.message);
    });
  }

  // ---------------------------------------------------------------------------
  // 八字 / 紫微（复用档案）
  // ---------------------------------------------------------------------------

  function renderProfileModule(panel, module) {
    clear(panel);
    var n = el('div', 'ox-module');
    if (module === 'bazi') {
      n.appendChild(el('p', 'ox-module-intro', '用出生档案排四柱（年柱立春、月柱节令、子初换日），看十神/藏干/纳音/大运与喜用，作文化参考。'));
    } else {
      n.appendChild(el('p', 'ox-module-intro', '用出生档案排紫微十二宫，看命宫/身宫/五行局/主星/四化、大限与运限叠宫，作文化参考。'));
    }
    n.appendChild(el('p', 'ox-module-note ox-time-note', '时间按北京标准时输入；不自动校正中国 1986–1991 年历史夏令时（请先把当地钟表时间换算为北京标准时）。子初换日 23:00：23:00–23:59 属次日日柱，紫微按同口径的晚子时整盘处理。'));
    var f = el('div', 'ox-field');
    var pickLab = el('label', 'ox-label', '选择档案');
    pickLab.htmlFor = 'ox-profile-pick-' + module;
    f.appendChild(pickLab);
    var sel = document.createElement('select');
    sel.className = 'ox-select';
    sel.id = 'ox-profile-pick-' + module;
    if (!state.profiles.length) {
      sel.appendChild(opt('', '暂无档案 · 请先到「我的档案」新建'));
    } else {
      sel.appendChild(opt('', '选择档案…'));
      state.profiles.forEach(function (p) {
        var o = opt(p.id, p.label);
        sel.appendChild(o);
      });
    }
    f.appendChild(sel);
    n.appendChild(f);

    // 可选参数：八字岁运（流年/流月/流日）、紫微流派与大限流年目标年。
    // 全部留空即走旧有排盘口径（school 默认河洛、紫微运限按出生公历年）。
    var baziYear = null, baziMonth = null, baziLiuriStart = null, baziLiuriDays = null;
    var zwSchool = null, zwTargetYear = null;
    if (module === 'bazi') {
      var yf = el('div', 'ox-field');
      var ylab = el('label', 'ox-label', '流年（可选，公历 1900–2100）');
      ylab.htmlFor = 'ox-bazi-transit-year';
      yf.appendChild(ylab);
      baziYear = document.createElement('input');
      baziYear.type = 'number';
      baziYear.min = '1900'; baziYear.max = '2100'; baziYear.step = '1';
      baziYear.id = 'ox-bazi-transit-year';
      baziYear.className = 'ox-input';
      baziYear.placeholder = '留空则不排流年';
      yf.appendChild(baziYear);
      n.appendChild(yf);
      var mf = el('div', 'ox-field');
      var mlab = el('label', 'ox-label', '流月（可选，需先填流年）');
      mlab.htmlFor = 'ox-bazi-transit-month';
      mf.appendChild(mlab);
      baziMonth = document.createElement('select');
      baziMonth.id = 'ox-bazi-transit-month';
      baziMonth.className = 'ox-select';
      baziMonth.appendChild(opt('', '不排流月'));
      for (var bm = 1; bm <= 12; bm++) baziMonth.appendChild(opt(String(bm), bm + '月'));
      mf.appendChild(baziMonth);
      n.appendChild(mf);
      var dff = el('div', 'ox-field');
      var dfl = el('label', 'ox-label', '流日区间（可选，起始日期需先填流年）');
      dfl.htmlFor = 'ox-bazi-liuri-start';
      dff.appendChild(dfl);
      baziLiuriStart = document.createElement('input');
      baziLiuriStart.type = 'date';
      baziLiuriStart.id = 'ox-bazi-liuri-start';
      baziLiuriStart.className = 'ox-input';
      dff.appendChild(baziLiuriStart);
      var ddl = el('label', 'ox-label ox-label-inline', '连续天数（1–31）');
      ddl.htmlFor = 'ox-bazi-liuri-days';
      dff.appendChild(ddl);
      baziLiuriDays = document.createElement('input');
      baziLiuriDays.type = 'number';
      baziLiuriDays.min = '1'; baziLiuriDays.max = '31'; baziLiuriDays.step = '1';
      baziLiuriDays.id = 'ox-bazi-liuri-days';
      baziLiuriDays.className = 'ox-input';
      baziLiuriDays.placeholder = '默认 30 天';
      dff.appendChild(baziLiuriDays);
      n.appendChild(dff);
      n.appendChild(el('p', 'ox-module-note', '岁运按传统子平规则提示：流年/流月/流日只作时间层参考与干支关系说明，不预测录取、薪资或现实结果；留空则只排本命与既有大运。'));
    } else if (module === 'ziwei') {
      var sf = el('div', 'ox-field');
      var slab = el('label', 'ox-label', '四化流派');
      slab.htmlFor = 'ox-ziwei-school';
      sf.appendChild(slab);
      zwSchool = document.createElement('select');
      zwSchool.id = 'ox-ziwei-school';
      zwSchool.className = 'ox-select';
      zwSchool.appendChild(opt('heluo', '河洛四化（默认，含飞星自化）'));
      zwSchool.appendChild(opt('zhongzhou', '中州派四化（戊科太阳、庚科天府、壬科天府）'));
      sf.appendChild(zwSchool);
      n.appendChild(sf);
      var tyf = el('div', 'ox-field');
      var tyl = el('label', 'ox-label', '运限目标流年（可选，公历 1900–2200，按流年干支叠宫）');
      tyl.htmlFor = 'ox-ziwei-target-year';
      tyf.appendChild(tyl);
      zwTargetYear = document.createElement('input');
      zwTargetYear.type = 'number';
      zwTargetYear.min = '1900'; zwTargetYear.max = '2200'; zwTargetYear.step = '1';
      zwTargetYear.id = 'ox-ziwei-target-year';
      zwTargetYear.className = 'ox-input';
      zwTargetYear.placeholder = '留空则按出生公历年';
      tyf.appendChild(zwTargetYear);
      n.appendChild(tyf);
      n.appendChild(el('p', 'ox-module-note', '运限叠宫把大限与流年命宫叠到本命十二宫上，仅作传统规则提示，不预测录取、薪资或现实结果；中州派不输出宫干飞化与来因宫。'));
    }

    n.appendChild(makeAskFields(module));
    var actions = el('div', 'ox-actions');
    actions.appendChild(btn('ox-btn ox-btn-primary', '生成排盘', function () {
      var pid = sel.value;
      if (!pid) { flashError('请先选择档案（或到「我的档案」新建）'); return; }
      var input = {};
      if (module === 'bazi') {
        var putInt = function (field, key, labelText, min, max) {
          var raw = String(field.value || '').trim();
          if (!raw) return true;
          if (!/^\d+$/.test(raw)) { flashError(labelText + ' 需为整数'); return false; }
          var v = parseInt(raw, 10);
          if (v < min || v > max) { flashError(labelText + ' 需在 ' + min + '–' + max); return false; }
          input[key] = v;
          return true;
        };
        if (!putInt(baziYear, 'transit_year', '流年', 1900, 2100)) return;
        if (baziMonth.value) input.transit_month = Number(baziMonth.value);
        var ls = String(baziLiuriStart.value || '').trim();
        if (ls) {
          if (!/^\d{4}-\d{2}-\d{2}$/.test(ls)) { flashError('流日起始日期格式无效'); return; }
          input.liuri_start = ls;
        }
        if (baziLiuriDays.value) {
          if (!putInt(baziLiuriDays, 'liuri_days', '流日天数', 1, 31)) return;
        }
        if ((input.transit_month || input.liuri_start) && !input.transit_year) {
          flashError('排流月 / 流日需先填写流年');
          return;
        }
      } else if (module === 'ziwei') {
        if (zwSchool.value && zwSchool.value !== 'heluo') input.school = zwSchool.value;
        var rawTarget = String(zwTargetYear.value || '').trim();
        if (rawTarget) {
          if (!/^\d+$/.test(rawTarget)) { flashError('运限目标流年需为整数'); return; }
          var tyv = parseInt(rawTarget, 10);
          if (tyv < 1900 || tyv > 2200) { flashError('运限目标流年需在 1900–2200'); return; }
          input.target_year = tyv;
        }
      }
      doCreateReading(module, input, false, { profile_id: pid });
    }));
    actions.appendChild(btn('ox-btn ox-btn-ghost', '管理档案', function () { selectView('profiles'); }));
    n.appendChild(actions);
    panel.appendChild(n);
  }

  // ---------------------------------------------------------------------------
  // 奇门
  // ---------------------------------------------------------------------------

  function renderQimen(panel) {
    clear(panel);
    var n = el('div', 'ox-module');
    n.appendChild(el('p', 'ox-module-intro', '按当下时间起奇门九宫（默认拆补法，可选置闰法/茅山法），看局数/值符值使/八门九星八神/天地盘与空亡，作传统文化参考。'));
    n.appendChild(el('p', 'ox-module-note ox-time-note', '时间按北京标准时输入；不自动校正中国 1986–1991 年历史夏令时（该期间请先换算为北京标准时）。奇门不启用真太阳时，不做经度修正。'));
    n.appendChild(makeAskFields('qimen'));
    var f = el('div', 'ox-field');
    var qlab = el('label', 'ox-label', '起盘时间（北京时间，默认当前上海时间）');
    qlab.htmlFor = 'ox-qimen-time';
    f.appendChild(qlab);
    var tinput = document.createElement('input');
    tinput.type = 'datetime-local';
    tinput.id = 'ox-qimen-time';
    tinput.value = nowShanghaiDateTimeLocal();
    tinput.className = 'ox-input';
    f.appendChild(tinput);
    n.appendChild(f);
    var jf = el('div', 'ox-field');
    var jlab = el('label', 'ox-label', '定局法');
    jlab.htmlFor = 'ox-qimen-ju-method';
    jf.appendChild(jlab);
    var jsel = document.createElement('select');
    jsel.id = 'ox-qimen-ju-method';
    jsel.className = 'ox-select';
    jsel.appendChild(opt('chai_bu', '拆补法（默认）'));
    jsel.appendChild(opt('zhi_run', '置闰法'));
    jsel.appendChild(opt('mao_shan', '茅山法'));
    jf.appendChild(jsel);
    n.appendChild(jf);
    n.appendChild(el('p', 'ox-module-note', '定局法是奇门起局的口径选择：不同方法在节气交界附近可能得到不同局数；回看历史时按当时所选方法显示。'));
    var ptf = el('div', 'ox-field');
    var ptl = el('label', 'ox-label', '盘种');
    ptl.htmlFor = 'ox-qimen-pan-type';
    ptf.appendChild(ptl);
    var ptsel = document.createElement('select');
    ptsel.id = 'ox-qimen-pan-type';
    ptsel.className = 'ox-select';
    ptsel.appendChild(opt('hour', '时盘（默认，按当值时辰起局）'));
    ptsel.appendChild(opt('day', '日盘（按日柱当值干支起局）'));
    ptsel.appendChild(opt('month', '月盘（按月柱当值干支起局）'));
    ptsel.appendChild(opt('year', '年盘（按年柱当值干支起局）'));
    ptf.appendChild(ptsel);
    n.appendChild(ptf);
    var psf = el('div', 'ox-field');
    var psl = el('label', 'ox-label', '盘式');
    psl.htmlFor = 'ox-qimen-pan-style';
    psf.appendChild(psl);
    var pssel = document.createElement('select');
    pssel.id = 'ox-qimen-pan-style';
    pssel.className = 'ox-select';
    pssel.appendChild(opt('zhuan', '转盘（默认）'));
    pssel.appendChild(opt('fei', '飞盘（九星八门奇仪飞布）'));
    psf.appendChild(pssel);
    n.appendChild(psf);
    n.appendChild(el('p', 'ox-module-note', '日/月/年盘以对应柱的当值干支起局，并沿用所选定局法；飞盘按洛书序飞布九星八门三奇六仪，不套用转盘结果。两者均为公开简化口径，属传统文化参考，不构成现实决策依据。'));
    var actions = el('div', 'ox-actions');
    actions.appendChild(btn('ox-btn ox-btn-primary', '起盘', function () {
      if (!requireQuestion('qimen')) return;
      var t = parseDateTimeLocal(tinput.value);
      if (!t) { flashError('时间格式无效'); return; }
      var qinput = {
        year: t.year, month: t.month, day: t.day, hour: t.hour, minute: t.minute,
        ju_method: jsel.value
      };
      if (ptsel.value && ptsel.value !== 'hour') qinput.pan_type = ptsel.value;
      if (pssel.value && pssel.value !== 'zhuan') qinput.pan_style = pssel.value;
      doCreateReading('qimen', qinput);
    }));
    n.appendChild(actions);
    panel.appendChild(n);
  }

  // ---------------------------------------------------------------------------
  // 盘面渲染（按模块）
  // ---------------------------------------------------------------------------

  function renderBoard(module, board) {
    if (!board || typeof board !== 'object') {
      return { node: el('p', 'ox-empty', '暂未取到盘面数据') };
    }
    try {
      if (module === 'liuyao') return renderLiuyaoBoard(board);
      if (module === 'bazi') return renderBaziBoard(board);
      if (module === 'ziwei') return renderZiweiBoard(board);
      if (module === 'qimen') return renderQimenBoard(board);
    } catch (e) { /* fall through */ }
    return { node: el('p', 'ox-empty', '盘面渲染异常，请回看原始数据') };
  }

  // ---------------------------------------------------------------------------
  // 专业盘解（board.professional，本地确定性规则输出；只当文本节点渲染）
  // ---------------------------------------------------------------------------

  var QIMEN_JU_METHODS = {
    chai_bu: '拆补法',
    zhi_run: '置闰法',
    mao_shan: '茅山法'
  };
  var QIMEN_JU_METHOD_LEGACY = '拆补（旧记录默认）';

  function professionalOf(reading) {
    if (!reading || typeof reading !== 'object') return null;
    var board = reading.board && typeof reading.board === 'object' ? reading.board : {};
    var p = board.professional;
    if (!p || typeof p !== 'object' || Array.isArray(p)) p = reading.professional;
    if (!p || typeof p !== 'object' || Array.isArray(p)) return null;
    var sections = Array.isArray(p.sections) ? p.sections : [];
    var highlights = Array.isArray(p.highlights) ? p.highlights : [];
    var notes = Array.isArray(p.notes) ? p.notes : [];
    if (!p.title && !sections.length && !highlights.length && !notes.length) return null;
    return p;
  }

  function stringList(value) {
    if (!Array.isArray(value)) return [];
    return value.filter(function (x) { return typeof x === 'string' && x.trim() !== ''; });
  }

  function renderProfessional(reading) {
    var prof = professionalOf(reading);
    if (!prof) return null;
    var n = el('div', 'ox-prof');
    var head = el('div', 'ox-prof-head');
    head.appendChild(el('div', 'ox-section-title', prof.title ? String(prof.title) : '专业盘解'));
    head.appendChild(el('span', 'ox-prof-badge', '本地规则解读 · 文化参考'));
    n.appendChild(head);
    if (prof.school) {
      var school = el('p', 'ox-prof-school');
      school.appendChild(el('span', 'ox-prof-school-label', '口径：'));
      school.appendChild(el('span', 'ox-prof-school-text', String(prof.school)));
      n.appendChild(school);
    }
    var highlights = stringList(prof.highlights);
    if (highlights.length) {
      var hl = el('div', 'ox-prof-highlights');
      hl.appendChild(el('div', 'ox-prof-subtitle', '要点'));
      var hlList = el('ul', 'ox-prof-list ox-prof-hl-list');
      highlights.forEach(function (x) { hlList.appendChild(el('li', 'ox-prof-hl', x)); });
      hl.appendChild(hlList);
      n.appendChild(hl);
    }
    (Array.isArray(prof.sections) ? prof.sections : []).forEach(function (sec) {
      if (!sec || typeof sec !== 'object') return;
      var items = stringList(sec.items);
      if (!sec.title && !items.length) return;
      var s = el('section', 'ox-prof-section');
      if (sec.id) s.setAttribute('data-prof-section', String(sec.id));
      if (sec.title) s.appendChild(el('h3', 'ox-prof-sec-title', String(sec.title)));
      if (items.length) {
        var list = el('ul', 'ox-prof-list');
        items.forEach(function (x) { list.appendChild(el('li', 'ox-prof-item', x)); });
        s.appendChild(list);
      }
      n.appendChild(s);
    });
    var notes = stringList(prof.notes);
    if (notes.length) {
      var notesWrap = el('div', 'ox-prof-notes');
      notesWrap.appendChild(el('div', 'ox-prof-subtitle', '说明'));
      notes.forEach(function (x) { notesWrap.appendChild(el('p', 'ox-prof-note', x)); });
      n.appendChild(notesWrap);
    }
    n.appendChild(el('p', 'ox-prof-disclaimer', prof.disclaimer
      ? String(prof.disclaimer)
      : '本块由本地确定性规则推导，属传统文化参考，不构成现实预测，也不提供录用概率或结果承诺。'));
    return n;
  }

  // 定局法显示：新记录按提交的 input.ju_method；旧记录没有该字段时标明默认口径。
  function qimenJuMethodLabel(method, input) {
    var cur = state.currentReading || {};
    var saved = input || cur.input || null;
    var key = saved && saved.ju_method;
    if (key && QIMEN_JU_METHODS[key]) return QIMEN_JU_METHODS[key];
    if (key && typeof key === 'string') return String(key);
    if (!saved && method && method.name) return method.name;
    return QIMEN_JU_METHOD_LEGACY;
  }

  function qimenPanTypeLabel(board) {
    var t = board.pan_type || 'hour';
    var map = { hour: '时盘（当值时辰）', day: '日盘（当值日柱）', month: '月盘（当值月柱）', year: '年盘（当值年柱）' };
    return board.pan_type_label || map[t] || t;
  }

  function qimenPanStyleLabel(board) {
    var s = board.pan_style || 'zhuan';
    var map = { zhuan: '转盘', fei: '飞盘（九星八门奇仪飞布）' };
    return board.pan_style_label || map[s] || s;
  }

  function renderLiuyaoBoard(board) {
    var n = el('div', 'ox-liuyao');
    var chart = board.chart || {};
    var meta = chart.meta || {};
    var primary = chart.primary || {};
    var changed = chart.changed || null;
    var analysis = board.analysis || {};

    var gz = el('div', 'ox-gz');
    gz.appendChild(el('span', 'ox-gz-item', '日柱 ' + (meta.dayGanzhi || '—')));
    gz.appendChild(el('span', 'ox-gz-item', '月建 ' + (meta.monthBranch || '—')));
    n.appendChild(gz);

    // 原「本卦 / 变卦」两张摘要卡已合并进下方卦象对照；保留旧逐爻明细与铜钱。
    var gua = renderLiuyaoGua(primary, changed);
    if (gua) n.appendChild(gua);

    // 六爻：数据按初爻→上爻存储，显示时倒序排，让上爻在最上、初爻在最下。
    n.appendChild(el('p', 'ox-lines-note', '卦象自下而上显示：初爻在最下，上爻在最上。'));
    var lines = el('div', 'ox-line-list');
    var displayLines = (Array.isArray(primary.lines) ? primary.lines : []).map(function (line, index) {
      return { line: line, position: Number(line.position) || (index + 1) };
    }).sort(function (a, b) { return b.position - a.position; });
    displayLines.forEach(function (entry) {
      var line = entry.line;
      var position = entry.position;
      var row = el('div', 'ox-line');
      row.setAttribute('data-position', String(position));
      row.appendChild(el('span', 'ox-line-pos', liuyaoLineName(position) + (line.shiYing ? '·' + line.shiYing : '')));
      row.appendChild(el('span', 'ox-line-gz', line.ganzhi || ''));
      row.appendChild(el('span', 'ox-line-qin', line.liuqin || ''));
      row.appendChild(el('span', 'ox-line-shen', line.liushen || ''));
      row.appendChild(el('span', 'ox-line-val', (line.valueName || '') + (line.moving ? '·动' : '')));
      if (line.void) row.appendChild(el('span', 'ox-line-void', '空亡'));
      if (line.coins) {
        var cs = el('span', 'ox-coins ox-coins-sm');
        line.coins.forEach(function (c) { cs.appendChild(coinFaceNode(c)); });
        row.appendChild(cs);
      }
      lines.appendChild(row);
    });
    n.appendChild(lines);

    if (primary.hidden && primary.hidden.length) {
      var hid = el('div', 'ox-hidden');
      hid.appendChild(el('span', 'ox-hidden-title', '伏神：'));
      primary.hidden.forEach(function (h) {
        hid.appendChild(el('span', 'ox-hidden-item', (h.liuqin || '') + (h.ganzhi ? '(' + h.ganzhi + ')' : '')));
      });
      n.appendChild(hid);
    }

    // 用神
    var use = analysis.useSpirits || {};
    if (use && Object.keys(use).length) {
      var us = el('div', 'ox-use');
      us.appendChild(el('span', 'ox-use-title', '用神：'));
      ['self', 'other', 'official', 'document'].forEach(function (k) {
        var u = use[k];
        if (!u) return;
        us.appendChild(el('span', 'ox-use-item', (u.liuqin || k) + (u.position ? '·' + u.position + '爻' : u.hidden ? '·伏神' : '')));
      });
      n.appendChild(us);
    }

    // 信号（按 tone 分组）
    var signals = analysis.signals || [];
    var tones = [
      ['favorable', '有利提示', 'ox-sig-good'],
      ['caution', '注意提示', 'ox-sig-caution'],
      ['neutral', '中性提示', 'ox-sig-neutral'],
      ['info', '背景信息', 'ox-sig-info'],
    ];
    tones.forEach(function (tg) {
      var items = signals.filter(function (s) { return s.tone === tg[0]; });
      if (!items.length) return;
      var g = el('div', 'ox-sig-group ' + tg[2]);
      g.appendChild(el('div', 'ox-sig-title', tg[1] + '（' + items.length + '）'));
      items.forEach(function (s) {
        g.appendChild(el('p', 'ox-sig-item', s.label + (s.detail ? '：' + s.detail : '')));
      });
      n.appendChild(g);
    });

    var sum = analysis.summary || {};
    if (sum && sum.note) n.appendChild(el('p', 'ox-sig-note', String(sum.note)));
    if (analysis.disclaimer) n.appendChild(el('p', 'ox-sig-disclaimer', String(analysis.disclaimer)));
    return { node: n };
  }

  // 新增：传统卦象对照图（本卦 / 变卦 + 六神、六亲、纳甲、世应、动爻、伏神）。
  // 只负责展示；不改变排盘结果，也不替代下面的逐爻明细与铜钱。
  function guaByPosition(hex) {
    var map = {};
    if (hex && Array.isArray(hex.lines)) {
      hex.lines.forEach(function (line) {
        var pos = Number(line && line.position);
        if (pos >= 1 && pos <= 6) map[pos] = line;
      });
    }
    return map;
  }

  function guaStroke(line, moving) {
    var yinYang = line && line.yinYang === '阳' ? '阳' : '阴';
    var span = el('span', 'ox-gua-stroke ' + (yinYang === '阳' ? 'is-yang' : 'is-yin') + (moving ? ' is-moving' : ''));
    span.setAttribute('aria-hidden', 'true');
    span.appendChild(el('span', 'ox-gua-bar'));
    if (yinYang === '阴') span.appendChild(el('span', 'ox-gua-bar'));
    return span;
  }

  function guaWho(label, hex, isRight) {
    var wrap = el('div', 'ox-gua-who' + (isRight ? ' is-right' : ''));
    wrap.appendChild(el('span', 'ox-gua-kind', label));
    wrap.appendChild(el('strong', 'ox-gua-name', (hex && hex.name) || '—'));
    var bits = [];
    if (hex && hex.upperTrigram && hex.lowerTrigram) bits.push('上' + hex.upperTrigram + '下' + hex.lowerTrigram);
    if (hex && hex.palace) bits.push(String(hex.palace) + '宫');
    if (hex && hex.stage) bits.push(String(hex.stage));
    if (bits.length) wrap.appendChild(el('span', 'ox-gua-meta-text', bits.join(' · ')));
    return wrap;
  }

  function renderLiuyaoGua(primary, changed) {
    if (!primary || !Array.isArray(primary.lines) || !primary.lines.length) return null;
    var mainLines = guaByPosition(primary);
    var changedLines = guaByPosition(changed);
    var isSolo = !changed || !Object.keys(changedLines).length;
    var n = el('section', 'ox-gua' + (isSolo ? ' is-solo' : ''));
    n.setAttribute('aria-label', '六爻卦象');
    var head = el('div', 'ox-gua-head');
    head.appendChild(el('h3', 'ox-gua-title', '卦象'));
    head.appendChild(el('span', 'ox-gua-hint', '六神 · 六亲 · 纳甲 · 世应 · 动爻'));
    n.appendChild(head);

    var board = el('div', 'ox-gua-board');
    var top = el('div', 'ox-gua-top');
    top.appendChild(guaWho('本卦', primary, false));
    if (!isSolo) {
      top.appendChild(el('span', 'ox-gua-arrowhead', '→'));
      top.appendChild(guaWho('变卦', changed, true));
    }
    board.appendChild(top);

    var hiddenByPos = {};
    (Array.isArray(primary.hidden) ? primary.hidden : []).forEach(function (h) {
      var pos = Number(h && h.position);
      if (pos >= 1 && pos <= 6) hiddenByPos[pos] = h;
    });

    // 与下面明细一致：上爻在上、初爻在下；数据本身仍按 position 1→6 读取。
    for (var p = 6; p >= 1; p--) {
      var line = mainLines[p] || {};
      var cLine = changedLines[p] || null;
      var row = el('div', 'ox-gua-row' + (line.moving ? ' is-moving' : ''));
      row.setAttribute('data-position', String(p));

      var meta = el('div', 'ox-gua-meta');
      meta.appendChild(el('span', 'ox-gua-shen', line.liushen || ''));
      meta.appendChild(el('span', 'ox-gua-qin', line.liuqin || ''));
      meta.appendChild(el('span', 'ox-gua-gz', line.ganzhi || ''));
      if (line.void) meta.appendChild(el('span', 'ox-gua-void', '空'));
      var hidden = hiddenByPos[p];
      if (hidden) meta.appendChild(el('span', 'ox-gua-fu', '伏：' + (hidden.liuqin || '') + (hidden.ganzhi ? ' ' + hidden.ganzhi : '')));
      row.appendChild(meta);

      row.appendChild(guaStroke(line, !!line.moving));
      var mark = el('span', 'ox-gua-shiying' + (line.shiYing === '世' ? ' is-shi' : line.shiYing === '应' ? ' is-ying' : ''), line.shiYing || '');
      row.appendChild(mark);

      if (!isSolo) {
        row.appendChild(el('span', 'ox-gua-change', line.moving ? '动→' : ''));
        row.appendChild(guaStroke(cLine || { yinYang: line.yinYang }, !!line.moving));
        var cMeta = el('div', 'ox-gua-meta is-right');
        if (cLine) {
          cMeta.appendChild(el('span', 'ox-gua-qin', cLine.liuqin || ''));
          cMeta.appendChild(el('span', 'ox-gua-gz', cLine.ganzhi || ''));
          if (cLine.void) cMeta.appendChild(el('span', 'ox-gua-void', '空'));
        }
        row.appendChild(cMeta);
      }
      board.appendChild(row);
    }
    n.appendChild(board);
    return n;
  }

  function renderBaziBoard(board) {
    var n = el('div', 'ox-bazi');
    var pillars = board.pillars || {};
    var pnames = [['year', '年柱'], ['month', '月柱'], ['day', '日柱'], ['time', '时柱']];
    var WUXING_CLASS = { '木': 'mu', '火': 'huo', '土': 'tu', '金': 'jin', '水': 'shui' };
    var STEM_ELEMENT = {
      '甲': '木', '乙': '木', '丙': '火', '丁': '火', '戊': '土',
      '己': '土', '庚': '金', '辛': '金', '壬': '水', '癸': '水'
    };
    var STEM_HE = [['甲', '己'], ['乙', '庚'], ['丙', '辛'], ['丁', '壬'], ['戊', '癸']];
    var BRANCH_RELATIONS = {
      '六合': [['子', '丑'], ['寅', '亥'], ['卯', '戌'], ['辰', '酉'], ['巳', '申'], ['午', '未']],
      '六冲': [['子', '午'], ['丑', '未'], ['寅', '申'], ['卯', '酉'], ['辰', '戌'], ['巳', '亥']],
      '六害': [['子', '未'], ['丑', '午'], ['寅', '巳'], ['卯', '辰'], ['申', '亥'], ['酉', '戌']],
      '相刑': [['寅', '巳'], ['巳', '申'], ['申', '寅'], ['丑', '戌'], ['戌', '未'], ['未', '丑'],
             ['子', '卯'], ['卯', '子'], ['辰', '辰'], ['午', '午'], ['酉', '酉'], ['亥', '亥']]
    };

    function elemClass(element) {
      var code = WUXING_CLASS[element];
      return code ? ' ox-bw-' + code : '';
    }
    function stemRelation(a, b) {
      for (var i = 0; i < STEM_HE.length; i++) {
        var pair = STEM_HE[i];
        if ((a === pair[0] && b === pair[1]) || (a === pair[1] && b === pair[0])) {
          return '天干五合（' + a + b + '）';
        }
      }
      return '';
    }
    function branchRelations(a, b) {
      var out = [];
      Object.keys(BRANCH_RELATIONS).forEach(function (kind) {
        BRANCH_RELATIONS[kind].forEach(function (pair) {
          if ((a === pair[0] && b === pair[1]) || (a === pair[1] && b === pair[0])) {
            if (out.indexOf(kind) < 0) out.push(kind);
          }
        });
      });
      return out;
    }
    function relationText(a, b) {
      var bits = [];
      var stem = stemRelation(a.stem, b.stem);
      if (stem) bits.push(stem);
      branchRelations(a.branch, b.branch).forEach(function (kind) {
        bits.push('地支' + kind + '（' + a.branch + b.branch + '）');
      });
      return bits.join('、');
    }
    function clearNode(node) {
      while (node.firstChild) node.removeChild(node.firstChild);
    }
    function addInfo(parent, k, v) {
      var row = el('div', 'ox-binfo-row');
      row.appendChild(el('span', 'ox-binfo-k', k));
      row.appendChild(el('span', 'ox-binfo-v', (v === undefined || v === null || v === '') ? '—' : String(v)));
      parent.appendChild(row);
    }
    function makeRow(label, valueNode) {
      var row = el('span', 'ox-brow');
      row.appendChild(el('span', 'ox-brow-k', label));
      var value = el('span', 'ox-brow-v');
      if (typeof valueNode === 'string') value.appendChild(document.createTextNode(valueNode));
      else if (valueNode) value.appendChild(valueNode);
      row.appendChild(value);
      return row;
    }
    function bigChar(word, element) {
      var box = el('span', 'ox-bchar' + elemClass(element));
      box.appendChild(el('span', 'ox-bchar-word', word || '—'));
      box.appendChild(el('span', 'ox-bchar-elem', element || ''));
      return box;
    }
    function hideValue(pobj) {
      var box = el('span', 'ox-bhide');
      var hidden = Array.isArray(pobj.hide_gan) ? pobj.hide_gan : [];
      var shi = Array.isArray(pobj.zhi_shi_shen) ? pobj.zhi_shi_shen : [];
      hidden.forEach(function (g, i) {
        var item = el('span', 'ox-bhide-item');
        item.appendChild(el('span', 'ox-bhide-gan' + elemClass(STEM_ELEMENT[g]), g));
        if (shi[i]) item.appendChild(el('span', 'ox-bhide-shen', shi[i]));
        box.appendChild(item);
      });
      if (!hidden.length) box.appendChild(el('span', 'ox-bhide-shen', '—'));
      return box;
    }

    var wrap = el('div', 'ox-bchart-wrap');
    var chart = el('div', 'ox-bchart');
    var detail = el('div', 'ox-bdetail');
    var cards = [];
    var selectedKey = null;

    function renderOverview() {
      clearNode(detail);
      detail.className = 'ox-bdetail';
      selectedKey = null;
      cards.forEach(function (c) {
        c.node.className = c.baseClass;
        c.node.setAttribute('aria-pressed', 'false');
      });
      var head = el('div', 'ox-bdetail-head');
      head.appendChild(el('div', 'ox-bdetail-title', '八字命盘'));
      var chips = el('div', 'ox-bsummary');
      if (board.day_master) {
        chips.appendChild(el('span', 'ox-bchip ox-bchip-strong', '日主 ' + board.day_master + (board.day_master_element ? ' · ' + board.day_master_element : '')));
      }
      var fav0 = board.favorable || {};
      if (fav0.verdict) chips.appendChild(el('span', 'ox-bchip', '扶抑 ' + fav0.verdict));
      if (fav0.elements && fav0.elements.length) chips.appendChild(el('span', 'ox-bchip', '喜用 ' + fav0.elements.join('、')));
      if (chips.childNodes.length) head.appendChild(chips);
      detail.appendChild(head);
      var info = el('div', 'ox-binfo-grid');
      if (board.day_master) addInfo(info, '日主', board.day_master + (board.day_master_element ? '（' + board.day_master_element + '）' : ''));
      if (board.zi_mode) addInfo(info, '换日口径', board.zi_mode === 'zichu' ? '子初换日 23:00' : '晚子时 24:00');
      if (board.true_solar_time) addInfo(info, '真太阳时', '已开启');
      if (board.ming_gong) addInfo(info, '命宫', board.ming_gong);
      if (board.shen_gong) addInfo(info, '身宫', board.shen_gong);
      if (board.tai_yuan) addInfo(info, '胎元', board.tai_yuan + (board.tai_yuan_nayin ? '（' + board.tai_yuan_nayin + '）' : ''));
      if (board.tai_xi) addInfo(info, '胎息', board.tai_xi);
      detail.appendChild(info);
      detail.appendChild(el('p', 'ox-bdetail-hint', '点击任一柱查看藏干十神、纳音、十二长生、旬空与柱间关系；再次点击该柱或点「返回命盘」回到总览。'));
    }

    function renderDetail(key, label, p) {
      clearNode(detail);
      detail.className = 'ox-bdetail is-detail';
      selectedKey = key;
      cards.forEach(function (c) {
        var isSel = c.key === key;
        c.node.className = c.baseClass + (isSel ? ' is-selected' : '');
        c.node.setAttribute('aria-pressed', isSel ? 'true' : 'false');
      });
      var head = el('div', 'ox-bdetail-head');
      var title = el('div', 'ox-bdetail-title');
      title.appendChild(document.createTextNode(label + ' · ' + (p.ganzhi || '—')));
      if (key === 'day') title.appendChild(el('span', 'ox-bpillar-tag', '日主'));
      head.appendChild(title);
      detail.appendChild(head);
      var sub = [];
      if (p.stem) sub.push('天干 ' + p.stem + (p.stem_element ? '（' + p.stem_element + '）' : ''));
      if (p.branch) sub.push('地支 ' + p.branch + (p.branch_element ? '（' + p.branch_element + '）' : ''));
      if (p.nayin) sub.push('纳音 ' + p.nayin);
      if (sub.length) detail.appendChild(el('div', 'ox-bdetail-sub', sub.join(' · ')));
      var info = el('div', 'ox-binfo-grid');
      addInfo(info, '天干十神', p.stem_shi_shen || '—');
      var hidden = Array.isArray(p.hide_gan) ? p.hide_gan : [];
      var shi = Array.isArray(p.zhi_shi_shen) ? p.zhi_shi_shen : [];
      var hiddenText = hidden.map(function (g, i) {
        return g + (shi[i] ? '·' + shi[i] : '');
      }).join('；') || '—';
      addInfo(info, '藏干十神', hiddenText);
      addInfo(info, '纳音', p.nayin || '—');
      addInfo(info, '十二长生', p.dishi || '—');
      addInfo(info, '旬', p.xun || '—');
      addInfo(info, '旬空', p.xun_kong || '—');
      detail.appendChild(info);
      var relBox = el('div', 'ox-brel');
      relBox.appendChild(el('div', 'ox-brel-title', '与其他三柱的柱间关系'));
      var any = false;
      pnames.forEach(function (pair) {
        if (pair[0] === key) return;
        var other = pillars[pair[0]] || {};
        var text = relationText(p, other);
        if (!text) return;
        any = true;
        var item = el('p', 'ox-brel-item');
        item.appendChild(el('span', 'ox-brel-pillar', pair[1] + ' ' + (other.ganzhi || '—') + '：'));
        item.appendChild(document.createTextNode(text));
        relBox.appendChild(item);
      });
      if (!any) relBox.appendChild(el('p', 'ox-brel-item', '未提示天干五合、地支六合/六冲/六害/相刑。'));
      relBox.appendChild(el('p', 'ox-brel-note', '仅按柱面干支做传统关系提示，不含合化、力量强弱与格局判定。'));
      detail.appendChild(relBox);
      detail.appendChild(btn('ox-btn ox-btn-sm ox-bdetail-back', '返回命盘', function () { renderOverview(); }));
    }

    pnames.forEach(function (pair) {
      var key = pair[0];
      var label = pair[1];
      var pobj = pillars[key] || {};
      var baseClass = 'ox-bpillar' + (key === 'day' ? ' is-day' : '');
      var card = el('button', baseClass);
      card.type = 'button';
      card.setAttribute('data-pillar', key);
      card.setAttribute('data-ganzhi', pobj.ganzhi || '');
      card.setAttribute('aria-pressed', 'false');
      card.setAttribute('aria-label', label + (pobj.ganzhi ? ' ' + pobj.ganzhi : '') +
        '，天干十神' + (pobj.stem_shi_shen || '未知') + '；点击查看该柱详情');
      var head = el('span', 'ox-bpillar-head');
      head.appendChild(el('span', 'ox-bpillar-label', label));
      if (key === 'day') head.appendChild(el('span', 'ox-bpillar-tag', '日主'));
      card.appendChild(head);
      card.appendChild(el('span', 'ox-bpillar-shishen', pobj.stem_shi_shen || '—'));
      var chars = el('span', 'ox-bpillar-chars');
      chars.appendChild(bigChar(pobj.stem, pobj.stem_element));
      chars.appendChild(bigChar(pobj.branch, pobj.branch_element));
      card.appendChild(chars);
      var rows = el('span', 'ox-brows');
      rows.appendChild(makeRow('藏干', hideValue(pobj)));
      rows.appendChild(makeRow('纳音', pobj.nayin || '—'));
      rows.appendChild(makeRow('长生', pobj.dishi || '—'));
      rows.appendChild(makeRow('空亡', pobj.xun_kong || '—'));
      card.appendChild(rows);
      card.addEventListener('click', function () {
        if (selectedKey === key) renderOverview();
        else renderDetail(key, label, pobj);
      });
      cards.push({ node: card, key: key, baseClass: baseClass });
      chart.appendChild(card);
    });
    wrap.appendChild(chart);
    n.appendChild(wrap);
    n.appendChild(detail);
    renderOverview();

    var fav = board.favorable || {};
    if (fav.verdict || (fav.elements && fav.elements.length)) {
      var f = el('div', 'ox-section');
      f.appendChild(el('div', 'ox-section-title', '喜用五行（简化启发式）'));
      if (fav.verdict) f.appendChild(el('p', 'ox-local-summary', String(fav.verdict)));
      if (fav.elements && fav.elements.length) f.appendChild(el('p', 'ox-local-item', '喜用五行：' + fav.elements.join('、')));
      if (fav.ten_gods && fav.ten_gods.length) f.appendChild(el('p', 'ox-local-item', '对应十神：' + fav.ten_gods.join('、')));
      if (fav.note) f.appendChild(el('p', 'ox-sig-note', String(fav.note)));
      n.appendChild(f);
    }

    var yun = board.yun || {};
    if (yun.list && yun.list.length) {
      var d = el('div', 'ox-section');
      d.appendChild(el('div', 'ox-section-title', '大运（' + (yun.forward ? '顺行' : '逆行') + ' · ' + (yun.start_text || '') + '）'));
      var ul = el('div', 'ox-dayun');
      yun.list.forEach(function (y) {
        var c = el('div', 'ox-dayun-item');
        c.appendChild(el('div', 'ox-dayun-gz', y.ganzhi || ''));
        c.appendChild(el('div', 'ox-dayun-age', (y.start_age || '') + '–' + (y.end_age || '') + '岁'));
        ul.appendChild(c);
      });
      d.appendChild(ul);
      n.appendChild(d);
    }
    return { node: n };
  }

  function kv(k, v) {
    var d = el('div', 'ox-kv-item');
    d.appendChild(el('span', 'ox-kv-k', k));
    d.appendChild(el('span', 'ox-kv-v', v));
    return d;
  }

  function renderZiweiBoard(board) {
    var n = el('div', 'ox-ziwei');
    var palaces = board.palaces || [];
    var BRANCHES = ['子', '丑', '寅', '卯', '辰', '巳', '午', '未', '申', '酉', '戌', '亥'];
    // 传统四方盘：巳午未申在上，酉戌在右，亥子丑寅在下，卯辰在左，中间 2×2 放命造信息或选中宫位详情。
    var LAYOUT = ['巳', '午', '未', '申', '酉', '戌', '亥', '子', '丑', '寅', '卯', '辰'];
    var POS = {
      '巳': [1, 1], '午': [1, 2], '未': [1, 3], '申': [1, 4],
      '酉': [2, 4], '戌': [3, 4],
      '亥': [4, 4], '子': [4, 3], '丑': [4, 2], '寅': [4, 1],
      '卯': [3, 1], '辰': [2, 1]
    };
    var byBranch = {};
    var cells = [];
    var selectedBranch = null;
    palaces.forEach(function (p) {
      if (p && p.earthly_branch) byBranch[p.earthly_branch] = p;
    });

    function gz(p) { return (p.heavenly_stem || '') + (p.earthly_branch || ''); }
    function starLabel(s) {
      var t = s.name || '';
      if (s.mutagen) t += '·' + s.mutagen;
      if (s.brightness) t += '·' + s.brightness;
      return t;
    }
    function names(list, mapper) {
      if (!list || !list.length) return '无';
      return list.map(mapper || function (x) { return x.name || ''; }).join('、');
    }
    function addInfo(parent, k, v) {
      var row = el('div', 'ox-zinfo-row');
      row.appendChild(el('span', 'ox-zinfo-k', k));
      row.appendChild(el('span', 'ox-zinfo-v', (v === undefined || v === null || v === '') ? '—' : String(v)));
      parent.appendChild(row);
    }
    function algorithmLabel() {
      if (!board.algorithm) return '';
      return board.algorithm === 'zhongzhou'
        ? '中州派（zhongzhou）'
        : ('通行版（' + board.algorithm + '）');
    }
    function clearNode(node) {
      while (node.firstChild) node.removeChild(node.firstChild);
    }
    function findPalace(predicate) {
      for (var i = 0; i < palaces.length; i++) {
        if (predicate(palaces[i])) return palaces[i];
      }
      return null;
    }
    function branchDistance(a, b) {
      var ai = BRANCHES.indexOf(a);
      var bi = BRANCHES.indexOf(b);
      if (ai < 0 || bi < 0) return -1;
      var d = Math.abs(ai - bi);
      return Math.min(d, 12 - d);
    }
    function relatedOf(p) {
      var out = [];
      palaces.forEach(function (q) {
        var d = branchDistance(p.earthly_branch, q.earthly_branch);
        if (d === 6) out.push({ kind: '对宫', palace: q });
        else if (d === 4) out.push({ kind: '三合', palace: q });
      });
      out.sort(function (a, b) { return a.kind === b.kind ? 0 : (a.kind === '对宫' ? -1 : 1); });
      return out;
    }

    var wrap = el('div', 'ox-zchart-wrap');
    var chart = el('div', 'ox-zchart');
    var center = el('div', 'ox-zcenter');
    center.style.gridRow = '2 / span 2';
    center.style.gridColumn = '2 / span 2';

    function renderBirth() {
      clearNode(center);
      center.className = 'ox-zcenter';
      selectedBranch = null;
      cells.forEach(function (c) {
        c.node.className = c.baseClass;
        c.node.setAttribute('aria-pressed', 'false');
      });
      center.appendChild(el('div', 'ox-zcenter-title', '命盘信息'));
      var info = el('div', 'ox-zcenter-info');
      addInfo(info, '四柱', board.chinese_date);
      var soul = findPalace(function (p) { return p.is_soul_palace; });
      var bodyPalace = findPalace(function (p) { return p.is_body_palace; });
      addInfo(info, '命宫', soul ? (soul.name + ' ' + gz(soul)) : board.soul_palace_branch);
      addInfo(info, '身宫', bodyPalace ? (bodyPalace.name + ' ' + gz(bodyPalace)) : board.body_palace_branch);
      addInfo(info, '五行局', board.five_elements_class);
      addInfo(info, '命主/身主', (board.soul || '—') + ' / ' + (board.body || '—'));
      addInfo(info, '排盘口径', algorithmLabel());
      center.appendChild(info);
      if (board.mutagens && board.mutagens.length) {
        var m = el('div', 'ox-mutagens');
        m.appendChild(el('span', 'ox-section-title-inline', '生年四化'));
        board.mutagens.forEach(function (x) {
          m.appendChild(el('span', 'ox-mutagen', x.star + '·' + x.mutagen));
        });
        center.appendChild(m);
      }
      center.appendChild(el('div', 'ox-zcenter-hint', '点击任一宫位查看星曜、四化、大限与三方四正；再次点击该宫或点「返回命盘」回到中宫。'));
    }

    function renderDetail(p) {
      clearNode(center);
      center.className = 'ox-zcenter is-detail';
      selectedBranch = p.earthly_branch;
      cells.forEach(function (c) {
        var isSel = c.branch === p.earthly_branch;
        var d = branchDistance(c.branch, p.earthly_branch);
        var isRel = !isSel && (d === 4 || d === 6);
        c.node.className = c.baseClass + (isSel ? ' is-selected' : '') + (isRel ? ' is-related' : '');
        c.node.setAttribute('aria-pressed', isSel ? 'true' : 'false');
      });
      var title = el('div', 'ox-zcenter-title');
      title.appendChild(document.createTextNode((p.name || '宫位') + '宫 · ' + gz(p)));
      if (p.is_soul_palace) title.appendChild(el('span', 'ox-zbadge ox-zbadge-soul', '命宫'));
      if (p.is_body_palace) title.appendChild(el('span', 'ox-zbadge ox-zbadge-body', '身宫'));
      if (p.is_original_palace) title.appendChild(el('span', 'ox-zbadge ox-zbadge-origin', '来因宫'));
      center.appendChild(title);
      var subParts = [];
      if (p.changsheng12) subParts.push('长生 ' + p.changsheng12);
      if (p.boshi12) subParts.push('博士 ' + p.boshi12);
      if (p.jiangqian12) subParts.push('将前 ' + p.jiangqian12);
      if (p.suiqian12) subParts.push('岁前 ' + p.suiqian12);
      if (subParts.length) center.appendChild(el('div', 'ox-zcenter-sub', subParts.join(' · ')));
      var info = el('div', 'ox-zcenter-info');
      addInfo(info, '主星', names(p.major_stars, starLabel));
      addInfo(info, '辅星', names(p.minor_stars, starLabel));
      addInfo(info, '杂曜', names(p.adjective_stars));
      addInfo(info, '大限', (p.decadal && p.decadal.range) ? (p.decadal.range[0] + '–' + p.decadal.range[1] + '岁') : '');
      addInfo(info, '小限', (p.ages && p.ages.length) ? p.ages.join('、') : '');
      addInfo(info, '长生十二神', p.changsheng12);
      addInfo(info, '博士十二神', p.boshi12);
      addInfo(info, '将前十二神', p.jiangqian12);
      addInfo(info, '岁前十二神', p.suiqian12);
      var rels = relatedOf(p);
      if (rels.length) {
        var relText = rels.map(function (r) {
          return r.kind + '：' + (r.palace.name || '') + '宫 ' + gz(r.palace) +
            ((r.palace.major_stars && r.palace.major_stars.length) ? '（' + names(r.palace.major_stars) + '）' : '');
        }).join('；');
        addInfo(info, '三方四正', relText);
      }
      center.appendChild(info);
      center.appendChild(btn('ox-btn ox-btn-sm ox-zcenter-back', '返回命盘', function () { renderBirth(); }));
    }

    LAYOUT.forEach(function (branch) {
      var p = byBranch[branch];
      if (!p) return;
      var baseClass = 'ox-zpalace ox-zcell' + (p.is_soul_palace ? ' is-soul' : '') + (p.is_body_palace ? ' is-body' : '');
      var cell = el('button', baseClass);
      cell.type = 'button';
      cell.setAttribute('data-branch', branch);
      var pos = POS[branch];
      if (pos) {
        cell.style.gridRow = String(pos[0]);
        cell.style.gridColumn = String(pos[1]);
      }
      cell.setAttribute('aria-pressed', 'false');
      cell.setAttribute('aria-label', (p.name || '宫位') + ' ' + gz(p) + '，主星：' + names(p.major_stars) + '；点击查看该宫详情');
      var head = el('div', 'ox-zpalace-head');
      head.appendChild(el('span', 'ox-zpalace-name', p.name || ''));
      head.appendChild(el('span', 'ox-zpalace-gz', gz(p)));
      if (p.is_soul_palace) head.appendChild(el('span', 'ox-zbadge ox-zbadge-soul', '命'));
      if (p.is_body_palace) head.appendChild(el('span', 'ox-zbadge ox-zbadge-body', '身'));
      cell.appendChild(head);
      if (p.major_stars && p.major_stars.length) {
        var majorWrap = el('div', 'ox-zstars');
        p.major_stars.forEach(function (s) {
          majorWrap.appendChild(el('span', 'ox-star ox-star-major', starLabel(s)));
        });
        cell.appendChild(majorWrap);
      } else {
        cell.appendChild(el('div', 'ox-zpalace-empty', '无主星'));
      }
      if (p.minor_stars && p.minor_stars.length) {
        var minorWrap = el('div', 'ox-zstars');
        p.minor_stars.forEach(function (s) {
          minorWrap.appendChild(el('span', 'ox-star ox-star-minor', starLabel(s)));
        });
        cell.appendChild(minorWrap);
      }
      if (p.adjective_stars && p.adjective_stars.length) {
        var adjWrap = el('div', 'ox-zstars');
        p.adjective_stars.forEach(function (s) {
          adjWrap.appendChild(el('span', 'ox-star ox-star-adj', s.name));
        });
        cell.appendChild(adjWrap);
      }
      if (p.decadal && p.decadal.range) {
        cell.appendChild(el('div', 'ox-zdecadal', '大限 ' + p.decadal.range[0] + '–' + p.decadal.range[1] + '岁'));
      }
      cell.addEventListener('click', function () {
        if (selectedBranch === p.earthly_branch) renderBirth();
        else renderDetail(p);
      });
      cells.push({ node: cell, branch: branch, baseClass: baseClass });
      chart.appendChild(cell);
    });

    chart.appendChild(center);
    wrap.appendChild(chart);
    n.appendChild(wrap);
    renderBirth();

    if (board.decadal_list && board.decadal_list.length) {
      var dl = el('div', 'ox-section');
      dl.appendChild(el('div', 'ox-section-title', '大限'));
      var ul = el('div', 'ox-decadal-list');
      board.decadal_list.forEach(function (d) {
        var c = el('div', 'ox-decadal-item');
        c.appendChild(el('div', 'ox-decadal-gz', (d.name || '') + ' ' + (d.heavenly_stem || '') + (d.earthly_branch || '')));
        c.appendChild(el('div', 'ox-decadal-range', d.age_range || d.year_range || ''));
        ul.appendChild(c);
      });
      dl.appendChild(ul);
      n.appendChild(dl);
    }
    return { node: n };
  }

  function renderQimenBoard(board) {
    var n = el('div', 'ox-qimen');
    var method = board.method || {};
    var head = el('div', 'ox-kv');
    if (method.dunju) head.appendChild(kv('局数', method.dunju));
    head.appendChild(kv('定局法', qimenJuMethodLabel(method)));
    if (board.pan_type || board.pan_type_label) head.appendChild(kv('盘种', qimenPanTypeLabel(board)));
    if (board.pan_style || board.pan_style_label) head.appendChild(kv('盘式', qimenPanStyleLabel(board)));
    if (board.ref_ganzhi) head.appendChild(kv('当值干支', board.ref_ganzhi));
    if (board.four_pillars) {
      var fp = board.four_pillars;
      head.appendChild(kv('四柱', (fp.year || '') + ' ' + (fp.month || '') + ' ' + (fp.day || '') + ' ' + (fp.time || '')));
    }
    if (board.zhi_fu) head.appendChild(kv('值符', board.zhi_fu.star + ' · ' + board.zhi_fu.palace_name));
    if (board.zhi_shi) head.appendChild(kv('值使', board.zhi_shi.door + ' · ' + board.zhi_shi.palace_name));
    if (board.solar_term && board.solar_term.name) head.appendChild(kv('节气', board.solar_term.name));
    n.appendChild(head);

    // 3x3 九宫（离9上、坎1下）
    var grid = el('div', 'ox-qgrid');
    var order = [4, 9, 2, 3, 5, 7, 8, 1, 6]; // 巽4 离9 坤2 / 震3 中5 兑7 / 艮8 坎1 乾6
    var byNum = {};
    (board.palaces || []).forEach(function (p) { byNum[p.palace] = p; });
    order.forEach(function (num) {
      var p = byNum[num] || { palace: num };
      var cell = el('div', 'ox-qpalace' + (p.is_center ? ' is-center' : ''));
      cell.appendChild(el('div', 'ox-qpalace-num', String(num) + (p.name ? '·' + p.name : '')));
      var body = el('div', 'ox-qpalace-body');
      if (p.star) body.appendChild(el('div', 'ox-qline', p.star));
      if (p.door) body.appendChild(el('div', 'ox-qline', p.door));
      if (p.deity) body.appendChild(el('div', 'ox-qline', p.deity));
      if (p.heaven_stem || p.earth_stem) body.appendChild(el('div', 'ox-qline', '天' + (p.heaven_stem || '—') + ' 地' + (p.earth_stem || '—')));
      if (p.ji_stem) body.appendChild(el('div', 'ox-qline', '寄干 ' + p.ji_stem));
      cell.appendChild(body);
      if (p.notes && p.notes.length) {
        cell.appendChild(el('div', 'ox-qpalace-note', p.notes.join(' ')));
      }
      grid.appendChild(cell);
    });
    n.appendChild(grid);

    if (board.center && board.center.ji_gong) {
      n.appendChild(el('p', 'ox-sig-note', '天禽寄宫：寄于' + board.center.ji_gong + '宫（天芮代天禽）。'));
    }
    var voidInfo = board.void || {};
    if (voidInfo.day) {
      n.appendChild(el('p', 'ox-sig-note', '日空亡：' + voidInfo.day));
    }
    return { node: n };
  }

  // ---------------------------------------------------------------------------
  // 档案视图
  // ---------------------------------------------------------------------------

  function renderProfiles() {
    var panel = state.drawer.querySelector('[data-ox-view="profiles"]');
    if (!panel) return;
    clear(panel);
    var n = el('div', 'ox-module');
    n.appendChild(el('p', 'ox-module-intro', '八字 / 紫微共用出生档案。档案只存你主动填写的信息，可随时编辑或删除。'));
    var actions = el('div', 'ox-actions');
    actions.appendChild(btn('ox-btn ox-btn-primary', '新建档案', function () { renderProfileForm(panel, null); }));
    n.appendChild(actions);
    var list = el('div', 'ox-plist');
    n.appendChild(list);
    if (!state.profiles.length) {
      list.appendChild(el('p', 'ox-empty', '暂无档案。点击「新建档案」创建。'));
    } else {
      state.profiles.forEach(function (p) {
        var item = el('div', 'ox-pitem');
        var info = el('div', 'ox-pitem-info');
        info.appendChild(el('div', 'ox-pitem-label', p.label));
    var meta = el('div', 'ox-pitem-meta', (p.gender === 'male' ? '男' : '女') + ' · ' + (p.calendar === 'solar' ? '公历' : '农历') + ' · ' + p.birth + ' ' + p.time);
        if (p.true_solar_time) meta.textContent += ' · 真太阳时';
        if (p.zi_mode === 'wanzi') meta.textContent += ' · 晚子时';
        else meta.textContent += ' · 子初换日';
        info.appendChild(meta);
        item.appendChild(info);
        var acts = el('div', 'ox-pitem-actions');
        acts.appendChild(btn('ox-btn ox-btn-ghost ox-btn-sm', '编辑', function () { renderProfileForm(panel, p); }));
        acts.appendChild(btn('ox-btn ox-btn-danger ox-btn-sm', '删除', function () { onDeleteProfile(p); }));
        item.appendChild(acts);
        list.appendChild(item);
      });
    }
    panel.appendChild(n);
  }

  function renderProfileForm(panel, existing) {
    clear(panel);
    var n = el('div', 'ox-module ox-profile-form');
    n.appendChild(el('div', 'ox-section-title', existing ? '编辑档案' : '新建档案'));

    var label = fieldInput('text', '名称（1–40 字）', existing ? existing.label : '');
    var gender = fieldSelect('性别', [['male', '男'], ['female', '女']], existing ? existing.gender : 'male');
    var calendar = fieldSelect('历法', [['solar', '公历'], ['lunar', '农历']], existing ? existing.calendar : 'solar');
    var birth = fieldInput('date', '出生日期', existing ? existing.birth : '');
    var time = fieldInput('time', '出生时间 HH:MM', existing ? existing.time : '');
    var isLeap = fieldCheck('农历闰月（仅农历时勾选）', existing ? !!existing.is_leap_month : false);
    var trueSolar = fieldCheck('真太阳时', existing ? !!existing.true_solar_time : false);
    var citySel = fieldSelect('出生城市（真太阳时用）', Object.keys(CITY_LONGITUDE).map(function (c) { return [c, c]; }), existing && existing.birth_place && CITY_LONGITUDE[existing.birth_place] ? existing.birth_place : '上海');
    var lng = fieldInput('number', '经度（-180–180，可选，优先于城市）', existing && existing.longitude != null ? String(existing.longitude) : '');
    var ziMode = fieldSelect('子时口径', [['zichu', '子初换日 23:00（默认）'], ['wanzi', '晚子时 24:00']], existing ? existing.zi_mode : 'zichu');

    n.appendChild(label.wrap);
    n.appendChild(gender.wrap);
    n.appendChild(calendar.wrap);
    n.appendChild(birth.wrap);
    n.appendChild(time.wrap);
    n.appendChild(isLeap.wrap);
    n.appendChild(trueSolar.wrap);
    n.appendChild(citySel.wrap);
    n.appendChild(lng.wrap);
    n.appendChild(ziMode.wrap);

    var err = el('p', 'ox-form-error');
    err.setAttribute('role', 'alert');
    err.setAttribute('aria-live', 'assertive');
    err.hidden = true;
    n.appendChild(err);

    var actions = el('div', 'ox-actions');
    actions.appendChild(btn('ox-btn ox-btn-primary', '保存档案', function () {
      var fields = {
        label: label.input.value.trim(),
        gender: gender.input.value,
        calendar: calendar.input.value,
        birth: birth.input.value,
        time: time.input.value,
        is_leap_month: isLeap.input.checked,
        true_solar_time: trueSolar.input.checked,
        birth_place: citySel.input.value,
        zi_mode: ziMode.input.value,
      };
      var lngRaw = lng.input.value.trim();
      if (lngRaw) fields.longitude = Number(lngRaw);
      else if (fields.true_solar_time) fields.longitude = CITY_LONGITUDE[fields.birth_place] || null;
      if (existing) fields.id = existing.id;
      if (!fields.label) { showFormError(err, '名称必填（1–40 字）'); return; }
      if (!fields.birth) { showFormError(err, '出生日期必填'); return; }
      if (!fields.time) { showFormError(err, '出生时间必填（HH:MM）'); return; }
      if (fields.true_solar_time && (fields.longitude == null || isNaN(fields.longitude))) {
        showFormError(err, '开启真太阳时需要经度或城市'); return;
      }
      writeGuard().then(function () {
        return apiWrite('POST', '/profiles', { profile: fields });
      }).then(function (body) {
        var p = body && body.profile;
        if (!p) throw new Error('保存响应异常');
        return loadProfiles().then(function () { renderProfiles(); });
      }).catch(function (e) { showFormError(err, e.message); });
    }));
    actions.appendChild(btn('ox-btn ox-btn-ghost', '取消', function () { renderProfiles(); }));
    n.appendChild(actions);
    panel.appendChild(n);
  }

  function showFormError(node, msg) { node.textContent = msg; node.hidden = false; }

  function fieldInput(type, labelText, value) {
    var wrap = el('div', 'ox-field');
    var fieldId = 'ox-field-' + (++state.fieldSeq);
    var lab = el('label', 'ox-label', labelText);
    lab.htmlFor = fieldId;
    wrap.appendChild(lab);
    var input = document.createElement('input');
    input.type = type;
    input.id = fieldId;
    input.className = 'ox-input';
    if (value) input.value = value;
    if (type === 'date') input.max = '2100-12-31';
    if (type === 'number') input.step = '0.0001';
    wrap.appendChild(input);
    return { wrap: wrap, input: input };
  }

  function fieldSelect(labelText, options, value) {
    var wrap = el('div', 'ox-field');
    var fieldId = 'ox-field-' + (++state.fieldSeq);
    var lab = el('label', 'ox-label', labelText);
    lab.htmlFor = fieldId;
    wrap.appendChild(lab);
    var sel = document.createElement('select');
    sel.className = 'ox-select';
    sel.id = fieldId;
    options.forEach(function (o) { sel.appendChild(opt(o[0], o[1])); });
    if (value) sel.value = value;
    wrap.appendChild(sel);
    return { wrap: wrap, input: sel };
  }

  function fieldCheck(labelText, checked) {
    var wrap = el('div', 'ox-field');
    var lab = el('label', 'ox-check');
    var cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = !!checked;
    lab.appendChild(cb);
    lab.appendChild(el('span', 'ox-check-box'));
    lab.appendChild(el('span', 'ox-check-label', labelText));
    wrap.appendChild(lab);
    return { wrap: wrap, input: cb };
  }

  function onDeleteProfile(p) {
    if (!window.confirm('确定删除档案「' + p.label + '」吗？该档案关联的排盘记录也会一并删除，此操作不可撤销。')) return;
    writeGuard().then(function () {
      return apiWrite('DELETE', '/profiles/' + p.id, {});
    }).then(function () {
      return loadProfiles().then(function () {
        loadAllReadings().then(function () {
          renderProfiles();
        });
      });
    }).catch(function (e) { flashError('删除失败：' + e.message); });
  }

  // ---------------------------------------------------------------------------
  // 历史视图
  // ---------------------------------------------------------------------------

  function renderHistoryLoading() {
    var panel = state.drawer.querySelector('[data-ox-view="history"]');
    if (!panel) return;
    clear(panel);
    var loading = el('p', 'ox-loading', '加载历史记录…');
    loading.setAttribute('role', 'status');
    loading.setAttribute('aria-live', 'polite');
    panel.appendChild(loading);
  }

  function renderHistory() {
    var panel = state.drawer.querySelector('[data-ox-view="history"]');
    if (!panel) return;
    clear(panel);
    var n = el('div', 'ox-module');
    n.appendChild(el('p', 'ox-module-intro', '历史记录只读回看，不重算、不自动调用 AI。'));
    var list = el('div', 'ox-hlist');
    var all = [];
    MODULES.forEach(function (m) { all = all.concat(state.readings[m] || []); });
    all.sort(function (a, b) { return String(b.created_at).localeCompare(String(a.created_at)); });
    if (!all.length) {
      list.appendChild(el('p', 'ox-empty', '暂无历史记录。'));
    } else {
      all.forEach(function (r) {
        var item = el('div', 'ox-hitem');
        var info = el('div', 'ox-hitem-info');
        var title = el('div', 'ox-hitem-title', r.title || moduleLabel(r.module));
        if (r.ai_status && r.ai_status !== 'off') title.textContent += ' · AI';
        info.appendChild(title);
        info.appendChild(el('div', 'ox-hitem-meta', moduleLabel(r.module) + ' · ' + fmtDateTime(r.created_at) + (r.summary ? ' · ' + r.summary : '')));
        if (r.job_label) info.appendChild(el('div', 'ox-hitem-ask', '岗位：' + r.job_label));
        if (r.question) {
          // 历史回看直接显示完整所问（最多 200 字会自然换行），不只显示一个能悬停的缩写。
          var qline = el('div', 'ox-hitem-ask', '所问：' + String(r.question));
          info.appendChild(qline);
        }
        if (r.followup_count) info.appendChild(el('div', 'ox-hitem-ask', '追问：' + r.followup_count + ' 条'));
        item.appendChild(info);
        var acts = el('div', 'ox-pitem-actions');
        acts.appendChild(btn('ox-btn ox-btn-ghost ox-btn-sm', '回看', function () { onViewReading(r.id); }));
        acts.appendChild(btn('ox-btn ox-btn-danger ox-btn-sm', '删除', function () { onDeleteReading(r.id); }));
        item.appendChild(acts);
        list.appendChild(item);
      });
    }
    n.appendChild(list);
    panel.appendChild(n);
  }

  function onViewReading(id) {
    var seq = state.seq;
    apiGet('/readings/' + id).then(function (body) {
      var r = body && body.reading;
      if (!r) throw new Error('记录不存在');
      if (seq !== state.seq) return;
      state.currentReading = r;
      // 跳到对应模块 tab 展示
      state.currentModule = r.module;
      state.view = 'module';
      syncDrawer();
      var panel = state.drawer.querySelector('[data-ox-panel="' + r.module + '"]');
      if (panel) {
        renderReadingResult(panel, r);
        revealResult(panel);
      }
      // 回看不重算、不调 AI
    }).catch(function (e) { flashError('回看失败：' + e.message); });
  }

  function revealResult(panel) {
    // 桌面把弹层内容滚回结果顶部；窄屏的抽屉在文档流里，把它滚回视野并避开顶部导航。
    var body = state.drawer && state.drawer.querySelector('.ox-body');
    if (body) body.scrollTop = 0;
    var head = panel && panel.querySelector('.ox-result-head');
    if (head) {
      head.tabIndex = -1;
      try { head.focus({ preventScroll: true }); } catch (err) { head.focus(); }
    }
    if (typeof window !== 'undefined' && window.innerWidth <= 700 && state.drawer) {
      window.requestAnimationFrame(function () {
        if (state.drawer && !state.drawer.hidden) state.drawer.scrollIntoView({ block: 'start' });
      });
    }
  }

  function onDeleteReading(id) {
    if (!window.confirm('确定删除这条排盘记录吗？关联分享也会一并删除，此操作不可撤销。')) return;
    writeGuard().then(function () {
      return apiWrite('DELETE', '/readings/' + id, {});
    }).then(function () {
      return loadAllReadings().then(function () {
        if (state.currentReading && state.currentReading.id === id) {
          state.currentReading = null;
        }
        renderHistory();
      });
    }).catch(function (e) { flashError('删除失败：' + e.message); });
  }

  // ---------------------------------------------------------------------------
  // 导出
  // ---------------------------------------------------------------------------

  window.Oracle = { mount: mount };
})();
