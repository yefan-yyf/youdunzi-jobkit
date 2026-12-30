#!/usr/bin/env python3
"""今日求职黄历 UI 回归：静态结构 / 命名与对比度 / 无真实网络的 DOM 行为。

标准库 unittest；不启动服务、不访问 8785、不读取真实数据。
- 静态：三个旧壳（/search /resumes /tracker）只加自己的 link/script/两个挂载点，
  原导航（四入口）、底部快捷按钮与本地模式小字保持不动；其它旧页不挂。
- CSS：只使用 .almanac-mount* / .alm-*（另加 .yside 细滚动条）；
  两套皮肤文字/背景变量对比度 >= 4.5:1；触摸目标与 focus-visible 规则存在。
- 行为：Node + 极简 DOM 桩 + fetch 桩（见文件末尾 HARNESS），把 ui/almanac.js 原样
  runInNewContext；使用自造合成 payload，不依赖今日真实文案/日期。
  覆盖：载入只 GET；展开/收起传统历法不发 AI 请求；AI 只有点击才 POST
  （fallback / usedAi / 网络错误 / 503 / 409 stale / loading 双击去重）；
  失败不覆盖本地签；焦点回到按钮；文本只经 textContent 插入（无 HTML 注入）；
  AI 错误/成功/收起有 role=status 播报。
"""
from __future__ import annotations

import atexit
import functools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
JS = UI / "almanac.js"
CSS = UI / "almanac.css"
ALMANAC_PAGES = ("search.html", "resumes.html", "tracker.html")


def _find_node():
    """与 tests/test_almanac_interpret.py 同一套 Node 定位，但不依赖 jobkit 导入成功。"""
    try:
        import jobkit_almanac as jal  # noqa: WPS433

        found = jal.locate_node()
        if found:
            return found
    except Exception:
        pass
    for cand in (
        shutil.which("node"),
        "/opt/homebrew/bin/node",
        "/usr/local/bin/node",
        "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/primary-runtime/dependencies/node/bin/node",
    ):
        if cand and Path(cand).exists():
            return cand
    return None


