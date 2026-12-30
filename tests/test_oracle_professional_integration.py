# -*- coding: utf-8 -*-
"""玄学专业升级：后端 / UI 整合回归测试。

全部使用合成资料与临时 data 目录，只调用本地四引擎与 jobkit_oracle 的后端/校验函数；
不联网、不调用真实 AI、不读写真实 data/profile。
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_oracle as jo  # noqa: E402

ORACLE_JS = (ROOT / "ui" / "oracle.js").read_text(encoding="utf-8")
ORACLE_CSS = (ROOT / "ui" / "oracle.css").read_text(encoding="utf-8")

PROFESSIONAL_CORE_KEYS = {"version", "title", "school", "sections", "highlights", "notes"}
VALID_JU = {"chai_bu": "拆补法", "zhi_run": "置闰法", "mao_shan": "茅山法"}
PII_MARKERS = ("王小明", "1995", "一九九五", "1995-08-16", "08-16", "8月16", "02:00",
               "上海", "Shanghai", "Asia/Shanghai", "SECRETSEED", "JOBXYZ", "机密招聘")

# 在临时 Node 进程里执行真实 ui/oracle.js（不改文件，仅在内存里追加测试出口），
# 用一个极简 DOM shim 验证渲染出的文本节点、旧读数安全与奇门定局法回退。
UI_SMOKE_JS = r"""
const fs = require('fs'), vm = require('vm');
let src = fs.readFileSync(process.argv[2], 'utf8');
const marker = 'window.Oracle = { mount: mount };';
if (!src.includes(marker)) { console.error('export marker missing'); process.exit(2); }
src = src.replace(marker, 'window.Oracle = { mount: mount, __t: { renderProfessional: renderProfessional, professionalOf: professionalOf, qimenJuMethodLabel: qimenJuMethodLabel, renderQimenBoard: renderQimenBoard, state: state } };');
class FakeEl {
  constructor(tag) { this.tagName = String(tag).toUpperCase(); this.children = []; this.className = ''; this._text = ''; this.attrs = {}; this.dataset = {}; this.hidden = false; }
  appendChild(c) { this.children.push(c); if (c) c.parentNode = this; return c; }
  removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); return c; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  addEventListener() {}
  get firstChild() { return this.children[0] || null; }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
  set textContent(v) { this._text = String(v); this.children = []; }
  get innerHTML() { throw new Error('innerHTML must not be used'); }
  set innerHTML(v) { throw new Error('innerHTML must not be used'); }
  querySelectorAll(sel) {
    const cls = sel.charAt(0) === '.' ? sel.slice(1) : null, out = [];
    const walk = (n) => (n.children || []).forEach(c => { if (cls && String(c.className).split(/\s+/).includes(cls)) out.push(c); walk(c); });
    walk(this); return out;
  }
}
const failures = []; let checks = 0;
function assert(cond, msg) { if (cond) checks++; else failures.push(msg); }
const document = { createElement: (tag) => new FakeEl(tag), querySelector: () => null, querySelectorAll: () => [], addEventListener: () => {}, body: new FakeEl('body'), documentElement: new FakeEl('html') };
const window = { addEventListener: () => {}, removeEventListener: () => {}, location: { pathname: '/focus', search: '' }, history: {}, setTimeout, clearTimeout };
const ctx = { window, document, console, setTimeout, clearTimeout, AbortController: class { constructor(){ this.signal = {}; } abort(){} },
  fetch: () => Promise.reject(new Error('no network in smoke')), navigator: { clipboard: {} }, URL: { createObjectURL: () => '', revokeObjectURL: () => {} },
  Image: class {}, Blob: class {}, FormData: class {}, requestAnimationFrame: (f) => setTimeout(f, 0), cancelAnimationFrame: clearTimeout,
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} }, location: window.location };
vm.createContext(ctx);
vm.runInContext(src, ctx, { filename: 'oracle.js' });
const T = window.Oracle.__t;

const base = { version: '1.0.0', title: '测试标题', school: '口径说明', sections: [
  { id: 's1', title: '第一节', items: ['条目A', '条目B'] }, { id: 's2', title: '', items: [] } ],
  highlights: ['要点1'], notes: ['说明1'], disclaimer: '免责声明' };
