# -*- coding: utf-8 -*-
"""需求证据评分页（ui/evidence.html / evidence.js / evidence.css）快照说明测试。

只用虚构岗位、虚构评分结果与内存里的假 fetch；不启动真实服务、不读取 data/ 或 profile/。
行为测试在缺少 Node.js 时自动跳过；静态与文案护栏始终运行。
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
HTML_PATH = UI / "evidence.html"
JS_PATH = UI / "evidence.js"
CSS_PATH = UI / "evidence.css"


def find_node():
    """与 tests/test_trash_ui.py 相同的 Node 查找顺序。"""
    candidates = []
    found = shutil.which("node")
    if found:
        candidates.append(found)
    home = Path.home()
    for path in sorted(home.glob(".dsh/dsh-runtimes/*/dependencies/node/bin/node")):
        candidates.append(str(path))
    candidates.extend(["/opt/homebrew/bin/node", "/usr/local/bin/node"])
    for candidate in candidates:
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


NODE = find_node()


def _read(path):
    return path.read_text(encoding="utf-8")


def _squash(text):
    return re.sub(r"\s+", " ", text).strip()


VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}


class _DomScan(HTMLParser):
    """收集 id、标签与祖先 id 栈，用来确认快照说明确实在结果区内。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.ids = []  # [(id, tag, attrs, tuple(ancestor ids))]

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        ancestors = tuple(item[1] for item in self.stack if item[1])
        if "id" in data:
            self.ids.append((data["id"], tag, data, ancestors))
        if tag not in VOID_TAGS:
            self.stack.append((tag, data.get("id")))

    def handle_startendtag(self, tag, attrs):
        data = dict(attrs)
        ancestors = tuple(item[1] for item in self.stack if item[1])
        if "id" in data:
            self.ids.append((data["id"], tag, data, ancestors))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break


