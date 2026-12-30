#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回收站 × CRM 的界面回归测试（ui/tracker.js / ui/tracker.css）。

全部在临时目录 fixture 上运行，不碰真实 data/，不启动招聘站，只用标准库 + 本机 node。
用真实 crm_state() 生成 fixture，再把 ui/tracker.js 放进一个轻量 DOM 里执行，验证：

- 旧岗位（已回收 / 已不存在）在联系人、任务、面试、Today、资料、产物、时间线里
  只作只读标记显示（「已回收」/「原关联岗位已不存在」），不会生成 /job/<旧id> 链接，
  也不会出现在看板、状态修改、跟进建议等活跃岗位入口；
- 只打开页面不写任何东西（没有 POST）；
- 编辑旧联系人并保存时原样保留旧关联；只有显式取消勾选旧关联才会发
  remove_linked_job_ids；
- 编辑时还是活跃、保存前才被回收的岗位：用户取消勾选后同样要显式发
  remove_linked_job_ids，不能因为渲染时没有 stale 标记就静默保留；
- 新增联系人 / 任务 / 面试的岗位候选只有活跃岗位；
- 挂在旧岗位上的任务可完成、可修改；面试可改状态、可编辑；原 job_id 不丢。

运行（在 求职工作台/ 目录）：
    python3 -m unittest tests.test_crm_trash_ui -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_crm as crm  # noqa: E402
from tests.test_crm_trash import CrmTrashTestBase  # noqa: E402

JS_PATH = ROOT / "ui" / "tracker.js"
CSS_PATH = ROOT / "ui" / "tracker.css"
HTML_PATH = ROOT / "ui" / "tracker.html"

ACTIVE = "job-active01"
OLD = "job-old00001"
LIVE = "job-live0002"
GHOST = "job-ghost001"


def find_node():
    """和 tests/test_trash_ui.py 相同的 node 查找顺序，找不到就跳过行为测试。"""
    found = shutil.which("node")
    if found:
        return found
    candidates = []
    for base in ("~/.dsh/dsh-runtimes", "/opt/homebrew/bin", "/usr/local/bin"):
        path = Path(base).expanduser()
        if base.endswith("dsh-runtimes") and path.is_dir():
            candidates.extend(path.glob("*/dependencies/node/bin/node"))
        else:
            candidates.append(path / "node")
    for candidate in candidates:
        if candidate.is_file() and os.access(str(candidate), os.X_OK):
            return str(candidate)
    return None


NODE = find_node()


def build_ui_fixture():
    """临时目录里的 fixture：1 个回收岗位 + 2 个活跃岗位 + 1 个失联岗位。

    旧岗位带着联系人 / 面试 / 任务 / 资料 / 产物 / 活动 / 时间线；
    活跃岗位用来确认「活跃的仍正常可点」；失联岗位用来确认 missing 分支。
    """
    fixture = CrmTrashTestBase()
    fixture.setUp()
    try:
        ids = fixture.seed_trashed()
        fixture.write_job(LIVE, title="直播运营", company="新公司", status="已评估")
        fixture.write_job(GHOST, title="失联岗位", company="失联公司", status="已评估")
        ghost_contact = crm.add_item("contacts", {
            "name": "李顾问", "company": "失联公司", "linked_job_ids": [GHOST],
        })
        # 模拟「旧记录指向的岗位文件被手工删掉 / 备份恢复后不存在」。
        os.remove(fixture.jobs_dir / (GHOST + ".json"))
        state = fixture.state()
        ids["ghost_contact"] = ghost_contact
        return state, ids
    finally:
        fixture.tearDown()