const reading = { module: 'qimen', board: { professional: base }, input: { ju_method: 'zhi_run' } };
T.state.currentReading = reading;
const node = T.renderProfessional(reading);
assert(node && node.className === 'ox-prof', 'renders .ox-prof');
const items = node.querySelectorAll('.ox-prof-item');
assert(items.length === 2 && items[0].textContent === '条目A' && items[1].textContent === '条目B', 'section items rendered as text li');
assert(node.textContent.includes('测试标题') && node.textContent.includes('口径说明') && node.textContent.includes('要点1') && node.textContent.includes('说明1') && node.textContent.includes('免责声明'), 'title/school/highlights/notes/disclaimer rendered');
assert(node.textContent.includes('本地规则解读 · 文化参考'), 'local-rule/culture badge shown');
const secs = node.querySelectorAll('.ox-prof-section');
assert(secs.length === 1 && secs[0].getAttribute('data-prof-section') === 's1', 'empty section skipped and data-prof-section kept');

const xss = { board: { professional: { title: '<img src=x onerror=alert(1)>', school: 'a<script>b</script>', sections: [{ id: 'x', title: '<b>t</b>', items: ['<svg onload=1>', '<a href="javascript:1">x</a>'] }], highlights: ['<i>h</i>'], notes: ['<u>n</u>'], disclaimer: '<iframe>' } } };
const xnode = T.renderProfessional(xss);
assert(xnode && xnode.textContent.includes('<img src=x onerror=alert(1)>'), 'markup stays plain text in title');
assert(xnode.querySelectorAll('.ox-prof-item')[0].textContent === '<svg onload=1>', 'markup stays plain text in item');
assert(xnode.querySelectorAll('.ox-prof-item').length === 2, 'two xss items rendered');

assert(T.renderProfessional({ module: 'bazi', board: {} }) === null, 'old reading without professional renders no block');
assert(T.renderProfessional({ module: 'bazi', board: { professional: {} } }) === null, 'empty professional renders no block');
assert(T.renderProfessional({ module: 'bazi', board: { professional: [] } }) === null, 'array professional renders no block');
assert(T.renderProfessional({ module: 'bazi', board: { professional: 'x' } }) === null, 'string professional renders no block');
assert(T.renderProfessional(null) === null, 'null reading safe');
assert(T.renderProfessional({ board: { professional: { sections: 'bad', highlights: 3, notes: {}, title: 'T' } } }) !== null, 'dirty fields tolerated');
assert(T.renderProfessional({ professional: base }) !== null, 'reading.professional fallback tolerated');
assert(T.renderProfessional({ board: { professional: { disclaimer: 'only' } } }) === null, 'disclaimer-only not treated as a professional block');
const noDisc = T.renderProfessional({ board: { professional: { title: 'T', sections: [{ id: 'a', title: 'A', items: ['x'] }] } } });
assert(noDisc.textContent.includes('不提供录用概率或结果承诺'), 'fallback disclaimer shown');

T.state.currentReading = { input: { ju_method: 'zhi_run' } };
assert(T.qimenJuMethodLabel({ name: '置闰法' }) === '置闰法', 'new reading label from saved input');
T.state.currentReading = { input: {} };
assert(T.qimenJuMethodLabel({ name: '拆补法' }) === '拆补（旧记录默认）', 'old reading without input field shows legacy label');
T.state.currentReading = null;
assert(T.qimenJuMethodLabel({ name: '拆补法' }) === '拆补法', 'no current reading falls back to method.name');
T.state.currentReading = { input: { ju_method: 'mao_shan' } };
assert(T.qimenJuMethodLabel({ name: '拆补法' }) === '茅山法', 'saved input wins over method.name');
T.state.currentReading = { input: { ju_method: 'weird' } };
assert(T.qimenJuMethodLabel({ name: '拆补法' }) === 'weird', 'unknown saved key shown verbatim');

T.state.currentReading = { module: 'qimen', input: {} };
const qbOld = T.renderQimenBoard({ method: { name: '拆补法' } });
assert(qbOld && qbOld.node.textContent.includes('拆补（旧记录默认）'), 'old qimen history board shows legacy label');
T.state.currentReading = { module: 'qimen', input: { ju_method: 'mao_shan' } };
const qbNew = T.renderQimenBoard({ method: { name: '茅山法' } });
assert(qbNew && qbNew.node.textContent.includes('茅山法') && !qbNew.node.textContent.includes('旧记录默认'), 'new qimen board shows selected method');

