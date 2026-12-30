# -*- coding: utf-8 -*-
"""回收站页面（ui/trash.html / trash.js / trash.css）的静态与行为测试。

只用虚构岗位数据与内存里的假 fetch，不启动真实服务、不读取真实 data/。
行为测试在缺少 Node.js 时自动跳过；静态护栏始终运行。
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
HTML_PATH = UI / "trash.html"
JS_PATH = UI / "trash.js"
CSS_PATH = UI / "trash.css"


def find_node():
    """与 tests/test_dashboard_ux.py 相同的 Node 查找顺序。"""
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


class _TagCollector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def _read(path):
    return path.read_text(encoding="utf-8")


class TrashStaticTests(unittest.TestCase):
    def test_files_exist_and_non_trivial(self):
        for path in (HTML_PATH, JS_PATH, CSS_PATH):
            self.assertTrue(path.is_file(), "缺少文件: %s" % path)
            text = _read(path)
            self.assertGreater(len(text), 800, "%s 内容过少，疑似未完成" % path.name)

    def test_html_required_ids_and_a11y(self):
        html = _read(HTML_PATH)
        parser = _TagCollector()
        parser.feed(html)
        ids = {}
        for tag, attrs in parser.tags:
            if "id" in attrs:
                ids.setdefault(attrs["id"], []).append(tag)
        required = [
            "trash-title", "trash-refresh", "trash-list", "trash-empty", "trash-loading",
            "trash-error", "trash-warnings", "trash-feedback", "trash-count-note",
            "stat-total", "stat-conflict", "stat-corrupt", "stat-artifacts",
            "restore-dialog", "restore-dialog-title", "restore-dialog-kicker",
            "restore-dialog-lead", "restore-dialog-body", "restore-dialog-error",
            "restore-dialog-actions", "toast",
        ]
        for name in required:
            self.assertIn(name, ids, "HTML 缺少 #%s（JS 依赖该节点）" % name)
        for name, tags in ids.items():
            self.assertEqual(len(tags), 1, "id 重复: %s -> %s" % (name, tags))

        # 以关键节点的实际标签检查语义
        by_id = {}
        for tag, attrs in parser.tags:
            if "id" in attrs:
                by_id[attrs["id"]] = (tag, attrs)
        self.assertEqual(by_id["restore-dialog"][0], "dialog")
        self.assertEqual(by_id["restore-dialog"][1].get("aria-labelledby"), "restore-dialog-title")
        self.assertEqual(by_id["trash-title"][0], "h1")
        self.assertEqual(by_id["trash-list"][0], "ul")
        self.assertTrue(by_id["restore-dialog-actions"][1].get("id"))
        self.assertEqual(by_id["toast"][1].get("role"), "status")
        self.assertTrue(by_id["trash-error"][1].get("role") == "alert")

        # 初始 HTML：列表与空状态都应先隐藏，加载提示可见
        for hidden_id in ("trash-list", "trash-empty", "trash-error", "trash-warnings", "trash-feedback", "restore-dialog-error"):
            attrs = by_id[hidden_id][1]
            self.assertIn("hidden", attrs, "#%s 初始应 hidden" % hidden_id)
        self.assertNotIn("hidden", by_id["trash-loading"][1], "初始应显示加载提示")
        self.assertNotIn("hidden", by_id["trash-refresh"][1], "刷新按钮必须始终可点（JS 会按需禁用）")

        # 无 JS 回退导航 + 页面语义
        self.assertIn('class="topbar"', html)
        self.assertIn('class="top-actions"', html)
        self.assertIn('href="/"', html)
        self.assertIn("aria-label", html)

    def test_html_assets_and_script_order(self):
        html = _read(HTML_PATH)
        self.assertIn('class="trash-page y-app"', html)
        self.assertIn('href="/static/style.css"', html)
        self.assertIn('href="/static/trash.css"', html)
        self.assertIn('href="/static/ux.css"', html)
        self.assertLess(html.index("/static/style.css"), html.index("/static/trash.css"))
        self.assertLess(html.index("/static/trash.css"), html.index("/static/ux.css"))
        self.assertLess(html.index("/static/trash.js"), html.index("/static/ux.js"))

        script_tags = re.findall(r"<script\b([^>]*)>", html)
        self.assertEqual(len(script_tags), 2, "应只有 trash.js 与 ux.js 两个外部脚本")
        for attrs in script_tags:
            self.assertIn("src=", attrs, "脚本必须外链，不能是内联 JS")
        self.assertIsNone(re.search(r"<script\b[^>]*>(?!\s*</script>)\s*\S", html), "出现内联脚本内容")
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", html), "HTML 不应写内联事件属性")
        self.assertIsNone(re.search(r"<style\b", html), "不应内联样式")
        # 动态内容不经过服务端模板：页面不含岗位模板占位符
        self.assertNotIn("{{", html)

    def test_static_copy_explains_boundaries(self):
        html = _read(HTML_PATH)
        checks = [
            ("仅岗位/只收岗位", ["只收岗位", "仅岗位"]),
            ("相关资料保留", ["相关资料"]),
            ("CRM 保留", ["CRM"]),
            ("回收不等于擦除", ["回收 ≠ 擦除"]),
            ("没有彻底删除", ["彻底删除"]),
            ("不会自动过期/清空", ["自动过期"]),
            ("同 ID 冲突不覆盖", ["同 ID", "不会覆盖"]),
            ("同链接冲突需确认保留两份", ["保留两份"]),
            ("损坏项说明", ["损坏"]),
            ("恢复入口文案", ["恢复岗位"]),
            ("回到工作台入口", ["返回工作台"]),
        ]
        for label, needles in checks:
            for needle in needles:
                self.assertIn(needle, html, "缺少必要说明（%s）：%s" % (label, needle))
        # 不提供永久删除按钮/入口
        for forbidden in ("彻底删除岗位", "永久删除", "清空回收站", "立即清空"):
            self.assertNotIn(forbidden, html, "页面不应提供删除/清空入口: %s" % forbidden)

    def test_same_id_copy_says_compare_not_must_fail(self):
        js = _read(JS_PATH)
        html = _read(HTML_PATH)
        # state=conflict_same_id 只说明岗位库里已有同 ID 岗位，后端尚未比对内容；
        # 不能预先断言两份一定不同或恢复必定失败（相同内容会幂等恢复成功）。
        for overclaim in (
            "内容不同的岗位",
            "同 ID 且内容不同",
            "系统会拒绝这次恢复",
            "恢复会被拦截，不会覆盖",
            "内容一致的副本",
        ):
            self.assertNotIn(overclaim, js, "JS 不应预先断言同 ID 内容不同或恢复必失败: %s" % overclaim)
        for overclaim in ("内容不同", "恢复会被拒绝"):
            self.assertNotIn(overclaim, html, "HTML 不应预先断言同 ID 内容不同或恢复必失败: %s" % overclaim)
        for label, text in (("JS", js), ("HTML", html)):
            for needle in ("同 ID", "比对", "相同", "不同", "不会覆盖"):
                self.assertIn(needle, text, "%s 缺少同 ID 比对说明: %s" % (label, needle))
        # 只有后端明确返回 409 active_id_conflict 时才展示“未恢复 / 已阻止覆盖”。
        self.assertIn("active_id_conflict", js)
        self.assertIn("未恢复", js)

    def test_css_is_scoped_and_responsive(self):
        css = _read(CSS_PATH)
        self.assertGreaterEqual(css.count("@media"), 3, "需要多档响应式断点")
        self.assertRegex(css, r"@media\s*\(max-width:\s*900px\)")
        self.assertRegex(css, r"@media\s*\(max-width:\s*640px\)")
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn("var(--accent)", css)
        self.assertIn("var(--amber)", css)
        self.assertIn("var(--red)", css)
        self.assertIn(".trash-dialog", css)
        self.assertIn(".trash-item", css)
        self.assertIn(".trash-slip", css)
        # 样式应挂在 trash-page / trash-* 下，避免污染其它页面
        for line in css.splitlines():
            stripped = line.strip()
            if stripped.startswith("dialog.trash-dialog"):
                self.assertIn("trash", stripped)
        self.assertNotIn("@import", css, "不引入远程字体/样式")
        self.assertIsNone(re.search(r"url\(\s*['\"]?https?://", css), "不应加载远程资源")
        self.assertEqual(css.count("{"), css.count("}"), "CSS 大括号不配对")

    def test_js_dynamic_text_is_safe_and_scope_is_limited(self):
        js = _read(JS_PATH)
        # 不允许有任何 HTML 字符串注入风险的原语
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
            self.assertNotIn(sink, js, "trash.js 不应使用 %s 拼动态 HTML" % sink)
        self.assertIn("textContent", js)
        self.assertIn("createElement", js)

        # 只允许这些网络端点
        endpoints = set(re.findall(r"fetch\(\s*['\"]([^'\"]+)['\"]", js))
        self.assertEqual(endpoints, {"/api/config", "/api/trash", "/api/jobs/restore"},
                         "页面只读 /api/trash 并 POST 恢复；不应调用 /api/jobs/trash 或其它删除接口: %s" % endpoints)
        self.assertNotIn("/api/jobs/trash", js)
        self.assertNotIn("/api/jobs/delete", js)
        self.assertNotIn("/api/trash/purge", js)
        self.assertIsNone(re.search(r"method\s*:\s*['\"]DELETE['\"]", js), "不应出现 DELETE 请求")
        self.assertNotIn("setInterval", js, "不应有定时自动处理")
        self.assertNotIn("localStorage", js)
        self.assertNotIn("sessionStorage", js)

        # 认证与协议字段
        self.assertIn("X-Jobkit-Token", js)
        self.assertIn("capture_token", js)
        self.assertIn("on_conflict", js)
        self.assertIn("keep_both", js)
        self.assertIn("abort", js)
        self.assertIn("url_conflict", js)
        self.assertIn("active_id_conflict", js)
        self.assertIn("corrupt", js)
        self.assertIn("already_active", js)
        self.assertIn("trashed_at", js)
        self.assertIn("artifacts", js)
        self.assertIn("warnings", js)

        # 默认必须 abort；keep_both 只能由第二次明确确认的 data-mode 传入
        self.assertRegex(js, r"data-mode[\"']?\s*,\s*['\"]keep_both['\"]|getAttribute\(['\"]data-mode['\"]\)")
        self.assertIn("data-mode", js)
        self.assertIn("on_conflict: mode", js)

    def test_copy_states_no_real_data_access(self):
        for path in (HTML_PATH, JS_PATH, CSS_PATH):
            text = _read(path)
            self.assertNotIn("/Users/", text)
            self.assertNotIn("C:\\\\Users\\\\", text)


HARNESS = r'''
'use strict';
const fs = require('fs');
const vm = require('vm');

const jsPath = process.argv[2];
const htmlPath = process.argv[3];
const jsCode = fs.readFileSync(jsPath, 'utf8');
const htmlText = fs.readFileSync(htmlPath, 'utf8');

class ClassList {
  constructor(el) { this.el = el; }
  items() {
    const v = this.el.getAttribute('class') || '';
    return v.trim() ? v.trim().split(/\s+/) : [];
  }
  contains(name) { return this.items().indexOf(name) !== -1; }
  add() {
    const list = this.items();
    for (let i = 0; i < arguments.length; i++) {
      if (list.indexOf(arguments[i]) === -1) list.push(arguments[i]);
    }
    this.el.setAttribute('class', list.join(' '));
  }
  remove() {
    const drop = Array.prototype.slice.call(arguments);
    this.el.setAttribute('class', this.items().filter(function (c) { return drop.indexOf(c) === -1; }).join(' '));
  }
}

class TextNode {
  constructor(text) {
    this.nodeType = 3;
    this._text = String(text);
    this.parentNode = null;
  }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); }
}

class Element {
  constructor(tag) {
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this.attrs = Object.create(null);
    this.childNodes = [];
    this.parentNode = null;
    this.listeners = Object.create(null);
    this._classList = new ClassList(this);
  }
  get className() { return this.getAttribute('class') || ''; }
  set className(v) { this.setAttribute('class', String(v)); }
  get classList() { return this._classList; }
  get id() { return this.getAttribute('id') || ''; }
  set id(v) { this.setAttribute('id', String(v)); }
  get hidden() { return this.hasAttribute('hidden'); }
  set hidden(v) { if (v) this.setAttribute('hidden', ''); else this.removeAttribute('hidden'); }
  get disabled() { return this.hasAttribute('disabled'); }
  set disabled(v) { if (v) this.setAttribute('disabled', ''); else this.removeAttribute('disabled'); }
  get open() { return this.hasAttribute('open'); }
  set open(v) { if (v) this.setAttribute('open', ''); else this.removeAttribute('open'); }
  get children() { return this.childNodes.filter(function (n) { return n.nodeType === 1; }); }
  get firstChild() { return this.childNodes.length ? this.childNodes[0] : null; }
  get textContent() {
    return this.childNodes.map(function (n) { return n.textContent; }).join('');
  }
  set textContent(v) {
    this.childNodes = [];
    if (v !== null && v !== undefined && String(v) !== '') {
      this.appendChild(new TextNode(String(v)));
    }
  }
  setAttribute(name, value) { this.attrs[String(name).toLowerCase()] = String(value); }
  getAttribute(name) {
    const key = String(name).toLowerCase();
    return key in this.attrs ? this.attrs[key] : null;
  }
  hasAttribute(name) { return String(name).toLowerCase() in this.attrs; }
  removeAttribute(name) { delete this.attrs[String(name).toLowerCase()]; }
  appendChild(child) {
    if (child.parentNode && typeof child.parentNode.removeChild === 'function') {
      child.parentNode.removeChild(child);
    }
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
  querySelector(sel) { return querySelector(this, sel); }
  querySelectorAll(sel) { return querySelectorAll(this, sel); }
  closest(sel) {
    let node = this;
    while (node && node.nodeType === 1) {
      if (matches(node, sel)) return node;
      node = node.parentNode;
    }
    return null;
  }
  focus() {}
  showModal() { if (!this.open) this.open = true; }
  close() {
    if (this.open) {
      this.open = false;
      dispatch(this, 'close', {});
    }
  }
}

function parseAttributes(src, el) {
  const re = /([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
  let m;
  while ((m = re.exec(src || ''))) {
    const value = m[2] !== undefined ? m[2] : (m[3] !== undefined ? m[3] : (m[4] !== undefined ? m[4] : ''));
    el.setAttribute(m[1], value);
  }
}

function parseHTML(src) {
  const root = new Element('#document');
  const stack = [root];
  const voidTags = ['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'];
  const tokenRe = /<!--[\s\S]*?-->|<!doctype[^>]*>|<\/\s*([a-zA-Z][\w-]*)\s*>|<([a-zA-Z][\w-]*)((?:"[^"]*"|'[^']*'|[^>"'])*?)(\/?)>/gi;
  let last = 0;
  let m;
  while ((m = tokenRe.exec(src))) {
    const text = src.slice(last, m.index);
    last = tokenRe.lastIndex;
    if (text && text.trim()) stack[stack.length - 1].appendChild(new TextNode(text));
    if (m[0].indexOf('<!--') === 0 || /^<!doctype/i.test(m[0])) continue;
    if (m[1]) {
      const closeTag = m[1].toUpperCase();
      for (let i = stack.length - 1; i > 0; i--) {
        if (stack[i].tagName === closeTag) { stack.length = i; break; }
      }
    } else {
      const el = new Element(m[2]);
      parseAttributes(m[3] || '', el);
      stack[stack.length - 1].appendChild(el);
      const selfClosed = m[4] === '/' || voidTags.indexOf(m[2].toLowerCase()) !== -1;
      if (!selfClosed) stack.push(el);
    }
  }
  const tail = src.slice(last);
  if (tail && tail.trim()) stack[stack.length - 1].appendChild(new TextNode(tail));
  return root;
}

function matchesSimple(el, sel) {
  if (!el || el.nodeType !== 1) return false;
  let s = sel;
  const tagMatch = s.match(/^[a-zA-Z][\w-]*/);
  if (tagMatch) {
    if (el.tagName !== tagMatch[0].toUpperCase()) return false;
    s = s.slice(tagMatch[0].length);
  }
  while (s.length) {
    let m;
    if ((m = s.match(/^#([\w-]+)/))) {
      if (el.getAttribute('id') !== m[1]) return false;
      s = s.slice(m[0].length);
    } else if ((m = s.match(/^\.([\w-]+)/))) {
      if (!el.classList.contains(m[1])) return false;
      s = s.slice(m[0].length);
    } else if ((m = s.match(/^\[([\w-]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/))) {
      const name = m[1].toLowerCase();
      const value = m[2] !== undefined ? m[2] : (m[3] !== undefined ? m[3] : m[4]);
      if (!el.hasAttribute(name)) return false;
      if (value !== undefined && el.getAttribute(name) !== value) return false;
      s = s.slice(m[0].length);
    } else {
      return false;
    }
  }
  return true;
}

function matches(el, selector) {
  const groups = String(selector).split(',');
  for (let g = 0; g < groups.length; g++) {
    const parts = groups[g].trim().split(/\s+/).filter(Boolean);
    if (!parts.length) continue;
    let i = parts.length - 1;
    if (!matchesSimple(el, parts[i])) continue;
    let node = el;
    i -= 1;
    while (i >= 0 && node) {
      node = node.parentNode;
      while (node && !matchesSimple(node, parts[i])) node = node.parentNode;
      if (node) i -= 1;
    }
    if (i < 0) return true;
  }
  return false;
}

function walk(node, fn) {
  for (let i = 0; i < node.childNodes.length; i++) {
    const child = node.childNodes[i];
    if (child.nodeType === 1) {
      fn(child);
      walk(child, fn);
    }
  }
}

function querySelectorAll(root, selector) {
  const out = [];
  walk(root, function (node) { if (matches(node, selector)) out.push(node); });
  return out;
}

function querySelector(root, selector) {
  const all = querySelectorAll(root, selector);
  return all.length ? all[0] : null;
}

function makeDocument(root) {
  const docListeners = Object.create(null);
  return {
    readyState: 'complete',
    querySelector: function (sel) { return querySelector(root, sel); },
    querySelectorAll: function (sel) { return querySelectorAll(root, sel); },
    getElementById: function (id) { return querySelector(root, '#' + id); },
    createElement: function (tag) { return new Element(tag); },
    createTextNode: function (text) { return new TextNode(text); },
    addEventListener: function (type, fn) {
      if (!docListeners[type]) docListeners[type] = [];
      docListeners[type].push(fn);
    }
  };
}

function dispatch(target, type, extra) {
  const ev = Object.assign({
    type: type,
    target: target,
    currentTarget: null,
    defaultPrevented: false,
    preventDefault: function () { this.defaultPrevented = true; }
  }, extra || {});
  let node = target;
  while (node) {
    ev.currentTarget = node;
    const list = node.listeners && node.listeners[type];
    if (list) {
      for (let i = 0; i < list.length; i++) list[i].call(node, ev);
    }
    node = node.parentNode;
  }
  return ev;
}

function click(el) {
  if (!el || el.disabled) return null;
  return dispatch(el, 'click', {});
}

const waitTick = function () { return new Promise(function (resolve) { setImmediate(resolve); }); };
async function flush(n) {
  n = n || 8;
  for (let i = 0; i < n; i++) await waitTick();
}

const textOf = function (node) { return node ? node.textContent : ''; };
const hasText = function (node, sub) { return textOf(node).indexOf(sub) !== -1; };

function baseEntry(over) {
  return Object.assign({
    id: 'j1',
    title: '抖音运营主管',
    company: '晨光科技',
    location: '上海',
    salary: '20-30K',
    url: 'https://example.test/job/1',
    source: 'BOSS',
    status: '已评估',
    score: 8,
    verdict: '推荐',
    trashed_at: '2026-12-20T10:30:00+08:00',
    trashed_at_source: 'meta',
    artifacts: { report: true, resume: false, greeting: false, interview: false },
    active_exists: false,
    state: 'trashed',
    corrupt: false,
    warnings: []
  }, over || {});
}

const NO_ARTIFACTS = { report: false, resume: false, greeting: false, interview: false };
const CONFIG_BODY = { ok: true, capture_token: 'tok-abc', statuses: [], verdicts: [] };

const scenarios = {};

scenarios.list_render = {
  routes: function (url) {
    if (url === '/api/config') return { body: CONFIG_BODY };
    if (url === '/api/trash') {
      return {
        body: {
          ok: true, count: 3,
          warnings: ['回收站元数据缺失 1 条，已按文件修改时间估算', '<script>window.__xss=1</script> 提醒'],
          jobs: [
            baseEntry({
              id: 'j1', status: '已评估',
              title: '<img src=x onerror="window.__xss=1"> 抖音运营',
              trashed_at: '2026-12-20T10:30:00+08:00',
              artifacts: { report: true, resume: true, greeting: false, interview: true }
            }),
            baseEntry({
              id: 'j2', title: '千川投手', company: '星海互动', status: '待评估',
              state: 'conflict_same_id', active_exists: true,
              artifacts: NO_ARTIFACTS, trashed_at: '2026-12-18T09:00:00+08:00'
            }),
            baseEntry({
              id: 'j3', title: '内容负责人', company: '远山文化', status: '',
              corrupt: true, state: 'trashed', active_exists: false,
              artifacts: NO_ARTIFACTS, trashed_at_source: 'file_mtime',
              trashed_at: '2026-12-01T08:00:00',
              warnings: ['回收站岗位文件无法解析；文件仍保留，恢复会被拒绝']
            })
          ]
        }
      };
    }
    return { status: 404, body: { ok: false, error: 'unexpected ' + url } };
  },
  run: async function (env, assert) {
    const list = env.q('#trash-list');
    const items = list.children;
    assert(items.length === 3, '应渲染 3 条回收站岗位，实际 ' + items.length);
    assert(!list.hidden, '有数据时列表应可见');
    assert(env.q('#trash-empty').hidden, '有数据时空状态应隐藏');
    assert(env.q('#trash-loading').hidden, '加载完成后加载提示应隐藏');
    assert(env.q('#trash-error').hidden, '成功读取不应显示错误条');
    assert(env.q('#stat-total').textContent === '3', '统计总数应为 3，实际 ' + env.q('#stat-total').textContent);
    assert(env.q('#stat-conflict').textContent === '1', '同 ID 冲突统计应为 1，实际 ' + env.q('#stat-conflict').textContent);
    assert(env.q('#stat-corrupt').textContent === '1', '损坏统计应为 1，实际 ' + env.q('#stat-corrupt').textContent);
    assert(env.q('#stat-artifacts').textContent === '3', '关联资料统计应为 3，实际 ' + env.q('#stat-artifacts').textContent);

    // 动态文本安全：标题里的 <img onerror> 只能是文本，不能生成元素或事件属性。
    // 统一外壳的品牌 logo 是 2 张真实 img（桌面侧栏 + 手机顶栏），需排除后检查。
    assert(env.qa('img.yside-logo, img.tb-brand-mark').length === 2, '页面应只有 2 张品牌 logo img');
    assert(env.qa('img:not(.yside-logo):not(.tb-brand-mark)').length === 0, '岗位标题里的 <img> 不应被解析成元素');
    const badAttr = env.qa('*').filter(function (n) { return n.hasAttribute('onerror') || n.hasAttribute('onclick'); });
    assert(badAttr.length === 0, '不应出现内联事件属性');
    assert(hasText(items[0], '<img src=x onerror="window.__xss=1"> 抖音运营'), '标题原始文本应经 textContent 显示');
    assert(env.qa('script').length === 2, '不应动态注入 script 元素（页面自带 2 个脚本标签），实际 ' + env.qa('script').length);

    const pill = items[0].querySelector('.pill');
    assert(pill && pill.getAttribute('data-status') === '已评估' && pill.textContent === '已评估', '状态药丸应带 data-status=已评估');
    assert(hasText(items[0], '评估报告 · 有') && hasText(items[0], '定制简历 · 有') && hasText(items[0], '开场白 · 无'), '关联资料 chip 应区分有/无');
    assert(hasText(items[0], '2026-12-20T10:30:00+08:00'), '应显示 trashed_at 原始时间');
    assert(hasText(items[0], 'ID j1'), '应显示岗位 ID');
    assert(hasText(items[1], '同 ID 冲突') && hasText(items[1], '岗位库里已有同 ID 的岗位'), '冲突条目应显著说明岗位库里已有同 ID 岗位');
    assert(hasText(items[1], '两份内容是否一致尚未核对') && hasText(items[1], '相同则会按幂等恢复') && hasText(items[1], '不同则不会覆盖'), '冲突条目应说明由系统比对：相同可幂等恢复，不同不覆盖');
    assert(!hasText(items[1], '内容不同') && !hasText(items[1], '会被拒绝') && !hasText(items[1], '会被拦截'), '冲突条目不得预先断言内容不同或恢复必失败');
    const conflictBtn = items[1].querySelector('button[data-action="restore"]');
    assert(conflictBtn && !conflictBtn.disabled, '冲突条目应允许发起恢复，由后端比对（相同可成功 / 不同返回 409）');
    assert((conflictBtn.title || '').indexOf('系统比对') !== -1, '恢复按钮应说明由系统比对');
    const corruptBtn = items[2].querySelector('button[data-action="restore"]');
    assert(corruptBtn && corruptBtn.disabled, '损坏条目的恢复按钮应禁用');
    assert(hasText(items[2], '文件损坏') && hasText(items[2], '无法解析'), '损坏条目应显示损坏标记与后端 warnings');
    assert(hasText(items[2], '按文件修改时间推算'), 'file_mtime 时间来源应标注');
    assert(hasText(items[2], '不会被删除'), '损坏条目应说明原始文件不会被删除');

    const warnBox = env.q('#trash-warnings');
    assert(!warnBox.hidden && hasText(warnBox, '回收站读取提醒') && hasText(warnBox, '<script>window.__xss=1</script> 提醒'), '顶层 warnings 应显示且作为纯文本');
    const note = env.q('#trash-count-note').textContent;
    assert(note.indexOf('共 3 个岗位在回收站') !== -1 && note.indexOf('同 ID 冲突') !== -1 && note.indexOf('文件损坏') !== -1, '数量说明应汇总冲突/损坏：' + note);
    assert(env.callsFor('/api/jobs/restore').length === 0, '列表渲染不应发起任何恢复请求');
    assert(env.callsFor('/api/trash').length === 1, '应只拉取一次列表');
    assert(env.callsFor('/api/config').length === 1, '应读取一次令牌配置');
  }
};

scenarios.empty_state = {
  routes: function (url) {
    if (url === '/api/config') return { body: CONFIG_BODY };
    if (url === '/api/trash') return { body: { ok: true, jobs: [], count: 0, warnings: [] } };
    return { status: 404, body: { ok: false } };
  },
  run: async function (env, assert) {
    assert(env.q('#trash-list').hidden, '空列表时列表隐藏');
    assert(env.q('#trash-list').children.length === 0, '空列表不应有子项');
    assert(!env.q('#trash-empty').hidden, '空列表应显示空状态');
    assert(hasText(env.q('#trash-empty'), '回收站是空的'), '空状态应有说明');
    assert(env.q('#trash-error').hidden, '空列表不是错误');
    assert(env.q('#stat-total').textContent === '0', '空列表统计应为 0');
    assert(env.q('#stat-artifacts').textContent === '0', '空列表资料统计应为 0');
    assert(env.q('#trash-count-note').textContent.indexOf('共 0 个岗位在回收站') !== -1, '数量说明应显示 0');
  }
};

scenarios.load_error_and_retry = {
  routes: function (url) {
    if (url === '/api/config') return { body: CONFIG_BODY };
    if (url === '/api/trash') {
      if (this.fail) return { status: 500, body: { ok: false, error: '磁盘读取失败（虚构）' } };
      return { body: { ok: true, count: 1, warnings: [], jobs: [baseEntry({ id: 'j9', title: '恢复后可见岗位' })] } };
    }
    return { status: 404, body: { ok: false } };
  },
  fail: true,
  run: async function (env, assert) {
    const errBox = env.q('#trash-error');
    assert(!errBox.hidden, '读取失败应显示错误条');
    assert(hasText(errBox, '磁盘读取失败（虚构）'), '错误条应带后端 error 文案');
    assert(hasText(errBox, '不代表回收站是空的'), '读取失败不能被误当成空回收站');
    assert(env.q('#trash-empty').hidden, '读取失败时不能显示空状态');
    assert(env.q('#trash-list').hidden, '读取失败时列表隐藏');
    assert(env.q('#stat-total').textContent === '—', '读取失败时统计应显示 —，实际 ' + env.q('#stat-total').textContent);
    assert(env.q('#trash-loading').hidden, '失败后加载提示应结束');
    assert(!env.q('#trash-refresh').disabled, '失败后刷新按钮应可重试');

    this.fail = false;
    click(env.q('#trash-refresh'));
    await flush(12);
    assert(env.q('#trash-error').hidden, '重试成功后错误条应隐藏');
    const items = env.q('#trash-list').children;
    assert(items.length === 1 && hasText(items[0], '恢复后可见岗位'), '刷新后应展示新数据');
    assert(!env.q('#trash-list').hidden && env.q('#trash-empty').hidden, '刷新成功后列表可见、空状态隐藏');
    assert(env.q('#stat-total').textContent === '1', '重试成功后总数应更新为 1');
    assert(env.q('#trash-refresh').disabled === false, '刷新结束按钮恢复可用');
    assert(env.callsFor('/api/trash').length === 2, '刷新应再次请求 GET /api/trash');
  }
};

scenarios.corrupt_no_restore = {
  routes: function (url) {
    if (url === '/api/config') return { body: CONFIG_BODY };
    if (url === '/api/trash') {
      return {
        body: {
          ok: true, count: 1, warnings: [],
          jobs: [baseEntry({
            id: 'jc', title: '损坏岗位', corrupt: true, artifacts: NO_ARTIFACTS,
            warnings: ['回收站岗位文件无法解析；文件仍保留，恢复会被拒绝']
          })]
        }
      };
    }
    return { status: 404, body: { ok: false } };
  },
  run: async function (env, assert) {
    const item = env.q('#trash-list').children[0];
    const btn = item.querySelector('button[data-action="restore"]');
    assert(btn && btn.disabled === true, '损坏条目按钮必须禁用');
    assert(hasText(btn, '无法恢复'), '按钮文案应说明无法恢复');
    assert(hasText(item, '文件仍保留') || hasText(item, '没有被删除'), '应说明文件不会被删除');
    assert(hasText(item, '无法解析'), '应展示后端 warnings 原文');
    const ev = click(btn);
    assert(ev === null, '禁用按钮不应触发点击');
    await flush(8);
    assert(!env.q('#restore-dialog').open, '损坏条目点击后不应打开恢复对话框');
    assert(env.callsFor('/api/jobs/restore').length === 0, '损坏条目不应对后端发起恢复请求');
    assert(env.q('#trash-list').children.length === 1, '损坏条目仍显示在列表');
  }
};

scenarios.restore_confirm_success = {
  routes: function (url, options) {
    if (url === '/api/config') return { body: CONFIG_BODY };
    if (url === '/api/trash') {
      return {
        body: {
          ok: true, count: 2, warnings: [],
          jobs: [
            baseEntry({ id: 'j1', title: '要恢复的岗位', artifacts: { report: true, resume: false, greeting: false, interview: false } }),
            baseEntry({ id: 'j2', title: '留在回收站的岗位', artifacts: NO_ARTIFACTS })
          ]
        }
      };
    }
    if (url === '/api/jobs/restore') {
      return {
        body: {
          ok: true, id: 'j1', restored: true, already_active: false, on_conflict: 'abort',
          job: { id: 'j1', title: '要恢复的岗位' }, url_conflicts: [],
          warnings: ['恢复成功，但 meta 文件未能写回']
        }
      };
    }
    return { status: 404, body: { ok: false } };
  },
  run: async function (env, assert) {
    const dlg = env.q('#restore-dialog');
    let btn = env.q('#trash-list').children[0].querySelector('button[data-action="restore"]');
    assert(btn && !btn.disabled, '普通条目恢复按钮应可用');

    click(btn);
    await flush(6);
    assert(dlg.open === true, '点击恢复应打开确认对话框');
    assert(hasText(env.q('#restore-dialog-title'), '恢复这个岗位'), '确认框标题应明确');
    assert(hasText(env.q('#restore-dialog-body'), '评估报告'), '确认框应列出仍保留的资料');
    assert(hasText(env.q('#restore-dialog-body'), '这一步只恢复岗位本身'), '确认框应说明范围');
    assert(env.q('#restore-confirm-btn').getAttribute('data-mode') === 'abort', '首次确认必须是 abort 模式');

    // 点遮罩关闭：不发送请求
    click(dlg);
    await flush(4);
    assert(!dlg.open, '点击遮罩应关闭对话框');
    assert(env.callsFor('/api/jobs/restore').length === 0, '取消不应发送恢复请求');

    // 再次打开后点「取消」
    click(btn);
    await flush(4);
    assert(dlg.open, '再次点击应重新打开对话框');
    const cancel = dlg.querySelector('button[data-role="cancel"]');
    assert(cancel && hasText(cancel, '取消'), '应有取消按钮');
    click(cancel);
    await flush(4);
    assert(!dlg.open, '点取消应关闭对话框');
    assert(env.callsFor('/api/jobs/restore').length === 0, '取消不应发送恢复请求');
    assert(env.q('#trash-list').children.length === 2, '取消后列表不变');

    // 第三次确认恢复
    click(btn);
    await flush(4);
    click(env.q('#restore-confirm-btn'));
    await flush(14);

    const posts = env.callsFor('/api/jobs/restore');
    assert(posts.length === 1, '确认后应只发送一次恢复请求，实际 ' + posts.length);
    const opts = posts[0].options;
    assert(opts.method === 'POST', '恢复请求必须是 POST');
    assert(opts.headers['X-Jobkit-Token'] === 'tok-abc', '恢复请求必须带 X-Jobkit-Token: ' + JSON.stringify(opts.headers));
    let body = null;
    try { body = JSON.parse(opts.body); } catch (e) { assert(false, '请求体不是 JSON: ' + opts.body); }
    assert(body && body.id === 'j1' && body.on_conflict === 'abort', '首次请求体应为 {id:j1, on_conflict:abort}，实际 ' + opts.body);

    assert(!dlg.open, '恢复成功后应关闭对话框');
    const items = env.q('#trash-list').children;
    assert(items.length === 1, '成功后列表应移除该项，剩余 1 条，实际 ' + items.length);
    assert(!hasText(env.q('#trash-list'), '要恢复的岗位'), '已恢复岗位不应再出现在列表');
    assert(env.q('#stat-total').textContent === '1', '成功后总数应更新为 1');
    const feedback = env.q('#trash-feedback');
    assert(!feedback.hidden && hasText(feedback, '已恢复到岗位库'), '成功后应显示操作反馈');
    assert(hasText(feedback, '恢复成功，但 meta 文件未能写回'), '后端 warnings 应显示在反馈里');
    const toast = env.q('#toast');
    assert(hasText(toast, '已恢复到岗位库') && toast.classList.contains('show'), '成功后应弹出 toast');
    assert(env.q('#trash-warnings').hidden, '成功恢复不应把后端 warnings 混入读取提醒');
  }
};

scenarios.restore_keep_both_flow = {
  routes: function (url, options) {
    if (url === '/api/config') return { body: CONFIG_BODY };
    if (url === '/api/trash') {
      return {
        body: {
          ok: true, count: 1, warnings: [],
          jobs: [baseEntry({ id: 'j2', title: '同链接岗位副本', company: '副本公司', artifacts: NO_ARTIFACTS })]
        }
      };
    }
    if (url === '/api/jobs/restore') {
      let body = {};
      try { body = JSON.parse(options.body || '{}'); } catch (e) {}
      if (body.on_conflict === 'keep_both') {
        return {
          body: {
            ok: true, id: 'j2', restored: true, already_active: false, on_conflict: 'keep_both',
            job: { id: 'j2' },
            url_conflicts: [{ id: 'j0', title: '已有同链接岗位', company: '同链接公司', url: 'https://example.test/job/2' }],
            warnings: ['岗位库中现在保留两份同链接岗位（j0 与 j2）']
          }
        };
      }
      return {
        status: 409,
        body: {
          ok: false, code: 'url_conflict',
          error: '正常岗位里已有同链接的岗位（j0），未恢复；确认要保留两份可显式使用 on_conflict=keep_both 重试',
          id: 'j2',
          conflicts: [{ id: 'j0', title: '已有同链接岗位', company: '同链接公司', url: 'https://example.test/job/2', reason: 'same_url' }]
        }
      };
    }
    return { status: 404, body: { ok: false } };
  },
  run: async function (env, assert) {
    const dlg = env.q('#restore-dialog');
    click(env.q('#trash-list').children[0].querySelector('button[data-action="restore"]'));
    await flush(4);
    click(env.q('#restore-confirm-btn'));
    await flush(14);

    let posts = env.callsFor('/api/jobs/restore');
    assert(posts.length === 1, 'url_conflict 后不能自动重试 keep_both，实际请求数 ' + posts.length);
    assert(JSON.parse(posts[0].options.body).on_conflict === 'abort', '第一次必须是 abort');
    assert(dlg.open === true, '同链接冲突后对话框应保持打开等待确认');
    assert(hasText(env.q('#restore-dialog-title'), '保留两份'), '冲突确认标题应问是否保留两份');
    assert(hasText(dlg, '正常岗位里已有同链接的岗位'), '应展示后端 url_conflict 说明');
    assert(hasText(dlg, '已有同链接岗位') && hasText(dlg, 'j0'), '应列出冲突岗位 id/标题');
    assert(hasText(dlg, '原有岗位不会被覆盖'), '应明确原有岗位不被覆盖');
    let kb = env.q('#restore-keep-both-btn');
    assert(kb && kb.getAttribute('data-mode') === 'keep_both', '必须提供显式的 keep_both 二次确认按钮');
    assert(hasText(kb, '保留两份并恢复'), '按钮文案应为「保留两份并恢复」');

    // 取消：不恢复、不重试
    click(dlg.querySelector('button[data-role="cancel"]'));
    await flush(6);
    assert(!dlg.open, '取消后对话框关闭');
    assert(env.callsFor('/api/jobs/restore').length === 1, '取消后不应有额外请求');
    assert(env.q('#trash-list').children.length === 1, '取消后回收站条目仍在');

    // 再次走一遍：确认 abort → 409 → 明确点 keep_both
    click(env.q('#trash-list').children[0].querySelector('button[data-action="restore"]'));
    await flush(4);
    click(env.q('#restore-confirm-btn'));
    await flush(14);
    posts = env.callsFor('/api/jobs/restore');
    assert(posts.length === 2, '重新确认后应再次 abort，实际 ' + posts.length);
    assert(JSON.parse(posts[1].options.body).on_conflict === 'abort', '第二次仍先试 abort');
    assert(hasText(dlg, '保留两份'), '再次 409 后应回到保留两份确认步骤');
    kb = env.q('#restore-keep-both-btn');
    assert(kb && !kb.disabled, 'keep_both 按钮应可用');
    click(kb);
    await flush(14);

    posts = env.callsFor('/api/jobs/restore');
    assert(posts.length === 3, '显式确认后应发出第三次请求，实际 ' + posts.length);
    const third = JSON.parse(posts[2].options.body);
    assert(third.id === 'j2' && third.on_conflict === 'keep_both', '第三次请求必须是 {id:j2, on_conflict:keep_both}，实际 ' + posts[2].options.body);
    assert(posts[2].options.headers['X-Jobkit-Token'] === 'tok-abc', 'keep_both 请求也要带令牌');

    assert(!dlg.open, 'keep_both 成功后应关闭对话框');
    assert(env.q('#trash-list').children.length === 0 && env.q('#trash-list').hidden, '成功后回收站列表为空');
    assert(!env.q('#trash-empty').hidden, '恢复完最后一项后应显示空状态');
    assert(env.q('#stat-total').textContent === '0', '成功后总数应为 0');
    const feedback = env.q('#trash-feedback');
    assert(!feedback.hidden && hasText(feedback, '保留两份同链接岗位'), '反馈应说明保留了两份');
    assert(hasText(feedback, '现在保留两份同链接岗位'), '应显示后端 keep_both 的 warnings');
    assert(hasText(env.q('#toast'), '保留两份'), 'toast 应提示保留两份');
  }
};

scenarios.active_id_conflict_blocked = {
  routes: function (url) {
    if (url === '/api/config') return { body: CONFIG_BODY };
    if (url === '/api/trash') {
      return {
        body: {
          ok: true, count: 1, warnings: [],
          jobs: [baseEntry({
            id: 'j3', title: '回收站里的抖音主管', company: '回收站公司',
            state: 'conflict_same_id', active_exists: true, artifacts: NO_ARTIFACTS
          })]
        }
      };
    }
    if (url === '/api/jobs/restore') {
      return {
        status: 409,
        body: {
          ok: false, code: 'active_id_conflict',
          error: '正常列表里已有同 ID 岗位且内容与回收站副本不同，拒绝覆盖；两份都保留，请核对后再处理',
          id: 'j3', conflict: 'same_id_different_content', active_exists: true, trash_exists: true,
          trash_title: '回收站里的抖音主管', trash_company: '回收站公司'
        }
      };
    }
    return { status: 404, body: { ok: false } };
  },
  run: async function (env, assert) {
    const dlg = env.q('#restore-dialog');
    const item = env.q('#trash-list').children[0];
    assert(hasText(item, '同 ID 冲突'), '列表应主动标出同 ID 冲突');
    assert(hasText(item, '岗位库里已有同 ID 的岗位'), '列表应说明岗位库已有同 ID 岗位');
    assert(hasText(item, '两份内容是否一致尚未核对') && hasText(item, '相同则会按幂等恢复') && hasText(item, '不同则不会覆盖'), '列表应说明由系统比对、相同恢复、不同不覆盖');
    assert(!hasText(item, '内容不同') && !hasText(item, '会被拒绝') && !hasText(item, '会被拦截'), '列表不得预先断言内容不同或恢复必失败');

    click(item.querySelector('button[data-action="restore"]'));
    await flush(4);
    assert(dlg.open, '冲突条目应打开确认框');
    assert(hasText(dlg, '已有同 ID 的岗位') && hasText(dlg, '内容是否一致尚未核对'), '确认框应说明同 ID 已存在、内容待比对');
    assert(hasText(dlg, '相同则按幂等恢复') && hasText(dlg, '不同则不会覆盖'), '确认框应说明相同则恢复、不同不覆盖');
    assert(!hasText(dlg, '同 ID 且内容不同') && !hasText(dlg, '会被拒绝'), '确认框不得预先断言内容不同或恢复必失败');
    click(env.q('#restore-confirm-btn'));
    await flush(14);

    const posts = env.callsFor('/api/jobs/restore');
    assert(posts.length === 1, '同 ID 冲突后不得自动重试，实际请求数 ' + posts.length);
    assert(JSON.parse(posts[0].options.body).on_conflict === 'abort', '同 ID 冲突只能用 abort 探测，不能传 keep_both');
    assert(dlg.open === true, '被拦截后对话框应停留展示原因');
    assert(hasText(env.q('#restore-dialog-title'), '未恢复'), '标题应明确未恢复');
    assert(hasText(dlg, '正常列表里已有同 ID 岗位'), '应展示后端错误原文');
    assert(hasText(dlg, '两份都保留'), '应说明两份都保留');
    assert(hasText(dlg, '回收站里的抖音主管'), '应展示冲突中的回收站岗位信息');
    assert(env.qa('[data-mode="keep_both"]').length === 0, '同 ID 冲突绝不能提供 keep_both 按钮');
    assert(!hasText(dlg, '保留两份并恢复'), '同 ID 冲突不能出现「保留两份并恢复」按钮');
    assert(!env.q('#restore-confirm-btn'), '拦截后不应保留可重试的确认按钮');
    assert(env.q('#trash-list').children.length === 1, '拦截后回收站条目仍在');
    assert(env.q('#stat-total').textContent === '1', '拦截后统计不变');
    assert(env.q('#trash-feedback').hidden, '拦截不应显示成功反馈');

    const closeBtn = dlg.querySelector('button[data-role="cancel"]');
    assert(closeBtn && hasText(closeBtn, '知道了'), '应提供「知道了」关闭按钮');
    click(closeBtn);
    await flush(4);
    assert(!dlg.open, '点知道了应关闭对话框');
    assert(env.q('#trash-list').children.length === 1, '关闭后回收站条目仍在');
  }
};

scenarios.forbidden_token_error = {
  routes: function (url) {
    if (url === '/api/config') return { body: CONFIG_BODY };
    if (url === '/api/trash') {
      return {
        body: {
          ok: true, count: 1, warnings: [],
          jobs: [baseEntry({ id: 'j4', title: '令牌错误时保留的岗位', artifacts: NO_ARTIFACTS })]
        }
      };
    }
    if (url === '/api/jobs/restore') {
      return { status: 403, body: { ok: false, code: 'forbidden', error: '操作令牌不对，请刷新工作台页面后再试' } };
    }
    return { status: 404, body: { ok: false } };
  },
  run: async function (env, assert) {
    const dlg = env.q('#restore-dialog');
    click(env.q('#trash-list').children[0].querySelector('button[data-action="restore"]'));
    await flush(4);
    click(env.q('#restore-confirm-btn'));
    await flush(14);

    const posts = env.callsFor('/api/jobs/restore');
    assert(posts.length === 1, '403 后不应自动重试');
    assert(posts[0].options.headers['X-Jobkit-Token'] === 'tok-abc', '请求应带读取到的令牌');
    assert(dlg.open === true, '403 后应显示错误说明');
    assert(hasText(env.q('#restore-dialog-title'), '操作令牌不对'), '标题应指出令牌问题');
    assert(hasText(dlg, '操作令牌不对，请刷新工作台页面后再试'), '应显示后端 403 文案');
    assert(env.callsFor('/api/config').length >= 2, '403 后应重新读取令牌');
    assert(env.q('#trash-list').children.length === 1, '403 后条目仍在回收站');
    assert(env.q('#stat-total').textContent === '1', '403 后统计不变');
    assert(env.q('#trash-feedback').hidden, '403 不应显示成功反馈');
    const closeBtn = dlg.querySelector('button[data-role="cancel"]');
    assert(closeBtn && hasText(closeBtn, '关闭'), '403 后应只有关闭按钮');
    assert(!env.q('#restore-confirm-btn'), '403 后不应残留确认按钮');
    click(closeBtn);
    await flush(4);
    assert(!dlg.open, '关闭后对话框收起');
  }
};

scenarios.network_failure = {
  routes: function (url) {
    if (url === '/api/config') return { body: CONFIG_BODY };
    if (url === '/api/trash') {
      return {
        body: {
          ok: true, count: 1, warnings: [],
          jobs: [baseEntry({ id: 'j5', title: '网络失败时保留的岗位', artifacts: NO_ARTIFACTS })]
        }
      };
    }
    if (url === '/api/jobs/restore') return { networkError: 'connect ECONNREFUSED 127.0.0.1:8765' };
    return { status: 404, body: { ok: false } };
  },
  run: async function (env, assert) {
    const dlg = env.q('#restore-dialog');
    click(env.q('#trash-list').children[0].querySelector('button[data-action="restore"]'));
    await flush(4);
    click(env.q('#restore-confirm-btn'));
    await flush(14);

    const posts = env.callsFor('/api/jobs/restore');
    assert(posts.length === 1, '网络失败不应自动重试');
    assert(dlg.open === true, '网络失败后应留在对话框中说明');
    assert(hasText(env.q('#restore-dialog-title'), '恢复没有完成'), '网络失败标题应说明未完成');
    assert(hasText(dlg, '网络请求失败'), '应提示网络请求失败');
    assert(hasText(dlg, 'ECONNREFUSED'), '应带上失败原因');
    assert(hasText(dlg, '回收站条目没有变化') || hasText(dlg, '回收站条目没有变'), '应说明条目未变');
    assert(env.q('#trash-list').children.length === 1, '网络失败后条目仍在');
    assert(env.q('#trash-feedback').hidden, '网络失败不应显示成功反馈');
    const btn = dlg.querySelector('button[data-role="cancel"]');
    assert(btn && hasText(btn, '关闭'), '应可关闭错误说明');
    click(btn);
    await flush(4);
    assert(!dlg.open, '关闭错误对话框');
  }
};

scenarios.already_active_dedupe = {
  routes: function (url) {
    if (url === '/api/config') return { body: CONFIG_BODY };
    if (url === '/api/trash') {
      return {
        body: {
          ok: true, count: 1, warnings: [],
          jobs: [baseEntry({ id: 'j6', title: '岗位库里已有副本的岗位', active_exists: true, artifacts: NO_ARTIFACTS })]
        }
      };
    }
    if (url === '/api/jobs/restore') {
      return {
        body: {
          ok: true, id: 'j6', restored: true, already_active: true, on_conflict: 'abort',
          job: { id: 'j6' }, url_conflicts: [], warnings: ['已清理回收站中的重复副本']
        }
      };
    }
    return { status: 404, body: { ok: false } };
  },
  run: async function (env, assert) {
    const item = env.q('#trash-list').children[0];
    assert(hasText(item, '岗位库里已有同 ID 的岗位'), 'active_exists 应在列表提示');
    assert(hasText(item, '两份内容是否一致尚未核对') && hasText(item, '由系统比对'), '列表应说明内容待恢复时比对');
    assert(!hasText(item, '内容不同') && !hasText(item, '会被拒绝') && !hasText(item, '会被拦截'), '列表不得预先断言内容不同或恢复必失败');
    click(item.querySelector('button[data-action="restore"]'));
    await flush(4);
    assert(hasText(env.q('#restore-dialog-body'), '已有同 ID 的岗位') && hasText(env.q('#restore-dialog-body'), '内容是否一致尚未核对'), '确认框应说明已有同 ID 副本、内容待比对');
    assert(hasText(env.q('#restore-dialog-body'), '相同') && hasText(env.q('#restore-dialog-body'), '不同'), '确认框应说明相同与不同两种结果');
    assert(!hasText(env.q('#restore-dialog-body'), '内容一致') && !hasText(env.q('#restore-dialog-body'), '内容不同'), '确认框不得预先断言内容一致或不同');
    click(env.q('#restore-confirm-btn'));
    await flush(14);
    const posts = env.callsFor('/api/jobs/restore');
    assert(posts.length === 1 && JSON.parse(posts[0].options.body).on_conflict === 'abort', 'already_active 流程使用 abort');
    assert(env.q('#trash-list').children.length === 0, 'already_active 后应移除回收站副本');
    assert(!env.q('#trash-feedback').hidden && hasText(env.q('#trash-feedback'), '已清理回收站里的重复副本'), '反馈应说明只清理了回收站副本');
    assert(hasText(env.q('#trash-feedback'), '内容相同的同 ID 岗位'), '反馈应说明后端确认内容相同、按幂等恢复处理');
    assert(hasText(env.q('#trash-feedback'), '已清理回收站中的重复副本'), '应显示后端 warnings');
  }
};

scenarios.same_id_compare_restore_success = {
  routes: function (url) {
    if (url === '/api/config') return { body: CONFIG_BODY };
    if (url === '/api/trash') {
      return {
        body: {
          ok: true, count: 1, warnings: [],
          jobs: [baseEntry({
            id: 'j8', title: '同 ID 内容相同的岗位', company: '同舟科技',
            state: 'conflict_same_id', active_exists: true, artifacts: NO_ARTIFACTS
          })]
        }
      };
    }
    if (url === '/api/jobs/restore') {
      return {
        body: {
          ok: true, id: 'j8', restored: true, already_active: true, on_conflict: 'abort',
          job: { id: 'j8' }, url_conflicts: [], warnings: ['已清理回收站中的重复副本']
        }
      };
    }
    return { status: 404, body: { ok: false } };
  },
  run: async function (env, assert) {
    const dlg = env.q('#restore-dialog');
    const item = env.q('#trash-list').children[0];
    assert(env.q('#stat-conflict').textContent === '1', '同 ID 条目应计入同 ID 统计');
    assert(hasText(item, '岗位库里已有同 ID 的岗位'), '列表应说明岗位库已有同 ID 岗位');
    assert(hasText(item, '两份内容是否一致尚未核对'), '列表应说明两份内容待比对，而非已判定不同');
    assert(!hasText(item, '内容不同') && !hasText(item, '会被拒绝') && !hasText(item, '会被拦截'), '列表不应预先断言内容不同或恢复必失败');
    const btn = item.querySelector('button[data-action="restore"]');
    assert(btn && !btn.disabled, '同 ID 条目应可发起恢复，由后端比对');

    click(btn);
    await flush(4);
    assert(dlg.open, '同 ID 条目应打开确认框');
    assert(hasText(dlg, '已有同 ID 的岗位') && hasText(dlg, '内容是否一致尚未核对'), '确认框应说明同 ID 已存在、内容待比对');
    assert(hasText(dlg, '相同则按幂等恢复') && hasText(dlg, '不同则不会覆盖'), '确认框应说明相同恢复、不同不覆盖');
    assert(!hasText(dlg, '同 ID 且内容不同') && !hasText(dlg, '会被拒绝'), '确认框不应预先断言内容不同或恢复必失败');

    click(env.q('#restore-confirm-btn'));
    await flush(14);
    const posts = env.callsFor('/api/jobs/restore');
    assert(posts.length === 1, '应只发送一次恢复请求，实际 ' + posts.length);
    const body = JSON.parse(posts[0].options.body);
    assert(body.id === 'j8' && body.on_conflict === 'abort', '首次恢复应以 abort 交由后端比对，实际 ' + posts[0].options.body);
    assert(env.qa('[data-mode="keep_both"]').length === 0, '同 ID 幂等恢复不应出现 keep_both 选项');
    assert(!dlg.open, '内容相同时幂等恢复成功，应关闭确认框');
    assert(env.q('#trash-list').children.length === 0, '幂等恢复后应移除回收站里的同 ID 副本');
    assert(env.q('#stat-total').textContent === '0' && env.q('#stat-conflict').textContent === '0', '成功后统计应归零');
    const feedback = env.q('#trash-feedback');
    assert(!feedback.hidden && hasText(feedback, '内容相同的同 ID 岗位'), '反馈应说明后端确认内容相同、按幂等恢复处理');
    assert(hasText(feedback, '已清理回收站里的重复副本') && hasText(feedback, '岗位库未改动'), '反馈应说明只清理了回收站副本、岗位库未改动');
    assert(hasText(feedback, '已清理回收站中的重复副本'), '应展示后端 warnings');
    assert(hasText(env.q('#toast'), '内容相同的同 ID 岗位'), 'toast 应提示幂等恢复结果');
  }
};

scenarios.not_trashed_stale = {
  gone: false,
  routes: function (url) {
    if (url === '/api/config') return { body: CONFIG_BODY };
    if (url === '/api/trash') {
      if (this.gone) return { body: { ok: true, jobs: [], count: 0, warnings: [] } };
      return {
        body: {
          ok: true, count: 1, warnings: [],
          jobs: [baseEntry({ id: 'j7', title: '已被别处恢复的岗位', artifacts: NO_ARTIFACTS })]
        }
      };
    }
    if (url === '/api/jobs/restore') {
      this.gone = true;
      return {
        status: 409,
        body: { ok: false, code: 'not_trashed', error: '岗位不在回收站里，无法恢复（可能已被恢复）', id: 'j7' }
      };
    }
    return { status: 404, body: { ok: false } };
  },
  run: async function (env, assert) {
    const dlg = env.q('#restore-dialog');
    click(env.q('#trash-list').children[0].querySelector('button[data-action="restore"]'));
    await flush(4);
    click(env.q('#restore-confirm-btn'));
    await flush(16);

    assert(dlg.open === true, 'not_trashed 后应在对话框说明');
    assert(hasText(env.q('#restore-dialog-title'), '岗位可能已不在回收站'), '标题应说明岗位可能已不在回收站');
    assert(hasText(dlg, '岗位不在回收站里'), '应展示后端 error 文案');
    assert(env.callsFor('/api/trash').length === 2, 'not_trashed 后应自动刷新一次列表');
    assert(env.q('#trash-list').children.length === 0 && env.q('#trash-list').hidden, '刷新后过期条目应从列表移除');
    assert(!env.q('#trash-empty').hidden, '刷新后列表为空应显示空状态');
    assert(env.q('#stat-total').textContent === '0', '刷新后统计应为 0');
    const closeBtn = dlg.querySelector('button[data-role="cancel"]');
    click(closeBtn);
    await flush(4);
    assert(!dlg.open, '关闭后对话框收起');
    assert(!env.q('#trash-empty').hidden, '关闭后空状态仍在');
  }
};

scenarios.refresh_updates = {
  phase: 0,
  routes: function (url) {
    if (url === '/api/config') return { body: CONFIG_BODY };
    if (url === '/api/trash') {
      if (this.phase === 0) {
        return { body: { ok: true, count: 1, warnings: [], jobs: [baseEntry({ id: 'j8', title: '第一次读取的岗位', artifacts: NO_ARTIFACTS })] } };
      }
      return {
        body: {
          ok: true, count: 2, warnings: [],
          jobs: [
            baseEntry({ id: 'j8', title: '第一次读取的岗位', artifacts: NO_ARTIFACTS }),
            baseEntry({ id: 'j9', title: '刷新后新增的岗位', artifacts: NO_ARTIFACTS })
          ]
        }
      };
    }
    return { status: 404, body: { ok: false } };
  },
  run: async function (env, assert) {
    assert(env.q('#trash-list').children.length === 1, '初始应有 1 条');
    this.phase = 1;
    click(env.q('#trash-refresh'));
    await flush(12);
    const items = env.q('#trash-list').children;
    assert(items.length === 2, '刷新后应有 2 条且不重复渲染，实际 ' + items.length);
    assert(hasText(items[0], '第一次读取的岗位') && hasText(items[1], '刷新后新增的岗位'), '刷新后展示最新列表');
    assert(env.q('#stat-total').textContent === '2', '刷新后总数应为 2');
    assert(env.callsFor('/api/trash').length === 2, '刷新应再次 GET /api/trash');
    assert(!env.q('#trash-refresh').disabled, '刷新完按钮可用');
    assert(env.q('#trash-loading').hidden, '刷新后加载提示隐藏');
  }
};

async function runScenario(name) {
  const opts = scenarios[name];
  const root = parseHTML(htmlText);
  const document = makeDocument(root);
  const calls = [];
  const fetch = async function (url, options) {
    const record = { url: String(url), options: options || {} };
    calls.push(record);
    const spec = opts.routes.call(opts, String(url), options || {}, calls);
    if (spec && spec.networkError) throw new Error(spec.networkError);
    const status = spec && spec.status ? spec.status : 200;
    return {
      ok: status >= 200 && status < 300,
      status: status,
      json: async function () { return spec ? spec.body : { ok: true }; }
    };
  };
  const timers = [];
  const sandbox = {
    console: console,
    fetch: fetch,
    document: document,
    setTimeout: function (fn, ms) { timers.push(fn); return timers.length; },
    clearTimeout: function () {}
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  try {
    vm.runInContext(jsCode, sandbox, { filename: 'trash.js' });
  } catch (err) {
    return { ok: false, failures: ['脚本执行失败: ' + (err && err.stack || err)] };
  }

  const env = {
    document: document,
    root: root,
    calls: calls,
    q: function (sel) { return querySelector(root, sel); },
    qa: function (sel) { return querySelectorAll(root, sel); },
    click: click,
    flush: flush,
    callsFor: function (url) { return calls.filter(function (c) { return c.url === url; }); }
  };

  const failures = [];
  const assert = function (cond, msg) { if (!cond) failures.push(String(msg)); };

  await flush(12);
  try {
    await opts.run.call(opts, env, assert);
  } catch (err) {
    failures.push('场景执行异常: ' + (err && err.stack || err));
  }
  return { ok: failures.length === 0, failures: failures };
}

(async function () {
  const results = {};
  const names = Object.keys(scenarios);
  for (let i = 0; i < names.length; i++) {
    const name = names[i];
    try {
      results[name] = await runScenario(name);
    } catch (err) {
      results[name] = { ok: false, failures: ['HARNESS 异常: ' + (err && err.stack || err)] };
    }
  }
  const failed = names.filter(function (n) { return !results[n].ok; });
  console.log('TRASH_UI_RESULT ' + JSON.stringify({ total: names.length, failed: failed, results: results }));
  process.exit(failed.length ? 1 : 0);
})();
'''


@unittest.skipUnless(NODE, "需要 Node.js 才能运行回收站页面行为测试")
class TrashBehaviorTests(unittest.TestCase):
    results = {}
    error = None

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / "trash_ui_harness.js"
            harness.write_text(HARNESS, encoding="utf-8")
            proc = subprocess.run(
                [NODE, str(harness), str(JS_PATH), str(HTML_PATH)],
                capture_output=True, text=True, timeout=120,
            )
        payload = None
        for line in proc.stdout.splitlines():
            if line.startswith("TRASH_UI_RESULT "):
                payload = json.loads(line[len("TRASH_UI_RESULT "):])
        if payload is None:
            cls.error = "harness 未输出结果（exit=%s）\nstdout:\n%s\nstderr:\n%s" % (
                proc.returncode, proc.stdout[-3000:], proc.stderr[-3000:])
            return
        cls.results = payload.get("results", {})
        if proc.returncode != 0:
            cls.error = "harness 报告失败场景: %s" % (payload.get("failed"),)
            # 仍保留 results 以便逐个场景断言

    def test_harness_ran(self):
        self.assertIsNone(self.error, self.error or "")
        self.assertTrue(self.results, "未得到任何场景结果")

    def test_scenarios(self):
        expected = [
            "list_render", "empty_state", "load_error_and_retry", "corrupt_no_restore",
            "restore_confirm_success", "restore_keep_both_flow", "active_id_conflict_blocked",
            "same_id_compare_restore_success",
            "forbidden_token_error", "network_failure", "already_active_dedupe",
            "not_trashed_stale", "refresh_updates",
        ]
        for name in expected:
            with self.subTest(scenario=name):
                self.assertIn(name, self.results, "缺少场景结果: %s" % name)
                result = self.results[name]
                self.assertTrue(result.get("ok"), "%s 失败: %s" % (name, result.get("failures")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
