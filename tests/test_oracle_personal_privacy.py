# -*- coding: utf-8 -*-
"""命主信息默认打码、眼睛切换与分享图默认脱敏（合成数据、Node DOM 冒烟）。"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import sys
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_oracle as jo  # noqa: E402

ORACLE_JS = (ROOT / "ui" / "oracle.js").read_text(encoding="utf-8")
ORACLE_CSS = (ROOT / "ui" / "oracle.css").read_text(encoding="utf-8")

UI_SMOKE_JS = r"""
const fs = require('fs'), vm = require('vm');
let src = fs.readFileSync(process.argv[2], 'utf8');
const marker = 'window.Oracle = { mount: mount };';
if (!src.includes(marker)) { console.error('export marker missing'); process.exit(2); }
src = src.replace(marker, 'window.Oracle = { mount: mount, __t: { state: state, renderPersonalCard: renderPersonalCard, shareChartBazi: shareChartBazi, shareChartZiwei: shareChartZiwei } };');
class FakeEl {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase(); this.children = []; this.className = ''; this._text = '';
    this.attrs = {}; this.dataset = {}; this.hidden = false; this._lis = {}; this.style = {};
  }
  appendChild(c) { this.children.push(c); if (c) c.parentNode = this; return c; }
  removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); return c; }
  insertBefore(c, ref) { const i = this.children.indexOf(ref); if (i < 0) this.children.push(c); else this.children.splice(i, 0, c); return c; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, fn) { (this._lis[t] = this._lis[t] || []).push(fn); }
  click() { (this._lis.click || []).forEach((fn) => fn({ target: this, preventDefault() {}, stopPropagation() {} })); }
  focus() {}
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  get firstChild() { return this.children[0] || null; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); }
  set textContent(v) { this._text = String(v); this.children = []; }
  get innerHTML() { throw new Error('innerHTML must not be used'); }
  set innerHTML(v) { throw new Error('innerHTML must not be used'); }
  querySelectorAll() { return []; }
  querySelector() { return null; }
}
function allByClass(node, cls, acc) {
  acc = acc || [];
  (node.children || []).forEach((c) => {
    if (String(c.className || '').split(/\s+/).includes(cls)) acc.push(c);
    allByClass(c, cls, acc);
  });
  return acc;
}
const failures = []; let checks = 0;
function assert(cond, msg) { if (cond) checks++; else failures.push(msg); }
function count(hay, needle) { return hay.split(needle).length - 1; }
const document = {
  createElement: (tag) => new FakeEl(tag), querySelector: () => null, querySelectorAll: () => [],
  addEventListener: () => {}, body: new FakeEl('body'), documentElement: new FakeEl('html'),
  getElementById: () => null
};
const window = { addEventListener: () => {}, removeEventListener: () => {}, location: { pathname: '/focus', search: '' },
  history: {}, setTimeout, clearTimeout, innerWidth: 390, requestAnimationFrame: (f) => setTimeout(f, 0), cancelAnimationFrame: clearTimeout };
const ctxObj = { window, document, console, setTimeout, clearTimeout,
  AbortController: class { constructor() { this.signal = {}; } abort() {} },
  fetch: () => Promise.reject(new Error('no network in smoke')), navigator: { clipboard: {} },
  URL: { createObjectURL: () => '', revokeObjectURL: () => '' }, Image: class {},
  Blob: class {}, FormData: class {}, requestAnimationFrame: window.requestAnimationFrame,
  cancelAnimationFrame: clearTimeout,
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} }, location: window.location };
vm.createContext(ctxObj);
vm.runInContext(src, ctxObj, { filename: 'oracle.js' });
const T = window.Oracle.__t;

T.state.profiles = [
  { id: 'p1', label: '合成小明', gender: 'male' },
  { id: 'p2', label: '合成小红', gender: 'female' }
];

const MASK = '＊＊＊';

// 八字命主卡：默认全部打码，眼睛点一次显示，再点隐藏。
const baziReading = { module: 'bazi', profile_id: 'p1', profile_label: '合成小明',
  board: { gender: 'male', civil_datetime: '1995-08-16 02:00', lunar: '一九九五年七月廿一',
    pillars: { year: { branch: '亥' } } } };