if (failures.length) { console.error('SMOKE_FAIL ' + failures.join(' | ')); process.exit(1); }
console.log('SMOKE_OK ' + checks + ' checks');
"""


def _make_tools():
    """合成一条新读数的 professional 文本；混入不该送 AI 的字段和敏感串。"""
    return {
        "version": "1.0.0",
        "title": "测试专业盘解",
        "school": "本地确定性规则口径",
        "sections": [
            {"id": "sec-a", "title": "规则要点", "items": [
                "联系 test@example.com 或 13800138000 或 https://example.com/x 或 1995-08-16 或 2026年12月27日。",
                "长文" + "长" * 4100,
                123,
                "   ",
            ], "secret": "SEC_SECTION"},
            {"id": "sec-empty", "title": "", "items": ["   ", None]},
        ],
        "highlights": ["要点一", 42, ""],
        "notes": ["说明一"],
        "disclaimer": "DISCLAIMER_NOT_SENT",
        "meta": {"birth": "1995-08-16", "secret": "SEC_META"},
        "geju": {"secret": "SEC_GEJU"},
        "tiaohou": {"secret": "SEC_TIAOHOU"},
        "sanhe": {"secret": "SEC_SANHE"},
        "feixing": {"secret": "SEC_FEIXING"},
        "useSpirit": {"secret": "SEC_USESPIRIT"},
        "spiritRelations": {"secret": "SEC_SPIRIT"},
        "dynamics": {"secret": "SEC_DYNAMICS"},
        "hexagramHint": {"secret": "SEC_HEXHINT"},
    }


def _record(module, professional=None, extra_board=None):
    board = {"meta": {"birth": "1995-08-16", "name": "王小明", "secret": "SEC_BOARD_META"},
             "birth": "1995-08-16", "seed": "SECRETSEED", "name": "王小明"}
    if professional is not None:
        board["professional"] = professional
    if extra_board:
        board.update(extra_board)
    return {
        "module": module,
        "board": board,
        "local": {"summary": "先核对事实底稿，再安排沟通。", "strengths": ["准备充分"],
                  "interview_tips": ["用事实回答，不编数字"]},
        "question": "这次沟通前该核对什么？",
        "profile": {"name": "王小明", "birth": "1995-08-16", "birth_place": "上海"},
        "job_label": "机密招聘",
    }


class _TempDataMixin:
    def setUp(self):
        if not jo.locate_node():
            self.skipTest("本机无可用 Node，跳过真实引擎集成测试")
        self._tmp = tempfile.TemporaryDirectory(prefix="oracle-pro-int-")
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.object(jo, "DATA", Path(self._tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        st, body = jo.handle_api("POST", "/api/oracle/profiles", {},
                                 {"label": "王小明", "gender": "female", "calendar": "solar",
                                  "birth": "1995-08-16", "time": "02:00", "birth_place": "上海",
                                  "true_solar_time": False, "zi_mode": "zichu"}, True)
        self.assertEqual(st, 200, body)
        self.profile_id = body["profile"]["id"]

    def create_reading(self, module, inp):
        data = {"module": module, "profile_id": self.profile_id, "input": inp}
        data["question"] = "这次与招聘方沟通前，我该先核对什么？"
        st, body = jo.handle_api("POST", "/api/oracle/readings", {}, data, True)
        self.assertEqual(st, 200, body)
        return body["reading"]

    def get_reading(self, rid):
        st, body = jo.handle_api("GET", "/api/oracle/readings/" + rid, {}, None, False)
        self.assertEqual(st, 200, body)
        return body["reading"]


class QimenJuMethodBackendTest(_TempDataMixin, unittest.TestCase):
    """奇门定局法：默认/三法/非法值/落盘与历史读取。"""

    def qimen_input(self, **extra):
        inp = {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30}
        inp.update(extra)
        return inp

    def test_default_is_chai_bu_and_saved(self):
        reading = self.create_reading("qimen", self.qimen_input())
        self.assertEqual(reading["input"].get("ju_method"), "chai_bu")
        self.assertEqual(reading["board"]["method"]["name"], "拆补法")
        again = self.get_reading(reading["id"])
        self.assertEqual(again["input"].get("ju_method"), "chai_bu")
        self.assertEqual(again["board"]["method"]["name"], "拆补法")

    def test_three_methods_saved_in_input_and_history(self):
        for method, label in VALID_JU.items():
            with self.subTest(method=method):
                reading = self.create_reading("qimen", self.qimen_input(ju_method=method))
                self.assertEqual(reading["input"].get("ju_method"), method)
                again = self.get_reading(reading["id"])
                self.assertEqual(again["input"].get("ju_method"), method)
                # 历史回看读的是落盘记录：引擎按所选定局法排盘，方法名随之变化。
                self.assertEqual(again["board"]["method"]["name"], label)

    def test_engine_board_records_and_uses_selected_method(self):
        """定局法必须真正传给引擎并影响盘面，而不只是前端回显。"""
        for method, label in VALID_JU.items():
            with self.subTest(method=method):
                reading = self.create_reading("qimen", self.qimen_input(ju_method=method))
                board = reading["board"]
                self.assertEqual(board.get("ju_method"), method)
                self.assertEqual((board.get("meta") or {}).get("ju_method"), method)
                self.assertEqual(board["method"]["name"], label)
                self.assertIn("professional", board, "奇门新读数应带 board.professional")

    def test_invalid_ju_method_rejected_without_creating_reading(self):
        for bad in ("", "zhirun", "chai_bu2", "置闰", "ZHI_RUN", 123, True, ["chai_bu"]):
            with self.subTest(ju_method=bad):
                st, body = jo.handle_api(
                    "POST", "/api/oracle/readings", {},
                    {"module": "qimen", "profile_id": self.profile_id,
                     "question": "这次沟通前该核对什么？",
                     "input": self.qimen_input(ju_method=bad)}, True)
                self.assertEqual(st, 400, body)
                self.assertFalse(body.get("ok"))
                self.assertEqual(body.get("code"), "ju_method_invalid")
                self.assertIn("ju_method", body.get("error", ""))

    def test_other_modules_ignore_unknown_ju_method(self):
        """ju_method 是奇门专属；八字/紫微不受影响（仍走旧行为）。"""
        bazi = self.create_reading("bazi", {
            "year": 1995, "month": 8, "day": 16, "hour": 2, "minute": 0,
            "calendar": "solar", "gender": "female", "zi_mode": "zichu",
            "true_solar_time": False, "ju_method": "not-a-qimen-value"})
        self.assertEqual(bazi["module"], "bazi")
        self.assertIn("professional", bazi["board"])


class ProfessionalPayloadTest(unittest.TestCase):
    """AI payload：professional 显式白名单、脱敏、旧盘兼容。"""

    def test_professional_payload_whitelist_and_sanitization(self):
        for module in ("liuyao", "bazi", "ziwei", "qimen"):
            with self.subTest(module=module):
                record = _record(module, _make_tools())
                payload = jo._ai_payload(record)
                board = payload["board"]
                self.assertIn("professional", board)
                prof = board["professional"]
                self.assertEqual(set(prof), PROFESSIONAL_CORE_KEYS)
                self.assertEqual(prof["version"], "1.0.0")
                self.assertEqual(prof["title"], "测试专业盘解")
                self.assertEqual(prof["school"], "本地确定性规则口径")
                self.assertEqual(prof["highlights"], ["要点一"])
                self.assertEqual(prof["notes"], ["说明一"])
                self.assertEqual(len(prof["sections"]), 1)
                sec = prof["sections"][0]
                self.assertEqual(set(sec), {"id", "title", "items"})
                self.assertEqual(sec["id"], "sec-a")
                self.assertEqual(sec["title"], "规则要点")
                self.assertFalse(any(isinstance(x, int) for x in sec["items"]))
                self.assertLessEqual(max(len(x) for x in sec["items"]), 4000)
                joined = "\n".join(sec["items"])
                self.assertIn("〔联系方式〕", joined)
                self.assertIn("〔链接〕", joined)
                self.assertIn("〔日期已隐去〕", joined)
                blob = json.dumps(payload, ensure_ascii=False)
                for leaked in ("SEC_", "DISCLAIMER_NOT_SENT", "test@example.com", "example.com",
                               "13800138000", "https://", "1995-08-16", "2026年12月27日",
                               "王小明", "机密招聘"):
                    self.assertNotIn(leaked, blob)
                # 旧盘只读键与元数据不能因 professional 而被打包进来。
                for forbidden in ("meta", "birth", "seed", "name", "geju", "tiaohou",
                                  "sanhe", "feixing", "useSpirit", "spiritRelations",
                                  "dynamics", "hexagramHint", "disclaimer"):
                    self.assertNotIn(forbidden, board)

    def test_legacy_and_empty_professional_do_not_add_payload_key(self):
        for module in ("liuyao", "bazi", "ziwei", "qimen"):
            with self.subTest(module=module, variant="absent"):
                payload = jo._ai_payload(_record(module, None))
                self.assertNotIn("professional", payload["board"])
            with self.subTest(module=module, variant="empty"):
                payload = jo._ai_payload(_record(module, {}))
                self.assertNotIn("professional", payload["board"])
            with self.subTest(module=module, variant="junk-only"):
                payload = jo._ai_payload(_record(module, {"meta": {"secret": "SEC_JUNK"},
                                                          "geju": {"secret": "SEC_JUNK2"}}))
                self.assertNotIn("professional", payload["board"])

    def test_professional_payload_is_deterministic_and_deepcopied(self):
        record = _record("liuyao", _make_tools())
        first = jo._ai_payload(record)
        first["board"]["professional"]["title"] = "changed"
        second = jo._ai_payload(record)
        self.assertEqual(second["board"]["professional"]["title"], "测试专业盘解")


class ProfessionalTermWhitelistTest(unittest.TestCase):
    """新专业术语只有在 professional/local 中真实出现才允许 AI 使用。"""

    CASES = {
        "liuyao": ("暗动", "反吟"),
        "bazi": ("子平格局", "身强"),
        "ziwei": ("三方四正", "紫府同宫"),
        "qimen": ("门迫", "击刑"),
    }

    def _pro_record(self, module, allowed_term):
        professional = {
            "version": "1.0.0",
            "title": "测试盘解",
            "school": "本地确定性规则",
            "sections": [{"id": "s1", "title": "盘面要点",
                          "items": ["本盘出现%s，按规则提示。" % allowed_term]}],
            "highlights": ["%s提示" % allowed_term],
            "notes": ["文化参考"],
            "disclaimer": "本地规则解读，不构成现实预测。",
        }
        return _record(module, professional)

    def _ai_json(self, summary):
        return json.dumps({
            "summary": summary,
            "tips": ["先核对岗位要求", "把问题拆成可验证的事实", "安排一次模拟沟通"],
        }, ensure_ascii=False)

    def test_present_professional_term_is_allowed_and_absent_term_rejected(self):
        for module, (allowed_term, absent_term) in self.CASES.items():
            with self.subTest(module=module):
                record = self._pro_record(module, allowed_term)
                allowed = jo._allowed_terms(record)
                self.assertIn(allowed_term, allowed)
                self.assertNotIn(absent_term, allowed)
                ok, reason = jo._validate_ai_output(
                    self._ai_json("本地规则提示关注%s，先核对事实再沟通。" % allowed_term), record)
                self.assertEqual(reason, "ok", (module, reason))
                self.assertIsNotNone(ok)
                rejected, reason = jo._validate_ai_output(
                    self._ai_json("本地规则提示关注%s，先核对事实再沟通。" % absent_term), record)
                self.assertIsNone(rejected)
                self.assertEqual(reason, "term:" + absent_term)

    def test_legacy_record_without_professional_rejects_new_professional_terms(self):
        """旧读数：不启用扩展词表 / 不把新术语列进可允许集合；
        但原有基础词表校验仍照常生效（回归旧安全边界）。"""
        base_absent = {"liuyao": "用神", "bazi": "伤官", "ziwei": "紫微", "qimen": "开门"}
        for module in ("liuyao", "bazi", "ziwei", "qimen"):
            with self.subTest(module=module):
                record = _record(module, None)
                allowed = jo._allowed_terms(record)
                for term in jo._PRO_LEXICON[module]:
                    self.assertNotIn(term, allowed, "旧读数不应启用新词表：" + term)
                self.assertEqual(jo._record_lexicon(module, record), jo._LEXICON[module])
                # 旧盘里未出现的基础术语仍被拒绝（原有白名单没有被削弱）。
                base = base_absent[module]
                self.assertNotIn(base, allowed)
                rejected, reason = jo._validate_ai_output(
                    self._ai_json("本地规则提示关注%s，先核对事实再沟通。" % base), record)
                self.assertIsNone(rejected)
                self.assertEqual(reason, "term:" + base)

    def test_professional_lexicon_enabled_only_with_professional_block(self):
        """有 professional 才把扩展词表纳入校验；空对象/仅 meta 不算。"""
        for module in ("liuyao", "bazi", "ziwei", "qimen"):
            with self.subTest(module=module):
                new_rec = _record(module, {"title": "x"})
                self.assertEqual(
                    jo._record_lexicon(module, new_rec),
                    jo._LEXICON[module] + jo._PRO_LEXICON[module])
                for legacy_prof in (None, {}, {"meta": {"x": 1}}, "not-a-dict", []):
                    legacy = _record(module, legacy_prof)
                    self.assertEqual(jo._record_lexicon(module, legacy), jo._LEXICON[module])

    def test_lawful_professional_terms_only_when_source_contains_them(self):
        """新读数启用扩展词表，但 src 里没有的词仍不能凭空出现。"""
        record = self._pro_record("liuyao", "暗动")
        allowed = jo._allowed_terms(record)
        self.assertIn("暗动", allowed)
        for term in ("伏吟", "反吟", "三合局", "回头生", "伏神", "月破"):
            self.assertNotIn(term, allowed, term)

    def test_prompt_and_focus_reference_professional_guardrails(self):
        self.assertIn("payload.board.professional", jo._AI_PROMPT_SYSTEM)
        self.assertIn("不得把 professional 中没有的", jo._AI_PROMPT_SYSTEM)
        for module in ("bazi", "ziwei", "qimen", "liuyao"):
            focus = jo._AI_MODULE_FOCUS[module]
            self.assertIn("professional", focus)
            self.assertIn("不要把 professional 中没有的", focus)


class RealEngineProfessionalTest(_TempDataMixin, unittest.TestCase):
    """四个真实引擎落盘后的 board.professional 结构与 AI payload 适配。"""

    def _inputs(self):
        return {
            "bazi": {"year": 1995, "month": 8, "day": 16, "hour": 2, "minute": 0,
                     "calendar": "solar", "gender": "female", "zi_mode": "zichu",
                     "true_solar_time": False},
            "ziwei": {"year": 1995, "month": 8, "day": 16, "hour": 2, "minute": 0,
                      "calendar": "solar", "gender": "female"},
            "qimen": {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30},
            "liuyao": {"mode": "coins",
                       "coin_lines": [[1, 1, 0], [0, 0, 0], [0, 0, 1], [1, 0, 1], [0, 1, 0], [1, 1, 1]],
                       "seed": "SECRETSEED",
                       "time": {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30}},
        }

    def test_real_engines_emit_common_professional_schema(self):
        for module, inp in self._inputs().items():
            with self.subTest(module=module):
                reading = self.create_reading(module, inp)
                board = reading["board"]
                self.assertIn("professional", board, "%s 引擎应输出 board.professional" % module)
                prof = board["professional"]
                self.assertIsInstance(prof, dict)
                self.assertEqual(prof.get("version"), "1.0.0")
                self.assertTrue(isinstance(prof.get("title"), str) and prof["title"].strip())
                self.assertTrue(isinstance(prof.get("school"), str) and prof["school"].strip())
                self.assertTrue(isinstance(prof.get("disclaimer"), str) and prof["disclaimer"].strip())
                sections = prof.get("sections")
                self.assertIsInstance(sections, list)
                self.assertTrue(sections, "%s professional.sections 不应为空" % module)
                ids = []
                for sec in sections:
                    self.assertIsInstance(sec, dict)
                    self.assertTrue(isinstance(sec.get("id"), str) and sec["id"].strip())
                    self.assertTrue(isinstance(sec.get("title"), str) and sec["title"].strip())
                    self.assertIsInstance(sec.get("items"), list)
                    self.assertTrue(sec["items"], (module, sec.get("id")))
                    self.assertTrue(all(isinstance(x, str) and x.strip() for x in sec["items"]),
                                    (module, sec.get("id")))
                    ids.append(sec["id"])
                self.assertEqual(len(ids), len(set(ids)), "%s section id 不应重复" % module)
                for key in ("highlights", "notes"):
                    value = prof.get(key)
                    self.assertIsInstance(value, list, (module, key))
                    self.assertTrue(all(isinstance(x, str) and x.strip() for x in value),
                                    (module, key))

    def test_real_engines_professional_reaches_ai_payload_without_extras_or_pii(self):
        for module, inp in self._inputs().items():
            with self.subTest(module=module):
                reading = self.create_reading(module, inp)
                prof = reading["board"]["professional"]
                payload = jo._ai_payload(reading)
                board = payload["board"]
                self.assertIn("professional", board)
                sent = board["professional"]
                self.assertEqual(set(sent), PROFESSIONAL_CORE_KEYS)
                self.assertEqual(sent["version"], "1.0.0")
                self.assertEqual(sent["title"], prof["title"])
                self.assertEqual(sent["school"], prof["school"])
                self.assertTrue(len(sent["sections"]) >= 1)
                blob = json.dumps(payload, ensure_ascii=False)
                for marker in PII_MARKERS:
                    self.assertNotIn(marker, blob, "%s 泄漏 %s" % (module, marker))
                # 模块专属扩展结构（geju/tiaohou/sanhe/feixing/useSpirit 等）不送 AI。
                # 只在送 AI 的 professional 对象上检查键名：旧盘 chart/analysis
                # 里本来就有 meta/disclaimer 等同名字段，不能被误判为泄漏。
                for extra in ("disclaimer", "geju", "tiaohou", "sanhe", "feixing",
                              "useSpirit", "spiritRelations", "candidates", "dynamics",
                              "hexagramHint"):
                    self.assertNotIn(extra, sent)

    def test_real_engines_allowed_terms_are_grounded_in_payload(self):
        for module, inp in self._inputs().items():
            with self.subTest(module=module):
                reading = self.create_reading(module, inp)
                payload = jo._ai_payload(reading)
                src = (json.dumps(payload.get("board") or {}, ensure_ascii=False) +
                       json.dumps(payload.get("local") or {}, ensure_ascii=False))
                allowed = jo._allowed_terms(reading)
                # 每一条被放行的术语都必须真实出现在 AI 可见文本中。
                for term in allowed:
                    self.assertIn(term, src, (module, term))
                self.assertTrue(allowed, "%s 应至少放行盘面中实际出现的术语" % module)

    def test_real_qimen_professional_terms_are_grounded_and_gated(self):
        """奇门真实盘解新增术语：盘面出现才进白名单，盘面没有的仍拒绝。"""
        reading = self.create_reading("qimen", self._inputs()["qimen"])
        allowed = jo._allowed_terms(reading)
        blob = json.dumps(reading["board"]["professional"], ensure_ascii=False)
        for term in ("用神", "三奇得使", "玉女守门", "门迫", "宫迫", "六仪击刑", "入墓",
                     "空亡", "旬空", "旺相休囚", "十干克应", "定局", "拆补法", "符头",
                     "天盘", "地盘", "月令", "日干", "时干", "吉格", "凶格"):
            self.assertIn(term, blob, "奇门盘解应包含术语：" + term)
            self.assertIn(term, allowed, "奇门盘解术语应进入白名单：" + term)

        def ai_json(summary):
            return json.dumps({
                "summary": summary,
                "tips": ["先核对岗位要求", "把问题拆成可验证的事实", "安排一次模拟沟通"],
            }, ensure_ascii=False)

        ok, reason = jo._validate_ai_output(ai_json(
            "本地规则提示：本局按拆补法定局，符头与三元决定局数；用神取盘面所列之神，"
            "看天盘、地盘落宫，宫迫与门迫、六仪击刑、入墓、空亡、旬空须逐项核对；"
            "十干克应见吉格、凶格，三奇得使、玉女守门只作参考；"
            "旺相休囚结合月令与日干、时干判断。"), reading)
        self.assertEqual(reason, "ok")
        self.assertIsNotNone(ok)
        rejected, reason = jo._validate_ai_output(
            ai_json("本地规则提示：若按置闰法起局，用神落宫会不同。"), reading)
        self.assertIsNone(rejected)
        self.assertEqual(reason, "term:置闰法")


class ProfessionalUiStaticTest(unittest.TestCase):
    """UI 侧静态约束：通用渲染、旧读数兼容、奇门定局法选择与样式。"""

    def test_render_reading_result_appends_professional_only_when_present(self):
        self.assertIn("var professional = renderProfessional(reading);", ORACLE_JS)
        self.assertIn("if (professional) wrap.appendChild(professional);", ORACLE_JS)
        self.assertIn("function professionalOf(reading)", ORACLE_JS)
        self.assertIn("function renderProfessional(reading)", ORACLE_JS)
        self.assertIn("board.professional", ORACLE_JS)
        self.assertIn("if (!p || typeof p !== 'object' || Array.isArray(p)) return null;", ORACLE_JS)

    def test_professional_renderer_covers_all_common_fields_without_innerhtml(self):
        start = ORACLE_JS.index("function professionalOf(reading)")
        end = ORACLE_JS.index("function renderLiuyaoBoard(board)")
        block = ORACLE_JS[start:end]
        for field in ("prof.title", "prof.school", "prof.highlights", "prof.sections",
                      "prof.notes", "prof.disclaimer"):
            self.assertIn(field, block, "渲染器应读取 " + field)
        for cls in ("ox-prof", "ox-prof-badge", "ox-prof-school", "ox-prof-highlights",
                    "ox-prof-section", "ox-prof-sec-title", "ox-prof-list", "ox-prof-item",
                    "ox-prof-notes", "ox-prof-note", "ox-prof-disclaimer"):
            self.assertIn(cls, block, "应使用统一样式类 " + cls)
        self.assertIn("本地规则解读 · 文化参考", block)
        self.assertIn("不提供录用概率或结果承诺", block)
        self.assertNotIn("innerHTML", block, "professional 渲染不得使用 innerHTML")
        self.assertIn("document.createElement", ORACLE_JS)
        self.assertIn("textContent", ORACLE_JS)

    def test_renderer_handles_sections_and_old_history_without_error(self):
        # 通用渲染对每个 section 读 title/items；缺失/脏数据安全跳过，不抛出。
        start = ORACLE_JS.index("function professionalOf(reading)")
        end = ORACLE_JS.index("function renderLiuyaoBoard(board)")
        block = ORACLE_JS[start:end]
        self.assertIn("stringList(sec.items)", block)
        self.assertIn("if (!sec || typeof sec !== 'object') return;", block)
        self.assertIn("if (!sec.title && !items.length) return;", block)
        self.assertIn("Array.isArray(prof.sections) ? prof.sections : []", block)
        # 历史回看与生成结果共用 renderReadingResult → 同一渲染入口。
        self.assertIn("renderReadingResult(panel, r);", ORACLE_JS)
        self.assertGreaterEqual(ORACLE_JS.count("renderReadingResult(panel, r);"), 2)

    def test_qimen_ui_has_ju_method_select_and_submits_it(self):
        for marker in ("'定局法'", "ox-qimen-ju-method", "opt('chai_bu', '拆补法（默认）')",
                       "opt('zhi_run', '置闰法')", "opt('mao_shan', '茅山法')",
                       "ju_method: jsel.value", "doCreateReading('qimen', qinput)"):
            self.assertIn(marker, ORACLE_JS, marker)
        self.assertIn("var jsel = document.createElement('select');", ORACLE_JS)
        self.assertIn("jsel.id = 'ox-qimen-ju-method';", ORACLE_JS)
        self.assertIn("jlab.htmlFor = 'ox-qimen-ju-method';", ORACLE_JS)
        # 历史回看按保存的定局法显示；旧记录没有字段时显示明确默认口径。
        self.assertIn("function qimenJuMethodLabel(method, input)", ORACLE_JS)
        self.assertIn("chai_bu: '拆补法'", ORACLE_JS)
        self.assertIn("'拆补（旧记录默认）'", ORACLE_JS)
        self.assertIn("qimenJuMethodLabel(method)", ORACLE_JS)
        # 盘面头部不再直接透传引擎 method.name；旧记录由 qimenJuMethodLabel
        # 依据 input.ju_method 缺失回退为“拆补（旧记录默认）”。
        self.assertNotIn("kv('定局法', method.name)", ORACLE_JS)
        self.assertIn("kv('定局法', qimenJuMethodLabel(method))", ORACLE_JS)

    def test_professional_styles_are_mobile_safe(self):
        for selector in (".ox-prof", ".ox-prof-head", ".ox-prof-badge", ".ox-prof-school",
                         ".ox-prof-section", ".ox-prof-sec-title", ".ox-prof-list",
                         ".ox-prof-item", ".ox-prof-notes", ".ox-prof-disclaimer"):
            self.assertIn(selector, ORACLE_CSS, selector)
        start = ORACLE_CSS.index("/* 2026-12-28 专业盘解")
        block = ORACLE_CSS[start:]
        self.assertIn("overflow-wrap: anywhere", block)
        self.assertIn("min-width: 0", block)
        self.assertIn("white-space: pre-line", block)
        self.assertIn("@media (max-width: 700px)", block)
        self.assertIn(".ox-prof-item", block)

    def test_render_professional_runtime_dom_smoke(self):
        """真实执行 ui/oracle.js 的渲染函数（Node + 极简 DOM shim），验证文本节点、
        XSS 不解析、空壳不渲染与奇门定局法旧读数回退。"""
        node = jo.locate_node()
        if not node:
            self.skipTest("本机无可用 Node")
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as fh:
            fh.write(UI_SMOKE_JS)
            harness = fh.name
        try:
            cp = subprocess.run([node, harness, str(ROOT / "ui" / "oracle.js")],
                                capture_output=True, text=True, timeout=60)
        finally:
            os.unlink(harness)
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        self.assertIn("SMOKE_OK", cp.stdout)


if __name__ == "__main__":
    unittest.main()
