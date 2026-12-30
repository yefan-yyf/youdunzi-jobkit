# -*- coding: utf-8 -*-
"""审阅台防丢失 / 版本备注语义的隔离测试（不碰真实 data/，不联网）。

运行：cd 求职工作台 && python3 -m unittest tests.test_review_safety -v

覆盖三层：
1. 服务端语义：label（版本备注）/ note（编辑说明）是“版本记录”的元数据，只有新建版本时才会写入；
   正文与旧版本同文（含仅末尾换行或换行符格式差异）时 save_version 复用旧版本，并忽略新的 label/note。
2. 真实 ui/review.js 的行为：用 macOS 自带的 JavaScriptCore（jsc）+ 极简 DOM 桩加载真实脚本，
   模拟“只填备注 / 改正文 / 放弃 / 保存 / 同文复用 / 离页”。没有 jsc 的机器跳过这一组，其余照常运行。
3. 静态源码护栏：确保 beforeunload、confirm、备注独立 pending 状态等关键接线没有被删掉。
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import jobkit_resume_review as jrv

JID = "job-safety1"
ROOT = Path(__file__).resolve().parents[1]
REVIEW_JS = ROOT / "ui" / "review.js"
JSC = next(
    (p for p in (
        shutil.which("jsc") or "",
        "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc",
    ) if p and os.path.isfile(p)),
    "",
)


def _function_body(source, name):
    """取出顶层 function name(...) { ... } 的函数体（花括号配对；仅用于本文件的静态护栏）。"""
    m = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", source)
    if not m:
        raise AssertionError("在 ui/review.js 里找不到函数 %s" % name)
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


class _ReviewSafetyBase(unittest.TestCase):
    """临时目录里造岗位 + 在线简历，只改 jrv.BASE_DIR，不碰真实 profile/ 与 data/。"""

    def setUp(self):
        self._old_base = jrv.BASE_DIR
        self.tmp = Path(tempfile.mkdtemp(prefix="jr-safety-"))
        (self.tmp / "data" / "jobs").mkdir(parents=True)
        (self.tmp / "profile" / "resume_library").mkdir(parents=True)
        jrv.set_base_dir(self.tmp)
        job = {
            "id": JID,
            "title": "抖音运营主管",
            "company": "测试公司",
            "location": "上海",
            "status": "new",
            "score": 81,
            "tags": ["内容运营"],
            "search_keywords": "抖音,千川",
        }
        (self.tmp / "data" / "jobs" / (JID + ".json")).write_text(
            json.dumps(job, ensure_ascii=False), encoding="utf-8")
        self.md = (
            "# 张三\n\n"
            "## 核心优势\n\n"
            "- 抖音运营与千川投放，ROI 提升 20%\n\n"
            "## 工作经历\n\n"
            "- 负责 A/B 测试\n"
        )
        (self.tmp / "profile" / "resume_library" / "index.json").write_text(
            json.dumps({"active_id": "res-safety"}, ensure_ascii=False), encoding="utf-8")
        (self.tmp / "profile" / "resume_library" / "res-safety.json").write_text(
            json.dumps({"id": "res-safety", "name": "测试", "online_md": self.md}, ensure_ascii=False),
            encoding="utf-8")

    def tearDown(self):
        jrv.set_base_dir(self._old_base)
        shutil.rmtree(str(self.tmp), ignore_errors=True)


class ServerMetadataSemanticsCase(_ReviewSafetyBase):
    """先锁住服务端语义：备注/说明不是独立可保存字段。"""

    def test_label_and_note_only_attach_to_a_new_version(self):
        custom = self.md + "\n- 负责直播复盘与投放优化\n"
        first = jrv.api_dispatch("save", body={
            "job": JID, "text": custom, "label": "二面版", "note": "补了投放数据"})
        self.assertFalse(first["result"]["reused"])
        self.assertEqual(first["result"]["label"], "二面版")
        self.assertEqual(first["result"]["note"], "补了投放数据")
        before = first["state"]
        count = len(before["versions"])

        # 正文完全相同：复用旧版本；新的 label/note 不会覆盖旧版本，也不会新建版本。
        second = jrv.api_dispatch("save", body={
            "job": JID, "text": custom, "label": "改个名字", "note": "改条说明"})
        self.assertTrue(second["result"]["reused"])
        after = second["state"]
        self.assertEqual(len(after["versions"]), count)
        self.assertEqual(after["current_version"]["id"], before["current_version"]["id"])
        self.assertEqual(after["current_version"]["label"], "二面版")
        self.assertEqual(after["current_version"]["note"], "补了投放数据")

    def test_trailing_newline_only_save_reuses_old_version_and_ignores_metadata(self):
        custom = self.md + "\n- 负责直播复盘与投放优化\n"
        first = jrv.api_dispatch("save", body={
            "job": JID, "text": custom, "label": "第一版", "note": "原说明"})
        count = len(first["state"]["versions"])
        # 仅多出结尾空行：服务端 _normalize 后同文，会复用旧版本并忽略新备注。
        second = jrv.api_dispatch("save", body={
            "job": JID, "text": custom + "\n\n", "label": "第二版", "note": "新说明"})
        self.assertTrue(second["result"]["reused"])
        st = second["state"]
        self.assertEqual(len(st["versions"]), count)
        self.assertEqual(st["current_version"]["label"], "第一版")
        self.assertEqual(st["current_version"]["note"], "原说明")


class SourceContractCase(unittest.TestCase):
    """没有 jsc 的机器也能跑的静态护栏。"""

    @classmethod
    def setUpClass(cls):
        cls.js = REVIEW_JS.read_text(encoding="utf-8")

    def test_beforeunload_wired_to_unsaved_state(self):
        body = _function_body(self.js, "onBeforeUnload")
        self.assertIn("if (!hasUnsaved()) return", body)
        self.assertIn("event.preventDefault()", body)
        self.assertIn("event.returnValue", body)
        self.assertIn("window.addEventListener('beforeunload', onBeforeUnload)", self.js)

    def test_meta_dirty_is_separate_from_body_dirty(self):
        self.assertIn("return !!(session.dirty || session.metaDirty)", _function_body(self.js, "hasUnsaved"))
        body = _function_body(self.js, "updateDirty")
        self.assertIn("session.dirty = els.markdown.value !== session.savedText", body)
        self.assertIn("session.metaDirty = metaDirtyFrom(els.label.value, els.note.value)", body)

    def test_meta_inputs_are_wired_and_discard_confirms(self):
        body = _function_body(self.js, "discardChanges")
        self.assertIn("hasUnsaved()", body)
        self.assertIn("window.confirm(", body)
        self.assertLess(body.index("window.confirm("), body.index("els.markdown.value = session.savedText"))
        bind = _function_body(self.js, "bindEvents")
        self.assertIn("els.label.addEventListener('input', onMetaInput)", bind)
        self.assertIn("els.note.addEventListener('input', onMetaInput)", bind)

    def test_controls_and_reuse_path_guard_metadata(self):
        sync = _function_body(self.js, "syncControls")
        self.assertIn("els.save.disabled = busy || !session.dirty", sync)
        self.assertIn("els.discard.disabled = busy || !unsaved", sync)
        self.assertIn("button.disabled = busy || unsaved", sync)
        self.assertIn("button.disabled = busy || unsaved || button.dataset.current === '1'", sync)
        self.assertIn("els.editorStatus.textContent = '备注尚未保存'", sync)
        save = _function_body(self.js, "saveNewVersion")
        self.assertIn("comparableText(text) === comparableText(session.savedText)", save)
        self.assertIn("els.label.value = label", save)
        self.assertIn("els.note.value = note", save)


class ReviewJsBehaviorCase(_ReviewSafetyBase):
    """真正加载 ui/review.js（jsc + 极简 DOM 桩），走完 52 条行为断言。"""

    @unittest.skipUnless(JSC and REVIEW_JS.is_file(), "需要 macOS 自带 JavaScriptCore (jsc)")
    def test_review_js_preserves_notes_and_guards_unsaved_edits(self):
        custom = self.md + "\n- 负责直播复盘与投放优化\n"
        saved = jrv.save_version(JID, custom, label="初版", note="首版定制")
        self.assertFalse(saved.get("reused"))
        state = jrv.api_payload(JID)["state"]
        listing = jrv.api_payload(None)
        fixture = self.tmp / "fixture.json"
        fixture.write_text(json.dumps(
            {"list": listing, "state": state, "job_id": JID}, ensure_ascii=False), encoding="utf-8")
        harness = self.tmp / "harness.js"
        harness.write_text(JS_HARNESS, encoding="utf-8")
        proc = subprocess.run(
            [JSC, str(harness), "--", str(fixture), str(REVIEW_JS)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60)
        output = "STDOUT:\n%s\nSTDERR:\n%s" % (proc.stdout, proc.stderr)
        self.assertNotIn("HARNESS_FAIL", proc.stdout, output)
        self.assertEqual(proc.returncode, 0, output)
        self.assertIn("ALL_PASS", proc.stdout, output)
        count = int(re.search(r"ALL_PASS (\d+)", proc.stdout).group(1))
        self.assertGreaterEqual(count, 40, output)


JS_HARNESS = r'''// Minimal DOM harness for ui/review.js — runs under JavaScriptCore (jsc).
var FIX = JSON.parse(readFile(arguments[0]));
var REVIEW_PATH = arguments[1];
var state0 = FIX.state;
var JID = FIX.job_id;

function clone(o) { return JSON.parse(JSON.stringify(o)); }

function El(tag, id) {
  this.tagName = tag || 'div';
  this.id = id || '';
  this.children = [];
  this._listeners = {};
  this.dataset = {};
  this.attrs = {};
  this.className = '';
  this.value = '';
  this.textContent = '';
  this.hidden = false;
  this.disabled = false;
  this.readOnly = false;
  var self = this;
  this.classList = {
    add: function (c) { var parts = self.className ? self.className.split(/\s+/) : []; if (parts.indexOf(c) < 0) parts.push(c); self.className = parts.join(' '); },
    remove: function (c) { self.className = (self.className || '').split(/\s+/).filter(function (x) { return x && x !== c; }).join(' '); }
  };
}
El.prototype.addEventListener = function (type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); };
El.prototype.appendChild = function (child) { this.children.push(child); return child; };
El.prototype.replaceChildren = function () { this.children = []; };
El.prototype.querySelectorAll = function (sel) {
  var cls = String(sel || '').replace(/^\./, '');
  var out = [];
  (function walk(node) {
    (node.children || []).forEach(function (child) {
      if (child && typeof child.className === 'string' && child.className.split(/\s+/).indexOf(cls) >= 0) out.push(child);
      walk(child);
    });
  })(this);
  return out;
};
El.prototype.setAttribute = function (name, value) {
  this.attrs[name] = String(value);
  if (name.indexOf('data-') === 0) this.dataset[name.slice(5)] = String(value);
  else this[name] = String(value);
};
El.prototype.removeAttribute = function (name) {
  delete this.attrs[name];
  if (name.indexOf('data-') === 0) delete this.dataset[name.slice(5)];
  else delete this[name];
};
El.prototype.focus = function () {};
El.prototype.closest = function () { return null; };

var elMap = {};
var document = {
  readyState: 'loading',
  _handlers: {},
  getElementById: function (id) {
    if (!elMap[id]) elMap[id] = new El('div', id);
    return elMap[id];
  },
  createElement: function (tag) { return new El(tag); },
  createDocumentFragment: function () { return new El('#fragment'); },
  addEventListener: function (type, fn) { (this._handlers[type] = this._handlers[type] || []).push(fn); }
};
document.getElementById('rv-dirty-hint').textContent = '编辑区有未保存的修改：先保存或放弃这些修改，才能撤回改动或导出 PDF。左边的预览和预检已按草稿更新。';

var timers = [];
var unloadHandlers = [];
var confirmCalls = [];
var confirmAnswer = true;
var apiLog = [];
var saveReqs = [];
var saveMode = 'new';

var window = globalThis;
window.document = document;
window.location = { search: '?job=' + encodeURIComponent(JID), href: 'http://127.0.0.1:8765/review?job=' + encodeURIComponent(JID) };
window.history = { replaceState: function () {} };
window.addEventListener = function (type, fn) { if (type === 'beforeunload') unloadHandlers.push(fn); };
window.setTimeout = function (fn, ms) { timers.push(fn); return timers.length; };
window.clearTimeout = function () {};
window.confirm = function (message) { confirmCalls.push(String(message)); return confirmAnswer; };
window.URLSearchParams = function FakeURLSearchParams(search) {
  this.search = String(search || '');
};
window.URLSearchParams.prototype.get = function (key) {
  var parts = this.search.replace(/^\?/, '').split('&');
  for (var i = 0; i < parts.length; i++) {
    var kv = parts[i].split('=');
    try {
      if (decodeURIComponent(kv[0]) === key) return decodeURIComponent(kv.slice(1).join('='));
    } catch (err) {}
  }
  return null;
};
var URLSearchParams = window.URLSearchParams;

function okRes(data) {
  return Promise.resolve({ ok: true, status: 200, json: function () { return Promise.resolve(clone(data)); } });
}
function newStateFrom(req) {
  var st = clone(state0);
  var text = String(req.text || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n').replace(/\n+$/, '') + '\n';
  st.text = text;
  st.current_version = { id: 'v0003', label: req.label || '手动保存', note: req.note || '', source: 'manual', source_label: '手动编辑', is_current: true, is_base: false, created_at: '2026-12-26 18:00', chars: text.length };
  st.current_vid = 'v0003';
  st.has_custom_resume = true;
  st.versions = [st.current_version, { id: 'v0002', label: '初版', note: '首版定制', source: 'manual', source_label: '手动编辑', is_current: false, is_base: false, created_at: '2026-12-26 17:00', chars: state0.text.length, preview: '旧版' }];
  return st;
}
window.fetch = function (url, options) {
  var opts = options || {};
  var method = opts.method || 'GET';
  apiLog.push(method + ' ' + url);
  if (url === '/api/config') return okRes({ ok: true, capture_token: '' });
  if (url === '/api/review' && method === 'GET') return okRes(FIX.list);
  if (url.indexOf('/api/review?job=') === 0) return okRes({ ok: true, jobs: FIX.list.jobs, state: state0 });
  if (url === '/api/review/save') {
    var req = JSON.parse(opts.body || '{}');
    saveReqs.push(req);
    if (saveMode === 'reuse') {
      return okRes({ ok: true, result: { reused: true, id: state0.current_version.id }, state: state0 });
    }
    return okRes({ ok: true, result: { reused: false, id: 'v0003' }, state: newStateFrom(req) });
  }
  if (url === '/api/review/preview') return okRes({ ok: true, html: state0.preview_html || '' });
  if (url === '/api/review/check') return okRes({ ok: true, check: state0.check });
  if (url === '/api/review/settings') return okRes({ ok: true, settings: state0.settings });
  return okRes({ ok: true });
};
var fetch = window.fetch;

function E(id) { return document.getElementById(id); }
function fire(id, type, ev) {
  var el = E(id);
  var list = el._listeners[type] || [];
  list.forEach(function (fn) { fn.call(el, ev || {}); });
}
function settle(n) {
  var p = Promise.resolve();
  for (var i = 0; i < (n || 60); i++) p = p.then(function () {});
  return p;
}
function beforeUnloadBlocked() {
  if (!unloadHandlers.length) throw new Error('No beforeunload handler registered');
  var ev = { defaultPrevented: false, returnValue: undefined, preventDefault: function () { this.defaultPrevented = true; } };
  unloadHandlers[0](ev);
  return ev.defaultPrevented;
}
var passed = 0;
function assert(cond, msg) {
  if (!cond) throw new Error('ASSERT FAILED: ' + msg);
  passed += 1;
  print('ok ' + passed + ' - ' + msg);
}

var src = readFile(REVIEW_PATH);

(async function main() {
  new Function(src)();
  var ready = (document._handlers['DOMContentLoaded'] || [])[0];
  if (!ready) throw new Error('review.js did not register DOMContentLoaded');
  ready();
  await settle(120);

  var saved = E('rv-markdown').value;
  assert(saved === state0.text, 'initial markdown equals server state text');
  assert(E('rv-save').disabled === true, 'save disabled on clean state');
  assert(E('rv-discard').disabled === true, 'discard disabled on clean state');
  assert(E('rv-editor-status').textContent === '与当前版本一致', 'clean status text');
  assert(beforeUnloadBlocked() === false, 'beforeunload not blocked on clean state');

  // --- 仅备注：不算正文 dirty，但受保护，且不能直接保存 ---
  E('rv-note').value = '补了投放数据';
  fire('rv-note', 'input');
  assert(E('rv-editor-status').textContent === '备注尚未保存', 'note-only status');
  assert(E('rv-editor-status').dataset.dirty === 'true', 'note-only amber state');
  assert(E('rv-draft-tag').hidden === true, 'note-only does not label preview as dirty draft');
  assert(E('rv-save').disabled === true, 'note-only leaves save disabled');
  assert(E('rv-discard').disabled === false, 'note-only enables discard');
  assert(E('rv-dirty-hint').hidden === false, 'note-only shows unsaved hint');
  assert(/版本备注/.test(E('rv-dirty-hint').textContent), 'note-only hint explains metadata');
  assert(/只随新版本保存/.test(E('rv-save-status').textContent), 'note-only status explains save semantics');
  assert(beforeUnloadBlocked() === true, 'beforeunload blocks note-only unsaved');
  assert(E('rv-export').disabled === false, 'export stays available for note-only (metadata not content)');

  // switch-job confirm also covers note-only and restores selection on cancel
  confirmAnswer = false;
  var confirmBefore = confirmCalls.length;
  E('rv-job').value = 'some-other-job';
  fire('rv-job', 'change');
  assert(confirmCalls.length === confirmBefore + 1 && /版本备注/.test(confirmCalls[confirmCalls.length - 1]), 'switch-job confirm mentions notes');
  assert(E('rv-job').value === JID, 'cancelled switch restores current job');

  // discard cancel keeps notes
  confirmBefore = confirmCalls.length;
  fire('rv-discard', 'click');
  assert(confirmCalls.length === confirmBefore + 1 && /版本备注\/编辑说明/.test(confirmCalls[confirmCalls.length - 1]), 'discard asks before dropping notes');
  assert(E('rv-note').value === '补了投放数据', 'cancelled discard keeps note');
  assert(beforeUnloadBlocked() === true, 'still protected after cancelled discard');

  // discard confirm clears notes
  confirmAnswer = true;
  fire('rv-discard', 'click');
  assert(E('rv-note').value === '' && E('rv-label').value === '', 'confirmed discard clears notes');
  assert(E('rv-editor-status').textContent === '与当前版本一致', 'clean after discarding notes');
  assert(E('rv-discard').disabled === true, 'discard disabled again');
  assert(beforeUnloadBlocked() === false, 'beforeunload unblocked after discard');
  assert(E('rv-dirty-hint').hidden === true, 'hint hidden after discard');

  // --- 正文 + 备注：尾部空行不应被当作可保存的新版本 ---
  E('rv-note').value = '只改备注';
  fire('rv-note', 'input');
  E('rv-markdown').value = saved + '\n\n';
  fire('rv-markdown', 'input');
  assert(E('rv-editor-status').textContent === '有未保存修改', 'body dirty status');
  assert(E('rv-save').disabled === false, 'save enabled when raw body differs');
  assert(/导出 PDF/.test(E('rv-dirty-hint').textContent) && !/版本备注\/编辑说明还没有随新版本保存/.test(E('rv-dirty-hint').textContent), 'body-dirty hint restored to body wording');
  var savesBefore = saveReqs.length;
  E('rv-save')._listeners['click'][0]();
  await settle(80);
  assert(saveReqs.length === savesBefore, 'trailing-newline-only save blocked before POST');
  assert(E('rv-note').value === '只改备注', 'blocked save keeps note');
  assert(/不会生成新版本/.test(E('rv-save-status').textContent), 'blocked save explains no new version');
  assert(E('rv-dirty-hint').hidden === false, 'trailing-newline dirty still blocks restore/export');

  // real change + note typed; simulate the server matching an older version (reused)
  E('rv-markdown').value = saved + '\n- 新增一条复盘\n';
  fire('rv-markdown', 'input');
  E('rv-label').value = '二面版';
  fire('rv-label', 'input');
  assert(E('rv-save').disabled === false && E('rv-discard').disabled === false, 'save/discard enabled for body+meta');
  assert(beforeUnloadBlocked() === true, 'beforeunload blocks body+meta');
  saveMode = 'reuse';
  confirmBefore = saveReqs.length;
  E('rv-save')._listeners['click'][0]();
  await settle(120);
  assert(saveReqs.length === confirmBefore + 1, 'save posted when body really changed');
  assert(saveReqs[saveReqs.length - 1].label === '二面版' && saveReqs[saveReqs.length - 1].note === '只改备注', 'save posts label and note');
  assert(E('rv-note').value === '只改备注' && E('rv-label').value === '二面版', 'reused save preserves notes in inputs');
  assert(/已保留在输入框/.test(E('rv-save-status').textContent), 'reused save warns notes were not saved');
  assert(/已保留在输入框/.test(E('rv-save-status').textContent) && E('rv-save-status').dataset.tone === 'error', 'reused save status has error tone');
  assert(E('rv-editor-status').textContent === '备注尚未保存', 'notes still pending after reused save');
  assert(beforeUnloadBlocked() === true, 'beforeunload still blocks pending notes after reuse');

  // discard then save a genuinely new version with label/note
  confirmAnswer = true;
  fire('rv-discard', 'click');
  assert(E('rv-note').value === '' && E('rv-label').value === '', 'discard clears pending notes before new save');
  E('rv-markdown').value = saved + '\n- 新增一条复盘\n';
  fire('rv-markdown', 'input');
  E('rv-label').value = '二面版';
  fire('rv-label', 'input');
  E('rv-note').value = '补了投放复盘';
  fire('rv-note', 'input');
  saveMode = 'new';
  var countBefore = saveReqs.length;
  E('rv-save')._listeners['click'][0]();
  await settle(140);
  assert(saveReqs.length === countBefore + 1, 'new-version save posted');
  assert(saveReqs[saveReqs.length - 1].label === '二面版' && saveReqs[saveReqs.length - 1].note === '补了投放复盘', 'new-version save carries metadata');
  assert(E('rv-label').value === '' && E('rv-note').value === '', 'saved metadata cleared from inputs');
  assert(E('rv-editor-status').textContent === '与当前版本一致', 'clean after successful save');
  assert(E('rv-save-status').dataset.tone === 'ok', 'success status ok tone');
  assert(beforeUnloadBlocked() === false, 'beforeunload unblocked after successful save');
  assert(E('rv-markdown').value.indexOf('- 新增一条复盘') >= 0, 'markdown replaced by saved server state');

  // body dirty + confirm cancel on discard
  var savedAfterNew = E('rv-markdown').value;
  E('rv-markdown').value = savedAfterNew + '\n- 临时改写\n';
  fire('rv-markdown', 'input');
  confirmAnswer = false;
  fire('rv-discard', 'click');
  assert(E('rv-markdown').value.indexOf('- 临时改写') >= 0, 'cancelled discard keeps body edits');
  assert(beforeUnloadBlocked() === true, 'body edits still protected');
  confirmAnswer = true;
  fire('rv-discard', 'click');
  assert(E('rv-markdown').value === savedAfterNew && beforeUnloadBlocked() === false, 'confirmed body discard restores saved text');

  print('ALL_PASS ' + passed);
})().catch(function (err) {
  print('HARNESS_FAIL ' + (err && err.stack ? err.stack : err));
  throw err;
});
'''


if __name__ == "__main__":
    unittest.main()