HARNESS = r'''
'use strict';
const fs = require('fs');
const vm = require('vm');

const jsPath = process.argv[2];
const htmlPath = process.argv[3];
const fixturePath = process.argv[4];
const jsCode = fs.readFileSync(jsPath, 'utf8');
const htmlText = fs.readFileSync(htmlPath, 'utf8');
const bundle = JSON.parse(fs.readFileSync(fixturePath, 'utf8'));
const fixture = bundle.state;
const ids = bundle.ids;
const ACTIVE = 'job-active01';
const OLD = 'job-old00001';
const LIVE = 'job-live0002';
const GHOST = 'job-ghost001';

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

function camelToData(name) {
  return 'data-' + String(name).replace(/[A-Z]/g, function (m) { return '-' + m.toLowerCase(); });
}

const VOID_TAGS = ['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'];

class Element {
  constructor(tag) {
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this.attrs = Object.create(null);
    this.childNodes = [];
    this.parentNode = null;
    this.listeners = Object.create(null);
    this._classList = new ClassList(this);
    const self = this;
    this.dataset = new Proxy({}, {
      get: function (target, prop) {
        if (typeof prop !== 'string') return undefined;
        const v = self.getAttribute(camelToData(prop));
        return v === null ? undefined : v;
      },
      set: function (target, prop, value) {
        self.setAttribute(camelToData(prop), String(value));
        return true;
      },
      deleteProperty: function (target, prop) {
        self.removeAttribute(camelToData(prop));
        return true;
      }
    });
  }
  get className() { return this.getAttribute('class') || ''; }
  set className(v) { this.setAttribute('class', String(v)); }
  get classList() { return this._classList; }
  get id() { return this.getAttribute('id') || ''; }
  set id(v) { this.setAttribute('id', String(v)); }
  get name() { return this.getAttribute('name') || ''; }
  get hidden() { return this.hasAttribute('hidden'); }
  set hidden(v) { if (v) this.setAttribute('hidden', ''); else this.removeAttribute('hidden'); }
  get disabled() { return this.hasAttribute('disabled'); }
  set disabled(v) { if (v) this.setAttribute('disabled', ''); else this.removeAttribute('disabled'); }
  get open() { return this.hasAttribute('open'); }
  set open(v) { if (v) this.setAttribute('open', ''); else this.removeAttribute('open'); }
  get checked() { return this.hasAttribute('checked'); }
  set checked(v) { if (v) this.setAttribute('checked', ''); else this.removeAttribute('checked'); }
  get value() {
    if (this.tagName === 'SELECT') {
      const opts = this.querySelectorAll('option');
      for (let i = 0; i < opts.length; i++) {
        if (opts[i].hasAttribute('selected')) {
          const val = opts[i].getAttribute('value');
          return val === null ? opts[i].textContent : val;
        }
      }
      if (!opts.length) return '';
      const val = opts[0].getAttribute('value');
      return val === null ? opts[0].textContent : val;
    }
    if (this.tagName === 'TEXTAREA') {
      return this.hasAttribute('value') ? this.getAttribute('value') : this.textContent;
    }
    return this.getAttribute('value') === null ? '' : this.getAttribute('value');
  }
  set value(v) {
    const str = String(v);
    if (this.tagName === 'SELECT') {
      const opts = this.querySelectorAll('option');
      let done = false;
      for (let i = 0; i < opts.length; i++) {
        const val = opts[i].getAttribute('value') === null ? opts[i].textContent : opts[i].getAttribute('value');
        if (!done && val === str) { opts[i].setAttribute('selected', ''); done = true; }
        else opts[i].removeAttribute('selected');
      }
      return;
    }
    this.setAttribute('value', str);
  }
  get children() { return this.childNodes.filter(function (n) { return n.nodeType === 1; }); }
  get firstChild() { return this.childNodes.length ? this.childNodes[0] : null; }
  get textContent() {
    return this.childNodes.map(function (n) { return n.textContent; }).join('');
  }
  set textContent(v) {
    this.childNodes = [];
    if (v !== null && v !== undefined && String(v) !== '') this.appendChild(new TextNode(String(v)));
  }
  get innerHTML() {
    return this.childNodes.map(serialize).join('');
  }
  set innerHTML(v) {
    this.childNodes = [];
    const frag = parseHTML(String(v));
    while (frag.childNodes.length) this.appendChild(frag.childNodes[0]);
  }
  setAttribute(name, value) { this.attrs[String(name).toLowerCase()] = String(value); }
  getAttribute(name) {
    const key = String(name).toLowerCase();
    return key in this.attrs ? this.attrs[key] : null;
  }
  hasAttribute(name) { return String(name).toLowerCase() in this.attrs; }
  removeAttribute(name) { delete this.attrs[String(name).toLowerCase()]; }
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
  contains(node) {
    let cur = node;
    while (cur) { if (cur === this) return true; cur = cur.parentNode; }
    return false;
  }
  focus() {}
  scrollIntoView() {}
  showModal() { if (!this.open) this.open = true; }
  close() { if (this.open) { this.open = false; dispatch(this, 'close', {}); } }
}

function serialize(node) {
  if (node.nodeType === 3) {
    return String(node._text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  const tag = node.tagName.toLowerCase();
  let out = '<' + tag;
  Object.keys(node.attrs).forEach(function (k) {
    out += ' ' + k + '="' + String(node.attrs[k]).replace(/&/g, '&amp;').replace(/"/g, '&quot;') + '"';
  });
  out += '>';
  if (VOID_TAGS.indexOf(tag) !== -1) return out;
  for (let i = 0; i < node.childNodes.length; i++) out += serialize(node.childNodes[i]);
  return out + '</' + tag + '>';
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
      const selfClosed = m[4] === '/' || VOID_TAGS.indexOf(m[2].toLowerCase()) !== -1;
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
    if (child.nodeType === 1) { fn(child); walk(child, fn); }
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
  const doc = {
    readyState: 'complete',
    querySelector: function (sel) { return querySelector(root, sel); },
    querySelectorAll: function (sel) { return querySelectorAll(root, sel); },
    getElementById: function (id) { return querySelector(root, '#' + id); },
    createElement: function (tag) { return new Element(tag); },
    createTextNode: function (text) { return new TextNode(text); },
    addEventListener: function (type, fn) {
      root.addEventListener(type, fn);
    }
  };
  Object.defineProperty(doc, 'body', {
    get: function () { return querySelector(root, 'body'); }
  });
  return doc;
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

function textOf(node) { return node ? node.textContent : ''; }

/* ---- 表单 / FormData：tracker.js 用 new FormData(form) 取字段 ---- */
function eachNamed(form, fn) {
  walk(form, function (el) {
    if (el.hasAttribute('name')) fn(el);
  });
}

class FormData {
  constructor(form) {
    this._map = new Map();
    if (!form) return;
    const self = this;
    eachNamed(form, function (el) {
      if (el.disabled) return;
      const tag = el.tagName;
      const type = (el.getAttribute('type') || '').toLowerCase();
      if (tag === 'BUTTON' || type === 'submit' || type === 'button' || type === 'reset' || type === 'file') return;
      if (type === 'checkbox' || type === 'radio') {
        if (!el.checked) return;
        self.append(el.getAttribute('name'), el.hasAttribute('value') ? el.getAttribute('value') : 'on');
        return;
      }
      self.append(el.getAttribute('name'), el.value);
    });
  }
  append(name, value) {
    if (!this._map.has(name)) this._map.set(name, []);
    this._map.get(name).push(String(value));
  }
  get(name) {
    const list = this._map.get(name);
    return list && list.length ? list[0] : null;
  }
  getAll(name) { return this._map.get(name) || []; }
  has(name) { return this._map.has(name); }
}

const CONFIG_BODY = { ok: true, capture_token: 'tok-abc', statuses: [], verdicts: [] };

function clone(obj) { return JSON.parse(JSON.stringify(obj)); }

function makeEnv(root, document, calls, currentFixture) {
  return {
    root: root,
    document: document,
    calls: calls,
    fixture: currentFixture,
    q: function (sel) { return document.querySelector(sel); },
    qa: function (sel) { return document.querySelectorAll(sel); },
    click: click,
    dispatch: dispatch,
    flush: flush,
    text: function (sel) {
      const nodes = document.querySelectorAll(sel);
      return nodes.map(textOf).join('\n');
    }
  };
}

function postCalls(env, prefix) {
  return env.calls.filter(function (c) {
    return c.method === 'POST' && c.url.indexOf(prefix) === 0;
  });
}

function parseBody(call) {
  return JSON.parse(call.body || '{}');
}

const scenarios = {};

/* ------------------------------------------------------------------ */
/* 场景 1：首次加载。旧引用只读标记、不伪装活跃岗位、不写数据。          */
/* ------------------------------------------------------------------ */
scenarios.initial_render = async function (env, assert) {
  assert(env.calls.length === 2, '首屏只应 GET /api/config 与 /api/crm，实际 ' + JSON.stringify(env.calls.map(function (c) { return c.method + ' ' + c.url; })));
  assert(env.calls.every(function (c) { return c.method === 'GET'; }), '只打开页面不应有 POST');
  assert(postCalls(env, '/api/crm/').length === 0, '首屏不应保存任何东西');

  const contactText = env.text('#panel-contacts');
  assert(contactText.indexOf('王经理') !== -1, '联系人卡应显示旧联系人');
  assert(contactText.indexOf('旧岗位') !== -1 && contactText.indexOf('已回收') !== -1, '旧联系人关联的岗位应标已回收');
  assert(contactText.indexOf('活跃岗位') !== -1, '活跃关联仍应显示');
  assert(contactText.indexOf('原关联岗位已不存在') !== -1, '失联岗位旧关联应明确提示不存在');

  const taskText = env.text('#panel-tasks');
  assert(taskText.indexOf('给王经理回消息') !== -1, '旧任务仍可查看');
  assert(taskText.indexOf('旧岗位') !== -1 && taskText.indexOf('已回收') !== -1, '旧任务应标已回收');
  assert(env.qa('#panel-tasks input[data-act="toggle-task"][data-id="' + ids.task.id + '"]').length === 1, '旧任务仍应有完成勾选框');

  const todayText = env.text('#panel-today');
  assert(todayText.indexOf('旧岗位') !== -1 && todayText.indexOf('已回收') !== -1, 'Today 的旧任务 / 面试 / 时间线应标已回收');
  assert(env.qa('#panel-today input[data-act="toggle-task"][data-id="' + ids.task.id + '"]').length === 1, 'Today 的旧任务仍可完成');

  const ivText = env.text('#panel-interviews');
  assert(ivText.indexOf('一面') !== -1, '旧面试仍可查看');
  assert(ivText.indexOf('旧岗位') !== -1 && ivText.indexOf('已回收') !== -1, '旧面试应标已回收');
  assert(env.qa('#panel-interviews select[data-act="interview-status"][data-id="' + ids.interview.id + '"]').length === 1, '旧面试仍可改状态');

  const docsText = env.text('#panel-docs');
  assert(docsText.indexOf('旧岗位作品集.txt') !== -1, '旧资料仍可查看');
  assert(docsText.indexOf('已回收') !== -1, '旧资料 / 产物应标已回收');

  assert(env.qa('a[href="/job/' + OLD + '"]').length === 0, '已回收岗位绝不能渲染成 /job 活跃链接');
  assert(env.qa('a[href="/job/' + GHOST + '"]').length === 0, '失联岗位也绝不能渲染成活跃链接');
  assert(env.qa('a[href="/job/' + ACTIVE + '"]').length >= 1, '活跃岗位链接应保留');

  const pipelineText = env.text('#panel-pipeline');
  assert(pipelineText.indexOf('活跃岗位') !== -1 && pipelineText.indexOf('直播运营') !== -1, '活跃岗位仍在看板');
  assert(pipelineText.indexOf('旧岗位') === -1, '回收岗位不得混入 Pipeline 看板');
  assert(env.qa('.pipeline-card[data-job-id="' + OLD + '"]').length === 0, '回收岗位不得有看板卡片');
  assert(env.qa('[data-act="job-status"][data-id="' + OLD + '"]').length === 0, '回收岗位不得提供活跃状态修改');
  assert(env.qa('[data-act="followup-job"][data-id="' + OLD + '"]').length === 0, '回收岗位不得出现在跟进建议');
  assert(env.qa('[data-act="followup-job"][data-id="' + GHOST + '"]').length === 0, '失联岗位不得出现在跟进建议');
};

/* ------------------------------------------------------------------ */
/* 场景 2：编辑旧联系人并保存 —— 旧关联原样保留，不发 remove。           */
/* ------------------------------------------------------------------ */
scenarios.edit_contact_keeps_stale_link = async function (env, assert) {
  const btn = env.q('#panel-contacts button[data-act="edit-contact"][data-id="' + ids.contact.id + '"]');
  assert(!!btn, '应找到旧联系人的编辑按钮');
  if (!btn) return;
  click(btn);
  await flush(4);
  const form = env.q('#contact-form');
  assert(!!form, '应打开联系人编辑表单');
  if (!form) return;

  const boxes = form.querySelectorAll('input[name="linked_job_ids"]');
  const byVal = {};
  boxes.forEach(function (b) { byVal[b.getAttribute('value')] = b; });
  assert(!!byVal[ACTIVE] && byVal[ACTIVE].checked, '活跃关联应默认勾选');
  assert(!!byVal[OLD] && byVal[OLD].checked, '旧关联应默认勾选');
  const stale = form.querySelectorAll('input[data-stale="1"]');
  assert(stale.length === 1 && stale[0].getAttribute('value') === OLD, '旧关联应放在单独的 stale 区');
  const staleWrap = form.querySelector('.stale-links');
  assert(!!staleWrap && textOf(staleWrap).indexOf('已回收') !== -1 && textOf(staleWrap).indexOf('旧岗位') !== -1, 'stale 区应说明原关联并标已回收');
  const activeList = form.querySelector('.check-list');
  assert(!!activeList && textOf(activeList).indexOf('旧岗位') === -1, '新关联候选区不应出现旧岗位');

  const nameInput = form.querySelector('input[name="name"]');
  assert(!!nameInput, '应有姓名字段');
  nameInput.value = '王经理（改）';
  dispatch(form, 'submit', {});
  await flush(25);

  const posts = postCalls(env, '/api/crm/contacts/' + ids.contact.id);
  assert(posts.length === 1, '保存应只发一次联系人 POST，实际 ' + posts.length);
  if (!posts.length) return;
  const body = parseBody(posts[0]);
  assert(body.name === '王经理（改）', '应保存改后的姓名');
  const linked = (body.linked_job_ids || []).slice().sort();
  assert(JSON.stringify(linked) === JSON.stringify([ACTIVE, OLD].sort()), '保存时应把仍勾选的旧关联原样提交，实际 ' + JSON.stringify(body.linked_job_ids));
  assert(!('remove_linked_job_ids' in body), '未取消勾选时不得发送 remove_linked_job_ids');
  assert(env.calls.filter(function (c) { return c.method === 'POST'; }).length === 1, '编辑联系人只应发这一条 POST');
  assert(!env.q('#contact-form'), '保存成功后应关闭编辑表单');
};

/* ------------------------------------------------------------------ */
/* 场景 3：显式取消旧关联才解除；活跃关联保留。                         */
/* ------------------------------------------------------------------ */
scenarios.unlink_stale_only_when_unchecked = async function (env, assert) {
  const btn = env.q('#panel-contacts button[data-act="edit-contact"][data-id="' + ids.contact.id + '"]');
  assert(!!btn, '应找到编辑按钮');
  if (!btn) return;
  click(btn);
  await flush(4);
  const form = env.q('#contact-form');
  if (!form) { assert(false, '应打开编辑表单'); return; }
  const stale = form.querySelector('input[name="linked_job_ids"][data-stale="1"]');
  assert(!!stale && stale.getAttribute('value') === OLD && stale.checked, 'stale 旧关联应默认勾选');
  if (!stale) return;
  stale.checked = false;
  dispatch(form, 'submit', {});
  await flush(25);
  const posts = postCalls(env, '/api/crm/contacts/' + ids.contact.id);
  assert(posts.length === 1, '应发一次联系人保存');
  if (!posts.length) return;
  const body = parseBody(posts[0]);
  assert(JSON.stringify(body.linked_job_ids || []) === JSON.stringify([ACTIVE]), '取消勾选旧关联后 linked_job_ids 只留活跃关联，实际 ' + JSON.stringify(body.linked_job_ids));
  assert(JSON.stringify(body.remove_linked_job_ids || []) === JSON.stringify([OLD]), '显式取消勾选才发送 remove_linked_job_ids=[' + OLD + ']');
};

/* ------------------------------------------------------------------ */
/* 场景 4：编辑失联岗位的旧联系人 —— 不丢旧关联、发原 id。               */
/* ------------------------------------------------------------------ */
scenarios.edit_contact_with_missing_link = async function (env, assert) {
  const ghostId = ids.ghost_contact.id;
  const btn = env.q('#panel-contacts button[data-act="edit-contact"][data-id="' + ghostId + '"]');
  assert(!!btn, '应找到失联岗位联系人的编辑按钮');
  if (!btn) return;
  click(btn);
  await flush(4);
  const form = env.q('#contact-form');
  if (!form) { assert(false, '应打开编辑表单'); return; }
  const stale = form.querySelector('input[name="linked_job_ids"][data-stale="1"]');
  assert(!!stale && stale.getAttribute('value') === GHOST && stale.checked, '失联岗位旧关联也应默认勾选');
  const wrap = form.querySelector('.stale-links');
  assert(!!wrap && textOf(wrap).indexOf('原关联岗位已不存在') !== -1, '应明确说明原岗位已不存在');
  assert(!!wrap && textOf(wrap).indexOf(GHOST) !== -1, '应保留原岗位 id 供核对');
  assert(!!wrap && textOf(wrap).indexOf('已不存在') !== -1, '应有已不存在徽标');
  const nameInput = form.querySelector('input[name="name"]');
  nameInput.value = '李顾问（改）';
  dispatch(form, 'submit', {});
  await flush(25);
  const posts = postCalls(env, '/api/crm/contacts/' + ghostId);
  assert(posts.length === 1, '应发一次联系人保存');
  if (!posts.length) return;
  const body = parseBody(posts[0]);
  assert(JSON.stringify(body.linked_job_ids || []) === JSON.stringify([GHOST]), '失联旧关联应原样提交，实际 ' + JSON.stringify(body.linked_job_ids));
  assert(!('remove_linked_job_ids' in body), '未取消勾选不得发送 remove');
};

/* ------------------------------------------------------------------ */
/* 场景 5：新增联系人时岗位候选只有活跃岗位，新关联只提交活跃岗位。     */
/* ------------------------------------------------------------------ */
scenarios.new_contact_only_active_jobs = async function (env, assert) {
  const btn = env.q('#panel-contacts [data-act="new-contact"]');
  assert(!!btn, '应找到新增联系人按钮');
  if (!btn) return;
  click(btn);
  await flush(4);
  const form = env.q('#contact-form');
  if (!form) { assert(false, '应打开新增联系人表单'); return; }
  const boxes = form.querySelectorAll('input[name="linked_job_ids"]');
  const values = boxes.map(function (b) { return b.getAttribute('value'); }).sort();
  assert(JSON.stringify(values) === JSON.stringify([ACTIVE, LIVE].sort()), '新联系人候选应只有 2 个活跃岗位，实际 ' + JSON.stringify(values));
  assert(values.indexOf(OLD) === -1 && values.indexOf(GHOST) === -1, '回收 / 失联岗位不得成为新关联候选');
  assert(form.querySelectorAll('[data-stale="1"]').length === 0 && !form.querySelector('.stale-links'), '新增表单不应出现 stale 旧关联区');
  const liveBox = boxes.filter(function (b) { return b.getAttribute('value') === LIVE; })[0];
  assert(!!liveBox, '应存在直播运营岗位候选');
  if (liveBox) liveBox.checked = true;
  const nameInput = form.querySelector('input[name="name"]');
  nameInput.value = '新联系人';
  dispatch(form, 'submit', {});
  await flush(25);
  const posts = postCalls(env, '/api/crm/contacts');
  assert(posts.length === 1, '应发一次新增联系人 POST');
  if (!posts.length) return;
  const body = parseBody(posts[0]);
  assert(JSON.stringify(body.linked_job_ids || []) === JSON.stringify([LIVE]), '新联系人只提交勾选的活跃岗位，实际 ' + JSON.stringify(body.linked_job_ids));
  assert(posts[0].url === '/api/crm/contacts', '新增应 POST /api/crm/contacts，而不是带 id 的更新，实际 ' + posts[0].url);
  assert(JSON.stringify(body).indexOf(OLD) === -1 && JSON.stringify(body).indexOf(GHOST) === -1, '新增请求里不能出现回收 / 失联岗位 id');
  assert(!('remove_linked_job_ids' in body), '新增不应带 remove_linked_job_ids');
};

/* ------------------------------------------------------------------ */
/* 场景 6：新增任务 / 面试的岗位候选也只有活跃岗位。                    */
/* ------------------------------------------------------------------ */
scenarios.new_task_and_interview_only_active_jobs = async function (env, assert) {
  const taskBtn = env.q('#panel-tasks [data-act="new-task"]');
  assert(!!taskBtn, '应找到新增任务按钮');
  if (taskBtn) {
    click(taskBtn);
    await flush(4);
    const form = env.q('#task-form');
    assert(!!form, '应打开新增任务表单');
    if (form) {
      const options = form.querySelectorAll('select[name="job_id"] option');
      const vals = options.map(function (o) { return o.getAttribute('value'); });
      assert(vals.indexOf(OLD) === -1 && vals.indexOf(GHOST) === -1, '新增任务岗位候选不得含回收 / 失联岗位，实际 ' + JSON.stringify(vals));
      assert(vals.indexOf(ACTIVE) !== -1 && vals.indexOf(LIVE) !== -1, '新增任务岗位候选应含活跃岗位');
      assert(form.querySelector('select[name="job_id"]').value === '', '新增任务默认不关联岗位');
    }
  }
  const ivBtn = env.q('#panel-interviews [data-act="new-interview"]');
  assert(!!ivBtn, '应找到新增面试按钮');
  if (!ivBtn) return;
  click(ivBtn);
  await flush(4);
  const form2 = env.q('#interview-form');
  assert(!!form2, '应打开新增面试表单');
  if (!form2) return;
  const options2 = form2.querySelectorAll('select[name="job_id"] option');
  const vals2 = options2.map(function (o) { return o.getAttribute('value'); });
  assert(vals2.indexOf(OLD) === -1 && vals2.indexOf(GHOST) === -1, '新增面试岗位候选不得含回收 / 失联岗位，实际 ' + JSON.stringify(vals2));
  assert(vals2.indexOf(ACTIVE) !== -1 && vals2.indexOf(LIVE) !== -1, '新增面试岗位候选应含活跃岗位');
};

/* ------------------------------------------------------------------ */
/* 场景 7：挂在回收岗位上的旧任务可完成、可修改，原 job_id 不丢。        */
/* ------------------------------------------------------------------ */
scenarios.complete_old_task = async function (env, assert) {
  const cb = env.q('#panel-tasks input[data-act="toggle-task"][data-id="' + ids.task.id + '"]');
  assert(!!cb, '旧任务应有完成勾选框');
  if (!cb) return;
  assert(!cb.checked, '旧任务初始应为未完成');
  cb.checked = true;
  dispatch(cb, 'change', {});
  await flush(25);
  const posts = env.calls.filter(function (c) { return c.method === 'POST'; });
  assert(posts.length === 1, '完成任务应只发一条 POST，实际 ' + posts.length);
  if (!posts.length) return;
  const body = parseBody(posts[0]);
  assert(posts[0].url === '/api/crm/tasks/' + ids.task.id + '/toggle', '完成任务应 POST toggle 接口，实际 ' + posts[0].url);
  assert(body.done === true, '完成旧任务时 done 应为 true');
  assert(body.token === 'tok-abc', '应带捕获 token');
  assert(!('job_id' in body), 'toggle 不应改写任务的原岗位关联');
};

scenarios.edit_old_task_keeps_job = async function (env, assert) {
  const editBtn = env.q('#panel-tasks button[data-act="edit-task"][data-id="' + ids.task.id + '"]');
  assert(!!editBtn, '旧任务应有编辑按钮');
  if (!editBtn) return;
  click(editBtn);
  await flush(4);
  const form = env.q('#task-form');
  if (!form) { assert(false, '应打开任务编辑表单'); return; }
  const sel = form.querySelector('select[name="job_id"]');
  assert(!!sel, '任务表单应有关联岗位选择');
  if (!sel) return;
  const options = sel.querySelectorAll('option');
  const oldOpts = options.filter(function (o) { return o.getAttribute('value') === OLD; });
  assert(oldOpts.length === 1 && oldOpts[0].hasAttribute('selected'), '编辑旧任务时应选中原回收岗位');
  assert(!!oldOpts[0] && oldOpts[0].getAttribute('data-archived') === '1', '选中的旧岗位 option 应带 data-archived=1');
  assert(!!oldOpts[0] && textOf(oldOpts[0]).indexOf('已回收') !== -1 && textOf(oldOpts[0]).indexOf('旧岗位') !== -1, '选中 option 应标明（已回收）旧岗位');
  assert(options.filter(function (o) { return !o.hasAttribute('selected') && o.getAttribute('value') === OLD; }).length === 0, '未选中的旧岗位不得出现在新关联候选里');
  assert(options.filter(function (o) { return o.getAttribute('value') === GHOST || o.getAttribute('value') === LIVE; }).length === (options.filter(function (o) { return o.getAttribute('value') === LIVE; }).length), '不应出现失联岗位候选');
  const titleInput = form.querySelector('input[name="title"]');
  titleInput.value = '给王经理回消息（改）';
  dispatch(form, 'submit', {});
  await flush(25);
  const posts = postCalls(env, '/api/crm/tasks/' + ids.task.id);
  assert(posts.length === 1, '修改旧任务应只发一条 POST');
  if (!posts.length) return;
  const body = parseBody(posts[0]);
  assert(body.title === '给王经理回消息（改）', '应保存改后的任务标题');
  assert(body.job_id === OLD, '修改旧任务时应保留原回收岗位 job_id，实际 ' + JSON.stringify(body.job_id));
  assert(body.token === 'tok-abc', '应带捕获 token');
};

/* ------------------------------------------------------------------ */
/* 场景 8：挂在回收岗位上的旧面试可改状态、可编辑，原 job_id 不丢。      */
/* ------------------------------------------------------------------ */
scenarios.update_old_interview_status = async function (env, assert) {
  const sel = env.q('#panel-interviews select[data-act="interview-status"][data-id="' + ids.interview.id + '"]');
  assert(!!sel, '旧面试应有状态下拉');
  if (!sel) return;
  sel.value = '通过';
  assert(sel.value === '通过', '状态下拉应能选中通过');
  dispatch(sel, 'change', {});
  await flush(25);
  const posts = env.calls.filter(function (c) { return c.method === 'POST'; });
  assert(posts.length === 1, '改面试状态应只发一条 POST，实际 ' + posts.length);
  if (!posts.length) return;
  const body = parseBody(posts[0]);
  assert(posts[0].url === '/api/crm/interviews/' + ids.interview.id, '改状态应 POST 面试更新接口，实际 ' + posts[0].url);
  assert(body.status === '通过', '旧面试状态应更新为通过');
  assert(!('job_id' in body), '只改状态不应改写原岗位关联');
};

scenarios.edit_old_interview_keeps_job = async function (env, assert) {
  const editBtn = env.q('#panel-interviews button[data-act="edit-interview"][data-id="' + ids.interview.id + '"]');
  assert(!!editBtn, '旧面试应有编辑按钮');
  if (!editBtn) return;
  click(editBtn);
  await flush(4);
  const form = env.q('#interview-form');
  if (!form) { assert(false, '应打开面试编辑表单'); return; }
  const sel = form.querySelector('select[name="job_id"]');
  if (!sel) { assert(false, '面试表单应有关联岗位选择'); return; }
  const options = sel.querySelectorAll('option');
  const oldOpts = options.filter(function (o) { return o.getAttribute('value') === OLD; });
  assert(oldOpts.length === 1 && oldOpts[0].hasAttribute('selected'), '编辑旧面试时应选中原回收岗位');
  assert(!!oldOpts[0] && oldOpts[0].getAttribute('data-archived') === '1' && textOf(oldOpts[0]).indexOf('已回收') !== -1, '面试编辑的旧岗位 option 应标明已回收');
  assert(options.filter(function (o) { return o.getAttribute('value') === GHOST; }).length === 0, '面试编辑不应出现失联岗位的伪候选');
  const round = form.querySelector('input[name="round"]');
  round.value = '二面';
  dispatch(form, 'submit', {});
  await flush(25);
  const posts = postCalls(env, '/api/crm/interviews/' + ids.interview.id);
  assert(posts.length === 1, '修改旧面试应只发一条 POST');
  if (!posts.length) return;
  const body = parseBody(posts[0]);
  assert(body.round === '二面', '应保存改后的轮次');
  assert(body.job_id === OLD, '修改旧面试时应保留原回收岗位 job_id，实际 ' + JSON.stringify(body.job_id));
};

/* ------------------------------------------------------------------ */
/* 场景 11：打开表单时岗位还活跃、保存前才被回收；用户取消勾选该岗位。   */
/* 渲染时它没有 data-stale，但仍是「原先已勾选、现在取消」的关联，必须显式   */
/* 发送 remove_linked_job_ids，不能静默保留。                            */
/* ------------------------------------------------------------------ */
scenarios.uncheck_job_trashed_after_opening_contact_form = async function (env, assert) {
  const btn = env.q('#panel-contacts button[data-act="edit-contact"][data-id="' + ids.contact.id + '"]');
  assert(!!btn, '应找到编辑按钮');
  if (!btn) return;
  click(btn);
  await flush(4);
  const form = env.q('#contact-form');
  if (!form) { assert(false, '应打开编辑表单'); return; }
  const activeBox = form.querySelector('input[name="linked_job_ids"][value="' + ACTIVE + '"]');
  assert(!!activeBox && activeBox.checked, '打开表单时原活跃关联应勾选');
  if (!activeBox) return;
  assert(activeBox.getAttribute('data-stale') !== '1', '渲染时岗位仍活跃，不应标记 stale');
  assert(activeBox.getAttribute('data-was-linked') === '1', '原先已勾选的活跃关联应带 data-was-linked 标记');
  const oldBox = form.querySelector('input[name="linked_job_ids"][value="' + OLD + '"]');
  assert(!!oldBox && oldBox.checked && oldBox.getAttribute('data-stale') === '1', '旧的回收关联仍是 stale 勾选');

  /* 用户在表单里操作期间，另一个标签页把 ACTIVE 移入回收站：/api/crm 的
     下一份 state 会反映变化，但已经打开的表单 HTML 保持打开时的样子。 */
  const f = env.fixture;
  const idx = f.jobs.findIndex(function (j) { return j.id === ACTIVE; });
  assert(idx !== -1, 'fixture 应含活跃岗位 ' + ACTIVE);
  if (idx !== -1) {
    const moved = f.jobs.splice(idx, 1)[0];
    moved.job_state = 'trashed';
    moved.archived = true;
    moved.job_archived = true;
    moved.archived_at = '2026-12-26T10:05:00+08:00';
    f.archived_jobs.unshift(moved);
    if (f.job_refs && f.job_refs[ACTIVE]) {
      f.job_refs[ACTIVE].job_state = 'trashed';
      f.job_refs[ACTIVE].archived = true;
      f.job_refs[ACTIVE].job_archived = true;
    }
    (f.contacts || []).forEach(function (c) {
      (c.linked_jobs || []).forEach(function (l) {
        if (l.id === ACTIVE) { l.job_state = 'trashed'; l.archived = true; l.job_archived = true; }
      });
    });
  }

  activeBox.checked = false; /* 用户取消勾选这个「刚被回收」的岗位 */
  dispatch(form, 'submit', {});
  await flush(25);
  const posts = postCalls(env, '/api/crm/contacts/' + ids.contact.id);
  assert(posts.length === 1, '应发一次联系人保存，实际 ' + posts.length);
  if (!posts.length) return;
  const body = parseBody(posts[0]);
  const linkedIds = body.linked_job_ids || [];
  const removed = body.remove_linked_job_ids || [];
  assert(linkedIds.indexOf(ACTIVE) === -1, '已取消勾选的回收岗位不应继续留在 linked_job_ids，实际 ' + JSON.stringify(linkedIds));
  assert(linkedIds.indexOf(OLD) !== -1, '仍勾选的旧回收关联应继续提交，实际 ' + JSON.stringify(linkedIds));
  assert(removed.length === 1 && removed[0] === ACTIVE, '取消勾选的原活跃岗位必须显式发送 remove_linked_job_ids，实际 ' + JSON.stringify(removed));
  assert(removed.indexOf(OLD) === -1 && removed.indexOf(LIVE) === -1, '仍勾选 / 未关联的岗位不得出现在 remove 中，实际 ' + JSON.stringify(removed));
  assert(!env.q('#contact-form'), '保存成功后应关闭编辑表单');
};

/* ------------------------------------------------------------------ */
/* 驱动：每个场景一个全新 DOM + 全新 vm，fake fetch 回放 fixture。       */
/* ------------------------------------------------------------------ */
async function run() {
  const results = [];
  for (const name of Object.keys(scenarios)) {
    const calls = [];
    const root = parseHTML(htmlText);
    const document = makeDocument(root);
    /* 每个场景一份可改的 state：场景内模拟「表单打开后岗位被回收」等并发变化；
       fake fetch 始终用它回放，不改共享的 fixture 常量。 */
    const currentFixture = clone(fixture);
    async function fakeFetch(url, options) {
      options = options || {};
      const method = (options.method || 'GET').toUpperCase();
      calls.push({ url: String(url), method: method, body: options.body || null });
      await Promise.resolve();
      let status = 200;
      let body = null;
      if (method === 'GET' && String(url) === '/api/config') body = CONFIG_BODY;
      else if (method === 'GET' && String(url) === '/api/crm') body = clone(currentFixture);
      else if (method === 'POST' && String(url).indexOf('/api/crm/') === 0) body = { ok: true, state: clone(currentFixture) };
      else { status = 404; body = { ok: false, error: 'unexpected request ' + method + ' ' + url }; }
      return {
        ok: status >= 200 && status < 300,
        status: status,
        json: async function () { return clone(body); }
      };
    }
    const sandbox = {
      console: console,
      fetch: fakeFetch,
      document: document,
      FormData: FormData,
      setTimeout: function (fn, ms) {
        const t = setTimeout(fn, ms);
        if (t && typeof t.unref === 'function') t.unref();
        return t;
      },
      clearTimeout: clearTimeout,
      confirm: function () { return true; },
      location: { hash: '' },
      history: { replaceState: function () {} },
      addEventListener: function (type, fn) {
        if (!sandbox._winListeners[type]) sandbox._winListeners[type] = [];
        sandbox._winListeners[type].push(fn);
      },
      _winListeners: {}
    };
    sandbox.window = sandbox;

    const failures = [];
    function assert(cond, msg) { if (!cond) failures.push(String(msg)); }
    try {
      vm.createContext(sandbox);
      vm.runInContext(jsCode, sandbox, { filename: 'tracker.js' });
      await flush(30);
      const env = makeEnv(root, document, calls, currentFixture);
      await scenarios[name](env, assert);
    } catch (err) {
      failures.push('EXCEPTION: ' + (err && err.stack ? err.stack : String(err)));
    }
    results.push({ name: name, ok: failures.length === 0, failures: failures });
  }
  const failed = results.filter(function (r) { return !r.ok; }).map(function (r) { return r.name; });
  console.log('CRM_UI_RESULT ' + JSON.stringify({ total: results.length, failed: failed, results: results }));
  process.exit(failed.length ? 1 : 0);
}

run().catch(function (err) {
  console.log('CRM_UI_RESULT ' + JSON.stringify({ total: 0, failed: ['driver'], results: [{ name: 'driver', ok: false, failures: [String(err && err.stack || err)] }] }));
  process.exit(2);
});
'''