const bCard = T.renderPersonalCard(baziReading);
assert(!!bCard, 'bazi personal card should render');
assert(bCard.className === 'ox-personal', 'bazi personal card class');
assert(bCard.textContent.includes('命主信息'), 'bazi card title');
assert(bCard.textContent.includes('姓名') && bCard.textContent.includes('性别') && bCard.textContent.includes('生肖') && bCard.textContent.includes('星座') && bCard.textContent.includes('生辰'), 'bazi card labels');
assert(count(bCard.textContent, MASK) === 5, 'bazi card starts with five masked values');
assert(!bCard.textContent.includes('合成小明') && !bCard.textContent.includes('1995') && !bCard.textContent.includes('一九九五年') && !bCard.textContent.includes('狮子座'), 'bazi card hides personal values');
assert(!bCard.textContent.includes('男'), 'bazi card hides gender');
const bEyes = allByClass(bCard, 'ox-eye-btn');
assert(bEyes.length === 1, 'bazi card has one eye button');
const bEye = bEyes[0];
assert(bEye.className.includes('is-off') && bEye.getAttribute('aria-pressed') === 'false' && bEye.getAttribute('aria-label') === '显示个人信息', 'bazi eye starts off');
bEye.click();
assert(bCard.textContent.includes('合成小明') && bCard.textContent.includes('男') && bCard.textContent.includes('猪') && bCard.textContent.includes('1995-08-16 02:00') && bCard.textContent.includes('一九九五年七月廿一') && bCard.textContent.includes('狮子座'), 'bazi eye reveals all personal values');
assert(!bCard.textContent.includes(MASK), 'bazi revealed card has no mask');
assert(bEye.className.includes('is-on') && bEye.getAttribute('aria-pressed') === 'true' && bEye.getAttribute('aria-label') === '隐藏个人信息', 'bazi eye switches on');
bEye.click();
assert(count(bCard.textContent, MASK) === 5 && !bCard.textContent.includes('1995') && !bCard.textContent.includes('合成小明'), 'bazi second click masks again');
assert(bEye.getAttribute('aria-pressed') === 'false', 'bazi eye switches back off');

// 紫微命主卡：公历/农历/时辰/性别/生肖/星座都从盘面读取，默认打码。
const ziweiReading = { module: 'ziwei', profile_id: 'p2', profile_label: '合成小红',
  board: { gender: 'female', solar_date: '1992-01-26', hour: 5, minute: 30,
    lunar_date: '一九九一年十二月廿二', sign: '水瓶座', zodiac: '羊' } };
const zCard = T.renderPersonalCard(ziweiReading);
assert(!!zCard, 'ziwei personal card should render');
assert(count(zCard.textContent, MASK) === 5, 'ziwei card starts with five masked values');
assert(!zCard.textContent.includes('合成小红') && !zCard.textContent.includes('1992') && !zCard.textContent.includes('05:30') && !zCard.textContent.includes('水瓶座') && !zCard.textContent.includes('一九九一年'), 'ziwei card hides personal values');
assert(!zCard.textContent.includes('女') && !zCard.textContent.includes('羊'), 'ziwei card hides gender and zodiac sign');
const zEye = allByClass(zCard, 'ox-eye-btn')[0];
assert(!!zEye, 'ziwei card has eye button');
zEye.click();
assert(zCard.textContent.includes('合成小红') && zCard.textContent.includes('女') && zCard.textContent.includes('羊') && zCard.textContent.includes('水瓶座') && zCard.textContent.includes('1992-01-26 05:30') && zCard.textContent.includes('一九九一年十二月廿二'), 'ziwei eye reveals all personal values');
assert(!zCard.textContent.includes(MASK), 'ziwei revealed card has no mask');
zEye.click();
assert(count(zCard.textContent, MASK) === 5, 'ziwei second click masks again');

// 六爻/奇门不显示命主信息卡。
assert(T.renderPersonalCard({ module: 'liuyao', board: {} }) === null, 'liuyao has no personal card');
assert(T.renderPersonalCard({ module: 'qimen', board: {} }) === null, 'qimen has no personal card');

