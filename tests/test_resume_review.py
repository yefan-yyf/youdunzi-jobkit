# -*- coding: utf-8 -*-
"""jobkit_resume_review 的隔离测试：全部在临时目录里跑，不碰真实 data/。

运行：cd 求职工作台 && python3 -m unittest tests.test_resume_review -v
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import jobkit_resume_review as jrv
from jobkit_resume_review import ReviewError


JID = "job-test001"
ROOT = Path(__file__).resolve().parents[1]
REVIEW_HTML = ROOT / "ui" / "review.html"
REVIEW_JS = ROOT / "ui" / "review.js"
REVIEW_CSS = ROOT / "ui" / "review.css"
JSC = next(
    (p for p in (
        shutil.which("jsc") or "",
        "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc",
    ) if p and os.path.isfile(p)),
    "",
)


def _review_js_harness_prefix():
    """复用 tests/test_review_safety.py 的极简 DOM 桩，只取脚本前半段（不跑它自带的 main）。

    这样预检面板行为测试和既有 52 条安全护栏共用同一套 DOM 桩，避免复制两百行桩代码。
    """
    try:
        import test_review_safety as safety
    except ImportError:
        from tests import test_review_safety as safety
    marker = "(async function main() {"
    cut = safety.JS_HARNESS.find(marker)
    if cut < 0:
        raise AssertionError("test_review_safety.JS_HARNESS 结构已变化，找不到 main 入口")
    return safety.JS_HARNESS[:cut]


CHECK_PANEL_MAIN = r'''
(async function checkPanelMain() {
  new Function(src)();
  var ready = (document._handlers['DOMContentLoaded'] || [])[0];
  if (!ready) throw new Error('review.js did not register DOMContentLoaded');
  ready();
  await settle(140);

  var check = state0.check;
  var expected = { ok: 0, warn: 0, fail: 0 };
  check.checks.forEach(function (c) {
    var st = c.status === 'fail' ? 'fail' : c.status === 'warn' ? 'warn' : 'ok';
    expected[st] += 1;
  });
  if (E('rv-check-total').textContent !== String(check.checks.length)) {
    throw new Error('check total mismatch: got ' + E('rv-check-total').textContent);
  }
  var chips = E('rv-check-counts').children || [];
  var gotCounts = chips.map(function (el) { return el.textContent; }).join(' | ');
  var wantCounts = '通过 ' + expected.ok + ' | 提醒 ' + expected.warn + ' | 需关注 ' + expected.fail;
  if (gotCounts !== wantCounts) throw new Error('rule counts mismatch: ' + gotCounts + ' != ' + wantCounts);

  var allText = [];
  Object.keys(elMap).forEach(function (id) {
    (function walk(node) {
      if (!node) return;
      if (node.textContent) allText.push(String(node.textContent));
      (node.children || []).forEach(walk);
    })(elMap[id]);
  });
  var pageText = allText.join('\n');
  if (pageText.indexOf('投递准备度') >= 0) throw new Error('readiness grade leaked into UI');
  if (pageText.indexOf('满分') >= 0) throw new Error('full-score wording leaked into UI');
  if (pageText.indexOf('权重') >= 0) throw new Error('rule weight leaked into UI');
  if (pageText.indexOf('97') >= 0) throw new Error('score number leaked into UI: ' + pageText.slice(0, 600));
  var disc = E('rv-disclaimer').textContent;
  if (disc.indexOf('不是真实 ATS') < 0 || disc.indexOf('不能判断') < 0 || disc.indexOf('通过筛选') < 0) {
    throw new Error('preflight disclaimer missing honest limits: ' + disc);
  }
  print('CHECK_PANEL_PASS');
})().catch(function (err) {
  print('CHECK_PANEL_FAIL ' + (err && err.stack ? err.stack : err));
  throw err;
});
'''


FACTS_REFERENCE_UI_MAIN = r'''
(async function factsReferenceUiMain() {
  var baseFetch = window.fetch;
  window.fetch = function (url, options) {
    if (url === '/api/review/facts') {
      apiLog.push('POST ' + url);
      var body = JSON.parse((options && options.body) || '{}');
      if (!String(body.text || '').trim()) {
        return okRes({ ok: true, ledger: FIX.facts.ledger, check: null, reason: 'empty_text', note: '' });
      }
      return okRes(FIX.facts);
    }
    return baseFetch(url, options);
  };
  fetch = window.fetch;

  new Function(src)();
  var ready = (document._handlers['DOMContentLoaded'] || [])[0];
  if (!ready) throw new Error('review.js did not register DOMContentLoaded');
  ready();
  await settle(180);

  function allText(node) {
    var out = node.textContent ? [String(node.textContent)] : [];
    (node.children || []).forEach(function (child) { out = out.concat(allText(child)); });
    return out.join('\n');
  }
  function textList(node, cls) {
    return node.querySelectorAll('.' + cls).map(function (el) { return String(el.textContent || ''); });
  }
  var facts = FIX.facts;
  var chk = facts.check;
  var stats = facts.ledger.stats;
  if (chk.summary.reference !== 4 || chk.summary.supported !== 3) {
    throw new Error('fixture summary changed: ' + JSON.stringify(chk.summary));
  }
  if (stats.usable_resume !== 9 || stats.not_for_resume !== 1 || stats.usable !== 10) {
    throw new Error('fixture stats changed: ' + JSON.stringify(stats));
  }
  var stateText = String(E('rv-facts-state').textContent || '');
  if (stateText.indexOf(stats.usable_resume + ' 条事实可用于简历') < 0) {
    throw new Error('facts state does not use usable_resume: ' + stateText);
  }
  if (stateText.indexOf(stats.not_for_resume + ' 条参考项（不写进简历，只能参考）') < 0) {
    throw new Error('facts state does not list reference facts separately: ' + stateText);
  }
  if (stateText.indexOf('4 句的依据被标为「业务判断 / 不写进简历」') < 0 ||
      stateText.indexOf('不能当作普通「有据」直接写进简历') < 0) {
    throw new Error('facts state does not warn that reference claims are not supported: ' + stateText);
  }
  if (stateText.indexOf('条可用事实') >= 0) throw new Error('old unusable-facts wording leaked: ' + stateText);

  var chips = (E('rv-facts-summary').children || []).map(function (el) { return el.textContent; }).join(' | ');
  if (chips !== '有据 3 | 参考（不写进简历） 4 | 共 7 句') {
    throw new Error('summary chips mismatch: ' + chips);
  }

  var cards = E('rv-facts-list').querySelectorAll('.rv-claim');
  if (cards.length !== 7) throw new Error('claim cards: ' + cards.length);
  var referenceCards = cards.filter(function (c) { return c.dataset.status === 'reference'; });
  var supportedCards = cards.filter(function (c) { return c.dataset.status === 'supported'; });
  if (referenceCards.length !== 4) throw new Error('reference cards: ' + referenceCards.length);
  if (supportedCards.length !== 3) throw new Error('supported cards: ' + supportedCards.length);

  referenceCards.forEach(function (card) {
    if (card.dataset.restricted !== 'true') throw new Error('reference card missing restricted marker');
    if (card.querySelectorAll('.rv-claim-ban').length !== 1) throw new Error('reference card missing ban note');
    var ban = String(allText(card.querySelectorAll('.rv-claim-ban')[0]));
    if (ban.indexOf('不写进简历') < 0 || ban.indexOf('仅作面试口径参考') < 0) {
      throw new Error('ban note wording missing: ' + ban);
    }
    var badgeEls = card.querySelectorAll('.rv-claim-badge');
    var badge = badgeEls.length ? String(badgeEls[0].textContent || '') : '';
    if (badge.indexOf('参考') < 0 || badge.indexOf('不写进简历') < 0) {
      throw new Error('reference badge wrong: ' + badge);
    }
    var evSrc = textList(card, 'rv-ev-src');
    if (!evSrc.some(function (s) { return s.indexOf('不写进简历（仅参考）') >= 0; })) {
      throw new Error('reference evidence source not labeled: ' + evSrc.join(' / '));
    }
  });
  supportedCards.forEach(function (card) {
    if (card.dataset.restricted !== undefined) throw new Error('supported card restricted');
    if (card.querySelectorAll('.rv-claim-ban').length !== 0) throw new Error('supported card shows ban note');
    var badgeEls = card.querySelectorAll('.rv-claim-badge');
    var badge = badgeEls.length ? String(badgeEls[0].textContent || '') : '';
    if (badge !== '有据') throw new Error('supported badge wrong: ' + badge);
    var evSrc = textList(card, 'rv-ev-src');
    if (evSrc.some(function (s) { return s.indexOf('不写进简历') >= 0; })) {
      throw new Error('supported evidence wrongly labeled: ' + evSrc.join(' / '));
    }
  });
  function cardByText(part) {
    var hit = cards.filter(function (c) {
      var texts = c.querySelectorAll('.rv-claim-text');
      var t = texts.length ? String(texts[0].textContent || '') : '';
      return t.indexOf(part) >= 0;
    });
    if (hit.length !== 1) throw new Error('claim card not found for: ' + part + ' (' + hit.length + ')');
    return hit[0];
  }
  var roi = cardByText('ROI 3.5');
  if (roi.dataset.status !== 'reference') throw new Error('ROI 3.5 not reference: ' + roi.dataset.status);
  var roiBan = String(allText(roi.querySelectorAll('.rv-claim-ban')[0]));
  if (roiBan.indexOf('请勿直接写进简历') < 0) throw new Error('ROI ban note lost backend warning: ' + roiBan);
  var breakEven = cardByText('保本 ROI');
  if (breakEven.dataset.status !== 'reference') throw new Error('break-even claim not reference');
  if (String(allText(breakEven.querySelectorAll('.rv-claim-ban')[0])).indexOf('请勿直接写进简历') < 0) {
    throw new Error('break-even ban note lost warning');
  }
  var salary = cardByText('薪资口径');
  if (salary.dataset.status !== 'reference') throw new Error('salary claim not reference');
  var gmv = cardByText('月 GMV 100 万');
  if (gmv.dataset.status !== 'supported') throw new Error('GMV claim not supported');

  print('FACTS_REFERENCE_PASS');
})().catch(function (err) {
  print('FACTS_REFERENCE_FAIL ' + (err && err.message ? err.message : (err && err.stack ? err.stack : err)));
  throw err;
});
'''

SETTINGS_PDF_STALE_UI_MAIN = r'''
(async function settingsPdfStaleMain() {
  var baseFetch = window.fetch;
  var settingsPosts = [];
  window.fetch = function (url, options) {
    if (url === '/api/review/settings') {
      var body = JSON.parse((options && options.body) || '{}');
      settingsPosts.push(body);
      apiLog.push('POST ' + url);
      var accent = String((body.options || {}).accent || '').toLowerCase();
      var st = accent === '#123456' ? FIX.state_after_change : FIX.state_after_revert;
      return okRes({ ok: true, state: st });
    }
    return baseFetch(url, options);
  };
  fetch = window.fetch;

  function flushTimers() {
    var pending = timers.slice();
    timers.length = 0;
    pending.forEach(function (fn) { fn(); });
  }

  new Function(src)();
  var ready = (document._handlers['DOMContentLoaded'] || [])[0];
  if (!ready) throw new Error('review.js did not register DOMContentLoaded');
  ready();
  await settle(160);

  var originalAccent = String(state0.settings.options.accent || '').toLowerCase();
  if (!originalAccent || originalAccent === '#123456') throw new Error('unexpected original accent: ' + originalAccent);
  var pdfName = String(state0.pdf.name || '');
  if (state0.pdf.stale !== false || state0.pdf.source_unknown !== false) throw new Error('fixture pdf state wrong');

  if (E('rv-stale-note').hidden !== true) throw new Error('initial stale note should be hidden');
  if (E('rv-export').textContent !== '导出 PDF') throw new Error('initial export label: ' + E('rv-export').textContent);
  if (!pdfName || E('rv-pdf-link').textContent.indexOf(pdfName) < 0) throw new Error('initial pdf link: ' + E('rv-pdf-link').textContent);
  if (E('rv-pdf-link').textContent.indexOf('旧版') >= 0) throw new Error('initial pdf link marked stale: ' + E('rv-pdf-link').textContent);

  // 1) 改强调色：设置尚未保存时，本地先显示「刚刚调整」的即时 stale 提示。
  E('rv-accent-hex').value = '#123456';
  fire('rv-accent-hex', 'input');
  if (E('rv-stale-note').hidden !== false) throw new Error('local stale note not shown after accent change');
  if (String(E('rv-stale-text').textContent).indexOf('模板或版式刚刚调整，尚未重新导出') < 0) {
    throw new Error('local stale reason missing: ' + E('rv-stale-text').textContent);
  }
  flushTimers();
  await settle(200);
  if (settingsPosts.length !== 1) throw new Error('settings posts after change: ' + settingsPosts.length);
  if (String(settingsPosts[0].options.accent).toLowerCase() !== '#123456') throw new Error('accent not posted');
  // 服务端基于已保存设置重算：仍在 stale（版式参数调整），但本地「刚刚调整」假因应已清除。
  if (E('rv-stale-note').hidden !== false) throw new Error('server stale note missing after first save');
  var afterChangeText = String(E('rv-stale-text').textContent);
  if (afterChangeText.indexOf('版式参数已调整') < 0) throw new Error('server stale reason missing: ' + afterChangeText);
  if (afterChangeText.indexOf('刚刚调整') >= 0) throw new Error('local stale reason lingered after save: ' + afterChangeText);
  if (E('rv-export').textContent !== '重新导出 PDF') throw new Error('export label after first save: ' + E('rv-export').textContent);

  // 2) 改回导出时的强调色：本地先显示 stale；设置保存后服务端返回 fresh，必须清掉 local stale 提示。
  E('rv-accent-hex').value = originalAccent;
  fire('rv-accent-hex', 'input');
  if (E('rv-stale-note').hidden !== false) throw new Error('local stale note not shown after reverting accent');
  flushTimers();
  await settle(200);
  if (settingsPosts.length !== 2) throw new Error('settings posts after revert: ' + settingsPosts.length);
  if (String(settingsPosts[1].options.accent).toLowerCase() !== originalAccent) throw new Error('revert accent not posted');
  if (E('rv-stale-note').hidden !== true) throw new Error('stale note still shown after settings returned to exported state');
  if (String(E('rv-stale-text').textContent || '') !== '') throw new Error('stale text not cleared');
  if (E('rv-export').textContent !== '导出 PDF') throw new Error('export label after revert: ' + E('rv-export').textContent);
  var link1 = String(E('rv-pdf-link').textContent);
  if (link1.indexOf('旧版') >= 0) throw new Error('pdf link still marked stale: ' + link1);
  if (link1.indexOf(pdfName) < 0) throw new Error('pdf link lost after revert: ' + link1);

  print('SETTINGS_STALE_PASS');
})().catch(function (err) {
  print('SETTINGS_STALE_FAIL ' + (err && err.message ? err.message : (err && err.stack ? err.stack : err)));
  throw err;
});
'''

class ReviewCase(unittest.TestCase):
    def setUp(self):
        self._old_base = jrv.BASE_DIR
        self.tmp = Path(tempfile.mkdtemp(prefix="jr-unit-"))
        (self.tmp / "data" / "jobs").mkdir(parents=True)
        (self.tmp / "data" / "resumes").mkdir(parents=True)
        (self.tmp / "data" / "reports").mkdir(parents=True)
        (self.tmp / "profile" / "resume_library").mkdir(parents=True)
        jrv.set_base_dir(self.tmp)
        self.job = {
            "id": JID,
            "title": "抖音运营主管",
            "company": "测试公司",
            "location": "上海",
            "status": "new",
            "score": 81,
            "tags": ["内容运营", "数据复盘"],
            "search_keywords": "抖音,千川",
        }
        self._write_json(self.tmp / "data" / "jobs" / (JID + ".json"), self.job)
        self.base_md = (
            "# 张三\n\n"
            "手机：13800138000 ｜ 邮箱：zhang@example.com\n\n"
            "## 核心优势\n\n"
            "- 5 年投放经验\n\n"
            "## 工作经历\n\n"
            "- 负责投放\n"
            "- 管理团队\n"
            "- 做日报\n\n"
            "## 专业技能\n\n"
            "抖音 千川\n"
        )
        self._write_json(self.tmp / "profile" / "resume_library" / "index.json", {"active_id": "res-test"})
        self._write_json(
            self.tmp / "profile" / "resume_library" / "res-test.json",
            {"id": "res-test", "name": "测试底稿", "online_md": self.base_md},
        )

    def tearDown(self):
        jrv.set_base_dir(self._old_base)
        shutil.rmtree(str(self.tmp), ignore_errors=True)

    @staticmethod
    def _write_json(path, payload):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _md(self):
        return (self.tmp / "data" / "resumes" / (JID + ".md")).read_text(encoding="utf-8")

    def _edit_md(self, text):
        (self.tmp / "data" / "resumes" / (JID + ".md")).write_text(text, encoding="utf-8")

    # ------------------------------------------------------------------ 版本
    def test_ensure_versions_first_run_uses_online_base_and_is_readonly(self):
        meta = jrv.ensure_versions(JID)
        base_vid = meta["base_vid"]
        self.assertEqual(base_vid, "v0001")
        self.assertEqual(meta["current_vid"], "")
        self.assertEqual(len(meta["versions"]), 1)
        self.assertEqual(meta["versions"][0]["source"], "base")
        # base 正文就是当前在线简历
        self.assertEqual(jrv._version_text(JID, meta["versions"][0]), jrv._normalize(self.base_md))
        # 没有定制简历时 ensure 不应造出 data/resumes/<id>.md
        self.assertFalse((self.tmp / "data" / "resumes" / (JID + ".md")).exists())
        diff = jrv.diff_changes(JID)
        self.assertEqual(diff["from_vid"], base_vid)
        self.assertEqual(diff["to_vid"], base_vid)
        self.assertFalse(diff["changed"])
        self.assertTrue(all(c["type"] == "same" for c in diff["changes"]))
        self.assertFalse(any(c["rejectable"] for c in diff["changes"]))
        self.assertFalse(diff["has_current"])

    def test_existing_custom_md_is_imported_as_current_version(self):
        custom = "# 张三\n\n## 工作经历\n\n- 已有定制内容 123\n"
        self._edit_md(custom)
        meta = jrv.ensure_versions(JID)
        self.assertEqual([v["source"] for v in meta["versions"]], ["base", "import"])
        self.assertEqual(meta["current_vid"], "v0002")
        self.assertEqual(jrv._version_text(JID, meta["versions"][1]), jrv._normalize(custom))
        diff = jrv.diff_changes(JID)
        self.assertTrue(diff["changed"])
        self.assertEqual(diff["to_vid"], "v0002")
        self.assertTrue(any(c["type"] in ("add", "del", "replace") for c in diff["changes"]))

    def test_base_falls_back_to_empty_without_online_resume_and_rejects_empty_save(self):
        (self.tmp / "profile" / "resume_library" / "res-test.json").unlink()
        (self.tmp / "profile" / "resume_library" / "index.json").unlink()
        meta = jrv.ensure_versions(JID)
        self.assertEqual(meta["base_vid"], "v0001")
        self.assertEqual(jrv._version_text(JID, meta["versions"][0]), "")
        self.assertEqual(meta["current_vid"], "")
        preview = jrv.preview(JID)
        self.assertIn('class="empty-doc"', preview)
        chk = jrv.check_resume(JID, text="")
        self.assertEqual(chk["score"], 0)
        with self.assertRaises(ReviewError):
            jrv.save_version(JID, "   \n ", "空")
        self.assertEqual(jrv.list_versions(JID)[0]["source"], "base")

    def test_base_falls_back_to_existing_md_when_no_online_resume(self):
        (self.tmp / "profile" / "resume_library" / "res-test.json").unlink()
        (self.tmp / "profile" / "resume_library" / "index.json").unlink()
        self._edit_md("# 只有最早的定制版\n\n- 一条 10%\n")
        meta = jrv.ensure_versions(JID)
        self.assertEqual([v["source"] for v in meta["versions"]], ["base"])
        self.assertEqual(meta["current_vid"], "v0001")
        self.assertEqual(jrv._version_text(JID, meta["versions"][0]), "# 只有最早的定制版\n\n- 一条 10%\n")

    def test_save_list_restore_and_same_text_reuse(self):
        jrv.ensure_versions(JID)
        new = self.base_md + "- 新增一条\n"
        rec = jrv.save_version(JID, new, "第一版", "manual", note="加一条")
        self.assertEqual(rec["id"], "v0002")
        self.assertEqual(rec["label"], "第一版")
        self.assertEqual(rec["note"], "加一条")
        self.assertEqual(rec["source"], "manual")
        self.assertTrue(rec["is_current"])
        self.assertEqual(self._md(), new)
        self.assertEqual(jrv.ensure_versions(JID)["current_vid"], "v0002")

        versions = jrv.list_versions(JID)
        self.assertEqual([v["id"] for v in versions], ["v0002", "v0001"])
        self.assertEqual(versions[1]["source"], "base")
        self.assertIn("preview", versions[0])

        # 完全相同的内容不重复建版本，只复用现有版本
        same = jrv.save_version(JID, new, "又保存", "manual")
        self.assertEqual(same["id"], "v0002")
        self.assertTrue(same["reused"])
        self.assertEqual(len(jrv.list_versions(JID)), 2)

        # 恢复基准：current 指回去、md 同步、历史不丢
        restored = jrv.restore_version(JID, "v0001")
        self.assertEqual(restored["id"], "v0001")
        self.assertTrue(restored["is_current"])
        self.assertEqual(self._md(), self.base_md)
        meta = jrv.ensure_versions(JID)
        self.assertEqual(meta["current_vid"], "v0001")
        self.assertEqual([v["id"] for v in meta["versions"]], ["v0001", "v0002"])
        self.assertFalse(jrv.diff_changes(JID)["changed"])
        self.assertTrue(all(not v["is_current"] for v in jrv.list_versions(JID) if v["id"] == "v0002"))

        with self.assertRaises(ReviewError):
            jrv.restore_version(JID, "v0099")
        with self.assertRaises(ReviewError):
            jrv.restore_version(JID, "../v0001")
        with self.assertRaises(ReviewError):
            jrv.diff_changes("bad id!")

    def test_external_md_change_is_detected_and_old_pointer_restored(self):
        jrv.ensure_versions(JID)
        jrv.save_version(JID, self.base_md + "- 版本二\n", "二版", "manual")
        # 外部直接改写 md（模拟 jobkit_ai 漏调 hook）：ensure 应留档
        self._edit_md(self.base_md + "- 外部改动\n")
        meta = jrv.ensure_versions(JID)
        self.assertEqual(meta["current_vid"], "v0003")
        self.assertEqual(meta["versions"][-1]["source"], "detected")
        self.assertEqual(jrv._version_text(JID, meta["versions"][-1]), self.base_md + "- 外部改动\n")
        # 外部改回某个历史版本：不新建版本，只移动 current
        self._edit_md(self.base_md + "- 版本二\n")
        meta = jrv.ensure_versions(JID)
        self.assertEqual(meta["current_vid"], "v0002")
        self.assertEqual(len(meta["versions"]), 3)
        # md 被清空：current 置空，历史保留，预览回退在线底稿
        self._edit_md("")
        meta = jrv.ensure_versions(JID)
        self.assertEqual(meta["current_vid"], "")
        self.assertEqual(len(meta["versions"]), 3)
        self.assertEqual(jrv.preview(JID), jrv.preview(JID, text=self.base_md))
        # 不应留下临时文件
        leftovers = [p.name for p in (self.tmp / "data" / "resume_workbench" / JID).glob(".*.tmp")]
        self.assertEqual(leftovers, [])

    def test_record_generation_before_after_and_migration(self):
        jrv.ensure_versions(JID)
        after1 = "# 张三\n\n## 工作经历\n\n- 新 AI 版本 30%\n"
        r1 = jrv.record_generation(JID, None, after1, "test-model-1")
        # 此前没有定制 md，before 为空是合法的；after 是 v0002（v0001 是在线基准）
        self.assertEqual(r1["before_vid"], "")
        self.assertEqual(r1["after_vid"], "v0002")
        meta = jrv.ensure_versions(JID)
        by_id = {v["id"]: v for v in meta["versions"]}
        self.assertEqual(by_id["v0002"]["source"], "ai")
        self.assertEqual(by_id["v0002"]["model"], "test-model-1")
        self.assertEqual(self._md(), after1)
        self.assertEqual(meta["current_vid"], "v0002")
        self.assertEqual(meta["generations"][-1]["before_vid"], "")
        self.assertEqual(meta["generations"][-1]["after_vid"], "v0002")

        # 第二次生成（写前调用，before=None）：before 指向上一版 AI 正文 v0002
        after2 = "# 张三\n\n## 工作经历\n\n- 第二个 AI 版本 50%\n"
        r2 = jrv.record_generation(JID, None, after2, "test-model-2")
        meta2 = jrv.ensure_versions(JID)
        by_id2 = {v["id"]: v for v in meta2["versions"]}
        self.assertEqual(r2["before_vid"], "v0002")
        self.assertEqual(r2["after_vid"], "v0003")
        self.assertEqual(by_id2["v0003"]["source"], "ai")
        self.assertEqual(by_id2["v0003"]["model"], "test-model-2")
        self.assertEqual(self._md(), after2)

        # 显式传入一段还没入库的 before：补存生成前快照（source=generation-before）
        before3 = "# 张三\n\n## 工作经历\n\n- 生成前第三版 70%\n"
        after3 = "# 张三\n\n## 工作经历\n\n- 第三个 AI 版本 80%\n"
        r3 = jrv.record_generation(JID, before3, after3, "test-model-3")
        meta3 = jrv.ensure_versions(JID)
        by_id3 = {v["id"]: v for v in meta3["versions"]}
        self.assertEqual(by_id3[r3["before_vid"]]["source"], "generation-before")
        self.assertEqual(jrv._version_text(JID, by_id3[r3["before_vid"]]), before3)
        self.assertEqual(by_id3[r3["after_vid"]]["source"], "ai")
        self.assertEqual(self._md(), after3)
        self.assertEqual(len(meta3["generations"]), 3)

        # 同文 after 再次记录：复用版本，不重复建文件
        n_before = len(meta3["versions"])
        r4 = jrv.record_generation(JID, after3, after3, "test-model-4")
        meta4 = jrv.ensure_versions(JID)
        self.assertEqual(r4["after_vid"], r3["after_vid"])
        self.assertEqual(len(meta4["versions"]), n_before)
        self.assertEqual(len(meta4["generations"]), 4)
        self.assertEqual(self._md(), after3)

        # 模拟"md 已被先覆盖成一段全新正文，再调用 record_generation(before=None)"：
        # ensure 会先记成 detected，record_generation 应复用该版本并把来源改标为 ai。
        after4 = "# 张三\n\n## 工作经历\n\n- 已经被覆盖的 AI 版本 90%\n"
        self._edit_md(after4)
        r5 = jrv.record_generation(JID, None, after4, "test-model-5")
        meta5 = jrv.ensure_versions(JID)
        by_id5 = {v["id"]: v for v in meta5["versions"]}
        self.assertEqual(r5["after_vid"], meta5["current_vid"])
        self.assertEqual(by_id5[r5["after_vid"]]["source"], "ai")
        self.assertEqual(by_id5[r5["after_vid"]]["model"], "test-model-5")
        self.assertEqual(r5["before_vid"], r5["after_vid"])
        self.assertEqual(meta5["generations"][-1]["before_vid"], r5["after_vid"])
        self.assertEqual(self._md(), after4)
        with self.assertRaises(ReviewError):
            jrv.record_generation(JID, "x", "", "m")

    # ------------------------------------------------------------------ diff
    def _custom_after(self):
        jrv.ensure_versions(JID)
        after = (
            "# 张三\n\n"
            "手机：13800138000 ｜ 邮箱：zhang@example.com\n\n"
            "## 核心优势\n\n"
            "- 6 年投放经验\n\n"
            "## 工作经历\n\n"
            "- 负责抖音投放\n"
            "- 管理团队\n"
            "- 做日报\n"
            "- 新增项目\n\n"
            "## 专业技能\n\n"
            "抖音 千川 SQL\n"
        )
        rec = jrv.save_version(JID, after, "AI 定制版", "ai")
        return rec["id"], after

    def test_diff_types_and_metadata(self):
        cur, _after = self._custom_after()
        d = jrv.diff_changes(JID)
        self.assertEqual(d["to_vid"], cur)
        self.assertEqual(d["from_vid"], "v0001")
        types = [c["type"] for c in d["changes"]]
        self.assertIn("same", types)
        self.assertIn("add", types)
        self.assertIn("replace", types)
        self.assertTrue(any("- 新增项目" in (c["new_text"] or c["text"]) for c in d["changes"] if c["type"] == "add"))
        self.assertTrue(any("负责抖音投放" in c["new_text"] for c in d["changes"] if c["type"] == "replace"))
        self.assertTrue(any("6 年投放经验" in c["new_text"] for c in d["changes"] if c["type"] == "replace"))
        # 未变块不可撤回，新增/替换可撤回，颜色字段/行号范围齐全
        for c in d["changes"]:
            for key in ("id", "type", "label", "text", "old_text", "new_text", "from", "to", "line_count", "rejectable"):
                self.assertIn(key, c)
            self.assertEqual(c["rejectable"], c["type"] != "same")
            self.assertLessEqual(c["from"]["start"], c["from"]["end"])
            self.assertLessEqual(c["to"]["start"], c["to"]["end"])
        self.assertTrue(d["changed"])
        self.assertEqual(d["stats"]["add"], 1)
        self.assertGreaterEqual(d["stats"]["replace"], 2)
        self.assertGreater(d["stats"]["same"], 0)
        # 相同版本对比没有改动
        same = jrv.diff_changes(JID, from_vid=cur, to_vid=cur)
        self.assertFalse(same["changed"])
        # 与当前版不同的比较不允许撤回
        non_current = jrv.diff_changes(JID, from_vid=cur, to_vid="v0001")
        self.assertTrue(all(not c["rejectable"] for c in non_current["changes"]))
        self.assertTrue(non_current["changed"])

    def test_multiple_rejects_restore_exact_base_and_ignore_index_drift(self):
        cur, after = self._custom_after()
        first = jrv.diff_changes(JID)
        add_ids = [c["id"] for c in first["changes"] if c["type"] == "add"]
        rep_ids = [c["id"] for c in first["changes"] if c["type"] == "replace"]
        self.assertEqual(len(add_ids), 1)
        self.assertEqual(len(rep_ids), 3)

        # 先撤回中间的新增行，再撤回它上方的替换块：行号会漂移，但应按最新 diff 找对内容
        r1 = jrv.reject_change(JID, add_ids[0])
        self.assertEqual(r1["reverted"]["type"], "add")
        self.assertNotIn("新增项目", self._md())
        self.assertEqual(r1["version"]["source"], "reject")
        self.assertNotEqual(r1["version"]["id"], cur)
        self.assertEqual(r1["current_vid"], r1["version"]["id"])
        self.assertEqual(r1["diff"]["to_vid"], r1["version"]["id"])
        self.assertFalse(any("- 新增项目" in (c["text"] or "") for c in r1["diff"]["changes"] if c["type"] != "same"))
        # change_id 随着 from/to 版本重算；旧 id 再用会明确报错，不会重复/错位修改
        with self.assertRaises(ReviewError):
            jrv.reject_change(JID, add_ids[0])

        title_re = next(c for c in r1["diff"]["changes"] if c["type"] == "replace" and "负责抖音投放" in c["new_text"])
        self.assertNotIn(title_re["id"], [x["id"] for x in first["changes"]])
        r2 = jrv.reject_change(JID, title_re["id"])
        self.assertIn("- 负责投放", self._md())
        self.assertNotIn("负责抖音投放", self._md())
        self.assertEqual(r2["current_vid"], r2["version"]["id"])

        third = jrv.diff_changes(JID)
        senior = next(c for c in third["changes"] if c["type"] == "replace" and "6 年投放经验" in c["new_text"])
        r3 = jrv.reject_change(JID, senior["id"])
        self.assertIn("- 管理团队", self._md())
        self.assertIn("- 5 年投放经验", self._md())
        self.assertNotIn("6 年投放经验", self._md())
        self.assertIn("SQL", self._md())

        fourth = jrv.diff_changes(JID)
        skill = next(c for c in fourth["changes"] if c["type"] == "replace" and "SQL" in c["new_text"])
        r4 = jrv.reject_change(JID, skill["id"])
        self.assertEqual(self._md(), self.base_md)
        self.assertFalse(r4["diff"]["changed"])
        self.assertEqual(r4["stats"]["changed"], 0)

        versions = jrv.list_versions(JID)
        self.assertEqual([v["id"] for v in versions], ["v0006", "v0005", "v0004", "v0003", "v0002", "v0001"])
        self.assertEqual(versions[0]["source"], "reject")
        self.assertEqual(versions[0]["id"], r4["current_vid"])
        self.assertFalse((self.tmp / "data" / "resumes" / (JID + ".pdf")).exists())
        # 保存了 AI 原版（v0002）→ 撤回 4 次后 v0006
        self.assertEqual(jrv._version_text(JID, jrv.ensure_versions(JID)["versions"][1]), jrv._normalize(after))

    def test_reject_delete_block_adds_base_line_back(self):
        jrv.ensure_versions(JID)
        after = self.base_md.replace("- 做日报\n", "")
        cur = jrv.save_version(JID, after, "删了一行", "manual")["id"]
        d = jrv.diff_changes(JID)
        del_blocks = [c for c in d["changes"] if c["type"] == "del"]
        self.assertEqual(len(del_blocks), 1)
        self.assertEqual(del_blocks[0]["old_text"], "- 做日报")
        self.assertTrue(del_blocks[0]["rejectable"])
        r = jrv.reject_change(JID, del_blocks[0]["id"])
        self.assertEqual(self._md(), self.base_md)
        self.assertFalse(r["diff"]["changed"])
        self.assertEqual(r["version"]["id"], "v0003")
        self.assertNotEqual(cur, "v0003")

    def test_reject_unknown_or_same_change_raises_and_leaves_text_unchanged(self):
        cur, _after = self._custom_after()
        before = self._md()
        n = len(jrv.list_versions(JID))
        with self.assertRaises(ReviewError):
            jrv.reject_change(JID, "c-doesnotexist")
        same_id = next(c["id"] for c in jrv.diff_changes(JID)["changes"] if c["type"] == "same")
        with self.assertRaises(ReviewError):
            jrv.reject_change(JID, same_id)
        self.assertEqual(self._md(), before)
        self.assertEqual(len(jrv.list_versions(JID)), n)
        self.assertEqual(jrv.ensure_versions(JID)["current_vid"], cur)

    def test_reject_on_large_generated_resume_does_not_misplace_edits(self):
        jrv.ensure_versions(JID)
        base_lines = ["# 张三", "", "## 工作经历"]
        for i in range(1, 41):
            base_lines.append("- 第%d条职责，覆盖投放与复盘" % i)
        base_lines += ["", "## 技能", "抖音 千川"]
        base = "\n".join(base_lines) + "\n"
        # 用这份大底稿同时替换在线基准
        self._write_json(
            self.tmp / "profile" / "resume_library" / "res-test.json",
            {"id": "res-test", "name": "大底稿", "online_md": base},
        )
        # 路径已被 ensure 过；直接重建这个临时工作台的工作台目录，不改真实 data
        shutil.rmtree(str(self.tmp / "data" / "resume_workbench" / JID), ignore_errors=True)
        jrv.ensure_versions(JID)
        edited = list(base_lines)
        edited[4] = "- 第1条职责，月消耗 30 万"        # 改一处靠前
        edited.insert(12, "- 新增：搭建 5 人小组")      # 中间插入一行
        edited[35] = "- 第30条职责，月消耗 80 万"       # 靠后修改（行号因插入已漂移）
        edited.append("- 新增：SQL 自动化报表")        # 末尾新增
        jrv.save_version(JID, "\n".join(edited) + "\n", "大改", "manual")
        for _i in range(6):
            d = jrv.diff_changes(JID)
            rejectable = [c for c in d["changes"] if c["rejectable"]]
            if not rejectable:
                break
            # 每次挑最靠后的可撤回块，验证位置重建
            target = rejectable[-1]
            jrv.reject_change(JID, target["id"])
        self.assertEqual(self._md(), base)
        self.assertFalse(jrv.diff_changes(JID)["changed"])

    # --------------------------------------------------------------- 版式 / 预览
    def test_preview_templates_options_and_escaping(self):
        jrv.ensure_versions(JID)
        jrv.save_version(JID, self.base_md, "当前", "manual")
        for tid in ("classic", "modern", "minimal", "editorial", "bold", "ats-clean"):
            html = jrv.preview(JID, tid, {"font_size": 11, "line_height": 1.7, "margin": 12})
            self.assertTrue(html.startswith("<!doctype html>"))
            self.assertIn('class="tpl-%s"' % tid, html)
            self.assertIn("<h1>张三</h1>", html)
            self.assertIn("font-size: 11pt", html)
            self.assertIn("line-height: 1.7", html)
            self.assertIn("padding: 12mm", html)
            self.assertIn("size: A4", html)
            # 只要正文，不带脚本与外部资源
            self.assertNotIn("<script", html.lower())
            self.assertNotIn("<link", html.lower())
            self.assertNotIn("http://", html)
            self.assertNotIn("https://", html)
        letter = jrv.preview(JID, "modern", {"page_size": "letter", "accent": "#AbC123"})
        self.assertIn("size: Letter", letter)
        self.assertIn("--accent: #abc123", letter)
        with self.assertRaises(ReviewError):
            jrv.preview(JID, "nope")
        # 没传选项时用默认；非法值夹取范围；accent 只接受 6 位 hex（防 CSS 注入）
        opts = jrv.normalize_options(
            {"font_size": 100, "line_height": 0.1, "margin": -5, "accent": "red;}</style><script>alert(1)</script>", "page_size": "A3"}
        )
        self.assertEqual(opts["font_size"], 12)
        self.assertEqual(opts["line_height"], 1.4)
        self.assertEqual(opts["margin"], 10)
        self.assertEqual(opts["accent"], jrv.DEFAULT_OPTIONS["accent"])
        self.assertEqual(opts["page_size"], "A4")
        low = jrv.normalize_options({"font_size": 1, "line_height": 3, "margin": 99})
        self.assertEqual((low["font_size"], low["line_height"], low["margin"]), (9, 1.9, 20))
        self.assertEqual(jrv.normalize_options({"font_size": "NaN"})["font_size"], jrv.DEFAULT_OPTIONS["font_size"])
        self.assertEqual(jrv.normalize_options({"accent": "#12345"})["accent"], jrv.DEFAULT_OPTIONS["accent"])

    def test_preview_escapes_script_img_and_javascript_links(self):
        jrv.ensure_versions(JID)
        hostile = (
            "# 张三 <script>alert(1)</script>\n\n"
            "<img src=x onerror=alert(2)>\n\n"
            "[点我](javascript:alert(3))\n\n"
            "[正常](https://example.com/a)\n"
        )
        jrv.save_version(JID, hostile, "恶意内容", "manual")
        html = jrv.preview(JID, "classic", {})
        low = html.lower()
        self.assertNotIn("<script", low)
        self.assertNotIn("<img", low)
        self.assertNotIn('href="javascript', low)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertIn("&lt;img src=x onerror=alert(2)&gt;", html)
        self.assertIn('href="https://example.com/a"', html)
        self.assertIn("点我", html)
        # 传入草稿预览不落盘、不改版本
        draft = jrv.preview(JID, "modern", {}, text="# 草稿 <b>x</b>")
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", draft)
        self.assertEqual(jrv._read_current_md(JID), hostile)
        # 草稿里的模板 class 不会被 title / accent 破坏
        self.assertEqual(draft.count('class="resume"'), 1)

    def test_settings_merge_and_keywords_explicit_empty(self):
        jrv.ensure_versions(JID)
        st0 = jrv.api_payload(JID)["state"]
        self.assertEqual(st0["settings"]["template"], "classic")
        self.assertIn("抖音", st0["settings"]["keywords"])  # 来自 tags/搜索词/标题
        self.assertIn("千川", st0["settings"]["keywords"])
        self.assertTrue(st0["settings"]["keywords_are_default"])
        jrv.save_settings(None, template="modern", options={"font_size": 11.5, "accent": "#112233"})
        jrv.save_settings(JID, template="minimal", options={"margin": 18})
        st1 = jrv.api_payload(JID)["state"]
        self.assertEqual(st1["settings"]["template"], "minimal")
        self.assertEqual(st1["settings"]["options"]["font_size"], 11.5)
        self.assertEqual(st1["settings"]["options"]["margin"], 18)
        self.assertEqual(st1["settings"]["options"]["accent"], "#112233")
        # 只存全局时另一个岗位继承全局
        other = "job-test002"
        self._write_json(self.tmp / "data" / "jobs" / (other + ".json"), {"id": other, "title": "千川投手"})
        st_other = jrv.api_payload(other)["state"]
        self.assertEqual(st_other["settings"]["template"], "modern")
        self.assertEqual(st_other["settings"]["options"]["margin"], 14)
        # 显式空关键词列表 != 回到默认
        jrv.save_settings(JID, keywords="")
        st2 = jrv.api_payload(JID)["state"]
        self.assertEqual(st2["settings"]["keywords"], [])
        self.assertFalse(st2["settings"]["keywords_are_default"])
        chk = jrv.check_resume(JID)
        kw = next(c for c in chk["checks"] if c["id"] == "keyword_coverage")
        self.assertEqual(kw["status"], "warn")
        self.assertIn("未提供关键词", kw["detail"])
        with self.assertRaises(ReviewError):
            jrv.save_settings(JID, template="nope")

    # ------------------------------------------------------------------ ATS
    def test_check_resume_well_formed_resume(self):
        jrv.save_version(JID, "# x")  # 先建好版本库以免 ensure 把在线简历当 current
        good = (
            "# 张三\n\n"
            "手机：13800138000 ｜ 邮箱：zhang@example.com\n\n"
            "## 核心优势\n\n"
            "- 8 年抖音运营经验，擅长投放与内容增长。\n\n"
            "## 工作经历\n\n"
            "### 某公司 · 抖音运营主管（2021.03 - 2024.06）\n\n"
            "- 负责千川投放，月消耗 300 万，ROI 从 1.2 提升到 2.3。\n"
            "- 搭建内容 SOP，粉丝从 10 万增长到 50 万。\n"
            "- 管理 6 人团队，完成 20+ 场直播。\n\n"
            "## 教育背景\n\n"
            "- 2015.09 - 2019.06 某大学 本科\n\n"
            "## 专业技能\n\n"
            "- 千川投放、抖音内容运营、Excel、SQL\n"
        )
        chk = jrv.check_resume(JID, text=good, template="ats-clean", keywords="抖音,千川,SQL")
        self.assertIsInstance(chk["score"], int)
        self.assertGreaterEqual(chk["score"], 85)
        self.assertLessEqual(chk["score"], 100)
        by = {c["id"]: c for c in chk["checks"]}
        for cid in ("layout", "ats_template", "contact_phone", "contact_email", "section_experience",
                    "section_education", "section_skills", "section_summary", "dates_present",
                    "dates_format", "length", "bullets", "quantified", "outcomes", "keyword_coverage"):
            self.assertIn(cid, by)
            self.assertIn(cid, {c["id"] for c in chk["checks"]})
            self.assertIn(by[cid]["status"], ("ok", "warn", "fail"))
            for k in ("id", "label", "status", "detail", "weight"):
                self.assertIn(k, by[cid])
        for cid in ("layout", "ats_template", "contact_phone", "contact_email", "section_experience",
                    "section_education", "section_skills", "section_summary", "dates_present", "dates_format"):
            self.assertEqual(by[cid]["status"], "ok", cid)
        self.assertEqual(chk["summary"]["bullets"], 6)  # 6 条 '-' bullet（含标题下的每条）
        self.assertEqual(chk["summary"]["quantified_bullets"], 5)
        self.assertEqual(chk["summary"]["date_count"], 4)
        self.assertEqual(chk["summary"]["keyword_hits"], 3)
        self.assertGreater(chk["summary"]["estimated_pages"], 0)
        self.assertIn("不是真实 ATS", chk["disclaimer"])
        self.assertEqual(chk["method"], "local-deterministic")
        self.assertEqual(chk["template"], "ats-clean")
        # 确定性：同样输入两次分数/检查完全一致
        again = jrv.check_resume(JID, text=good, template="ats-clean", keywords="抖音,千川,SQL")
        self.assertEqual(again["score"], chk["score"])
        self.assertEqual(again["checks"], chk["checks"])

    def test_check_resume_detects_missing_contact_table_and_empty(self):
        empty = jrv.check_resume(JID, text="", keywords=[])
        self.assertEqual(empty["score"], 0)
        self.assertEqual(len(empty["checks"]), 15)
        self.assertTrue(all(c["status"] == "fail" for c in empty["checks"]))
        self.assertIn("不是真实 ATS", empty["disclaimer"])
        self.assertTrue(empty["suggestions"])

        table = "| 姓名 | 张三 |\n|---|---|\n| 电话 | 13800138000 |\n\n## 工作经历\n\n- 负责运营\n\n## 技能\n\n抖音\n"
        chk = jrv.check_resume(JID, text=table, template="modern", keywords="")
        by = {c["id"]: c for c in chk["checks"]}
        self.assertEqual(by["layout"]["status"], "fail")
        self.assertEqual(by["ats_template"]["status"], "warn")
        self.assertEqual(by["contact_phone"]["status"], "ok")
        self.assertEqual(by["contact_email"]["status"], "fail")
        self.assertEqual(by["section_education"]["status"], "fail")
        self.assertEqual(by["section_experience"]["status"], "ok")
        self.assertEqual(by["dates_present"]["status"], "fail")
        self.assertEqual(by["keyword_coverage"]["status"], "warn")
        self.assertIn("未提供关键词", by["keyword_coverage"]["detail"])

        no_result = "\n".join(
            ["# 李四", "手机 13900139000", "邮箱 li@example.com", "## 工作经历"] + ["- 负责日常运营工作"] * 8
        ) + "\n## 技能\n抖音\n"
        c2 = jrv.check_resume(JID, text=no_result, template="classic", keywords="抖音,Python")
        b2 = {c["id"]: c for c in c2["checks"]}
        self.assertEqual(b2["bullets"]["status"], "ok")
        self.assertEqual(b2["quantified"]["status"], "fail")
        self.assertEqual(b2["outcomes"]["status"], "warn")
        self.assertIn("职责罗列", b2["outcomes"]["detail"])
        self.assertEqual(b2["keyword_coverage"]["status"], "warn")
        self.assertEqual(c2["summary"]["quantified_bullets"], 0)
        self.assertGreaterEqual(c2["score"], 0)
        self.assertLessEqual(c2["score"], 100)

    def test_check_resume_warns_when_too_long_and_date_format_mixed(self):
        lines = ["# 王五", "手机 13800138000", "邮箱 wang@example.com", "", "## 工作经历"]
        lines += ["- 负责投放并复盘，月消耗 30 万，ROI 提升 20%（2021.03 - 2022.06）"] * 140
        lines += ["", "## 教育背景", "- 2015年9月 - 2019年6月 某大学 本科", "## 技能", "抖音 千川"]
        chk = jrv.check_resume(JID, text="\n".join(lines), template="ats-clean", keywords="抖音,千川")
        by = {c["id"]: c for c in chk["checks"]}
        self.assertEqual(by["length"]["status"], "warn")
        self.assertIn("偏长", by["length"]["detail"])
        self.assertEqual(by["dates_format"]["status"], "warn")
        self.assertIn("混用", by["dates_format"]["detail"])
        self.assertGreater(chk["summary"]["estimated_pages"], 1.6)
        self.assertEqual(chk["summary"]["keyword_hits"], 2)

    def test_default_keywords_from_job_fields_and_report(self):
        (self.tmp / "data" / "reports" / (JID + ".md")).write_text(
            "# 岗位评估\n\n## 关键词\n\n抖音、本地生活、ROI\n\n## 其他\n\nSQL\n", encoding="utf-8"
        )
        kws = jrv._default_keywords(JID)
        for word in ("内容运营", "数据复盘", "抖音", "千川", "本地生活", "ROI"):
            self.assertIn(word, kws)
        self.assertNotIn("SQL", kws)  # 关键词段落之外的不抓
        self.assertEqual(len(kws), len({k.casefold() for k in kws}))
        chk = jrv.check_resume(JID, text="# 标题\n\n## 工作经历\n\n- 负责抖音和千川投放，ROI 2.1\n")
        by = {c["id"]: c for c in chk["checks"]}
        self.assertIn("命中", by["keyword_coverage"]["detail"])
        self.assertIn("未命中", by["keyword_coverage"]["detail"])
        self.assertEqual(chk["summary"]["keyword_total"], len(kws))

    # ------------------------------------------------------------------ PDF / API
    def test_export_pdf_uses_hook_and_maps_to_existing_file_url(self):
        jrv.ensure_versions(JID)
        with self.assertRaises(ReviewError):
            jrv.export_pdf(JID)
        jrv.save_version(JID, self.base_md + "- 新增 5%\n", "导出版", "manual")
        seen = {}

        def fake_chrome(html_path, pdf_path):
            seen["html"] = Path(html_path).read_text(encoding="utf-8")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n% fake test\n")

        orig = jrv._chrome_print_pdf
        jrv._chrome_print_pdf = fake_chrome
        try:
            path = jrv.export_pdf(JID, "modern", {"font_size": 11, "margin": 16})
        finally:
            jrv._chrome_print_pdf = orig
        pdf = self.tmp / "data" / "resumes" / (JID + ".pdf")
        self.assertEqual(Path(path).resolve(), pdf.resolve())
        self.assertEqual(pdf.read_bytes(), b"%PDF-1.4\n% fake test\n")
        self.assertIn("tpl-modern", seen["html"])
        self.assertIn("font-size: 11pt", seen["html"])
        self.assertIn("padding: 16mm", seen["html"])
        info = jrv.pdf_info(JID)
        self.assertTrue(info["exists"])
        self.assertTrue(info["url"].startswith("/api/file/%s/resume.pdf" % JID))
        self.assertEqual(info["name"], JID + ".pdf")
        self.assertEqual(jrv.api_payload(JID)["state"]["pdf"]["url"], info["url"])
        # 导出记得住模板设置
        self.assertEqual(jrv.api_payload(JID)["state"]["settings"]["template"], "modern")
        # 保存新版本后旧 PDF 保留（不删用户已导出的文件），但明确标为旧版
        jrv.save_version(JID, self.base_md + "- 新版\n", "之后改稿", "manual")
        self.assertTrue(pdf.exists())
        self.assertEqual(pdf.read_bytes(), b"%PDF-1.4\n% fake test\n")
        stale = jrv.pdf_info(JID)
        self.assertTrue(stale["exists"])
        self.assertTrue(stale["stale"])
        self.assertTrue(any("正文或版本已更新" in r for r in stale["stale_reasons"]))
        self.assertEqual(stale["exported_template"], "modern")
        self.assertEqual(stale["exported_template_name"], "现代清晰")
        self.assertTrue(stale["exported_at"])
        st_state = jrv.api_payload(JID)["state"]
        self.assertTrue(st_state["pdf"]["stale"])
        self.assertTrue(any("正文或版本已更新" in r for r in st_state["pdf"]["stale_reasons"]))
        self.assertEqual(st_state["pdf"]["url"], info["url"])
        # 重新导出后恢复为最新
        orig = jrv._chrome_print_pdf
        jrv._chrome_print_pdf = fake_chrome
        try:
            jrv.export_pdf(JID, "modern", {"font_size": 11, "margin": 16})
        finally:
            jrv._chrome_print_pdf = orig
        fresh = jrv.pdf_info(JID)
        self.assertFalse(fresh["stale"])
        self.assertEqual(fresh["stale_reasons"], [])
        self.assertEqual(jrv.api_payload(JID)["state"]["pdf"]["stale"], False)

    def test_export_pdf_failure_returns_review_error_and_leaves_no_partial_pdf(self):
        jrv.ensure_versions(JID)
        jrv.save_version(JID, self.base_md + "- x\n", "x", "manual")
        pdf = self.tmp / "data" / "resumes" / (JID + ".pdf")

        def boom(html_path, pdf_path):
            raise RuntimeError("没有找到 Google Chrome，无法导出 PDF")

        orig = jrv._chrome_print_pdf
        jrv._chrome_print_pdf = boom
        try:
            with self.assertRaises(ReviewError) as ctx:
                jrv.export_pdf(JID, "classic", {})
        finally:
            jrv._chrome_print_pdf = orig
        self.assertIn("PDF 导出失败", str(ctx.exception))
        self.assertIn("Chrome", str(ctx.exception))
        self.assertFalse(pdf.exists())
        leftovers = list((self.tmp / "data" / "resume_workbench" / JID).glob(".export-*"))
        self.assertEqual(leftovers, [])

    def test_pdf_sha256_detects_same_size_and_external_overwrite_and_legacy_sidecar(self):
        """PDF 指纹：同字节数不同内容、外部覆盖、旧 sidecar 缺指纹都必须判旧且不删文件。"""
        jrv.ensure_versions(JID)
        jrv.save_version(JID, self.base_md + "- 哈希校验\n", "哈希校验", "manual")
        pdf = self.tmp / "data" / "resumes" / (JID + ".pdf")
        original = b"%PDF-1.4\n% original-pdf-0001\n"
        tampered = b"%PDF-1.4\n% EXTERNAL-pdf-0001\n"
        self.assertEqual(len(original), len(tampered))
        self.assertNotEqual(original, tampered)

        def fake_chrome(html_path, pdf_path):
            Path(pdf_path).write_bytes(original)

        orig = jrv._chrome_print_pdf
        jrv._chrome_print_pdf = fake_chrome
        try:
            jrv.export_pdf(JID, "modern", {"font_size": 11, "margin": 16})
            meta = json.loads(jrv._pdf_meta_path(JID).read_text(encoding="utf-8"))
            self.assertEqual(meta["pdf_sha256"], hashlib.sha256(original).hexdigest())
            fresh = jrv.pdf_info(JID)
            self.assertTrue(fresh["exists"])
            self.assertFalse(fresh["stale"])
            self.assertFalse(fresh["source_unknown"])
            self.assertEqual(fresh["stale_reasons"], [])
            self.assertFalse(jrv.api_payload(JID)["state"]["pdf"]["stale"])

            # 同字节数、不同内容的外部覆盖：正文/模板/版式记录都对，但 PDF 指纹对不上。
            pdf.write_bytes(tampered)
            info = jrv.pdf_info(JID)
            self.assertTrue(info["exists"])
            self.assertTrue(info["stale"])
            self.assertTrue(info["source_unknown"])
            self.assertTrue(any("字节与导出记录不一致" in r and "来源未知" in r
                                for r in info["stale_reasons"]), info["stale_reasons"])
            self.assertEqual(pdf.read_bytes(), tampered)  # 不删、不改用户已有文件
            st_pdf = jrv.api_payload(JID)["state"]["pdf"]
            self.assertTrue(st_pdf["exists"])
            self.assertTrue(st_pdf["stale"])
            self.assertTrue(st_pdf["source_unknown"])

            # 换成长度不同的外部文件同样必须判旧，不会被大小唬住。
            pdf.write_bytes(b"%PDF-1.7\n% entirely different bytes, longer than original\n")
            info = jrv.pdf_info(JID)
            self.assertTrue(info["stale"])
            self.assertTrue(info["source_unknown"])

            # 恢复原字节后，指纹重新吻合，才允许标为最新。
            pdf.write_bytes(original)
            info = jrv.pdf_info(JID)
            self.assertFalse(info["stale"])
            self.assertFalse(info["source_unknown"])

            # 升级前的旧 sidecar（没有 pdf_sha256）：不知道 PDF 是否被外部改过 → 保守标来源未知。
            legacy = dict(meta)
            legacy.pop("pdf_sha256", None)
            jrv._pdf_meta_path(JID).write_text(
                json.dumps(legacy, ensure_ascii=False, indent=2), encoding="utf-8")
            info = jrv.pdf_info(JID)
            self.assertTrue(info["exists"])
            self.assertTrue(info["stale"])
            self.assertTrue(info["source_unknown"])
            self.assertTrue(any("没有 PDF 文件指纹" in r and "来源未知" in r
                                for r in info["stale_reasons"]), info["stale_reasons"])
            self.assertEqual(pdf.read_bytes(), original)
        finally:
            jrv._chrome_print_pdf = orig

    def test_pdf_sidecar_write_failure_keeps_file_but_never_reports_fresh(self):
        """sidecar 写失败：新 PDF 保留、旧记录不动，但每次校验都必须显示来源未知 / 旧版。"""
        jrv.ensure_versions(JID)
        jrv.save_version(JID, self.base_md + "- 写记录失败\n", "写记录失败", "manual")
        pdf = self.tmp / "data" / "resumes" / (JID + ".pdf")
        first = b"%PDF-1.4\n% first-ok-pdf\n"
        second = b"%PDF-1.4\n% second-no-sidecar\n"

        orig_chrome = jrv._chrome_print_pdf
        orig_atomic = jrv._atomic_json
        try:
            jrv._chrome_print_pdf = lambda html_path, pdf_path: Path(pdf_path).write_bytes(first)
            jrv.export_pdf(JID, "modern", {"font_size": 11, "margin": 16})
            self.assertFalse(jrv.pdf_info(JID)["stale"])
            meta_path = jrv._pdf_meta_path(JID)
            old_meta = meta_path.read_text(encoding="utf-8")

            def boom(path, payload):
                if Path(path) == meta_path:
                    raise OSError("simulated disk full while writing pdf sidecar")
                return orig_atomic(path, payload)

            jrv._atomic_json = boom
            # 重新导出：新 PDF 已写入，但 sidecar 写失败；旧 sidecar 留着，不能当最新。
            jrv._chrome_print_pdf = lambda html_path, pdf_path: Path(pdf_path).write_bytes(second)
            path = jrv.export_pdf(JID, "modern", {"font_size": 11, "margin": 16})
            self.assertEqual(Path(path).resolve(), pdf.resolve())
            self.assertEqual(pdf.read_bytes(), second)  # 已生成的新 PDF 保留
            self.assertEqual(meta_path.read_text(encoding="utf-8"), old_meta)  # 旧记录未被破坏
            info = jrv.pdf_info(JID)
            self.assertTrue(info["exists"])
            self.assertTrue(info["stale"])
            self.assertTrue(info["source_unknown"])
            self.assertTrue(any("字节与导出记录不一致" in r for r in info["stale_reasons"]),
                            info["stale_reasons"])
            self.assertEqual(pdf.read_bytes(), second)

            # 连旧 sidecar 都没有（写记录一直失败）：同样只能是来源未知，不能假 fresh。
            meta_path.unlink()
            jrv.export_pdf(JID, "modern", {"font_size": 11, "margin": 16})
            info = jrv.pdf_info(JID)
            self.assertTrue(info["exists"])
            self.assertTrue(info["stale"])
            self.assertTrue(info["source_unknown"])
            self.assertTrue(any("缺少导出时" in r for r in info["stale_reasons"]),
                            info["stale_reasons"])
            self.assertFalse(meta_path.exists())
            self.assertEqual(pdf.read_bytes(), second)
        finally:
            jrv._chrome_print_pdf = orig_chrome
            jrv._atomic_json = orig_atomic

    def test_pdf_is_kept_and_marked_stale_across_template_options_and_missing_sidecar(self):
        jrv.ensure_versions(JID)
        jrv.save_version(JID, self.base_md + "- 导出版\n", "导出版", "manual")
        pdf = self.tmp / "data" / "resumes" / (JID + ".pdf")

        def fake_chrome(html_path, pdf_path):
            Path(pdf_path).write_bytes(b"%PDF-1.4\n% stale test\n")

        orig = jrv._chrome_print_pdf
        jrv._chrome_print_pdf = fake_chrome
        try:
            jrv.export_pdf(JID, "modern", {"font_size": 11, "margin": 16})
            before = pdf.read_bytes()
            self.assertFalse(jrv.pdf_info(JID)["stale"])

            # 换模板：旧 PDF 不删，状态明说模板变了（换完立刻刷新页面也读得到）
            jrv.save_settings(JID, template="editorial")
            info = jrv.pdf_info(JID)
            self.assertTrue(info["exists"])
            self.assertTrue(info["stale"])
            self.assertEqual(pdf.read_bytes(), before)
            self.assertTrue(any("模板已更换" in r and "现代清晰" in r and "纸刊编辑" in r
                                for r in info["stale_reasons"]), info["stale_reasons"])
            self.assertEqual(info["exported_template"], "modern")
            self.assertEqual(info["exported_template_name"], "现代清晰")
            state = jrv._state(JID)
            self.assertTrue(state["pdf"]["exists"])
            self.assertTrue(state["pdf"]["stale"])
            self.assertTrue(any("模板已更换" in r for r in state["pdf"]["stale_reasons"]))
            self.assertEqual(state["settings"]["template"], "editorial")

            # 再改版式：仍标旧，并指出参数变化
            jrv.save_settings(JID, options={"font_size": 12})
            info = jrv.pdf_info(JID)
            self.assertTrue(any("版式参数已调整" in r for r in info["stale_reasons"]))
            self.assertTrue(any("模板已更换" in r for r in info["stale_reasons"]))

            # 恢复版本同样不会删除旧 PDF，只是重新标旧
            base_vid = jrv.ensure_versions(JID)["base_vid"]
            jrv.restore_version(JID, base_vid)
            info = jrv.pdf_info(JID)
            self.assertTrue(info["exists"])
            self.assertTrue(info["stale"])
            self.assertTrue(any("正文或版本已更新" in r for r in info["stale_reasons"]))

            # 重新导出当前模板/版式后恢复为最新
            jrv.export_pdf(JID, "editorial", {"font_size": 12, "margin": 16})
            info = jrv.pdf_info(JID)
            self.assertFalse(info["stale"])
            self.assertEqual(info["stale_reasons"], [])
            self.assertEqual(info["exported_template"], "editorial")
            self.assertEqual(info["exported_template_name"], "纸刊编辑")
            self.assertTrue(pdf.exists())

            # 没有导出记录的旧 PDF（升级前导出 / 被外部替换）：不删，也不当最新
            jrv._pdf_meta_path(JID).unlink()
            info = jrv.pdf_info(JID)
            self.assertTrue(info["exists"])
            self.assertTrue(info["stale"])
            self.assertTrue(any("缺少导出时" in r for r in info["stale_reasons"]), info["stale_reasons"])
            self.assertTrue(pdf.exists())
            state = jrv._state(JID)
            self.assertTrue(state["pdf"]["exists"])
            self.assertTrue(state["pdf"]["stale"])
            self.assertTrue(state["pdf"]["stale_reasons"])
        finally:
            jrv._chrome_print_pdf = orig

    def test_review_facts_api_distinguishes_supported_and_missing_evidence(self):
        # 还没有事实底稿：明确报告缺失，不伪造“已核对”或任何证据
        empty = jrv.api_dispatch("facts", body={"job": JID, "text": self.base_md})
        self.assertTrue(empty["ok"])
        self.assertEqual(empty["reason"], "facts_file_missing")
        self.assertIsNone(empty["check"])
        self.assertFalse(empty["ledger"]["ready"])
        self.assertFalse((self.tmp / "data" / "fact_ledger.json").exists())

        facts = (
            "# 事实底稿\n\n## 工作经历\n\n"
            "### 2020.01–2023.06 测试电商｜运营主管\n"
            "- 负责抖音店铺运营，带领 3 人团队。月 GMV 100 万，ROI 3.5。\n"
            "- 2022.03 起负责投放，月度消耗 20 万。\n"
        )
        facts_path = self.tmp / "profile" / "事实底稿.md"
        facts_path.write_text(facts, encoding="utf-8")
        lib = self.tmp / "profile" / "resume_library"
        resume_json = json.dumps({
            "name": "测试在线简历",
            "online_md": "# 张三\n\n- 负责抖音店铺运营，带领 3 人团队。月 GMV 100 万，ROI 3.5。\n",
        }, ensure_ascii=False)
        (lib / "res-r1.json").write_text(resume_json, encoding="utf-8")
        (lib / "index.json").write_text(json.dumps({"active_id": "res-r1"}), encoding="utf-8")

        # 未同步：只报告“账本未建立”，不偷偷写账本、不伪造 check
        unsynced = jrv.facts_check(JID, text="- 负责抖音店铺运营，带领 3 人团队。月 GMV 100 万，ROI 3.5。")
        self.assertFalse(unsynced["ledger"]["ready"])
        self.assertEqual(unsynced["reason"], "ledger_not_ready")
        self.assertIsNone(unsynced["check"])
        self.assertFalse((self.tmp / "data" / "fact_ledger.json").exists())

        draft = ("- 负责抖音店铺运营，带领 3 人团队。月 GMV 100 万，ROI 3.5。\n"
                 "- 年 GMV 3000 万，带领 50 人团队，ROI 18。\n")
        synced = jrv.api_dispatch("facts-sync", body={"job": JID, "text": draft})
        self.assertTrue(synced["ok"])
        self.assertTrue(synced["synced"])
        self.assertTrue(synced["ledger"]["ready"])
        ledger_path = self.tmp / "data" / "fact_ledger.json"
        self.assertTrue(ledger_path.exists())
        check = synced["check"]
        self.assertTrue(check["claims"])
        self.assertEqual(check["summary"]["total"], len(check["claims"]))
        by_text = {c["text"]: c for c in check["claims"]}
        # 真实找到的字面依据：带出处文件、行号与原文
        supported = [c for c in check["claims"] if c["status"] == "supported"]
        self.assertTrue(supported)
        for claim in supported:
            self.assertTrue(claim["evidence"])
            for ev in claim["evidence"]:
                self.assertIn("source_document", ev)
                self.assertIn("line_text", ev)
                self.assertTrue(ev["line_text"])
        self.assertIn("月 GMV 100 万", by_text)
        self.assertEqual(by_text["月 GMV 100 万"]["status"], "supported")
        self.assertTrue(any("事实底稿" in str(ev.get("source_document", "")) or "在线简历" in str(ev.get("source_document", ""))
                            for ev in by_text["月 GMV 100 万"]["evidence"]))
        # 找不到依据的数字如实标为未支持，并给出原因；不是系统伪造的依据
        self.assertIn("年 GMV 3000 万", by_text)
        self.assertEqual(by_text["年 GMV 3000 万"]["status"], "unsupported")
        self.assertTrue(by_text["年 GMV 3000 万"]["reason"])
        self.assertIn("没找到", by_text["年 GMV 3000 万"]["reason"])
        self.assertIn("带领 50 人团队", by_text)
        self.assertEqual(by_text["带领 50 人团队"]["status"], "unsupported")
        self.assertEqual(by_text["带领 50 人团队"]["evidence"], [])
        for claim in check["claims"]:
            self.assertIsInstance(claim["char_start"], int)
            self.assertIsInstance(claim["char_end"], int)
            self.assertGreater(claim["char_end"], claim["char_start"])
            self.assertTrue(claim["line"] >= 1)

        # 核对只读：岗位定制正文、事实底稿、在线简历都没被动过
        self.assertFalse((self.tmp / "data" / "resumes" / (JID + ".md")).exists())
        self.assertEqual(facts_path.read_text(encoding="utf-8"), facts)
        self.assertEqual((lib / "res-r1.json").read_text(encoding="utf-8"), resume_json)
        ledger_before = ledger_path.read_bytes()

        # 之后不带 sync 的 facts 调用按新草稿（未保存）实时核对，且不写账本
        edited = draft + "- 新增一条：GMV 9999 万。\n"
        live = jrv.api_dispatch("facts", body={"job": JID, "text": edited})
        self.assertTrue(live["ok"])
        self.assertFalse(live["synced"])
        live_texts = [c["text"] for c in live["check"]["claims"]]
        self.assertTrue(any("9999" in t for t in live_texts), live_texts)
        self.assertEqual(ledger_path.read_bytes(), ledger_before)
        self.assertFalse((self.tmp / "data" / "resumes" / (JID + ".md")).exists())
        self.assertEqual(facts_path.read_text(encoding="utf-8"), facts)

        # 空正文：明确说没有可核对句子，不报错
        blank = jrv.facts_check(JID, text="   \n")
        self.assertEqual(blank["reason"], "empty_text")
        self.assertIsNone(blank["check"])

    def test_api_payload_and_dispatch_flow(self):
        empty = jrv.api_payload()
        self.assertTrue(empty["ok"])
        self.assertEqual(empty["jobs"][0]["id"], JID)
        self.assertIsNone(empty["state"])
        state = jrv.api_payload(JID)["state"]
        self.assertFalse(state["has_custom_resume"])
        self.assertTrue(state["using_online_base"])
        self.assertIn("还没有定制简历", state["notice"])
        self.assertIn("<h1>张三</h1>", state["preview_html"])
        self.assertEqual(state["check"]["score"], jrv.check_resume(JID)["score"])
        self.assertEqual(len(state["templates"]), 6)
        self.assertEqual([t["id"] for t in state["templates"]],
                         ["classic", "modern", "minimal", "editorial", "bold", "ats-clean"])

        got = jrv.api_dispatch("get", query={"job": [JID]})
        self.assertEqual(got["state"]["job_id"], JID)
        saved = jrv.api_dispatch("save", body={"job": JID, "text": self.base_md + "- 新加一条\n", "note": "备注 x"})
        self.assertTrue(saved["ok"])
        vid = saved["result"]["id"]
        self.assertEqual(saved["result"]["note"], "备注 x")
        self.assertEqual(saved["state"]["current_vid"], vid)
        self.assertTrue(saved["state"]["has_custom_resume"])
        self.assertEqual(saved["state"]["text"], self.base_md + "- 新加一条\n")

        d = saved["state"]["diff"]
        add = next(c for c in d["changes"] if c["type"] == "add")
        rej = jrv.api_dispatch("reject", body={"job": JID, "change_id": add["id"]})
        self.assertTrue(rej["ok"])
        self.assertEqual(rej["result"]["diff"]["stats"]["changed"], 0)
        rest = jrv.api_dispatch("restore", body={"job": JID, "vid": vid})
        self.assertEqual(rest["state"]["current_vid"], vid)
        self.assertIn("- 新加一条", rest["state"]["text"])

        pv = jrv.api_dispatch("preview", body={"job": JID, "template": "minimal", "options": {"font_size": 9.5}, "text": "# 草稿"})
        self.assertIn("tpl-minimal", pv["html"])
        self.assertIn("<h1>草稿</h1>", pv["html"])
        ck = jrv.api_dispatch("check", body={"job": JID, "template": "ats-clean", "keywords": "抖音,缺失词"})
        self.assertIn("checks", ck["check"])
        st = jrv.api_dispatch("settings", body={"job": JID, "template": "modern", "keywords": ["抖音", "千川"]})
        self.assertEqual(st["state"]["settings"]["template"], "modern")
        self.assertEqual(st["state"]["settings"]["keywords"], ["抖音", "千川"])
        self.assertFalse(st["state"]["settings"]["keywords_are_default"])

        blocked = jrv.api_dispatch("preview", body={"job": JID, "template": "modern"}, query={})
        self.assertIn("tpl-modern", blocked["html"])
        with self.assertRaises(ReviewError):
            jrv.api_dispatch("nope", body={"job": JID})
        with self.assertRaises(ReviewError):
            jrv.api_dispatch("save", body={"job": "../x", "text": "abc"})

    def test_never_touches_real_data_dir_when_relocated(self):
        real = Path(jrv.__file__).resolve().parent / "data" / "resume_workbench"
        if real.exists():
            self.assertFalse((real / JID).exists(), "测试岗位目录不应出现在真实 data 中")
        jrv.ensure_versions(JID)
        vid = jrv.save_version(JID, self.base_md + "- 临时测试\n", "临时", "manual")["id"]
        self.assertTrue((self.tmp / "data" / "resume_workbench" / JID / (vid + ".md")).is_file())
        self.assertEqual(Path(jrv._versions_path(JID)).resolve().parent.parent.parent.parent, self.tmp.resolve())
        if real.exists():
            self.assertFalse((real / JID).exists(), "set_base_dir 之后不应写真实 data")

    # ------------------------------------------------------ 文案 / 预检面板
    def test_preflight_ui_uses_rule_counts_and_honest_copy(self):
        html = REVIEW_HTML.read_text(encoding="utf-8")
        js = REVIEW_JS.read_text(encoding="utf-8")
        css = REVIEW_CSS.read_text(encoding="utf-8")
        combined = html + "\n" + js + "\n" + css

        # 事实面板标题是核对性质，不再做“每句话都有出处”的绝对保证。
        self.assertIn("事实依据核对", html)
        self.assertNotIn("每句话，都有出处", combined)
        self.assertNotIn("把每一句，写到有出处", combined)

        # 预检面板不显示分数、等级、满分、权重或加权数字。
        self.assertNotIn("rv-score", combined)
        self.assertNotIn("rv-grade", combined)
        self.assertNotIn("满分", combined)
        self.assertNotIn("投递准备度", combined)
        self.assertNotIn("权重", combined)
        self.assertNotIn("data-band", combined)
        self.assertNotRegex(js, r"check\.score|check\.grade")

        # HTML 保留“检查数量 / 分类”的承载元素与清晰的免责声明。
        self.assertIn('id="rv-check-total"', html)
        self.assertIn('id="rv-check-counts"', html)
        self.assertIn("不是真实 ATS", html)
        self.assertIn("不能判断", html)
        self.assertIn("通过筛选", html)

        # 为兼容旧 API，后端仍返回 score / grade；只是新界面不消费它们。
        chk = jrv.check_resume(JID, text=self.base_md, template="classic")
        self.assertIsInstance(chk["score"], int)
        self.assertIn("grade", chk)
        self.assertTrue(chk["checks"])

    @unittest.skipUnless(JSC and REVIEW_JS.is_file(), "需要 macOS 自带 JavaScriptCore (jsc)")
    def test_check_panel_renders_rule_counts_not_score_or_readiness_grade(self):
        """真实 ui/review.js + 极简 DOM 桩：input score=97、grade=投递准备度较高，界面只呈现分类计数。"""
        state = jrv.api_payload(JID)["state"]
        listing = jrv.api_payload(None)
        check = state["check"]
        self.assertIsInstance(check["checks"], list)
        self.assertTrue(check["checks"])
        # 模拟真实后端仍会返回的字段（接口兼容）：高分 + “投递准备度较高”。
        check["score"] = 97
        check["grade"] = "投递准备度较高，仍有可补的细节"

        fixture = self.tmp / "check_fixture.json"
        self._write_json(fixture, {"list": listing, "state": state, "job_id": JID})
        harness = self.tmp / "check_harness.js"
        harness.write_text(_review_js_harness_prefix() + "\n" + CHECK_PANEL_MAIN, encoding="utf-8")
        proc = subprocess.run(
            [JSC, str(harness), "--", str(fixture), str(REVIEW_JS)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60,
        )
        output = "STDOUT:\n%s\nSTDERR:\n%s" % (proc.stdout, proc.stderr)
        self.assertNotIn("CHECK_PANEL_FAIL", proc.stdout, output)
        self.assertIn("CHECK_PANEL_PASS", proc.stdout, output)
        self.assertEqual(proc.returncode, 0, output)

    # ------------------------------------------------------------------ task-15：参考项事实 / PDF 哈希 / 设置 stale
    def _seed_reference_facts_fixture(self):
        """虚构事实底稿：「业务判断（面试口径，不写进简历）」的内容只能作参考，不能算普通有据。"""
        facts = (
            "# 事实底稿\n\n## 基本信息\n- 姓名：测试员\n\n## 工作经历\n\n"
            "### 2020.01–2023.06 测试电商｜运营主管\n"
            "- 负责抖音店铺运营，带领 3 人团队。月 GMV 100 万，ROI 3.5。\n\n"
            "## 业务判断（面试口径，不写进简历）\n"
            "- 保本 ROI = 1 ÷ 毛利率，投流前先算清保本线。\n"
            "- 薪资口径（不写进简历）：可接受 20K。\n"
        )
        (self.tmp / "profile" / "事实底稿.md").write_text(facts, encoding="utf-8")
        resume = (
            "# 测试员\n\n## 工作经历\n\n"
            "### 2020.01–2023.06 测试电商｜运营主管\n"
            "- 负责抖音店铺运营，带领 3 人团队。月 GMV 100 万，ROI 3.5。\n\n"
            "## 专业技能\n"
            "- 保本 ROI = 1 ÷ 毛利率，投流前先算清保本线。\n"
        )
        lib = self.tmp / "profile" / "resume_library"
        self._write_json(lib / "index.json", {"active_id": "r1"})
        self._write_json(lib / "r1.json", {"id": "r1", "name": "测试底稿", "online_md": resume})
        return (
            "- 负责抖音店铺运营，带领 3 人团队。月 GMV 100 万，ROI 3.5。\n"
            "- 保本 ROI = 1 ÷ 毛利率，投流前先算清保本线。\n"
            "- 薪资口径：可接受 20K。\n"
        )

    def _run_review_js_main(self, main, fixture):
        harness = self.tmp / "ui_harness.js"
        harness.write_text(_review_js_harness_prefix() + "\n" + main, encoding="utf-8")
        proc = subprocess.run(
            [JSC, str(harness), "--", str(fixture), str(REVIEW_JS)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60,
        )
        output = "STDOUT:\n%s\nSTDERR:\n%s" % (proc.stdout, proc.stderr)
        return proc, output

    def test_facts_api_keeps_warnings_and_splits_reference_claims_from_supported(self):
        draft = self._seed_reference_facts_fixture()
        jrv.ensure_versions(JID)
        jrv.save_version(JID, draft, "参考项核对", "manual")
        out = jrv.api_dispatch("facts-sync", body={"job": JID, "text": draft})
        self.assertTrue(out["ok"])
        stats = out["ledger"]["stats"]
        self.assertEqual(stats["usable"], 10)
        self.assertEqual(stats["usable_resume"], 9)
        self.assertEqual(stats["not_for_resume"], 1)
        check = out["check"]
        self.assertEqual(check["summary"], {
            "supported": 3, "partial": 0, "resume_only": 0, "reference": 4,
            "unverified": 0, "unsupported": 0, "total": 7,
        })
        by_text = {c["text"]: c for c in check["claims"]}
        for text in ("ROI 3.5", "保本 ROI = 1 ÷ 毛利率", "投流前先算清保本线", "薪资口径：可接受 20K"):
            c = by_text[text]
            self.assertEqual(c["status"], "reference", text)
            self.assertTrue(c["not_for_resume"], text)
            self.assertTrue(c["warnings"], text)
            self.assertTrue(any("不写进简历" in w and "请勿直接写进简历" in w for w in c["warnings"]),
                            (text, c["warnings"]))
            self.assertTrue(any(ev.get("resume_allowed") is False for ev in c["evidence"]), text)
        for text in ("负责抖音店铺运营", "带领 3 人团队", "月 GMV 100 万"):
            c = by_text[text]
            self.assertEqual(c["status"], "supported", text)
            self.assertFalse(c["not_for_resume"], text)
            self.assertEqual(c["warnings"], [], text)
            self.assertTrue(all(ev.get("resume_allowed") is not False for ev in c["evidence"]), text)
        # 共享依据：ROI 3.5 同时命中可写与不可写依据 → 仍不能算普通有据，两类依据都保留并标出。
        roi = by_text["ROI 3.5"]
        self.assertTrue(any(ev.get("resume_allowed") is True for ev in roi["evidence"]))
        self.assertTrue(any(ev.get("resume_allowed") is False for ev in roi["evidence"]))
        # 核对只读：事实底稿保持原样
        self.assertIn("业务判断（面试口径，不写进简历）",
                      (self.tmp / "profile" / "事实底稿.md").read_text(encoding="utf-8"))

    @unittest.skipUnless(JSC and REVIEW_JS.is_file(), "需要 macOS 自带 JavaScriptCore (jsc)")
    def test_facts_ui_marks_business_judgement_as_reference_not_supported(self):
        """真实 review.js：不写进简历的句子必须醒目警示、统计单列，不能显示成普通「有据」。"""
        draft = self._seed_reference_facts_fixture()
        jrv.ensure_versions(JID)
        jrv.save_version(JID, draft, "参考项核对", "manual")
        sync = jrv.api_dispatch("facts-sync", body={"job": JID, "text": draft})
        self.assertTrue(sync["ok"])
        facts = jrv.api_dispatch("facts", body={"job": JID, "text": draft})
        self.assertTrue(facts["ok"])
        self.assertIsNotNone(facts.get("check"), facts.get("reason"))
        state = jrv.api_payload(JID)["state"]
        listing = jrv.api_payload(None)
        fixture = self.tmp / "facts_ui_fixture.json"
        self._write_json(fixture, {"list": listing, "state": state, "job_id": JID, "facts": facts})
        proc, output = self._run_review_js_main(FACTS_REFERENCE_UI_MAIN, fixture)
        self.assertNotIn("FACTS_REFERENCE_FAIL", proc.stdout, output)
        self.assertIn("FACTS_REFERENCE_PASS", proc.stdout, output)
        self.assertEqual(proc.returncode, 0, output)

    @unittest.skipUnless(JSC and REVIEW_JS.is_file(), "需要 macOS 自带 JavaScriptCore (jsc)")
    def test_settings_save_recomputes_local_pdf_stale_note(self):
        """改版式后本地先提示 stale；设置保存后以服务端重算为准，改回原值必须清掉假 stale。"""
        jrv.ensure_versions(JID)
        jrv.save_version(JID, self.base_md + "- 设置 stale\n", "设置 stale", "manual")
        pdf = self.tmp / "data" / "resumes" / (JID + ".pdf")
        orig = jrv._chrome_print_pdf
        jrv._chrome_print_pdf = lambda html_path, pdf_path: Path(pdf_path).write_bytes(
            b"%PDF-1.4\n% settings stale\n")
        try:
            jrv.export_pdf(JID, "modern", {"font_size": 11, "margin": 16})
        finally:
            jrv._chrome_print_pdf = orig
        state0 = jrv.api_payload(JID)["state"]
        self.assertFalse(state0["pdf"]["stale"])
        self.assertFalse(state0["pdf"]["source_unknown"])
        original_accent = state0["settings"]["options"]["accent"]
        jrv.save_settings(JID, options={"accent": "#123456"})
        state_after_change = jrv.api_payload(JID)["state"]
        self.assertTrue(state_after_change["pdf"]["stale"])
        self.assertTrue(any("版式参数已调整" in r for r in state_after_change["pdf"]["stale_reasons"]))
        self.assertFalse(state_after_change["pdf"]["source_unknown"])
        jrv.save_settings(JID, options={"accent": original_accent})
        state_after_revert = jrv.api_payload(JID)["state"]
        self.assertFalse(state_after_revert["pdf"]["stale"])
        listing = jrv.api_payload(None)
        fixture = self.tmp / "settings_ui_fixture.json"
        self._write_json(fixture, {
            "list": listing, "state": state0, "job_id": JID,
            "state_after_change": state_after_change, "state_after_revert": state_after_revert,
        })
        proc, output = self._run_review_js_main(SETTINGS_PDF_STALE_UI_MAIN, fixture)
        self.assertNotIn("SETTINGS_STALE_FAIL", proc.stdout, output)
        self.assertIn("SETTINGS_STALE_PASS", proc.stdout, output)
        self.assertEqual(proc.returncode, 0, output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
