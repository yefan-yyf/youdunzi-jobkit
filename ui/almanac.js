/* ==========================================================================
   今日求职签 · 前端挂载（ui/almanac.js）
   - 仅消费 GET /api/almanac/today 与手动触发的 POST /api/almanac/interpret。
   - 不自行计算历法/宜忌，不用随机数；所有服务端文本只以 textContent 插入。
   - 页面载入只请求 GET；展开 details、切页、缩放都不请求 AI。
   - AI 请求只由「可选 AI 白话」按钮点击触发；失败/未配置只提示，不覆盖本地签。
   - 挂载点：[data-almanac-slot="side"]（桌面侧栏）、[data-almanac-slot="inline"]（≤960 正文顶部）。
   ========================================================================== */
(function () {
  'use strict';

  var slots = Array.prototype.slice.call(document.querySelectorAll('[data-almanac-slot]'));
  if (!slots.length) return;

  var API_TODAY = '/api/almanac/today';
  var API_INTERPRET = '/api/almanac/interpret';
  var FIXED_DISCLAIMER = '传统历法仅作文化参考；求职签是自建行动提醒，不预测录用，也不替你作决定。';
  var AI_SCOPE = '默认不请求；点击后仅送白名单：今日历法、签题与宜忌短句，不含个人信息。';
  var CIRCLED = '①②③④⑤⑥⑦⑧⑨⑩';
  var GET_TIMEOUT_MS = 15000;
  var AI_TIMEOUT_MS = 45000;

  function freshAI() {
    return { status: 'idle', mode: '', text: null, notice: '', expanded: false, stale: false, live: '' };
  }

  var state = {
    phase: 'loading',   // loading | ready | error
    data: null,
    error: '',          // local-engine | load | offline | timeout
    focusAfterLoad: false,
    ai: freshAI()
  };

  var instances = [];   // { slot, prefix, inline, host, peek, summary, refs, card }
  var loadSeq = 0;
  var aiSeq = 0;

  /* ------------------------------ 基础工具 ------------------------------ */

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function addDot(parent) {
    var dot = el('span', 'alm-meta-dot', '·');
    dot.setAttribute('aria-hidden', 'true');
    parent.appendChild(dot);
  }

  function parseYmd(ymd) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(ymd || ''));
    if (!m) return null;
    return { y: Number(m[1]), m: Number(m[2]), d: Number(m[3]) };
  }

  /* 仅做日期显示格式化，不参与任何历法计算。 */
  function displayDate(ymd) {
    var p = parseYmd(ymd);
    return p ? (p.m + '月' + p.d + '日') : String(ymd || '');
  }

  function isNonEmptyString(value) {
    return typeof value === 'string' && value.trim() !== '';
  }

  function cleanList(value) {
    if (!Array.isArray(value) || value.length === 0) return null;
    var out = [];
    for (var i = 0; i < value.length; i++) {
      if (!isNonEmptyString(value[i])) return null;
      out.push(value[i].trim());
    }
    return out;
  }

  /* 时柱数据只做结构校验与展示；不参与任何主签/AI 输入拼装。
     旧版接口没有 hour 字段时返回 null，界面回退到旧的「仅到日」文案。 */
  function cleanHourPayload(raw, t) {
    if (!raw || typeof raw !== 'object') return null;
    if (!isNonEmptyString(raw.asOf) || !/^([01]\d|2[0-3]):[0-5]\d$/.test(raw.asOf.trim())) return null;
    if (!isNonEmptyString(t.hourGanzhi) || !isNonEmptyString(t.hourBranch) || !isNonEmptyString(t.hourLabel)) return null;
    if (!isNonEmptyString(t.hourRule)) return null;
    if (typeof t.hourIndex !== 'number' || !Number.isInteger(t.hourIndex) || t.hourIndex < 0 || t.hourIndex > 11) return null;
    if (!Array.isArray(t.hours) || t.hours.length !== 12) return null;
    var hours = [];
    var activeCount = 0;
    for (var i = 0; i < 12; i++) {
      var h = t.hours[i];
      if (!h || typeof h !== 'object') return null;
      if (h.index !== i || !isNonEmptyString(h.branch) || !isNonEmptyString(h.label) || !isNonEmptyString(h.timeGanzhi) || !isNonEmptyString(h.dayGanzhi) || !isNonEmptyString(h.start) || !isNonEmptyString(h.end) || typeof h.active !== 'boolean') return null;
      if (h.active) activeCount += 1;
      hours.push({
        index: i,
        branch: h.branch.trim(),
        label: h.label.trim(),
        timeGanzhi: h.timeGanzhi.trim(),
        dayGanzhi: h.dayGanzhi.trim(),
        start: h.start.trim(),
        end: h.end.trim(),
        active: h.active
      });
    }
    if (activeCount !== 1 || !hours[t.hourIndex].active) return null;
    if (hours[t.hourIndex].timeGanzhi !== t.hourGanzhi.trim()) return null;
    if (hours[t.hourIndex].branch !== t.hourBranch.trim() || hours[t.hourIndex].label !== t.hourLabel.trim()) return null;
    var dg = t.dailyGanzhi;
    var daily = null;
    if (dg && typeof dg === 'object' && isNonEmptyString(dg.year) && isNonEmptyString(dg.month) && isNonEmptyString(dg.day)) {
      daily = { year: dg.year.trim(), month: dg.month.trim(), day: dg.day.trim() };
    }
    return {
      asOf: raw.asOf.trim(),
      hourGanzhi: t.hourGanzhi.trim(),
      hourBranch: t.hourBranch.trim(),
      hourLabel: t.hourLabel.trim(),
      hourIndex: t.hourIndex,
      hourRule: t.hourRule.trim(),
      dailyGanzhi: daily,
      hours: hours
    };
  }

  /* 校验并规整 /api/almanac/today。字段不合契约时返回 null（不显示假签）。 */
  function normalizeToday(raw) {
    if (!raw || raw.ok !== true) return null;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(String(raw.date || ''))) return null;
    var t = raw.traditional;
    var a = raw.jobAdvice;
    if (!t || typeof t !== 'object' || !a || typeof a !== 'object') return null;
    if (!isNonEmptyString(t.lunarDate)) return null;
    var g = t.ganzhi;
    if (!g || typeof g !== 'object' || !isNonEmptyString(g.day)) return null;
    if (!isNonEmptyString(a.keyword)) return null;
    var jobDo = cleanList(a.jobDo);
    var jobDont = cleanList(a.jobDont);
    var actionTip = cleanList(a.actionTip);
    if (!jobDo || !jobDont || !actionTip) return null;
    var hour = cleanHourPayload(raw, t);

    return {
      ok: true,
      schema: raw.schema || '',
      date: raw.date,
      timezone: isNonEmptyString(raw.timezone) ? raw.timezone : 'Asia/Shanghai',
      traditional: {
        lunarDate: t.lunarDate.trim(),
        ganzhi: {
          year: isNonEmptyString(g.year) ? g.year.trim() : '',
          month: isNonEmptyString(g.month) ? g.month.trim() : '',
          day: g.day.trim()
        },
        solarTerm: isNonEmptyString(t.solarTerm) ? t.solarTerm.trim() : null,
        jianchu: isNonEmptyString(t.jianchu) ? t.jianchu.trim() : '',
        chongSha: isNonEmptyString(t.chongSha) ? t.chongSha.trim() : '',
        monthBoundary: isNonEmptyString(t.monthBoundary) ? t.monthBoundary.trim() : '',
        source: isNonEmptyString(t.source) ? t.source.trim() : '',
        engine: isNonEmptyString(t.engine) ? t.engine.trim() : '',
        hour: hour
      },
      asOf: hour ? hour.asOf : '',
      jobAdvice: {
        version: isNonEmptyString(a.version) ? a.version.trim() : '',
        keyword: a.keyword.trim(),
        jobDo: jobDo,
        jobDont: jobDont,
        actionTip: actionTip,
        note: isNonEmptyString(a.note) ? a.note.trim() : ''
      },
      disclaimer: isNonEmptyString(raw.disclaimer) ? raw.disclaimer.trim() : ''
    };
  }

  function fetchJson(url, options, timeoutMs) {
    var opts = options || {};
    var controller = null;
    var timer = null;
    try {
      if (typeof AbortController !== 'undefined') {
        controller = new AbortController();
        opts.signal = controller.signal;
      }
    } catch (e) { controller = null; }
    return new Promise(function (resolve, reject) {
      if (controller) {
        timer = window.setTimeout(function () {
          try { controller.abort(); } catch (e) {}
        }, timeoutMs);
      }
      fetch(url, opts).then(function (res) {
        return res.json().then(function (data) {
          return { res: res, data: data };
        }, function () {
          return { res: res, data: null };
        });
      }).then(function (out) {
        if (timer) window.clearTimeout(timer);
        resolve(out);
      }, function (err) {
        if (timer) window.clearTimeout(timer);
        reject(err);
      });
    });
  }

  /* ------------------------------ 挂载点初始化 ------------------------------ */

  instances = slots.map(function (slot) {
    var name = slot.getAttribute('data-almanac-slot') === 'inline' ? 'inline' : 'side';
    var inst = {
      slot: slot,
      name: name,
      prefix: name === 'inline' ? 'in' : 'side',
      inline: null,
      host: slot,
      peek: null,
      summary: null,
      refs: null,
      card: null
    };

    if (name === 'inline') {
      var details = el('details', 'alm-inline');
      details.setAttribute('data-alm-inline', '');
      var summary = el('summary', 'alm-inline-summary');
      summary.appendChild(el('span', 'alm-inline-kicker', '今日求职签'));
      summary.appendChild(el('span', 'alm-inline-demo', '合成演示'));
      var peek = el('span', 'alm-inline-peek', '读取中…');
      peek.setAttribute('data-alm-peek', '');
      summary.appendChild(peek);
      var chevWrap = el('span', 'alm-inline-chev');
      chevWrap.setAttribute('aria-hidden', 'true');
      chevWrap.appendChild(el('span', 'alm-chev'));
      summary.appendChild(chevWrap);
      var body = el('div', 'alm-inline-body');
      body.id = 'in-inline-body';
      summary.setAttribute('aria-expanded', 'false');
      summary.setAttribute('aria-controls', 'in-inline-body');
      details.addEventListener('toggle', function () {
        summary.setAttribute('aria-expanded', details.open ? 'true' : 'false');
      });
      details.appendChild(summary);
      details.appendChild(body);

      slot.replaceChildren(details);
      inst.inline = details;
      inst.summary = summary;
      inst.peek = peek;
      inst.host = body;
    }
    return inst;
  });

  /* ------------------------------ 卡片片段 ------------------------------ */

  function buildHead(dateStr) {
    var head = el('header', 'alm-head');
    head.appendChild(el('span', 'alm-eyebrow', '今日求职签'));
    head.appendChild(el('span', 'alm-demo', '合成演示'));
    if (dateStr) {
      var time = el('time', 'alm-date', displayDate(dateStr));
      time.setAttribute('datetime', dateStr);
      time.title = dateStr;
      head.appendChild(time);
    }
    return head;
  }

  function buildMeta(d) {
    var t = d.traditional;
    var meta = el('p', 'alm-meta');
    var dateSpan = el('span', 'alm-meta-date', displayDate(d.date));
    meta.appendChild(dateSpan);
    addDot(meta);

    var lunar = el('span');
    lunar.appendChild(el('span', 'alm-k', '农历'));
    lunar.appendChild(document.createTextNode(t.lunarDate));
    meta.appendChild(lunar);
    addDot(meta);

    var day = el('span');
    day.appendChild(el('span', 'alm-k', '日柱'));
    day.appendChild(document.createTextNode(t.ganzhi.day));
    meta.appendChild(day);
    return meta;
  }

  function buildFlow(items, prefix, kind) {
    var ul = el('ul', 'alm-flow');
    ul.setAttribute('role', 'list');
    if (!items) return ul;
    items.forEach(function (text, index) {
      var li = el('li');
      var no = el('span', 'alm-no', CIRCLED.charAt(index) || (index + 1) + '.');
      no.setAttribute('aria-hidden', 'true');
      li.appendChild(no);
      li.appendChild(document.createTextNode(text));
      ul.appendChild(li);
    });
    return ul;
  }

  function buildAdvice(a) {
    var section = el('section', 'alm-advice');
    var cap = el('h3', 'alm-advice-cap');
    cap.id = 'alm-advice-cap';
    cap.appendChild(el('b', null, '求职宜/忌'));
    cap.appendChild(document.createTextNode(' · 自建标签，非传统宜忌'));
    section.appendChild(cap);

    var doGroup = el('div', 'alm-group alm-group--do');
    var doMark = el('span', 'alm-mark alm-mark--do', '宜');
    doMark.setAttribute('aria-hidden', 'true');
    doGroup.appendChild(doMark);
    doGroup.appendChild(buildFlow(a.jobDo));
    section.appendChild(doGroup);

    var dontGroup = el('div', 'alm-group alm-group--dont');
    var dontMark = el('span', 'alm-mark alm-mark--dont', '忌');
    dontMark.setAttribute('aria-hidden', 'true');
    dontGroup.appendChild(dontMark);
    dontGroup.appendChild(buildFlow(a.jobDont));
    section.appendChild(dontGroup);

    var tipGroup = el('div', 'alm-group alm-group--tip');
    var tipMark = el('span', 'alm-mark alm-mark--tip');
    tipMark.setAttribute('aria-hidden', 'true');
    tipMark.appendChild(el('span', null, '行动'));
    tipMark.appendChild(el('span', null, '提示'));
    tipGroup.appendChild(tipMark);
    tipGroup.appendChild(buildFlow(a.actionTip));
    section.appendChild(tipGroup);

    return section;
  }

  function addFact(dl, label, value, wide) {
    if (!isNonEmptyString(value)) return;
    var row = el('div', wide ? 'alm-fact-wide' : null);
    row.appendChild(el('dt', null, label));
    row.appendChild(el('dd', null, value));
    dl.appendChild(row);
  }

  /* 桌面侧栏：展开传统历法时，只滚侧栏本身让展开内容与随后的 AI 按钮可见，不滚正文。
     窄屏（inline details）在正文流里自然撑开，不需要也不应滚动页面。 */
  function revealSideDetails(details, inst) {
    if (!inst || inst.name !== 'side') return;
    if (typeof details.closest !== 'function' || typeof window.requestAnimationFrame !== 'function') return;
    var sidebar = details.closest('.yside');
    if (!sidebar) return;
    window.requestAnimationFrame(function () {
      var sb = sidebar.getBoundingClientRect();
      var db = details.getBoundingClientRect();
      var card = details.parentElement;
      var ai = card && card.querySelector ? card.querySelector('.alm-ai') : null;
      var end = ai ? Math.max(db.bottom, ai.getBoundingClientRect().bottom) : db.bottom;
      var need = end - (sb.bottom - 12);
      if (need > 0) {
        var max = sidebar.scrollHeight - sidebar.clientHeight;
        sidebar.scrollTop = Math.min(max, sidebar.scrollTop + need);
      }
    });
  }

  function shortHourRange(label) {
    var idx = label.indexOf(' · ');
    return idx >= 0 ? label.slice(idx + 3) : '';
  }

  /* 十二时辰时柱：点选只切换本地区块显示的时柱/日柱，不写 state.data、不触发 fetch。 */
  function buildHours(hour) {
    var wrap = el('div', 'alm-hours');
    var title = el('p', 'alm-hours-title');
    title.appendChild(el('span', 'alm-hours-title-main', '十二时辰时柱'));
    title.appendChild(el('span', 'alm-hours-hint', '自子时 23:00 起 · 子初换日'));
    wrap.appendChild(title);

    var grid = el('div', 'alm-hour-grid');
    grid.setAttribute('role', 'group');
    grid.setAttribute('aria-label', '十二时辰时柱（点选查看，不改变主签）');
    var detail = el('p', 'alm-hour-detail');
    detail.setAttribute('data-alm-hour-detail', '');
    var buttons = [];

    function detailText(i) {
      var h = hour.hours[i];
      var day = h.dayGanzhi + '（按子初换日';
      if (hour.dailyGanzhi && hour.dailyGanzhi.day !== h.dayGanzhi) {
        day += '；日级主签日柱为 ' + hour.dailyGanzhi.day + '，主签不变';
      }
      day += '）';
      return '所选 ' + h.label + ' · 时柱 ' + h.timeGanzhi + ' · 日柱 ' + day;
    }

    function select(i) {
      for (var k = 0; k < buttons.length; k++) {
        var on = k === i;
        buttons[k].setAttribute('aria-pressed', on ? 'true' : 'false');
        if (on) buttons[k].classList.add('is-active'); else buttons[k].classList.remove('is-active');
      }
      detail.textContent = detailText(i);
    }

    for (var i = 0; i < hour.hours.length; i++) {
      (function (idx) {
        var h = hour.hours[idx];
        var btn = el('button', 'alm-hour' + (h.active ? ' is-active' : ''));
        btn.type = 'button';
        btn.setAttribute('data-alm-hour', String(idx));
        btn.setAttribute('aria-pressed', h.active ? 'true' : 'false');
        btn.setAttribute('aria-label', h.label + ' · 时柱 ' + h.timeGanzhi + (h.active ? '（当前时辰）' : ''));
        btn.appendChild(el('span', 'alm-hour-branch', h.branch + '时'));
        btn.appendChild(el('span', 'alm-hour-gz', h.timeGanzhi));
        btn.appendChild(el('span', 'alm-hour-range', shortHourRange(h.label)));
        btn.addEventListener('click', function () { select(idx); });
        grid.appendChild(btn);
        buttons.push(btn);
      })(i);
    }
    detail.textContent = detailText(hour.hourIndex);

    wrap.appendChild(grid);
    wrap.appendChild(detail);
    wrap.appendChild(el('p', 'alm-hours-start', '日起点（子初换日）：' + hour.hours[0].start + '（上海）'));
    wrap.appendChild(el('p', 'alm-hours-note', '主签按日固定，时柱按子初换日。点选时辰只查看对应时柱/日柱，不改变主签，也不请求 AI。'));
    return wrap;
  }

  function buildTraditional(d, inst) {
    var t = d.traditional;
    var hour = t.hour || null;
    var details = el('details', 'alm-trad');

    var summary = el('summary');
    summary.setAttribute('aria-expanded', 'false');
    var chev = el('span', 'alm-chev');
    chev.setAttribute('aria-hidden', 'true');
    summary.appendChild(chev);
    summary.appendChild(el('span', 'alm-trad-label', '传统历法 · 本地计算'));
    var more = el('span', 'alm-more');
    more.setAttribute('aria-hidden', 'true');
    more.appendChild(el('span', 'alm-more-closed', '展开'));
    more.appendChild(el('span', 'alm-more-open', '收起'));
    summary.appendChild(more);
    details.addEventListener('toggle', function () {
      summary.setAttribute('aria-expanded', details.open ? 'true' : 'false');
      if (details.open) revealSideDetails(details, inst);
    });
    details.appendChild(summary);

    var body = el('div', 'alm-trad-body');
    var dl = el('dl', 'alm-facts');

    addFact(dl, '公历', d.date + (d.timezone ? ' · ' + d.timezone : ''));
    addFact(dl, '农历', t.lunarDate);
    if (hour) addFact(dl, '当前上海时间', hour.asOf + (d.timezone ? ' · ' + d.timezone : ''));
    addFact(dl, '年柱', t.ganzhi.year);
    addFact(dl, '月柱', t.ganzhi.month);

    var dayValue = t.ganzhi.day;
    if (hour) {
      dayValue += '（按子初换日';
      if (hour.dailyGanzhi && hour.dailyGanzhi.day !== t.ganzhi.day) {
        dayValue += '；日级主签日柱为 ' + hour.dailyGanzhi.day + '，主签不变';
      }
      dayValue += '）';
    }
    addFact(dl, '日柱', dayValue);

    if (hour) {
      addFact(dl, '当前时柱', hour.hourLabel + ' · 时柱 ' + hour.hourGanzhi);
    } else {
      addFact(dl, '时柱', '无（仅到日）');
    }
    addFact(dl, '节气', t.solarTerm || '今日无节气');
    addFact(dl, '建除', t.jianchu);
    addFact(dl, '冲煞', t.chongSha);

    var boundary = t.monthBoundary || '节气交节日界（北京时间）';
    var rule = '年柱以立春为界；月柱按' + boundary + '换柱，非交节精确时刻；';
    if (hour) {
      rule += '日柱与时柱按子初换日（23:00）：23:00–23:59 属次日子时、日柱取次日；00:00–00:59 属当日子初。';
      addFact(dl, '口径', rule, true);
      addFact(dl, '时柱口径', hour.hourRule, true);
    } else {
      rule += '四柱仅排年月日，无时柱。';
      addFact(dl, '口径', rule, true);
    }

    var sourceBits = [];
    if (t.source) sourceBits.push(t.source);
    if (t.engine) sourceBits.push(t.engine);
    if (sourceBits.length) addFact(dl, '来源', sourceBits.join(' · '));

    if (d.jobAdvice.note) addFact(dl, '签注', d.jobAdvice.note, true);

    body.appendChild(dl);
    if (hour) body.appendChild(buildHours(hour));
    if (d.disclaimer) body.appendChild(el('p', 'alm-trad-note', d.disclaimer));
    details.appendChild(body);
    return details;
  }

  function buildAI(inst) {
    var p = inst.prefix;
    var wrap = el('div', 'alm-ai');

    var btn = el('button', 'alm-ai-btn');
    btn.type = 'button';
    btn.setAttribute('aria-expanded', 'false');
    btn.setAttribute('aria-controls', p + '-ai-panel');
    btn.setAttribute('aria-describedby', p + '-ai-scope');
    var spark = el('span', 'alm-ai-spark', '✦');
    spark.setAttribute('aria-hidden', 'true');
    var label = el('span', null, '可选 AI 白话');
    label.setAttribute('data-ai-label', '');
    btn.appendChild(spark);
    btn.appendChild(label);

    var scope = el('p', 'alm-ai-scope', AI_SCOPE);
    scope.id = p + '-ai-scope';

    // 可见提示本身不再设 live region：由下方的 .alm-sr-only 统一播报一次，
    // 避免读屏把同一条错误/降级提示念两遍。
    var notice = el('p', 'alm-ai-notice');
    notice.hidden = true;
    var noticeText = el('span', null, '');
    noticeText.setAttribute('data-ai-notice-text', '');
    var refresh = el('button', 'alm-linkbtn', '重新读取今日签');
    refresh.type = 'button';
    refresh.hidden = true;
    refresh.setAttribute('data-ai-refresh', '');
    notice.appendChild(noticeText);
    notice.appendChild(refresh);

    var panel = el('div', 'alm-ai-panel');
    panel.id = p + '-ai-panel';
    panel.hidden = true;
    panel.setAttribute('role', 'region');
    panel.setAttribute('aria-label', '可选白话解读（辅助理解，不替代本地签）');
    var panelHead = el('p', 'alm-ai-panel-head', '');
    var summary = el('p', 'alm-ai-summary', '');
    var lines = {};
    var values = {};
    function addLine(key, kind, mark, extraClass) {
      var line = el('p', 'alm-ai-line' + (kind ? ' alm-ai-line--' + kind : '') + (extraClass ? ' ' + extraClass : ''));
      line.appendChild(el('span', 'alm-ai-k', mark)).setAttribute('aria-hidden', 'true');
      var value = el('span', 'alm-ai-v', '');
      line.appendChild(value);
      line.hidden = true;
      panel.appendChild(line);
      lines[key] = line;
      values[key] = value;
    }
    panel.appendChild(panelHead);
    panel.appendChild(summary);
    addLine('do', '', '宜');
    addLine('dont', 'dont', '忌');
    addLine('tip', 'tip', '提示', 'alm-ai-line--tip');
    // 提示的 mark 文字在窄屏用「提示」；给读屏一个完整说法。
    lines.tip.setAttribute('aria-label', '行动提示');

    var live = el('p', 'alm-sr-only', '');
    live.setAttribute('role', 'status');
    live.setAttribute('aria-live', 'polite');

    wrap.appendChild(btn);
    wrap.appendChild(scope);
    wrap.appendChild(notice);
    wrap.appendChild(panel);
    wrap.appendChild(live);

    btn.addEventListener('click', function () { onAiClick(inst); });
    refresh.addEventListener('click', function () { refreshToday(); });

    return {
      root: wrap,
      btn: btn,
      label: label,
      notice: notice,
      noticeText: noticeText,
      refresh: refresh,
      panel: panel,
      panelHead: panelHead,
      summary: summary,
      lines: lines,
      values: values,
      live: live
    };
  }

  function buildCard(inst) {
    var d = state.data;
    var p = inst.prefix;
    var card = el('article', 'alm-card');
    card.tabIndex = -1;
    card.setAttribute('data-alm-card', '');

    card.appendChild(buildHead(d.date));

    var kw = el('h2', 'alm-keyword', d.jobAdvice.keyword);
    kw.id = p + '-kw';
    card.appendChild(kw);
    card.setAttribute('aria-labelledby', p + '-kw');

    card.appendChild(buildMeta(d));

    var rule = el('hr', 'alm-rule');
    rule.setAttribute('aria-hidden', 'true');
    card.appendChild(rule);

    var advice = buildAdvice(d.jobAdvice);
    var cap = advice.querySelector('.alm-advice-cap');
    if (cap) cap.id = p + '-adv-cap';
    card.appendChild(advice);

    card.appendChild(buildTraditional(d, inst));
    card.appendChild(el('p', 'alm-disclaimer', FIXED_DISCLAIMER));

    var ai = buildAI(inst);
    card.appendChild(ai.root);

    // 传统历法 summary 需要唯一的 aria-controls（可选，原生 details 自带状态）。
    return { root: card, refs: ai };
  }

  function buildLoading(inst) {
    var card = el('article', 'alm-card alm-card--pending');
    card.setAttribute('aria-busy', 'true');
    card.appendChild(buildHead(null));
    card.appendChild(el('p', 'alm-pending', '正在读取今日求职签…'));
    card.appendChild(el('span', 'alm-skeleton'));
    card.appendChild(el('span', 'alm-skeleton alm-skeleton--short'));
    return card;
  }

  function buildError(inst) {
    var card = el('article', 'alm-card alm-card--error');
    card.appendChild(buildHead(null));
    card.appendChild(el('p', 'alm-error-title', '今日签暂未生成'));
    var msg = '读取今日求职签失败，请稍后重试；不影响本页其它功能。';
    if (state.error === 'local-engine') {
      msg = '本地历法引擎暂不可用，传统历法与今日签暂时无法计算；不影响本页其它功能。';
    } else if (state.error === 'timeout') {
      msg = '读取今日求职签超时，请稍后重试；不影响本页其它功能。';
    } else if (state.error === 'offline') {
      msg = '暂时连不上本地服务，请确认工作台正在运行后重试；不影响本页其它功能。';
    }
    card.appendChild(el('p', 'alm-error-text', msg));
    var retry = el('button', 'alm-retry', '重新读取');
    retry.type = 'button';
    retry.addEventListener('click', function () { loadToday(); });
    card.appendChild(retry);
    return card;
  }

  /* ------------------------------ 状态与 AI ------------------------------ */

  function updatePeek(inst) {
    if (!inst.peek) return;
    if (state.phase === 'loading') inst.peek.textContent = '读取中…';
    else if (state.phase === 'error') inst.peek.textContent = '暂不可用';
    else if (state.data) inst.peek.textContent = state.data.jobAdvice.keyword;
  }

  function applyAI(inst) {
    var r = inst.refs;
    if (!r) return;
    var ai = state.ai;
    var ready = ai.status === 'ready' && !!ai.text;
    var expanded = ready && !!ai.expanded;

    r.btn.disabled = ai.status === 'loading';
    r.btn.setAttribute('aria-expanded', expanded ? 'true' : 'false');

    var label = '可选 AI 白话';
    if (ai.status === 'loading') label = '正在生成…';
    else if (ready) {
      if (ai.mode === 'ai') label = expanded ? '收起 AI 白话' : '展开 AI 白话';
      else label = expanded ? '收起本地白话' : '展开本地白话';
    }
    r.label.textContent = label;

    r.notice.hidden = !ai.notice;
    r.noticeText.textContent = ai.notice || '';
    r.refresh.hidden = !(ai.status === 'error' && ai.stale);

    r.panel.hidden = !expanded;
    if (expanded) {
      r.panelHead.textContent = ai.mode === 'ai'
        ? 'AI 白话 · 辅助理解，不替代本地签'
        : '本地白话 · 未调用 AI（AI 暂不可用）';
      r.summary.textContent = isNonEmptyString(ai.text.summary) ? ai.text.summary : '';
      r.summary.hidden = !isNonEmptyString(ai.text.summary);
      fillLine(r, 'do', ai.text.doText);
      fillLine(r, 'dont', ai.text.dontText);
      fillLine(r, 'tip', ai.text.tipText);
    }
    r.live.textContent = ai.live || '';
    revealAI(inst);
  }

  /* 白话面板/失败提示出现后，把它带进视野：桌面只滚侧栏，窄屏滚正文并避开固定底栏。
     仅由用户点击 AI 触发的状态变化调用；不影响首次载入（此时无面板/提示）。 */
  function revealAI(inst) {
    if (!inst || !inst.card || inst.card.offsetParent === null) return;
    if (typeof window.requestAnimationFrame !== 'function') return;
    window.requestAnimationFrame(function () {
      var r = inst.refs;
      if (!r) return;
      var target = null;
      if (r.panel && !r.panel.hidden) target = r.panel;
      else if (r.notice && !r.notice.hidden) target = r.notice;
      if (!target) return;
      var tb = target.getBoundingClientRect();
      if (inst.name === 'side' && typeof inst.card.closest === 'function') {
        var sidebar = inst.card.closest('.yside');
        if (sidebar) {
          var sb = sidebar.getBoundingClientRect();
          if (sb.height > 0) {
            var need = tb.bottom - (sb.bottom - 12);
            if (need > 0) {
              var max = sidebar.scrollHeight - sidebar.clientHeight;
              sidebar.scrollTop = Math.min(max, sidebar.scrollTop + need);
            }
          }
          return;
        }
      }
      // 窄屏：正文滚动，底部为固定导航留出空间（量出来，不写死）。
      var bottomLimit = window.innerHeight - 12;
      var nav = document.querySelector ? document.querySelector('.ybotnav') : null;
      if (nav) {
        var nr = nav.getBoundingClientRect();
        var cs = window.getComputedStyle ? window.getComputedStyle(nav) : null;
        if (nr.height > 0 && (!cs || (cs.display !== 'none' && cs.visibility !== 'hidden'))) {
          bottomLimit = Math.min(bottomLimit, nr.top - 12);
        }
      }
      var delta = tb.bottom - bottomLimit;
      if (delta > 0) window.scrollBy(0, delta);
    });
  }

  function fillLine(r, key, value) {
    var line = r.lines[key];
    var target = r.values[key];
    if (!line || !target) return;
    var text = isNonEmptyString(value) ? value.trim() : '';
    target.textContent = text;
    line.hidden = !text;
  }

  function applyAIAll() {
    instances.forEach(function (inst) { applyAI(inst); });
  }

  function onAiClick(inst) {
    var ai = state.ai;
    if (ai.status === 'loading') return;
    if (ai.status === 'ready') {
      ai.expanded = !ai.expanded;
      ai.live = ai.expanded ? '白话已展开' : '白话已收起';
      applyAIAll();
      return;
    }
    if (ai.status === 'error' && ai.stale) {
      // 日期已经变了：重新读取今日签，而不是重复请求旧日期的白话。
      refreshToday();
      return;
    }
    requestInterpret();
  }

  function requestInterpret() {
    if (state.phase !== 'ready' || !state.data) return;
    var date = state.data.date;
    var seq = ++aiSeq;
    // 记录是哪一律的 AI 按钮发起了请求：请求期间按钮 disabled 会让焦点掉到 body，
    // 完成后只把焦点还给这个按钮，避免键盘用户被甩回页首（refresh 流程另有 focusFirstCard）。
    var focusInst = null;
    instances.forEach(function (inst) {
      if (inst.refs && document.activeElement === inst.refs.btn) focusInst = inst;
    });
    state.ai = freshAI();
    state.ai.status = 'loading';
    state.ai.live = '正在生成白话';
    applyAIAll();

    function settle() {
      applyAIAll();
      if (seq !== aiSeq || !focusInst || !focusInst.refs) return;
      var ae = document.activeElement;
      if (ae === focusInst.refs.btn) return;
      if (ae && ae !== document.body && ae !== document.documentElement) return;
      try { focusInst.refs.btn.focus({ preventScroll: true }); } catch (e) { /* 老内核：保持现状 */ }
    }

    fetchJson(API_INTERPRET, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
      credentials: 'same-origin',
      cache: 'no-store',
      body: JSON.stringify({ date: date })
    }, AI_TIMEOUT_MS).then(function (out) {
      if (seq !== aiSeq) return;
      var res = out.res;
      var data = out.data;

      if (res.status === 409 || (data && data.stale === true)) {
        state.ai = freshAI();
        state.ai.status = 'error';
        state.ai.stale = true;
        state.ai.notice = (data && isNonEmptyString(data.error)) ? data.error : '日期已变，请刷新今日求职签';
        state.ai.live = state.ai.notice;
        settle();
        return;
      }
      if (!res.ok || !data || data.ok !== true) {
        state.ai = freshAI();
        state.ai.status = 'error';
        var reason = (data && isNonEmptyString(data.error)) ? data.error : '服务暂时不可用';
        state.ai.notice = 'AI 白话暂不可用（' + reason + '），本地签保持不变。';
        state.ai.live = state.ai.notice;
        settle();
        return;
      }
      if (data.date && data.date !== date) {
        state.ai = freshAI();
        state.ai.status = 'error';
        state.ai.stale = true;
        state.ai.notice = '日期已变，请刷新今日求职签';
        state.ai.live = state.ai.notice;
        settle();
        return;
      }

      var text = (data.text && typeof data.text === 'object') ? data.text : null;
      var hasCopy = text && (isNonEmptyString(text.summary) || isNonEmptyString(text.doText) ||
        isNonEmptyString(text.dontText) || isNonEmptyString(text.tipText));
      if (!hasCopy) {
        state.ai = freshAI();
        state.ai.status = 'error';
        state.ai.notice = isNonEmptyString(data.notice) ? data.notice : 'AI 暂不可用，已保留本地提醒';
        state.ai.live = state.ai.notice;
        settle();
        return;
      }

      var usedAi = data.usedAi === true;
      state.ai = freshAI();
      state.ai.status = 'ready';
      state.ai.mode = usedAi ? 'ai' : 'local';
      state.ai.text = {
        summary: isNonEmptyString(text.summary) ? text.summary.trim() : '',
        doText: isNonEmptyString(text.doText) ? text.doText.trim() : '',
        dontText: isNonEmptyString(text.dontText) ? text.dontText.trim() : '',
        tipText: isNonEmptyString(text.tipText) ? text.tipText.trim() : ''
      };
      state.ai.expanded = true;
      state.ai.notice = usedAi ? '' : (isNonEmptyString(data.notice) ? data.notice : 'AI 暂不可用，已保留本地提醒');
      state.ai.live = usedAi ? 'AI 白话已生成并展开' : 'AI 暂不可用，已保留本地提醒并显示本地白话';
      settle();
    }, function (err) {
      if (seq !== aiSeq) return;
      state.ai = freshAI();
      state.ai.status = 'error';
      if (err && err.name === 'AbortError') {
        state.ai.notice = 'AI 白话生成超时，本地签保持不变。';
      } else {
        state.ai.notice = '连接失败，AI 白话暂不可用；本地签保持不变。';
      }
      state.ai.live = state.ai.notice;
      settle();
    });
  }

  /* ------------------------------ 读取今日签 ------------------------------ */

  function focusFirstCard() {
    var target = null;
    instances.forEach(function (inst) {
      if (target || !inst.card) return;
      if (inst.card.offsetParent !== null) target = inst.card;
    });
    if (target) {
      try { target.focus({ preventScroll: false }); } catch (e) { target.focus(); }
    }
  }

  function paint() {
    instances.forEach(function (inst) {
      var node;
      if (state.phase === 'loading') {
        inst.refs = null;
        inst.card = null;
        node = buildLoading(inst);
      } else if (state.phase === 'error') {
        inst.refs = null;
        inst.card = null;
        node = buildError(inst);
      } else {
        var built = buildCard(inst);
        inst.refs = built.refs;
        inst.card = built.root;
        node = built.root;
      }
      inst.host.replaceChildren(node);
      updatePeek(inst);
      if (state.phase === 'ready') applyAI(inst);
    });
  }

  function refreshToday() {
    if (state.phase === 'loading') return;
    aiSeq++;
    state.ai = freshAI();
    state.focusAfterLoad = true;
    loadToday();
  }

  function loadToday() {
    var seq = ++loadSeq;
    state.phase = 'loading';
    state.data = null;
    state.error = '';
    paint();

    fetchJson(API_TODAY, {
      method: 'GET',
      headers: { 'Accept': 'application/json' },
      credentials: 'same-origin',
      cache: 'no-store'
    }, GET_TIMEOUT_MS).then(function (out) {
      if (seq !== loadSeq) return;
      var data = out.data;
      if (!out.res.ok || !data) {
        state.phase = 'error';
        state.error = out.res.status === 503 ? 'local-engine' : 'load';
        paint();
        return;
      }
      var normalized = normalizeToday(data);
      if (!normalized) {
        state.phase = 'error';
        state.error = 'load';
        paint();
        return;
      }
      state.phase = 'ready';
      state.data = normalized;
      state.error = '';
      paint();
      if (state.focusAfterLoad) {
        state.focusAfterLoad = false;
        focusFirstCard();
      }
    }, function (err) {
      if (seq !== loadSeq) return;
      state.phase = 'error';
      state.error = (err && err.name === 'AbortError') ? 'timeout' : 'offline';
      paint();
    });
  }

  loadToday();
})();