class EvidenceFreshnessStaticTests(unittest.TestCase):
    ORIGINAL_IDS = [
        "aiStatus", "aiStatusText", "aiLink", "resumeStatus", "resumeStatusText",
        "jobSelect", "jobFilter", "runBtn", "deleteBtn", "setupHint",
        "errorBox", "noticeBox", "loading", "empty", "noResult", "result",
        "scoreVal", "verdictPill", "capPill", "coverageVal", "weightVal",
        "modelScoreVal", "generatedVal", "modelVal", "summaryText", "capText",
        "formulaText", "lowCoverageText", "gateCount", "gateList", "reqCount",
        "stats", "tabs", "reqList", "reqEmpty", "unknownsCard", "unknownCount",
        "unknownList", "unknownEmpty", "warningList", "sourceBox", "historyBox",
        "toast",
    ]
    NEW_IDS = ["heroSnapshotNote", "snapshotCard", "snapshotMeta"]

    def setUp(self):
        self.html = _read(HTML_PATH)
        self.js = _read(JS_PATH)
        self.css = _read(CSS_PATH)
        self.flat_html = _squash(self.html)

    def test_files_exist_and_non_trivial(self):
        for path in (HTML_PATH, JS_PATH, CSS_PATH):
            self.assertTrue(path.is_file(), "缺少文件: %s" % path)
            self.assertGreater(len(_read(path)), 800, "%s 内容过少，疑似未完成" % path.name)

    def test_all_original_ids_retained_and_new_ids_unique(self):
        scan = _DomScan()
        scan.feed(self.html)
        ids = [item[0] for item in scan.ids]
        for name in self.ORIGINAL_IDS + self.NEW_IDS:
            self.assertIn(name, ids, "HTML 缺少 #%s（原功能或快照说明依赖该节点）" % name)
        duplicates = sorted(name for name in set(ids) if ids.count(name) > 1)
        self.assertEqual(duplicates, [], "id 重复: %s" % duplicates)

    def test_snapshot_card_is_inside_result_and_before_headline(self):
        scan = _DomScan()
        scan.feed(self.html)
        by_id = {item[0]: item for item in scan.ids}
        self.assertEqual(by_id["result"][1], "section")
        self.assertEqual(by_id["snapshotCard"][1], "section")
        self.assertIn("result", by_id["snapshotCard"][3], "#snapshotCard 必须在 #result 内，只在有评分时显示")
        self.assertIn("result", by_id["snapshotMeta"][3], "#snapshotMeta 必须在 #result 内")
        self.assertNotIn("result", by_id["heroSnapshotNote"][3], "顶部说明应在结果区之外，无评分时也能看到")
        self.assertIn("aria-label", by_id["snapshotCard"][2], "快照卡应有 aria-label")
        self.assertIn("hidden", by_id["result"][2], "#result 初始仍应隐藏（原有行为）")
        # 旧行为：分数与结果区节点仍在
        for name in ("scoreVal", "verdictPill", "generatedVal", "gateList", "reqList", "sourceBox"):
            self.assertIn("result", by_id[name][3], "#%s 仍在结果区内" % name)

    def test_static_copy_states_snapshot_and_detection_limits(self):
        flat = self.flat_html
        self.assertIn("这是生成时的资料快照，不是实时结论", flat)
        self.assertIn("同字数（等长）改写", flat)
        self.assertIn("事实底稿 / 在线简历内容有改动，都不一定能被识别", flat)
        self.assertIn("字数相同不代表内容相同", flat)
        self.assertIn("没有过期检测", flat)
        self.assertIn("不保存正文指纹", flat)
        # 首页提示里也要说清“快照”和“需要手动整份重跑”
        hero = flat[
            flat.index("heroSnapshotNote"): flat.index("heroSnapshotNote") + 800
        ]
        self.assertIn("生成时的资料快照", hero)
        self.assertIn("单条「重评这条」只改该条", hero)
        self.assertIn("需要你手动点击整份重跑", hero)

    def test_static_copy_limits_single_item_retry(self):
        flat = self.flat_html
        self.assertIn("重评一条只更新这一条", flat)
        self.assertIn("其它要求、硬门槛和未知问题仍来自原快照", flat)
        self.assertIn("不代表全部已按当前资料重算", flat)
        self.assertIn("只重评该条，其它要求不会更新", flat)
        self.assertIn("不会因为打开页面、切换岗位或重评单条而自动重跑", flat)
        self.assertIn("只有点击上方「拆分 JD + 证据评分」整份重跑", flat)
        self.assertIn("结果不会自动重跑", flat)

    def test_no_false_freshness_guarantee_copy(self):
        # 文案可以有“不会自动更新/不是实时结论”这样的否定句，但不能承诺自动保持最新。
        for bad in (
            "自动保持最新", "始终最新", "保证最新", "实时更新", "自动检测到变化",
            "始终与当前资料一致", "已自动重算", "每次打开都会更新",
        ):
            self.assertNotIn(bad, self.html + "\n" + self.js)
        self.assertNotIn("自动识别", self.html + "\n" + self.js)

    def test_js_wires_snapshot_notice_and_retry_boundaries(self):
        js = self.js
        self.assertIn("function renderSnapshotNotice(a)", js)
        self.assertRegex(js, r"renderHeadline\(a\);\s*renderSnapshotNotice\(a\);")
        self.assertIn("$('snapshotMeta')", js)
        self.assertIn("同字数改写无法由此识别", js)
        self.assertIn("当前事实底稿与在线简历的变化未参与比较，不一定能识别", js)
        self.assertIn("没有记录生成时的资料快照（旧版本结果）", js)
        self.assertIn("其它要求、硬门槛与未知问题仍沿用原快照，不会按当前资料重算", js)
        self.assertIn("也没有按当前 JD / 简历 / 事实底稿重算", js)
        self.assertIn("它们仍是原快照", js)
        self.assertIn("新评分已按本次读取的资料整份重算并保存", js)
        self.assertIn("之后改资料不会自动更新", js)
        # 全量重跑只有点击后由 onRun 发起；不得有定时器/自动触发。
        self.assertEqual(js.count("'/api/evidence/run'"), 1, "/api/evidence/run 只能在 onRun 点击链里出现一次")
        self.assertNotIn("setInterval", js)
        self.assertNotIn("自动重跑", js.replace("不会自动重跑", "").replace("而自动重跑", ""))

    def test_css_styles_snapshot_card(self):
        css = self.css
        self.assertIn(".ev-snapshot", css)
        self.assertIn(".ev-snapshot-meta", css)
        self.assertIn(".ev-snapshot-tag", css)
        self.assertIn(".ev-hero-note", css)
        self.assertEqual(css.count("{"), css.count("}"), "evidence.css 花括号不平衡")
        self.assertIn(".ev-snapshot-list", css[css.rindex("@media"):], "窄屏下应保留快照列表的缩进规则")