// 分享图：合成 Canvas 2D 记录 fillText；默认打码，显式开关才显示。
function makeCtx() {
  const texts = [];
  const target = {
    texts,
    measureText: (t) => ({ width: String(t).length * 8 }),
    createLinearGradient: () => ({ addColorStop() {} }),
    fillText(t) { texts.push(String(t)); },
    strokeText(t) { texts.push(String(t)); },
    drawImage() {}, clearRect() {}, fillRect() {}, strokeRect() {},
    save() {}, restore() {}, beginPath() {}, closePath() {}, moveTo() {}, lineTo() {},
    arc() {}, arcTo() {}, fill() {}, stroke() {}, clip() {}, translate() {}, rotate() {}, scale() {}
  };
  return new Proxy(target, {
    get(o, k) { if (k in o) return o[k]; return function () {}; },
    set(o, k, v) { o[k] = v; return true; }
  });
}

const bCtx = makeCtx();
T.shareChartBazi(bCtx, 44, 100, 712, Object.assign({}, baziReading, {
  board: Object.assign({ day_master: '辛', day_master_element: '金' }, baziReading.board)
}));
const bShareMasked = bCtx.texts.join('\n');
assert(bShareMasked.includes('姓名：' + MASK) && bShareMasked.includes('性别：' + MASK) && bShareMasked.includes('生肖：' + MASK) && bShareMasked.includes('星座：' + MASK) && bShareMasked.includes('公历：' + MASK) && bShareMasked.includes('农历：' + MASK), 'bazi share masks name/gender/zodiac/sign/date/lunar by default');
assert(!bShareMasked.includes('1995-08-16') && !bShareMasked.includes('一九九五年七月廿一') && !bShareMasked.includes('合成小明') && !bShareMasked.includes('男') && !bShareMasked.includes('猪') && !bShareMasked.includes('狮子座'), 'bazi share leaks no personal values by default');
assert(bShareMasked.includes('日主：辛（金）'), 'bazi share keeps non-personal chart info');
const bCtxOn = makeCtx();
T.shareChartBazi(bCtxOn, 44, 100, 712, Object.assign({}, baziReading, {
  share_show_personal: true,
  board: Object.assign({ day_master: '辛', day_master_element: '金' }, baziReading.board)
}));
const bShareShown = bCtxOn.texts.join('\n');
assert(bShareShown.includes('姓名：合成小明') && bShareShown.includes('性别：男') && bShareShown.includes('生肖：猪') && bShareShown.includes('星座：狮子座') && bShareShown.includes('公历：1995-08-16 02:00') && bShareShown.includes('农历：一九九五年七月廿一'), 'bazi share shows personal values only when opted in');

const palaces = [];
for (let i = 0; i < 12; i++) {
  palaces.push({ name: '宫' + i, heavenly_stem: '甲', earthly_branch: '子', major_stars: [], minor_stars: [],
    adjective_stars: [], is_soul_palace: i === 0, is_body_palace: false, decadal: { range: [5, 14] } });
}
const ziweiBoard = Object.assign({}, ziweiReading.board, { time: '05:30', time_range: '卯时', palaces, soul: '破军', body: '天相' });
const zCtx = makeCtx();
T.shareChartZiwei(zCtx, 44, 100, 712, { module: 'ziwei', profile_id: 'p2', profile_label: '合成小红', board: ziweiBoard });
const zShareMasked = zCtx.texts.join('\n');
assert(zShareMasked.includes('姓名：' + MASK) && zShareMasked.includes('性别：' + MASK) && zShareMasked.includes('生肖：' + MASK) && zShareMasked.includes('星座：' + MASK) && zShareMasked.includes('公历：' + MASK) && zShareMasked.includes('农历：' + MASK) && zShareMasked.includes('时辰：' + MASK), 'ziwei share masks name/gender/zodiac/sign/date/lunar/time by default');
assert(!zShareMasked.includes('1992-01-26') && !zShareMasked.includes('一九九一年十二月廿二') && !zShareMasked.includes('05:30') && !zShareMasked.includes('合成小红') && !zShareMasked.includes('女') && !zShareMasked.includes('羊') && !zShareMasked.includes('水瓶座'), 'ziwei share leaks no personal values by default');
assert(zShareMasked.includes('命主：破军') && zShareMasked.includes('身主：天相'), 'ziwei share keeps non-personal chart info');
const zCtxOn = makeCtx();
T.shareChartZiwei(zCtxOn, 44, 100, 712, { module: 'ziwei', profile_id: 'p2', profile_label: '合成小红', board: ziweiBoard, share_show_personal: true });
const zShareShown = zCtxOn.texts.join('\n');
assert(zShareShown.includes('姓名：合成小红') && zShareShown.includes('性别：女') && zShareShown.includes('生肖：羊') && zShareShown.includes('星座：水瓶座') && zShareShown.includes('公历：1992-01-26') && zShareShown.includes('农历：一九九一年十二月廿二') && zShareShown.includes('时辰：05:30（卯时）'), 'ziwei share shows personal values only when opted in');