NODE = _find_node()
HARNESS = r''''use strict';
/* 今日求职签 UI 行为测试的极简 DOM 桩 / fetch 桩。
   用法：node harness.js <almanac.js 路径> <scenario>
   输出一行 JSON；任何脚本异常都会非零退出并把原因写到 stderr。 */
const fs = require('fs');
const vm = require('vm');

const jsPath = process.argv[2];
const scenario = process.argv[3] || 'load_ok';
const code = fs.readFileSync(jsPath, 'utf8');

/* ---------- 测试用合成 payload（与真实今日无关，不读网络、不读真实数据） ---------- */
const DATE = '2099-03-15';
const TODAY = {
  ok: true,
  schema: 'almanac-v1',
  date: DATE,
  timezone: 'Asia/Shanghai',
  traditional: {
    lunarDate: '测试月·初一',
    ganzhi: { year: '甲子', month: '乙丑', day: '丙寅' },
    solarTerm: null,
    jianchu: '建',
    chongSha: '冲马 煞南',
    monthBoundary: '节气交节日界（北京时间）',
    source: 'test-source@0.0.0',
    engine: 'test-engine-v1'
  },
  jobAdvice: {
    version: 'job-advice-v1',
    keyword: '测试签题',
    jobDo: ['测试宜一', '测试宜二', '测试宜三'],
    jobDont: ['测试忌一', '测试忌二', '测试忌三'],
    actionTip: ['测试提示一', '测试提示二', '测试提示三'],
    note: '测试提醒说明'
  },
  disclaimer: '测试免责声明：仅作测试。'
};
/* 时柱合成数据：当前 11:30，午时（index 6）；十二时辰自子时 23:00 起顺排。
   与真实日期/干支无关，只为 UI 契约测试；当前时柱的时干与当前项一致。 */
(function () {
  const branches = ['子','丑','寅','卯','辰','巳','午','未','申','酉','戌','亥'];
  const stems = ['甲','乙','丙','丁','戊','己','庚','辛','壬','癸','甲','乙'];
  const ranges = ['23:00–00:59','01:00–02:59','03:00–04:59','05:00–06:59','07:00–08:59','09:00–10:59','11:00–12:59','13:00–14:59','15:00–16:59','17:00–18:59','19:00–20:59','21:00–22:59'];
  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  function synthHours(activeIndex, dayGanzhi, ziStartDate, targetDate) {
    return branches.map(function (b, i) {
      let start, end;
      if (i === 0) { start = ziStartDate + ' 23:00'; end = targetDate + ' 00:59'; }
      else { start = targetDate + ' ' + pad2(2 * i - 1) + ':00'; end = targetDate + ' ' + pad2(2 * i) + ':59'; }
      return { index: i, branch: b, label: b + '时 · ' + ranges[i], timeGanzhi: stems[i] + b, dayGanzhi: dayGanzhi, start: start, end: end, active: i === activeIndex };
    });
  }
  globalThis.__synthHours = synthHours;
  TODAY.traditional.dailyGanzhi = { year: '甲子', month: '乙丑', day: '丙寅' };
  TODAY.traditional.hourGanzhi = '庚午';
  TODAY.traditional.hourBranch = '午';
  TODAY.traditional.hourLabel = '午时 · 11:00–12:59';
  TODAY.traditional.hourIndex = 6;
  TODAY.traditional.hourRule = '日柱与时柱按子初换日（23:00）：23:00–23:59 属次日子时，日柱取次日；00:00–00:59 属当日子初。年柱以立春为界、月柱按节令日界（沿用日级口径）；建除与主签按日固定，不随时辰变化。';
  TODAY.traditional.hours = synthHours(6, '丙寅', '2099-03-14', '2099-03-15');
  TODAY.asOf = '11:30';
})();
const AI_TEXT = {
  summary: '测试 AI 白话摘要',
  doText: '测试 AI 宜',
  dontText: '测试 AI 忌',
  tipText: '测试 AI 提示'
};

/* ---------- 选择器（只支持本文件用到的子集） ---------- */
function matchesSimple(el, part) {
  if (!el || el.nodeType !== 1) return false;
  let s = String(part || '').trim();
  if (!s) return false;
  const tagM = s.match(/^[a-zA-Z][\w-]*/);
  if (tagM) {
    if (el.tagName !== tagM[0].toUpperCase()) return false;
    s = s.slice(tagM[0].length);
  }
  const attrRe = /\[([\w-]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/g;
  let m;
  while ((m = attrRe.exec(s))) {
    const name = m[1];
    const want = m[2] !== undefined ? m[2] : (m[3] !== undefined ? m[3] : (m[4] !== undefined ? m[4] : null));
    if (name === 'hidden') { if (!el.hidden) return false; continue; }
    if (name === 'disabled') { if (!el.disabled) return false; continue; }
    if (!Object.prototype.hasOwnProperty.call(el.attrs, name)) return false;
    if (want !== null && String(el.attrs[name]) !== want) return false;
  }
  s = s.replace(attrRe, '');
  const idRe = /#([\w-]+)/g;
  while ((m = idRe.exec(s))) { if (el.id !== m[1]) return false; }
  s = s.replace(idRe, '');
  const clsRe = /\.([\w-]+)/g;
  while ((m = clsRe.exec(s))) { if (!el._classes.has(m[1])) return false; }
  s = s.replace(clsRe, '');
  return s.trim() === '';
}
function matchesSel(el, sel) {
  const parts = String(sel || '').trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return false;
  if (!matchesSimple(el, parts[parts.length - 1])) return false;
  let p = el.parentElement;
  let i = parts.length - 2;
  while (i >= 0 && p) {
    if (matchesSimple(p, parts[i])) i -= 1;
    p = p.parentElement;
  }
  return i < 0;
}
function walk(root, out) {
  const kids = root.children || [];
  for (let i = 0; i < kids.length; i += 1) {
    const c = kids[i];
    if (c && c.nodeType === 1) { out.push(c); walk(c, out); }
  }
  return out;
}
function queryWithin(root, sel) {
  return walk(root, []).filter(function (el) { return matchesSel(el, sel); });
}

/* ---------- 极简元素 ---------- */
let activeEl = null;
let currentDocument = null;
let lastFocused = null;

class FakeElement {
  constructor(tag) {
    this.tagName = String(tag || 'div').toUpperCase();
    this.nodeType = 1;
    this.id = '';
    this.attrs = Object.create(null);
    this.children = [];
    this.parentNode = null;
    this._text = '';
    this._classes = new Set();
    this._listeners = Object.create(null);
    this.hidden = false;
    this._disabled = false;
    this.open = false;
    this.type = '';
    this.title = '';
  }
  get parentElement() { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null; }
  get className() { return Array.from(this._classes).join(' '); }
  set className(v) { this._classes = new Set(String(v == null ? '' : v).split(/\s+/).filter(Boolean)); }
  get classList() {
    const s = this;
    return {
      add: function () { for (let i = 0; i < arguments.length; i += 1) s._classes.add(arguments[i]); },
      remove: function () { for (let i = 0; i < arguments.length; i += 1) s._classes.delete(arguments[i]); },
      contains: function (c) { return s._classes.has(c); },
      toggle: function (c) { if (s._classes.has(c)) { s._classes.delete(c); return false; } s._classes.add(c); return true; }
    };
  }
  get disabled() { return this._disabled; }
  set disabled(v) {
    this._disabled = !!v;
    if (this._disabled && activeEl === this) activeEl = currentDocument ? currentDocument.body : null;
  }
  get textContent() {
    if (this.children.length) return this.children.map(function (c) { return c.textContent; }).join('');
    return this._text;
  }
  set textContent(v) {
    this.children.forEach(function (c) { c.parentNode = null; });
    this.children = [];
    this._text = v == null ? '' : String(v);
  }
  setAttribute(name, value) {
    this.attrs[name] = String(value);
    if (name === 'id') this.id = String(value);
    if (name === 'class') this.className = value;
    if (name === 'open') this.open = true;
    if (name === 'hidden') this.hidden = true;
    if (name === 'disabled') this.disabled = true;
  }
  getAttribute(name) {
    if (name === 'class') return this.className || null;
    return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null;
  }
  hasAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, name); }
  removeAttribute(name) { delete this.attrs[name]; if (name === 'open') this.open = false; }
  appendChild(child) {
    if (child.parentNode && child.parentNode.children) {
      const idx = child.parentNode.children.indexOf(child);
      if (idx >= 0) child.parentNode.children.splice(idx, 1);
    }
    child.parentNode = this;
    this.children.push(child);
    if (this._text && !this.children.length) this._text = '';
    return child;
  }
  replaceChildren() {
    this.children.forEach(function (c) { c.parentNode = null; });
    this.children = [];
    this._text = '';
    for (let i = 0; i < arguments.length; i += 1) this.appendChild(arguments[i]);
  }
  addEventListener(type, fn) {
    (this._listeners[type] = this._listeners[type] || []).push(fn);
  }
  removeEventListener(type, fn) {
    const list = this._listeners[type] || [];
    const i = list.indexOf(fn);
    if (i >= 0) list.splice(i, 1);
  }
  dispatchEvent(ev) {
    const e = ev || {};
    e.type = e.type || 'event';
    e.target = e.target || this;
    e.defaultPrevented = false;
    e.preventDefault = function () { e.defaultPrevented = true; };
    e.stopPropagation = function () { e._stopped = true; };
    let n = this;
    while (n && n.nodeType === 1 && !e._stopped) {
      e.currentTarget = n;
      const list = (n._listeners[e.type] || []).slice();
      for (let i = 0; i < list.length; i += 1) list[i].call(n, e);
      n = n.parentNode;
    }
    return !e.defaultPrevented;
  }
  click() {
    if (this.disabled) return;
    if (this.tagName === 'BUTTON' || this.tagName === 'SUMMARY') activeEl = this;
    this.dispatchEvent({ type: 'click' });
  }
  focus() { if (this.disabled) return; activeEl = this; lastFocused = this; }
  blur() { if (activeEl === this) activeEl = currentDocument ? currentDocument.body : null; }
  matches(sel) { return matchesSel(this, sel); }
  closest(sel) {
    let n = this;
    while (n && n.nodeType === 1) {
      if (matchesSel(n, sel)) return n;
      n = n.parentNode;
    }
    return null;
  }
  querySelector(sel) { const r = queryWithin(this, sel); return r.length ? r[0] : null; }
  querySelectorAll(sel) { return queryWithin(this, sel); }
  get offsetParent() { return this.parentNode; }
  getBoundingClientRect() { return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
  scrollIntoView() {}
}
FakeElement.prototype.getBoundingClientRect = FakeElement.prototype.getBoundingClientRect;

/* ---------- document / window ---------- */
function makeDom() {
  const html = new FakeElement('html');
  const body = new FakeElement('body');
  html.appendChild(body);
  const side = new FakeElement('div');
  side.className = 'almanac-mount almanac-mount--side';
  side.setAttribute('data-almanac-slot', 'side');
  body.appendChild(side);
  const inline = new FakeElement('div');
  inline.className = 'almanac-mount almanac-mount--inline';
  inline.setAttribute('data-almanac-slot', 'inline');
  body.appendChild(inline);
  const head = new FakeElement('header');
  head.className = 'yhead';
  body.appendChild(head);
  const nav = new FakeElement('nav');
  nav.className = 'ybotnav';
  body.appendChild(nav);

  const doc = {
    documentElement: html,
    body: body,
    createElement: function (tag) { return new FakeElement(tag); },
    createTextNode: function (text) { return { nodeType: 3, textContent: String(text == null ? '' : text), parentNode: null }; },
    querySelector: function (sel) { const r = queryWithin(html, sel); return r.length ? r[0] : null; },
    querySelectorAll: function (sel) { return queryWithin(html, sel); },
    getElementById: function (id) { const r = queryWithin(html, '#' + id); return r.length ? r[0] : null; }
  };
  Object.defineProperty(doc, 'activeElement', { get: function () { return activeEl || body; } });
  return { doc: doc, html: html, body: body, side: side, inline: inline };
}

const dom = makeDom();
currentDocument = dom.doc;
activeEl = dom.body;

/* ---------- fetch 桩与场景 ---------- */
const requests = [];
let handler = null;
let pendingRelease = null;

function fetchMock(url, opts) {
  const method = (opts && opts.method) || 'GET';
  let body = null;
  if (opts && opts.body) {
    try { body = JSON.parse(opts.body); } catch (e) { body = String(opts.body); }
  }
  const call = { url: String(url), method: String(method).toUpperCase(), body: body };
  requests.push(call);
  return Promise.resolve().then(function () { return handler(call); });
}

function ok(status, payload) {
  return {
    ok: status >= 200 && status < 300,
    status: status,
    json: function () { return Promise.resolve(payload); }
  };
}

function flush(rounds) {
  let p = Promise.resolve();
  const n = rounds || 40;
  for (let i = 0; i < n; i += 1) p = p.then(function () { return new Promise(function (r) { setImmediate(r); }); });
  return p;
}

/* ---------- 快照 ---------- */
function txt(root, sel) { const e = root.querySelector(sel); return e ? e.textContent : null; }
function attr(root, sel, name) { const e = root.querySelector(sel); return e ? e.getAttribute(name) : null; }
function snap() {
  const side = dom.side;
  const inline = dom.inline;
  const card = side.querySelector('.alm-card');
  const inlineDetails = inline.querySelector('details.alm-inline');
  const aiBtn = side.querySelector('.alm-ai-btn');
  const panel = side.querySelector('.alm-ai-panel');
  const notice = side.querySelector('.alm-ai-notice');
  const refresh = side.querySelector('[data-ai-refresh]');
  const label = side.querySelector('[data-ai-label]');
  const live = side.querySelector('.alm-sr-only');
  const lines = side.querySelectorAll('.alm-ai-line').map(function (e) { return { hidden: e.hidden, text: e.textContent }; });
  const values = side.querySelectorAll('.alm-ai-v').map(function (e) { return e.textContent; });
  const active = currentDocument.activeElement;
  return {
    phase: card ? (card.className.indexOf('alm-card--error') >= 0 ? 'error' : (card.className.indexOf('alm-skeleton') >= 0 || side.querySelector('.alm-skeleton') ? 'loading' : 'ready')) : 'none',
    cardClass: card ? card.className : '',
    keyword: txt(side, '.alm-keyword'),
    adviceText: txt(side, '.alm-advice'),
    disclaimerText: txt(side, '.alm-disclaimer'),
    sideText: side.textContent,
    inlineText: inline.textContent,
    inlinePresent: !!inline.querySelector('.alm-inline'),
    inlineOpen: inlineDetails ? !!inlineDetails.open : null,
    inlineSummaryAria: attr(inline, '.alm-inline-summary', 'aria-expanded'),
    inlinePeek: txt(inline, '[data-alm-peek]'),
    localKey: [txt(side, '.alm-keyword'), txt(side, '.alm-advice'), txt(side, '.alm-disclaimer'), txt(side, '.alm-trad')].join('|'),
    btnLabel: label ? label.textContent : null,
    btnText: aiBtn ? aiBtn.textContent : null,
    btnExpanded: aiBtn ? aiBtn.getAttribute('aria-expanded') : null,
    btnDisabled: aiBtn ? aiBtn.disabled : null,
    btnTag: aiBtn ? aiBtn.tagName : null,
    btnAriaControls: aiBtn ? aiBtn.getAttribute('aria-controls') : null,
    panelHidden: panel ? panel.hidden : null,
    panelHead: txt(side, '.alm-ai-panel-head'),
    panelSummary: txt(side, '.alm-ai-summary'),
    aiLines: lines,
    aiValues: values,
    noticeHidden: notice ? notice.hidden : null,
    noticeText: notice ? notice.textContent : null,
    noticeMsg: txt(side, '[data-ai-notice-text]'),
    refreshHidden: refresh ? refresh.hidden : null,
    refreshText: refresh ? refresh.textContent : null,
    liveText: live ? live.textContent : null,
    aiBtnCount: side.querySelectorAll('.alm-ai-btn').length,
    aiPanelCount: side.querySelectorAll('.alm-ai-panel').length,
    aiCount: side.querySelectorAll('.alm-ai').length,
    tradCount: side.querySelectorAll('.alm-trad').length,
    tradOpen: (function () { const d = side.querySelector('.alm-trad'); return d ? !!d.open : null; })(),
    tradSummaryAria: attr(side, '.alm-trad summary', 'aria-expanded'),
    hourTiles: side.querySelectorAll('.alm-hour').map(function (e) { return { text: e.textContent, pressed: e.getAttribute('aria-pressed'), ariaLabel: e.getAttribute('aria-label'), active: e._classes.has('is-active'), tag: e.tagName, type: e.type }; }),
    hourTilesInline: inline.querySelectorAll('.alm-hour').length,
    hourDetail: txt(side, '.alm-hour-detail'),
    hourDetailInline: txt(inline, '.alm-hour-detail'),
    hourStart: txt(side, '.alm-hours-start'),
    hoursNote: txt(side, '.alm-hours-note'),
    hoursTitle: txt(side, '.alm-hours-title'),
    detailsCount: side.querySelectorAll('details').length,
    panelId: panel ? panel.id : null,
    controlsResolves: !!(panel && panel.id && currentDocument.getElementById(panel.id) === panel),
    errorTitle: txt(side, '.alm-error-title'),
    errorText: txt(side, '.alm-error-text'),
    retryPresent: !!side.querySelector('.alm-retry'),
    pendingText: txt(side, '.alm-pending'),
    skeletonPresent: !!side.querySelector('.alm-skeleton'),
    ariaBusy: card ? card.getAttribute('aria-busy') : null,
    activeTag: active ? active.tagName : null,
    activeClass: active && active._classes ? Array.from(active._classes) : [],
    activeIsAiBtn: active === aiBtn,
    focusOutline: side.querySelector('.alm-inline-summary') ? inline.querySelector('.alm-inline-summary').getAttribute('tabindex') : null,
    inlineSummaryTabIndex: (function () { const s = inline.querySelector('.alm-inline-summary'); return s ? (s.getAttribute('tabindex') || '0') : null; })()
  };
}
function requestsSnapshot() { return requests.map(function (r) { return { url: r.url, method: r.method, body: r.body }; }); }
function out(extra) {
  const o = { scenario: scenario, requests: requestsSnapshot() };
  Object.keys(extra || {}).forEach(function (k) { o[k] = extra[k]; });
  console.log(JSON.stringify(o));
}

/* ---------- 各场景的 fetch 行为 ---------- */
let mode = 'real';

function defaultHandler(call) {
  if (call.method === 'GET') return ok(200, TODAY);
  if (call.method === 'POST') {
    if (mode === 'fallback') return ok(200, { ok: true, date: DATE, usedAi: false, fallback: true, text: AI_TEXT, notice: 'AI 暂不可用，已保留本地提醒' });
    if (mode === 'ai') return ok(200, { ok: true, date: DATE, usedAi: true, fallback: false, text: AI_TEXT });
    if (mode === '503') return ok(503, { ok: false, error: 'AI 未配置' });
    if (mode === '409') return ok(409, { ok: false, stale: true, error: '日期已变，请刷新今日求职签' });
    if (mode === 'network') throw new Error('network down');
    return ok(200, { ok: true, date: DATE, usedAi: false, fallback: true, text: AI_TEXT, notice: 'AI 暂不可用，已保留本地提醒' });
  }
  throw new Error('unexpected request: ' + call.method + ' ' + call.url);
}

/* ---------- 启动 ---------- */
const windowObj = {
  innerHeight: 900,
  setTimeout: function (fn, ms) { const t = setTimeout(fn, ms); if (t && t.unref) t.unref(); return t; },
  clearTimeout: function (id) { clearTimeout(id); }
};
const sandbox = {
  document: dom.doc,
  window: windowObj,
  fetch: fetchMock,
  AbortController: AbortController,
  console: console,
  setTimeout: setTimeout,
  clearTimeout: clearTimeout
};

async function main() {
  /* 场景准备：先设置 handler */
  if (scenario === 'load_ok') {
    mode = 'real';
    handler = function (call) { return defaultHandler(call); };
    vm.runInNewContext(code, sandbox, { filename: jsPath });
    await flush();
    out({ afterLoad: snap() });
    return;
  }

  if (scenario === 'load_error') {
    let fail = true;
    handler = function (call) {
      if (fail) return ok(503, { ok: false, error: '引擎暂不可用' });
      return defaultHandler(call);
    };
    vm.runInNewContext(code, sandbox, { filename: jsPath });
    await flush();
    const errorSnap = snap();
    fail = false;
    const retry = dom.side.querySelector('.alm-retry');
    if (!retry) throw new Error('error state has no .alm-retry');
    const before = requests.length;
    retry.click();
    await flush();
    out({ error: errorSnap, afterRetry: snap(), retryRequests: requestsSnapshot().slice(before) });
    return;
  }

  if (scenario === 'toggle_details') {
    mode = 'real';
    handler = function (call) { return defaultHandler(call); };
    vm.runInNewContext(code, sandbox, { filename: jsPath });
    await flush();
    const before = snap();
    const det = dom.side.querySelector('details.alm-trad');
    if (!det) throw new Error('no details.alm-trad');
    det.open = true;
    det.dispatchEvent({ type: 'toggle' });
    const opened = snap();
    det.open = false;
    det.dispatchEvent({ type: 'toggle' });
    const closed = snap();
    out({ before: before, opened: opened, closed: closed });
    return;
  }

  if (scenario === 'ai_fallback') {
    mode = 'fallback';
    handler = function (call) { return defaultHandler(call); };
    vm.runInNewContext(code, sandbox, { filename: jsPath });
    await flush();
    const btn = dom.side.querySelector('.alm-ai-btn');
    if (!btn) throw new Error('no .alm-ai-btn');
    const before = snap();
    btn.click();
    const loading = snap();
    await flush();
    const afterClick = snap();
    dom.side.querySelector('.alm-ai-btn').click();
    await flush();
    const afterCollapse = snap();
    dom.side.querySelector('.alm-ai-btn').click();
    await flush();
    const afterReclick = snap();
    out({ before: before, loading: loading, afterClick: afterClick, afterCollapse: afterCollapse, afterReclick: afterReclick });
    return;
  }

  if (scenario === 'ai_used') {
    mode = 'ai';
    handler = function (call) { return defaultHandler(call); };
    vm.runInNewContext(code, sandbox, { filename: jsPath });
    await flush();
    const before = snap();
    dom.side.querySelector('.alm-ai-btn').click();
    await flush();
    out({ before: before, afterClick: snap() });
    return;
  }

  if (scenario === 'ai_error') {
    mode = 'network';
    handler = function (call) { return defaultHandler(call); };
    vm.runInNewContext(code, sandbox, { filename: jsPath });
    await flush();
    const before = snap();
    dom.side.querySelector('.alm-ai-btn').click();
    await flush();
    const failed = snap();
    mode = 'fallback';
    dom.side.querySelector('.alm-ai-btn').click();
    await flush();
    out({ before: before, failed: failed, retried: snap() });
    return;
  }

  if (scenario === 'ai_503') {
    mode = '503';
    handler = function (call) { return defaultHandler(call); };
    vm.runInNewContext(code, sandbox, { filename: jsPath });
    await flush();
    dom.side.querySelector('.alm-ai-btn').click();
    await flush();
    out({ afterClick: snap() });
    return;
  }

  if (scenario === 'ai_stale') {
    mode = '409';
    handler = function (call) { return defaultHandler(call); };
    vm.runInNewContext(code, sandbox, { filename: jsPath });
    await flush();
    dom.side.querySelector('.alm-ai-btn').click();
    await flush();
    const stale = snap();
    const before = requests.length;
    const refresh = dom.side.querySelector('[data-ai-refresh]');
    if (!refresh) throw new Error('stale state has no [data-ai-refresh]');
    refresh.click();
    await flush();
    out({ stale: stale, afterRefresh: snap(), refreshRequests: requestsSnapshot().slice(before), loadingSnapshot: null });
    return;
  }

  if (scenario === 'ai_loading_double_click') {
    let release;
    handler = function (call) {
      if (call.method === 'GET') return defaultHandler(call);
      return new Promise(function (resolve) { release = function () { resolve(ok(200, { ok: true, date: DATE, usedAi: false, fallback: true, text: AI_TEXT, notice: 'AI 暂不可用，已保留本地提醒' })); }; });
    };
    vm.runInNewContext(code, sandbox, { filename: jsPath });
    await flush();
    const btn = dom.side.querySelector('.alm-ai-btn');
    btn.click();
    await flush(3);
    const loadingSnap = snap();
    dom.side.querySelector('.alm-ai-btn').click();
    dom.side.querySelector('.alm-ai-btn').click();
    await flush(3);
    const postsWhileLoading = requests.filter(function (r) { return r.method === 'POST'; }).length;
    if (typeof release !== 'function') throw new Error('POST handler never called');
    release();
    await flush();
    out({ loading: loadingSnap, after: snap(), postsWhileLoading: postsWhileLoading });
    return;
  }

  if (scenario === 'text_safety') {
    const evil = JSON.parse(JSON.stringify(TODAY));
    evil.jobAdvice.keyword = '<img src=x onerror="window.__xss=1">签题';
    evil.jobAdvice.jobDo[0] = '<b>粗体?</b> 宜';
    evil.jobAdvice.actionTip[0] = '<script>window.__xss=2</script>提示';
    evil.disclaimer = '<i>免责</i>';
    handler = function (call) { return ok(200, evil); };
    vm.runInNewContext(code, sandbox, { filename: jsPath });
    await flush();
    const side = dom.side;
    out({
      afterLoad: snap(),
      injectedTags: side.querySelectorAll('img, b, i, script').map(function (e) { return e.tagName; }),
      literalKeywordShown: side.textContent.indexOf(evil.jobAdvice.keyword) >= 0,
      xssFlag: typeof sandbox.__xss === 'undefined' ? null : sandbox.__xss
    });
    return;
  }

  if (scenario === 'hour_select') {
    mode = 'real';
    handler = function (call) { return defaultHandler(call); };
    vm.runInNewContext(code, sandbox, { filename: jsPath });
    await flush();
    const det = dom.side.querySelector('details.alm-trad');
    det.open = true;
    det.dispatchEvent({ type: 'toggle' });
    const opened = snap();
    const reqBefore = requestsSnapshot();
    dom.side.querySelectorAll('.alm-hour')[0].click();
    const afterZi = snap();
    dom.side.querySelectorAll('.alm-hour')[11].click();
    const afterHai = snap();
    dom.side.querySelectorAll('.alm-hour')[6].click();
    const afterWu = snap();
    out({ opened: opened, afterZi: afterZi, afterHai: afterHai, afterWu: afterWu, reqBefore: reqBefore, reqAfter: requestsSnapshot() });
    return;
  }

  if (scenario === 'hour_23') {
    const late = JSON.parse(JSON.stringify(TODAY));
    late.asOf = '23:30';
    late.traditional.ganzhi.day = '丁卯';
    late.traditional.dailyGanzhi = { year: '甲子', month: '乙丑', day: '丙寅' };
    late.traditional.hourGanzhi = '戊子';
    late.traditional.hourBranch = '子';
    late.traditional.hourLabel = '子时 · 23:00–00:59';
    late.traditional.hourIndex = 0;
    late.traditional.hours = globalThis.__synthHours(0, '丁卯', '2099-03-15', '2099-03-16');
    late.traditional.hours[0].timeGanzhi = '戊子';
    handler = function (call) { return ok(200, late); };
    vm.runInNewContext(code, sandbox, { filename: jsPath });
    await flush();
    const det = dom.side.querySelector('details.alm-trad');
    det.open = true;
    det.dispatchEvent({ type: 'toggle' });
    const opened = snap();
    dom.side.querySelectorAll('.alm-hour')[6].click();
    const afterOther = snap();
    dom.side.querySelectorAll('.alm-hour')[0].click();
    const backToZi = snap();
    out({ opened: opened, afterOther: afterOther, backToZi: backToZi, requests: requestsSnapshot() });
    return;
  }

  if (scenario === 'legacy_hour_fallback') {
    const legacy = JSON.parse(JSON.stringify(TODAY));
    delete legacy.asOf;
    ['dailyGanzhi', 'hourGanzhi', 'hourBranch', 'hourLabel', 'hourIndex', 'hourRule', 'hours'].forEach(function (k) { delete legacy.traditional[k]; });
    handler = function (call) { return ok(200, legacy); };
    vm.runInNewContext(code, sandbox, { filename: jsPath });
    await flush();
    const det = dom.side.querySelector('details.alm-trad');
    det.open = true;
    det.dispatchEvent({ type: 'toggle' });
    out({ afterLoad: snap() });
    return;
  }

  if (scenario === 'hour_invalid') {
    const bad = JSON.parse(JSON.stringify(TODAY));
    bad.traditional.hours = bad.traditional.hours.slice(0, 11);
    handler = function (call) { return ok(200, bad); };
    vm.runInNewContext(code, sandbox, { filename: jsPath });
    await flush();
    const det = dom.side.querySelector('details.alm-trad');
    det.open = true;
    det.dispatchEvent({ type: 'toggle' });
    out({ afterLoad: snap() });
    return;
  }

  throw new Error('unknown scenario: ' + scenario);
}

main().then(function () {
  /* 让未 await 的 promise 有机会跑完；然后主动退出，避免被无用 timer 拖住 */
  setTimeout(function () { process.exit(0); }, 30);
}).catch(function (err) {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
'''