HARNESS = r"""
'use strict';
const fs = require('fs');
const vm = require('vm');

const jsCode = fs.readFileSync(process.argv[2], 'utf8');
const htmlText = fs.readFileSync(process.argv[3], 'utf8');

class TextNode {
  constructor(text) { this.nodeType = 3; this._text = String(text); this.parentNode = null; }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); }
}

const allElements = [];

class Element {
  constructor(tag) {
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this.attrs = Object.create(null);
    this.childNodes = [];
    this.parentNode = null;
    this.listeners = Object.create(null);
    this.style = {};
    this.hidden = false;
    this.disabled = false;
    this.value = '';
    this.selected = false;
    allElements.push(this);
  }
  get className() { return this.getAttribute('class') || ''; }
  set className(v) { this.setAttribute('class', String(v)); }
  get id() { return this.getAttribute('id') || ''; }
  get textContent() { return this.childNodes.map(function (n) { return n.textContent; }).join(''); }
  set textContent(v) {
    this.childNodes = [];
    if (v !== null && v !== undefined && String(v) !== '') this.appendChild(new TextNode(String(v)));
  }
  setAttribute(name, value) { this.attrs[String(name).toLowerCase()] = String(value); }
  getAttribute(name) { const k = String(name).toLowerCase(); return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(name) { return String(name).toLowerCase() in this.attrs; }
  removeAttribute(name) { delete this.attrs[String(name).toLowerCase()]; }
  get firstChild() { return this.childNodes.length ? this.childNodes[0] : null; }
  appendChild(child) {
    if (child.parentNode && typeof child.parentNode.removeChild === 'function') child.parentNode.removeChild(child);
    child.parentNode = this;
    this.childNodes.push(child);
    return child;
  }
  removeChild(child) {
    const i = this.childNodes.indexOf(child);
    if (i !== -1) { this.childNodes.splice(i, 1); child.parentNode = null; }
    return child;
  }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
}

function parseInitialElements() {
  const byId = Object.create(null);
  const tagRe = /<([a-zA-Z][\w-]*)((?:"[^"]*"|'[^']*'|[^>"'])*?)(\/?)>/g;
  let m;
  while ((m = tagRe.exec(htmlText))) {
    const attrs = m[2] || '';
    const idM = /\bid\s*=\s*"([^"]*)"/.exec(attrs);
    if (!idM) continue;
    const el = new Element(m[1]);
    const attrRe = /([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
    let a;
    while ((a = attrRe.exec(attrs))) {
      const val = a[2] !== undefined ? a[2] : (a[3] !== undefined ? a[3] : (a[4] !== undefined ? a[4] : ''));
      el.setAttribute(a[1], val);
    }
    el.hidden = el.hasAttribute('hidden');
    el.disabled = el.hasAttribute('disabled');
    byId[idM[1]] = el;
  }
  return byId;
}

function emit(el, type) {
  if (!el) throw new Error('emit: 元素不存在');
  const list = el.listeners && el.listeners[type];
  if (!list) return null;
  const ev = { type: type, target: el, preventDefault: function () {} };
  list.slice().forEach(function (fn) { fn.call(el, ev); });
  return ev;
}

function flush(n) {
  n = n || 40;
  let out = Promise.resolve();
  for (let i = 0; i < n; i++) {
    out = out.then(function () { return new Promise(function (resolve) { setImmediate(resolve); }); });
  }
  return out;
}

function check(cond, msg) {
  if (!cond) throw new Error(msg || '断言失败');
}

function need(haystack, needle, label) {
  const s = String(haystack);
  if (s.indexOf(needle) === -1) {
    throw new Error((label || '文本') + ' 缺少「' + needle + '」\n实际: ' + s.slice(0, 1500));
  }
}

function forbid(haystack, re, label) {
  if (re.test(String(haystack))) {
    throw new Error((label || '文本') + ' 不应匹配 ' + re + '\n实际: ' + String(haystack).slice(0, 800));
  }
}

function clone(x) { return JSON.parse(JSON.stringify(x)); }

function baseAssessment() {
  return {
    id: 'job-1',
    generated_at: '2026-12-20T10:30:00+08:00',
    model: '虚构模型 v1',
    summary: '虚构摘要：仅用于测试快速渲染，不代表真实评分。',
    score: 70,
    verdict: '推荐',
    coverage: 0.75,
    model_score: 88,
    model_verdict: '强烈推荐',
    computed: {
      score: 72.5,
      verdict: '推荐',
      coverage: 0.75,
      coverage_pct: 75,
      known_weight: 18,
      unknown_weight: 6,
      total_weight: 24,
      cap: '',
      cap_reasons: [],
      cap_applied: false,
      verdict_before_cap: '',
      formula: '虚构口径：权重 × 匹配度',
      verdict_bands: '虚构分数档',
      low_coverage: false
    },
    gates: [
      { key: 'city', label: '城市', status: 'pass', detail: '虚构：上海', rule: '虚构规则' }
    ],
    requirements: [
      {
        id: 'req-1', kind: 'must', status: 'met', text: '能独立负责抖音账号内容编排',
        weight: 5, match: 1, category: '内容',
        jd_quote: '独立负责抖音账号', jd_quote_verified: true,
        evidence: '虚构证据：负责账号内容编排', evidence_verified: true,
        source: 'profile/事实底稿.md', reason: '虚构原因', note: ''
      },
      {
        id: 'req-2', kind: 'nice', status: 'unknown', text: '熟悉千川投放',
        weight: 3, match: null, category: '投放',
        jd_quote: '', evidence: '', reason: '资料未提'
      }
    ],
    unknowns: [
      { question: '虚构问题：是否会千川？', who: '本人', requirement_id: 'req-2' }
    ],
    warnings: [],
    history: [
      { generated_at: '2026-12-10T09:00:00+08:00', verdict: '可尝试', model: '虚构模型 v0',
        computed: { score: 60, coverage_pct: 60 } }
    ],
    source_snapshot: {
      job_id: 'job-1',
      jd_chars: 120,
      files: [
        { name: 'profile/事实底稿.md', kind: 'facts', chars: 300, sent_chars: 300 },
        { name: '虚构简历.md', kind: 'resume', chars: 500, sent_chars: 500 }
      ],
      missing: [],
      built_at: '2026-12-20T10:30:00+08:00'
    },
    config_snapshot: {},
    ai: { latency_ms: 1200 }
  };
}

function basePayload() {
  const a = baseAssessment();
  return {
    ok: true,
    configured: true,
    ai: { model: '虚构模型 v1', master_resume_ready: true, master_resume_name: '虚构简历.md' },
    jobs: [
      { id: 'job-1', title: '虚构岗位', company: '虚构公司', location: '上海', jd_chars: 120 }
    ],
    job: { id: 'job-1', title: '虚构岗位', company: '虚构公司', location: '上海', jd_chars: 120, has_report: false },
    assessment: a,
    assessment_error: '',
    config: {},
    generated_at: '2026-12-20T10:40:00+08:00'
  };
}

async function boot(opts) {
  const defaultPayload = opts.payload;
  const pages = opts.pages || null;
  const startJob = opts.startJob || 'job-1';
  const byId = parseInitialElements();
  allElements.length = 0; // 只保留本场景通过 document.createElement 动态创建的节点

  const calls = [];
  const confirms = [];
  const historyCalls = [];
  const timers = [];
  const failOn = opts.failOn || {};
  const deleted = {};
  let confirmReply = false;

  const docListeners = Object.create(null);
  const document = {
    readyState: 'complete',
    getElementById: function (id) { return byId[id] || null; },
    createElement: function (tag) { return new Element(tag); },
    createTextNode: function (text) { return new TextNode(text); },
    addEventListener: function (type, fn) {
      if (!docListeners[type]) docListeners[type] = [];
      docListeners[type].push(fn);
    }
  };

  const window = {
    location: { href: 'http://127.0.0.1:8765/evidence?job=' + startJob },
    history: { replaceState: function (a, b, url) { historyCalls.push(String(url)); } },
    confirm: function (msg) { confirms.push(String(msg)); return confirmReply; },
    setTimeout: function (fn, ms) { timers.push(fn); return timers.length; },
    clearTimeout: function () {}
  };

  const fetch = function (url, options) {
    options = options || {};
    const method = options.method || 'GET';
    let body = null;
    if (typeof options.body === 'string' && options.body) {
      try { body = JSON.parse(options.body); } catch (e) { body = options.body; }
    }
    calls.push({ method: method, url: String(url), body: body });
    if (failOn[String(url)]) {
      return Promise.resolve({
        ok: false,
        status: 500,
        text: function () { return Promise.resolve(JSON.stringify({ ok: false, error: failOn[String(url)] })); }
      });
    }
    let resp = { ok: true };
    if (url === '/api/config') {
      resp = { ok: true, capture_token: 'fake-token' };
    } else if (String(url).indexOf('/api/evidence') === 0) {
      if (method === 'POST') {
        if (url === '/api/evidence/retry') {
          resp = { ok: true, assessment: clone(defaultPayload.assessment), retried_requirement: body && body.requirement_id };
        } else if (url === '/api/evidence/run') {
          resp = { ok: true, assessment: clone(defaultPayload.assessment) };
        } else if (url === '/api/evidence/delete') {
          deleted[body && body.job] = true;
          resp = { ok: true, deleted: true };
        } else {
          resp = { ok: true };
        }
      } else {
        const m = /[?&]job=([^&]+)/.exec(String(url));
        const jid = m ? decodeURIComponent(m[1]) : startJob;
        const source = (pages && pages[jid]) ? pages[jid] : defaultPayload;
        if (deleted[jid]) {
          resp = clone(source);
          resp.assessment = null;
          resp.assessment_error = '';
          if (resp.job) resp.job.has_report = false;
        } else {
          resp = source;
        }
      }
    }
    return Promise.resolve({
      ok: true,
      status: 200,
      text: function () { return Promise.resolve(JSON.stringify(resp)); }
    });
  };

  const context = {
    console: console,
    document: document,
    window: window,
    fetch: fetch,
    URL: URL,
    setTimeout: window.setTimeout,
    clearTimeout: window.clearTimeout
  };
  vm.createContext(context);
  vm.runInContext(jsCode, context);
  await flush(80);

  return {
    calls: calls,
    confirms: confirms,
    historyCalls: historyCalls,
    allElements: allElements,
    q: function (id) { return byId[id] || null; },
    text: function (id) { const e = byId[id]; return e ? e.textContent : ''; },
    visible: function (id) { const e = byId[id]; return !!e && !e.hidden; },
    setConfirm: function (v) { confirmReply = !!v; },
    emit: emit,
    flush: flush
  };
}

function withAttr(env, name, value) {
  return env.allElements.filter(function (el) {
    return typeof el.getAttribute === 'function' && el.getAttribute(name) === value;
  });
}

const scenarios = {};

scenarios['initial_snapshot_same_length'] = async function () {
  const env = await boot({ payload: basePayload(), startJob: 'job-1' });
  check(env.visible('result'), '有评分时应显示结果区');
  check(env.visible('snapshotCard'), '结果区应显示快照说明卡');

  const meta = env.text('snapshotMeta');
  need(meta, '结果生成于 2026-12-20 10:30:00', 'snapshotMeta');
  need(meta, '生成时 JD 120 字', 'snapshotMeta');
  need(meta, '当前 JD 仍为 120 字', 'snapshotMeta');
  need(meta, '字数相同不能说明内容未变', 'snapshotMeta');
  need(meta, '同字数改写无法由此识别', 'snapshotMeta');
  need(meta, 'profile/事实底稿.md 300 字', 'snapshotMeta');
  need(meta, '虚构简历.md 500 字', 'snapshotMeta');
  need(meta, '当前事实底稿与在线简历的变化未参与比较，不一定能识别', 'snapshotMeta');
  forbid(meta, /自动保持最新|始终最新|保证最新|实时更新|已自动重算/, 'snapshotMeta');

  // snapshotCard 的固定结构文案由静态测试覆盖；这里验证它与结果一起显示、且不被隐藏。
  check(env.visible('snapshotCard'), 'snapshotCard 不应被隐藏');

  // 原有展示口径保持不变：本地分、覆盖率、模型参考分分开显示。
  check(env.text('scoreVal') === '72.5', '本地分应按 computed.score 展示，实际: ' + env.text('scoreVal'));
  need(env.text('verdictPill'), '推荐', 'verdictPill');
  need(env.text('coverageVal'), '75%', 'coverageVal');
  need(env.text('coverageVal'), '已判定 18 / 总 24 权重', 'coverageVal');
  need(env.text('weightVal'), '18 / 6', 'weightVal');
  need(env.text('modelScoreVal'), '88 · 强烈推荐', 'modelScoreVal');
  check(env.text('generatedVal') === '2026-12-20 10:30:00', 'generatedVal: ' + env.text('generatedVal'));
  need(env.text('reqCount'), '2 条：必须 1 · 加分 1', 'reqCount');
  need(env.text('unknownCount'), '1 个问题', 'unknownCount');
  need(env.text('sourceBox'), '生成时发送给 AI 的资料（快照记录）', 'sourceBox');
  need(env.text('historyBox'), '保留的历史版本（1 次', 'historyBox');
  need(env.text('setupHint'), '评分依据（生成时快照）', 'setupHint');
  need(env.text('setupHint'), '之后改资料不会自动重算', 'setupHint');

  // 初次加载只读：GET /api/config + GET /api/evidence，绝不自动 POST /run 或 /retry。
  check(env.calls.length === 2, '初次加载不应触发重跑请求: ' + JSON.stringify(env.calls));
  check(env.calls.every(function (c) { return c.method === 'GET'; }), '初次加载不应有 POST');
  need(env.calls[0].url, '/api/config', '首次请求');
  need(env.calls[1].url, '/api/evidence?job=job-1', '第二次请求');

  // 原有筛选交互仍可用，且筛选不触发任何 POST。
  let tabs = env.allElements.filter(function (el) { return el.getAttribute('data-filter'); });
  check(tabs.length === 7, '应有 7 个筛选标签，实际 ' + tabs.length);
  emit(tabs.filter(function (t) { return t.getAttribute('data-filter') === 'kind:must'; })[0], 'click');
  need(env.text('reqList'), '能独立负责抖音账号内容编排', '必须筛选');
  check(env.text('reqList').indexOf('熟悉千川投放') === -1, '必须筛选不应显示加分项');
  const tabAll = env.allElements.filter(function (t) { return t.getAttribute('data-filter') === 'all'; })[0];
  emit(tabAll, 'click');
  need(env.text('reqList'), '熟悉千川投放', '切回全部');
  check(env.calls.every(function (c) { return c.method === 'GET'; }), '筛选不应发 POST');
};

scenarios['jd_length_changed'] = async function () {
  const p = basePayload();
  p.job.jd_chars = 140;
  p.jobs[0].jd_chars = 140;
  const env = await boot({ payload: p, startJob: 'job-1' });
  const meta = env.text('snapshotMeta');
  need(meta, '生成时 JD 120 字 → 当前 JD 140 字', 'snapshotMeta');
  need(meta, '字数不同', 'snapshotMeta');
  need(meta, '当前 JD 可能已变', 'snapshotMeta');
  need(meta, '结果可能已过时', 'snapshotMeta');
  need(meta, '请手动整份重跑', 'snapshotMeta');
  need(env.text('setupHint'), '当前 JD 140 字', 'setupHint');
  need(env.text('setupHint'), '生成时快照', 'setupHint');
  check(env.visible('snapshotCard'), '字数不同时快照说明卡仍应显示');
  check(env.calls.length === 2, '加载时发现字数不同也不得自动重跑: ' + JSON.stringify(env.calls));
  check(env.calls.every(function (c) { return c.method === 'GET'; }), '发现字数不同不得自动 POST');
};

scenarios['old_result_without_snapshot'] = async function () {
  const p = basePayload();
  delete p.assessment.source_snapshot;
  const env = await boot({ payload: p, startJob: 'job-1' });
  const meta = env.text('snapshotMeta');
  need(meta, '生成于 2026-12-20 10:30:00', 'snapshotMeta');
  need(meta, '没有记录生成时的资料快照（旧版本结果）', 'snapshotMeta');
  need(meta, '无法确认当时读取了哪些资料', 'snapshotMeta');
  need(meta, '也不能判断当前 JD、事实底稿或在线简历是否与当时一致', 'snapshotMeta');
  check(env.visible('snapshotCard'), '旧结果也要显示快照限制说明');
  check(env.text('scoreVal') === '72.5', '旧结果仍按原分数展示');
  check(env.calls.length === 2 && env.calls.every(function (c) { return c.method === 'GET'; }),
    '旧结果加载不得自动重跑');
};

scenarios['retry_one_item_no_auto_rerun'] = async function () {
  const p = basePayload();
  const env = await boot({ payload: p, startJob: 'job-1' });
  check(env.calls.length === 2, '加载阶段不应发 POST');
  check(env.calls.every(function (c) { return c.method === 'GET'; }), '加载阶段全是 GET');

  // 先取消确认：不得发请求。
  env.setConfirm(false);
  let retryButtons = withAttr(env, 'data-ev-retry', 'req-1');
  check(retryButtons.length === 1, '应有且只有一个 req-1 重评按钮，实际 ' + retryButtons.length);
  emit(retryButtons[0], 'click');
  await env.flush(10);
  check(env.confirms.length === 1, '取消确认前应只弹一次确认，实际 ' + env.confirms.length);
  const c1 = env.confirms[0];
  need(c1, '只重评 req-1 这一条？', '确认文案');
  need(c1, '其它要求、硬门槛与未知问题仍沿用原快照，不会按当前资料重算', '确认文案');
  need(c1, '总分会本地重新计算', '确认文案');
  check(env.calls.length === 2, '取消确认时不应发任何请求: ' + JSON.stringify(env.calls));
  check(env.calls.every(function (c) { return c.method === 'GET'; }), '取消确认时不应有 POST');

  // 确认后：只发一次 /api/evidence/retry，随后 GET 重新加载；不发 /run。
  env.setConfirm(true);
  retryButtons = withAttr(env, 'data-ev-retry', 'req-1');
  emit(retryButtons[0], 'click');
  await env.flush(80);
  check(env.confirms.length === 2, '确认应出现第二次，实际 ' + env.confirms.length);
  const posts = env.calls.filter(function (c) { return c.method === 'POST'; });
  check(posts.length === 1, '单条重评只应有一个 POST，实际: ' + JSON.stringify(posts));
  check(posts[0].url === '/api/evidence/retry', 'POST 应指向 /api/evidence/retry，实际: ' + posts[0].url);
  check(posts[0].body && posts[0].body.requirement_id === 'req-1', 'POST 应带 requirement_id: ' + JSON.stringify(posts[0].body));
  check(posts[0].body.job === 'job-1', 'POST 应带 job: ' + JSON.stringify(posts[0].body));
  check(posts[0].body.token === 'fake-token', 'POST 应带全站 token: ' + JSON.stringify(posts[0].body));
  check(env.calls.every(function (c) { return c.url.indexOf('/api/evidence/run') === -1; }),
    '单条重评不得调用整份 /api/evidence/run');

  need(env.text('noticeBox'), '只重评了 req-1 一条', '重评后 notice');
  need(env.text('noticeBox'), '其它要求没有被重新生成', '重评后 notice');
  need(env.text('noticeBox'), '也没有按当前 JD / 简历 / 事实底稿重算', '重评后 notice');
  need(env.text('noticeBox'), '它们仍是原快照', '重评后 notice');
  need(env.text('toast'), '已重评 req-1', '重评后 toast');

  need(env.text('reqList'), '能独立负责抖音账号内容编排', '重评后要求列表');
  need(env.text('reqList'), '熟悉千川投放', '重评后要求列表');
  check(env.text('scoreVal') === '72.5', '重评后仍按本地计算分展示');
  check(env.visible('result') && env.visible('snapshotCard'), '重评后结果与快照说明仍显示');
  need(env.text('snapshotMeta'), '同字数改写无法由此识别', '重评后 snapshotMeta');
  need(env.text('setupHint'), '生成时快照', '重评后 setupHint');

  const allRetry = withAttr(env, 'data-ev-retry', 'req-1');
  const newest = allRetry[allRetry.length - 1];
  check(newest.textContent === '重评这条' && !newest.disabled,
    '重评结束后按钮应恢复可点，实际: ' + newest.textContent + '/' + newest.disabled);
  check(!env.q('runBtn').disabled && !env.q('deleteBtn').disabled, '重评结束后主按钮应恢复');
  check(env.q('loading').hidden === true, '重评结束后 loading 应隐藏');
  const gets = env.calls.filter(function (c) { return c.method === 'GET' && c.url.indexOf('/api/evidence') === 0; });
  check(gets.length === 2, '重评后应重新 GET 证据一次，实际 ' + gets.length);
};

scenarios['manual_full_run_only'] = async function () {
  const p = basePayload();
  const env = await boot({ payload: p, startJob: 'job-1' });
  check(env.calls.length === 2 && env.calls.every(function (c) { return c.method === 'GET'; }),
    '未点击整份重跑前不得自动 POST');

  emit(env.q('runBtn'), 'click');
  await env.flush(80);

  const posts = env.calls.filter(function (c) { return c.method === 'POST'; });
  check(posts.length === 1, '点击整份重跑后应恰好一个 POST，实际: ' + JSON.stringify(posts));
  check(posts[0].url === '/api/evidence/run', 'POST 应为 /api/evidence/run，实际: ' + posts[0].url);
  check(posts[0].body && posts[0].body.job === 'job-1', 'POST 应带 job: ' + JSON.stringify(posts[0].body));
  check(posts[0].body.token === 'fake-token', 'POST 应带全站 token');
  check(env.calls.filter(function (c) { return c.url === '/api/evidence/retry'; }).length === 0,
    '整份重跑不应调用单条重评');

  need(env.text('noticeBox'), '新评分已按本次读取的资料整份重算并保存', '整份重跑后 notice');
  need(env.text('noticeBox'), '之后改资料不会自动更新', '整份重跑后 notice');
  need(env.text('toast'), '评分完成，结果已保存', '整份重跑后 toast');
  check(env.visible('result') && env.visible('snapshotCard'), '重跑后结果与快照卡显示');
  check(env.q('loading').hidden === true, '完成后 loading 应隐藏');
  check(!env.q('runBtn').disabled && env.q('runBtn').textContent === '拆分 JD + 证据评分',
    '整份重跑完成后按钮应恢复: ' + env.q('runBtn').textContent);
  need(env.text('snapshotMeta'), '同字数改写无法由此识别', '整份重跑后 snapshotMeta');
};

scenarios['job_switch_does_not_rerun'] = async function () {
  const rows = [
    { id: 'job-1', title: '虚构岗位', company: '虚构公司', location: '上海', jd_chars: 120 },
    { id: 'job-2', title: '虚构第二岗位', company: '虚构公司', location: '上海', jd_chars: 200 }
  ];
  const p1 = basePayload();
  p1.jobs = clone(rows);
  const p2 = basePayload();
  p2.jobs = clone(rows);
  p2.job = { id: 'job-2', title: '虚构第二岗位', company: '虚构公司', location: '上海', jd_chars: 200, has_report: false };
  p2.assessment = null;
  const env = await boot({ payload: p1, pages: { 'job-1': p1, 'job-2': p2 }, startJob: 'job-1' });

  check(env.visible('result'), 'job-1 有评分应显示结果');
  const sel = env.q('jobSelect');
  check(sel.childNodes.length === 2, '岗位下拉应有两项，实际 ' + sel.childNodes.length);
  const before = env.calls.length;

  sel.value = 'job-2';
  emit(sel, 'change');
  await env.flush(60);
  check(env.calls.slice(before).length === 1, '切换岗位只应发一次 GET，实际: ' + JSON.stringify(env.calls.slice(before)));
  need(env.calls[before].url, '/api/evidence?job=job-2', '切岗请求');
  check(env.calls.every(function (c) { return c.method === 'GET'; }), '切换岗位不得自动 POST');
  check(env.q('result').hidden === true, '无评分岗位应隐藏结果与快照说明');
  check(env.q('noResult').hidden === false, '无评分岗位应显示 noResult');
  check(env.text('noticeBox').indexOf('新评分') === -1, '切换岗位不应伪造新评分');

  const before2 = env.calls.length;
  sel.value = 'job-1';
  emit(sel, 'change');
  await env.flush(60);
  check(env.calls.slice(before2).length === 1, '切回也只应发一次 GET: ' + JSON.stringify(env.calls.slice(before2)));
  check(env.calls.every(function (c) { return c.method === 'GET'; }), '切回岗位不得自动 POST');
  check(env.visible('result') && env.visible('snapshotCard'), '切回有评分岗位后结果与快照卡恢复显示');
  need(env.text('snapshotMeta'), '同字数改写无法由此识别', '切回后的 snapshotMeta');
};


scenarios['delete_still_works'] = async function () {
  const env = await boot({ payload: basePayload(), startJob: 'job-1' });
  check(env.q('deleteBtn').hidden === false, '有评分时删除按钮应显示');
  env.setConfirm(false);
  emit(env.q('deleteBtn'), 'click');
  await env.flush(10);
  check(env.confirms.length === 1, '删除前应弹出确认');
  need(env.confirms[0], '确定删除这个岗位的证据评分吗', '删除确认');
  need(env.confirms[0], '只删除评分结果，不会删除岗位本身', '删除确认');
  check(env.calls.length === 2, '取消删除时不应发请求');

  env.setConfirm(true);
  emit(env.q('deleteBtn'), 'click');
  await env.flush(80);
  const posts = env.calls.filter(function (c) { return c.method === 'POST'; });
  check(posts.length === 1 && posts[0].url === '/api/evidence/delete',
    '删除应只发一次 /api/evidence/delete，实际: ' + JSON.stringify(posts));
  check(posts[0].body && posts[0].body.job === 'job-1', '删除 POST 应带 job');
  check(posts[0].body.token === 'fake-token', '删除 POST 应带全站 token');
  check(env.calls.filter(function (c) { return c.url === '/api/evidence/run' || c.url === '/api/evidence/retry'; }).length === 0,
    '删除不应调用重跑或重评');
  need(env.text('toast'), '已删除该岗位的评分', '删除 toast');
  check(env.q('result').hidden === true, '删除后结果区应隐藏');
  check(env.q('noResult').hidden === false, '删除后应显示 noResult');
  check(env.q('deleteBtn').hidden === true, '删除后删除按钮应隐藏');
};

scenarios['retry_failure_keeps_old_result'] = async function () {
  const env = await boot({
    payload: basePayload(),
    startJob: 'job-1',
    failOn: { '/api/evidence/retry': '虚构失败：模型暂时不可用' }
  });
  const beforeMeta = env.text('snapshotMeta');
  check(beforeMeta.indexOf('同字数改写无法由此识别') !== -1, '初始快照提示应先渲染');
  env.setConfirm(true);
  const retryButtons = withAttr(env, 'data-ev-retry', 'req-1');
  emit(retryButtons[0], 'click');
  await env.flush(80);

  const posts = env.calls.filter(function (c) { return c.method === 'POST'; });
  check(posts.length === 1 && posts[0].url === '/api/evidence/retry', '应只尝试一次单条重评: ' + JSON.stringify(posts));
  need(env.text('errorBox'), '虚构失败：模型暂时不可用', 'errorBox');
  need(env.text('errorBox'), '这次重评没有写入，旧结果仍保留在下方', 'errorBox');
  check(env.text('scoreVal') === '72.5', '失败后旧分数仍显示');
  check(env.visible('result') && env.visible('snapshotCard'), '失败后旧结果与快照说明仍显示');
  check(env.text('snapshotMeta') === beforeMeta, '失败不应改写快照说明，也不能伪造新结果');
  need(env.text('reqList'), '能独立负责抖音账号内容编排', '失败后旧要求仍在');
  const allRetry = withAttr(env, 'data-ev-retry', 'req-1');
  const newest = allRetry[allRetry.length - 1];
  check(newest.textContent === '重评这条' && !newest.disabled, '失败后重评按钮应恢复');
  check(!env.q('runBtn').disabled && env.q('runBtn').textContent === '拆分 JD + 证据评分',
    '失败后主按钮应恢复: ' + env.q('runBtn').textContent);
  check(env.q('loading').hidden === true, '失败后 loading 应隐藏');
  check(env.calls.filter(function (c) { return c.method === 'GET' && c.url.indexOf('/api/evidence') === 0; }).length === 1,
    '失败后不应再 GET 一次来伪装成新结果');
};

(async function () {
  const names = Object.keys(scenarios);
  const results = {};
  for (let i = 0; i < names.length; i++) {
    const name = names[i];
    try {
      await scenarios[name]();
      results[name] = { ok: true };
    } catch (err) {
      results[name] = { ok: false, error: String((err && err.stack) || err) };
    }
  }
  const failed = names.filter(function (n) { return !results[n].ok; });
  console.log('EVIDENCE_UI_RESULT ' + JSON.stringify({ total: names.length, failed: failed, results: results }));
  process.exit(failed.length ? 1 : 0);
})();
"""


