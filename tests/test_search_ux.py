# -*- coding: utf-8 -*-
"""找岗位页 UX 回归测试：折叠摘要 / 重新搜索入口 / 轮询退避与恢复 / 切换轮次清旧初筛。

不联网、不启动浏览器、不读写真实 data/ 与 profile/。
行为测试用 Node.js 加载真实 ui/search.js（极简 DOM 桩 + 假时钟 + 假 fetch）；
找不到 node 时跳过行为组，静态源码护栏始终运行。

运行：cd 求职工作台 && python3 -m unittest tests.test_search_ux -v
"""

import glob
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEARCH_JS = ROOT / "ui" / "search.js"
SEARCH_HTML = ROOT / "ui" / "search.html"
SEARCH_CSS = ROOT / "ui" / "search.css"


def _find_node():
    """优先 PATH 里的 node；没有就用 DSH 自带的 Node，方便在桌面环境直接跑。"""
    candidates = [shutil.which("node") or ""]
    candidates += sorted(glob.glob(os.path.expanduser(
        "~/.dsh/dsh-runtimes/*/dependencies/node/bin/node")))
    candidates += ["/opt/homebrew/bin/node", "/usr/local/bin/node"]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return ""


NODE = _find_node()


def _function_body(source, name):
    """取出顶层 function name(...) { ... } 的函数体（花括号配对；仅用于静态护栏）。"""
    m = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", source)
    if not m:
        raise AssertionError("在 ui/search.js 里找不到函数 %s" % name)
    i = m.end()
    depth = 1
    while i < len(source) and depth:
        ch = source[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        i += 1
    if depth:
        raise AssertionError("函数 %s 的花括号不配平" % name)
    return source[m.end():i - 1]


class SearchUxSourceGuardTest(unittest.TestCase):
    """静态护栏：关键 DOM 入口、退避常量和防旧响应串联不能被误删。"""

    @classmethod
    def setUpClass(cls):
        cls.js = SEARCH_JS.read_text(encoding="utf-8")
        cls.html = SEARCH_HTML.read_text(encoding="utf-8")
        cls.css = SEARCH_CSS.read_text(encoding="utf-8")

    def test_collapsed_summary_shows_effective_run_criteria_and_research_entry(self):
        for needle in (
            'id="search-form-summary"',
            'id="research-btn"',
            'id="search-summary-list"',
            'id="search-summary-pending"',
            'id="search-summary-hint"',
        ):
            self.assertIn(needle, self.html)

        # 重新搜索入口在表单之外且是普通 button：只有用户主动点击才会开始新一轮。
        research_at = self.html.index('id="research-btn"')
        form_at = self.html.index('<form id="search-form"')
        self.assertLess(research_at, form_at)
        btn_html = self.html[max(0, research_at - 160):research_at + 80]
        self.assertIn('type="button"', btn_html)
        toggle_html = self.html[
            max(0, self.html.index('id="search-form-toggle"') - 160):
            self.html.index('id="search-form-toggle"') + 180
        ]
        self.assertIn('type="button"', toggle_html)

        summary = _function_body(self.js, "renderSearchSummary")
        # 摘要行取自最近一轮保存的 criteria / queries，而不是正在编辑的表单草稿。
        self.assertIn("run.criteria", summary)
        self.assertIn("prefsFromRun(run)", summary)
        self.assertIn("最近一轮实际生效的条件", summary)
        self.assertIn("表单里有尚未生效的修改", summary)
        for label in (
            "'搜索词'", "'城市'", "'月薪下限'", "'必须包含'", "'发布时限'",
            "'信息不全的岗位'", "'每轮抓取'", "'跳过已入库'",
        ):
            self.assertIn(label, summary)

        bind = _function_body(self.js, "bind")
        self.assertIn("researchBtn.addEventListener('click'", bind)
        self.assertIn("setFormCollapsed(!state.formCollapsed);", bind)
        # 改表单只更新“尚未生效”的提示，不会自己开始搜索。
        self.assertIn("if (state.formCollapsed) renderSearchSummary();", bind)

    def test_poll_retry_is_finite_and_keeps_last_results(self):
        for needle in (
            "const POLL_MS = 1600;",
            "const POLL_MAX_MS = 16000;",
            "const POLL_MAX_FAILURES = 5;",
            "const SCREEN_POLL_MS = 1400;",
            "const SCREEN_MAX_MS = 20000;",
            "const SCREEN_MAX_FAILURES = 5;",
        ):
            self.assertIn(needle, self.js)
        for name in (
            "pollBackoff", "schedulePoll", "loadRun", "retryRun", "renderPollNotice",
            "pollNoticeInfo", "screenBackoff", "scheduleScreenRetry", "screenReadFailed",
            "retryInlineScreen", "renderScreenNotice",
        ):
            self.assertIn("function %s(" % name, self.js)

        poll_backoff = _function_body(self.js, "pollBackoff")
        self.assertIn("Math.pow(2, n)", poll_backoff)
        self.assertIn("POLL_MAX_MS", poll_backoff)
        screen_backoff = _function_body(self.js, "screenBackoff")
        self.assertIn("Math.pow(2, n)", screen_backoff)
        self.assertIn("SCREEN_MAX_MS", screen_backoff)

        load_run = _function_body(self.js, "loadRun")
        self.assertIn("state.pollFailures += 1", load_run)
        self.assertIn("state.pollStopped = true", load_run)
        # 轮询失败时保留上一次成功结果：失败分支不把 state.run 清空。
        self.assertNotIn("state.run = null", load_run)

        notice = _function_body(self.js, "pollNoticeInfo")
        self.assertIn("正在自动重试", notice)
        self.assertIn("已暂停自动刷新", notice)
        self.assertIn("重试读取", notice)
        self.assertIn("立即重试", notice)
        screen_notice = _function_body(self.js, "screenNoticeInfo")
        self.assertIn("正在自动重试", screen_notice)
        self.assertIn("已暂停自动刷新", screen_notice)
        screen_read_failed = _function_body(self.js, "screenReadFailed")
        # 已完成的初筛也可能只是这一次读取失败；失败重试不能只对 running 状态生效。
        self.assertIn("scheduleScreenRetry(screenBackoff(state.screenFailures))", screen_read_failed)
        self.assertNotIn("scheduleScreenPoll(wait)", screen_read_failed)

        for needle in ('id="poll-notice"', 'id="poll-retry-btn"', 'id="poll-notice-text"'):
            self.assertIn(needle, self.html)
        for needle in (
            'id="inline-screen-notice"',
            'id="inline-screen-retry-btn"',
            'id="inline-screen-notice-text"',
        ):
            self.assertIn(needle, self.html)

    def test_switch_round_clears_old_screen_and_drops_stale_responses(self):
        switch = _function_body(self.js, "switchRun")
        self.assertIn("resetPollState()", switch)
        self.assertIn("state.runSeq += 1", switch)
        self.assertIn("clearInlineScreen()", switch)

        load_run = _function_body(self.js, "loadRun")
        self.assertIn("if (seq !== state.runSeq) return;", load_run)
        load_inline = _function_body(self.js, "loadInlineScreen")
        self.assertIn("if (seq !== state.screenSeq || state.screenForRunId !== searchId) return;", load_inline)
        lookup_inline = _function_body(self.js, "lookupInlineScreen")
        self.assertIn("if (seq !== state.screenSeq || state.screenForRunId !== sid) return;", lookup_inline)

        clear = _function_body(self.js, "clearInlineScreen")
        self.assertIn("stopScreenPoll()", clear)
        self.assertIn("state.screenSeq += 1", clear)
        self.assertIn("box.innerHTML = ''", clear)
        self.assertIn("state.screenForRunId = ''", clear)

        bind = _function_body(self.js, "bind")
        self.assertIn("switchRun(row.dataset.runId)", bind)
        self.assertIn("retryInlineScreen()", bind)
        self.assertIn("retryRun()", bind)

    def test_summary_and_retry_styles_ship_with_mobile_layout(self):
        for needle in (
            ".search-summary-list",
            "grid-template-columns: max-content minmax(0, 1fr)",
            ".search-summary-pending",
            ".search-poll-notice",
            ".search-summary-head .btn",
            ".search-poll-notice .btn",
        ):
            self.assertIn(needle, self.css)
        # 移动端按钮通栏可点，不能只剩一个被挤没的入口。
        mobile = self.css[self.css.rindex("@media (max-width: 640px)"):]
        self.assertIn(".search-summary-head .btn { width: 100%; }", mobile)
        self.assertIn(".search-poll-notice .btn { width: 100%; }", mobile)


class SearchUxBehaviourTest(unittest.TestCase):
    """真实 ui/search.js 的行为：DOM 桩 + 假时钟 + 假 fetch（无网络、无真实服务）。"""

    SCENARIOS = (
        "summary_effective",
        "research_entry",
        "poll_backoff",
        "switch_run_stale",
        "new_search_clears_old_screen",
        "inline_screen_backoff",
        "switch_failure_recoverable",
        "inline_screen_done_retry",
        "initial_load_switch_race",
        "running_locks_search",
        "initial_detail_failure_done",
        "initial_detail_failure_running",
        "old_run_missing_criteria",
        "manual_rejected_pick",
    )

    def test_test_harness_stays_offline_and_does_not_touch_real_data(self):
        self.assertNotIn("127.0.0.1", NODE_HARNESS)
        self.assertNotIn("localhost", NODE_HARNESS)
        self.assertNotIn("require('http')", NODE_HARNESS)
        self.assertNotIn('require("http")', NODE_HARNESS)
        self.assertNotIn("fs.writeFile", NODE_HARNESS)
        self.assertIn("fetchMock", NODE_HARNESS)

    @unittest.skipUnless(NODE and SEARCH_JS.is_file() and SEARCH_HTML.is_file(),
                         "需要 Node.js 才能运行 ui/search.js 的 DOM 桩测试")
    def test_search_ui_scenarios(self):
        with tempfile.TemporaryDirectory(prefix="search-ux-") as tmp:
            harness = Path(tmp) / "harness.js"
            harness.write_text(NODE_HARNESS, encoding="utf-8")
            for scenario in self.SCENARIOS:
                with self.subTest(scenario=scenario):
                    self.assertIn("async function scenario" + "".join(
                        p.capitalize() for p in scenario.split("_")) + "()", NODE_HARNESS)
                    proc = subprocess.run(
                        [NODE, str(harness), str(SEARCH_JS), str(SEARCH_HTML), scenario],
                        cwd=str(ROOT), capture_output=True, text=True, timeout=90)
                    output = "STDOUT:\n%s\nSTDERR:\n%s" % (proc.stdout, proc.stderr)
                    self.assertEqual(proc.returncode, 0, output)
                    self.assertIn("PASS " + scenario, proc.stdout, output)


# 行为测试用的 Node 脚本（Node 内置模块；DOM / fetch / 定时器全部是桩）。
NODE_HARNESS = r''''use strict';
/* Minimal DOM + fake clock + mock fetch harness for ui/search.js (no network, no browser). */
const fs = require('fs');
const vm = require('vm');

const searchJsPath = process.argv[2];
const searchHtmlPath = process.argv[3];
const scenario = process.argv[4];
const searchSrc = fs.readFileSync(searchJsPath, 'utf8');
const html = fs.readFileSync(searchHtmlPath, 'utf8');

function fail(msg) { throw new Error('ASSERT: ' + msg); }
function assert(cond, msg) { if (!cond) fail(msg); }
function eq(actual, expected, msg) {
  if (actual !== expected) fail((msg || 'eq') + ': expected ' + JSON.stringify(expected) + ' got ' + JSON.stringify(actual));
}
function includes(hay, needle, msg) {
  const h = String(hay == null ? '' : hay);
  if (h.indexOf(needle) < 0) fail((msg || 'includes') + ': expected ' + JSON.stringify(h.slice(0, 700)) + ' to include ' + JSON.stringify(needle));
}
function excludes(hay, needle, msg) {
  const h = String(hay == null ? '' : hay);
  if (h.indexOf(needle) >= 0) fail((msg || 'excludes') + ': did not expect ' + JSON.stringify(needle) + ' in ' + JSON.stringify(h.slice(0, 700)));
}

/* ---------------- tiny DOM ---------------- */

function camel(name) { return String(name).replace(/-([a-z])/g, function (m, c) { return c.toUpperCase(); }); }

class FakeElement {
  constructor(tag) {
    this.tagName = String(tag || 'div').toUpperCase();
    this.nodeType = 1;
    this.id = '';
    this.attrs = Object.create(null);
    this.children = [];
    this.parentNode = null;
    this._text = '';
    this._html = '';
    this._classes = new Set();
    this._listeners = Object.create(null);
    this.dataset = Object.create(null);
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
    this.value = '';
    this.open = false;
    this.type = '';
    this.title = '';
    this.href = '';
    this.target = '';
    this.rel = '';
    this.style = {};
  }
  get className() { return Array.from(this._classes).join(' '); }
  set className(v) { this._classes = new Set(String(v == null ? '' : v).split(/\s+/).filter(Boolean)); }
  get classList() {
    const self = this;
    return {
      add: function () { Array.prototype.slice.call(arguments).forEach(function (c) { if (c) self._classes.add(String(c)); }); },
      remove: function () { Array.prototype.slice.call(arguments).forEach(function (c) { self._classes.delete(String(c)); }); },
      contains: function (c) { return self._classes.has(String(c)); },
      toggle: function (c) { if (self._classes.has(String(c))) self._classes.delete(String(c)); else self._classes.add(String(c)); },
    };
  }
  get firstChild() { return this.children[0] || null; }
  get lastChild() { return this.children[this.children.length - 1] || null; }
  get isConnected() { return true; }
  get textContent() {
    if (this.children.length) return this.children.map(function (c) { return c.textContent; }).join('');
    if (this._html) return this._html.replace(/<[^>]+>/g, ' ').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'");
    return this._text;
  }
  set textContent(v) { this.children = []; this._html = ''; this._text = v == null ? '' : String(v); }
  get innerHTML() { return this._html; }
  set innerHTML(v) { this._html = v == null ? '' : String(v); this.children = []; this._text = ''; }
  appendChild(child) {
    if (!child) return child;
    if (child.parentNode && child.parentNode !== this) child.parentNode.removeChild(child);
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  removeChild(child) {
    const i = this.children.indexOf(child);
    if (i >= 0) { this.children.splice(i, 1); child.parentNode = null; }
    return child;
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  setAttribute(name, value) {
    this.attrs[name] = String(value);
    if (name === 'id') this.id = String(value);
  }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null; }
  removeAttribute(name) { delete this.attrs[name]; }
  hasAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, name); }
  addEventListener(type, fn) { (this._listeners[type] || (this._listeners[type] = [])).push(fn); }
  removeEventListener(type, fn) {
    const list = this._listeners[type] || [];
    const i = list.indexOf(fn);
    if (i >= 0) list.splice(i, 1);
  }
  dispatchEvent(ev) {
    if (!ev) ev = {};
    ev.target = ev.target || this;
    if (!ev.preventDefault) ev.preventDefault = function () {};
    ev.stopPropagation = function () { ev._stopped = true; };
    let node = this;
    while (node) {
      ev.currentTarget = node;
      const list = (node._listeners && node._listeners[ev.type]) ? node._listeners[ev.type].slice() : [];
      for (let i = 0; i < list.length; i++) list[i].call(node, ev);
      if (ev._stopped) break;
      node = node.parentNode;
    }
    return true;
  }
  click() { this.dispatchEvent({ type: 'click' }); }
  focus() {}
  scrollIntoView() {}
  showModal() { this.open = true; }
  close() { this.open = false; }
  matches(sel) { return simpleMatch(this, sel); }
  closest(sel) {
    let node = this;
    while (node && node.nodeType === 1) {
      if (simpleMatch(node, sel)) return node;
      node = node.parentNode;
    }
    return null;
  }
  querySelector(sel) { return queryWithin(this, sel)[0] || null; }
  querySelectorAll(sel) { return queryWithin(this, sel); }
}

function descendants(root) {
  const out = [];
  (function walk(n) {
    (n.children || []).forEach(function (c) {
      if (c.nodeType !== 1) return;
      out.push(c);
      walk(c);
    });
  })(root);
  return out;
}

function simpleMatch(el, sel) {
  sel = String(sel || '').trim();
  if (!sel || el.nodeType !== 1) return false;
  let m = sel.match(/^([a-zA-Z][\w-]*)?\[data-([\w-]+)\]$/);
  if (m) {
    if (m[1] && el.tagName !== m[1].toUpperCase()) return false;
    return Object.prototype.hasOwnProperty.call(el.dataset, camel(m[2]));
  }
  if (sel.charAt(0) === '#') return el.id === sel.slice(1);
  if (sel.charAt(0) === '.') return el.classList.contains(sel.slice(1));
  return el.tagName === sel.toUpperCase();
}

function queryWithin(root, sel) {
  return descendants(root).filter(function (el) { return simpleMatch(el, sel); });
}

function buildDom() {
  const byId = new Map();
  const tagRe = /<([a-zA-Z][\w-]*)\b([^>]*)>/g;
  let m;
  while ((m = tagRe.exec(html))) {
    const attrsText = m[2] || '';
    const idm = attrsText.match(/\bid="([^"]+)"/);
    if (!idm) continue;
    const el = new FakeElement(m[1]);
    el.id = idm[1];
    el.attrs.id = idm[1];
    if (/(?:^|\s)hidden(?:\s|=|$)/.test(attrsText)) el.hidden = true;
    if (/(?:^|\s)disabled(?:\s|=|$)/.test(attrsText)) el.disabled = true;
    if (/(?:^|\s)checked(?:\s|=|$)/.test(attrsText)) el.checked = true;
    const clsm = attrsText.match(/\bclass="([^"]*)"/);
    if (clsm) el.className = clsm[1];
    byId.set(el.id, el);
  }
  const document = {
    querySelector: function (sel) { return document.querySelectorAll(sel)[0] || null; },
    querySelectorAll: function (sel) {
      const s = String(sel || '').trim();
      const mm = s.match(/^#([\w-]+)(?:\s+(.+))?$/);
      if (!mm) return [];
      const root = byId.get(mm[1]);
      if (!root) return [];
      if (!mm[2]) return [root];
      return queryWithin(root, mm[2]);
    },
    createElement: function (tag) { return new FakeElement(tag); },
    createTextNode: function (text) { return { nodeType: 3, textContent: String(text == null ? '' : text), parentNode: null }; },
    getElementById: function (id) { return byId.get(id) || null; },
  };
  return { document: document, byId: byId };
}

/* ---------------- fake clock ---------------- */

function makeClock() {
  let now = 0;
  let nextId = 1;
  const timers = new Map();
  function fakeSetTimeout(fn, ms) {
    const id = nextId++;
    const delay = Math.max(0, Number(ms) || 0);
    timers.set(id, { id: id, fn: fn, at: now + delay, ms: delay });
    return id;
  }
  function fakeClearTimeout(id) { timers.delete(id); }
  async function flush(n) {
    const times = n || 12;
    for (let i = 0; i < times; i++) await new Promise(function (r) { setImmediate(r); });
  }
  async function advance(ms) {
    const target = now + (Number(ms) || 0);
    let guard = 0;
    for (;;) {
      let pick = null;
      timers.forEach(function (t) {
        if (t.at <= target && (!pick || t.at < pick.at || (t.at === pick.at && t.id < pick.id))) pick = t;
      });
      if (!pick) break;
      timers.delete(pick.id);
      now = pick.at;
      pick.fn();
      await flush(10);
      if (++guard > 100) throw new Error('timer loop guard');
    }
    now = target;
    await flush(10);
  }
  function pending() {
    const out = [];
    timers.forEach(function (t) { out.push({ at: t.at, ms: t.ms }); });
    out.sort(function (a, b) { return a.at - b.at; });
    return out;
  }
  return { get now() { return now; }, advance: advance, flush: flush, pending: pending, setTimeout: fakeSetTimeout, clearTimeout: fakeClearTimeout };
}

/* ---------------- app loader ---------------- */

async function makeApp(server) {
  const clock = makeClock();
  const dom = buildDom();
  const document = dom.document;
  const log = [];
  async function fetchMock(url, opts) {
    const method = (opts && opts.method) || 'GET';
    let body = null;
    if (opts && opts.body) {
      try { body = JSON.parse(opts.body); } catch (e) { body = opts.body; }
    }
    const call = { path: String(url), method: method, body: body, at: clock.now };
    log.push(call);
    const out = await server(call);
    const status = (out && out.status != null) ? out.status : 200;
    let data;
    if (out && Object.prototype.hasOwnProperty.call(out, 'body')) data = out.body; else data = out;
    return {
      ok: status >= 200 && status < 300,
      status: status,
      json: async function () { if (data === undefined || data === null) throw new Error('no json'); return data; },
      text: async function () { return JSON.stringify(data); },
    };
  }
  const context = {
    document: document,
    window: { confirm: function () { return true; } },
    fetch: fetchMock,
    setTimeout: clock.setTimeout,
    clearTimeout: clock.clearTimeout,
    console: console,
    URL: URL,
    URLSearchParams: URLSearchParams,
    encodeURIComponent: encodeURIComponent,
    decodeURIComponent: decodeURIComponent,
    encodeURI: encodeURI,
    decodeURI: decodeURI,
  };
  vm.createContext(context);
  vm.runInContext(searchSrc, context, { filename: 'ui/search.js' });
  await clock.flush(30);
  const $ = function (id) { return document.querySelector(String(id).charAt(0) === '#' ? id : '#' + id); };
  return { document: document, window: context.window, clock: clock, log: log, $: $ };
}

function deferred() {
  let resolve, reject;
  const promise = new Promise(function (res, rej) { resolve = res; reject = rej; });
  return { promise: promise, resolve: resolve, reject: reject };
}

/* ---------------- fixtures ---------------- */

function baseCriteria(over) {
  return Object.assign({
    city: '上海', keywords: '抖音运营', salary_floor_k: 0,
    district_include: [], district_exclude: [], experience_include: [], degree_include: [],
    industry_include: [], scale_include: [], stage_include: [], welfare_include: [], welfare_exclude: [],
    exclude_title_keywords: [], company_blacklist: [], exclude_keywords: [], must_include_keywords: [],
    max_post_age_days: 0, strict_unknown: true, skip_seen: true, search_pages: 3,
  }, over || {});
}

function basePrefs(over) {
  return Object.assign({
    search_queries: ['抖音运营'], city_include: ['上海'], district_include: [], district_exclude: [],
    salary_floor_k: 0, experience_include: [], degree_include: [], industry_include: [], scale_include: [],
    stage_include: [], welfare_include: [], welfare_exclude: [], exclude_title_keywords: [],
    company_blacklist: [], exclude_keywords: [], search_pages: 3, skip_seen: true,
  }, over || {});
}

function makeRun(id, over) {
  return Object.assign({
    id: id, status: 'done', created_at: '2026-12-26T10:00:00',
    queries: ['抖音运营'], city: '上海', pages_requested: 3,
    criteria: baseCriteria(), items: [], counts: { fetched: 0, matched: 0, rejected: 0 },
  }, over || {});
}

function makeJob(id, title) {
  return {
    id: id, title: title, company: '某科技',
    url: 'https://www.zhipin.com/job_detail/' + id + '.html',
    location: '上海', salary: '20-30K', match: true, reasons: [],
  };
}

function screenItem(id, title) {
  return { id: id, title: title, company: '某科技', location: '上海', salary: '20-30K', grade: '推荐', fit: 88, reason: '匹配' };
}

function makeScreen(id, searchId, status, items) {
  return {
    id: id, source: 'search', note: 'search ' + searchId, status: status || 'done',
    items: items || [], counts: { '推荐': 0, '可看': 0, '跳过': 0, '未判断': 0 },
  };
}

function summaryPairs($) {
  const list = $('#search-summary-list');
  const out = {};
  const ch = list.children;
  for (let i = 0; i + 1 < ch.length; i += 2) out[ch[i].textContent] = ch[i + 1].textContent;
  return out;
}

function historyButton($, runId) {
  const box = $('#run-history');
  const hits = box.children.filter(function (b) { return b.dataset && b.dataset.runId === runId; });
  return hits[0] || null;
}

/* ---------------- scenarios ---------------- */

async function scenarioSummaryEffective() {
  const c = baseCriteria({
    city: '上海', keywords: '抖音运营 直播运营',
    district_include: ['浦东新区', '徐汇区'], district_exclude: ['崇明区'],
    salary_floor_k: 15,
    experience_include: ['3-5年', '5-10年'], degree_include: ['本科'],
    industry_include: ['互联网', '电子商务'], scale_include: ['100-499人'], stage_include: ['C轮'],
    welfare_include: ['五险一金', '双休'], welfare_exclude: ['单休'],
    must_include_keywords: ['抖音', '千川'],
    exclude_title_keywords: ['销售', '地产'],
    company_blacklist: ['代运营公司甲', '代运营公司乙'],
    exclude_keywords: ['夜班', '单休'],
    max_post_age_days: 7, strict_unknown: false, skip_seen: false,
  });
  const run = makeRun('runA', { status: 'done', queries: ['抖音运营', '直播运营'], city: '上海', pages_requested: 4, criteria: c });
  const prefs = basePrefs({
    search_queries: ['抖音运营', '直播运营'], city_include: ['上海'],
    district_include: ['浦东新区', '徐汇区'], district_exclude: ['崇明区'], salary_floor_k: 15,
    experience_include: ['3-5年', '5-10年'], degree_include: ['本科'],
    industry_include: ['互联网', '电子商务'], scale_include: ['100-499人'], stage_include: ['C轮'],
    welfare_include: ['五险一金', '双休'], welfare_exclude: ['单休'],
    exclude_title_keywords: ['销售', '地产'],
    company_blacklist: ['代运营公司甲', '代运营公司乙'], exclude_keywords: ['夜班', '单休'],
    search_pages: 4, skip_seen: false,
  });
  const app = await makeApp(async function (call) {
    if (call.path === '/api/config') return { ok: true, capture_token: 'tok' };
    if (call.path === '/api/search' && call.method === 'GET') return { ok: true, configured: true, prefs: prefs, latest: run, runs: [run], exclusions: [] };
    if (call.path === '/api/screening') return { ok: true, runs: [] };
    throw new Error('unexpected request ' + call.method + ' ' + call.path);
  });
  const $ = app.$;
  assert($('#search-form').hidden === true, 'form should collapse after loading latest run');
  assert($('#search-form-summary').hidden === false, 'summary should be visible');
  assert($('#research-btn').hidden === false && $('#research-btn').disabled === false, 'research button visible & enabled');
  eq($('#research-btn').textContent, '重新搜索', 'research button label');
  const pairs = summaryPairs($);
  const expect = {
    '搜索词': '抖音运营 / 直播运营', '城市': '上海', '区县包含': '浦东新区 / 徐汇区', '区县排除': '崇明区',
    '月薪下限': '≥ 15K', '经验': '3-5年 / 5-10年', '学历': '本科', '行业': '互联网 / 电子商务',
    '公司规模': '100-499人', '融资阶段': 'C轮', '福利包含': '五险一金 / 双休', '福利排除': '单休',
    '必须包含': '抖音 / 千川', '排除岗位词': '销售 / 地产', '公司黑名单': '代运营公司甲 / 代运营公司乙',
    '排除关键词': '夜班 / 单休', '发布时限': '最近 7 天内', '信息不全的岗位': '保留（不自动排除）',
    '每轮抓取': '4 页', '跳过已入库': '否（会重复列出）',
  };
  Object.keys(expect).forEach(function (k) { eq(pairs[k], expect[k], 'summary row ' + k); });
  assert($('#search-summary-pending').hidden === true, 'pending should be hidden when form matches run');
  includes($('#search-summary-hint').textContent, '实际生效', 'summary hint');

  // Draft edits must not rewrite the effective summary.
  $('#f-queries').value = '千川投手\n抖音运营';
  $('#f-city').value = '北京, 深圳';
  $('#f-district-in').value = '静安区';
  $('#f-salary').value = '25';
  $('#f-welfare-in').value = '五险一金';
  $('#f-company-blacklist').value = '草稿公司';
  $('#search-form').dispatchEvent({ type: 'input' });
  await app.clock.flush(10);
  const pairs2 = summaryPairs($);
  Object.keys(expect).forEach(function (k) { eq(pairs2[k], expect[k], 'summary row must not follow draft ' + k); });
  excludes(pairs2['搜索词'], '千川投手', 'draft query must not leak');
  excludes(pairs2['城市'], '北京', 'draft city must not leak');
  eq(pairs2['月薪下限'], '≥ 15K', 'draft salary must not leak');
  assert($('#search-summary-pending').hidden === false, 'pending note should show after draft edit');
  includes($('#search-summary-pending').textContent, '尚未生效', 'pending note');
  eq(app.log.filter(function (c) { return c.method === 'POST'; }).length, 0, 'draft edit must not auto start search');
  eq(app.log.filter(function (c) { return c.path === '/api/search/run'; }).length, 0, 'no auto search request');
  eq(app.clock.pending().length, 0, 'no timer should be scheduled for a done run');
  console.log('PASS summary_effective');
}

async function scenarioResearchEntry() {
  const runA = makeRun('runA', { status: 'done', items: [], criteria: baseCriteria() });
  const prefs = basePrefs();
  let postCount = 0;
  let runB = null;
  const app = await makeApp(async function (call) {
    if (call.path === '/api/config') return { ok: true, capture_token: 'tok' };
    if (call.path === '/api/search' && call.method === 'GET') return { ok: true, configured: true, prefs: prefs, latest: runA, runs: [runA], exclusions: [] };
    if (call.path === '/api/screening') return { ok: true, runs: [] };
    if (call.path === '/api/search/run' && call.method === 'POST') {
      postCount += 1;
      const p = call.body.prefs || {};
      const c = baseCriteria({
        city: (p.city_include && p.city_include[0]) || '',
        keywords: (p.search_queries || []).join(' '),
        salary_floor_k: p.salary_floor_k || 0,
        search_pages: p.search_pages || 3,
        skip_seen: p.skip_seen !== false,
      });
      runB = makeRun('runB', { status: 'running', queries: p.search_queries || [], city: c.city, pages_requested: p.search_pages || 3, criteria: c });
      return { ok: true, run: runB };
    }
    if (call.path === '/api/search/runB' && call.method === 'GET') {
      return { ok: true, run: Object.assign({}, runB, { status: 'done', items: [makeJob('b1', '新搜索命中岗位')] }) };
    }
    throw new Error('unexpected ' + call.method + ' ' + call.path);
  });
  const $ = app.$;
  eq(postCount, 0, 'loading page must not start search');
  assert($('#research-btn').hidden === false && !$('#research-btn').disabled, 'collapsed research entry available');
  eq(summaryPairs($)['城市'], '上海', 'initial summary city');

  $('#f-queries').value = '千川投手';
  $('#f-city').value = '北京, 深圳';
  $('#f-salary').value = '25';
  $('#search-form').dispatchEvent({ type: 'input' });
  await app.clock.flush(10);
  eq(postCount, 0, 'editing draft must not start search');
  includes($('#search-summary-pending').textContent, '尚未生效', 'draft pending hint');
  eq(summaryPairs($)['城市'], '上海', 'draft city not reflected in effective summary');

  $('#research-btn').dispatchEvent({ type: 'click' });
  await app.clock.flush(25);
  eq(postCount, 1, 'clicking research button starts exactly one new search');
  const post = app.log.filter(function (c) { return c.method === 'POST' && c.path === '/api/search/run'; })[0];
  assert(!!post, 'POST /api/search/run should be sent');
  eq(post.body.token, 'tok', 'token forwarded');
  eq(JSON.stringify(post.body.prefs.search_queries), JSON.stringify(['千川投手']), 'query payload');
  eq(JSON.stringify(post.body.prefs.city_include), JSON.stringify(['北京', '深圳']), 'city payload');
  eq(post.body.prefs.salary_floor_k, 25, 'salary payload');
  assert($('#search-form').hidden === true, 'form stays collapsed after clicking research button');
  const pairs = summaryPairs($);
  eq(pairs['搜索词'], '千川投手', 'summary follows new run query');
  eq(pairs['城市'], '北京', 'new effective summary city = first city');
  eq(pairs['月薪下限'], '≥ 25K', 'new effective summary salary');
  assert($('#search-summary-pending').hidden === true, 'pending hidden after new run started');
  includes($('#search-summary-hint').textContent, '实际生效', 'summary hint updated');
  assert(app.clock.pending().some(function (t) { return t.ms === 1600; }), 'new running round schedules polling');

  // 这一轮还在跑时「重新搜索」被锁住；先轮询到完成，表单草稿校验才能继续。
  await app.clock.advance(1600);
  assert(!app.clock.pending().some(function (t) { return t.ms === 1600; }), 'done run B has no poll timer');
  includes($('#result-items').textContent, '新搜索命中岗位', 'run B results loaded after polling');

  // invalid draft: clicking research expands the form and explains, without sending a request
  $('#f-salary').value = 'abc';
  $('#search-form').dispatchEvent({ type: 'input' });
  await app.clock.flush(10);
  includes($('#search-summary-pending').textContent, '没填对', 'pending note for invalid draft');
  $('#research-btn').dispatchEvent({ type: 'click' });
  await app.clock.flush(15);
  eq(postCount, 1, 'invalid draft must not POST');
  assert($('#search-form').hidden === false, 'form expands so user can fix invalid draft');
  assert($('#form-error').hidden === false, 'form error shown');
  includes($('#form-error').textContent, '月薪下限', 'form error explains salary field');
  assert($('#search-form-summary').hidden === true, 'summary hidden while form expanded');
  console.log('PASS research_entry');
}

async function scenarioPollBackoff() {
  const crit = baseCriteria();
  const prefs = basePrefs();
  const initialRun = makeRun('runA', { status: 'running', items: [makeJob('a1', '旧结果岗位A')], criteria: crit });
  const recoverRun = makeRun('runA', { status: 'running', items: [makeJob('a1', '旧结果岗位A'), makeJob('a1b', '第一次恢复后的岗位')], criteria: crit });
  const doneRun = makeRun('runA', { status: 'done', items: [makeJob('a9', '手动重试后岗位')], criteria: crit });
  let calls = 0;
  const app = await makeApp(async function (call) {
    if (call.path === '/api/config') return { ok: true, capture_token: 'tok' };
    if (call.path === '/api/search' && call.method === 'GET') return { ok: true, configured: true, prefs: prefs, latest: initialRun, runs: [initialRun], exclusions: [] };
    if (call.path === '/api/screening') return { ok: true, runs: [] };
    if (call.path === '/api/search/runA') {
      calls += 1;
      if (calls === 1 || calls === 2) return { status: 503, body: { ok: false, error: '后台暂时不可用' } };
      if (calls === 3) return { ok: true, run: recoverRun };
      if (calls >= 4 && calls <= 8) return { status: 503, body: { ok: false, error: '后台暂时不可用' } };
      return { ok: true, run: doneRun };
    }
    throw new Error('unexpected ' + call.method + ' ' + call.path);
  });
  const $ = app.$;
  includes($('#result-items').textContent, '旧结果岗位A', 'initial result rendered');
  eq(app.clock.pending().length, 1, 'one initial poll timer; got ' + JSON.stringify(app.clock.pending()));
  eq(app.clock.pending()[0].ms, 1600, 'initial poll delay');

  await app.clock.advance(1600);
  eq(calls, 1, 'first poll fired');
  assert($('#poll-notice').hidden === false, 'notice visible after single poll failure');
  includes($('#poll-notice-text').textContent, '暂时失败', 'single failure notice');
  includes($('#poll-notice-text').textContent, '第 1 / 5 次', 'failure count in notice');
  eq($('#poll-retry-btn').textContent, '立即重试', 'retry label during auto retry');
  includes($('#result-items').textContent, '旧结果岗位A', 'previous results retained after poll failure');
  let pend = app.clock.pending();
  eq(pend.length, 1, 'one backoff timer after first failure');
  eq(pend[0].ms, 3200, 'first backoff is 2x base');
  eq(pend[0].at, 4800, 'retry scheduled at 1600+3200');

  await app.clock.advance(3200);
  eq(calls, 2, 'second poll fired after backoff');
  includes($('#poll-notice-text').textContent, '第 2 / 5 次', 'failure count increments');
  eq(app.clock.pending()[0].ms, 6400, 'second backoff is 6400ms');

  await app.clock.advance(6400);
  eq(calls, 3, 'third poll fired after second backoff');
  assert($('#poll-notice').hidden === true, 'notice hidden after successful poll (auto recovery)');
  includes($('#result-items').textContent, '第一次恢复后的岗位', 'recovered result rendered');
  includes($('#result-items').textContent, '旧结果岗位A', 'prior item kept on recovered run');
  eq(app.clock.pending()[0].ms, 1600, 'normal poll cadence restored after success');

  await app.clock.advance(1600); // call 4 -> fail #1 of a new streak
  eq(calls, 4, 'poll 4');
  eq(app.clock.pending()[0].ms, 3200, 'streak backoff #1');
  await app.clock.advance(3200); // call 5 -> fail #2
  eq(calls, 5, 'poll 5');
  eq(app.clock.pending()[0].ms, 6400, 'streak backoff #2');
  await app.clock.advance(6400); // call 6 -> fail #3
  eq(calls, 6, 'poll 6');
  eq(app.clock.pending()[0].ms, 12800, 'streak backoff #3');
  await app.clock.advance(12800); // call 7 -> fail #4
  eq(calls, 7, 'poll 7');
  eq(app.clock.pending()[0].ms, 16000, 'backoff capped at 16000ms');
  await app.clock.advance(16000); // call 8 -> fail #5 -> stop
  eq(calls, 8, 'poll 8');
  eq(app.clock.pending().length, 0, 'auto polling stops after 5 consecutive failures');
  assert($('#poll-notice').hidden === false, 'stopped notice visible');
  includes($('#poll-notice-text').textContent, '连续失败 5 次', 'stopped notice count');
  includes($('#poll-notice-text').textContent, '已暂停自动刷新', 'stopped notice says paused');
  eq($('#poll-retry-btn').textContent, '重试读取', 'retry label after stop');
  includes($('#result-items').textContent, '第一次恢复后的岗位', 'results retained after polling stopped');

  const before = app.clock.now;
  $('#poll-retry-btn').dispatchEvent({ type: 'click' });
  await app.clock.flush(25);
  eq(calls, 9, 'manual retry issues immediate request');
  eq(app.clock.now, before, 'manual retry is immediate, no waiting for backoff');
  assert($('#poll-notice').hidden === true, 'notice hidden after manual retry success');
  includes($('#result-items').textContent, '手动重试后岗位', 'manual retry result rendered');
  eq(app.clock.pending().length, 0, 'done run has no pending poll timer');
  console.log('PASS poll_backoff');
}

async function scenarioSwitchRunStale() {
  const critA = baseCriteria();
  const critB = baseCriteria({ city: '北京', keywords: '千川投手' });
  const runA = makeRun('runA', { status: 'running', items: [makeJob('a1', '旧轮搜索岗位A')], criteria: critA });
  const runB = makeRun('runB', { status: 'done', queries: ['千川投手'], city: '北京', items: [makeJob('b1', '新轮搜索岗位B')], criteria: critB });
  const prefs = basePrefs();
  const scrA = makeScreen('scrA', 'runA', 'done', [screenItem('si-a', '旧轮AI初筛A')]);
  const scrB = makeScreen('scrB', 'runB', 'done', [screenItem('si-b', '新轮AI初筛B')]);
  const deferA = deferred();
  let runACalls = 0;
  let screenLookupCalls = 0;
  const app = await makeApp(async function (call) {
    if (call.path === '/api/config') return { ok: true, capture_token: 'tok' };
    if (call.path === '/api/search' && call.method === 'GET') return { ok: true, configured: true, prefs: prefs, latest: runA, runs: [runA, runB], exclusions: [] };
    if (call.path === '/api/search/runA') {
      runACalls += 1;
      if (runACalls === 1) return deferA.promise;
      return { ok: true, run: runA };
    }
    if (call.path === '/api/search/runB') return { ok: true, run: runB };
    if (call.path === '/api/screening' && call.method === 'GET') {
      screenLookupCalls += 1;
      if (screenLookupCalls === 1) return { ok: true, runs: [scrA] };
      return { ok: true, runs: [scrB] };
    }
    if (call.path === '/api/screening/scrA') return { ok: true, run: scrA };
    if (call.path === '/api/screening/scrB') return { ok: true, run: scrB };
    throw new Error('unexpected ' + call.method + ' ' + call.path);
  });
  const $ = app.$;
  includes($('#result-items').textContent, '旧轮搜索岗位A', 'initial run A rendered');
  assert($('#inline-screen').hidden === false, 'inline screen section shown for run A');
  includes($('#inline-screen-items').innerHTML, '旧轮AI初筛A', 'old inline screen shown');
  eq(app.clock.pending().length, 1, 'only run A poll timer pending');
  eq(app.clock.pending()[0].ms, 1600, 'run A poll timer');

  await app.clock.advance(1600); // polls run A; response hangs on deferA
  eq(runACalls, 1, 'run A poll requested');

  const bBtn = historyButton($, 'runB');
  assert(!!bBtn, 'history button for run B exists');
  bBtn.dispatchEvent({ type: 'click' });
  await app.clock.flush(30);
  includes($('#result-items').textContent, '新轮搜索岗位B', 'run B results shown after switching');
  excludes($('#result-items').textContent, '旧轮搜索岗位A', 'old run items removed after switching');
  assert($('#inline-screen').hidden === false, 'inline screen visible for run B');
  includes($('#inline-screen-items').innerHTML, '新轮AI初筛B', 'run B inline screen shown');
  excludes($('#inline-screen-items').innerHTML, '旧轮AI初筛A', 'old inline screen removed after switching');
  assert(historyButton($, 'runB').classList.contains('is-on'), 'run B history row marked active');

  deferA.resolve({ ok: true, run: runA });
  await app.clock.flush(30);
  includes($('#result-items').textContent, '新轮搜索岗位B', 'current run B stays after stale A response');
  excludes($('#result-items').textContent, '旧轮搜索岗位A', 'stale A poll does not overwrite run B');
  includes($('#inline-screen-items').innerHTML, '新轮AI初筛B', 'run B inline screen stays after stale A response');
  excludes($('#inline-screen-items').innerHTML, '旧轮AI初筛A', 'stale A response does not restore old inline screen');
  eq(app.clock.pending().length, 0, 'no timers left for done run B / stale run A');

  historyButton($, 'runB').dispatchEvent({ type: 'click' });
  await app.clock.flush(15);
  eq(app.log.filter(function (c) { return c.path === '/api/search/runB'; }).length, 1, 'clicking current run is a no-op');
  console.log('PASS switch_run_stale');
}

async function scenarioNewSearchClearsOldScreen() {
  const critA = baseCriteria();
  const prefs = basePrefs();
  const runA = makeRun('runA', { status: 'done', items: [makeJob('a1', '旧轮搜索岗位A')], criteria: critA });
  const scrA = makeScreen('scrA', 'runA', 'running', [screenItem('si-a', '旧轮AI初筛A')]);
  const deferOldScreen = deferred();
  const deferPost = deferred();
  let scrACalls = 0;
  let lookupCalls = 0;
  let runC = null;
  const app = await makeApp(async function (call) {
    if (call.path === '/api/config') return { ok: true, capture_token: 'tok' };
    if (call.path === '/api/search' && call.method === 'GET') return { ok: true, configured: true, prefs: prefs, latest: runA, runs: [runA], exclusions: [] };
    if (call.path === '/api/search/runC') return { ok: true, run: runC };
    if (call.path === '/api/search/run' && call.method === 'POST') {
      const p = call.body.prefs || {};
      runC = makeRun('runC', {
        status: 'running',
        criteria: baseCriteria({ keywords: (p.search_queries || []).join(' '), city: (p.city_include && p.city_include[0]) || '' }),
        queries: p.search_queries || [],
      });
      return deferPost.promise;
    }
    if (call.path === '/api/screening' && call.method === 'GET') {
      lookupCalls += 1;
      if (lookupCalls === 1) return { ok: true, runs: [scrA] };
      return { ok: true, runs: [] };
    }
    if (call.path === '/api/screening/scrA') {
      scrACalls += 1;
      if (scrACalls === 1) return { ok: true, run: scrA };
      return deferOldScreen.promise;
    }
    throw new Error('unexpected ' + call.method + ' ' + call.path);
  });
  const $ = app.$;
  includes($('#inline-screen-items').innerHTML, '旧轮AI初筛A', 'old screen running');
  eq(app.clock.pending().map(function (t) { return t.ms; }).join(','), '1400', 'only screen poll timer for running screen');
  await app.clock.advance(1400);
  eq(scrACalls, 2, 'screen poll requested and hanging');

  $('#research-btn').dispatchEvent({ type: 'click' });
  await app.clock.flush(15);
  eq(app.log.filter(function (c) { return c.path === '/api/search/run'; }).length, 1, 'new search POST sent');
  assert($('#inline-screen').hidden === true, 'old inline screen hidden immediately after new search starts');
  eq($('#inline-screen-items').innerHTML, '', 'old inline items cleared immediately');

  deferPost.resolve({ ok: true, run: runC });
  await app.clock.flush(30);
  excludes($('#result-items').textContent, '旧轮搜索岗位A', 'old search results gone after new round starts');
  excludes($('#result-items').textContent, '旧轮AI初筛A', 'old inline title not in result area');
  assert($('#inline-screen').hidden === true, 'inline screen stays hidden when new round has no screening yet');

  deferOldScreen.resolve({ ok: true, run: scrA });
  await app.clock.flush(30);
  assert($('#inline-screen').hidden === true, 'stale old screen response ignored after new search');
  eq($('#inline-screen-items').innerHTML, '', 'stale old screen items not rendered');
  const pend = app.clock.pending();
  assert(!pend.some(function (t) { return t.ms === 1400 || t.ms === 2800; }), 'old screen poll timers cleared; got ' + JSON.stringify(pend));
  eq(app.log.filter(function (c) { return c.path === '/api/screening/scrA'; }).length, 2, 'no further old screen requests');
  console.log('PASS new_search_clears_old_screen');
}

async function scenarioInlineScreenBackoff() {
  const crit = baseCriteria();
  const prefs = basePrefs();
  const runA = makeRun('runA', { status: 'done', items: [makeJob('a1', '搜索岗位A')], criteria: crit });
  const scrRunning = makeScreen('scrA', 'runA', 'running', [screenItem('si-a', '初筛岗位A')]);
  const scrDone = makeScreen('scrA', 'runA', 'done', [screenItem('si-b', '重试后的初筛岗位')]);
  let calls = 0;
  const app = await makeApp(async function (call) {
    if (call.path === '/api/config') return { ok: true, capture_token: 'tok' };
    if (call.path === '/api/search' && call.method === 'GET') return { ok: true, configured: true, prefs: prefs, latest: runA, runs: [runA], exclusions: [] };
    if (call.path === '/api/screening') return { ok: true, runs: [scrRunning] };
    if (call.path === '/api/screening/scrA') {
      calls += 1;
      if (calls === 1) return { ok: true, run: scrRunning };
      if (calls >= 2 && calls <= 6) return { status: 503, body: { ok: false, error: '初筛后台忙' } };
      return { ok: true, run: scrDone };
    }
    throw new Error('unexpected ' + call.method + ' ' + call.path);
  });
  const $ = app.$;
  includes($('#inline-screen-items').innerHTML, '初筛岗位A', 'initial screen item');
  eq(app.clock.pending().length, 1, 'only inline screen poll pending');
  eq(app.clock.pending()[0].ms, 1400, 'screen poll base 1400ms');

  await app.clock.advance(1400);
  eq(calls, 2, 'first screen poll');
  assert($('#inline-screen-notice').hidden === false, 'screen notice visible after one failure');
  includes($('#inline-screen-notice-text').textContent, '暂时失败', 'screen failure notice');
  includes($('#inline-screen-notice-text').textContent, '第 1 / 5 次', 'screen failure count 1');
  eq($('#inline-screen-retry-btn').textContent, '立即重试', 'screen retry label auto');
  includes($('#inline-screen-items').innerHTML, '初筛岗位A', 'old screen still shown on failure');
  eq(app.clock.pending()[0].ms, 2800, 'screen backoff 2x base');

  await app.clock.advance(2800);
  eq(calls, 3, 'second screen poll');
  includes($('#inline-screen-notice-text').textContent, '第 2 / 5 次', 'screen failure count 2');
  eq(app.clock.pending()[0].ms, 5600, 'screen backoff 4x base');

  await app.clock.advance(5600);
  eq(calls, 4, 'third screen poll');
  includes($('#inline-screen-notice-text').textContent, '第 3 / 5 次', 'screen failure count 3');
  eq(app.clock.pending()[0].ms, 11200, 'screen backoff 8x base');

  await app.clock.advance(11200);
  eq(calls, 5, 'fourth screen poll');
  includes($('#inline-screen-notice-text').textContent, '第 4 / 5 次', 'screen failure count 4');
  eq(app.clock.pending()[0].ms, 20000, 'screen backoff capped at 20000ms');

  await app.clock.advance(20000);
  eq(calls, 6, 'fifth screen poll');
  assert($('#inline-screen-notice').hidden === false, 'stopped notice visible');
  includes($('#inline-screen-notice-text').textContent, '连续失败 5 次', 'screen stopped count');
  includes($('#inline-screen-notice-text').textContent, '已暂停自动刷新', 'screen stopped text');
  eq($('#inline-screen-retry-btn').textContent, '重试读取', 'screen retry label stopped');
  eq(app.clock.pending().length, 0, 'screen auto polling stopped');
  includes($('#inline-screen-items').innerHTML, '初筛岗位A', 'old screen kept after stop');

  const before = app.clock.now;
  $('#inline-screen-retry-btn').dispatchEvent({ type: 'click' });
  await app.clock.flush(30);
  eq(calls, 7, 'manual screen retry immediate request');
  eq(app.clock.now, before, 'manual screen retry is immediate');
  assert($('#inline-screen-notice').hidden === true, 'notice hidden after screen retry success');
  includes($('#inline-screen-items').innerHTML, '重试后的初筛岗位', 'screen retried result shown');
  eq($('#inline-screen-status').textContent, '已完成', 'status done after retry');
  eq(app.clock.pending().length, 0, 'done screen has no timer');
  console.log('PASS inline_screen_backoff');
}


async function scenarioInitialLoadSwitchRace() {
  const critA = baseCriteria();
  const critB = baseCriteria({ city: '北京', keywords: '千川投手' });
  const prefs = basePrefs();
  const runA = makeRun('runA', { status: 'running', items: [makeJob('a1', '旧轮岗位A')], criteria: critA });
  // 真实 GET /api/search 的 latest 只带摘要，不带 items/criteria。
  const summaryA = Object.assign({}, runA);
  delete summaryA.items;
  delete summaryA.criteria;
  const runB = makeRun('runB', { status: 'done', queries: ['千川投手'], city: '北京', items: [makeJob('b1', '新轮岗位B')], criteria: critB });
  const scrA = makeScreen('scrA', 'runA', 'done', [screenItem('si-a', '旧轮AI初筛A')]);
  const scrB = makeScreen('scrB', 'runB', 'done', [screenItem('si-b', '新轮AI初筛B')]);
  const deferA = deferred();
  let runACalls = 0;
  let screenLookupCalls = 0;
  const app = await makeApp(async function (call) {
    if (call.path === '/api/config') return { ok: true, capture_token: 'tok' };
    if (call.path === '/api/search' && call.method === 'GET') return { ok: true, configured: true, prefs: prefs, latest: summaryA, runs: [summaryA, runB], exclusions: [] };
    if (call.path === '/api/search/runA') { runACalls += 1; return deferA.promise; }
    if (call.path === '/api/search/runB') return { ok: true, run: runB };
    if (call.path === '/api/screening' && call.method === 'GET') {
      screenLookupCalls += 1;
      return { ok: true, runs: [scrA, scrB] };
    }
    if (call.path === '/api/screening/scrA') return { ok: true, run: scrA };
    if (call.path === '/api/screening/scrB') return { ok: true, run: scrB };
    throw new Error('unexpected ' + call.method + ' ' + call.path);
  });
  const $ = app.$;
  eq(runACalls, 1, 'initial summary without criteria loads full run detail');
  eq(screenLookupCalls, 0, 'no inline screen lookup until initial detail resolves');
  eq($('#result-empty-title').textContent, '正在读取这一轮的岗位列表…', 'initial detail loading state');
  excludes($('#result-empty-title').textContent, '没有抓到岗位', 'loading is not reported as no jobs');

  const bBtn = historyButton($, 'runB');
  assert(!!bBtn, 'history button for run B exists');
  bBtn.dispatchEvent({ type: 'click' });
  await app.clock.flush(30);
  includes($('#result-items').textContent, '新轮岗位B', 'run B results shown while initial A detail is pending');
  includes($('#inline-screen-items').innerHTML, '新轮AI初筛B', 'run B inline screen shown');
  eq(screenLookupCalls, 1, 'screen lookup for run B');

  // 初始 A 的详情响应迟到：旧续体不能折叠表单或清掉已经切过去的 B 初筛。
  deferA.resolve({ ok: true, run: runA });
  await app.clock.flush(30);
  includes($('#result-items').textContent, '新轮岗位B', 'late A detail does not overwrite B results');
  excludes($('#result-items').textContent, '旧轮岗位A', 'late A detail is not rendered');
  includes($('#inline-screen-items').innerHTML, '新轮AI初筛B', 'late A continuation keeps B inline screen');
  excludes($('#inline-screen-items').innerHTML, '旧轮AI初筛A', 'late A continuation does not replace B screen');
  eq(screenLookupCalls, 1, 'late A continuation does not restart screen lookup');
  eq(app.log.filter(function (c) { return c.path === '/api/screening/scrA'; }).length, 0, 'stale A screen is never requested');
  assert(historyButton($, 'runB').classList.contains('is-on'), 'history still highlights run B');
  eq(app.clock.pending().length, 0, 'done B has no timers; stale A continuation adds none');
  includes($('#inline-screen-items').innerHTML, '新轮AI初筛B', 'run B screen remains visible at end');
  console.log('PASS initial_load_switch_race');
}

async function scenarioRunningLocksSearch() {
  const critA = baseCriteria();
  const critB = baseCriteria({ city: '北京', keywords: '千川投手' });
  const prefs = basePrefs();
  const runA = makeRun('runA', { status: 'running', items: [makeJob('a1', '当前轮岗位A')], criteria: critA });
  const doneA = makeRun('runA', { status: 'done', items: [makeJob('a1', '当前轮岗位A')], criteria: critA });
  const runB = makeRun('runB', { status: 'done', queries: ['千川投手'], city: '北京', items: [makeJob('b1', '历史轮岗位B')], criteria: critB });
  let runACalls = 0;
  let searchPosts = 0;
  const app = await makeApp(async function (call) {
    if (call.path === '/api/config') return { ok: true, capture_token: 'tok' };
    if (call.path === '/api/search' && call.method === 'GET') return { ok: true, configured: true, prefs: prefs, latest: runA, runs: [runA, runB], exclusions: [] };
    if (call.path === '/api/search/runA') {
      runACalls += 1;
      return { ok: true, run: runACalls === 1 ? runA : doneA };
    }
    if (call.path === '/api/search/runB') return { ok: true, run: runB };
    if (call.path === '/api/search/run' && call.method === 'POST') {
      searchPosts += 1;
      return { ok: true, run: makeRun('runNew', { status: 'running' }) };
    }
    if (call.path === '/api/screening') return { ok: true, runs: [] };
    throw new Error('unexpected ' + call.method + ' ' + call.path);
  });
  const $ = app.$;
  includes($('#result-items').textContent, '当前轮岗位A', 'initial running results shown');
  eq($('#start-search-btn').disabled, true, 'start search disabled while a round is running');
  eq($('#research-btn').disabled, true, 'research button disabled while a round is running');
  eq($('#start-search-btn').textContent, '有轮次还在找岗位…', 'start label explains lock');
  eq($('#research-btn').textContent, '当前轮还在找岗位…', 'research label explains current-round lock');
  assert($('#search-running-hint').hidden === false, 'running lock hint visible');
  includes($('#search-running-hint').textContent, '还在找岗位', 'hint explains why locked');
  includes($('#search-running-hint').textContent, '完成', 'hint explains when unlock');
  eq(app.clock.pending().map(function (t) { return t.ms; }).join(','), '1600', 'only initial poll timer');

  $('#research-btn').dispatchEvent({ type: 'click' });
  await app.clock.flush(20);
  eq(searchPosts, 0, 'programmatic research click is blocked while running');
  $('#search-form').dispatchEvent({ type: 'submit' });
  await app.clock.flush(20);
  eq(searchPosts, 0, 'form submit cannot bypass the disabled start button');
  assert(app.clock.pending().some(function (t) { return t.ms === 1600; }), 'poll timer still scheduled after blocked attempts');

  historyButton($, 'runB').dispatchEvent({ type: 'click' });
  await app.clock.flush(30);
  includes($('#result-items').textContent, '历史轮岗位B', 'done history is still viewable while another round runs');
  eq($('#start-search-btn').disabled, true, 'start stays disabled on done history when another round is running');
  eq($('#research-btn').disabled, true, 'research stays disabled on done history when another round is running');
  eq($('#start-search-btn').textContent, '有轮次还在找岗位…', 'start label on done history');
  eq($('#research-btn').textContent, '有轮次还在找岗位…', 'research label on done history');
  includes($('#search-running-hint').textContent, '还有一轮找岗位', 'hint says another round is running');
  eq(searchPosts, 0, 'still no new search POST');
  assert(!app.clock.pending().some(function (t) { return t.ms === 1600; }), 'switching to done B stops A poll timer');

  $('#research-btn').dispatchEvent({ type: 'click' });
  await app.clock.flush(20);
  eq(searchPosts, 0, 'research click on done history still blocked while another round runs');

  historyButton($, 'runA').dispatchEvent({ type: 'click' });
  await app.clock.flush(30);
  eq(runACalls, 1, 'switching back to running A reloads it');
  assert(app.clock.pending().some(function (t) { return t.ms === 1600; }), 'poll timer resumed for running A');
  includes($('#search-running-hint').textContent, '这一轮还在找岗位', 'current running hint');
  eq($('#start-search-btn').disabled, true, 'still locked while A runs');

  await app.clock.advance(1600);
  eq(runACalls, 2, 'poll fetched run A');
  includes($('#result-items').textContent, '当前轮岗位A', 'A results after done');
  eq($('#start-search-btn').disabled, false, 'start enabled after round completes');
  eq($('#research-btn').disabled, false, 'research enabled after round completes');
  eq($('#start-search-btn').textContent, '开始找岗位', 'start label restored');
  eq($('#research-btn').textContent, '重新搜索', 'research label restored');
  assert($('#search-running-hint').hidden === true, 'lock hint hidden after round completes');
  assert(!app.clock.pending().some(function (t) { return t.ms === 1600; }), 'poll timer cleared after done');
  console.log('PASS running_locks_search');
}

async function scenarioInitialDetailFailureDone() {
  const prefs = basePrefs();
  const summary = makeRun('runDone', { status: 'done' });
  delete summary.items;
  delete summary.criteria;
  const full = makeRun('runDone', { status: 'done', items: [makeJob('d1', '详情恢复后的岗位')], criteria: baseCriteria() });
  let detailCalls = 0;
  const app = await makeApp(async function (call) {
    if (call.path === '/api/config') return { ok: true, capture_token: 'tok' };
    if (call.path === '/api/search' && call.method === 'GET') return { ok: true, configured: true, prefs: prefs, latest: summary, runs: [summary], exclusions: [] };
    if (call.path === '/api/search/runDone') {
      detailCalls += 1;
      if (detailCalls === 1) return { status: 503, body: { ok: false, error: '详情暂时读不到' } };
      return { ok: true, run: full };
    }
    if (call.path === '/api/screening') return { ok: true, runs: [] };
    throw new Error('unexpected ' + call.method + ' ' + call.path);
  });
  const $ = app.$;
  eq(detailCalls, 1, 'initial detail read attempted');
  assert($('#result-empty').hidden === false, 'result empty state visible when detail failed');
  eq($('#result-empty-title').textContent, '这一轮结果还没读到', 'failed detail is not reported as no jobs');
  excludes($('#result-empty-title').textContent, '没有抓到岗位', 'do not claim no jobs when detail was never read');
  includes($('#result-empty-text').textContent, '读取这一轮记录失败', 'empty text explains failed read');
  assert($('#poll-notice').hidden === false, 'failure notice visible');
  includes($('#poll-notice-text').textContent, '读取这一轮记录失败', 'notice explains read failure');
  includes($('#poll-notice-text').textContent, '暂时还没读到这一轮的岗位结果', 'notice does not claim an earlier result exists');
  excludes($('#poll-notice-text').textContent, '上次成功读到的结果', 'no nonexistent last-good result mention');
  eq($('#poll-retry-btn').textContent, '重试读取', 'explicit retry label');
  eq($('#search-form-summary').hidden, false, 'summary remains available after failed initial detail');
  includes($('#search-summary-hint').textContent, '还没读到', 'summary hint admits criteria not loaded yet');
  excludes($('#search-summary-hint').textContent, '正在读取', 'summary hint stops saying loading after failure');
  eq(app.clock.pending().length, 0, 'done run with failed initial detail does not poll');

  $('#poll-retry-btn').dispatchEvent({ type: 'click' });
  await app.clock.flush(30);
  eq(detailCalls, 2, 'retry re-reads run detail');
  includes($('#result-items').textContent, '详情恢复后的岗位', 'retry renders recovered jobs');
  assert($('#result-empty').hidden === true, 'empty state hidden after recovery');
  assert($('#poll-notice').hidden === true, 'notice hidden after recovery');
  includes($('#search-summary-hint').textContent, '实际生效', 'summary hint shows real criteria');
  eq($('#search-summary-list').hidden, false, 'summary list shown after recovery');
  eq(app.clock.pending().length, 0, 'recovered done run has no timers');
  console.log('PASS initial_detail_failure_done');
}

async function scenarioInitialDetailFailureRunning() {
  const prefs = basePrefs();
  const summary = makeRun('runR', { status: 'running' });
  delete summary.items;
  delete summary.criteria;
  const partial = makeRun('runR', { status: 'running', items: [makeJob('r1', '恢复读到的岗位')], criteria: baseCriteria() });
  const done = makeRun('runR', { status: 'done', items: [makeJob('r1', '恢复读到的岗位')], criteria: baseCriteria() });
  let detailCalls = 0;
  let screenLookups = 0;
  const app = await makeApp(async function (call) {
    if (call.path === '/api/config') return { ok: true, capture_token: 'tok' };
    if (call.path === '/api/search' && call.method === 'GET') return { ok: true, configured: true, prefs: prefs, latest: summary, runs: [summary], exclusions: [] };
    if (call.path === '/api/search/runR') {
      detailCalls += 1;
      if (detailCalls === 1) return { status: 503, body: { ok: false, error: '第一次读详情失败' } };
      if (detailCalls === 2) return { ok: true, run: partial };
      return { ok: true, run: done };
    }
    if (call.path === '/api/screening') { screenLookups += 1; return { ok: true, runs: [] }; }
    throw new Error('unexpected ' + call.method + ' ' + call.path);
  });
  const $ = app.$;
  eq(detailCalls, 1, 'initial detail read attempted');
  eq($('#result-empty-title').textContent, '这一轮结果还没读到', 'initial running detail failure is not shown as no jobs');
  includes($('#result-empty-text').textContent, '正在自动重试', 'empty text explains auto retry');
  includes($('#result-empty-text').textContent, '第 1 / 5 次', 'empty text has failure count');
  assert($('#poll-notice').hidden === false, 'running detail failure notice visible');
  includes($('#poll-notice-text').textContent, '正在自动重试', 'running detail failure auto retry notice');
  includes($('#poll-notice-text').textContent, '暂时还没读到', 'notice admits no result loaded yet');
  excludes($('#poll-notice-text').textContent, '上次成功读到的结果', 'no nonexistent previous result claimed');
  eq($('#poll-retry-btn').textContent, '立即重试', 'auto retry notice button label');
  includes($('#search-summary-hint').textContent, '还没读到', 'summary hint admits detail not loaded');
  excludes($('#search-summary-hint').textContent, '正在读取', 'summary hint not stuck on loading');
  eq(app.clock.pending().map(function (t) { return t.ms; }).join(','), '3200', 'first poll failure backs off 2x base');

  await app.clock.advance(3200);
  eq(detailCalls, 2, 'initial detail automatically retried');
  includes($('#result-items').textContent, '恢复读到的岗位', 'automatic retry renders recovered running items');
  assert($('#poll-notice').hidden === true, 'notice hidden after successful auto retry');
  assert($('#result-empty').hidden === true, 'empty state hidden after recovered detail');
  includes($('#search-summary-hint').textContent, '实际生效', 'summary shows criteria after detail recovers');
  eq(app.clock.pending().map(function (t) { return t.ms; }).join(','), '1600', 'running run resumes normal poll after recovery');
  eq($('#start-search-btn').disabled, true, 'still locked while recovered round is running');
  includes($('#search-running-hint').textContent, '这一轮还在找岗位', 'running hint restored after recovery');

  await app.clock.advance(1600);
  eq(detailCalls, 3, 'poll fetched run R after detail recovered');
  eq($('#start-search-btn').disabled, false, 'start enabled after round finishes');
  eq($('#research-btn').disabled, false, 'research enabled after round finishes');
  assert($('#search-running-hint').hidden === true, 'running hint hidden after finish');
  eq(app.clock.pending().length, 0, 'finished run has no timers');
  eq(screenLookups, 1, 'inline screen lookup ran once for this run');
  console.log('PASS initial_detail_failure_running');
}

async function scenarioOldRunMissingCriteria() {
  const prefs = basePrefs();
  const oldRun = makeRun('runOld', { status: 'done', items: [makeJob('o1', '旧轮岗位')] });
  delete oldRun.criteria;
  let detailCalls = 0;
  const app = await makeApp(async function (call) {
    if (call.path === '/api/config') return { ok: true, capture_token: 'tok' };
    if (call.path === '/api/search' && call.method === 'GET') return { ok: true, configured: true, prefs: prefs, latest: oldRun, runs: [oldRun], exclusions: [] };
    if (call.path === '/api/search/runOld') { detailCalls += 1; return { ok: true, run: oldRun }; }
    if (call.path === '/api/screening') return { ok: true, runs: [] };
    throw new Error('unexpected ' + call.method + ' ' + call.path);
  });
  const $ = app.$;
  eq(detailCalls, 1, 'old run without criteria still loads its detail once');
  includes($('#result-items').textContent, '旧轮岗位', 'old run results still visible');
  assert($('#result-empty').hidden === true, 'old run not shown as empty');
  assert($('#search-form-summary').hidden === false, 'summary shown for old run');
  includes($('#search-summary-hint').textContent, '没有保存', 'old run explains criteria were not saved');
  includes($('#search-summary-hint').textContent, '较旧', 'old run hint mentions older record');
  excludes($('#search-summary-hint').textContent, '正在读取', 'old run does not stay on loading hint');
  assert($('#search-summary-list').hidden === true, 'no fake criteria rows for old run');
  assert($('#search-summary-pending').hidden === true, 'no pending-diff note for old run');
  assert($('#poll-notice').hidden === true, 'old run needs no retry notice');
  eq(app.clock.pending().length, 0, 'old run has no timers');
  console.log('PASS old_run_missing_criteria');
}

async function scenarioManualRejectedPick() {
  const crit = baseCriteria();
  const rejected = Object.assign(makeJob('r1', '未通过岗位R'), {
    match: false,
    reasons: ['月薪上限 12K 低于月薪下限 13K', '福利未全部满足，缺少：双休'],
  });
  const manual = Object.assign(makeJob('h1', '已标不合适H'), {
    match: false, manual_excluded: true,
    manual_exclude_reason: '不想去',
    reasons: ['已手动标为不合适'],
  });
  const initialRun = makeRun('runM', {
    status: 'done', queries: ['抖音运营'], city: '上海',
    items: [rejected, manual], criteria: crit,
  });
  let currentRun = initialRun;
  let importCalls = 0, screenCalls = 0;
  let importBody = null, screenBody = null;
  const app = await makeApp(async function (call) {
    if (call.path === '/api/config') return { ok: true, capture_token: 'tok' };
    if (call.path === '/api/search' && call.method === 'GET') {
      return { ok: true, configured: true, prefs: basePrefs(), latest: initialRun,
        runs: [initialRun], exclusions: [] };
    }
    if (call.path === '/api/search/runM' && call.method === 'GET') {
      return { ok: true, run: currentRun };
    }
    if (call.path === '/api/screening' && call.method === 'GET') return { ok: true, runs: [] };
    if (call.path === '/api/search/import' && call.method === 'POST') {
      importCalls += 1;
      importBody = call.body;
      const next = JSON.parse(JSON.stringify(currentRun));
      next.items[0].job_id = 'job-r1';
      currentRun = next;
      return { ok: true, imported: 1, existed: 0, run: next };
    }
    if (call.path === '/api/search/screen' && call.method === 'POST') {
      screenCalls += 1;
      screenBody = call.body;
      return { ok: true, run: makeScreen('scrM', 'runM', 'running', []) };
    }
    if (call.path === '/api/screening/scrM' && call.method === 'GET') {
      return { ok: true, run: makeScreen('scrM', 'runM', 'done', [screenItem('si-r1', '初筛未通过R')]) };
    }
    throw new Error('unexpected request ' + call.method + ' ' + call.path);
  });
  const $ = app.$;

  // 这一轮没有命中；未通过 R1 仍可在「不合适记录」详情里直接勾选，批量区也必须可见。
  assert($('#result-batch').hidden === false, 'batch actions visible when there are rejected items');
  assert($('#import-btn').disabled === true, 'import disabled until a checkbox is selected');
  includes($('#result-empty-text').textContent, '全部抓取', 'empty state points to all-results view');
  includes($('#rejected-items').textContent, '未通过岗位R', 'rejected item shown in excluded details');
  excludes($('#result-items').textContent, '已标不合适H', 'manual excluded item is not listed for import');
  const rejectedCb = $('#rejected-items').querySelector('input[data-pick]');
  assert(rejectedCb && rejectedCb.dataset.pick === 'r1', 'rejected item has a checkbox');
  assert(rejectedCb.getAttribute('aria-label').indexOf('未通过，可手动入库') >= 0,
    'rejected checkbox explains manual selection to assistive tech');

  rejectedCb.checked = true;
  rejectedCb.dispatchEvent({ type: 'change' });
  await app.clock.flush(10);
  eq($('#selected-count').textContent, '已选 1 条（含未通过 1 条）', 'selection count names rejected item');
  eq($('#import-btn').disabled, false, 'import enabled after selecting rejected item');
  eq($('#screen-btn').disabled, false, 'screen enabled after selecting rejected item');

  // 切到「全部抓取」后仍保持选择，且该条可直接勾选。
  $('#filter-all-btn').dispatchEvent({ type: 'click' });
  await app.clock.flush(10);
  includes($('#result-items').textContent, '未通过岗位R', 'all-results view shows rejected item');
  const allCb = $('#result-items').querySelector('input[data-pick]');
  assert(allCb && allCb.dataset.pick === 'r1' && allCb.checked === true,
    'selection survives switching to all-results view');

  // 导入所选：发送的就是未通过岗位 id；成功后显示新增回执。
  $('#import-btn').dispatchEvent({ type: 'click' });
  await app.clock.flush(30);
  eq(importCalls, 1, 'one import POST');
  eq(JSON.stringify(importBody.ids), JSON.stringify(['r1']), 'import payload includes rejected id');
  eq(importBody.token, 'tok', 'import token forwarded');
  includes($('#import-success-text').textContent, '导入 1 条（新增 1，已存在 0）', 'import receipt');

  // 未通过岗位也能交给 AI 初筛，成功后内联显示初筛记录。
  $('#screen-btn').dispatchEvent({ type: 'click' });
  await app.clock.flush(40);
  eq(screenCalls, 1, 'one screening POST');
  eq(JSON.stringify(screenBody.ids), JSON.stringify(['r1']), 'screening payload includes rejected id');
  includes($('#screen-success-text').textContent, '已把选中的 1 条岗位交给 AI 初筛', 'screening receipt');
  includes($('#inline-screen-items').innerHTML, '初筛未通过R', 'inline screening result shown');
  console.log('PASS manual_rejected_pick');
}

async function scenarioSwitchFailureRecoverable() {
  const critA = baseCriteria();
  const critB = baseCriteria({ city: '北京', keywords: '千川投手' });
  const runA = makeRun('runA', { status: 'running', items: [makeJob('a1', '当前轮岗位A')], criteria: critA });
  const runB = makeRun('runB', { status: 'done', queries: ['千川投手'], city: '北京', items: [makeJob('b1', '目标轮岗位B')], criteria: critB });
  const prefs = basePrefs();
  const scrA = makeScreen('scrA', 'runA', 'done', [screenItem('si-a', '当前轮AI初筛A')]);
  const scrB = makeScreen('scrB', 'runB', 'done', [screenItem('si-b', '目标轮AI初筛B')]);
  let runBCalls = 0;
  let runACalls = 0;
  const app = await makeApp(async function (call) {
    if (call.path === '/api/config') return { ok: true, capture_token: 'tok' };
    if (call.path === '/api/search' && call.method === 'GET') return { ok: true, configured: true, prefs: prefs, latest: runA, runs: [runA, runB], exclusions: [] };
    if (call.path === '/api/search/runA') { runACalls += 1; return { ok: true, run: runA }; }
    if (call.path === '/api/search/runB') {
      runBCalls += 1;
      if (runBCalls <= 2) return { status: 503, body: { ok: false, error: '读取记录暂时失败' } };
      return { ok: true, run: runB };
    }
    if (call.path === '/api/screening' && call.method === 'GET') return { ok: true, runs: [scrA, scrB] };
    if (call.path === '/api/screening/scrA') return { ok: true, run: scrA };
    if (call.path === '/api/screening/scrB') return { ok: true, run: scrB };
    throw new Error('unexpected ' + call.method + ' ' + call.path);
  });
  const $ = app.$;
  includes($('#result-items').textContent, '当前轮岗位A', 'initial run A rendered');
  includes($('#inline-screen-items').innerHTML, '当前轮AI初筛A', 'initial screen A shown');
  eq(app.clock.pending().length, 1, 'initial poll timer only');

  historyButton($, 'runB').dispatchEvent({ type: 'click' });
  await app.clock.flush(30);
  eq(runBCalls, 1, 'switch to B attempted');
  includes($('#result-items').textContent, '当前轮岗位A', 'previous results retained when switching fails');
  assert($('#inline-screen').hidden === true, 'previous screen is not left hanging around after failed switch');
  assert($('#poll-notice').hidden === false, 'load failure notice shown');
  includes($('#poll-notice-text').textContent, '读取这一轮记录失败', 'load failure notice text');
  eq($('#poll-retry-btn').textContent, '重试读取', 'load failure retry label');
  includes($('#poll-notice-text').textContent, '当前显示的上一轮还在进行中', 'failed switch notice explains the previous round is still running');
  includes($('#poll-notice-text').textContent, '自动刷新已暂停', 'failed switch notice says polling is paused');
  includes($('#poll-notice-text').textContent, '点当前这一轮', 'failed switch notice explains how to resume polling');
  includes($('#search-running-hint').textContent, '切换失败后自动刷新已暂停', 'running hint explains paused refresh after failed switch');
  eq(app.clock.pending().length, 0, 'failed switch must not leave old poll timer running');
  assert(historyButton($, 'runA').classList.contains('is-on'), 'history still highlights the displayed round A');

  // Clicking the currently displayed round again must recover it after the failed switch.
  historyButton($, 'runA').dispatchEvent({ type: 'click' });
  await app.clock.flush(30);
  eq(runACalls, 1, 'clicking the displayed round reloads it after failure');
  assert($('#poll-notice').hidden === true, 'notice hidden after restoring round A');
  includes($('#inline-screen-items').innerHTML, '当前轮AI初筛A', 'screen A restored');
  eq(app.clock.pending().length, 1, 'poll for running round A resumed');
  eq(app.clock.pending()[0].ms, 1600, 'poll delay restored');
  includes($('#result-items').textContent, '当前轮岗位A', 'run A still displayed');

  // Switch to B again: still failing; use the explicit retry button to load B.
  historyButton($, 'runB').dispatchEvent({ type: 'click' });
  await app.clock.flush(30);
  eq(runBCalls, 2, 'second switch attempt');
  assert($('#poll-notice').hidden === false, 'notice after second failed switch');
  eq(app.clock.pending().length, 0, 'old poll timer cleared again');
  assert($('#inline-screen').hidden === true, 'old screen hidden again');

  const before = app.clock.now;
  $('#poll-retry-btn').dispatchEvent({ type: 'click' });
  await app.clock.flush(30);
  eq(runBCalls, 3, 'retry button reloads target round B immediately');
  eq(app.clock.now, before, 'retry is immediate, no backoff wait');
  assert($('#poll-notice').hidden === true, 'notice hidden after B loads');
  includes($('#result-items').textContent, '目标轮岗位B', 'run B rendered after retry');
  excludes($('#result-items').textContent, '当前轮岗位A', 'run A results replaced after retry');
  includes($('#inline-screen-items').innerHTML, '目标轮AI初筛B', 'run B screen shown after retry');
  excludes($('#inline-screen-items').innerHTML, '当前轮AI初筛A', 'run A screen not shown after retry');
  assert(historyButton($, 'runB').classList.contains('is-on'), 'history highlights run B');
  eq(app.clock.pending().length, 0, 'done run B has no pending timers');
  console.log('PASS switch_failure_recoverable');
}

async function scenarioInlineScreenDoneRetry() {
  const crit = baseCriteria();
  const prefs = basePrefs();
  const runD = makeRun('runD', { status: 'done', items: [makeJob('d1', '搜索岗位D')], criteria: crit });
  const scrD1 = makeScreen('scrD', 'runD', 'done', [screenItem('si-d1', '旧初筛岗位D')]);
  const scrD2 = makeScreen('scrD', 'runD', 'done', [screenItem('si-d2', '重读后的初筛岗位D')]);
  let calls = 0;
  const app = await makeApp(async function (call) {
    if (call.path === '/api/config') return { ok: true, capture_token: 'tok' };
    if (call.path === '/api/search' && call.method === 'GET') return { ok: true, configured: true, prefs: prefs, latest: runD, runs: [runD], exclusions: [] };
    if (call.path === '/api/screening') return { ok: true, runs: [scrD1] };
    if (call.path === '/api/screening/scrD') {
      calls += 1;
      if (calls === 1) return { status: 503, body: { ok: false, error: '初筛后台忙' } };
      return { ok: true, run: scrD2 };
    }
    throw new Error('unexpected ' + call.method + ' ' + call.path);
  });
  const $ = app.$;
  eq(calls, 1, 'initial read of done screen attempted');
  assert($('#inline-screen').hidden === false, 'inline screen section visible with recovery notice');
  includes($('#inline-screen-notice-text').textContent, '正在自动重试', 'done screen read failure shows auto-retry notice');
  includes($('#inline-screen-notice-text').textContent, '第 1 / 5 次', 'done screen read failure count 1');
  eq($('#inline-screen-retry-btn').textContent, '立即重试', 'done screen auto retry label');
  eq(app.clock.pending().length, 1, 'done screen failure still schedules a retry');
  eq(app.clock.pending()[0].ms, 2800, 'done screen failure backoff 2x base');
  await app.clock.advance(2800);
  eq(calls, 2, 'done screen automatically retried');
  assert($('#inline-screen-notice').hidden === true, 'notice hidden after done screen retry');
  includes($('#inline-screen-items').innerHTML, '重读后的初筛岗位D', 'refreshed done screen items shown');
  eq(app.clock.pending().length, 0, 'done screen has no further timer after retry');
  console.log('PASS inline_screen_done_retry');
}

const scenarios = {
  summary_effective: scenarioSummaryEffective,
  research_entry: scenarioResearchEntry,
  poll_backoff: scenarioPollBackoff,
  switch_run_stale: scenarioSwitchRunStale,
  new_search_clears_old_screen: scenarioNewSearchClearsOldScreen,
  inline_screen_backoff: scenarioInlineScreenBackoff,
  switch_failure_recoverable: scenarioSwitchFailureRecoverable,
  inline_screen_done_retry: scenarioInlineScreenDoneRetry,
  initial_load_switch_race: scenarioInitialLoadSwitchRace,
  running_locks_search: scenarioRunningLocksSearch,
  initial_detail_failure_done: scenarioInitialDetailFailureDone,
  initial_detail_failure_running: scenarioInitialDetailFailureRunning,
  old_run_missing_criteria: scenarioOldRunMissingCriteria,
  manual_rejected_pick: scenarioManualRejectedPick,
};

(async function main() {
  const fn = scenarios[scenario];
  if (!fn) { console.error('unknown scenario: ' + scenario); process.exit(2); }
  try {
    await fn();
  } catch (err) {
    console.error('FAIL ' + scenario + ': ' + (err && err.stack ? err.stack : err));
    process.exit(1);
  }
})();
'''


if __name__ == "__main__":
    unittest.main()