EXPECTED_SCENARIOS = [
    "initial_render",
    "edit_contact_keeps_stale_link",
    "unlink_stale_only_when_unchecked",
    "edit_contact_with_missing_link",
    "new_contact_only_active_jobs",
    "new_task_and_interview_only_active_jobs",
    "complete_old_task",
    "edit_old_task_keeps_job",
    "update_old_interview_status",
    "edit_old_interview_keeps_job",
    "uncheck_job_trashed_after_opening_contact_form",
]


class TrackerTrashUiTests(unittest.TestCase):
    """在轻量 DOM 里跑 ui/tracker.js，确认回收岗位的界面语义。"""

    @classmethod
    def setUpClass(cls):
        if not NODE:
            raise unittest.SkipTest("需要本机 node 才能执行 tracker.js 行为测试")
        cls._tmp = tempfile.TemporaryDirectory(prefix="jobkit-crm-ui-test-")
        tmp = Path(cls._tmp.name)
        state, ids = build_ui_fixture()
        cls.state = state
        cls.ids = ids
        fixture_path = tmp / "fixture.json"
        fixture_path.write_text(
            json.dumps({"state": state, "ids": ids}, ensure_ascii=False),
            encoding="utf-8",
        )
        harness_path = tmp / "harness.js"
        harness_path.write_text(HARNESS, encoding="utf-8")
        env = dict(os.environ)
        env.setdefault("NODE_NO_WARNINGS", "1")
        cls.proc = subprocess.run(
            [NODE, str(harness_path), str(JS_PATH), str(HTML_PATH), str(fixture_path)],
            capture_output=True, text=True, timeout=120, env=env,
        )
        cls.result = None
        marker = "CRM_UI_RESULT "
        for line in cls.proc.stdout.splitlines():
            if line.startswith(marker):
                cls.result = json.loads(line[len(marker):])

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "_tmp", None) is not None:
            cls._tmp.cleanup()

    def _run_output(self):
        return "returncode=%s\nstdout tail:\n%s\nstderr tail:\n%s" % (
            self.proc.returncode,
            (self.proc.stdout or "")[-4000:],
            (self.proc.stderr or "")[-4000:],
        )

    def test_harness_ran(self):
        self.assertIsNotNone(
            self.result,
            "Node harness 没有输出 CRM_UI_RESULT：\n" + self._run_output(),
        )
        self.assertEqual(self.proc.returncode, 0, "行为场景有失败：\n" + self._run_output())

    def test_all_scenarios_pass(self):
        self.assertIsNotNone(self.result)
        failed = [r for r in self.result.get("results", []) if not r.get("ok")]
        detail = "\n".join(
            "[" + r["name"] + "]\n  " + "\n  ".join(r.get("failures", [])) for r in failed
        )
        self.assertFalse(failed, "tracker.js 回收岗位行为测试失败：\n" + detail)

    def test_expected_scenarios(self):
        self.assertIsNotNone(self.result)
        got = {r["name"] for r in self.result.get("results", [])}
        self.assertEqual(got, set(EXPECTED_SCENARIOS), "行为场景清单与预期不一致")

    def test_static_assets_have_archived_states(self):
        js = JS_PATH.read_text(encoding="utf-8")
        css = CSS_PATH.read_text(encoding="utf-8")
        for token in ("archived_jobs", "job_state", "data-stale", "data-was-linked", "remove_linked_job_ids",
                      "job-ref-archived", "job-ref-missing", "badge-archived", "badge-missing"):
            self.assertIn(token, js, "tracker.js 缺少回收岗位处理标记：" + token)
        for token in (".badge-archived", ".badge-missing", ".job-ref-archived",
                      ".job-ref-missing", ".stale-links", ".check-list-stale"):
            self.assertIn(token, css, "tracker.css 缺少回收岗位样式：" + token)
        # 活跃岗位查找仍然只查 state.data.jobs；回收岗位走独立的 archived_jobs，不能混入。
        self.assertIn(
            "function findJob(id) { return state.data ? findBy(state.data.jobs, id) : null; }",
            js,
            "findJob 必须只查活跃岗位，避免把回收岗位当成活跃岗位。",
        )
        self.assertIn(
            "function findArchivedJob(id) { return state.data ? findBy(state.data.archived_jobs, id) : null; }",
            js,
        )
        # 模板里除 pipeline 卡片外不应再有直接拼 /job/ 的链接；旧引用必须走 jobRefHtml。
        self.assertEqual(
            js.count("href=\"/job/"),
            2,
            "除活跃 Pipeline 卡片与 jobRefHtml 的 active 分支外，不应有直接拼 /job/ 链接。",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