if (failures.length) { console.error('FAILURES:\n' + failures.join('\n')); process.exit(1); }
console.log('SMOKE_OK checks=' + checks);
"""


class OraclePersonalPrivacyTests(unittest.TestCase):
    def test_personal_card_controls_and_share_option_exist(self):
        for marker in (
            "function renderPersonalCard(reading)",
            "PERSONAL_MASK = '＊＊＊'",
            "var eye = el('button', 'ox-eye-btn is-off');",
            "eye.setAttribute('aria-label', '显示个人信息');",
            "eye.setAttribute('aria-pressed', 'false');",
            "eye.addEventListener('click', function () { revealed = !revealed; paint(); });",
            "var personal = renderPersonalCard(reading);",
            "if (personal) wrap.appendChild(personal);",
            "姓名、性别、生肖、星座、生辰默认打码；点击眼睛显示或隐藏，分享图默认也不显示个人信息。",
            "ox-share-personal-cb",
            "分享图显示个人信息（默认关）",
            "reading.share_show_personal = !!state.shareShowPersonal;",
            "reading.share_show_personal = !!state.shareShowPersonal;"
        ):
            self.assertIn(marker, ORACLE_JS, marker)
        # 进入结果和分享时都重置为默认隐藏。
        self.assertGreaterEqual(ORACLE_JS.count("state.shareShowPersonal = false;"), 2)
        self.assertIn("var maskPersonal = function (v) { return reading.share_show_personal ? (v || '—') : PERSONAL_MASK; };", ORACLE_JS)
        self.assertIn("['公历', maskPersonal(b.solar_date), '农历', maskPersonal(b.lunar_date)]", ORACLE_JS)
        # 八字/紫微总览与分享图不再重复展示命主信息字段。
        self.assertNotIn("if (board.gender) addInfo(info, '性别', board.gender);", ORACLE_JS)
        self.assertNotIn("if (board.civil_datetime) addInfo(info, '公历', board.civil_datetime);", ORACLE_JS)
        self.assertNotIn("if (board.lunar) addInfo(info, '农历', board.lunar);", ORACLE_JS)
        self.assertNotIn("addInfo(info, '公历', board.solar_date);", ORACLE_JS)
        self.assertNotIn("addInfo(info, '农历', board.lunar_date);", ORACLE_JS)
        self.assertNotIn("addInfo(info, '性别', board.gender);", ORACLE_JS)
        self.assertNotIn("addInfo(info, '时辰', board.time_range ?", ORACLE_JS)

    def test_personal_privacy_styles_exist(self):
        for selector in (
            ".ox-personal", ".ox-personal-head", ".ox-personal-title", ".ox-personal-grid",
            ".ox-personal-item", ".ox-personal-item.is-wide", ".ox-personal-note",
            ".ox-eye-btn", ".ox-eye-btn.is-off .ox-eye-glyph::after"
        ):
            self.assertIn(selector, ORACLE_CSS, selector)
        self.assertIn("grid-template-columns: repeat(auto-fit, minmax(118px, 1fr))", ORACLE_CSS)
        self.assertIn("aria-pressed", ORACLE_JS)

    def test_runtime_masking_eye_and_share_canvas(self):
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
