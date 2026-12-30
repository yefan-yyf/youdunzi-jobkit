# -*- coding: utf-8 -*-
"""简历导出的并发/回收站/备份恢复安全测试（task-23、task-25）。

全部使用 tempfile 临时目录里的虚构数据；不读写真实 profile/data，不联网，不启动正式服务。
用一个可阻塞的假 Chrome（threading.Event 闸门）把导出停在「无锁 Chrome」阶段，验证：
  * Chrome 被阻塞时，回收站/CRM 写、review 写、审阅读取都不被阻塞；
  * 导出期间岗位被回收（或回收后又恢复）、版本/正文/设置改变、备份恢复、外部/旧 CLI
    改写目标 PDF 或 sidecar，提交都会被取消且不覆盖旧 PDF / sidecar / 设置；
  * 并发导出不串稿、不覆盖较新文件；成功时模板/版式/记录一致；
  * 写盘失败回滚设置；Chrome 失败不改设置。
  * 已回收岗位在补建版本前即被拒绝；PDF 先写目标目录同卷临时文件 + fsync 再原子替换
    （模拟系统 TMP 跨卷 EXDEV）；回滚失败不谎称设置已保留。
运行：python3 -B -m unittest tests.test_review_export_race -v
"""
import errno
import hashlib
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit as jk  # noqa: E402
import jobkit_ops as jops  # noqa: E402
import jobkit_resume_review as jrv  # noqa: E402
import jobkit_trash as jtrash  # noqa: E402

JID = "jr-race-01"
JID2 = "jr-race-02"

BASE_MD = (
    "# 测试君\n\n"
    "手机：13800000000 ｜ 邮箱：race@example.invalid\n\n"
    "## 核心优势\n\n"
    "- 5 年内容运营经验（虚构测试数据）\n"
    "- 负责账号增长与投放复盘（虚构测试数据）\n\n"
    "## 工作经历\n\n"
    "- 在测试公司负责抖音账号运营（虚构测试数据）\n"
    "- 带 3 人小组完成周复盘（虚构测试数据）\n\n"
    "## 专业技能\n\n"
    "抖音 千川 数据分析\n"
)

OLD_PDF = b"%PDF-1.4\n% OLD BASELINE (fake, test only)\n"
NEW_PDF = b"%PDF-1.4\n% NEW EXPORT (fake, test only)\n"


def _job(jid, title):
    return {
        "id": jid,
        "title": title,
        "company": "并发测试公司（虚构）",
        "location": "上海",
        "salary": "20-30K",
        "source": "手动",
        "url": "https://example.invalid/race/" + jid,
        "jd": "虚构岗位：负责抖音短视频账号运营与投放复盘。",
        "status": "待评估",
        "score": None,
        "verdict": "",
        "tags": ["内容运营"],
        "notes": "",
        "posted_at": "",
        "rule_override": False,
        "first_seen_at": "2026-12-20T10:00:00+08:00",
        "last_seen_at": "2026-12-20T10:00:00+08:00",
        "created_at": "2026-12-20T10:00:00+08:00",
        "updated_at": "2026-12-20T10:00:00+08:00",
        "events": [],
    }