@unittest.skipUnless(NODE, "需要 Node.js 才能运行证据评分页行为测试")
class EvidenceFreshnessBehaviorTests(unittest.TestCase):
    results = {}
    error = None
    expected = [
        "initial_snapshot_same_length",
        "jd_length_changed",
        "old_result_without_snapshot",
        "retry_one_item_no_auto_rerun",
        "manual_full_run_only",
        "job_switch_does_not_rerun",
        "delete_still_works",
        "retry_failure_keeps_old_result",
    ]

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / "evidence_ui_harness.js"
            harness.write_text(HARNESS, encoding="utf-8")
            proc = subprocess.run(
                [NODE, str(harness), str(JS_PATH), str(HTML_PATH)],
                capture_output=True, text=True, timeout=120,
            )
        payload = None
        for line in proc.stdout.splitlines():
            if line.startswith("EVIDENCE_UI_RESULT "):
                payload = json.loads(line[len("EVIDENCE_UI_RESULT "):])
        if payload is None:
            cls.error = "harness 未输出结果（exit=%s）\nstdout:\n%s\nstderr:\n%s" % (
                proc.returncode, proc.stdout[-3000:], proc.stderr[-3000:])
            return
        cls.results = payload.get("results", {})
        if proc.returncode != 0:
            cls.error = "harness 报告失败场景: %s" % (payload.get("failed"),)

    def test_harness_ran(self):
        self.assertIsNone(self.error, self.error or "")
        self.assertTrue(self.results, "未得到任何场景结果")

    def test_scenarios(self):
        for name in self.expected:
            with self.subTest(scenario=name):
                self.assertIn(name, self.results, "缺少场景结果: %s" % name)
                result = self.results[name]
                self.assertTrue(result.get("ok"), "%s 失败: %s" % (name, result.get("error")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
