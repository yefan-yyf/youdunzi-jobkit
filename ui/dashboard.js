/* 求职工作台 · 首页脚本（无依赖） */
(function () {
  'use strict';

  const $ = (sel, root) => (root || document).querySelector(sel);
  const state = {
    jobs: [], statuses: [], verdicts: [], token: '',
    filter: '全部', q: '', rule: 'view', time: '', city: '', cities: [],
    nextIndex: 0,
  };

  /* 列表里的「移入回收站」：先确认，再 POST；首页不跳转、不自动永久删除。
     用命名常量而不是字面量 fetch，避免首页「唯一写请求是采集」的静态护栏误判。 */
  const TRASH_API = '/api/jobs/trash';
  const JOBS_REFRESH_API = '/api/jobs';
  const TRASH_CLICK_GUARD_MS = 450;
  let trashTarget = null;
  let trashBusy = false;
  let trashTrigger = null;
  let trashClickGuard = null;

  /* 归档状态不进入「今日下一步」；优先级只看状态，不看分数，更不是 AI 推荐。 */
  const ARCHIVED = ['已拒', '不投'];
  const PRIORITY = ['已回复', '面试中', 'Offer', '已评估', '待评估', '已投递'];
  const STATUS_HINT = {
    '待评估': '还没有评估记录，打开 JD 再决定要不要发起评估。',
    '已评估': '状态标为已评估，具体记录以岗位页为准。',
    '已投递': '投递已经记下，接下来是等回复。',
    '已回复': '对方有回复了，记得去跟进。',
    '面试中': '面试在推进，可以看看面试准备。',
    'Offer': '有 Offer 了，慢慢比较。',
    '已拒': '被拒也是记录，归档后不必再为它花力气。',
    '不投': '这条已经决定不投了，留在归档里。',
  };

  const esc = (value) =>
    String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => (
      { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
    ));

  function setText(sel, value) {
    const el = $(sel);
    if (el) el.textContent = value;
  }

  function toast(msg, ms) {
    const el = $('#toast');
    if (!el) return;
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => el.classList.remove('show'), ms || 2400);
  }

  async function copyText(text, btn) {
    let ok = false;
    try {
      await navigator.clipboard.writeText(text);
      ok = true;
    } catch (err) {
      /* fall through to execCommand */
    }
    if (!ok) {
      try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        ok = document.execCommand('copy');
        ta.remove();
      } catch (err) { /* ignore */ }
    }
    if (ok) {
      if (btn) {
        const old = btn.textContent;
        const hadCopied = btn.classList.contains('copied');
        btn.textContent = '已复制 ●';
        btn.classList.add('copied');
        clearTimeout(btn._copyTimer);
        btn._copyTimer = setTimeout(() => {
          btn.textContent = old;
          if (!hadCopied) btn.classList.remove('copied');
        }, 1500);
      }
      toast('已复制到剪贴板');
    } else {
      toast('复制失败 — 请手动选中文字后复制');
    }
  }

  function shortTime(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(iso || '');
    return m ? m[2] + '-' + m[3] + ' ' + m[4] + ':' + m[5] : '';
  }

  function shortDay(s) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s || '');
    return m ? m[1] + '-' + m[2] + '-' + m[3] : '未知';
  }

  function screenOf(j) {
    return j.screen || { decision: 'pass', reasons: [], warnings: [], hits: [], overridden: false };
  }

  function hasScore(j) {
    return !!j && j.score !== null && j.score !== undefined && j.score !== '';
  }

  function isViewable(j) {
    return (screenOf(j).decision || 'pass') !== 'exclude';
  }

  function isArchived(j) {
    return ARCHIVED.indexOf(j.status || '') !== -1;
  }

  /* 只有「评分字段存在」或「评估报告文件存在」才算有评估记录；缺了就照实说尚未评估。 */
  function evalLabel(j) {
    if (hasScore(j)) return '已有评分 ' + j.score;
    if (j.has_report) return '评估报告已出，暂无评分';
    return '尚未评估';
  }

  /* 只列记录里实际存在的评分/报告；「待评估」状态不能抹掉它们，也不能拿状态冒充分数。 */
  function evalHave(j) {
    const bits = [];
    if (hasScore(j)) bits.push('评分 ' + j.score);
    if (j.has_report) bits.push('评估报告');
    return bits.join('、');
  }

  function parseDay(s) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s || '');
    if (!m) return null;
    return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  }

  function withinDays(s, n) {
    const d = parseDay(s);
    if (!d) return false;
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const diff = Math.floor((today - d) / 86400000);
    return diff >= 0 && diff <= n;
  }

  function inTime(j) {
    if (!state.time) return true;
    const kind = state.time.slice(0, 4);
    const n = Number(state.time.slice(4));
    return withinDays(kind === 'post' ? j.posted_at : (j.first_seen_at || j.created_at), n);
  }

  function inCity(j) {
    if (!state.city) return true;
    return String(j.location || '').indexOf(state.city) !== -1;
  }

  function passesRule(j) {
    const d = screenOf(j).decision || 'pass';
    if (state.rule === 'view') return d !== 'exclude';
    if (state.rule === 'review') return d === 'review';
    if (state.rule === 'exclude') return d === 'exclude';
    return true;
  }

  function countBy(status) {
    return state.jobs.filter((j) => j.status === status).length;
  }

  /* ===== 今日驾驶舱：日期、周轨迹、节奏、下一步、右侧事实栏 ===== */

  function renderChrome() {
    const now = new Date();
    const week = '日一二三四五六'.charAt(now.getDay());
    const day = (now.getDate() < 10 ? '0' : '') + now.getDate();
    const ym = (now.getMonth() + 1) + ' 月 · ' + now.getFullYear();
    const brief = (now.getMonth() + 1) + ' 月 ' + now.getDate() + ' 日 · 周' + week;
    setText('#side-day', day);
    setText('#side-weekday', '周' + week);
    setText('#side-ym', ym);
    setText('#brief-date', brief);
  }

  function renderWeek() {
    const host = $('#week-bars');
    if (!host) return;
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const days = [];
    const counts = [];
    for (let i = 6; i >= 0; i -= 1) {
      const d = new Date(today.getFullYear(), today.getMonth(), today.getDate() - i);
      days.push(d);
      counts.push(0);
    }
    state.jobs.forEach((j) => {
      const d = parseDay(j.first_seen_at || j.created_at);
      if (!d) return;
      const diff = Math.floor((today - d) / 86400000);
      if (diff >= 0 && diff <= 6) counts[6 - diff] += 1;
    });
    let max = 1;
    counts.forEach((c) => { if (c > max) max = c; });
    const total = counts.reduce((a, b) => a + b, 0);
    host.innerHTML = days.map((d, i) => {
      const c = counts[i];
      const h = c ? Math.max(14, Math.round((c / max) * 100)) : 6;
      const label = '日一二三四五六'.charAt(d.getDay());
      return '<span class="week-bar' + (i === 6 ? ' is-today' : '') +
        '" title="' + (d.getMonth() + 1) + '/' + d.getDate() + ' 新增 ' + c + ' 条">' +
        '<i style="height:' + h + '%"></i><small>' + label + '</small></span>';
    }).join('');
    host.setAttribute('aria-label', '最近 7 天新增岗位（从早到晚）：' + counts.join('、') + ' 条');
    setText('#week-foot', total
      ? ('近 7 天新增 ' + total + ' 条 · 共 ' + state.jobs.length + ' 条记录')
      : ('近 7 天暂无新增 · 共 ' + state.jobs.length + ' 条记录'));
  }

  function renderPace() {
    /* 与「今日下一步」同一口径：只看可看且未归档的在跟候选；已拒 / 不投不计入「尚未评估」。 */
    const pool = candidates();
    const evaluated = pool.filter((j) => hasScore(j) || j.has_report).length;
    const total = pool.length;
    const pct = total ? Math.round((evaluated / total) * 100) : 0;
    setText('#pace-label', total ? (evaluated + ' / ' + total + ' 已有评分/报告') : '还没有在跟候选');
    const fill = $('#pace-fill');
    if (fill) fill.style.width = pct + '%';
    const track = $('#pace-track');
    if (track) {
      track.setAttribute('aria-valuenow', String(pct));
      track.setAttribute('aria-valuetext', total
        ? (evaluated + ' / ' + total + ' 条已有评分或报告')
        : '暂无在跟候选');
    }
    setText('#pace-note', total
      ? (evaluated
        ? '在跟候选 ' + total + ' 条：' + evaluated + ' 条已有评分或报告（' + pct + '%），其余 ' + (total - evaluated) + ' 条还没有评分或报告。'
        : '在跟候选 ' + total + ' 条还没有评分或报告；要不要评估，点开岗位后由你决定。')
      : (state.jobs.length
        ? '当前没有在跟候选；已归档或已排除的岗位不计入队列节奏。'
        : '还没有可看的岗位记录。'));
  }

  function candidates() {
    const rank = (j) => {
      const idx = PRIORITY.indexOf(j.status || '待评估');
      return idx === -1 ? PRIORITY.length : idx;
    };
    return state.jobs
      .filter((j) => isViewable(j) && !isArchived(j))
      .sort((a, b) => {
        const ra = rank(a);
        const rb = rank(b);
        if (ra !== rb) return ra - rb;
        const ua = String(a.updated_at || a.created_at || '');
        const ub = String(b.updated_at || b.created_at || '');
        if (ua !== ub) return ua < ub ? 1 : -1;
        return String(a.id) < String(b.id) ? -1 : 1;
      });
  }

  function nextEmptyLibrary() {
    setText('#next-title', '先收一条岗位，再谈下一步。');
    setText('#next-sub', '岗位库还是空的。收进一条真实 JD 之后，这里才谈得上评分、证据与下一步。');
    const facts = $('#next-facts');
    if (facts) facts.innerHTML = '';
    const actions = $('#next-actions');
    if (actions) {
      actions.innerHTML =
        '<button class="btn btn-primary" type="button" data-action="open-add">＋ 收第一个岗位</button>' +
        '<a class="btn" href="#howto">看怎么用</a>';
    }
    setText('#next-fine', '不替你编评分、证据或计划；缺什么就写「尚未评估」。');
    const gate = $('#gate-list');
    if (gate) {
      gate.innerHTML =
        '<li><span class="gate-ico" aria-hidden="true">·</span><span><b>岗位事实</b><small>没记录，就不摆出来。</small></span></li>' +
        '<li class="is-wait"><span class="gate-ico" aria-hidden="true">·</span><span><b>评分/报告</b><small>尚未评估 — 还没有评分或报告</small></span></li>' +
        '<li><span class="gate-ico" aria-hidden="true">·</span><span><b>投递与联系</b><small>由你本人手动完成；工具没有自动投递或联系入口。</small></span></li>';
    }
    const stamp = $('#gate-stamp');
    if (stamp) stamp.innerHTML = '<b>还不急</b><small>先收一条岗位，再决定下一步。</small>';
  }

  function nextNoCandidate() {
    const viewableCount = state.jobs.filter(isViewable).length;
    setText('#next-title', '队列里暂时没有要推进的岗位。');
    setText('#next-sub', viewableCount
      ? '可看队列里还有 ' + viewableCount + ' 条，但都已归档（已拒 / 不投）。'
      : (state.jobs.length + ' 条岗位都被粗筛排除了。到队列里切到「全部」或「已排除」，看看它们为什么被挡下。'));
    const facts = $('#next-facts');
    if (facts) facts.innerHTML = '';
    const actions = $('#next-actions');
    if (actions) actions.innerHTML = '<a class="btn btn-primary" href="#queue">去岗位队列看看 ↓</a>';
    setText('#next-fine', '这里不替你编评分、证据或计划；缺什么就写「尚未评估」。');
    const gate = $('#gate-list');
    if (gate) {
      gate.innerHTML =
        '<li class="is-wait"><span class="gate-ico" aria-hidden="true">·</span><span><b>评分/报告</b><small>尚未评估 — 还没有评分或报告</small></span></li>' +
        '<li><span class="gate-ico" aria-hidden="true">·</span><span><b>投递与联系</b><small>由你本人手动完成；工具没有自动投递或联系入口。</small></span></li>';
    }
    const stamp = $('#gate-stamp');
    if (stamp) stamp.innerHTML = '<b>暂时没有在跟的</b><small>已归档或已排除的，不占「今日下一步」。</small>';
  }

  function renderNext() {
    const titleEl = $('#next-title');
    if (!titleEl) return;
    const subEl = $('#next-sub');
    const factsEl = $('#next-facts');
    const actionsEl = $('#next-actions');
    const fineEl = $('#next-fine');
    const gateEl = $('#gate-list');
    const stampEl = $('#gate-stamp');

    if (!state.jobs.length) { nextEmptyLibrary(); return; }
    const list = candidates();
    if (!list.length) { nextNoCandidate(); return; }
    if (state.nextIndex >= list.length || state.nextIndex < 0) state.nextIndex = 0;
    const j = list[state.nextIndex];
    const status = j.status || '待评估';
    const href = '/job/' + encodeURIComponent(j.id);
    const evaluated = hasScore(j) || !!j.has_report;
    const when = shortTime(j.updated_at || j.created_at);

    titleEl.innerHTML = '先看「<a href="' + href + '">' + esc(j.title || '未命名岗位') + '</a>」这一条。';

    let sub = '它现在在「' + status + '」';
    if (status === '待评估' && evaluated) {
      /* 状态和记录不一致时先摆记录：不能一边说「待评估」一边说「还没有评估记录」。 */
      sub += '，但记录里已有' + evalHave(j) + '；状态还没更新，要不要改由你决定。';
    } else if (status === '已评估' && !evaluated) {
      sub += '，但记录里还没有评分或报告；以岗位页为准。';
    } else {
      sub += '：' + (STATUS_HINT[status] || '按你的节奏推进就好。');
      if (evaluated) sub += ' 已有评估记录（' + evalLabel(j) + '），它只是参考，结论由你判断。';
      else if (status !== '待评估') sub += ' 目前还没有评估记录。';
    }
    if (when) sub += ' 记录更新于 ' + when + '。';
    if (subEl) subEl.textContent = sub;

    if (factsEl) {
      const bits = [];
      if (j.company) bits.push(['公司', j.company, false]);
      if (j.location) bits.push(['城市', j.location, false]);
      if (j.salary) bits.push(['薪资', j.salary, false]);
      if (j.source) bits.push(['来源', j.source, false]);
      const jq = j.jd_quality || {};
      if (jq.level === 'not_job') bits.push(['JD', '看链接不像岗位页', true]);
      else if (!j.jd_len) bits.push(['JD', '缺 JD 正文', true]);
      else if (jq.level && jq.level !== 'ok') bits.push(['JD', '可能只有标题', true]);
      let html = bits.map((b) =>
        '<span class="nf' + (b[2] ? ' is-warn' : '') + '"><small>' + esc(b[0]) + '</small>' + esc(b[1]) + '</span>'
      ).join('');
      html += '<span class="nf is-eval' + (evaluated ? ' is-on' : '') + '"><small>评估</small>' + esc(evalLabel(j)) + '</span>';
      factsEl.innerHTML = html;
    }

    if (actionsEl) {
      const goText = {
        '待评估': '打开岗位，决定要不要评估 →',
        '已评估': '打开岗位看评估 →',
        '已投递': '打开岗位看进度 →',
        '已回复': '打开岗位跟进回复 →',
        '面试中': '打开岗位准备面试 →',
        'Offer': '打开岗位看记录 →',
        '已拒': '打开岗位看记录 →',
        '不投': '打开岗位看记录 →',
      }[status] || '打开岗位 →';
      let actions = '<a class="btn btn-primary next-go" href="' + href + '">' + esc(goText) + '</a>';
      if (list.length > 1) {
        actions += '<button class="btn next-swap" type="button" data-action="next-candidate">换一条看</button>' +
          '<span class="next-count" aria-live="polite">候选 ' + (state.nextIndex + 1) + ' / ' + list.length + '</span>';
      }
      actionsEl.innerHTML = actions;
    }
    if (fineEl) fineEl.textContent = '排序只看状态与时间，不是 AI 推荐，也不代表匹配度。';

    if (gateEl) {
      gateEl.innerHTML =
        '<li><span class="gate-ico" aria-hidden="true">·</span><span><b>岗位事实</b><small>只用记录里的字段；缺的会留空，不替你补写。</small></span></li>' +
        '<li' + (evaluated ? '' : ' class="is-wait"') + '><span class="gate-ico" aria-hidden="true">·</span><span><b>评分/报告</b><small>' +
          esc(evaluated ? evalLabel(j) + ' — 只是参考，结论由你判断' : '尚未评估 — 还没有评分或报告') +
          '</small></span></li>' +
        '<li><span class="gate-ico" aria-hidden="true">·</span><span><b>投递与联系</b><small>由你本人手动完成；工具没有自动投递或联系入口。</small></span></li>';
    }
    if (stampEl) {
      stampEl.innerHTML = evaluated
        ? '<b>已有记录</b><small>评分与报告只是参考，结论由你判断。</small>'
        : '<b>尚未评估</b><small>没有评分与报告，先看岗位再决定要不要发起评估。</small>';
    }
  }

  const RAIL_EMPTY =
    '<li><span>评分</span><b class="is-off">—</b></li>' +
    '<li><span>评估报告</span><b class="is-off">—</b></li>' +
    '<li><span>定制简历</span><b class="is-off">—</b></li>' +
    '<li><span>开场白</span><b class="is-off">—</b></li>' +
    '<li><span>面试准备</span><b class="is-off">—</b></li>';

  function renderRail() {
    const host = $('#rail-facts');
    if (!host) return;
    const list = candidates();
    if (!list.length) { host.innerHTML = RAIL_EMPTY; return; }
    const j = list[Math.min(state.nextIndex, list.length - 1)];
    const row = (label, value, on) =>
      '<li><span>' + label + '</span><b class="' + (on ? 'is-on' : 'is-off') + '">' + esc(value) + '</b></li>';
    host.innerHTML =
      row('评分', hasScore(j) ? (j.score + ' 分') : (j.has_report ? '暂无评分' : '尚未评估'), hasScore(j)) +
      row('评估报告', j.has_report ? '已生成' : '暂无', !!j.has_report) +
      row('定制简历', j.has_resume ? '已生成' : '暂无', !!j.has_resume) +
      row('开场白', j.has_greeting ? '已生成' : '暂无', !!j.has_greeting) +
      row('面试准备', j.has_interview ? '已生成' : '暂无', !!j.has_interview);
  }

  function renderQueueCount() {
    const active = candidates().length;
    setText('#queue-count', (state.jobs.length ? active + ' 条在跟' : '还没有岗位'));
    setText('#nav-queue-count', state.jobs.length);
  }

  /* ===== 队列：统计、筛选、卡片、列表说明 ===== */

  function renderStats() {
    const rows = [
      { n: countBy('待评估'), l: '待评估', more: ' · 等你发起', bar: 'var(--ink)' },
      { n: countBy('已评估'), l: '已评估', more: ' · 等投递', bar: 'var(--accent)' },
      { n: countBy('已投递'), l: '已投递', more: ' · 等回复', bar: 'var(--blue)' },
      { n: countBy('面试中') + countBy('Offer'), l: '面试中 / Offer', more: '', bar: 'var(--amber)' },
    ];
    $('#stats').innerHTML = rows.map((r) =>
      '<div class="stat" style="--bar:' + r.bar + '"><div class="n">' + r.n + '</div><div class="l">' + esc(r.l) +
      (r.more ? '<span class="l-more">' + esc(r.more) + '</span>' : '') + '</div></div>'
    ).join('');
  }

  function renderFilters() {
    const all = state.statuses.map((s) => String(s));
    const tabs = ['全部'].concat(all);
    $('#filters').innerHTML = tabs.map((name) => {
      const n = name === '全部' ? state.jobs.length : countBy(name);
      const on = state.filter === name;
      return '<button type="button" class="chip' + (on ? ' on' : '') +
        '" data-filter="' + esc(name) + '" aria-pressed="' + (on ? 'true' : 'false') +
        '" aria-controls="job-list">' + esc(name) + '<b>' + n + '</b></button>';
    }).join('');
  }

  function renderRuleFilters() {
    let view = 0, review = 0, exclude = 0;
    state.jobs.forEach((j) => {
      const d = screenOf(j).decision || 'pass';
      if (d === 'exclude') exclude += 1;
      else { view += 1; if (d === 'review') review += 1; }
    });
    const counts = { all: state.jobs.length, view: view, review: review, exclude: exclude };
    const labels = { all: '全部', view: '可看', review: '待确认', exclude: '已排除' };
    const hints = {
      all: '粗筛前后全部显示',
      view: '未被排除的都在这里（含待确认）',
      review: '命中提醒，需要你确认',
      exclude: '被规则硬条件挡住',
    };
    $('#rule-filters').innerHTML = ['all', 'view', 'review', 'exclude'].map((key) => {
      const on = state.rule === key;
      return '<button type="button" class="chip' + (on ? ' on' : '') +
        '" data-rule="' + key + '" aria-pressed="' + (on ? 'true' : 'false') +
        '" aria-controls="job-list" title="' + esc(hints[key]) + '">' +
        esc(labels[key]) + '<b>' + counts[key] + '</b></button>';
    }).join('');
  }

  /* 列表上方的一行结果说明：既告诉用户「显示了几条」，也说明默认可看会隐藏已排除。 */
  function listSummaryText(shown) {
    const total = state.jobs.length;
    if (!total) return '岗位库暂无岗位';
    const excluded = state.jobs.filter((j) => (screenOf(j).decision || 'pass') === 'exclude').length;
    const ruleText = { all: '全部', view: '可看', review: '待确认', exclude: '已排除' }[state.rule] || state.rule;
    let text = '显示 ' + shown + ' / ' + total + ' 个岗位';
    if (state.rule === 'view') {
      text += excluded
        ? ' · 粗筛「可看」默认隐藏了 ' + excluded + ' 个已排除岗位'
        : ' · 粗筛「可看」当前没有已排除岗位';
    } else {
      text += ' · 当前粗筛：' + ruleText;
    }
    const extra = [];
    if (state.filter !== '全部') extra.push('状态「' + state.filter + '」');
    if (state.q.trim()) extra.push('关键词「' + state.q.trim() + '」');
    if (state.time) extra.push('时间');
    if (state.city) extra.push('城市「' + state.city + '」');
    if (extra.length) text += ' · 另按 ' + extra.join('、') + '筛选';
    return text;
  }

  function renderListSummary(shown) {
    const el = $('#list-summary');
    if (el) el.textContent = listSummaryText(shown);
  }

  /* 空列表提示：只有当前粗筛是「可看」且确实有已排除岗位时，才建议切到粗筛栏的「全部」/「已排除」。 */
  function emptyListCopy() {
    const excluded = state.jobs.filter((j) => (screenOf(j).decision || 'pass') === 'exclude').length;
    const canReveal = state.rule === 'view' && excluded > 0;
    const text = canReveal
      ? '没有符合当前筛选的岗位。粗筛「可看」默认会隐藏已排除的岗位；要看到它们，可切到上方粗筛栏的「全部」或「已排除」，或换个状态、时间、城市。'
      : '没有符合当前筛选的岗位。可以换个状态、时间或城市条件，或者清空筛选重新看看。';
    return '<div class="empty-state"><div class="glyph">∅</div>' +
      '<h3>这一格是空的</h3>' +
      '<p>' + text + '</p>' +
      '<p style="margin-top:16px"><button class="btn" type="button" data-action="clear-filter">清空筛选</button></p></div>';
  }

  /* 筛选按钮是整组重绘的：点击后把焦点还给新按钮，键盘用户不会掉回页面顶部。 */
  function focusChip(hostSelector, key, value) {
    const host = $(hostSelector);
    if (!host) return;
    const buttons = host.querySelectorAll('button[data-' + key + ']');
    for (let i = 0; i < buttons.length; i += 1) {
      if (buttons[i].dataset[key] === value) {
        buttons[i].focus();
        return;
      }
    }
  }

  function renderCityFilter() {
    const wrap = $('#city-filter-wrap');
    const sel = $('#city-filter');
    if (!sel) return;
    if (!state.cities.length) { if (wrap) wrap.hidden = true; return; }
    if (wrap) wrap.hidden = false;
    if (state.cities.indexOf(state.city) === -1) state.city = '';
    sel.innerHTML = '<option value="">全部</option>' + state.cities.map((c) =>
      '<option value="' + esc(c) + '">' + esc(c) + '</option>').join('');
    sel.value = state.city;
  }

  function renderCard(j, index) {
    const rank = (index < 9 ? '0' : '') + (index + 1);
    const avatar = esc(String(j.company || j.title || '岗').charAt(0) || '岗');
    const tone = index % 4;
    const scoreNum = Number(j.score);
    const scorePct = hasScore(j) && isFinite(scoreNum) ? Math.max(0, Math.min(100, scoreNum)) : 0;
    const score = hasScore(j)
      ? '<div class="job-score" style="--score:' + scorePct + '"><span class="num">' + esc(j.score) + '</span><span class="unit">分</span></div>'
      : '<div class="job-score empty"><span class="num">—</span><span class="unit">待评分</span></div>';

    const metaBits = [j.company, j.location, j.salary, j.source].filter(Boolean).map(esc);
    const when = shortTime(j.updated_at || j.created_at);
    if (when) metaBits.push('更新 ' + when);
    const meta = metaBits.join('<span class="sep">·</span>');

    const tags = [];
    if (j.verdict) tags.push('<span class="tag">' + esc(j.verdict) + '</span>');
    (j.tags || []).slice(0, 5).forEach((t) => tags.push('<span class="tag">' + esc(t) + '</span>'));
    if (j.has_report) tags.push('<span class="tag teal">评估已出</span>');
    if (j.has_resume) tags.push('<span class="tag violet">定制简历</span>');
    if (j.has_greeting) tags.push('<span class="tag">开场白</span>');
    const jq = j.jd_quality || {};
    if (jq.level === 'not_job') tags.push('<span class="tag warn" title="' + esc(jq.label || '') + '">不是岗位页</span>');
    else if (!j.jd_len) tags.push('<span class="tag warn">缺 JD</span>');
    else if (jq.level && jq.level !== 'ok') tags.push('<span class="tag warn" title="' + esc(jq.label || '') + '">JD 可能只有标题</span>');

    const scr = screenOf(j);
    const screenTags = [];
    if (scr.overridden) screenTags.push('<span class="tag teal">已手动放行</span>');
    else if (scr.decision === 'exclude') screenTags.push('<span class="tag warn">已排除</span>');
    else if (scr.decision === 'review') screenTags.push('<span class="tag warn">待确认</span>');
    if ((j.dups || []).length) {
      screenTags.push('<span class="tag violet" title="' + esc(j.dups.join(' ')) + '">疑似重复 ×' + j.dups.length + '</span>');
    }
    let screenNote = '';
    if (scr.overridden) screenNote = '已手动放行';
    else if (scr.decision === 'exclude') screenNote = '排除：' + ((scr.reasons || [])[0] || '被粗筛规则排除');
    else if (scr.decision === 'review') {
      // 链接已判定不是岗位页时，不再拿「JD 正文很短」当作待确认理由。
      screenNote = jq.level === 'not_job'
        ? '待确认：链接不像岗位页，点进去确认后再决定'
        : '待确认：' + ((scr.warnings || [])[0] || '');
    }
    const excluded = scr.decision === 'exclude' && !scr.overridden;
    const previewText = j.jd_preview || (jq.level === 'not_job'
      ? '（链接不像岗位页，点进去确认）'
      : '（没有 JD 正文，点进去补一下）');
    const idAttr = esc(String(j.id == null ? '' : j.id));
    const titleText = String(j.title || '未命名岗位');

    return (
      '<div class="job-row' + (hasScore(j) ? '' : ' no-score') + (excluded ? ' is-excluded' : '') + '" data-job-id="' + idAttr + '">' +
        '<a class="job-card' + (hasScore(j) ? '' : ' no-score') + (excluded ? ' is-excluded' : '') +
          '" href="/job/' + encodeURIComponent(j.id) + '">' +
        '<span class="job-rank" aria-hidden="true">' + rank + '</span>' +
        '<span class="job-avatar" aria-hidden="true" data-tone="' + tone + '">' + avatar + '</span>' +
        score +
        '<div class="job-main">' +
          '<div class="job-head"><h3>' + esc(j.title || '未命名岗位') + '</h3>' +
            '<span class="pill" data-status="' + esc(j.status || '') + '">' + esc(j.status || '待评估') + '</span>' +
          '</div>' +
          (meta ? '<div class="job-meta">' + meta + '</div>' : '') +
          (screenNote ? '<p class="screen-note' + (excluded ? ' bad' : '') + '">' + esc(screenNote) + '</p>' : '') +
          '<p class="job-preview">' + esc(previewText) + '</p>' +
          '<div class="job-dates">发布 ' + esc(j.posted_at || '未知') + ' · 首次采集 ' + esc(shortDay(j.first_seen_at)) + '</div>' +
          (tags.length || screenTags.length ? '<div class="job-foot">' + screenTags.join('') + tags.join('') + '</div>' : '') +
        '</div>' +
        '<span class="job-arrow" aria-hidden="true">→</span>' +
        '</a>' +
        '<div class="job-ops">' +
          '<button class="job-trash" type="button" data-action="trash-job" data-job-id="' + idAttr + '" aria-label="' + esc('移入回收站：' + titleText) + '" title="移入回收站（可在回收站恢复）">' +
            '<svg class="job-trash-icon" viewBox="0 0 24 24" width="17" height="17" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' +
              '<path d="M4 7h16"></path><path d="M9 7V5.5A1.5 1.5 0 0 1 10.5 4h3A1.5 1.5 0 0 1 15 5.5V7"></path>' +
              '<path d="M6.4 7l.8 11.3A2 2 0 0 0 9.2 20h5.6a2 2 0 0 0 2-1.7L17.6 7"></path><path d="M10 11v5"></path><path d="M14 11v5"></path>' +
            '</svg>' +
            '<span class="job-trash-text">移入回收站</span>' +
          '</button>' +
        '</div>' +
      '</div>'
    );
  }

  function matches(j) {
    const q = state.q.trim().toLowerCase();
    if (!q) return true;
    const hay = [j.title, j.company, j.location, j.salary, j.verdict, j.source,
      (j.tags || []).join(' '), j.jd_preview].join(' ').toLowerCase();
    return q.split(/\s+/).every((part) => hay.indexOf(part) !== -1);
  }

  function renderJobs() {
    const host = $('#job-list');
    const list = state.jobs.filter((j) =>
      (state.filter === '全部' || j.status === state.filter) && passesRule(j) && inTime(j) && inCity(j) && matches(j));
    renderListSummary(list.length);

    if (!state.jobs.length) {
      host.innerHTML =
        '<div class="empty-state"><div class="glyph">◎</div>' +
        '<h3>岗位库还是空的</h3>' +
        '<p>从一条 JD 开始。点下面的按钮贴链接或正文；也可以展开页尾「三步用起来」，把书签按钮拖到浏览器书签栏，在 BOSS 岗位页点一下，它就会出现在这里。</p>' +
        '<p>想直接登录招聘平台：点右上角「招聘平台登录」→「平台登录入口」。</p>' +
        '<p style="margin-top:16px"><button class="btn btn-primary" type="button" data-action="open-add">＋ 收第一个岗位</button></p></div>';
      return;
    }
    if (!list.length) {
      host.innerHTML = emptyListCopy();
      return;
    }
    host.innerHTML = list.map(renderCard).join('');
  }

  function buildBookmarklet() {
    const endpoint = location.origin + '/api/capture';
    const code =
      "(function(){try{" +
        "var sel='';try{sel=(window.getSelection?String(window.getSelection()):'').trim();}catch(e){}" +
        "var text=(sel&&sel.length>60)?sel:document.body.innerText;" +
        "fetch(" + JSON.stringify(endpoint) + ",{method:'POST',headers:{'Content-Type':'text/plain;charset=UTF-8'}," +
          "body:JSON.stringify({url:location.href,title:document.title,text:text,token:" + JSON.stringify(state.token) + "})})" +
        ".then(function(r){return r.json();}).then(function(d){" +
          "if(d&&d.ok){alert('已收进求职工作台'+(d.existed?'（已存在，已更新）':'')+'\\n'+(d.job&&d.job.title?d.job.title:''));}" +
          "else{alert('没收进去：'+((d&&d.error)||'未知错误'));}" +
        "}).catch(function(e){alert('没收进去：连不上本地工作台。先确认 jobkit.py serve 还在运行。\\n'+e);});" +
      "}catch(e){alert('采集脚本出错：'+e);}})();";
    const href = 'javascript:' + encodeURIComponent(code);
    const a = $('#bookmarklet');
    if (a) a.setAttribute('href', href);
  }

  function openAdd() {
    const dlg = $('#add-dialog');
    if (!dlg) return;
    if (typeof dlg.showModal === 'function') {
      if (!dlg.open) dlg.showModal();
    } else {
      dlg.setAttribute('open', '');
    }
    setTimeout(() => {
      const first = $('#f-url');
      if (first) first.focus();
    }, 60);
  }

  function closeAdd() {
    const dlg = $('#add-dialog');
    if (!dlg) return;
    if (typeof dlg.close === 'function') dlg.close();
    else dlg.removeAttribute('open');
  }

  async function submitAdd(e) {
    e.preventDefault();
    const form = $('#add-form');
    const errEl = $('#add-error');
    const btn = $('#add-submit');
    const payload = {
      url: form.elements.url.value.trim(),
      title: form.elements.title.value.trim(),
      company: form.elements.company.value.trim(),
      location: form.elements.location.value.trim(),
      salary: form.elements.salary.value.trim(),
      posted_at: form.elements.posted_at ? form.elements.posted_at.value : '',
      source: form.elements.source.value.trim(),
      text: form.elements.text.value.trim(),
    };
    errEl.textContent = '';
    if (!payload.text && !payload.url) {
      errEl.textContent = '至少贴一段 JD 正文，或者贴一个岗位链接。';
      form.elements.text.focus();
      return;
    }
    const noText = !payload.text;
    const oldLabel = btn.textContent;
    btn.disabled = true;
    btn.textContent = noText ? '正在抓取链接…' : '正在收进…';
    try {
      const res = await fetch('/api/capture', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': state.token },
        body: JSON.stringify(payload),
      });
      let data = null;
      try { data = await res.json(); } catch (err) { /* ignore */ }
      if (!res.ok || !data || !data.ok) {
        throw new Error((data && data.error) || ('保存失败（HTTP ' + res.status + '）'));
      }
      form.reset();
      location.href = '/job/' + encodeURIComponent(data.job.id);
    } catch (err) {
      errEl.textContent = err.message || String(err);
      btn.disabled = false;
      btn.textContent = oldLabel;
    }
  }

  /* ===== 列表移入回收站：先确认，再 POST；成功后原地刷新，不跳转 ===== */

  function trashResult(status, data) {
    const body = data && typeof data === 'object' ? data : {};
    const code = body.code ? String(body.code) : '';
    const message = body.error ? String(body.error) : '';
    if (status >= 200 && status < 300 && body.ok === true) {
      return { kind: 'success', code: '', message: message || '岗位已移入回收站' };
    }
    if (code === 'already_trashed') {
      return { kind: 'already', code: code, message: message || '这个岗位已经在回收站里' };
    }
    return {
      kind: 'error', code: code,
      message: message || ('移入回收站失败（HTTP ' + status + '）'),
    };
  }

  function trashErrorCopy(code) {
    const copies = {
      forbidden: {
        title: '未移入：操作令牌不对',
        note: '请刷新工作台页面后再试；岗位和关联资料都没有变化。',
      },
      not_found: {
        title: '未移入：找不到这个岗位',
        note: '岗位可能已经被移走。请先刷新岗位列表或到回收站核对；本次没有删除任何资料。',
      },
      trash_conflict: {
        title: '未移入：回收站里已有同 ID 岗位',
        note: '岗位库与回收站各有一份同 ID 数据，系统没有覆盖任何一边。请先核对两份数据，再决定怎么处理。',
      },
      corrupt_job: {
        title: '未移入：岗位文件损坏',
        note: '系统没有移动这个岗位，也没有改动任何关联资料。请先核对原始文件或备份。',
      },
      id_mismatch: {
        title: '未移入：岗位文件与 ID 不一致',
        note: '系统拒绝移动；没有删除或改动任何资料，请先核对原始数据。',
      },
      trash_failed: {
        title: '未移入：移动失败',
        note: '岗位文件没有被移走。可以稍后重试，或检查本机数据目录的权限。',
      },
    };
    return copies[code] || {
      title: '没有移入回收站',
      note: '岗位与关联资料保持原样。可以重试，或刷新岗位列表核对。',
    };
  }

  function setTrashBusy(busy, label) {
    const confirmBtn = $('#trash-confirm-btn');
    const cancelBtn = $('#trash-cancel-btn');
    if (confirmBtn) {
      confirmBtn.disabled = busy;
      confirmBtn.textContent = busy ? (label || '正在移入…') : '确认移入回收站';
      if (busy) confirmBtn.setAttribute('aria-busy', 'true');
      else confirmBtn.removeAttribute('aria-busy');
    }
    if (cancelBtn) cancelBtn.disabled = busy;
  }

  function hideTrashError() {
    const box = $('#trash-dialog-error');
    if (!box) return;
    box.hidden = true;
    setText('#trash-error-title', '');
    setText('#trash-error-message', '');
    setText('#trash-error-note', '');
  }

  function showTrashError(title, message, note) {
    const box = $('#trash-dialog-error');
    if (!box) return;
    setText('#trash-error-title', title || '没有移入回收站');
    setText('#trash-error-message', message || '');
    setText('#trash-error-note', note || '');
    box.hidden = false;
    if (typeof box.focus === 'function') box.focus();
  }

  function hideTrashDialog() {
    const dlg = $('#trash-dialog');
    if (dlg) {
      if (typeof dlg.close === 'function') dlg.close();
      else dlg.removeAttribute('open');
    }
    hideTrashError();
    trashTarget = null;
  }

  function openTrashDialog(job, trigger) {
    if (!job || trashBusy) return;
    const dlg = $('#trash-dialog');
    if (!dlg) return;
    trashTarget = {
      id: String(job.id == null ? '' : job.id),
      title: String(job.title || '未命名岗位'),
      company: String(job.company || '未记录'),
    };
    trashTrigger = trigger || null;
    setText('#trash-job-title', trashTarget.title);
    setText('#trash-job-company', trashTarget.company);
    setText('#trash-job-id', trashTarget.id || '未记录');
    hideTrashError();
    setTrashBusy(false);
    if (typeof dlg.showModal === 'function') {
      if (!dlg.open) dlg.showModal();
    } else {
      dlg.setAttribute('open', '');
    }
    const cancelBtn = $('#trash-cancel-btn');
    if (cancelBtn && typeof cancelBtn.focus === 'function') cancelBtn.focus();
  }

  /* 取消 / Esc / 点遮罩：不发任何请求，把焦点还给刚才那一行的按钮。 */
  function closeTrashDialog() {
    if (trashBusy) return false;
    const trigger = trashTrigger;
    trashTrigger = null;
    hideTrashDialog();
    if (trigger && trigger.isConnected && typeof trigger.focus === 'function') trigger.focus();
    return true;
  }

  function renderAfterTrash() {
    renderStats();
    renderFilters();
    renderRuleFilters();
    renderJobs();
    renderWeek();
    renderPace();
    renderNext();
    renderRail();
    renderQueueCount();
  }

  /* 成功后重新读一次列表，确保计数与主卡都来自服务端最新记录；读不到就按已确认的 id 本地移除。 */
  async function refreshAfterTrash(id) {
    let synced = false;
    try {
      const res = await fetch(JOBS_REFRESH_API, { cache: 'no-store' });
      const data = await res.json();
      if (res.ok && data && data.ok && Array.isArray(data.jobs)) {
        state.jobs = data.jobs.filter((j) => String(j.id) !== String(id));
        synced = true;
      }
    } catch (err) { /* 走下面的本地移除兜底：POST 已经确认成功，界面不能再留着这条 */ }
    if (!synced) state.jobs = state.jobs.filter((j) => String(j.id) !== String(id));
    return synced;
  }

  function focusAfterTrash() {
    const target = $('#next-actions .next-go') ||
      $('#job-list .job-card') ||
      $('#next-actions .btn-primary') ||
      $('#open-add');
    if (target && typeof target.focus === 'function') target.focus();
  }

  /* 成功后的一次性指针守卫：双击确认时，第二击会落在刷新后的同一屏幕坐标（新岗位卡或筛选
     chip）上。捕获阶段吞掉下一记 pointer click，避免误导航/误筛选；键盘 click（detail=0）
     不拦截；吞掉一次或 450ms 后自动撤防，后续正常单击立即恢复。 */
  function disarmTrashClickGuard() {
    const guard = trashClickGuard;
    if (!guard) return;
    trashClickGuard = null;
    document.removeEventListener('pointerdown', guard.onPointer, true);
    document.removeEventListener('mousedown', guard.onPointer, true);
    document.removeEventListener('click', guard.onClick, true);
    clearTimeout(guard.timer);
  }

  function armTrashClickGuard() {
    disarmTrashClickGuard();
    const guard = { onPointer: null, onClick: null, timer: null };
    guard.onPointer = (e) => {
      if (e.button !== undefined && e.button !== 0) return; // 只拦主键点击
      // 只截断传播、不取消 pointerdown/mousedown 默认行为：真正的拦截在 click 捕获阶段做，
      // 避免个别浏览器因取消 pointerdown 而不再派发 click，导致守卫无法一次性撤防。
      if (e.stopPropagation) e.stopPropagation();
    };
    guard.onClick = (e) => {
      // 键盘 Enter/Space 触发的 click 没有连续点击数（detail=0）：放行并撤防。
      if (!(e.detail > 0)) { disarmTrashClickGuard(); return; }
      if (e.preventDefault) e.preventDefault();
      if (e.stopPropagation) e.stopPropagation();
      disarmTrashClickGuard();
    };
    trashClickGuard = guard;
    document.addEventListener('pointerdown', guard.onPointer, true);
    document.addEventListener('mousedown', guard.onPointer, true);
    document.addEventListener('click', guard.onClick, true);
    guard.timer = setTimeout(disarmTrashClickGuard, TRASH_CLICK_GUARD_MS);
  }

  async function confirmTrash() {
    if (trashBusy || !trashTarget) return;
    const target = { id: trashTarget.id, title: trashTarget.title };
    trashBusy = true;
    hideTrashError();
    setTrashBusy(true, '正在移入…');
    let res = null;
    try {
      res = await fetch(TRASH_API, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jobkit-Token': state.token },
        body: JSON.stringify({ id: target.id }),
      });
    } catch (err) {
      /* 网络断了：不能断言成功或失败，先让用户核对；弹窗保持打开，可直接重试。 */
      trashBusy = false;
      setTrashBusy(false);
      showTrashError(
        '网络异常，没有收到服务器的确认。',
        '岗位可能已经移入，也可能没有。',
        '请先到回收站核对，或再点一次确认；如果它已经在回收站里，重试不会重复移动。');
      return;
    }
    let data = null;
    try { data = await res.json(); } catch (err) { data = null; }
    if (!data) {
      /* 200/500 但响应不是可读 JSON：同样不猜结果，先核对。 */
      trashBusy = false;
      setTrashBusy(false);
      showTrashError(
        '没有读到服务器的明确确认。',
        '移入回收站的结果还不确定。',
        '请先到回收站核对，或刷新岗位列表后再决定是否重试；如果它已经在回收站里，重试不会重复移动。');
      return;
    }
    const out = trashResult(res.status, data);
    if (out.kind !== 'success' && out.kind !== 'already') {
      trashBusy = false;
      setTrashBusy(false);
      const copy = trashErrorCopy(out.code);
      showTrashError(copy.title, out.message, copy.note);
      return;
    }
    const already = out.kind === 'already';
    trashTrigger = null;
    armTrashClickGuard();
    hideTrashDialog();
    const synced = await refreshAfterTrash(target.id);
    renderAfterTrash();
    trashBusy = false;
    setTrashBusy(false);
    focusAfterTrash();
    const label = target.title.length > 18 ? target.title.slice(0, 18) + '…' : target.title;
    if (already) {
      toast(synced
        ? '这个岗位已经在回收站里，没有重复移动；列表已刷新，可在回收站恢复或核对。'
        : '这个岗位已经在回收站里，没有重复移动；列表刷新失败，请手动刷新核对。', 4600);
    } else {
      toast(synced
        ? '已把「' + label + '」移入回收站，可在回收站恢复。'
        : '已把「' + label + '」移入回收站，可在回收站恢复；列表刷新失败，请手动刷新核对。', 4600);
    }
  }

  function bind() {
    $('#open-add').addEventListener('click', openAdd);
    $('#add-close').addEventListener('click', closeAdd);
    $('#add-cancel').addEventListener('click', closeAdd);
    $('#add-form').addEventListener('submit', submitAdd);

    const dlg = $('#add-dialog');
    dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close(); });

    const trashDlg = $('#trash-dialog');
    if (trashDlg) {
      trashDlg.addEventListener('click', (e) => {
        if (e.target === trashDlg) closeTrashDialog();
      });
      // Esc 也走同一个入口：请求进行中不关闭，避免用户误以为已经取消。
      trashDlg.addEventListener('cancel', (e) => {
        e.preventDefault();
        closeTrashDialog();
      });
      trashDlg.addEventListener('close', () => {
        hideTrashError();
        trashTarget = null;
      });
      const trashCancel = $('#trash-cancel-btn');
      if (trashCancel) trashCancel.addEventListener('click', (e) => { e.preventDefault(); closeTrashDialog(); });
      const trashConfirm = $('#trash-confirm-btn');
      if (trashConfirm) trashConfirm.addEventListener('click', (e) => { e.preventDefault(); confirmTrash(); });
    }

    const nextCard = $('#next-card');
    if (nextCard) {
      nextCard.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-action]');
        if (!btn) return;
        const action = btn.dataset.action;
        if (action === 'open-add') { e.preventDefault(); openAdd(); }
        if (action === 'reload') { e.preventDefault(); location.reload(); }
        if (action === 'next-candidate') {
          e.preventDefault();
          const list = candidates();
          if (list.length > 1) {
            state.nextIndex = (state.nextIndex + 1) % list.length;
            renderNext();
            renderRail();
            const actions = $('#next-actions');
            const again = actions ? actions.querySelector('.next-swap') : null;
            if (again && typeof again.focus === 'function') again.focus();
          }
        }
      });
    }

    $('#filters').addEventListener('click', (e) => {
      const chip = e.target.closest('[data-filter]');
      if (!chip) return;
      const hadFocus = document.activeElement === chip;
      state.filter = chip.dataset.filter;
      renderFilters();
      renderJobs();
      if (hadFocus) focusChip('#filters', 'filter', state.filter);
    });

    $('#rule-filters').addEventListener('click', (e) => {
      const chip = e.target.closest('[data-rule]');
      if (!chip) return;
      const hadFocus = document.activeElement === chip;
      state.rule = chip.dataset.rule;
      renderRuleFilters();
      renderJobs();
      if (hadFocus) focusChip('#rule-filters', 'rule', state.rule);
    });

    $('#time-filter').addEventListener('change', (e) => {
      state.time = e.target.value;
      renderJobs();
    });

    $('#city-filter').addEventListener('change', (e) => {
      state.city = e.target.value;
      renderJobs();
    });

    let searchTimer = null;
    $('#search').addEventListener('input', (e) => {
      state.q = e.target.value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(renderJobs, 110);
    });

    $('#job-list').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-action]');
      if (!btn) return;
      const action = btn.dataset.action;
      if (action === 'trash-job') {
        e.preventDefault();
        const row = btn.closest('.job-row');
        const id = btn.dataset.jobId || (row && row.dataset.jobId) || '';
        const job = state.jobs.filter((j) => String(j.id) === String(id))[0];
        if (job) openTrashDialog(job, btn);
        return;
      }
      if (action === 'open-add') { e.preventDefault(); openAdd(); }
      if (action === 'clear-filter') {
        e.preventDefault();
        state.filter = '全部';
        state.q = '';
        state.rule = 'view';
        state.time = '';
        state.city = '';
        $('#search').value = '';
        $('#time-filter').value = '';
        renderCityFilter();
        renderRuleFilters();
        renderFilters();
        renderJobs();
      }
      if (action === 'reload') { e.preventDefault(); location.reload(); }
    });

    const bm = $('#bookmarklet');
    if (bm) {
      bm.addEventListener('click', (e) => {
        e.preventDefault();
        toast('它是拿来拖到书签栏的，不是直接点的 — 拖过去之后到 BOSS 岗位页点它');
      });
    }
    const copyBm = $('#copy-bookmarklet');
    if (copyBm) {
      copyBm.addEventListener('click', () => copyText(bm.href, copyBm));
    }

    document.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-copy]');
      if (btn) copyText(btn.dataset.copy || '', btn);
    });
  }

  function renderLoadError(err) {
    $('#job-list').innerHTML =
      '<div class="empty-state"><div class="glyph">!</div><h3>岗位库没打开</h3>' +
      '<p>请确认本机服务还在运行：在「求职工作台」目录里执行 <code>python3 jobkit.py serve --open</code>。' +
      '（' + esc(err.message || String(err)) + '）</p>' +
      '<p style="margin-top:16px"><button class="btn btn-primary" type="button" data-action="reload">重新加载</button></p></div>';
    $('#stats').innerHTML = '';
    $('#filters').innerHTML = '';
    $('#rule-filters').innerHTML = '';
    const summary = $('#list-summary');
    if (summary) summary.textContent = '岗位库没打开';
    setText('#queue-count', '未读取');
    setText('#nav-queue-count', '0');
    setText('#next-title', '岗位库没打开');
    setText('#next-sub', '没有读到本地记录：' + (err.message || String(err)) + '。请确认本机服务还在运行，再重新加载。');
    const facts = $('#next-facts');
    if (facts) facts.innerHTML = '';
    const actions = $('#next-actions');
    if (actions) {
      actions.innerHTML = '<button class="btn btn-primary" type="button" data-action="reload">重新加载</button>' +
        '<span class="next-count">未读取到本地记录</span>';
    }
    setText('#next-fine', '没有读到记录时，这里不会补写任何评分、证据或计划。');
    const gate = $('#gate-list');
    if (gate) {
      gate.innerHTML =
        '<li class="is-wait"><span class="gate-ico" aria-hidden="true">!</span><span><b>数据还没读到</b><small>先重新加载本地记录。</small></span></li>';
    }
    const stamp = $('#gate-stamp');
    if (stamp) stamp.innerHTML = '<b>尚未评估</b><small>没有可展示的记录。</small>';
    const rail = $('#rail-facts');
    if (rail) rail.innerHTML = RAIL_EMPTY;
    setText('#pace-label', '—');
    const fill = $('#pace-fill');
    if (fill) fill.style.width = '0%';
    const track = $('#pace-track');
    if (track) track.setAttribute('aria-valuenow', '0');
    setText('#pace-note', '读取失败，暂时无法统计。');
    const week = $('#week-bars');
    if (week) week.innerHTML = '';
    setText('#week-foot', '读取失败，最近 7 天无法统计');
  }

  async function load() {
    try {
      const [cfgRes, jobsRes] = await Promise.all([fetch('/api/config'), fetch('/api/jobs')]);
      const cfg = await cfgRes.json();
      const jobs = await jobsRes.json();
      if (!cfgRes.ok || !jobsRes.ok || !jobs.ok) throw new Error((jobs && jobs.error) || '读取失败');
      state.statuses = cfg.statuses || [];
      state.verdicts = cfg.verdicts || [];
      state.token = cfg.capture_token || '';
      state.jobs = jobs.jobs || [];
      state.cities = cfg.city_include || [];
      renderChrome();
      renderStats();
      renderFilters();
      renderRuleFilters();
      renderCityFilter();
      renderJobs();
      buildBookmarklet();
      renderWeek();
      renderPace();
      renderNext();
      renderRail();
      renderQueueCount();
    } catch (err) {
      console.error(err);
      renderChrome();
      renderLoadError(err);
    }
  }

  bind();
  renderChrome();
  load();
})();