class ExportRaceBase(unittest.TestCase):
    """隔离的临时工作台：jrv / jk / jops 都指向同一个 tmp 根。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-export-race-")
        self.root = Path(self._tmp.name)
        self.base = self.root / "base"
        self.base.mkdir(parents=True)

        self._saved_base = jrv.BASE_DIR
        self._saved_jk = {n: getattr(jk, n) for n in (
            "DATA", "JOBS", "REPORTS", "RESUMES", "GREETINGS", "INTERVIEW",
            "SEARCH_DIR", "UI", "PROFILE", "TOKEN_FILE", "STORY_FILE", "KIND_DIR")}
        self._saved_ops_base = jops.BASE
        self._saved_epochs = dict(jops._RESTORE_EPOCH)
        self._old_chrome = jrv._chrome_print_pdf
        self._gates = []

        jk.DATA = self.base / "data"
        jk.JOBS = jk.DATA / "jobs"
        jk.REPORTS = jk.DATA / "reports"
        jk.RESUMES = jk.DATA / "resumes"
        jk.GREETINGS = jk.DATA / "greetings"
        jk.INTERVIEW = jk.DATA / "interview"
        jk.SEARCH_DIR = jk.DATA / "search"
        jk.UI = self.base / "ui"
        jk.PROFILE = self.base / "profile"
        jk.TOKEN_FILE = jk.DATA / ".capture_token"
        jk.STORY_FILE = jk.PROFILE / "stories.json"
        jk.KIND_DIR = {"report": jk.REPORTS, "resume": jk.RESUMES,
                       "greeting": jk.GREETINGS, "interview": jk.INTERVIEW}
        jk.ensure_dirs()
        jk.PROFILE.mkdir(parents=True, exist_ok=True)
        jops.BASE = self.base
        jtrash._EPOCHS.clear()
        jrv.set_base_dir(self.base)

        self._write_json(self.base / "data" / "jobs" / (JID + ".json"),
                         _job(JID, "测试岗位甲-导出并发"))
        self._write_json(self.base / "data" / "jobs" / (JID2 + ".json"),
                         _job(JID2, "测试岗位乙-导出并发"))
        self._write_json(self.base / "profile" / "resume_library" / "index.json",
                         {"active_id": "res-race"})
        self._write_json(
            self.base / "profile" / "resume_library" / "res-race.json",
            {"id": "res-race", "name": "并发测试底稿（虚构）", "online_md": BASE_MD},
        )
        for jid in (JID, JID2):
            jrv.ensure_versions(jid)
            jrv.save_version(jid, BASE_MD + "\n- 初始定制补充（%s）\n" % jid, "导出前版本", "manual")

    def tearDown(self):
        for ev in self._gates:
            try:
                ev.set()
            except Exception:
                pass
        jrv._chrome_print_pdf = self._old_chrome
        for n, v in self._saved_jk.items():
            setattr(jk, n, v)
        jops.BASE = self._saved_ops_base
        jops._RESTORE_EPOCH.clear()
        jops._RESTORE_EPOCH.update(self._saved_epochs)
        jtrash._EPOCHS.clear()
        jrv.set_base_dir(self._saved_base)
        self._tmp.cleanup()

    # ---------- 小工具 ----------
    @staticmethod
    def _write_json(path, payload):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _pdf_path(self, jid=JID):
        return self.base / "data" / "resumes" / (jid + ".pdf")

    def _meta_path(self, jid=JID):
        return self.base / "data" / "resume_workbench" / jid / "pdf_export.json"

    def _settings_path(self):
        return self.base / "data" / "resume_workbench" / "settings.json"

    def _snap(self):
        paths = {
            "pdf": self._pdf_path(),
            "meta": self._meta_path(),
            "settings": self._settings_path(),
            "md": self.base / "data" / "resumes" / (JID + ".md"),
            "versions": self.base / "data" / "resume_workbench" / JID / "versions.json",
        }
        return {k: (p.read_bytes() if p.exists() else None) for k, p in paths.items()}

    def _assert_kept(self, before, label):
        after = self._snap()
        for key in ("pdf", "meta", "settings"):
            self.assertEqual(after[key], before[key],
                             "%s：%s 被本次失败的导出改写了" % (label, key))

    def _baseline(self, payload=OLD_PDF, template="classic", options=None, jid=JID):
        """先做一次成功导出，得到旧 PDF / sidecar / 设置基线。"""
        def fake(html_path, pdf_path):
            Path(pdf_path).write_bytes(payload)

        jrv._chrome_print_pdf = fake
        return jrv.export_pdf(jid, template, options)

    def _sequence_chrome(self, payloads):
        """第 i 次 Chrome 调用会卡在 gates[i]：entered 置位 → 等 release → 写 payloads[i]。"""
        chrome = {
            "gates": [{"entered": threading.Event(), "release": threading.Event()}
                      for _ in payloads],
            "html_paths": [], "html": [], "payloads": list(payloads), "n": 0,
            "lock": threading.Lock(),
        }
        for g in chrome["gates"]:
            self._gates.append(g["release"])

        def fake(html_path, pdf_path):
            with chrome["lock"]:
                i = chrome["n"]
                chrome["n"] += 1
            hp = Path(html_path)
            chrome["html_paths"].append(hp)
            chrome["html"].append(hp.read_text(encoding="utf-8"))
            if i >= len(chrome["gates"]):
                raise RuntimeError("测试里出现了意料之外的额外 Chrome 调用")
            g = chrome["gates"][i]
            g["entered"].set()
            if not g["release"].wait(20):
                raise RuntimeError("测试闸门超时（导出线程没有被放行）")
            Path(pdf_path).write_bytes(chrome["payloads"][i])

        jrv._chrome_print_pdf = fake
        return chrome

    def _start_export(self, job_id=JID, **kwargs):
        box = {}

        def run():
            try:
                box["path"] = jrv.export_pdf(job_id, **kwargs)
            except BaseException as exc:  # noqa: BLE001 - 测试需要捕获任何异常
                box["error"] = exc

        t = threading.Thread(target=run, daemon=True, name="export-race-test")
        t.start()
        return t, box

    def _call_async(self, fn):
        box = {}

        def run():
            try:
                box["result"] = fn()
            except BaseException as exc:  # noqa: BLE001
                box["error"] = exc

        t = threading.Thread(target=run, daemon=True, name="race-helper")
        t.start()
        return t, box

    def _join(self, t, timeout=8.0, what="后台线程"):
        t.join(timeout)
        self.assertFalse(t.is_alive(),
                         "%s 在 %.0f 秒内没有结束（可能被导出锁阻塞或死锁）" % (what, timeout))

    def _assert_fast(self, t, box, timeout=3.0, what="操作"):
        t.join(timeout)
        if t.is_alive():
            self.fail("Chrome 被阻塞期间，%s 超过 %.0f 秒仍未返回（被导出的锁挡住了）"
                      % (what, timeout))
        self.assertNotIn("error", box, "%s 抛异常：%r" % (what, box.get("error")))

    def _await_gate(self, chrome, idx, timeout=8.0):
        self.assertTrue(
            chrome["gates"][idx]["entered"].wait(timeout),
            "导出 %d 未在 %.0f 秒内进入 Chrome 阶段（可能提前失败或仍在等锁）" % (idx, timeout),
        )
        self.assertGreater(len(chrome["html"]), idx,
                           "导出 %d 进入 Chrome 前没有捕获到 HTML" % idx)

    def _assert_error(self, box, *needles):
        self.assertIn("error", box, "本应失败的导出却成功了：%r" % (box.get("path"),))
        exc = box["error"]
        self.assertIsInstance(exc, jrv.ReviewError,
                              "应抛 ReviewError，实际：%r" % (exc,))
        msg = str(exc)
        if needles:
            self.assertTrue(any(n in msg for n in needles),
                            "错误信息 %r 不包含任何预期关键字 %r" % (msg, needles))
        return msg

    def _assert_temp_cleaned(self, chrome, idx):
        hp = chrome["html_paths"][idx]
        self.assertFalse(hp.exists(), "临时 HTML 未清理：%s" % hp)
        self.assertFalse(hp.parent.exists(), "临时目录未清理：%s" % hp.parent)


class ExportLockReleaseTests(ExportRaceBase):
    """Chrome 阶段不得持 T / R；成功时模板/版式/记录一致。"""

    def test_chrome_blocked_does_not_block_review_trash_or_crm_writes(self):
        chrome = self._sequence_chrome([NEW_PDF])
        t, box = self._start_export(template="modern", options={"font_size": 11})
        self._await_gate(chrome, 0)

        # 1) review 写（另一个岗位保存新版本）不应等导出的锁
        tw, wbox = self._call_async(
            lambda: jrv.save_version(JID2, BASE_MD + "\n- 并发补充\n", "并发保存", "manual"))
        self._assert_fast(tw, wbox, what="review 写（save_version）")
        self.assertTrue(isinstance(wbox.get("result"), dict))

        # 2) CRM / 岗位主文件写（走 _jobs_locked → jtrash.LOCK）不应被阻塞
        job = json.loads((self.base / "data" / "jobs" / (JID2 + ".json")).read_text(encoding="utf-8"))
        job["status"] = "已沟通"
        tc, cbox = self._call_async(lambda: jk.save_job(job))
        self._assert_fast(tc, cbox, what="CRM 岗位写（save_job）")

        # 3) 回收站操作（另一个岗位）不应被阻塞
        tt, tbox = self._call_async(lambda: jk.trash_job(JID2))
        self._assert_fast(tt, tbox, what="回收站（trash_job）")
        self.assertTrue(jtrash.is_trashed(self.base / "data" / "trash", JID2))

        # 放行 Chrome：涉及的是另一个岗位，本次导出应照常成功
        chrome["gates"][0]["release"].set()
        self._join(t)
        self.assertNotIn("error", box, "导出被无关岗位的写操作影响：%r" % (box.get("error"),))
        self.assertEqual(self._pdf_path().read_bytes(), NEW_PDF)
        self.assertEqual(jrv._effective_settings(JID)[0], "modern")

    def test_api_dispatch_export_releases_lock_during_chrome_and_returns_compatible_result(self):
        chrome = self._sequence_chrome([NEW_PDF])
        box = {}

        def run():
            try:
                box["res"] = jrv.api_dispatch("export", body={
                    "job": JID, "template": "modern",
                    "options": {"font_size": 11, "margin": 16},
                })
            except BaseException as exc:  # noqa: BLE001
                box["error"] = exc

        t = threading.Thread(target=run, daemon=True, name="api-export-test")
        t.start()
        self._await_gate(chrome, 0)

        # api_dispatch(export) 不能在 Chrome 期间整段持有 _LOCK：读状态 / 另一岗位保存都该立刻返回。
        tg, gbox = self._call_async(lambda: jrv.api_dispatch("get", query={"job": JID}))
        self._assert_fast(tg, gbox, what="api_dispatch(get) 审阅读取")
        self.assertTrue(gbox["result"].get("ok"))
        self.assertIn("state", gbox["result"])

        ts, sbox = self._call_async(lambda: jrv.api_dispatch(
            "save", body={"job": JID2, "text": BASE_MD + "\n- API 并发保存\n"}))
        self._assert_fast(ts, sbox, what="api_dispatch(save) 另一岗位审阅写")

        chrome["gates"][0]["release"].set()
        self._join(t)
        self.assertNotIn("error", box, "api_dispatch(export) 异常：%r" % (box.get("error"),))
        res = box["res"]
        self.assertTrue(res.get("ok"))
        result = res["result"]
        self.assertEqual(Path(result["path"]).resolve(), self._pdf_path().resolve())
        self.assertTrue(result["exists"])
        self.assertFalse(result["stale"])
        self.assertEqual(result["stale_reasons"], [])
        self.assertTrue(result["url"].startswith("/api/file/%s/resume.pdf" % JID))
        self.assertEqual(result["name"], JID + ".pdf")
        self.assertTrue(result["updated_at"])

        st = res["state"]
        self.assertFalse(st["pdf"]["stale"])
        self.assertEqual(st["settings"]["template"], "modern")
        self.assertEqual(st["pdf"]["exported_template"], "modern")

        # 成功时模板/版式与 sidecar、PDF 字节一致
        meta = json.loads(self._meta_path().read_text(encoding="utf-8"))
        self.assertEqual(meta["job_id"], JID)
        self.assertEqual(meta["template"], "modern")
        self.assertEqual(meta["template_name"], "现代清晰")
        self.assertEqual(meta["options"]["font_size"], 11.0)
        self.assertEqual(meta["options"]["margin"], 16.0)
        self.assertEqual(meta["pdf_bytes"], len(NEW_PDF))
        self.assertEqual(meta["pdf_sha256"], hashlib.sha256(NEW_PDF).hexdigest())
        self.assertEqual(self._pdf_path().read_bytes(), NEW_PDF)
        self.assertIn("tpl-modern", chrome["html"][0])
        self.assertIn("font-size: 11pt", chrome["html"][0])
        self.assertIn("padding: 16mm", chrome["html"][0])
        info = jrv.pdf_info(JID)
        self.assertTrue(info["exists"])
        self.assertFalse(info["stale"])
        self.assertFalse(info["source_unknown"])

    def test_direct_export_pdf_signature_and_return_unchanged(self):
        chrome = self._sequence_chrome([NEW_PDF])
        t, box = self._start_export()
        self._await_gate(chrome, 0)
        chrome["gates"][0]["release"].set()
        self._join(t)
        self.assertNotIn("error", box)
        self.assertIsInstance(box["path"], str)
        self.assertEqual(Path(box["path"]).resolve(), self._pdf_path().resolve())
        self.assertEqual(self._pdf_path().read_bytes(), NEW_PDF)


class ExportCommitGuardTests(ExportRaceBase):
    """提交前复核：任何不变量变化都取消导出并保留旧文件。"""

    def test_trash_is_checked_before_versions_are_built_during_export_prepare(self):
        """岗位已在回收站：导出准备在补建版本/工作目录之前就必须拒绝（同一 T 锁内）。

        构造「已在回收站、还没有任何版本索引/工作目录」的岗位：旧实现会在准备阶段
        先 ensure_versions 写出 versions.json，等于给已回收岗位重新建出可写状态。
        """
        jid = "jr-race-03"
        self._write_json(self.base / "data" / "jobs" / (jid + ".json"),
                         _job(jid, "测试岗位丙-已回收"))
        work = self.base / "data" / "resume_workbench" / jid
        self.assertFalse(work.exists())
        jk.trash_job(jid)
        self.assertTrue(jtrash.is_trashed(self.base / "data" / "trash", jid))
        with self.assertRaises(jrv.ReviewError) as cm:
            jrv.export_pdf(jid, "classic")
        msg = str(cm.exception)
        self.assertIn("回收站", msg)
        self.assertNotIn("还没有定制简历", msg,
                         "应在补建版本前就以「岗位在回收站」拒绝，而不是先建版本再报无简历")
        self.assertFalse(work.exists(),
                         "已回收岗位的导出准备不应补建 versions.json / 工作目录")
        self.assertFalse(self._pdf_path(jid).exists())
        self.assertFalse(self._meta_path(jid).exists())

    def test_trash_during_export_blocks_commit_and_keeps_old_files(self):
        self._baseline()
        before = self._snap()
        chrome = self._sequence_chrome([NEW_PDF])
        t, box = self._start_export(template="modern", options={"font_size": 11.5})
        self._await_gate(chrome, 0)

        tt, tbox = self._call_async(lambda: jk.trash_job(JID))
        self._assert_fast(tt, tbox, what="导出 Chrome 期间回收岗位")
        self.assertTrue(jtrash.is_trashed(self.base / "data" / "trash", JID))

        chrome["gates"][0]["release"].set()
        self._join(t)
        self._assert_error(box, "回收站")
        self._assert_kept(before, "导出期间岗位被回收后")
        self.assertTrue(self._pdf_path().exists(), "旧 PDF 不应被删除")
        self._assert_temp_cleaned(chrome, 0)
        # 用户在导出期间换到 modern 的意图不应被写进设置
        self.assertEqual(jrv._effective_settings(JID)[0], "classic")

    def test_trash_then_restore_during_export_blocks_commit(self):
        self._baseline()
        before = self._snap()
        chrome = self._sequence_chrome([NEW_PDF])
        t, box = self._start_export(template="modern", options={"font_size": 11.5})
        self._await_gate(chrome, 0)

        jk.trash_job(JID)
        jk.restore_job(JID)
        self.assertFalse(jtrash.is_trashed(self.base / "data" / "trash", JID))
        self.assertTrue((self.base / "data" / "jobs" / (JID + ".json")).exists())

        chrome["gates"][0]["release"].set()
        self._join(t)
        self._assert_error(box, "回收站", "恢复")
        self._assert_kept(before, "导出期间岗位被回收后又恢复")
        self._assert_temp_cleaned(chrome, 0)

    def test_version_change_during_export_blocks_commit(self):
        self._baseline()
        before = self._snap()
        chrome = self._sequence_chrome([NEW_PDF])
        t, box = self._start_export(template="modern", options={"font_size": 11.5})
        self._await_gate(chrome, 0)

        jrv.save_version(JID, BASE_MD + "\n- 导出期间新改的稿子\n", "并发改稿", "manual")

        chrome["gates"][0]["release"].set()
        self._join(t)
        self._assert_error(box, "版本", "正文")
        self._assert_kept(before, "导出期间版本/正文改变后")
        after = self._snap()
        self.assertNotEqual(after["md"], before["md"], "用户新保存的正文应保留")
        self.assertNotEqual(after["versions"], before["versions"], "用户新版本应保留")
        self._assert_temp_cleaned(chrome, 0)

    def test_restore_version_during_export_blocks_commit(self):
        self._baseline()
        before = self._snap()
        base_vid = jrv._read_meta(JID)["base_vid"]
        chrome = self._sequence_chrome([NEW_PDF])
        t, box = self._start_export(template="modern", options={"font_size": 11.5})
        self._await_gate(chrome, 0)

        jrv.restore_version(JID, base_vid)

        chrome["gates"][0]["release"].set()
        self._join(t)
        self._assert_error(box, "版本", "正文")
        self._assert_kept(before, "导出期间恢复旧版本后")
        self._assert_temp_cleaned(chrome, 0)

    def test_settings_change_during_export_blocks_commit_and_keeps_user_choice(self):
        self._baseline()
        before = self._snap()
        chrome = self._sequence_chrome([NEW_PDF])
        t, box = self._start_export(template="modern", options={"font_size": 11.5})
        self._await_gate(chrome, 0)

        jrv.save_settings(JID, template="bold", options={"font_size": 9.5})

        chrome["gates"][0]["release"].set()
        self._join(t)
        self._assert_error(box, "设置")
        after = self._snap()
        self.assertEqual(after["pdf"], before["pdf"], "旧 PDF 被覆盖了")
        self.assertEqual(after["meta"], before["meta"], "旧 sidecar 被覆盖了")
        self.assertNotEqual(after["settings"], before["settings"])
        tpl, opts, _k, _e = jrv._effective_settings(JID)
        self.assertEqual(tpl, "bold", "用户导出期间的新设置被旧导出覆盖了")
        self.assertEqual(opts["font_size"], 9.5)
        self._assert_temp_cleaned(chrome, 0)

    def test_backup_restore_during_export_blocks_commit(self):
        self._baseline()
        before = self._snap()

        src = self.root / "backup-src"
        self._write_json(src / "data" / "jobs" / "jr-other-01.json",
                         _job("jr-other-01", "备份里的其他岗位（虚构）"))
        (src / "profile").mkdir(parents=True, exist_ok=True)
        (src / "profile" / "事实底稿.md").write_text(
            "# 临时事实底稿（虚构，仅测试）\n", encoding="utf-8")
        zdata = jops.export_backup_zip(base=src)
        epoch0 = jops.restore_epoch(self.base)

        chrome = self._sequence_chrome([NEW_PDF])
        t, box = self._start_export(template="modern", options={"font_size": 11.5})
        self._await_gate(chrome, 0)

        res = jops.restore_backup_zip(zdata, mode="merge", base=self.base)
        self.assertTrue(res.get("ok"))
        self.assertEqual(jops.restore_epoch(self.base), epoch0 + 1)

        chrome["gates"][0]["release"].set()
        self._join(t)
        self._assert_error(box, "备份恢复")
        self._assert_kept(before, "导出期间发生备份恢复后")
        self._assert_temp_cleaned(chrome, 0)

    def test_target_created_during_export_blocks_old_export(self):
        # 起始时目标 PDF 与 sidecar 都不存在（初始指纹为 None/None）；Chrome 期间
        # 另一个进程/导出写出了较新的一对文件，本次旧导出不能再覆盖它。
        self.assertFalse(self._pdf_path().exists())
        self.assertFalse(self._meta_path().exists())
        chrome = self._sequence_chrome([NEW_PDF])
        t, box = self._start_export(template="modern", options={"font_size": 11.5})
        self._await_gate(chrome, 0)

        newer = b"%PDF-1.4\n% NEWER FILE FROM ANOTHER PROCESS\n"
        self._pdf_path().parent.mkdir(parents=True, exist_ok=True)
        self._pdf_path().write_bytes(newer)
        self._meta_path().parent.mkdir(parents=True, exist_ok=True)
        other_meta = {"schema": 1, "job_id": JID, "template": "classic", "pdf_bytes": len(newer)}
        self._meta_path().write_text(json.dumps(other_meta, ensure_ascii=False), encoding="utf-8")

        chrome["gates"][0]["release"].set()
        self._join(t)
        self._assert_error(box, "较新", "PDF")
        self.assertEqual(self._pdf_path().read_bytes(), newer, "新出现的 PDF 被旧导出覆盖了")
        self.assertEqual(json.loads(self._meta_path().read_text(encoding="utf-8")), other_meta)
        self.assertEqual(jrv._effective_settings(JID)[0], "classic")
        self._assert_temp_cleaned(chrome, 0)

    def test_external_pdf_overwrite_during_export_is_not_replaced_by_old_export(self):
        self._baseline()
        before = self._snap()
        chrome = self._sequence_chrome([NEW_PDF])
        t, box = self._start_export(template="modern", options={"font_size": 11.5})
        self._await_gate(chrome, 0)

        # 模拟旧 CLI / 外部工具在这期间直接覆盖了 PDF 字节
        external = b"%PDF-1.4\n% EXTERNAL / OLD CLI OVERWRITE\n"
        self._pdf_path().write_bytes(external)

        chrome["gates"][0]["release"].set()
        self._join(t)
        self._assert_error(box, "PDF", "较新", "外部")
        after = self._snap()
        self.assertEqual(after["pdf"], external, "外部写入的较新 PDF 被本次旧稿覆盖了")
        self.assertEqual(after["meta"], before["meta"], "sidecar 不应被旧导出改写")
        self.assertEqual(after["settings"], before["settings"], "设置不应被旧导出改写")
        self._assert_temp_cleaned(chrome, 0)

    def test_external_sidecar_change_during_export_blocks_commit(self):
        self._baseline()
        before = self._snap()
        chrome = self._sequence_chrome([NEW_PDF])
        t, box = self._start_export(template="modern", options={"font_size": 11.5})
        self._await_gate(chrome, 0)

        # 只改 sidecar（例如另一个导出器写了记录）
        meta = json.loads(self._meta_path().read_text(encoding="utf-8"))
        meta["exported_at"] = "2020-01-01T00:00:00+08:00"
        self._meta_path().write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        external_meta = self._snap()["meta"]

        chrome["gates"][0]["release"].set()
        self._join(t)
        self._assert_error(box, "PDF", "较新", "外部")
        after = self._snap()
        self.assertEqual(after["pdf"], before["pdf"], "旧 PDF 不应被改写")
        self.assertEqual(after["meta"], external_meta, "外部写入的 sidecar 不应被旧导出覆盖")
        self.assertEqual(after["settings"], before["settings"])
        self._assert_temp_cleaned(chrome, 0)

    def test_chrome_failure_or_empty_file_keeps_old_files_and_does_not_save_settings(self):
        self._baseline()
        before = self._snap()
        seen = {}

        def boom(html_path, pdf_path):
            p = Path(html_path)
            seen["html"] = p
            seen["text"] = p.read_text(encoding="utf-8")
            raise RuntimeError("模拟 Chrome 崩溃")

        jrv._chrome_print_pdf = boom
        with self.assertRaises(jrv.ReviewError) as cm:
            jrv.export_pdf(JID, "modern", {"font_size": 11.5})
        self.assertIn("PDF 导出失败", str(cm.exception))
        self._assert_kept(before, "Chrome 崩溃后")
        self.assertFalse(seen["html"].exists(), "Chrome 失败后临时 HTML 未清理")
        self.assertFalse(seen["html"].parent.exists(), "Chrome 失败后临时目录未清理")
        self.assertEqual(jrv._effective_settings(JID)[0], "classic",
                         "Chrome 失败不应提前写入用户选择的模板")

        def empty(html_path, pdf_path):
            p = Path(html_path)
            seen["html"] = p
            seen["text"] = p.read_text(encoding="utf-8")
            Path(pdf_path).write_bytes(b"")

        jrv._chrome_print_pdf = empty
        with self.assertRaises(jrv.ReviewError) as cm:
            jrv.export_pdf(JID, "modern", {"font_size": 11.5})
        self.assertIn("没有写出文件", str(cm.exception))
        self._assert_kept(before, "Chrome 写空文件后")
        self.assertFalse(seen["html"].exists(), "空文件失败后临时 HTML 未清理")
        self.assertFalse(seen["html"].parent.exists(), "空文件失败后临时目录未清理")
        self.assertEqual(jrv._effective_settings(JID)[0], "classic")

    def test_target_replace_failure_rolls_back_settings_and_keeps_old_files(self):
        self._baseline()
        before = self._snap()
        chrome = self._sequence_chrome([NEW_PDF])
        t, box = self._start_export(template="modern", options={"font_size": 11.5})
        self._await_gate(chrome, 0)

        target = self._pdf_path()
        real_replace = os.replace

        def flaky_replace(src, dst, *args, **kwargs):
            # macOS 上 /var 与 /private/var 可能因 BASE 被 resolve 而前缀不同
            if Path(dst).resolve() == target.resolve():
                raise OSError("模拟磁盘写入失败")
            return real_replace(src, dst, *args, **kwargs)

        with mock.patch.object(jrv.os, "replace", side_effect=flaky_replace):
            chrome["gates"][0]["release"].set()
            self._join(t)
        self.assertIn("error", box)
        self.assertIsInstance(box["error"], jrv.ReviewError)
        self.assertIn("写入导出文件", str(box["error"]))
        # 设置已经在提交阶段写入过，但 PDF 替换失败必须回滚到准备时的快照
        self._assert_kept(before, "替换 PDF 失败并回滚设置后")
        self.assertEqual(jrv._effective_settings(JID)[0], "classic")
        self._assert_temp_cleaned(chrome, 0)

    def test_settings_rollback_failure_is_reported_honestly(self):
        """PDF replace 失败后若设置回滚也失败，错误文案不得谎称「设置已保留」。

        第一次写 settings（提交阶段 save_settings）成功，随后替换 PDF 失败、回滚 settings
        的 replace 也失败：旧 PDF 保住了，但设置停留在 modern，文案必须明确说回滚失败。
        """
        self._baseline()
        target = self._pdf_path()
        settings_path = self._settings_path()
        real_replace = os.replace
        calls = {"settings": 0}

        def replace_fails_for_target_and_settings(src, dst, *args, **kwargs):
            dp = Path(dst).resolve()
            if dp == target.resolve():
                raise OSError("模拟磁盘写入失败")
            if dp == settings_path.resolve():
                calls["settings"] += 1
                if calls["settings"] >= 2:  # 第 1 次是 save_settings，之后是回滚
                    raise OSError("模拟回滚写入失败")
            return real_replace(src, dst, *args, **kwargs)

        with mock.patch.object(jrv.os, "replace",
                               side_effect=replace_fails_for_target_and_settings):
            with self.assertRaises(jrv.ReviewError) as cm:
                jrv.export_pdf(JID, "modern", {"font_size": 11.5})
        msg = str(cm.exception)
        self.assertIn("写入导出文件", msg)
        self.assertIn("回滚失败", msg)
        self.assertIn("旧 PDF 已保留", msg)
        self.assertNotIn("旧 PDF 与设置已保留", msg,
                         "设置回滚失败时错误文案不能声称设置已保留")
        self.assertEqual(target.read_bytes(), OLD_PDF, "旧 PDF 必须保留")
        # 回滚失败是事实：设置停留在提交阶段写入的 modern。
        self.assertEqual(jrv._effective_settings(JID)[0], "modern")
        self.assertEqual(list(target.parent.glob("." + target.name + ".export-*")), [],
                         "失败后目标目录内不应残留 staged 临时文件")

    def test_export_stages_in_target_dir_and_fsyncs_before_replace(self):
        """跨卷安全：PDF 字节先写入目标目录内的同卷临时文件并 fsync，再 os.replace 到位；
        不直接 rename 系统 TMP 里的 PDF（可能 EXDEV），也不用 shutil.move（非原子）。"""
        self._baseline()
        jrv._chrome_print_pdf = lambda html_path, pdf_path: Path(pdf_path).write_bytes(NEW_PDF)
        target = self._pdf_path()
        real_replace = os.replace
        real_fsync = os.fsync
        events = []
        fsync_inos = []
        target_replace = {}

        def spy_replace(src, dst, *args, **kwargs):
            sp = Path(src)
            if Path(dst).resolve() == target.resolve():
                target_replace["src"] = sp
                try:
                    target_replace["ino"] = sp.stat().st_ino
                except OSError:
                    target_replace["ino"] = None
            events.append(("replace", sp))
            return real_replace(src, dst, *args, **kwargs)

        def spy_fsync(fd):
            try:
                fsync_inos.append(os.fstat(fd).st_ino)
            except OSError:
                pass
            events.append(("fsync", fd))
            return real_fsync(fd)

        with mock.patch.object(jrv.os, "replace", side_effect=spy_replace), \
                mock.patch.object(jrv.os, "fsync", side_effect=spy_fsync):
            out = jrv.export_pdf(JID, "modern", {"font_size": 11.5})

        self.assertEqual(Path(out).resolve(), target.resolve())
        src = target_replace.get("src")
        self.assertIsNotNone(src, "没有观察到对目标 PDF 的提交替换")
        self.assertEqual(src.resolve().parent, target.resolve().parent,
                         "PDF 临时文件必须与目标同目录（同卷）")
        self.assertNotEqual(src.resolve(), target.resolve())
        self.assertNotEqual(src.resolve().parent, Path(tempfile.gettempdir()).resolve(),
                            "不能把系统 TMP 里的 PDF 直接 replace 到目标（跨卷会 EXDEV）")
        self.assertIn(target_replace.get("ino"), fsync_inos,
                      "替换目标之前，目标目录内的临时文件必须先 fsync")
        self.assertIn(b"NEW EXPORT", target.read_bytes(), "最终 PDF 应为本次导出的新内容")
        self.assertEqual(list(target.parent.glob("." + target.name + ".export-*")), [],
                         "成功后目标目录内不应残留 staged 临时文件")

    def test_export_succeeds_when_system_temp_and_target_are_different_volumes(self):
        """模拟跨卷：任何把系统 TMP 里的 .pdf 直接 replace 到目标的尝试都抛 EXDEV。
        本实现先在目标目录 staging 再同卷 replace，导出仍然成功且内容正确。"""
        self._baseline()
        jrv._chrome_print_pdf = lambda html_path, pdf_path: Path(pdf_path).write_bytes(NEW_PDF)
        target = self._pdf_path()
        real_replace = os.replace
        foreign_attempts = []

        def exdev_for_foreign_pdf(src, dst, *args, **kwargs):
            sp = Path(src)
            is_pdf_artifact = sp.name.endswith(".pdf") or (".pdf." in sp.name)
            if is_pdf_artifact and sp.parent.resolve() != target.parent.resolve():
                foreign_attempts.append(sp)
                raise OSError(errno.EXDEV, "Invalid cross-device link")
            return real_replace(src, dst, *args, **kwargs)

        with mock.patch.object(jrv.os, "replace", side_effect=exdev_for_foreign_pdf):
            out = jrv.export_pdf(JID, "modern", {"font_size": 11.5})
        self.assertEqual(Path(out).resolve(), target.resolve())
        self.assertEqual(foreign_attempts, [],
                         "不应拿系统 TMP 里的 PDF 直接 replace 到目标（跨卷会 EXDEV）")
        self.assertIn(b"NEW EXPORT", target.read_bytes())
        self.assertFalse(jrv.pdf_info(JID)["stale"])
        self.assertEqual(list(target.parent.glob("." + target.name + ".export-*")), [])

    def test_target_dir_staging_failure_keeps_old_pdf_and_settings(self):
        """目标目录内建同卷临时文件失败（如权限/磁盘满）：旧 PDF 与设置都不变，
        不进入保存设置/替换阶段，也不留半成品。"""
        self._baseline()
        before = self._snap()
        target = self._pdf_path()
        real_mkstemp = tempfile.mkstemp

        def fail_on_target_dir(*args, **kwargs):
            d = kwargs.get("dir")
            if d is None and len(args) >= 4:
                d = args[3]
            if d is not None and Path(d).resolve() == target.parent.resolve():
                raise OSError("模拟同卷临时文件创建失败")
            return real_mkstemp(*args, **kwargs)

        with mock.patch.object(jrv.tempfile, "mkstemp", side_effect=fail_on_target_dir):
            with self.assertRaises(jrv.ReviewError) as cm:
                jrv.export_pdf(JID, "modern", {"font_size": 11.5})
        msg = str(cm.exception)
        self.assertIn("写入导出文件", msg)
        self.assertIn("旧 PDF 与设置已保留", msg)
        self.assertNotIn("回滚失败", msg)
        self._assert_kept(before, "同卷临时文件创建失败后")
        self.assertEqual(jrv._effective_settings(JID)[0], "classic",
                         "staging 失败时不应提前保存用户选择的模板")
        self.assertEqual(list(target.parent.glob("." + target.name + ".export-*")), [])

    def test_target_changed_while_staging_blocks_commit_and_cleans_staged_file(self):
        """目标指纹不只在 Chrome 前查：同卷 staging 写完后、设置写入前还要再核一次。
        若此时目标被外部覆盖，旧导出中止，不覆盖较新文件、不保存设置、清理 staged 文件。"""
        self._baseline()
        before = self._snap()
        target = self._pdf_path()
        real_stage = jrv._stage_export_pdf
        newer = b"%PDF-1.4\n% EXTERNAL OVERWRITE DURING STAGING (fake)\n"
        seen = {}

        def stage_then_overwrite(pdf_target, pdf_bytes):
            staged = real_stage(pdf_target, pdf_bytes)
            seen["path"] = staged
            target.write_bytes(newer)
            return staged

        with mock.patch.object(jrv, "_stage_export_pdf", side_effect=stage_then_overwrite):
            with self.assertRaises(jrv.ReviewError) as cm:
                jrv.export_pdf(JID, "modern", {"font_size": 11.5})
        self.assertIn("较新", str(cm.exception))
        self.assertEqual(target.read_bytes(), newer,
                         "staging 期间外部写入的较新 PDF 被旧稿覆盖了")
        after = self._snap()
        self.assertEqual(after["meta"], before["meta"])
        self.assertEqual(after["settings"], before["settings"],
                         "staging 后复核失败不应保存模板/版式设置")
        self.assertEqual(jrv._effective_settings(JID)[0], "classic")
        self.assertFalse(seen["path"].exists(),
                         "复核失败后目标目录内的 staged 临时文件未清理")


class ExportConcurrencyTests(ExportRaceBase):
    """并发导出：各自临时文件独立、不串稿、不覆盖较新文件。"""

    def _run_two_same_job(self, release_order):
        """release_order=2 → 后启动的 E2 先提交；=1 → 先启动的 E1 先提交。"""
        self._baseline()
        payload1 = b"%PDF-1.4\n% E1 MODERN\n"
        payload2 = b"%PDF-1.4\n% E2 EDITORIAL\n"
        chrome = self._sequence_chrome([payload1, payload2])
        t1, b1 = self._start_export(template="modern", options={"font_size": 11})
        self._await_gate(chrome, 0)
        t2, b2 = self._start_export(template="editorial", options={"font_size": 10.5, "margin": 18})
        self._await_gate(chrome, 1)

        # 每次导出用各自唯一的临时 HTML/PDF，不能共用 export.html
        p1, p2 = chrome["html_paths"]
        self.assertNotEqual(p1, p2, "两个并发导出复用了同一个临时 HTML 路径")
        self.assertNotEqual(p1.parent, p2.parent, "两个并发导出复用了同一个临时目录")
        self.assertNotEqual(chrome["html"][0], chrome["html"][1])
        self.assertIn("tpl-modern", chrome["html"][0])
        self.assertIn("tpl-editorial", chrome["html"][1])

        if release_order == 2:
            chrome["gates"][1]["release"].set()
            self._join(t2)
            self.assertNotIn("error", b2, "先放行的 E2 应成功：%r" % (b2.get("error"),))
            self.assertEqual(self._pdf_path().read_bytes(), payload2)
            chrome["gates"][0]["release"].set()
            self._join(t1)
            self._assert_error(b1, "设置", "版本", "PDF", "较新")
            winner_payload, winner_tpl, winner_name = payload2, "editorial", "纸刊编辑"
            self.assertEqual(b1.get("error").__class__, jrv.ReviewError)
        else:
            chrome["gates"][0]["release"].set()
            self._join(t1)
            self.assertNotIn("error", b1, "先放行的 E1 应成功：%r" % (b1.get("error"),))
            self.assertEqual(self._pdf_path().read_bytes(), payload1)
            chrome["gates"][1]["release"].set()
            self._join(t2)
            self._assert_error(b2, "设置", "版本", "PDF", "较新")
            winner_payload, winner_tpl, winner_name = payload1, "modern", "现代清晰"

        # 最终成品必须整体属于胜者，模板/记录/设置/字节不串
        after = self._snap()
        self.assertEqual(after["pdf"], winner_payload)
        meta = json.loads(after["meta"].decode("utf-8"))
        self.assertEqual(meta["template"], winner_tpl)
        self.assertEqual(meta["template_name"], winner_name)
        self.assertEqual(meta["pdf_sha256"], hashlib.sha256(winner_payload).hexdigest())
        self.assertEqual(meta["pdf_bytes"], len(winner_payload))
        tpl, _opts, _k, _e = jrv._effective_settings(JID)
        self.assertEqual(tpl, winner_tpl)
        info = jrv.pdf_info(JID)
        self.assertFalse(info["stale"], "胜出导出的记录应能通过一致性校验：%r" % info["stale_reasons"])
        for idx in (0, 1):
            self._assert_temp_cleaned(chrome, idx)

    def test_concurrent_same_job_exports_later_commit_wins(self):
        self._run_two_same_job(release_order=2)

    def test_concurrent_same_job_exports_earlier_commit_wins(self):
        self._run_two_same_job(release_order=1)

    def test_concurrent_exports_of_different_jobs_do_not_cross(self):
        payload_a = b"%PDF-1.4\n% JOB-A EXPORT\n"
        payload_b = b"%PDF-1.4\n% JOB-B EXPORT\n"
        chrome = self._sequence_chrome([payload_a, payload_b])
        t1, b1 = self._start_export(JID, template="classic")
        self._await_gate(chrome, 0)
        t2, b2 = self._start_export(JID2, template="bold", options={"font_size": 11.5})
        self._await_gate(chrome, 1)
        self.assertNotEqual(chrome["html_paths"][0], chrome["html_paths"][1])
        self.assertNotEqual(chrome["html_paths"][0].parent, chrome["html_paths"][1].parent)
        self.assertIn("测试岗位甲-导出并发", chrome["html"][0])
        self.assertIn("测试岗位乙-导出并发", chrome["html"][1])
        self.assertIn("tpl-bold", chrome["html"][1])

        chrome["gates"][0]["release"].set()
        chrome["gates"][1]["release"].set()
        self._join(t1)
        self._join(t2)
        self.assertNotIn("error", b1, "岗位甲并发导出失败：%r" % (b1.get("error"),))
        self.assertNotIn("error", b2, "岗位乙并发导出失败：%r" % (b2.get("error"),))

        self.assertEqual(self._pdf_path(JID).read_bytes(), payload_a)
        self.assertEqual(self._pdf_path(JID2).read_bytes(), payload_b)
        meta_a = json.loads(self._meta_path(JID).read_text(encoding="utf-8"))
        meta_b = json.loads(self._meta_path(JID2).read_text(encoding="utf-8"))
        self.assertEqual(meta_a["job_id"], JID)
        self.assertEqual(meta_a["template"], "classic")
        self.assertEqual(meta_b["job_id"], JID2)
        self.assertEqual(meta_b["template"], "bold")
        self.assertEqual(meta_b["pdf_sha256"], hashlib.sha256(payload_b).hexdigest())
        self.assertEqual(jrv._effective_settings(JID)[0], "classic")
        self.assertEqual(jrv._effective_settings(JID2)[0], "bold")
        self.assertFalse(jrv.pdf_info(JID)["stale"])
        self.assertFalse(jrv.pdf_info(JID2)["stale"])
        for idx in (0, 1):
            self._assert_temp_cleaned(chrome, idx)


class ExportHttpRouteTests(ExportRaceBase):
    """走真实 ThreadingHTTPServer + jobkit.Handler 的 HTTP 并发（隔离 tmp，不碰正式服务）。

    证明「api_dispatch(export) 不全程持 _LOCK」在真实路由层也成立：Chrome 被阻塞时，
    另一个 HTTP 连接仍能读审阅状态、改 CRM、回收岗位、保存另一个岗位的定制简历。
    """

    def setUp(self):
        super().setUp()
        self.token = "race-test-token-0123456789abcdef"
        jk.TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        jk.TOKEN_FILE.write_text(self.token, encoding="utf-8")
        self._srv = None
        self._port = 0

        class QuietHandler(jk.Handler):
            def log_message(self, fmt, *args):
                pass

        self._handler = QuietHandler

    def tearDown(self):
        if self._srv is not None:
            try:
                self._srv.shutdown()
                self._srv.server_close()
            except Exception:
                pass
            self._srv = None
        super().tearDown()

    def _start_server(self):
        from http.server import ThreadingHTTPServer
        srv = ThreadingHTTPServer(("127.0.0.1", 0), self._handler)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self._srv = srv
        self._port = srv.server_address[1]
        return self._port

    def _http(self, method, path, body=None, token=None, timeout=8):
        conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=timeout)
        headers = {}
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token:
            headers["X-Jobkit-Token"] = token
        try:
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            status = resp.status
        finally:
            conn.close()
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            parsed = None
        return status, parsed

    def _http_fast(self, method, path, body=None, token=None, what="HTTP 请求"):
        t0 = time.monotonic()
        try:
            status, parsed = self._http(method, path, body=body, token=token, timeout=5)
        except Exception as exc:  # 超时/连接错误都是「被导出堵住」的证据
            self.fail("Chrome 被阻塞期间，%s 没有及时返回：%r" % (what, exc))
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 3.0,
                        "Chrome 被阻塞期间，%s 用了 %.1f 秒（被导出的锁挡住了）" % (what, elapsed))
        return status, parsed

    def test_http_export_chrome_stage_does_not_block_other_routes(self):
        chrome = self._sequence_chrome([NEW_PDF])
        self._start_server()
        box = {}

        def do_export():
            try:
                box["status"], box["body"] = self._http(
                    "POST", "/api/review/export",
                    {"job": JID, "template": "modern", "options": {"font_size": 11}},
                    token=self.token, timeout=30)
            except BaseException as exc:  # noqa: BLE001
                box["error"] = exc

        te = threading.Thread(target=do_export, daemon=True, name="http-export")
        te.start()
        self._await_gate(chrome, 0)

        # 1) 读审阅状态：GET /api/review?job=...
        st, body = self._http_fast("GET", "/api/review?job=" + JID, what="GET /api/review")
        self.assertEqual(st, 200)
        self.assertTrue(body.get("ok"))
        self.assertEqual(body["state"]["job"]["id"], JID)

        # 2) CRM 写：PUT /api/jobs/<jid>
        st, body = self._http_fast("PUT", "/api/jobs/" + JID2, {"status": "已评估"},
                                   what="PUT /api/jobs/<jid>")
        self.assertEqual(st, 200, body)
        self.assertTrue(body.get("ok"))
        self.assertEqual(body["job"]["status"], "已评估")

        # 3) 另一个岗位的 review 写：POST /api/review/save（须在回收该岗位之前）
        st, body = self._http_fast("POST", "/api/review/save",
                                   {"job": JID2, "text": BASE_MD + "\n- HTTP 并发保存\n"},
                                   token=self.token, what="POST /api/review/save")
        self.assertEqual(st, 200, body)
        self.assertTrue(body.get("ok"))

        # 4) 回收站：POST /api/jobs/trash
        st, body = self._http_fast("POST", "/api/jobs/trash",
                                   {"id": JID2, "token": self.token},
                                   what="POST /api/jobs/trash")
        self.assertEqual(st, 200, body)
        self.assertTrue(body.get("ok"))
        self.assertTrue(body.get("trashed"))
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), JID2))

        # 放行 Chrome：这些并发操作都不是针对本次导出岗位的，导出应正常提交。
        chrome["gates"][0]["release"].set()
        te.join(15)
        self.assertFalse(te.is_alive(), "HTTP 导出请求在放行后 15 秒仍未返回")
        self.assertNotIn("error", box, "HTTP 导出请求异常：%r" % (box.get("error"),))
        self.assertEqual(box["status"], 200, box.get("body"))
        payload = box["body"]
        self.assertTrue(payload.get("ok"))
        self.assertEqual(Path(payload["result"]["path"]).resolve(), self._pdf_path().resolve())
        self.assertFalse(payload["result"]["stale"])
        self.assertEqual(payload["state"]["settings"]["template"], "modern")
        self.assertEqual(self._pdf_path().read_bytes(), NEW_PDF)
        meta = json.loads(self._meta_path().read_text(encoding="utf-8"))
        self.assertEqual(meta["template"], "modern")
        self.assertEqual(meta["pdf_sha256"], hashlib.sha256(NEW_PDF).hexdigest())
        self._assert_temp_cleaned(chrome, 0)

    def test_http_export_rejects_when_job_trashed_during_chrome(self):
        self._baseline()
        before = self._snap()
        chrome = self._sequence_chrome([NEW_PDF])
        self._start_server()
        box = {}

        def do_export():
            try:
                box["status"], box["body"] = self._http(
                    "POST", "/api/review/export",
                    {"job": JID, "template": "modern", "options": {"font_size": 11.5}},
                    token=self.token, timeout=30)
            except BaseException as exc:  # noqa: BLE001
                box["error"] = exc

        te = threading.Thread(target=do_export, daemon=True, name="http-export")
        te.start()
        self._await_gate(chrome, 0)

        st, body = self._http_fast("POST", "/api/jobs/trash", {"id": JID, "token": self.token},
                                   what="POST /api/jobs/trash（本次导出岗位）")
        self.assertEqual(st, 200, body)
        self.assertTrue(body.get("trashed"))

        chrome["gates"][0]["release"].set()
        te.join(15)
        self.assertFalse(te.is_alive(), "HTTP 导出请求在放行后 15 秒仍未返回")
        self.assertNotIn("error", box, "HTTP 导出请求异常：%r" % (box.get("error"),))
        self.assertEqual(box["status"], 400, box.get("body"))
        self.assertFalse(box["body"].get("ok"))
        self.assertIn("回收站", box["body"].get("error", ""))
        self._assert_kept(before, "HTTP 导出期间岗位被回收后")
        self.assertEqual(jrv._effective_settings(JID)[0], "classic")
        self._assert_temp_cleaned(chrome, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