_HARNESS_FILE = None


def _harness_path():
    global _HARNESS_FILE
    if _HARNESS_FILE is None:
        fd, name = tempfile.mkstemp(prefix="almanac-ui-harness-", suffix=".js")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(HARNESS)
        _HARNESS_FILE = name
        atexit.register(lambda: os.path.exists(name) and os.unlink(name))
    return _HARNESS_FILE


@functools.lru_cache(maxsize=None)
def run_scenario(name):
    """跑一个场景，返回 harness 的 JSON。断言失败/脚本异常时抛 AssertionError。"""
    proc = subprocess.run(
        [NODE, _harness_path(), str(JS), name],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0:
        raise AssertionError("harness %r 退出码 %s\nstderr:\n%s" % (name, proc.returncode, proc.stderr[-3000:]))
    lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
    if not lines:
        raise AssertionError("harness %r 没有 JSON 输出\nstderr:\n%s" % (name, proc.stderr[-2000:]))
    return json.loads(lines[-1])


# ---------------------------------------------------------------------------
# CSS / 颜色 小工具
# ---------------------------------------------------------------------------


def _strip_comments(css):
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _walk_rules(css):
    """返回 [(prelude, body)]；递归进入 @media/@supports，跳过 @keyframes。"""
    out = []

    def walk(text):
        i, n, buf = 0, len(text), []
        while i < n:
            ch = text[i]
            if ch == "{":
                prelude = "".join(buf).strip()
                buf = []
                depth, j = 1, i + 1
                while j < n and depth:
                    if text[j] == "{":
                        depth += 1
                    elif text[j] == "}":
                        depth -= 1
                    j += 1
                body = text[i + 1:j - 1]
                if prelude.startswith("@"):
                    if prelude.startswith("@media") or prelude.startswith("@supports"):
                        walk(body)
                else:
                    out.append((prelude, body))
                i = j
            elif ch in ";}":
                buf = []
                i += 1
            else:
                buf.append(ch)
                i += 1

    walk(_strip_comments(css))
    return out


def _var_map(css, selector):
    m = re.search(re.escape(selector) + r"\s*\{([^{}]*)\}", css)
    if not m:
        raise AssertionError("找不到变量块 " + selector)
    return dict(re.findall(r"(--alm-[\w-]+)\s*:\s*([^;]+);", m.group(1)))


def _rgb(value):
    """#rrggbb / rgb() / rgba() / 已解析的 3 元组 -> (r,g,b) 0..255。"""
    if isinstance(value, (tuple, list)):
        return tuple(float(x) for x in value[:3])
    c = str(value).strip()
    if c.startswith("#"):
        h = c[1:]
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    m = re.match(r"rgba?\(([^)]+)\)", c)
    if not m:
        raise AssertionError("无法解析颜色: %r" % (value,))
    nums = [x.strip() for x in m.group(1).split(",")]
    return tuple(float(x) for x in nums[:3])


def _alpha(value):
    if isinstance(value, (tuple, list)):
        return 1.0
    c = str(value).strip()
    if c.startswith("#"):
        return 1.0
    m = re.match(r"rgba\(([^)]+)\)", c)
    if not m:
        return 1.0
    nums = [x.strip() for x in m.group(1).split(",")]
    return float(nums[3]) if len(nums) > 3 else 1.0


def _over(fg, bg):
    """把 fg（可带 alpha）合成到不透明 bg 上，返回 (r,g,b)。"""
    fr, fg_, fb = _rgb(fg)
    br, bg_, bb = _rgb(bg)
    a = _alpha(fg)
    return (fr * a + br * (1 - a), fg_ * a + bg_ * (1 - a), fb * a + bb * (1 - a))


def _luminance(rgb):
    def lin(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (lin(x) for x in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(fg, bg):
    a, b = _luminance(_rgb(fg)), _luminance(_rgb(bg))
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def _min_height(rules, selector):
    vals = []
    for prelude, body in rules:
        if prelude.strip() != selector:
            continue
        m = re.search(r"min-height:\s*(\d+(?:\.\d+)?)px", body)
        if m:
            vals.append(float(m.group(1)))
    return max(vals) if vals else None


# ---------------------------------------------------------------------------
# 静态结构
# ---------------------------------------------------------------------------


class AlmanacStaticTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = JS.read_text(encoding="utf-8")
        cls.css = CSS.read_text(encoding="utf-8")

    def test_assets_exist_and_are_self_contained(self):
        self.assertTrue(JS.is_file())
        self.assertTrue(CSS.is_file())
        self.assertIn("data-almanac-slot", self.js)
        # 所有服务端文本只能经 textContent 插入；不拼 HTML。
        for banned in ("innerHTML", "insertAdjacentHTML", "outerHTML", "document.write"):
            self.assertNotIn(banned, self.js, banned + " 不应出现在 almanac.js")
        # UI 不硬编码今日文案/日期/农历（这些只来自 GET /api/almanac/today）。
        for golden in ("收束充电", "冬月十九", "2026-12-27"):
            self.assertNotIn(golden, self.js)
            self.assertNotIn(golden, self.css)

    def test_three_pages_mount_without_touching_shell(self):
        for name in ALMANAC_PAGES:
            with self.subTest(page=name):
                html = (UI / name).read_text(encoding="utf-8")
                self.assertEqual(html.count("/static/almanac.css"), 1)
                self.assertEqual(html.count("/static/almanac.js"), 1)
                self.assertIn('<link rel="stylesheet" href="/static/almanac.css">', html)
                self.assertIn('<script src="/static/almanac.js" defer></script>', html)
                # 本页自己的样式先加载，签样式最后覆盖，不抢旧样式优先级。
                self.assertLess(html.index('href="/static/shell.css"'), html.index('href="/static/almanac.css"'))
                self.assertIn('data-almanac-slot="side"', html)
                self.assertIn('data-almanac-slot="inline"', html)
                self.assertEqual(html.count('data-almanac-slot="side"'), 1)
                self.assertEqual(html.count('data-almanac-slot="inline"'), 1)

                aside = re.search(r'<aside class="yside".*?</aside>', html, re.S)
                self.assertIsNotNone(aside, "侧栏不得被改动结构")
                aside = aside.group(0)
                # 原四入口仍在（首页 / 三工作页）。
                for href in ('href="/"', 'href="/search"', 'href="/resumes"', 'href="/tracker"'):
                    self.assertIn(href, aside)
                # 侧栏签挂在导航之后、快捷跳转按钮/本地模式小字之前，底部控件保留。
                self.assertIn('almanac-mount--side" data-almanac-slot="side"', aside)
                pos = aside.index('data-almanac-slot="side"')
                self.assertLess(aside.index('href="/tracker"'), pos)
                self.assertGreater(aside.index('class="yside-kbtn"'), pos)
                self.assertGreater(aside.index('class="yside-foot"'), pos)
                self.assertIn("快速跳转", aside)
                self.assertIn("本地模式 · 不自动投递", aside)
                self.assertIn("资料保存在这台电脑", aside)

                # 正文入口在 <main> 顶部、hero 之前。
                m = re.search(
                    r'<main[^>]*>\s*<div class="almanac-mount almanac-mount--inline" data-almanac-slot="inline"></div>\s*<(?:section|header)',
                    html,
                )
                self.assertIsNotNone(m, "inline 挂载应位于 main 顶部、hero 之前")

    def test_other_pages_do_not_mount_almanac(self):
        others = sorted(p.name for p in UI.glob("*.html") if p.name not in ALMANAC_PAGES)
        self.assertTrue(others, "至少应有其它旧页用于对照")
        for name in others:
            with self.subTest(page=name):
                html = (UI / name).read_text(encoding="utf-8")
                low = html.lower()
                self.assertNotIn("almanac", low)
                self.assertNotIn("alm-", low)

    def test_css_selectors_are_scoped(self):
        rules = _walk_rules(self.css)
        self.assertGreater(len(rules), 60, "CSS 规则数量异常")
        allowed_exact = {
            "details[open] > summary .alm-chev",
            "details[open] > summary .alm-more-open",
            "details[open] > summary .alm-more-closed",
            ".yside",
        }
        scoped_prefixes = (".alm-", ".almanac-mount", ".yside::-webkit-scrollbar")
        bad = []
        for prelude, _body in rules:
            for sel in prelude.split(","):
                sel = sel.strip()
                if not sel:
                    continue
                if sel in allowed_exact or sel.startswith(scoped_prefixes):
                    continue
                bad.append(sel)
        self.assertEqual(bad, [], "出现越界选择器，可能改到旧壳: %r" % bad)
        # 不覆盖旧壳块级布局/顶底栏控件。
        for forbidden in (".yhead", ".ybotnav", ".app-shell", ".yside-link", ".yside-foot", ".yside-kbtn"):
            self.assertNotRegex(self.css.replace(".yside::-webkit-scrollbar", ""), re.escape(forbidden) + r"\s*[,{]")

        # 减少动态偏好下停用动画。
        self.assertIn("@media (prefers-reduced-motion: reduce)", self.css)
        motion = re.search(r"@media \(prefers-reduced-motion: reduce\)\s*\{(.*)\}\s*$", _strip_comments(self.css), re.S)
        self.assertIsNotNone(motion)
        self.assertIn("animation: none", motion.group(1))
        self.assertIn("transition: none", motion.group(1))

        # 窄屏入口在 <=960 出现、桌面隐藏；侧栏反之。
        mobile = re.search(r"@media \(max-width: 960px\)\s*\{(.*?)\n\}", _strip_comments(self.css), re.S)
        self.assertIsNotNone(mobile)
        block = mobile.group(1)
        self.assertRegex(block, r"\.almanac-mount--side\s*\{\s*display:\s*none")
        self.assertRegex(block, r"\.almanac-mount--inline\s*\{\s*display:\s*block")

    def test_hour_tiles_styles_are_present_and_wrap_safely(self):
        # 十二时辰：换行网格（auto-fit + minmax）与等宽区间字；长文本可断行。
        for needle in (
            ".alm-hours-title", ".alm-hours-hint", ".alm-hour-grid", ".alm-hour",
            ".alm-hour.is-active", ".alm-hour-branch", ".alm-hour-gz", ".alm-hour-range",
            ".alm-hour-detail", ".alm-hours-start", ".alm-hours-note",
            ".almanac-mount--inline .alm-hour-grid", ".almanac-mount--inline .alm-hour",
        ):
            self.assertIn(needle, self.css, needle)
        self.assertIn("grid-template-columns: repeat(auto-fit, minmax(64px, 1fr))", self.css)
        self.assertIn("grid-template-columns: repeat(auto-fit, minmax(72px, 1fr))", self.css)
        self.assertIn("overflow-wrap: anywhere", self.css)
        self.assertIn("min-width: 0", self.css)
        # 展开详情中的「当前时柱/当前上海时间/十二时辰」文案只在 JS 里由接口字段拼装，不硬编码真实干支。
        self.assertIn("当前上海时间", self.js)
        self.assertIn("当前时柱", self.js)
        self.assertIn("十二时辰时柱", self.js)
        self.assertIn("主签按日固定，时柱按子初换日", self.js)
        self.assertIn("日起点（子初换日）", self.js)

    def test_text_contrast_ratios_at_least_4_5(self):
        css = _strip_comments(self.css)
        for theme in (".almanac-mount--side", ".almanac-mount--inline"):
            v = _var_map(css, theme)
            bg = v["--alm-bg"]
            panel = v["--alm-panel-bg"]
            pairs = [
                ("正文/签纸", v["--alm-ink"], _rgb(bg)),
                ("次正文/签纸", v["--alm-ink-2"], _rgb(bg)),
                ("弱化字/签纸", v["--alm-muted"], _rgb(bg)),
                ("强调字/签纸", v["--alm-accent"], _rgb(bg)),
                ("强调浅字/签纸", v["--alm-accent-ink"], _rgb(bg)),
                ("宜徽章字/徽章底", v["--alm-mark-ink"], _rgb(v["--alm-mark-bg"])),
                ("忌标记字/签纸", v["--alm-mark-dont-ink"], _rgb(bg)),
                ("标签字/标签底", v["--alm-chip-ink"], _over(v["--alm-chip-bg"], bg)),
                ("AI 按钮字/按钮底", v["--alm-btn-ink"], _over(v["--alm-btn-bg"], bg)),
                ("AI 按钮字/hover 底", v["--alm-btn-ink"], _over(v["--alm-btn-bg-hover"], bg)),
                ("链接字/签纸", v["--alm-link"], _rgb(bg)),
                ("焦点环/签纸", v["--alm-focus"], _rgb(bg)),
                ("焦点环/按钮底", v["--alm-focus"], _over(v["--alm-btn-bg"], bg)),
                ("面板正文/面板", v["--alm-ink"], _rgb(panel)),
                ("面板次正文/面板", v["--alm-ink-2"], _rgb(panel)),
                ("面板弱化字/面板", v["--alm-muted"], _rgb(panel)),
                ("面板强调字/面板", v["--alm-accent-ink"], _rgb(panel)),
                ("通知字/通知底", v["--alm-notice-ink"], _over(v["--alm-notice-bg"], bg)),
                ("折叠箭头/签纸", v["--alm-chev"], _rgb(bg)),
                ("时柱当前块字/标签底", v["--alm-chip-ink"], _over(v["--alm-chip-bg"], bg)),
                ("时柱当前块枝字/标签底", v["--alm-accent-ink"], _over(v["--alm-chip-bg"], bg)),
                ("时柱范围字/签纸", v["--alm-muted"], _rgb(bg)),
                ("时柱当前范围字/签纸", v["--alm-ink-2"], _rgb(bg)),
            ]
            for label, fg, bg_rgb in pairs:
                with self.subTest(theme=theme, pair=label):
                    ratio = _contrast(fg, bg_rgb)
                    self.assertGreaterEqual(ratio, 4.5, "%s %s 对比度 %.2f < 4.5" % (theme, label, ratio))

    def test_touch_targets_and_visible_focus(self):
        rules = _walk_rules(self.css)
        # 桌面（鼠标）>=24px；窄屏（触摸）主操作 >=44px，小链接 >=24px。
        self.assertGreaterEqual(_min_height(rules, ".alm-ai-btn") or 0, 24)
        self.assertGreaterEqual(_min_height(rules, ".alm-retry") or 0, 24)
        self.assertGreaterEqual(_min_height(rules, ".alm-inline-summary") or 0, 44)
        self.assertGreaterEqual(_min_height(rules, ".almanac-mount--inline .alm-ai-btn") or 0, 44)
        self.assertGreaterEqual(_min_height(rules, ".almanac-mount--inline .alm-trad > summary") or 0, 44)
        self.assertGreaterEqual(_min_height(rules, ".almanac-mount--inline .alm-retry") or 0, 44)
        self.assertGreaterEqual(_min_height(rules, ".almanac-mount--inline .alm-linkbtn") or 0, 24)
        # 新增十二时辰按钮：桌面 >=24px，窄屏触摸 >=44px。
        self.assertGreaterEqual(_min_height(rules, ".alm-hour") or 0, 24)
        self.assertGreaterEqual(_min_height(rules, ".almanac-mount--inline .alm-hour") or 0, 44)

        # 键盘焦点：所有可聚焦控件经 .alm-card :focus-visible 或 inline summary 拿到 2px 外描边。
        self.assertRegex(self.css, r"\.alm-card :focus-visible,\s*\.alm-inline-summary:focus-visible\s*\{[^}]*outline:\s*2px solid var\(--alm-focus\)")
        self.assertNotIn("#0d7a5f", self.css, "旧的硬编码焦点色对比度不足，已统一为变量")

        # 无障碍：只有 .alm-sr-only 一个 live region 负责播报；可见提示（含重试按钮）
        # 不再设 role=status/aria-live，避免同一条错误被读屏念两遍。
        self.assertEqual(self.js.count("aria-live"), 1, "只保留一个 aria-live 播报区")
        self.assertIn("el('p', 'alm-sr-only'", self.js)
        self.assertRegex(self.js, r"live\.setAttribute\('aria-live', 'polite'\)")


# ---------------------------------------------------------------------------
# 行为（Node DOM 桩；不读网络）
# ---------------------------------------------------------------------------


@unittest.skipUnless(NODE, "需要 Node 才能跑 DOM 桩行为测试")
class AlmanacBehaviorTest(unittest.TestCase):
    def test_load_gets_only_today_and_renders_both_mounts(self):
        d = run_scenario("load_ok")
        self.assertEqual(d["requests"], [{"url": "/api/almanac/today", "method": "GET", "body": None}])
        a = d["afterLoad"]
        self.assertEqual(a["phase"], "ready")
        self.assertEqual(a["keyword"], "测试签题")
        # 三组各 3 条（来自 payload，不是硬编码）全部渲染。
        for txt in (
            "测试宜一", "测试宜二", "测试宜三",
            "测试忌一", "测试忌二", "测试忌三",
            "测试提示一", "测试提示二", "测试提示三",
            "2099-03-15", "Asia/Shanghai", "测试月·初一",
            "甲子", "乙丑", "丙寅", "建", "冲马 煞南", "test-source@0.0.0", "test-engine-v1",
            "传统历法 · 本地计算", "测试免责声明：仅作测试。",
            "默认不请求", "白名单", "不含个人信息", "可选 AI 白话",
            "当前上海时间", "11:30", "当前时柱", "午时 · 11:00–12:59", "时柱 庚午",
            "十二时辰时柱", "自子时 23:00 起 · 子初换日",
            "主签按日固定，时柱按子初换日", "日起点（子初换日）：2099-03-14 23:00（上海）",
        ):
            self.assertIn(txt, a["sideText"], txt)
        # 十二时辰 12 个按钮：默认只选当前午时（index 6），两处挂载都渲染且互不串扰。
        self.assertEqual(len(a["hourTiles"]), 12)
        self.assertEqual(a["hourTilesInline"], 12)
        self.assertEqual([i for i, t in enumerate(a["hourTiles"]) if t["pressed"] == "true"], [6])
        self.assertEqual([i for i, t in enumerate(a["hourTiles"]) if t["active"]], [6])
        self.assertTrue(all(t["tag"] == "BUTTON" and t["type"] == "button" for t in a["hourTiles"]))
        self.assertEqual(a["hourTiles"][0]["text"], "子时甲子23:00–00:59")
        self.assertEqual(a["hourTiles"][6]["text"], "午时庚午11:00–12:59")
        self.assertEqual(a["hourTiles"][11]["text"], "亥时乙亥21:00–22:59")
        self.assertEqual(a["hourDetail"], "所选 午时 · 11:00–12:59 · 时柱 庚午 · 日柱 丙寅（按子初换日）")
        self.assertEqual(a["hourDetailInline"], a["hourDetail"])
        self.assertEqual(a["hourStart"], "日起点（子初换日）：2099-03-14 23:00（上海）")
        self.assertIn("主签按日固定，时柱按子初换日", a["hoursNote"])
        # 十二时辰区间：子时 23–00:59，丑时 01–02:59 … 亥时 21–22:59；aria-label 带完整「标签 · 时柱」。
        labels = [t["ariaLabel"] for t in a["hourTiles"]]
        self.assertIn("子时 · 23:00–00:59 · 时柱 甲子", labels[0])
        self.assertIn("丑时 · 01:00–02:59 · 时柱 乙丑", labels[1])
        self.assertIn("午时 · 11:00–12:59 · 时柱 庚午（当前时辰）", labels[6])
        self.assertIn("亥时 · 21:00–22:59 · 时柱 乙亥", labels[11])
        self.assertTrue(all("当前时辰" in labels[i] for i in (6,)))
        self.assertEqual(sum(1 for x in labels if "当前时辰" in x), 1)
        # 本地签可见、AI 默认隐藏且未填充。
        self.assertEqual(a["aiBtnCount"], 1)
        self.assertEqual(a["aiPanelCount"], 1)
        self.assertEqual(a["tradCount"], 1)
        self.assertEqual(a["aiValues"], ["", "", ""])
        self.assertTrue(a["panelHidden"])
        self.assertEqual(a["btnLabel"], "可选 AI 白话")
        self.assertEqual(a["btnExpanded"], "false")
        self.assertFalse(a["btnDisabled"])
        self.assertEqual(a["btnTag"], "BUTTON")
        self.assertTrue(a["controlsResolves"], "aria-controls 应指向面板 id")
        self.assertEqual(a["aiLines"], [
            {"hidden": True, "text": "宜"},
            {"hidden": True, "text": "忌"},
            {"hidden": True, "text": "提示"},
        ])
        self.assertTrue(a["noticeHidden"])
        self.assertEqual(a["liveText"], "")
        self.assertEqual(a["tradSummaryAria"], "false")
        # 窄屏入口：默认收起，摘要紧凑可读，不展开正文。
        self.assertTrue(a["inlinePresent"])
        self.assertFalse(a["inlineOpen"])
        self.assertEqual(a["inlineSummaryAria"], "false")
        self.assertEqual(a["inlinePeek"], "测试签题")
        self.assertEqual(a["inlineSummaryTabIndex"], "0")

    def test_details_toggle_is_local_only(self):
        d = run_scenario("toggle_details")
        self.assertEqual([r["method"] for r in d["requests"]], ["GET"], "展开/收起传统历法不得发 AI 请求")
        b, o, c = d["before"], d["opened"], d["closed"]
        self.assertIs(b["tradOpen"], False)
        self.assertIs(o["tradOpen"], True)
        self.assertEqual(o["tradSummaryAria"], "true")
        self.assertIs(c["tradOpen"], False)
        self.assertEqual(c["tradSummaryAria"], "false")
        # 展开后包含农历/干支/节气/建除/冲煞/口径，以及当前时柱与十二时辰。
        for txt in ("公历", "农历", "年柱", "月柱", "日柱", "节气", "建除", "冲煞", "今日无节气",
                    "当前上海时间", "11:30", "当前时柱", "午时 · 11:00–12:59", "时柱 庚午",
                    "十二时辰时柱", "自子时 23:00 起 · 子初换日", "按子初换日",
                    "主签按日固定，时柱按子初换日"):
            self.assertIn(txt, o["sideText"], txt)
        self.assertNotIn("无（仅到日）", o["sideText"], "有时柱数据时不应再显示旧的仅到日文案")
        self.assertEqual(len(o["hourTiles"]), 12)
        # 展开/收起不改变 AI 状态，按钮文案与面板显隐不变。
        for snap in (b, o, c):
            self.assertEqual(snap["btnLabel"], "可选 AI 白话")
            self.assertEqual(snap["btnExpanded"], "false")
            self.assertTrue(snap["panelHidden"])

    def test_ai_click_fallback_keeps_local_and_toggles_without_extra_requests(self):
        d = run_scenario("ai_fallback")
        reqs = d["requests"]
        self.assertEqual([r["method"] for r in reqs], ["GET", "POST"], "只有点击才 POST，且只发一次")
        self.assertEqual(reqs[1], {"url": "/api/almanac/interpret", "method": "POST", "body": {"date": "2099-03-15"}})
        before, loading, after, collapsed, reclicked = (
            d["before"], d["loading"], d["afterClick"], d["afterCollapse"], d["afterReclick"],
        )
        # 加载中：按钮禁用并提示，面板仍未展开。
        self.assertTrue(loading["btnDisabled"])
        self.assertEqual(loading["btnLabel"], "正在生成…")
        self.assertEqual(loading["btnExpanded"], "false")
        self.assertTrue(loading["panelHidden"])
        self.assertEqual(loading["liveText"], "正在生成白话")
        # 返回 fallback：展开本地白话，说明未调用 AI，失败提示可见。
        self.assertFalse(after["btnDisabled"])
        self.assertEqual(after["btnExpanded"], "true")
        self.assertEqual(after["btnLabel"], "收起本地白话")
        self.assertFalse(after["panelHidden"])
        self.assertEqual(after["panelHead"], "本地白话 · 未调用 AI（AI 暂不可用）")
        self.assertEqual(after["aiValues"], ["测试 AI 宜", "测试 AI 忌", "测试 AI 提示"])
        self.assertTrue(all(ln["hidden"] is False for ln in after["aiLines"]))
        self.assertFalse(after["noticeHidden"])
        self.assertIn("AI 暂不可用，已保留本地提醒", after["noticeText"])
        self.assertIn("本地白话", after["liveText"])
        self.assertTrue(after["activeIsAiBtn"], "完成后焦点应回到触发按钮")
        # 本地签（签题/宜忌/免责/历法）保持完全一致，不被 AI 文本覆盖。
        self.assertEqual(after["localKey"], before["localKey"])
        self.assertEqual(after["keyword"], "测试签题")
        # 收起 / 再展开：只切显隐，不再 POST。
        self.assertEqual(collapsed["btnLabel"], "展开本地白话")
        self.assertEqual(collapsed["btnExpanded"], "false")
        self.assertTrue(collapsed["panelHidden"])
        self.assertEqual(collapsed["localKey"], before["localKey"])
        self.assertEqual(reclicked["btnLabel"], "收起本地白话")
        self.assertEqual(reclicked["btnExpanded"], "true")
        self.assertFalse(reclicked["panelHidden"])
        self.assertEqual(reclicked["localKey"], before["localKey"])
        self.assertEqual(sum(1 for r in d["requests"] if r["method"] == "POST"), 1)

    def test_ai_used_success_is_auxiliary_not_replacement(self):
        d = run_scenario("ai_used")
        self.assertEqual([r["method"] for r in d["requests"]], ["GET", "POST"])
        before, after = d["before"], d["afterClick"]
        self.assertEqual(after["panelHead"], "AI 白话 · 辅助理解，不替代本地签")
        self.assertEqual(after["panelSummary"], "测试 AI 白话摘要")
        self.assertEqual(after["aiValues"], ["测试 AI 宜", "测试 AI 忌", "测试 AI 提示"])
        self.assertEqual(after["btnLabel"], "收起 AI 白话")
        self.assertEqual(after["btnExpanded"], "true")
        self.assertTrue(after["noticeHidden"])
        self.assertEqual(after["liveText"], "AI 白话已生成并展开")
        self.assertFalse(after["panelHidden"])
        self.assertTrue(after["activeIsAiBtn"])
        # 本地签仍在（关键词/免责/历法一致），AI 只是辅助区。
        self.assertEqual(after["localKey"], before["localKey"])
        self.assertEqual(after["keyword"], "测试签题")

    def test_ai_network_failure_keeps_local_then_recovers(self):
        d = run_scenario("ai_error")
        self.assertEqual([r["method"] for r in d["requests"]], ["GET", "POST", "POST"])
        before, failed, retried = d["before"], d["failed"], d["retried"]
        self.assertEqual(failed["localKey"], before["localKey"])
        self.assertFalse(failed["noticeHidden"])
        self.assertIn("连接失败", failed["noticeText"])
        self.assertIn("本地签保持不变", failed["noticeText"])
        self.assertIn("连接失败", failed["liveText"], "错误应进入 aria-live 播报")
        self.assertEqual(failed["btnLabel"], "可选 AI 白话")
        self.assertEqual(failed["btnExpanded"], "false")
        self.assertTrue(failed["panelHidden"])
        self.assertEqual(failed["aiValues"], ["", "", ""])
        self.assertTrue(failed["activeIsAiBtn"])
        # 重试成功 → 展开本地白话，本地签仍不变。
        self.assertEqual(retried["btnLabel"], "收起本地白话")
        self.assertFalse(retried["panelHidden"])
        self.assertEqual(retried["localKey"], before["localKey"])

    def test_ai_503_and_409_stale_handle_gracefully(self):
        d503 = run_scenario("ai_503")
        self.assertEqual([r["method"] for r in d503["requests"]], ["GET", "POST"])
        s = d503["afterClick"]
        self.assertFalse(s["noticeHidden"])
        self.assertIn("AI 白话暂不可用（AI 未配置）", s["noticeText"])
        self.assertIn("本地签保持不变", s["noticeText"])
        self.assertEqual(s["liveText"], s["noticeMsg"])
        self.assertEqual(s["btnLabel"], "可选 AI 白话")
        self.assertTrue(s["panelHidden"])
        self.assertTrue(s["noticeHidden"] is False and s["refreshHidden"] is True)

        d = run_scenario("ai_stale")
        self.assertEqual([r["method"] for r in d["requests"]], ["GET", "POST", "GET"])
        stale, refreshed = d["stale"], d["afterRefresh"]
        self.assertFalse(stale["noticeHidden"])
        self.assertIn("日期已变，请刷新今日求职签", stale["noticeText"])
        self.assertEqual(stale["liveText"], "日期已变，请刷新今日求职签")
        self.assertTrue(stale["refreshHidden"] is False, "stale 时显示刷新入口")
        self.assertEqual(stale["btnLabel"], "可选 AI 白话")
        self.assertTrue(stale["panelHidden"])
        self.assertTrue(stale["refreshText"].startswith("重新读取今日签"))
        # 刷新后回到默认态：AI 重置，焦点落到今日签卡，不残留错误。
        self.assertEqual(d["refreshRequests"], [{"url": "/api/almanac/today", "method": "GET", "body": None}])
        self.assertTrue(refreshed["noticeHidden"])
        self.assertTrue(refreshed["refreshHidden"])
        self.assertEqual(refreshed["btnLabel"], "可选 AI 白话")
        self.assertEqual(refreshed["keyword"], "测试签题")
        self.assertEqual(refreshed["liveText"], "")
        self.assertIn("ARTICLE", refreshed["activeTag"])
        self.assertIn("alm-card", refreshed["activeClass"])

    def test_ai_loading_dedupes_clicks_and_restores_focus(self):
        d = run_scenario("ai_loading_double_click")
        loading, after = d["loading"], d["after"]
        self.assertEqual(d["postsWhileLoading"], 1, "加载中重复点击不应重复 POST")
        self.assertEqual([r["method"] for r in d["requests"]], ["GET", "POST"])
        self.assertTrue(loading["btnDisabled"])
        self.assertEqual(loading["btnLabel"], "正在生成…")
        self.assertEqual(loading["btnExpanded"], "false")
        self.assertTrue(loading["panelHidden"])
        self.assertEqual(loading["liveText"], "正在生成白话")
        self.assertFalse(after["btnDisabled"])
        self.assertEqual(after["btnLabel"], "收起本地白话")
        self.assertEqual(after["btnExpanded"], "true")
        self.assertFalse(after["panelHidden"])
        self.assertTrue(after["activeIsAiBtn"], "加载结束焦点应回到按钮")

    def test_load_error_shows_local_fallback_and_retry(self):
        d = run_scenario("load_error")
        self.assertEqual([r["method"] for r in d["requests"]], ["GET", "GET"])
        err, ok = d["error"], d["afterRetry"]
        self.assertEqual(err["phase"], "error")
        self.assertEqual(err["errorTitle"], "今日签暂未生成")
        self.assertIn("不影响本页其它功能", err["errorText"])
        self.assertEqual(err["btnLabel"], None, "错误态不显示 AI 按钮")
        self.assertTrue(err["retryPresent"])
        self.assertTrue(all(r["method"] == "GET" for r in d["requests"]), "错误态不得触发 AI")
        self.assertEqual(d["retryRequests"], [{"url": "/api/almanac/today", "method": "GET", "body": None}])
        self.assertEqual(ok["phase"], "ready")
        self.assertEqual(ok["keyword"], "测试签题")
        self.assertEqual(ok["btnLabel"], "可选 AI 白话")

    def test_hour_tiles_default_to_current_and_selection_is_local_only(self):
        d = run_scenario("hour_select")
        self.assertEqual(d["reqBefore"], [{"url": "/api/almanac/today", "method": "GET", "body": None}])
        self.assertEqual(d["reqAfter"], d["reqBefore"], "展开与点选时辰都不得发 AI 请求")
        o = d["opened"]
        self.assertEqual(len(o["hourTiles"]), 12)
        self.assertEqual([i for i, t in enumerate(o["hourTiles"]) if t["pressed"] == "true"], [6])
        self.assertIn("所选 午时 · 11:00–12:59 · 时柱 庚午 · 日柱 丙寅（按子初换日）", o["hourDetail"])
        self.assertEqual(o["tradSummaryAria"], "true")
        # 十二时辰顺序：子时 23:00–00:59 起，到亥时 21:00–22:59；第 7 项为当前午时。
        self.assertEqual(o["hourTiles"][0]["text"], "子时甲子23:00–00:59")
        self.assertEqual(o["hourTiles"][6]["text"], "午时庚午11:00–12:59")
        self.assertEqual(o["hourTiles"][11]["text"], "亥时乙亥21:00–22:59")

        # 点选子时：只切本挂载的时柱详情，主签、AI 状态与其余挂载不变。
        z = d["afterZi"]
        self.assertEqual([i for i, t in enumerate(z["hourTiles"]) if t["pressed"] == "true"], [0])
        self.assertEqual(z["hourDetail"], "所选 子时 · 23:00–00:59 · 时柱 甲子 · 日柱 丙寅（按子初换日）")
        self.assertEqual(z["keyword"], o["keyword"])
        self.assertEqual(z["adviceText"], o["adviceText"])
        self.assertEqual(z["disclaimerText"], o["disclaimerText"])
        self.assertEqual(z["hourDetailInline"], o["hourDetailInline"], "侧栏点选不应改写窄屏自己的默认时辰")
        self.assertTrue(z["panelHidden"])
        self.assertEqual(z["btnExpanded"], "false")
        self.assertEqual(z["btnLabel"], "可选 AI 白话")
        self.assertTrue(z["tradOpen"])

        h = d["afterHai"]
        self.assertEqual([i for i, t in enumerate(h["hourTiles"]) if t["pressed"] == "true"], [11])
        self.assertEqual(h["hourDetail"], "所选 亥时 · 21:00–22:59 · 时柱 乙亥 · 日柱 丙寅（按子初换日）")
        self.assertEqual(h["keyword"], o["keyword"])
        self.assertEqual(h["adviceText"], o["adviceText"])
        self.assertEqual(h["disclaimerText"], o["disclaimerText"])
        self.assertTrue(h["panelHidden"])

        # 点回当前午时：恢复默认高亮与默认详情。
        w = d["afterWu"]
        self.assertEqual([i for i, t in enumerate(w["hourTiles"]) if t["pressed"] == "true"], [6])
        self.assertEqual(w["hourDetail"], o["hourDetail"])
        self.assertEqual(d["reqAfter"], d["reqBefore"], "任何点选都只改本地显示")
        self.assertEqual(d["reqAfter"], [{"url": "/api/almanac/today", "method": "GET", "body": None}])

    def test_late_zi_hour_uses_next_day_pillar_but_keeps_daily_sign(self):
        d = run_scenario("hour_23")
        self.assertEqual(d["requests"], [{"url": "/api/almanac/today", "method": "GET", "body": None}])
        o = d["opened"]
        self.assertEqual(o["keyword"], "测试签题")
        for txt in (
            "当前上海时间", "23:30", "日柱", "丁卯（按子初换日；日级主签日柱为 丙寅，主签不变）",
            "当前时柱", "子时 · 23:00–00:59 · 时柱 戊子",
            "日起点（子初换日）：2099-03-15 23:00（上海）",
            "自子时 23:00 起 · 子初换日", "主签按日固定，时柱按子初换日",
        ):
            self.assertIn(txt, o["sideText"], txt)
        self.assertEqual([i for i, t in enumerate(o["hourTiles"]) if t["pressed"] == "true"], [0])
        self.assertEqual(o["hourDetail"], "所选 子时 · 23:00–00:59 · 时柱 戊子 · 日柱 丁卯（按子初换日；日级主签日柱为 丙寅，主签不变）")
        # 23:xx 时列表从今天 23:00 起算：点选列表里的午时，日柱仍是次日的丁卯，不是主签日丙寅。
        other = d["afterOther"]
        self.assertEqual([i for i, t in enumerate(other["hourTiles"]) if t["pressed"] == "true"], [6])
        self.assertEqual(other["hourDetail"], "所选 午时 · 11:00–12:59 · 时柱 庚午 · 日柱 丁卯（按子初换日；日级主签日柱为 丙寅，主签不变）")
        self.assertEqual(other["keyword"], o["keyword"])
        self.assertEqual(other["adviceText"], o["adviceText"])
        self.assertEqual(other["disclaimerText"], o["disclaimerText"])
        self.assertTrue(other["panelHidden"])
        self.assertEqual(other["btnExpanded"], "false")
        self.assertEqual(other["btnLabel"], "可选 AI 白话")
        self.assertEqual(d["requests"], [{"url": "/api/almanac/today", "method": "GET", "body": None}])
        self.assertEqual(d["backToZi"]["hourDetail"], o["hourDetail"])

    def test_payload_without_hour_fields_keeps_daily_only_fallback(self):
        d = run_scenario("legacy_hour_fallback")
        a = d["afterLoad"]
        self.assertEqual(a["keyword"], "测试签题")
        for txt in ("时柱", "无（仅到日）", "无时柱"):
            self.assertIn(txt, a["sideText"], txt)
        self.assertEqual(a["hourTiles"], [])
        self.assertIsNone(a["hourDetail"])
        self.assertNotIn("当前时柱", a["sideText"])
        self.assertNotIn("当前上海时间", a["sideText"])
        self.assertNotIn("十二时辰时柱", a["sideText"])
        self.assertEqual([r["method"] for r in d["requests"]], ["GET"])

    def test_malformed_hour_payload_falls_back_without_breaking_sign(self):
        d = run_scenario("hour_invalid")
        a = d["afterLoad"]
        self.assertEqual(a["keyword"], "测试签题")
        self.assertEqual(a["hourTiles"], [])
        self.assertIsNone(a["hourDetail"])
        self.assertIn("无（仅到日）", a["sideText"])
        self.assertIn("无时柱", a["sideText"])
        self.assertEqual([r["method"] for r in d["requests"]], ["GET"])

    def test_payload_text_is_inserted_as_text_not_html(self):
        d = run_scenario("text_safety")
        self.assertEqual([r["method"] for r in d["requests"]], ["GET"])
        a = d["afterLoad"]
        self.assertEqual(d["injectedTags"], [], "服务端文本不得被当作 HTML 注入")
        self.assertTrue(d["literalKeywordShown"])
        self.assertIsNone(d["xssFlag"])
        self.assertIn('<img src=x onerror="window.__xss=1">签题', a["keyword"])
        self.assertIn("<b>粗体?</b> 宜", a["sideText"])
        self.assertIn("<script>window.__xss=2</script>提示", a["sideText"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
