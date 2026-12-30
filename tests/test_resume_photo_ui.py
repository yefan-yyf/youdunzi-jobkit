# -*- coding: utf-8 -*-
"""在线简历底稿库照片 UI（ui/resumes.html / ui/resume.js / ui/style.css / ui/resume.css）静态与行为测试。

照片核心存储/接口由后端测试覆盖；本文件只验证底稿库前端：
- 每份简历各自的缩略图/空态、上传/更换/移除入口与可访问性；
- 前端校验（JPEG/PNG/WebP、5MB、空文件）、原始 file 上传、错误提示与确认；
- 照片操作不覆盖 dirty 编辑内容、不改变当前底稿、不进入保存 payload / AI 请求；
- 图片加载失败的替代文案与 XSS 转义。

行为测试使用内存里的假 fetch 与假文件（不启动真实服务、不读取真实 data/、不访问网络）；
缺少 Node.js 时自动跳过，静态护栏始终运行。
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
HTML_PATH = UI / "resumes.html"
JS_PATH = UI / "resume.js"
CSS_PATH = UI / "style.css"
RESUME_CSS_PATH = UI / "resume.css"


def _find_node():
    candidates = [shutil.which("node")]
    candidates += sorted(str(p) for p in Path.home().glob(".dsh/dsh-runtimes/*/dependencies/node/bin/node"))
    candidates += ["/opt/homebrew/bin/node", "/usr/local/bin/node"]
    for c in candidates:
        if c and os.access(c, os.X_OK):
            return c
    return None


NODE = _find_node()


def _read(path):
    return Path(path).read_text(encoding="utf-8")


def _strip_js_comments(src):
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    src = re.sub(r"(?m)//[^\n]*$", "", src)
    return src


def _srgb_luminance(hex_color):
    """WCAG 2.1 相对亮度（#rrggbb）。"""
    h = hex_color.lstrip("#")
    channels = []
    for i in (0, 2, 4):
        v = int(h[i:i + 2], 16) / 255.0
        channels.append(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast_ratio(fg, bg):
    a, b = _srgb_luminance(fg), _srgb_luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


class _TagCollector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_startendtag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class ResumePhotoStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = _read(HTML_PATH)
        cls.js = _read(JS_PATH)
        cls.css = _read(CSS_PATH)
        cls.resume_css = _read(RESUME_CSS_PATH)
        cls.collector = _TagCollector()
        cls.collector.feed(cls.html)

    def _attrs(self, elem_id):
        for tag, attrs in self.collector.tags:
            if attrs.get("id") == elem_id:
                return tag, attrs
        self.fail("HTML 缺少 #%s" % elem_id)

    def test_html_photo_hooks_copy_and_accessibility(self):
        tag, attrs = self._attrs("resume-photo-note")
        self.assertEqual(tag, "p")
        start = self.html.index('id="resume-photo-note"')
        note = re.sub(r"<[^>]+>", "", self.html[start:self.html.index("</p>", start)])
        for needle in ("JPEG", "PNG", "WebP", "5MB", "只保存在这台电脑本机", "不会发给 AI", "不会改动简历里的文字"):
            self.assertIn(needle, note, "底稿库照片说明缺少：%s" % needle)

        tag, attrs = self._attrs("editor-photo")
        self.assertEqual(tag, "div")
        self.assertEqual(attrs.get("role"), "group")
        self.assertEqual(attrs.get("aria-label"), "简历照片")

        # 帮助区要提到照片，并说明只存本机/不发给 AI。
        help_html = self.html[self.html.index('class="card subtle resume-help"'):]
        help_text = re.sub(r"<[^>]+>", "", help_html)
        for needle in ("照片", "JPEG / PNG / WebP", "5MB", "只保存在本机", "不会发给 AI", "移除照片只删照片，不改文字"):
            self.assertIn(needle, help_text)

        # 照片区不静态写死任何图片数据，也不使用内联事件处理器。
        self.assertNotIn("data:image", self.html)
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", self.html), "HTML 不应出现内联事件属性")

    def test_photo_js_contract_and_raw_upload(self):
        js = self.js
        for needle in (
            "/api/resumes/photo?id=",
            "/api/resumes/photo-remove",
            '"X-Jobkit-Token": state.token',
            "body: file",
            '"Content-Type": mime',
            "body: JSON.stringify({ id: id })",
            "data-photo-input",
            "data-photo-scope",
            "data-photo-msg",
            "data-photo-action",
            "MAX_PHOTO_BYTES = 5 * 1024 * 1024",
            'PHOTO_ACCEPT = "image/jpeg,image/png,image/webp"',
            "encodeURIComponent(state.token)",
            '"&filename=" + encodeURIComponent(uploadName)',
            'var uploadName = (file && file.name) ? String(file.name) : "照片";',
            "window.confirm(",
            'cache: "no-store"',
        ):
            self.assertIn(needle, js, "resume.js 缺少照片契约片段：%s" % needle)

        # 照片必须以原始文件体上传，不做浏览器端 base64 / FormData / 本地存储。
        for forbidden in ("FormData", "FileReader", "readAsDataURL", "localStorage", "sessionStorage", "data:image"):
            self.assertNotIn(forbidden, js, "照片链路不应出现 %s" % forbidden)

        # 只允许初始化时读取 AI 配置；不应存在第二个 AI 请求入口。
        self.assertEqual(js.count('"/api/ai/'), 1, "应只有 /api/ai/config 一个 AI 端点引用")
        self.assertIn('apiGet("/api/ai/config")', js)

        # 纯函数区（常量、URL、校验、转义）不得触网或写编辑数据。
        a0 = js.index("// ------------------------------------------------------------ 简历照片")
        a1 = js.index("var toastTimer = 0;")
        helpers = _strip_js_comments(js[a0:a1])
        for forbidden in ("fetch(", "apiPost(", "apiGet(", "structured", "state.dirty", "/api/ai"):
            self.assertNotIn(forbidden, helpers, "照片纯函数区不应出现 %s" % forbidden)

        # 交互区：只更新照片元数据，不得调用会覆盖 dirty 编辑区的整页重绘/重置入口。
        b0 = js.index("function findPhotoResume(")
        b1 = js.index("function updateAiCopy(")
        region = _strip_js_comments(js[b0:b1])
        for forbidden in (
            "setCurrentResume(",
            "applyLibrary(",
            "renderEditor(",
            "state.struct =",
            "state.current.name =",
            "state.current.structured",
            "structured",
            "state.dirty =",
            "/api/ai",
            "/api/resumes/save",
            "apiPost(",
            "online_md",
            "FormData",
        ):
            self.assertNotIn(forbidden, region, "照片交互区不应出现 %s（会破坏 dirty 保护或 AI 边界）" % forbidden)
        for required in (
            "state.current.photo = server.photo",
            "renderEditorPhoto();",
            "setBusy(true);",
            "showPhotoMsg(",
            "window.confirm(",
            "validatePhoto(",
            "/api/resumes/photo-remove",
            "cache: \"no-store\"",
        ):
            self.assertIn(required, region, "照片交互区缺少：%s" % required)

        # 接入点：列表与编辑区各自绑定；renderEditor / markDirty / setBusy 均要联动。
        self.assertIn("if (photoListRoot) bindPhotoRoot(photoListRoot, false);", js)
        self.assertIn("if (photoEditorRoot) bindPhotoRoot(photoEditorRoot, true);", js)
        self.assertGreaterEqual(js.count("renderEditorPhoto();"), 3, "renderEditor / applyPhotoResult 应调用 renderEditorPhoto")
        self.assertGreaterEqual(js.count("refreshPhotoDirtyHint();"), 3)
        self.assertIn("if (nameEl) nameEl.disabled = state.busy;", js)
        self.assertIn("if (nameEl) nameEl.disabled = state.busy;\n    syncPhotoControls();\n  }\n\n  function fieldHtml", js.replace("\r\n", "\n"))

    def test_photo_css_scoped_responsive_and_accessible(self):
        marker = "/* ---------- 在线简历照片（/resumes）"
        self.assertIn(marker, self.css)
        block = self.css[self.css.index(marker):]
        for needle in (
            ".rs-photo-note",
            ".rs-photo-cell",
            ".rs-photo-frame",
            ".rs-photo-frame.is-broken",
            ".rs-photo-img",
            "object-fit: contain",
            "object-position: center",
            ".rs-photo-frame-empty",
            ".rs-photo-input",
            "clip-path: inset(50%)",
            ".rs-photo-input:focus-visible + .rs-photo-label",
            "outline: 2px solid var(--accent)",
            ".rs-photo-msg",
            ".rs-photo-msg.ok",
            ".rs-photo-msg.bad",
            ".rs-photo-ops-editor",
            ".rs-photo-dirty-hint",
            ".rs-photo-panel",
            "@media (max-width: 860px)",
            "@media (max-width: 560px)",
            "height: 44px",
            "overflow-wrap: anywhere",
        ):
            self.assertIn(needle, block, "照片样式缺少：%s" % needle)

        # 只追加 .rs-photo-* 作用域，不重定义原有底稿库布局；尽量不用 !important。
        for line in block.splitlines():
            s = line.strip()
            if not s or s.startswith("/*") or s.startswith("*") or s.startswith("}") or "@media" in s:
                continue
            if s.endswith("{"):
                for part in s[:-1].split(","):
                    part = part.strip()
                    self.assertTrue(part.startswith(".rs-photo"), "照片样式必须限定在 .rs-photo-* 作用域: %r" % part)
        self.assertNotIn("!important", block)
        self.assertEqual(block.count("{"), block.count("}"), "照片样式花括号不配对")

    def test_local_only_and_ai_boundary_copy(self):
        # 页面与成功提示都要明确：只存本机、不会发给 AI、不会改文字。
        self.assertGreaterEqual(self.html.count("不会发给 AI"), 2)
        self.assertIn("只保存在这台电脑本机", self.html)
        self.assertGreaterEqual(self.js.count("不会发给 AI"), 2)
        self.assertIn("只保存在本机，不会发给 AI", self.js)
        self.assertIn("只存本机", self.js)
        self.assertIn("都不会改动简历里的文字", self.js)
        self.assertIn("不会覆盖你正在编辑的文字", self.js)
        self.assertIn("只移除这张照片，不会改动在线简历的文字", self.js)
        # 失败提示要区分“明确失败”与“无法确认”，不能一律报成功。
        self.assertIn("无法确认照片是否已保存", self.js)
        self.assertIn("无法确认照片是否已移除", self.js)
        self.assertIn("原照片没有被覆盖", self.js)
        self.assertIn("照片没有被移除", self.js)


    def test_photo_focus_is_restored_after_controls_unlock(self):
        """实机回归：焦点恢复必须发生在 setBusy(false) 之后；校验失败也要还焦点。

        浏览器会忽略对 disabled input 的 focus()，所以 uploadPhoto/removePhoto
        只能在 finally 里先 setBusy(false) 再 focusPhotoInput；change 处理里清空
        input.value 可能让浏览器丢焦点，校验失败分支也要主动聚焦回来。
        """
        js = self.js

        def between(start, end):
            a = js.index(start)
            b = js.index(end, a)
            return js[a:b]

        upload = between("async function uploadPhoto", "async function removePhoto")
        self.assertIn("} finally {", upload)
        self.assertLess(
            upload.index("setBusy(false);"),
            upload.index("focusPhotoInput(id, fromEditor);"),
            "uploadPhoto 必须先在 finally 解除禁用再恢复焦点",
        )
        self.assertEqual(upload.count("focusPhotoInput(id, fromEditor);"), 1, "uploadPhoto 只在 finally 恢复一次焦点")

        remove = between("async function removePhoto", "function onPhotoImgError")
        self.assertIn("} finally {", remove)
        self.assertLess(
            remove.index("setBusy(false);"),
            remove.index("focusPhotoInput(id, fromEditor);"),
            "removePhoto 必须先在 finally 解除禁用再恢复焦点",
        )
        self.assertEqual(remove.count("focusPhotoInput(id, fromEditor);"), 1, "removePhoto 只在 finally 恢复一次焦点")

        change = between('root.addEventListener("change"', 'root.addEventListener("click"')
        bad = change.index("if (bad) {")
        bad_seg = change[bad:change.index("uploadPhoto(id, file, fromEditor);", bad)]
        self.assertIn("focusPhotoInput(id, fromEditor);", bad_seg, "校验失败分支应把焦点还给照片输入")
        self.assertLess(bad_seg.index("showPhotoMsg"), bad_seg.index("focusPhotoInput"))
        self.assertLess(bad_seg.index("focusPhotoInput"), bad_seg.index("return;"))

    def test_photo_secondary_text_contrast_fix(self):
        """features-audit F2：照片元信息 / 空态小字在暖纸底上需 ≥4.5:1（正常字号）。

        ui/style.css 的基础规则仍是 --muted / #87877a；ui/resume.css 在其后加载，
        只把 .rs-photo-meta、.rs-photo-state（空态）与 .rs-photo-empty 的文字色
        覆盖为 --ink-2，不降级 .rs-photo-state.is-on，也不改布局/背景。
        """
        # 1) 加载顺序：resume.css 必须在 style.css 之后，覆盖才会生效。
        self.assertLess(
            self.html.index('href="/static/style.css"'),
            self.html.index('href="/static/resume.css"'),
            "resume.css 必须在 style.css 之后加载",
        )
        # 2) 覆盖规则：仅文字颜色、限定在照片作用域、无 !important、只覆盖指定选择器。
        marker = "features-audit F2"
        self.assertIn(marker, self.resume_css, "resume.css 缺少 F2 对比度覆盖说明")
        block = self.resume_css[self.resume_css.index(marker):]
        head = block[block.rindex("*/") + 2:block.index("{")]
        body = block[block.index("{") + 1:block.index("}")]
        selectors = [s.strip() for s in head.split(",")]
        self.assertEqual(
            selectors,
            [".rs-photo-state:not(.is-on)", ".rs-photo-meta", ".rs-photo-empty"],
        )
        self.assertIn("color: var(--ink-2)", body)
        self.assertNotIn("background", body)
        self.assertNotIn("display", body)
        self.assertNotIn("font-size", body)
        self.assertNotIn("!important", block)
        # .is-on 仍由 style.css 的强调色负责，不会被 :not(.is-on) 误伤。
        self.assertIn(".rs-photo-state.is-on { color: var(--accent-ink); }", self.css)
        # 基础声明仍在 style.css，证明这条覆盖是真正必要的（而不是改错了文件）。
        self.assertIn(".rs-photo-state { color: var(--muted);", self.css)
        self.assertIn(".rs-photo-meta { margin: 3px 0 0; color: var(--muted);", self.css)
        self.assertIn("color: #87877a;", self.css)

        # 3) 实测色值：--ink-2 在报告实测/最暗背景上均 ≥4.5；旧色可复现 F2 失败。
        tokens = dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;", self.css))
        ink2 = tokens["--ink-2"]
        self.assertEqual(ink2.lower(), "#3d4a41")
        backgrounds = (
            "#f5f2ea",  # --paper / .rs-photo-meta 实测底
            "#f1f0e8",  # .rs-photo-state 空态实测底
            "#fbf7ee",  # 浅卡片底
            "#efebe0",  # --paper-2 / 空照片框渐变底端
            "#fffefa",  # 空照片框渐变顶端
            "#f2efe5",  # 空照片框实测像素范围最暗端
            "#fcfaf4",  # 空照片框实测像素范围最亮端
            "#e5eae0",  # 面板左上 7% 强调色晕染叠加 --paper 的最暗角落
        )
        for bg in backgrounds:
            self.assertGreaterEqual(
                _contrast_ratio(ink2, bg), 4.5,
                "--ink-2 %s 在 %s 上不足 4.5:1" % (ink2, bg),
            )
        # 原实现确实不达标（避免测试变成对任意深色的空断言）。
        self.assertLess(_contrast_ratio(tokens["--muted"], "#f5f2ea"), 4.5)
        self.assertLess(_contrast_ratio("#87877a", "#f2efe5"), 4.5)


HARNESS = r'''
'use strict';
const fs = require('fs');
const vm = require('vm');

const jsCode = fs.readFileSync(process.argv[2], 'utf8');
const htmlText = fs.readFileSync(process.argv[3], 'utf8');

let lastFocused = null;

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
  toggle(name, force) {
    const on = force === undefined ? !this.contains(name) : !!force;
    if (on) this.add(name); else this.remove(name);
    return on;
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
    this._value = undefined;
    this.files = undefined;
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
  get value() {
    if (this._value !== undefined) return this._value;
    if (this.hasAttribute('value')) return this.getAttribute('value');
    if (this.tagName === 'TEXTAREA') return this.textContent;
    return '';
  }
  set value(v) { this._value = String(v); }
  get dataset() {
    const out = {};
    for (const key in this.attrs) {
      if (key.indexOf('data-') === 0) {
        out[key.slice(5).replace(/-([a-z])/g, function (m, c) { return c.toUpperCase(); })] = this.attrs[key];
      }
    }
    return out;
  }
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
  get innerHTML() {
    return this.childNodes.map(function (n) {
      return n.nodeType === 3 ? n.textContent : '<' + n.tagName.toLowerCase() + '>';
    }).join('');
  }
  set innerHTML(v) {
    this.childNodes = [];
    const parsed = parseHTML(String(v == null ? '' : v));
    const kids = parsed.childNodes.slice();
    for (let i = 0; i < kids.length; i++) this.appendChild(kids[i]);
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
  addEventListener(type, fn, capture) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push({ fn: fn, capture: !!capture });
  }
  querySelector(sel) { return querySelector(this, sel); }
  querySelectorAll(sel) { return querySelectorAll(this, sel); }
  matches(sel) { return matches(this, sel); }
  closest(sel) {
    let node = this;
    while (node && node.nodeType === 1) {
      if (matches(node, sel)) return node;
      node = node.parentNode;
    }
    return null;
  }
  contains(other) {
    let node = other;
    while (node) {
      if (node === this) return true;
      node = node.parentNode;
    }
    return false;
  }
  focus() {
    // 与浏览器一致：禁用的 input 不能被聚焦；防止“先 focus 再解除禁用”的回归漏过。
    if (this.disabled) return;
    lastFocused = this;
  }
}

function decodeEntities(s) {
  return String(s)
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&amp;/g, '&');
}

function parseAttributes(src, el) {
  const re = /([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
  let m;
  while ((m = re.exec(src || ''))) {
    const raw = m[2] !== undefined ? m[2] : (m[3] !== undefined ? m[3] : (m[4] !== undefined ? m[4] : ''));
    el.setAttribute(m[1], decodeEntities(raw));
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
    if (text) stack[stack.length - 1].appendChild(new TextNode(decodeEntities(text)));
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
  if (tail) stack[stack.length - 1].appendChild(new TextNode(decodeEntities(tail)));
  return root;
}

function matchesSimple(el, sel) {
  if (!el || el.nodeType !== 1) return false;
  let s = sel;
  if (s === '*') return true;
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

function makeDocument(root, body) {
  const docListeners = Object.create(null);
  return {
    readyState: 'complete',
    body: body,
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
  const path = [];
  let node = target;
  while (node) { path.push(node); node = node.parentNode; }
  // capture phase (root -> target)
  for (let i = path.length - 1; i >= 0; i--) {
    const n = path[i];
    const list = n.listeners && n.listeners[type];
    if (!list) continue;
    for (let j = 0; j < list.length; j++) {
      if (list[j].capture) { ev.currentTarget = n; list[j].fn.call(n, ev); }
    }
  }
  // bubble phase (target -> root)
  for (let i = 0; i < path.length; i++) {
    const n = path[i];
    const list = n.listeners && n.listeners[type];
    if (!list) continue;
    for (let j = 0; j < list.length; j++) {
      if (!list[j].capture) { ev.currentTarget = n; list[j].fn.call(n, ev); }
    }
  }
  return ev;
}

function click(el) {
  if (!el || el.disabled) return null;
  return dispatch(el, 'click', {});
}

function chooseFile(input, file) {
  input.files = [file];
  input.value = 'C:\\fakepath\\' + (file && file.name ? file.name : 'photo');
  return dispatch(input, 'change', {});
}

const waitTick = function () { return new Promise(function (resolve) { setImmediate(resolve); }); };
async function flush(n) {
  n = n || 12;
  for (let i = 0; i < n; i++) await waitTick();
}

const textOf = function (node) { return node ? node.textContent : ''; };
const hasText = function (node, sub) { return textOf(node).indexOf(sub) !== -1; };

function assert(cond, msg) {
  if (!cond) throw new Error('断言失败: ' + (msg || '条件不成立'));
}
function eq(actual, expected, msg) {
  if (actual !== expected) {
    throw new Error((msg || '值不相等') + ': 期望 ' + JSON.stringify(expected) + '，实际 ' + JSON.stringify(actual));
  }
}
function includes(hay, needle, msg) {
  if (String(hay).indexOf(needle) === -1) {
    throw new Error((msg || '缺少文本') + ': 期望包含 ' + JSON.stringify(needle) + '，实际 ' + JSON.stringify(String(hay).slice(0, 400)));
  }
}

// ------------------------------------------------------------ 假数据 / 假服务器
function makePhoto(rid, sha) {
  return {
    url: '/api/resumes/photo/' + rid,
    mime: 'image/jpeg',
    bytes: 12345,
    sha256: sha,
    filename: 'photo-' + rid + '.jpg',
    updated_at: '2026-12-26T22:30:00+08:00'
  };
}

function makeResume(rid, over) {
  const base = {
    id: rid,
    name: rid === 'r1' ? '运营主管版' : '千川投手版',
    active: false,
    status: 'parsed',
    status_label: '已解析',
    source_filename: rid + '.pdf',
    chars: 1200,
    online_chars: 900,
    snippet: '负责抖音电商运营与千川投放。',
    has_structured: true,
    structured: {
      version: 1,
      basics: { name: '油墩子（虚构）', title: '运营主管（示例）', phone: '000-0000-0000', email: '', city: '上海', years: '8 年', wechat: '', links: '', extra: '' },
      summary: '原摘要 ' + rid,
      skills: '',
      other: '',
      intents: [],
      works: [],
      projects: [],
      educations: [],
      awards: []
    },
    online_md: '# 在线简历 ' + rid,
    source_text: '原始文字 ' + rid,
    updated_at: '2026-12-26T22:00:00+08:00',
    module_count: 1,
    parse_error: '',
    has_photo: false,
    photo: null
  };
  return Object.assign(base, over || {});
}

function baseServer() {
  return {
    activeId: 'r1',
    resumes: [
      makeResume('r1', { photo: makePhoto('r1', 'sha-one'), has_photo: true }),
      makeResume('r2', {})
    ],
    onRequest: null,
    saves: [],
    uploads: [],
    removes: []
  };
}

const NOW = '2026-12-27T01:40:00+08:00';
let srv = null;
let requests = [];
let confirmCalls = [];
let confirmResult = true;
let windowListeners = Object.create(null);
let currentRoot = null;
let currentDoc = null;
let currentBody = null;

function detailOf(r) {
  return Object.assign({}, r, { active: r.id === srv.activeId });
}

function libSnapshot() {
  return {
    resumes: srv.resumes.map(function (r) { return Object.assign({}, r, { active: r.id === srv.activeId }); }),
    active_id: srv.activeId
  };
}

function performUpload(rid, opts) {
  const entry = srv.resumes.filter(function (r) { return r.id === rid; })[0];
  if (!entry) throw new Error('测试服务器找不到简历 ' + rid);
  const mime = (opts.headers && opts.headers['Content-Type']) || 'application/octet-stream';
  const body = opts.body || {};
  entry.photo = {
    url: '/api/resumes/photo/' + rid,
    mime: mime,
    bytes: Number(body.size) || 0,
    sha256: 'sha-new-' + rid,
    filename: body.name || 'upload.jpg',
    updated_at: NOW
  };
  entry.has_photo = true;
  entry.updated_at = NOW;
  srv.uploads.push({ id: rid, opts: opts });
  return { ok: true, resume: detailOf(entry), library: libSnapshot() };
}

function performRemove(id) {
  const entry = srv.resumes.filter(function (r) { return r.id === id; })[0];
  if (!entry) throw new Error('测试服务器找不到简历 ' + id);
  entry.photo = null;
  entry.has_photo = false;
  entry.updated_at = NOW;
  srv.removes.push({ id: id });
  return { ok: true, resume: detailOf(entry), library: libSnapshot() };
}

function jsonRes(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status: status,
    json: function () { return Promise.resolve(body); }
  };
}

function badJsonRes(status) {
  return {
    ok: status >= 200 && status < 300,
    status: status,
    json: function () { return Promise.reject(new SyntaxError('bad json')); }
  };
}

async function defaultRoute(url, opts) {
  const method = (opts.method || 'GET').toUpperCase();
  if (url === '/api/config') return jsonRes(200, { ok: true, capture_token: 'tok abc' });
  if (url === '/api/ai/config') return jsonRes(200, { ok: true, config: { configured: false, model: 'fake-model' } });
  if (url.indexOf('/api/ai') === 0) return jsonRes(500, { ok: false, error: '测试中不应向 AI 发起请求' });
  if (url === '/api/resumes' && method === 'GET') return jsonRes(200, libSnapshot());
  if (url.indexOf('/api/resumes/photo?id=') === 0 && method === 'POST') {
    const rid = decodeURIComponent(url.split('id=')[1].split('&')[0]);
    return jsonRes(200, performUpload(rid, opts));
  }
  if (url === '/api/resumes/photo-remove' && method === 'POST') {
    const payload = JSON.parse(opts.body || '{}');
    return jsonRes(200, performRemove(payload.id));
  }
  if (url.indexOf('/api/resumes/photo/') === 0) {
    return jsonRes(500, { ok: false, error: '照片二进制不应通过 fetch 读取（应由 img src 加载）' });
  }
  if (url === '/api/resumes/save' && method === 'POST') {
    const payload = JSON.parse(opts.body || '{}');
    srv.saves.push(payload);
    const entry = srv.resumes.filter(function (r) { return r.id === payload.id; })[0];
    if (entry) {
      entry.name = payload.name;
      entry.structured = payload.structured;
      entry.snippet = (payload.structured && payload.structured.summary) || entry.snippet;
      entry.online_md = '# ' + payload.name;
      entry.updated_at = NOW;
    }
    return jsonRes(200, { ok: true, resume: detailOf(entry), library: libSnapshot() });
  }
  if (url === '/api/resumes/activate' && method === 'POST') {
    const payload = JSON.parse(opts.body || '{}');
    srv.activeId = payload.id;
    const entry = srv.resumes.filter(function (r) { return r.id === payload.id; })[0];
    return jsonRes(200, { ok: true, resume: detailOf(entry), library: libSnapshot() });
  }
  if (url === '/api/resumes/delete' && method === 'POST') {
    const payload = JSON.parse(opts.body || '{}');
    srv.resumes = srv.resumes.filter(function (r) { return r.id !== payload.id; });
    if (srv.activeId === payload.id) srv.activeId = srv.resumes.length ? srv.resumes[0].id : '';
    return jsonRes(200, { ok: true, library: libSnapshot() });
  }
  const m = url.match(/^\/api\/resumes\/([^\/?]+)$/);
  if (m && method === 'GET') {
    const rid = decodeURIComponent(m[1]);
    const entry = srv.resumes.filter(function (r) { return r.id === rid; })[0];
    if (!entry) return jsonRes(404, { ok: false, error: '找不到这份简历' });
    return jsonRes(200, { ok: true, resume: detailOf(entry) });
  }
  return jsonRes(404, { ok: false, error: '未模拟的请求 ' + method + ' ' + url });
}

async function fakeFetch(url, opts) {
  url = String(url);
  opts = opts || {};
  requests.push({
    url: url,
    method: (opts.method || 'GET').toUpperCase(),
    headers: Object.assign({}, opts.headers || {}),
    body: opts.body,
    cache: opts.cache
  });
  if (srv && typeof srv.onRequest === 'function') {
    const out = srv.onRequest(url, opts);
    if (out !== undefined) return out;
  }
  return defaultRoute(url, opts);
}

async function boot(server) {
  srv = server || baseServer();
  requests = [];
  confirmCalls = [];
  confirmResult = true;
  windowListeners = Object.create(null);
  lastFocused = null;
  const root = parseHTML(htmlText);
  const body = querySelector(root, 'body');
  const doc = makeDocument(root, body);
  const win = {
    setTimeout: function () { return 1; },
    clearTimeout: function () {},
    confirm: function (msg) { confirmCalls.push(String(msg)); return confirmResult; },
    addEventListener: function (type, fn) {
      if (!windowListeners[type]) windowListeners[type] = [];
      windowListeners[type].push(fn);
    }
  };
  const sandbox = { document: doc, window: win, fetch: fakeFetch, console: console };
  vm.createContext(sandbox);
  vm.runInContext(jsCode, sandbox, { filename: 'resume.js' });
  currentRoot = root;
  currentDoc = doc;
  currentBody = body;
  await flush(24);
  return { root: root, doc: doc, body: body, win: win };
}

function $(sel) { return querySelector(currentRoot, sel); }
function $$(sel) { return querySelectorAll(currentRoot, sel); }

function itemFor(rid) {
  const items = $$('#resume-list .resume-item');
  for (let i = 0; i < items.length; i++) {
    if (items[i].getAttribute('data-resume-id') === rid) return items[i];
  }
  return null;
}
function listInputFor(rid) { return querySelector(itemFor(rid), '.rs-photo-input'); }
function listRemoveFor(rid) { return querySelector(itemFor(rid), '.rs-photo-remove'); }
function editorInput() { return $('#editor-photo .rs-photo-input'); }
function editorRemove() { return $('#editor-photo .rs-photo-remove'); }
function listMsg(rid) { return querySelector(itemFor(rid), '[data-photo-msg]'); }
function editorMsg() { return $('#editor-photo [data-photo-msg]'); }
function file(name, type, size) { return { name: name, type: type, size: size }; }

// ------------------------------------------------------------ 场景
const scenarios = {};

scenarios.render_contract = async function () {
  await boot(baseServer());
  const items = $$('#resume-list .resume-item');
  eq(items.length, 2, '两份简历应渲染');
  const r1 = itemFor('r1');
  const r2 = itemFor('r2');
  const c1 = querySelector(r1, '.rs-photo-cell');
  const c2 = querySelector(r2, '.rs-photo-cell');
  assert(c1 && c2, '每份简历应有独立照片区');
  const i1 = querySelector(c1, '.rs-photo-img');
  eq(i1.getAttribute('src'), '/api/resumes/photo/r1?t=tok%20abc&v=sha-one', 'r1 缩略图 URL 应带 token 与 sha');
  includes(i1.getAttribute('alt'), '运营主管版', 'alt 应含简历名');
  includes(i1.getAttribute('alt'), '简历照片', 'alt 应说明是简历照片');
  const inp1 = querySelector(c1, '.rs-photo-input');
  const lab1 = querySelector(c1, '.rs-photo-label');
  eq(inp1.getAttribute('type'), 'file', '列表照片输入 type');
  eq(inp1.getAttribute('accept'), 'image/jpeg,image/png,image/webp', '列表 accept');
  eq(inp1.getAttribute('data-photo-input'), 'r1');
  eq(inp1.hasAttribute('tabindex'), false, '隐藏文件输入应保留键盘可达，不应 tabindex=-1');
  eq(lab1.getAttribute('for'), inp1.getAttribute('id'), 'label 应关联隐藏 input');
  includes(lab1.textContent, '更换照片');
  includes(lab1.textContent, '运营主管版');
  assert(querySelector(c1, '.rs-photo-remove'), '已有照片应有移除按钮');
  includes(querySelector(c1, '.rs-photo-remove').textContent, '移除照片');
  assert(!querySelector(c2, '.rs-photo-img'), '无照片不应渲染 img');
  includes(c2.textContent, '未上传照片');
  const inp2 = querySelector(c2, '.rs-photo-input');
  const lab2 = querySelector(c2, '.rs-photo-label');
  eq(lab2.getAttribute('for'), inp2.getAttribute('id'));
  includes(lab2.textContent, '上传照片');
  assert(!querySelector(c2, '.rs-photo-remove'), '无照片不应有移除按钮');
  eq(querySelector(lab2, '.rs-photo-sr').textContent, ' · 千川投手版', '按钮应带简历名给读屏');
  includes(querySelector(r1, '.resume-item-meta').textContent, '照片 已上传');
  includes(querySelector(r2, '.resume-item-meta').textContent, '照片 未上传');

  const panel = $('#editor-photo');
  eq(panel.hidden, false, '编辑区应显示照片面板');
  const eimg = querySelector(panel, '.rs-photo-img');
  eq(eimg.getAttribute('src'), '/api/resumes/photo/r1?t=tok%20abc&v=sha-one', '编辑区大图 URL');
  const st = querySelector(panel, '.rs-photo-state').textContent;
  includes(st, '已上传');
  includes(st, 'JPEG');
  includes(st, '12 KB');
  includes(querySelector(panel, '.rs-photo-meta').textContent, 'photo-r1.jpg');
  includes(querySelector(panel, '.rs-photo-copy').textContent, '不会发给 AI');
  includes(querySelector(panel, '.rs-photo-copy').textContent, '只保存在这台电脑本机');
  includes(querySelector(panel, '.rs-photo-copy').textContent, '都不会改动简历里的文字');
  eq(querySelector(panel, '.rs-photo-local').textContent, '只存本机');
  const edinp = querySelector(panel, '.rs-photo-input');
  const edlab = querySelector(panel, '.rs-photo-label');
  eq(edinp.getAttribute('accept'), 'image/jpeg,image/png,image/webp');
  eq(edlab.getAttribute('for'), edinp.getAttribute('id'));
  includes(edlab.textContent, '更换照片');
  eq(edinp.hasAttribute('tabindex'), false);
  assert(querySelector(panel, '.rs-photo-remove'), '编辑区移除按钮');
  eq(querySelector(panel, '.rs-photo-dirty-hint').hidden, true, '未 dirty 不显示提示');
  includes($('#resume-photo-note').textContent, '只保存在这台电脑本机');
  includes($('#resume-photo-note').textContent, '不会发给 AI');
  eq(requests.length, 4, '初始化只应发出 4 个只读请求');
  eq(requests.filter(function (r) { return r.method !== 'GET'; }).length, 0, '初始化不应写数据');
};

scenarios.validation = async function () {
  await boot(baseServer());
  const inp = listInputFor('r2');
  const msg = function () { return listMsg('r2'); };
  const before = requests.length;
  chooseFile(inp, file('x.gif', 'image/gif', 1234));
  await flush(4);
  eq(requests.length, before, 'GIF 不应发请求');
  eq(msg().hidden, false);
  assert(msg().classList.contains('bad'));
  eq(msg().getAttribute('role'), 'alert');
  includes(msg().textContent, '只支持 JPEG、PNG 或 WebP');
  includes(msg().textContent, '照片没有变化');
  assert(lastFocused === inp, '校验失败后焦点应回到刚操作的照片输入（清空 value 会丢焦点）');

  chooseFile(inp, file('fake.png', 'image/gif', 99));
  await flush(4);
  eq(requests.length, before, 'type 不是允许图片不应发请求');
  includes(msg().textContent, '只支持 JPEG、PNG 或 WebP');

  chooseFile(inp, file('big.png', 'image/png', 5 * 1024 * 1024 + 1));
  await flush(4);
  eq(requests.length, before, '超过 5MB 不应发请求');
  includes(msg().textContent, '照片太大');
  includes(msg().textContent, '5,242,881 字节');
  includes(msg().textContent, '最大 5MB');

  chooseFile(inp, file('empty.png', 'image/png', 0));
  await flush(4);
  eq(requests.length, before, '空文件不应发请求');
  includes(msg().textContent, '空');
  assert(!querySelector(itemFor('r2'), '.rs-photo-img'), '校验失败后仍无照片');
  eq(inp.disabled, false, '校验失败后输入应可再次选择');
  assert(lastFocused === inp, '连续校验失败后焦点仍应留在照片输入');

  const limitFile = file('limit.png', 'image/png', 5 * 1024 * 1024);
  chooseFile(inp, limitFile);
  await flush(16);
  eq(requests.length, before + 1, '5MB 边界应允许并上传一次');
  const up = requests[before];
  eq(up.url, '/api/resumes/photo?id=r2&filename=limit.png', '应附带原始文件名');
  eq(up.method, 'POST');
  eq(up.headers['Content-Type'], 'image/png');
  eq(up.headers['X-Jobkit-Token'], 'tok abc');
  assert(up.body === limitFile, '应直接发送原始 file 对象（非 FormData / JSON）');
  eq(up.cache, 'no-store');
  includes(msg().textContent, '照片已保存');
  assert(querySelector(itemFor('r2'), '.rs-photo-img'), '上传后应显示缩略图');

  const before2 = requests.length;
  chooseFile(listInputFor('r2'), file('avatar.PNG', '', 2048));
  await flush(16);
  eq(requests.length, before2 + 1, '无 MIME 时按扩展名允许并上传');
  eq(requests[before2].headers['Content-Type'], 'image/png');
  chooseFile(listInputFor('r2'), file('cam.jpg', 'image/jpg', 2048));
  await flush(16);
  eq(requests.length, before2 + 2, 'image/jpg 应归一化为 image/jpeg 并上传');
  eq(requests[before2 + 1].headers['Content-Type'], 'image/jpeg');
};

scenarios.upload_dirty_editor = async function () {
  await boot(baseServer());
  click(querySelector(itemFor('r2'), '[data-resume-action="edit"]'));
  await flush(16);
  includes($('#editor-title').textContent, '千川投手版');
  eq($('#editor-photo .rs-photo-img'), null, 'r2 初始无照片');
  includes($('#editor-photo .rs-photo-state').textContent, '尚未上传照片');

  const nameInput = $('#edit-name');
  nameInput.value = '未保存的千川版';
  dispatch(nameInput, 'input', {});
  const sum = querySelector($('#module-forms'), '[data-path="summary"]');
  sum.value = '未保存的新摘要';
  dispatch(sum, 'input', {});
  includes($('#editor-state').textContent, '有未保存修改');
  eq(querySelector($('#editor-photo'), '.rs-photo-dirty-hint').hidden, false, 'dirty 时显示照片不影响文字提示');

  const edinp = editorInput();
  const avatar = file('avatar.png', 'image/png', 2048);
  const before = requests.length;
  chooseFile(edinp, avatar);
  eq(edinp.disabled, true, '上传中隐藏 input 应禁用');
  eq($('#save-btn').disabled, true, '上传中保存按钮应禁用');
  eq($('#edit-name').disabled, true, '上传中名称输入应禁用，避免响应覆盖输入');
  const labelNow = querySelector($('#editor-photo'), '.rs-photo-label');
  assert(labelNow.classList.contains('is-disabled'), '上传中照片按钮样式应禁用');
  eq(labelNow.getAttribute('aria-disabled'), 'true');
  eq($$('#resume-list .rs-photo-input').every(function (el) { return el.disabled; }), true, '上传中列表照片输入应禁用');
  await flush(16);

  eq(requests.length, before + 1, '上传应只发一个请求');
  const req = requests[before];
  eq(req.url, '/api/resumes/photo?id=r2&filename=avatar.png');
  eq(req.method, 'POST');
  eq(req.headers['Content-Type'], 'image/png');
  eq(req.headers['X-Jobkit-Token'], 'tok abc');
  assert(req.body === avatar, '上传应直接发送原始 file 对象');
  eq(req.cache, 'no-store');

  eq($('#edit-name').value, '未保存的千川版', '照片响应不应覆盖未保存名称');
  eq(querySelector($('#module-forms'), '[data-path="summary"]').value, '未保存的新摘要', '照片响应不应覆盖未保存摘要');
  includes($('#editor-state').textContent, '有未保存修改', '照片响应后仍应 dirty');
  eq(querySelector($('#editor-photo'), '.rs-photo-dirty-hint').hidden, false);
  eq($('#save-btn').disabled, false);
  eq($('#edit-name').disabled, false);

  eq($('#editor-photo .rs-photo-img').getAttribute('src'), '/api/resumes/photo/r2?t=tok%20abc&v=sha-new-r2');
  const s = $('#editor-photo .rs-photo-state').textContent;
  includes(s, '已上传');
  includes(s, 'PNG');
  includes(s, '2 KB');
  includes(querySelector($('#editor-photo'), '.rs-photo-meta').textContent, 'avatar.png');
  includes($('#editor-photo .rs-photo-msg').textContent, '照片已保存');
  includes($('#editor-photo .rs-photo-msg').textContent, '不会发给 AI');
  assert($('#editor-photo .rs-photo-msg').classList.contains('ok'));
  includes($('#toast').textContent, '已保存');
  eq(querySelector(itemFor('r2'), '.rs-photo-img').getAttribute('src'), '/api/resumes/photo/r2?t=tok%20abc&v=sha-new-r2');
  includes(querySelector(itemFor('r2'), '.resume-item-meta').textContent, '照片 已上传');
  assert(lastFocused && lastFocused.getAttribute('data-photo-input') === 'r2', '成功后焦点应回到照片输入');
  assert(lastFocused.closest('#editor-photo'), '从编辑区上传后焦点应回编辑区');

  click($('#save-btn'));
  await flush(16);
  eq(srv.saves.length, 1, '应发出一次保存');
  const saved = srv.saves[0];
  eq(saved.id, 'r2');
  eq(saved.name, '未保存的千川版');
  eq(saved.structured.summary, '未保存的新摘要');
  eq(Object.prototype.hasOwnProperty.call(saved, 'photo'), false, '保存 payload 不应含照片');
  eq(JSON.stringify(saved).indexOf('sha-new-r2'), -1, '保存 payload 不应含照片元数据');
  assert(JSON.stringify(saved).indexOf('data:image') === -1, '保存 payload 不应含图片数据');
  eq($('#editor-state').textContent.indexOf('有未保存修改'), -1, '保存后应清除 dirty');
  eq(querySelector($('#editor-photo'), '.rs-photo-dirty-hint').hidden, true);
  eq($('#editor-photo .rs-photo-img').getAttribute('src'), '/api/resumes/photo/r2?t=tok%20abc&v=sha-new-r2', '保存后照片仍保留');

  const aiReqs = requests.filter(function (r) { return r.url.indexOf('/api/ai') === 0; });
  eq(aiReqs.length, 1, '只有初始化读取 AI 配置，不应向 AI 发送照片');
  eq(aiReqs[0].method, 'GET');
  eq(aiReqs[0].url, '/api/ai/config');
};

scenarios.upload_dirty_other_resume = async function () {
  await boot(baseServer());
  click(querySelector(itemFor('r2'), '[data-resume-action="edit"]'));
  await flush(16);
  const nameInput = $('#edit-name');
  nameInput.value = '别处编辑';
  dispatch(nameInput, 'input', {});
  const sum = querySelector($('#module-forms'), '[data-path="summary"]');
  sum.value = '别处摘要';
  dispatch(sum, 'input', {});
  const before = requests.length;
  chooseFile(listInputFor('r1'), file('new.jpg', 'image/jpeg', 4096));
  await flush(16);
  eq(requests.length, before + 1);
  eq(requests[before].url, '/api/resumes/photo?id=r1&filename=new.jpg');
  eq(requests[before].headers['Content-Type'], 'image/jpeg');

  eq($('#edit-name').value, '别处编辑');
  eq(querySelector($('#module-forms'), '[data-path="summary"]').value, '别处摘要');
  includes($('#editor-state').textContent, '有未保存修改');
  eq(querySelector($('#editor-photo'), '.rs-photo-dirty-hint').hidden, false);
  eq($('#editor-photo .rs-photo-img'), null, '给别的简历换照片不应改动当前 r2 的空照片面板');
  includes($('#editor-photo .rs-photo-state').textContent, '尚未上传照片');
  includes($('#editor-title').textContent, '千川投手版');
  eq(querySelector(itemFor('r1'), '.rs-photo-img').getAttribute('src'), '/api/resumes/photo/r1?t=tok%20abc&v=sha-new-r1');
  eq(querySelector(itemFor('r1'), '.rs-photo-msg').hidden, false);
  includes(querySelector(itemFor('r1'), '.rs-photo-msg').textContent, '照片已保存');
  eq(querySelector($('#editor-photo'), '.rs-photo-msg').hidden, true, 'r2 编辑区不应出现 r1 的照片消息');
  eq($('#save-btn').disabled, false);
  eq(srv.activeId, 'r1');

  click($('#save-btn'));
  await flush(16);
  eq(srv.saves.length, 1);
  eq(srv.saves[0].id, 'r2');
  eq(srv.saves[0].name, '别处编辑');
  eq(srv.saves[0].structured.summary, '别处摘要');
};

scenarios.upload_errors = async function () {
  await boot(baseServer());
  const oldSrc = $('#editor-photo .rs-photo-img').getAttribute('src');
  const before = requests.length;
  srv.onRequest = function (url) {
    if (url.indexOf('/api/resumes/photo?') === 0) return jsonRes(413, { ok: false, error: '照片不能超过 5MB' });
  };
  chooseFile(editorInput(), file('too-big-after-check.png', 'image/png', 1000));
  await flush(16);
  eq(requests.length, before + 1);
  let m = $('#editor-photo .rs-photo-msg');
  eq(m.hidden, false);
  assert(m.classList.contains('bad'));
  eq(m.getAttribute('role'), 'alert');
  eq(m.getAttribute('aria-live'), 'assertive');
  includes(m.textContent, '照片上传失败');
  includes(m.textContent, '照片不能超过 5MB');
  includes(m.textContent, '原照片没有被覆盖');
  eq($('#editor-photo .rs-photo-img').getAttribute('src'), oldSrc, 'HTTP 失败后旧照片应保留');
  eq(querySelector(itemFor('r1'), '.rs-photo-img').getAttribute('src'), oldSrc, '列表旧照片应保留');
  assert($('#editor-photo .rs-photo-remove'), '失败后仍可移除旧照片');
  eq(editorInput().disabled, false, '失败后输入应恢复可用');
  includes($('#toast').textContent, '上传失败');

  srv.onRequest = function (url) {
    if (url.indexOf('/api/resumes/photo?') === 0) return Promise.reject(new TypeError('Failed to fetch'));
  };
  chooseFile(editorInput(), file('net.png', 'image/png', 1000));
  await flush(16);
  m = $('#editor-photo .rs-photo-msg');
  includes(m.textContent, '网络连接异常');
  includes(m.textContent, '无法确认照片是否已保存');
  includes(m.textContent, '刷新页面核对');
  eq(m.textContent.indexOf('已保存（'), -1, '网络错误不能显示成功文案');
  assert(m.classList.contains('bad'));
  eq($('#editor-photo .rs-photo-img').getAttribute('src'), oldSrc);
  eq(editorInput().disabled, false);

  srv.onRequest = function (url) {
    if (url.indexOf('/api/resumes/photo?') === 0) return jsonRes(200, { ok: true, resume: { id: 'r1' }, library: libSnapshot() });
  };
  chooseFile(editorInput(), file('weird.png', 'image/png', 1000));
  await flush(16);
  m = $('#editor-photo .rs-photo-msg');
  includes(m.textContent, '没有返回照片信息');
  includes(m.textContent, '无法确认');
  includes(m.textContent, '刷新页面');
  eq($('#editor-photo .rs-photo-img').getAttribute('src'), oldSrc);

  srv.onRequest = function (url) {
    if (url.indexOf('/api/resumes/photo?') === 0) return badJsonRes(200);
  };
  chooseFile(editorInput(), file('broken.png', 'image/png', 1000));
  await flush(16);
  m = $('#editor-photo .rs-photo-msg');
  includes(m.textContent, '服务器返回格式不对');
  includes(m.textContent, '无法确认');
  eq($('#editor-photo .rs-photo-img').getAttribute('src'), oldSrc);
};

scenarios.remove_confirm_and_success = async function () {
  await boot(baseServer());
  const oldSrc = $('#editor-photo .rs-photo-img').getAttribute('src');
  const before = requests.length;
  const nameInput = $('#edit-name');
  nameInput.value = '未保存A';
  dispatch(nameInput, 'input', {});
  const sum = querySelector($('#module-forms'), '[data-path="summary"]');
  sum.value = '未保存摘要A';
  dispatch(sum, 'input', {});

  confirmResult = false;
  click(editorRemove());
  await flush(6);
  eq(confirmCalls.length, 1, '移除前必须确认');
  includes(confirmCalls[0], '移除「未保存A」的简历照片');
  includes(confirmCalls[0], '不会改动在线简历的文字');
  eq(requests.length, before, '取消确认不应发请求');
  eq($('#editor-photo .rs-photo-img').getAttribute('src'), oldSrc, '取消后照片仍在');
  assert(editorRemove(), '取消后移除按钮仍在');
  eq($('#editor-photo .rs-photo-msg').hidden, true, '取消确认不显示消息');

  confirmResult = true;
  click(editorRemove());
  eq(editorInput().disabled, true, '移除请求中 input 应禁用');
  eq($('#save-btn').disabled, true, '移除请求中保存按钮应禁用');
  eq(querySelector(itemFor('r1'), '.rs-photo-remove').disabled, true, '列表移除按钮在请求中禁用');
  eq(querySelector(itemFor('r1'), '.rs-photo-input').disabled, true);
  const label = querySelector($('#editor-photo'), '.rs-photo-label');
  assert(label.classList.contains('is-disabled'));
  eq(label.getAttribute('aria-disabled'), 'true');
  await flush(16);

  eq(confirmCalls.length, 2);
  const removes = requests.filter(function (r) { return r.url === '/api/resumes/photo-remove'; });
  eq(removes.length, 1, '确认后只发一次移除请求');
  eq(removes[0].method, 'POST');
  eq(removes[0].headers['Content-Type'], 'application/json');
  eq(removes[0].headers['X-Jobkit-Token'], 'tok abc');
  eq(JSON.parse(removes[0].body).id, 'r1');
  eq(srv.removes.length, 1);

  eq($('#editor-photo .rs-photo-img'), null, '移除后编辑区无图');
  assert(querySelector($('#editor-photo'), '.rs-photo-frame-empty'));
  includes($('#editor-photo .rs-photo-frame-empty').textContent, '未上传照片');
  includes($('#editor-photo .rs-photo-state').textContent, '尚未上传照片');
  eq(editorRemove(), null, '无照片后不再显示移除按钮');
  includes(querySelector($('#editor-photo'), '.rs-photo-label').textContent, '上传照片');
  eq(querySelector(itemFor('r1'), '.rs-photo-img'), null, '列表缩略图应清空');
  includes(querySelector(itemFor('r1'), '.rs-photo-frame-empty').textContent, '未上传照片');
  includes(querySelector(itemFor('r1'), '.resume-item-meta').textContent, '照片 未上传');
  const m = $('#editor-photo .rs-photo-msg');
  eq(m.hidden, false);
  assert(m.classList.contains('ok'));
  includes(m.textContent, '照片已移除');
  includes(m.textContent, '在线简历的文字没有改动');

  eq($('#edit-name').value, '未保存A');
  eq(querySelector($('#module-forms'), '[data-path="summary"]').value, '未保存摘要A');
  includes($('#editor-state').textContent, '有未保存修改');
  eq(querySelector($('#editor-photo'), '.rs-photo-dirty-hint').hidden, false);
  eq($('#save-btn').disabled, false);
  assert(lastFocused && lastFocused.getAttribute('data-photo-input') === 'r1', '移除后焦点回到照片输入');
  includes($('#toast').textContent, '已移除简历照片');
};

scenarios.remove_failure = async function () {
  await boot(baseServer());
  const oldSrc = $('#editor-photo .rs-photo-img').getAttribute('src');
  confirmResult = true;
  srv.onRequest = function (url) {
    if (url === '/api/resumes/photo-remove') return Promise.reject(new TypeError('Failed to fetch'));
  };
  click(editorRemove());
  await flush(16);
  let m = $('#editor-photo .rs-photo-msg');
  assert(m.classList.contains('bad'));
  includes(m.textContent, '移除照片失败');
  includes(m.textContent, '网络连接异常');
  includes(m.textContent, '无法确认照片是否已移除');
  includes(m.textContent, '刷新页面核对');
  eq($('#editor-photo .rs-photo-img').getAttribute('src'), oldSrc, '网络异常后旧照片仍在');
  assert(editorRemove(), '网络异常后仍可重试移除');
  eq(editorInput().disabled, false);
  eq(querySelector(itemFor('r1'), '.rs-photo-img').getAttribute('src'), oldSrc);

  srv.onRequest = function (url) {
    if (url === '/api/resumes/photo-remove') return jsonRes(500, { ok: false, error: '照片文件删除失败' });
  };
  click(editorRemove());
  await flush(16);
  m = $('#editor-photo .rs-photo-msg');
  assert(m.classList.contains('bad'));
  includes(m.textContent, '照片文件删除失败');
  includes(m.textContent, '照片没有被移除');
  eq($('#editor-photo .rs-photo-img').getAttribute('src'), oldSrc);
  assert(editorRemove());

  srv.onRequest = function (url) {
    if (url === '/api/resumes/photo-remove') return jsonRes(200, { ok: true, resume: detailOf(srv.resumes[0]), library: libSnapshot() });
  };
  click(editorRemove());
  await flush(16);
  m = $('#editor-photo .rs-photo-msg');
  includes(m.textContent, '不一致');
  includes(m.textContent, '无法确认');
  includes(m.textContent, '刷新页面');
  eq($('#editor-photo .rs-photo-img').getAttribute('src'), oldSrc, '不确定时不应把旧照片抹掉');
};

scenarios.xss_escaping = async function () {
  const s = baseServer();
  s.resumes[0].name = '运营<img src=x onerror="window.__x=1">版';
  s.resumes[0].photo.filename = '<script>alert(2)</script>.jpg';
  s.resumes[0].photo.sha256 = 'sha" onerror="x';
  s.resumes[1].name = '千川"><svg onload=alert(3)>版';
  await boot(s);
  eq($$('#resume-list [onerror]').length, 0, '列表不应出现 onerror 属性');
  eq($$('#resume-list script').length, 0, '列表不应注入 script');
  eq($$('#editor-photo [onerror]').length, 0, '编辑区不应出现 onerror');
  eq($$('#editor-photo script').length, 0, '编辑区不应注入 script');
  const r1img = querySelector(itemFor('r1'), '.rs-photo-img');
  includes(r1img.getAttribute('alt'), '运营<img src=x onerror="window.__x=1">版', 'alt 应保留文本而不是成为标签');
  includes(r1img.getAttribute('src'), 'v=sha%22%20onerror%3D%22x', 'sha 应被 URL 编码');
  const meta = querySelector($('#editor-photo'), '.rs-photo-meta').textContent;
  includes(meta, '<script>alert(2)</script>.jpg', '文件名应作为纯文本显示');
  includes(querySelector(itemFor('r2'), '.resume-item-title').textContent, '千川"><svg onload=alert(3)>版', '简历名应作为纯文本显示');

  srv.onRequest = function (url) {
    if (url.indexOf('/api/resumes/photo?') === 0) return jsonRes(500, { ok: false, error: '<img src=x onerror=alert(4)> 写入失败' });
  };
  chooseFile(editorInput(), file('bad.png', 'image/png', 100));
  await flush(16);
  const m = $('#editor-photo .rs-photo-msg');
  includes(m.textContent, '<img src=x onerror=alert(4)> 写入失败');
  eq($$('#editor-photo [onerror]').length, 0, '错误文案不应被解析成 HTML');
  eq($$('#resume-list [onerror]').length, 0);
  let badAttrs = [];
  (function visit(n) {
    for (let i = 0; i < n.childNodes.length; i++) {
      const c = n.childNodes[i];
      if (c.nodeType === 1) {
        if (c.hasAttribute('onerror') || c.hasAttribute('onload')) badAttrs.push(c.tagName);
        visit(c);
      }
    }
  })(currentRoot);
  eq(badAttrs.length, 0, '全页不应出现内联事件属性: ' + badAttrs.join(','));
};

scenarios.image_fallback = async function () {
  await boot(baseServer());
  const eimg = $('#editor-photo .rs-photo-img');
  const eframe = eimg.closest('.rs-photo-frame');
  dispatch(eimg, 'error', {});
  eq(eimg.hidden, true, '加载失败的大图应隐藏');
  assert(eframe.classList.contains('is-broken'), '失败 frame 应标记 is-broken');
  const efb = querySelector(eframe, '.rs-photo-fallback');
  eq(efb.hidden, false, '应显示加载失败替代文案');
  includes(efb.textContent, '照片加载失败');
  includes(efb.textContent, '更换照片');
  const limg = querySelector(itemFor('r1'), '.rs-photo-img');
  eq(limg.hidden, false, '列表缩略图独立，不受编辑区大图失败影响');
  dispatch(limg, 'error', {});
  eq(limg.hidden, true);
  const lframe = limg.closest('.rs-photo-frame');
  assert(lframe.classList.contains('is-broken'));
  eq(querySelector(lframe, '.rs-photo-fallback').hidden, false);

  chooseFile(editorInput(), file('new.png', 'image/png', 2048));
  await flush(16);
  const eimg2 = $('#editor-photo .rs-photo-img');
  assert(eimg2, '重新上传后应新渲染图片');
  eq(eimg2.hidden, false, '新图片不应处于失败隐藏状态');
  assert(!eimg2.closest('.rs-photo-frame').classList.contains('is-broken'), '新 frame 不应继承失败状态');
  includes($('#editor-photo .rs-photo-msg').textContent, '照片已保存');
};

scenarios.busy_singleflight = async function () {
  await boot(baseServer());
  let release = null;
  let pendingOpts = null;
  srv.onRequest = function (url, opts) {
    if (url.indexOf('/api/resumes/photo?') === 0) {
      pendingOpts = opts;
      return new Promise(function (resolve) { release = resolve; });
    }
  };
  const before = requests.length;
  chooseFile(editorInput(), file('slow.png', 'image/png', 1024));
  await flush(6);
  eq(requests.length, before + 1, '应发出上传请求');
  assert(release !== null, '请求应挂起');
  eq(editorInput().disabled, true);
  eq(editorRemove().disabled, true);
  $$('#resume-list .rs-photo-input').forEach(function (el) { eq(el.disabled, true, '列表照片输入应禁用'); });
  $$('#resume-list [data-photo-action]').forEach(function (el) { eq(el.disabled, true, '列表移除按钮应禁用'); });
  eq($('#edit-name').disabled, true);
  eq($('#save-btn').disabled, true);
  $$('.rs-photo-label').forEach(function (el) {
    assert(el.classList.contains('is-disabled'));
    eq(el.getAttribute('aria-disabled'), 'true');
  });

  chooseFile(listInputFor('r2'), file('second.png', 'image/png', 2048));
  await flush(4);
  eq(requests.length, before + 1, '请求进行中不应并发第二个上传');
  eq(confirmCalls.length, 0);

  release(jsonRes(200, performUpload('r1', pendingOpts)));
  await flush(20);
  eq(requests.length, before + 1, '总共只应有一个上传请求');
  eq(editorInput().disabled, false, '完成后输入恢复');
  eq(editorRemove().disabled, false);
  eq($('#save-btn').disabled, false);
  eq($('#edit-name').disabled, false);
  $$('.rs-photo-label').forEach(function (el) {
    assert(!el.classList.contains('is-disabled'));
    eq(el.hasAttribute('aria-disabled'), false);
  });
  includes($('#editor-photo .rs-photo-msg').textContent, '照片已保存');
  eq(querySelector(itemFor('r2'), '.rs-photo-img'), null, '忙碌期间的伪造选择不应上传 r2');
};

(async function main() {
  const results = {};
  const names = Object.keys(scenarios);
  for (let i = 0; i < names.length; i++) {
    const name = names[i];
    try {
      await scenarios[name]();
      results[name] = { ok: true };
    } catch (err) {
      results[name] = { ok: false, failures: [String((err && err.stack) || err)] };
    }
  }
  process.stdout.write(JSON.stringify(results));
})();
'''


SCENARIO_NAMES = (
    "render_contract",
    "validation",
    "upload_dirty_editor",
    "upload_dirty_other_resume",
    "upload_errors",
    "remove_confirm_and_success",
    "remove_failure",
    "xss_escaping",
    "image_fallback",
    "busy_singleflight",
)


@unittest.skipUnless(NODE, "需要 Node.js 才能运行底稿库照片 UI 行为测试")
class ResumePhotoBehaviorTests(unittest.TestCase):
    """用隔离的临时 Node 脚本 + 假 fetch 跑真实 resume.js 的交互行为。

    不启动服务器、不写真实 data/、不发任何真实网络请求。
    """

    proc = None
    results = None

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        harness = Path(cls._tmp.name) / "resume_photo_harness.js"
        harness.write_text(HARNESS, encoding="utf-8")
        cls.proc = subprocess.run(
            [NODE, str(harness), str(JS_PATH), str(HTML_PATH)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if cls.proc.returncode == 0:
            try:
                cls.results = json.loads(cls.proc.stdout)
            except ValueError:
                cls.results = None

    def _results(self):
        self.assertEqual(
            self.proc.returncode,
            0,
            "Node harness 异常退出:\nSTDOUT:\n%s\nSTDERR:\n%s"
            % (self.proc.stdout[-2000:], self.proc.stderr[-3000:]),
        )
        self.assertIsInstance(
            self.results,
            dict,
            "harness 没有输出 JSON 结果:\nSTDOUT:\n%s\nSTDERR:\n%s"
            % (self.proc.stdout[-2000:], self.proc.stderr[-3000:]),
        )
        return self.results

    def test_harness_ran_all_scenarios(self):
        results = self._results()
        self.assertEqual(set(results), set(SCENARIO_NAMES), "场景清单与预期不一致")

    def test_harness_uses_only_local_fake_endpoints(self):
        # 行为场景只允许本机相对路径的假接口；没有外网地址，也没有 AI 生成接口。
        self.assertNotIn("http://", HARNESS)
        self.assertNotIn("https://", HARNESS)
        used = set(re.findall(r"['\"](/api/[a-z0-9/_-]+)", HARNESS))
        allowed_prefixes = ("/api/config", "/api/ai/config", "/api/resumes", "/api/ai")
        self.assertTrue(used, "harness 应出现假接口路径")
        for url in sorted(used):
            self.assertTrue(url.startswith(allowed_prefixes), "harness 不应调用未知接口 %s" % url)


def _make_scenario_test(name):
    def test(self):
        results = self._results()
        info = results.get(name)
        self.assertIsNotNone(info, "缺少场景结果 %s" % name)
        if not info.get("ok"):
            failures = info.get("failures") or ["（没有失败详情）"]
            self.fail("场景 %s 失败：\n%s" % (name, "\n".join(failures)))
    test.__name__ = "test_" + name
    test.__doc__ = "行为场景：" + name
    return test


for _name in SCENARIO_NAMES:
    setattr(ResumePhotoBehaviorTests, "test_" + _name, _make_scenario_test(_name))


if __name__ == "__main__":
    unittest.main()
