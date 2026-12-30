# -*- coding: utf-8 -*-
"""岗位回收站（task-2）安全与行为测试。

全部使用 tempfile 临时目录里的模拟数据；不读写真实 profile/data，不联网，不启动正式服务。
运行：python3 -m unittest tests.test_trash -v
"""
import base64
import datetime as dt
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
import sys
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit as jk  # noqa: E402
import jobkit_ops as jops  # noqa: E402
import jobkit_resume_review as jrv  # noqa: E402
import jobkit_screen as jscr  # noqa: E402
import jobkit_trash as jt  # noqa: E402


def _job(jid, **over):
    job = {
        "id": jid,
        "title": "抖音运营主管 " + jid,
        "company": "测试公司",
        "location": "上海 静安",
        "salary": "20-30K",
        "source": "手动",
        "url": "https://example.invalid/job/" + jid,
        "jd": "岗位职责：负责抖音短视频账号运营、千川投放与直播复盘，带 3 人团队。任职要求：本科，三年以上抖音电商经验。",
        "status": "待评估", "score": None, "verdict": "", "tags": [], "notes": "",
        "posted_at": "", "rule_override": False,
        "first_seen_at": "2026-12-20T10:00:00+08:00",
        "last_seen_at": "2026-12-20T10:00:00+08:00",
        "created_at": "2026-12-20T10:00:00+08:00",
        "updated_at": "2026-12-20T10:00:00+08:00",
        "events": [],
    }
    job.update(over)
    return job


class QuietHandler(jk.Handler):
    def log_message(self, fmt, *args):
        pass


class TrashBase(unittest.TestCase):
    """隔离的临时工作台；所有持久化路径都在 tmp 下。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-trash-test-")
        self.root = Path(self._tmp.name)
        self.base = self.root / "base"
        self.base.mkdir()
        self._saved = {n: getattr(jk, n) for n in (
            "DATA", "JOBS", "REPORTS", "RESUMES", "GREETINGS", "INTERVIEW",
            "SEARCH_DIR", "UI", "PROFILE", "TOKEN_FILE", "STORY_FILE", "KIND_DIR")}
        self._saved_ops_base = jops.BASE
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
        jk.UI.mkdir(parents=True, exist_ok=True)
        jk.PROFILE.mkdir(parents=True, exist_ok=True)
        jk.TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        jk.TOKEN_FILE.write_text("test-token-0123456789abcdef", encoding="utf-8")
        jops.BASE = self.base
        jt._EPOCHS.clear()
        self.token = "test-token-0123456789abcdef"
        self._srv = None

    def tearDown(self):
        if self._srv is not None:
            try:
                self._srv.shutdown()
                self._srv.server_close()
            except Exception:
                pass
            self._srv = None
        for n, v in self._saved.items():
            setattr(jk, n, v)
        jops.BASE = self._saved_ops_base
        self._tmp.cleanup()

    # ---------- fixtures ----------
    def write_job(self, jid, **over):
        job = _job(jid, **over)
        p = jk.JOBS / (jid + ".json")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        return job

    def trash_path(self, jid):
        return jk.trash_dir() / "jobs" / (jid + ".json")

    def meta_path(self, jid):
        return jk.trash_dir() / "meta" / (jid + ".json")

    def active_path(self, jid):
        return jk.JOBS / (jid + ".json")

    def assertTrashError(self, fn, status, code, *args, **kwargs):
        with self.assertRaises(jt.TrashError) as cm:
            fn(*args, **kwargs)
        self.assertEqual(cm.exception.status, status, str(cm.exception))
        self.assertEqual(cm.exception.code, code, str(cm.exception))
        return cm.exception

    def make_artifacts(self, jid):
        paths = {
            "report": jk.REPORTS / (jid + ".md"),
            "resume": jk.RESUMES / (jid + ".md"),
            "greeting": jk.GREETINGS / (jid + ".md"),
            "interview": jk.INTERVIEW / (jid + ".md"),
        }
        for kind, p in paths.items():
            p.write_text("artifact-%s-%s" % (kind, jid), encoding="utf-8")
        return paths

    # ---------- isolated HTTP server ----------
    def start_server(self):
        if self._srv is None:
            from http.server import ThreadingHTTPServer
            srv = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
            srv.daemon_threads = True
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            self._srv = srv
            self.port = srv.server_address[1]
        return self.port

    def http(self, method, path, body=None, token=None, raw=False):
        self.start_server()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        headers = {}
        payload = None
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                payload = bytes(body)
                headers["Content-Type"] = "application/octet-stream"
            else:
                payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
                headers["Content-Type"] = "application/json"
        if token:
            headers["X-Jobkit-Token"] = token
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        ctype = resp.getheader("Content-Type", "") or ""
        status = resp.status
        conn.close()
        parsed = None
        if "application/json" in ctype:
            try:
                parsed = json.loads(data.decode("utf-8"))
            except Exception:
                parsed = None
        if raw:
            return status, parsed, data, ctype
        return status, parsed


class TrashCoreTests(TrashBase):
    def test_trash_and_restore_preserve_artifacts_and_behavior(self):
        jid = "job-art1"
        self.write_job(jid)
        arts = self.make_artifacts(jid)
        before = {k: p.read_bytes() for k, p in arts.items()}

        res = jk.trash_job(jid)
        self.assertTrue(res["meta_written"])
        self.assertEqual(res["id"], jid)
        self.assertEqual(res["artifacts"], {"report": True, "resume": True,
                                            "greeting": True, "interview": True})
        self.assertFalse(self.active_path(jid).exists())
        self.assertTrue(self.trash_path(jid).exists())
        self.assertTrue(self.meta_path(jid).exists())
        for k, p in arts.items():
            self.assertTrue(p.exists(), k)
            self.assertEqual(p.read_bytes(), before[k], k)
        self.assertEqual([j["id"] for j in jk.list_jobs()], [])
        listed = jt.list_trash(jk.trash_dir(), jk.JOBS)
        self.assertEqual([e["id"] for e in listed["entries"]], [jid])
        entry = listed["entries"][0]
        self.assertEqual(entry["state"], "trashed")
        self.assertFalse(entry["active_exists"])
        self.assertEqual(entry["title"], "抖音运营主管 " + jid)
        self.assertFalse(entry["corrupt"])
        self.assertNotIn(jid, [j["id"] for j in jk.job_summaries()])

        got = jt.get_trash_entry(jid, jk.trash_dir(), jk.JOBS)
        self.assertEqual(got["job"]["id"], jid)
        self.assertEqual(got["entry"]["artifacts"]["report"], True)

        res2 = jk.restore_job(jid)
        self.assertTrue(res2["restored"])
        self.assertFalse(res2["already_active"])
        self.assertEqual(res2["on_conflict"], "abort")
        self.assertTrue(res2["job"]["id"] == jid)
        self.assertTrue(res2["job"]["has_report"])
        self.assertFalse(self.trash_path(jid).exists())
        self.assertFalse(self.meta_path(jid).exists())
        self.assertTrue(self.active_path(jid).exists())
        self.assertEqual([j["id"] for j in jk.list_jobs()], [jid])
        for k, p in arts.items():
            self.assertEqual(p.read_bytes(), before[k], k)
        # 恢复不生成新的 id、不改内容
        self.assertEqual(json.loads(self.active_path(jid).read_text(encoding="utf-8"))["id"], jid)
        # 再恢复幂等报错：不在回收站
        self.assertTrashError(jk.restore_job, 409, "not_trashed", jid)

    def test_restore_idempotent_when_identical_active_copy_and_trash(self):
        jid = "job-idem1"
        self.write_job(jid)
        jk.trash_job(jid)
        # 模拟旧备份/合并造成同一份数据同时出现在 active 与 trash
        self.active_path(jid).write_bytes(self.trash_path(jid).read_bytes())
        res = jk.restore_job(jid)
        self.assertTrue(res["restored"])
        self.assertTrue(res["already_active"])
        self.assertFalse(self.trash_path(jid).exists())
        self.assertFalse(self.meta_path(jid).exists())
        self.assertTrue(self.active_path(jid).exists())

    def test_restore_same_id_different_content_refuses_overwrite(self):
        jid = "job-idc1"
        self.write_job(jid, title="回收站版本")
        jk.trash_job(jid)
        self.write_job(jid, title="正常列表版本", jd="完全不同的正文内容，不能被覆盖")
        active_before = self.active_path(jid).read_bytes()
        trash_before = self.trash_path(jid).read_bytes()
        exc = self.assertTrashError(jk.restore_job, 409, "active_id_conflict", jid)
        self.assertEqual(exc.extra.get("conflict"), "same_id_different_content")
        self.assertEqual(self.active_path(jid).read_bytes(), active_before)
        self.assertEqual(self.trash_path(jid).read_bytes(), trash_before)
        entries = jt.list_trash(jk.trash_dir(), jk.JOBS)["entries"]
        self.assertEqual(entries[0]["state"], "conflict_same_id")
        self.assertTrue(entries[0]["active_exists"])

    def test_url_conflict_abort_and_explicit_keep_both(self):
        j1, j2 = "job-url1", "job-url2"
        self.write_job(j1, url="https://example.invalid/dup?utm_source=a", title="岗位 URL 一")
        self.write_job(j2, url="https://example.invalid/dup?utm_source=b", title="岗位 URL 二")
        jk.trash_job(j1)
        active_before = self.active_path(j2).read_bytes()
        exc = self.assertTrashError(jk.restore_job, 409, "url_conflict", j1)
        self.assertEqual([c["id"] for c in exc.extra["conflicts"]], [j2])
        self.assertFalse(self.active_path(j1).exists())
        self.assertTrue(self.trash_path(j1).exists())
        self.assertEqual(self.active_path(j2).read_bytes(), active_before)

        res = jk.restore_job(j1, on_conflict="keep_both")
        self.assertTrue(res["restored"])
        self.assertEqual(res["on_conflict"], "keep_both")
        self.assertEqual([c["id"] for c in res["url_conflicts"]], [j2])
        self.assertTrue(any("keep_both" in w for w in res["warnings"]))
        self.assertEqual(sorted(j["id"] for j in jk.list_jobs()), [j1, j2])
        by_id = {j["id"]: j for j in jk.job_summaries()}
        self.assertEqual(sorted(by_id[j1]["dups"]), [j2])
        self.assertEqual(sorted(by_id[j2]["dups"]), [j1])
        # 没有自动合并/覆盖：两份都在且内容各自保留
        self.assertIn("岗位 URL 一", self.active_path(j1).read_text(encoding="utf-8"))
        self.assertEqual(self.active_path(j2).read_bytes(), active_before)

    def test_trash_errors_leave_files_untouched(self):
        self.assertTrashError(jk.trash_job, 404, "not_found", "job-missing1")
        self.assertTrashError(jk.trash_job, 400, "bad_id", "../victim")
        self.assertTrashError(jk.trash_job, 400, "bad_id", "a/b")
        self.write_job("job-err1")
        self.write_job("job-err2")
        # 已存在同名回收站文件：不覆盖
        self.trash_path("job-err1").parent.mkdir(parents=True, exist_ok=True)
        self.trash_path("job-err1").write_text("existing-trash", encoding="utf-8")
        active_before = self.active_path("job-err1").read_bytes()
        self.assertTrashError(jk.trash_job, 409, "trash_conflict", "job-err1")
        self.assertEqual(self.active_path("job-err1").read_bytes(), active_before)
        self.assertEqual(self.trash_path("job-err1").read_text(encoding="utf-8"), "existing-trash")
        # 文件名与内容 id 不一致
        self.active_path("job-err2").write_text(json.dumps({"id": "other-id", "title": "x"}), encoding="utf-8")
        self.assertTrashError(jk.trash_job, 409, "id_mismatch", "job-err2")
        self.assertTrue(self.active_path("job-err2").exists())
        self.assertFalse(self.trash_path("job-err2").exists())
        # 损坏的 active 文件不迁移
        self.active_path("job-err3").write_text("{not json", encoding="utf-8")
        self.assertTrashError(jk.trash_job, 500, "corrupt_job", "job-err3")
        self.assertEqual(self.active_path("job-err3").read_text(encoding="utf-8"), "{not json")
        # 已移入后再移入
        self.write_job("job-err4")
        jk.trash_job("job-err4")
        self.assertTrashError(jk.trash_job, 409, "already_trashed", "job-err4")

    def test_restore_error_matrix(self):
        self.assertTrashError(jk.restore_job, 404, "trash_not_found", "job-none1")
        self.assertTrashError(jk.restore_job, 400, "bad_id", "../victim")
        self.write_job("job-norm1")
        self.assertTrashError(jk.restore_job, 409, "not_trashed", "job-norm1")
        self.assertTrashError(jk.restore_job, 400, "bad_conflict_mode", "job-norm1", "overwrite")
        self.write_job("job-rerr1")
        jk.trash_job("job-rerr1")
        # 回收站文件损坏：保留文件、拒绝恢复
        self.trash_path("job-rerr1").write_text("{bad", encoding="utf-8")
        self.assertTrashError(jk.restore_job, 500, "corrupt_trash_job", "job-rerr1")
        self.assertTrue(self.trash_path("job-rerr1").exists())
        self.assertFalse(self.active_path("job-rerr1").exists())
        self.assertTrue(jt.list_trash(jk.trash_dir(), jk.JOBS)["entries"][0]["corrupt"])
        self.assertTrashError(jt.get_trash_entry, 500, "corrupt_trash_job", "job-rerr1", jk.trash_dir(), jk.JOBS)
        # 回收站内容 id 不匹配
        self.trash_path("job-rerr2").parent.mkdir(parents=True, exist_ok=True)
        self.trash_path("job-rerr2").write_text(json.dumps({"id": "wrong", "title": "x"}), encoding="utf-8")
        self.assertTrashError(jk.restore_job, 409, "id_mismatch", "job-rerr2")
        self.assertTrue(self.trash_path("job-rerr2").exists())
        self.assertFalse(self.active_path("job-rerr2").exists())

    def test_missing_meta_uses_file_mtime_and_still_restores(self):
        jid = "job-nometa1"
        self.write_job(jid)
        jk.trash_job(jid)
        self.meta_path(jid).unlink()
        listed = jt.list_trash(jk.trash_dir(), jk.JOBS)
        e = listed["entries"][0]
        self.assertEqual(e["id"], jid)
        self.assertTrue(e["trashed_at"])
        self.assertEqual(e["trashed_at_source"], "file_mtime")
        self.assertEqual(e["title"], "抖音运营主管 " + jid)
        res = jk.restore_job(jid)
        self.assertTrue(res["restored"])
        self.assertTrue(self.active_path(jid).exists())

    def test_meta_write_failure_does_not_lose_job(self):
        jid = "job-meta1"
        self.write_job(jid)
        self.make_artifacts(jid)
        with mock.patch.object(jt, "_write_json_atomic", side_effect=OSError("disk full")):
            res = jk.trash_job(jid)
        self.assertFalse(res["meta_written"])
        self.assertTrue(any("元数据" in w for w in res["warnings"]))
        self.assertTrue(self.trash_path(jid).exists())
        self.assertFalse(self.active_path(jid).exists())
        e = jt.list_trash(jk.trash_dir(), jk.JOBS)["entries"][0]
        self.assertEqual(e["id"], jid)
        self.assertEqual(e["trashed_at_source"], "file_mtime")
        self.assertEqual(e["title"], "抖音运营主管 " + jid)
        # 元数据未写入时无法持久化 artifacts 标记，但岗位本身与产物文件都在
        self.assertFalse(e["artifacts"])
        self.assertTrue((jk.REPORTS / (jid + ".md")).exists())
        # 元数据失败不影响恢复
        res = jk.restore_job(jid)
        self.assertTrue(res["restored"])
        self.assertTrue(self.trash_path(jid).exists() is False)

    def test_corrupt_trash_entry_never_blocks_list_and_is_never_deleted(self):
        self.write_job("job-good1")
        jk.trash_job("job-good1")
        self.trash_path("job-bad1").write_text("{bad json", encoding="utf-8")
        res = jt.list_trash(jk.trash_dir(), jk.JOBS)
        by_id = {e["id"]: e for e in res["entries"]}
        self.assertEqual(sorted(by_id), ["job-bad1", "job-good1"])
        self.assertTrue(by_id["job-bad1"]["corrupt"])
        self.assertIn("损坏的回收站岗位文件", by_id["job-bad1"]["title"])
        self.assertTrue(self.trash_path("job-bad1").exists())

    def test_stale_save_update_apply_ai_rejected_after_trash(self):
        jid = "job-stale1"
        self.write_job(jid)
        old = jk.load_job(jid)
        jk.trash_job(jid)
        with self.assertRaises(jt.JobTrashedError):
            jk.save_job(old)
        self.assertFalse(self.active_path(jid).exists())
        self.assertTrue(self.trash_path(jid).exists())
        with self.assertRaises(jt.JobTrashedError):
            jk.update_job(jid, {"title": "复活尝试"})
        self.assertFalse(self.active_path(jid).exists())
        for kind in ("report", "resume", "greeting", "interview"):
            with self.assertRaises(jt.JobTrashedError):
                jk.apply_ai_result(jid, kind, {"text": "不应写入"})
            self.assertFalse((jk.KIND_DIR[kind] / (jid + ".md")).exists())
        # 恢复后原 id 可继续正常写
        jk.restore_job(jid)
        updated = jk.update_job(jid, {"title": "恢复后可改"})
        self.assertEqual(updated["title"], "恢复后可改")
        jk.save_job(updated)
        self.assertEqual(jk.load_job(jid)["title"], "恢复后可改")

    def test_late_ai_result_after_trash_and_restore_cannot_overwrite_artifacts(self):
        """AI 已开始后岗位被移入又恢复：旧结果也不能覆盖产物 / 版本 / 岗位。"""
        jid = "job-late1"
        self.write_job(jid)
        arts = self.make_artifacts(jid)
        pdf = jk.RESUMES / (jid + ".pdf")
        html = jk.RESUMES / (jid + ".html")
        pdf.write_bytes(b"%PDF-OLD-USER-EXPORT")
        html.write_text("<html>OLD-USER-EXPORT</html>", encoding="utf-8")
        paths = list(arts.values()) + [pdf, html]
        before_files = {p: p.read_bytes() for p in paths}

        started = dt.datetime.now().astimezone().isoformat(timespec="microseconds")
        self.assertFalse(jt.job_trashed_since(jk.trash_dir(), jid, started))
        jk.trash_job(jid)
        self.assertTrue(jt.job_trashed_since(jk.trash_dir(), jid, started))
        jk.restore_job(jid)
        self.assertTrue(jt.job_trashed_since(jk.trash_dir(), jid, started))
        self.assertFalse(jt.job_trashed_since(jk.trash_dir(), "job-other", started))
        before_job = jk.load_job(jid)

        # 旧任务完成：四种产物均在写入/记版本/删旧 PDF 之前被拒绝
        with mock.patch.object(jrv, "record_generation") as rec:
            for kind in ("report", "resume", "greeting", "interview"):
                with self.assertRaises(jt.JobTrashedError) as cm:
                    jk.apply_ai_result(jid, kind, {"text": "迟到的 AI 内容 " + kind, "model": "m"},
                                       ai_started_at=started)
                self.assertIn("AI 生成期间", str(cm.exception))
                self.assertFalse(rec.called, kind)
        for p in paths:
            self.assertEqual(p.read_bytes(), before_files[p], str(p))
        self.assertEqual(jk.load_job(jid), before_job)

        # 恢复后重新发起的新任务（开始时间晚于恢复）不受影响
        fresh = dt.datetime.now().astimezone().isoformat(timespec="microseconds")
        jk.apply_ai_result(jid, "greeting", {"text": "恢复后重新生成的新开场白", "model": "fresh"},
                           ai_started_at=fresh)
        fresh_text = (jk.GREETINGS / (jid + ".md")).read_text(encoding="utf-8")
        self.assertIn("恢复后重新生成的新开场白", fresh_text)
        self.assertEqual(pdf.read_bytes(), before_files[pdf])
        self.assertEqual(html.read_text(encoding="utf-8"), "<html>OLD-USER-EXPORT</html>")

    def test_restore_race_guard_survives_missing_audit_log(self):
        """审计日志不可用 / 被删时，同进程内存时间线仍阻止迟到 AI 结果。"""
        jid = "job-nolog1"
        self.write_job(jid)
        started = dt.datetime.now().astimezone().isoformat(timespec="microseconds")
        jk.trash_job(jid)
        jk.restore_job(jid)
        (jk.trash_dir() / "log.jsonl").unlink()
        self.assertTrue(jt.job_trashed_since(jk.trash_dir(), jid, started))
        with self.assertRaises(jt.JobTrashedError) as cm:
            jk.apply_ai_result(jid, "report", {"text": "迟到的报告", "model": "m"},
                               ai_started_at=started)
        self.assertIn("AI 生成期间", str(cm.exception))
        self.assertFalse((jk.REPORTS / (jid + ".md")).exists())
        fresh = dt.datetime.now().astimezone().isoformat(timespec="microseconds")
        self.assertFalse(jt.job_trashed_since(jk.trash_dir(), jid, fresh))

    def test_capture_same_url_while_trashed_is_blocked(self):
        jid = "job-cap1"
        url = "https://example.invalid/job/cap1?utm_source=a"
        self.write_job(jid, url=url)
        jk.trash_job(jid)
        before = sorted(p.name for p in jk.JOBS.glob("*.json"))
        exc = self.assertTrashError(jk.capture, 409, "trashed_url_conflict",
                                    {"url": "https://example.invalid/job/cap1?utm_source=b&spm=x",
                                     "title": "重复采集", "text": "新的岗位正文" * 20})
        self.assertTrue(exc.extra["trashed"])
        self.assertEqual(exc.extra["trashed"][0]["id"], jid)
        self.assertEqual(sorted(p.name for p in jk.JOBS.glob("*.json")), before)
        self.assertTrue(self.trash_path(jid).exists())
        self.assertEqual(jt.list_trash(jk.trash_dir(), jk.JOBS)["entries"][0]["state"], "trashed")

    def test_capture_without_url_gives_trash_duplicate_hint_without_hiding_active_dedupe(self):
        jid = "job-dup1"
        text = "岗位职责：负责抖音短视频账号运营、千川投放与直播复盘，带 3 人团队。任职要求：本科，三年以上抖音电商经验。"
        self.write_job(jid, url="", title="抖音运营主管", company="重复公司", location="上海 静安", jd=text)
        jk.trash_job(jid)
        new_job, existed = jk.capture({"title": "抖音运营主管", "company": "重复公司",
                                        "location": "上海 静安", "text": text, "url": ""})
        self.assertFalse(existed)
        self.assertNotEqual(new_job["id"], jid)
        self.assertTrue(any("回收站里疑似同岗位" in ev.get("text", "") for ev in new_job["events"]))
        active = jk.list_jobs()
        self.assertEqual([j["id"] for j in active], [new_job["id"]])
        # 普通岗位的 dups 不把回收站条目算进去
        summaries = {j["id"]: j for j in jk.job_summaries()}
        self.assertEqual(summaries[new_job["id"]]["dups"], [])
        self.assertEqual(jt.list_trash(jk.trash_dir(), jk.JOBS)["entries"][0]["id"], jid)
        # 显式恢复并保留两份后，既有去重提示重新把两份关联起来
        res = jk.restore_job(jid, on_conflict="keep_both")
        self.assertTrue(res["restored"])
        summaries = {j["id"]: j for j in jk.job_summaries()}
        self.assertIn(new_job["id"], summaries[jid]["dups"])
        self.assertIn(jid, summaries[new_job["id"]]["dups"])

    def test_active_list_filter_does_not_expose_trash_and_job_counts(self):
        self.write_job("job-vis1")
        self.write_job("job-vis2")
        jk.trash_job("job-vis2")
        self.assertEqual([j["id"] for j in jk.list_jobs()], ["job-vis1"])
        self.assertEqual([j["id"] for j in jk.job_summaries()], ["job-vis1"])
        self.assertEqual([e["id"] for e in jt.list_trash(jk.trash_dir(), jk.JOBS)["entries"]], ["job-vis2"])

    def test_no_purge_delete_expire_surface(self):
        names = [n.lower() for n in dir(jt)
                 if not n.startswith("_") and callable(getattr(jt, n))]
        for bad in ("purge", "delete", "expire", "empty", "clear", "remove"):
            self.assertFalse([n for n in names if bad in n], bad)
        self.assertFalse(hasattr(jk, "delete_job"))
        self.assertFalse(hasattr(jk, "purge_trash"))
        self.assertFalse(hasattr(jt, "delete_job"))
        self.assertFalse(hasattr(jt, "purge_trash"))

    def test_trash_id_names_are_confined(self):
        jid = "job-path1"
        self.write_job(jid)
        # 符号链接的 active 岗位文件：不得跟随移动，也不得移动链接本身
        victim = self.root / "victim.txt"
        victim.write_text("victim", encoding="utf-8")
        link = self.active_path("job-link1")
        try:
            os.symlink(victim, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlink unavailable")
        self.assertTrashError(jk.trash_job, 409, "symlink", "job-link1")
        self.assertEqual(victim.read_text(encoding="utf-8"), "victim")
        self.assertTrue(link.is_symlink())
        self.assertFalse(self.trash_path("job-link1").exists())
        # 回收站里的符号链接不列出、不读取、不恢复
        tlink = self.trash_path("job-link2")
        tlink.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(victim, tlink)
        listed = jt.list_trash(jk.trash_dir(), jk.JOBS)
        self.assertNotIn("job-link2", [e["id"] for e in listed["entries"]])
        self.assertTrue(any("符号链接" in w for w in listed["warnings"]))
        self.assertTrashError(jk.restore_job, 409, "symlink", "job-link2")
        self.assertTrashError(jt.get_trash_entry, 409, "symlink", "job-link2", jk.trash_dir(), jk.JOBS)
        self.assertEqual(victim.read_text(encoding="utf-8"), "victim")
        self.assertTrue(tlink.is_symlink())
        # 元数据是符号链接时忽略，不读取目标内容
        self.write_job("job-link3")
        jk.trash_job("job-link3")
        self.meta_path("job-link3").unlink()
        os.symlink(victim, self.meta_path("job-link3"))
        e = [x for x in jt.list_trash(jk.trash_dir(), jk.JOBS)["entries"] if x["id"] == "job-link3"][0]
        self.assertEqual(e["trashed_at_source"], "file_mtime")
        self.assertTrue(jt.get_trash_entry("job-link3", jk.trash_dir(), jk.JOBS)["entry"]["id"] == "job-link3")
        self.assertFalse(any("victim" in json.dumps(x, ensure_ascii=False) for x in [e]))

    def test_trash_files_do_not_escape_via_symlinked_trash_root(self):
        outside = self.root / "outside"
        outside.mkdir()
        tdir = outside / "trash"
        tdir.mkdir()
        # trash root 的 jobs 子目录是符号链接时 _trash_dirs 必须拒绝
        real_jobs = outside / "realjobs"
        real_jobs.mkdir()
        (tdir / "jobs").symlink_to(real_jobs)
        self.assertTrashError(jt.list_trash, 500, "bad_dir", tdir, jk.JOBS)
        self.assertFalse(list(real_jobs.iterdir()))


class ScreeningImportTrashTests(TrashBase):
    """task-10：初筛导入遇到已回收旧 job_id 必须在写入前阻断，保留旧关联。"""

    def setUp(self):
        super().setUp()
        self._saved_screen_dir = jscr.SCREEN_DIR
        jscr.SCREEN_DIR = jk.DATA / "screening"

    def tearDown(self):
        jscr.SCREEN_DIR = self._saved_screen_dir
        super().tearDown()

    def write_run(self, item, rid="scr-261226-test01"):
        run = {"id": rid, "status": "done", "deep_status": "done", "items": [item],
               "created_at": "2026-12-26T10:00:00+08:00"}
        jscr.SCREEN_DIR.mkdir(parents=True, exist_ok=True)
        jscr._save(run)
        return rid, run

    @staticmethod
    def screen_item(**over):
        item = {
            "id": "it-0001", "job_id": "",
            "title": "抖音运营主管", "company": "测试公司", "location": "上海",
            "salary": "20-30K", "url": "https://example.invalid/job/screen-new",
            "snippet": "负责抖音账号运营与千川投放。",
        }
        item.update(over)
        return item

    def assert_guard_free(self, rid):
        self.assertTrue(jscr.acquire_run_guard(rid), "初筛导入异常后没有释放 run guard")
        jscr.release_run_guard(rid)

    def test_trashed_old_job_blocks_import_even_with_empty_url(self):
        """空 URL + 空文字时也必须先报「回收站」，不能先造新岗位再清旧关联。"""
        jid = "job-screen1"
        self.write_job(jid)
        jk.trash_job(jid)
        before_trash = self.trash_path(jid).read_bytes()
        rid, _ = self.write_run(self.screen_item(
            job_id=jid, url="", title="", company="", location="", salary="", snippet=""))
        run_path = jscr.run_path(rid)
        before_run = run_path.read_bytes()
        with mock.patch.object(jk, "capture", side_effect=AssertionError("阻断前不应 capture")):
            with self.assertRaises(ValueError) as cm:
                jk.screening_import(rid, "it-0001")
        self.assertIn("回收站", str(cm.exception))
        self.assertIn("旧关联保持不变", str(cm.exception))
        self.assertEqual(list(jk.JOBS.glob("*.json")), [], "已回收旧岗位时不应新建任何岗位")
        self.assertEqual([e["id"] for e in jt.list_trash(jk.trash_dir(), jk.JOBS)["entries"]], [jid])
        self.assertEqual(self.trash_path(jid).read_bytes(), before_trash)
        self.assertEqual(run_path.read_bytes(), before_run, "阻断后 run 文件不应被改写")
        self.assertEqual(jscr.load_run(rid)["items"][0]["job_id"], jid)
        self.assert_guard_free(rid)

    def test_trashed_old_job_blocks_before_capture_and_run_save(self):
        jid = "job-screen2"
        self.write_job(jid)
        jk.trash_job(jid)
        rid, _ = self.write_run(self.screen_item(job_id=jid))  # 原 URL 与旧岗位相同
        run_path = jscr.run_path(rid)
        before_run = run_path.read_bytes()
        with mock.patch.object(jk, "capture", side_effect=AssertionError("阻断前不应 capture")), \
                mock.patch.object(jscr, "_save", side_effect=AssertionError("阻断前不应写 run")):
            with self.assertRaises(ValueError) as cm:
                jk.screening_import(rid, "it-0001")
        self.assertIn("回收站", str(cm.exception))
        self.assertEqual(list(jk.JOBS.glob("*.json")), [])
        self.assertEqual(run_path.read_bytes(), before_run)
        self.assertEqual(jscr.load_run(rid)["items"][0]["job_id"], jid)
        self.assert_guard_free(rid)

    def test_missing_old_job_id_still_creates_new_job_and_updates_run(self):
        """旧 job_id 真的不存在（不是回收站）时保留原有重建行为。"""
        rid, _ = self.write_run(self.screen_item(job_id="job-gone1", url="", snippet="负责直播运营。"))
        job, existed, after = jk.screening_import(rid, "it-0001")
        self.assertFalse(existed)
        self.assertTrue(jk.safe_id(job["id"]))
        self.assertNotEqual(job["id"], "job-gone1")
        self.assertTrue(self.active_path(job["id"]).exists())
        self.assertEqual(after["items"][0]["job_id"], job["id"])
        self.assertEqual(jscr.load_run(rid)["items"][0]["job_id"], job["id"])
        self.assert_guard_free(rid)

    def test_active_old_job_id_still_returns_existing_without_duplicate(self):
        jid = "job-screen3"
        self.write_job(jid)
        rid, _ = self.write_run(self.screen_item(job_id=jid))
        job, existed, after = jk.screening_import(rid, "it-0001")
        self.assertTrue(existed)
        self.assertEqual(job["id"], jid)
        self.assertEqual([p.name for p in jk.JOBS.glob("*.json")], [jid + ".json"])
        self.assertEqual(after["items"][0]["job_id"], jid)
        self.assert_guard_free(rid)

    def test_active_and_trash_same_id_blocks_like_search_until_restore(self):
        """备份合并可能留下 active+回收站同 ID 副本：与搜索/多平台一致先阻断；恢复清副本后可导入。"""
        jid = "job-screen6"
        self.write_job(jid, title="正常列表里的岗位")
        self.trash_path(jid).parent.mkdir(parents=True, exist_ok=True)
        self.trash_path(jid).write_bytes(self.active_path(jid).read_bytes())
        before_active = self.active_path(jid).read_bytes()
        rid, _ = self.write_run(self.screen_item(job_id=jid, url="", snippet=""))
        before_run = jscr.run_path(rid).read_bytes()
        with mock.patch.object(jk, "capture", side_effect=AssertionError("阻断前不应 capture")):
            with self.assertRaises(ValueError) as cm:
                jk.screening_import(rid, "it-0001")
        self.assertIn("回收站", str(cm.exception))
        self.assertIn("旧关联保持不变", str(cm.exception))
        self.assertEqual(self.active_path(jid).read_bytes(), before_active)
        self.assertTrue(self.trash_path(jid).exists(), "阻断时不应动回收站副本")
        self.assertEqual([p.name for p in jk.JOBS.glob("*.json")], [jid + ".json"])
        self.assertEqual(jscr.run_path(rid).read_bytes(), before_run)
        self.assert_guard_free(rid)

        # 恢复同内容副本（already_active）会清冗余回收站文件，随后导入返回已有岗位。
        restored = jk.restore_job(jid)
        self.assertTrue(restored["already_active"])
        self.assertFalse(self.trash_path(jid).exists())
        with mock.patch.object(jk, "capture", side_effect=AssertionError("已有 active 不应新建")):
            job, existed, after = jk.screening_import(rid, "it-0001")
        self.assertTrue(existed)
        self.assertEqual(job["id"], jid)
        self.assertEqual([p.name for p in jk.JOBS.glob("*.json")], [jid + ".json"])
        self.assertEqual(after["items"][0]["job_id"], jid)
        self.assert_guard_free(rid)

    def test_external_trash_between_precheck_and_load_is_not_swallowed(self):
        """模拟不遵守本进程锁的外部写者：is_trashed 误报 False 时仍不能清关联。"""
        jid = "job-screen4"
        self.write_job(jid)
        rid, _ = self.write_run(self.screen_item(job_id=jid, url=""))
        before_run = jscr.run_path(rid).read_bytes()
        with mock.patch.object(jt, "is_trashed", return_value=False), \
                mock.patch.object(jk, "load_job", side_effect=jt.JobTrashedError("回收站")), \
                mock.patch.object(jk, "capture", side_effect=AssertionError("不应 capture")):
            with self.assertRaises(ValueError) as cm:
                jk.screening_import(rid, "it-0001")
        self.assertIn("没有清空", str(cm.exception))
        self.assertEqual([p.name for p in jk.JOBS.glob("*.json")], [jid + ".json"])
        self.assertEqual(jscr.run_path(rid).read_bytes(), before_run)
        self.assertEqual(jscr.load_run(rid)["items"][0]["job_id"], jid)
        self.assert_guard_free(rid)

    def test_screening_import_holds_trash_lock_until_run_saved(self):
        """capture 之后、run 写回之前不能让同进程 trash 抢进来造成「已导入但关联丢失」。"""
        rid, _ = self.write_run(self.screen_item(job_id="", url="", snippet="负责直播运营。"))
        entered, release = threading.Event(), threading.Event()
        captured = {}
        orig_capture = jk.capture

        def slow_capture(payload):
            job, existed = orig_capture(payload)
            captured["id"] = job["id"]
            entered.set()
            release.wait(5)
            return job, existed

        result = {}

        def run_import():
            try:
                result["out"] = jk.screening_import(rid, "it-0001")
            except BaseException as exc:  # noqa: BLE001
                result["exc"] = exc

        th = threading.Thread(target=run_import, daemon=True)
        tt = None
        trash_res = {}
        trash_done = threading.Event()
        with mock.patch.object(jk, "capture", side_effect=slow_capture):
            th.start()
            try:
                self.assertTrue(entered.wait(3), "没有进入 capture")
                jid = captured["id"]

                def do_trash():
                    try:
                        trash_res["out"] = jk.trash_job(jid)
                    except BaseException as exc:  # noqa: BLE001
                        trash_res["exc"] = exc
                    finally:
                        trash_done.set()

                tt = threading.Thread(target=do_trash, daemon=True)
                tt.start()
                self.assertFalse(trash_done.wait(0.25),
                                 "capture 后回收站锁没覆盖到 run 写回，trash 抢在关联保存前完成")
            finally:
                release.set()
                th.join(5)
                if tt is not None:
                    tt.join(5)
        self.assertFalse(th.is_alive())
        self.assertNotIn("exc", result, str(result.get("exc")))
        job, existed, after = result["out"]
        self.assertEqual(after["items"][0]["job_id"], job["id"])
        self.assertEqual(jscr.load_run(rid)["items"][0]["job_id"], job["id"])
        self.assertTrue(trash_done.is_set())
        self.assertNotIn("exc", trash_res, str(trash_res.get("exc")))
        self.assertTrue(self.trash_path(job["id"]).exists())
        self.assertFalse(self.active_path(job["id"]).exists())
        self.assert_guard_free(rid)

    def test_http_screening_import_trashed_old_id_returns_400_without_writes(self):
        jid = "job-screen5"
        self.write_job(jid)
        jk.trash_job(jid)
        rid, _ = self.write_run(self.screen_item(job_id=jid, url="", snippet=""))
        before_run = jscr.run_path(rid).read_bytes()
        st, payload = self.http("POST", "/api/screening/import",
                                {"run_id": rid, "item_id": "it-0001"}, token=self.token)
        self.assertEqual(st, 400, payload)
        self.assertFalse(payload["ok"])
        self.assertIn("回收站", payload["error"])
        self.assertEqual(list(jk.JOBS.glob("*.json")), [])
        self.assertEqual(jscr.run_path(rid).read_bytes(), before_run)
        self.assert_guard_free(rid)


class TrashHTTPTests(TrashBase):
    def setUp(self):
        super().setUp()
        self.write_job("job-http1")
        self.make_artifacts("job-http1")

    def test_http_auth_and_full_flow(self):
        jid = "job-http1"
        # 未带 token：写接口全部 403 且不移动
        st, payload = self.http("POST", "/api/jobs/trash", {"id": jid})
        self.assertEqual(st, 403)
        self.assertTrue(self.active_path(jid).exists())
        st, payload = self.http("POST", "/api/jobs/trash", {"id": jid}, token="wrong-token")
        self.assertEqual(st, 403)
        self.assertTrue(self.active_path(jid).exists())

        # body 携带 token 也接受
        st, payload = self.http("POST", "/api/jobs/trash", {"id": jid, "token": self.token})
        self.assertEqual(st, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["id"], jid)
        self.assertEqual(payload["entry"]["id"], jid)
        self.assertEqual(payload["entry"]["artifacts"]["report"], True)
        self.assertFalse(self.active_path(jid).exists())
        self.assertTrue(self.trash_path(jid).exists())

        # 普通列表不含；详情 404；回收站可读（无 token 只读）
        st, payload = self.http("GET", "/api/jobs")
        self.assertEqual(st, 200)
        self.assertEqual(payload["jobs"], [])
        st, payload = self.http("GET", "/api/jobs/" + jid)
        self.assertEqual(st, 404)
        self.assertIn("回收站", payload["error"])
        st, payload = self.http("GET", "/api/trash")
        self.assertEqual(st, 200, payload)
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["jobs"][0]["id"], jid)
        st, payload = self.http("GET", "/api/trash/" + jid)
        self.assertEqual(st, 200, payload)
        self.assertEqual(payload["entry"]["id"], jid)
        self.assertEqual(payload["job"]["id"], jid)

        # 写接口（PUT）对已回收岗位不复活
        st, payload = self.http("PUT", "/api/jobs/" + jid, {"title": "试图复活"})
        self.assertEqual(st, 404)
        self.assertFalse(self.active_path(jid).exists())

        # 恢复：wrong token 403，right token 200
        st, payload = self.http("POST", "/api/jobs/restore", {"id": jid}, token="bad")
        self.assertEqual(st, 403)
        self.assertTrue(self.trash_path(jid).exists())
        st, payload = self.http("POST", "/api/jobs/restore", {"id": jid}, token=self.token)
        self.assertEqual(st, 200, payload)
        self.assertFalse(payload["already_active"])
        self.assertEqual(payload["job"]["id"], jid)
        self.assertTrue(self.active_path(jid).exists())
        self.assertEqual([j["id"] for j in jk.list_jobs()], [jid])
        st, payload = self.http("GET", "/api/trash")
        self.assertEqual(st, 200)
        self.assertEqual(payload["count"], 0)

    def test_http_restore_conflict_is_flat_409(self):
        j1, j2 = "job-http1", "job-http2"
        self.write_job(j2, url="https://example.invalid/job/job-http1", title="同名链接")
        jk.trash_job(j1)
        st, payload = self.http("POST", "/api/jobs/restore", {"id": j1}, token=self.token)
        self.assertEqual(st, 409, payload)
        self.assertEqual(payload["ok"], False)
        self.assertEqual(payload["code"], "url_conflict")
        self.assertEqual(payload["error"].count("正常岗位"), 1)
        self.assertEqual([c["id"] for c in payload["conflicts"]], [j2])
        self.assertFalse(self.active_path(j1).exists())
        self.assertTrue(self.trash_path(j1).exists())
        # 顶层扁平，没有包在 error 对象里；显式 keep_both 成功
        st, payload = self.http("POST", "/api/jobs/restore",
                                {"id": j1, "on_conflict": "keep_both"}, token=self.token)
        self.assertEqual(st, 200, payload)
        self.assertEqual(payload["on_conflict"], "keep_both")
        self.assertTrue(self.active_path(j1).exists())

    def test_http_error_codes_and_path_traversal(self):
        # 路径穿越 id 不会读写到 data 之外
        for raw in ("..%2F..%2Fetc%2Fpasswd", "..%2Fvictim", "bad%2Fid"):
            st, payload = self.http("GET", "/api/trash/" + raw)
            self.assertEqual(st, 400, (raw, payload))
            self.assertEqual(payload["code"], "bad_id")
            st, payload = self.http("POST", "/api/jobs/restore", {"id": urllib.parse.unquote(raw)},
                                    token=self.token)
            self.assertEqual(st, 400, (raw, payload))
            self.assertEqual(payload["code"], "bad_id")
        st, payload = self.http("POST", "/api/jobs/trash", {"id": "../victim"}, token=self.token)
        self.assertEqual(st, 400)
        self.assertEqual(payload["code"], "bad_id")
        st, payload = self.http("POST", "/api/jobs/trash", {"id": "job-nope"}, token=self.token)
        self.assertEqual(st, 404)
        self.assertEqual(payload["code"], "not_found")
        st, payload = self.http("POST", "/api/jobs/restore", {"id": "job-nope"}, token=self.token)
        self.assertEqual(st, 404)
        self.assertEqual(payload["code"], "trash_not_found")
        st, payload = self.http("GET", "/api/trash/job-nope")
        self.assertEqual(st, 404)
        self.assertEqual(payload["code"], "trash_not_found")
        st, payload = self.http("POST", "/api/jobs/restore", {"id": "job-http1"}, token=self.token)
        self.assertEqual(st, 409)
        self.assertEqual(payload["code"], "not_trashed")
        # 没有任何 DELETE 清空回收站的入口
        jk.trash_job("job-http1")
        st, payload, raw_data, ctype = self.http("DELETE", "/api/trash/job-http1", raw=True)
        self.assertEqual(st, 501)
        self.assertTrue(self.trash_path("job-http1").exists())
        self.assertFalse(self.active_path("job-http1").exists())

    def test_http_trash_conflict_returns_existing_file_untouched(self):
        jid = "job-http1"
        # 预先在回收站中造一个同 id 文件（不同内容），移入必须拒绝且不覆盖
        self.trash_path(jid).parent.mkdir(parents=True, exist_ok=True)
        self.trash_path(jid).write_text("pre-existing", encoding="utf-8")
        active_before = self.active_path(jid).read_bytes()
        st, payload = self.http("POST", "/api/jobs/trash", {"id": jid}, token=self.token)
        self.assertEqual(st, 409, payload)
        self.assertEqual(payload["code"], "trash_conflict")
        self.assertEqual(self.trash_path(jid).read_text(encoding="utf-8"), "pre-existing")
        self.assertEqual(self.active_path(jid).read_bytes(), active_before)

    def test_http_trash_html_route_exists_without_error(self):
        jk.UI.mkdir(parents=True, exist_ok=True)
        (jk.UI / "trash.html").write_text("<!doctype html><title>回收站</title>", encoding="utf-8")
        st, payload, data, ctype = self.http("GET", "/trash", raw=True)
        self.assertEqual(st, 200)
        self.assertIn("text/html", ctype)
        self.assertIn("回收站", data.decode("utf-8"))
        (jk.UI / "trash.html").unlink()
        st, payload, data, ctype = self.http("GET", "/trash", raw=True)
        self.assertEqual(st, 404)

    def test_http_review_writes_blocked_for_trashed_job(self):
        jid = "job-http1"
        jk.trash_job(jid)
        for action in ("save", "reject", "restore", "settings", "export", "facts-sync"):
            mock_dispatch = mock.Mock(return_value={"ok": True, "action": action})
            with mock.patch.object(jrv, "api_dispatch", mock_dispatch):
                st, payload = self.http("POST", "/api/review/" + action,
                                        {"job": jid}, token=self.token)
            self.assertEqual(st, 409, (action, payload))
            self.assertEqual(payload["code"], "job_trashed")
            mock_dispatch.assert_not_called()
        # 读动作放行（由 jrv 自己检查）
        for action in ("get", "check", "preview", "facts"):
            mock_dispatch = mock.Mock(return_value={"ok": True, "action": action})
            with mock.patch.object(jrv, "api_dispatch", mock_dispatch):
                st, payload = self.http("POST", "/api/review/" + action,
                                        {"job": jid, "token": self.token})
            self.assertEqual(st, 200, (action, payload))
            mock_dispatch.assert_called_once()
        # 恢复后写动作放行
        jk.restore_job(jid)
        mock_dispatch = mock.Mock(return_value={"ok": True, "saved": True})
        with mock.patch.object(jrv, "api_dispatch", mock_dispatch):
            st, payload = self.http("POST", "/api/review/save", {"job": jid}, token=self.token)
        self.assertEqual(st, 200, payload)
        mock_dispatch.assert_called_once()

    def test_ai_stream_late_result_after_trash_and_restore_is_rejected(self):
        """真实 SSE 流：AI 生成中岗位被移入再恢复，完成时只发 error、不写产物。"""
        jid = "job-http1"
        pdf = jk.RESUMES / (jid + ".pdf")
        pdf.write_bytes(b"%PDF-OLD-USER-EXPORT")
        paths = [jk.REPORTS / (jid + ".md"), jk.RESUMES / (jid + ".md"),
                 jk.GREETINGS / (jid + ".md"), jk.INTERVIEW / (jid + ".md"), pdf]
        before = {p: p.read_bytes() for p in paths}

        def late_ai(kind, job, on_delta=None):
            # 用户把岗位移入回收站后又恢复；旧 AI 流稍后才返回
            jk.trash_job(jid)
            jk.restore_job(jid)
            if on_delta:
                on_delta("迟到的片段")
            return {"text": "迟到的 AI 报告正文", "model": "test-model",
                    "label": "岗位评估", "warnings": [], "usage": {}, "latency_ms": 1}

        def fresh_ai(kind, job, on_delta=None):
            if on_delta:
                on_delta("新的片段")
            return {"text": "恢复后重新生成的新报告", "model": "test-model",
                    "label": "岗位评估", "warnings": [], "usage": {}, "latency_ms": 1}

        calls = []

        def fake_ai(kind, job, on_delta=None):
            calls.append(kind)
            if len(calls) == 1:
                return late_ai(kind, job, on_delta=on_delta)
            return fresh_ai(kind, job, on_delta=on_delta)

        with mock.patch.object(jk.ja, "public_config", return_value={"model": "test-model"}), \
                mock.patch.object(jk.ja, "run_ai", side_effect=fake_ai), \
                mock.patch.object(jk.ja, "log_call") as log_mock:
            st, parsed, raw_data, ctype = self.http(
                "POST", "/api/ai/stream", {"id": jid, "kind": "report"},
                token=self.token, raw=True)
            self.assertEqual(st, 200)
            self.assertIn("text/event-stream", ctype)
            body = raw_data.decode("utf-8")
            self.assertIn('"type": "error"', body)
            self.assertIn("AI 生成期间", body)
            self.assertNotIn('"type": "done"', body)
            self.assertTrue(log_mock.called)
            for p in paths:
                self.assertEqual(p.read_bytes(), before[p], str(p))
            self.assertTrue(self.active_path(jid).exists())
            self.assertFalse(self.trash_path(jid).exists())

            # 恢复后重新发起的任务正常完成并可写
            st, parsed, raw_data, ctype = self.http(
                "POST", "/api/ai/stream", {"id": jid, "kind": "report"},
                token=self.token, raw=True)
            self.assertEqual(st, 200)
            body = raw_data.decode("utf-8")
            self.assertIn('"type": "done"', body)
            self.assertIn('"ok": true', body)
            self.assertNotIn('"type": "error"', body)
            report = (jk.REPORTS / (jid + ".md")).read_text(encoding="utf-8")
            self.assertIn("恢复后重新生成的新报告", report)
            self.assertEqual(pdf.read_bytes(), b"%PDF-OLD-USER-EXPORT")
            self.assertEqual((jk.GREETINGS / (jid + ".md")).read_bytes(), before[jk.GREETINGS / (jid + ".md")])

    def test_ai_run_trashed_job_returns_409_job_trashed(self):
        jid = "job-http1"
        jk.trash_job(jid)
        with mock.patch.object(jk.ja, "public_config", return_value={"model": "test-model"}), \
                mock.patch.object(jk.ja, "log_call"):
            st, payload = self.http("POST", "/api/ai/run", {"id": jid, "kind": "report"},
                                    token=self.token)
        self.assertEqual(st, 409, payload)
        self.assertEqual(payload.get("code"), "job_trashed")
        self.assertIn("回收站", payload.get("error", ""))
        self.assertFalse((jk.REPORTS / (jid + ".md")).read_text(encoding="utf-8").startswith("迟到的"))

    def test_http_review_requires_token_before_write_guard(self):
        jid = "job-http1"
        jk.trash_job(jid)
        mock_dispatch = mock.Mock(return_value={"ok": True})
        with mock.patch.object(jrv, "api_dispatch", mock_dispatch):
            st, payload = self.http("POST", "/api/review/save", {"job": jid})
        self.assertEqual(st, 403)
        mock_dispatch.assert_not_called()
        # 只读动作带着无效 token 也不放行写
        self.assertTrue(self.trash_path(jid).exists())

    def test_http_backup_download_and_merge_restore_preserves_trash(self):
        jid = "job-http2"
        self.write_job(jid)
        jk.trash_job(jid)
        st, payload, zip_bytes, ctype = self.http(
            "GET", "/api/backup/download?t=" + urllib.parse.quote(self.token), raw=True)
        self.assertEqual(st, 200)
        self.assertIn("zip", ctype)
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
        names = zf.namelist()
        self.assertTrue(any(n.endswith("data/trash/jobs/%s.json" % jid) for n in names), names)
        self.assertTrue(any(n.endswith("data/trash/meta/%s.json" % jid) for n in names), names)
        # 改成当前 active 版本，再用刚才含 trash 的备份 merge：会双写 → 409 且不写任何文件
        self.assertTrue(jk.restore_job(jid)["restored"])
        jk.update_job(jid, {"title": "当前 active 版本"})
        active_before = self.active_path(jid).read_bytes()
        body = {"data": base64.b64encode(zip_bytes).decode("ascii"), "mode": "merge",
                "dry_run": False, "token": self.token}
        st, payload = self.http("POST", "/api/backup/restore", body)
        self.assertEqual(st, 409, payload)
        self.assertFalse(payload.get("ok"))
        self.assertEqual(payload.get("code"), "backup_active_trash_conflict")
        self.assertEqual(payload.get("conflicts"), [jid])
        self.assertIn("同时在岗位库和回收站", payload.get("error", ""))
        self.assertEqual(self.active_path(jid).read_bytes(), active_before)
        self.assertFalse(self.trash_path(jid).exists())
        # dry_run 同样提前给出冲突，不写文件
        st, payload = self.http("POST", "/api/backup/restore", dict(body, dry_run=True))
        self.assertEqual(st, 409, payload)
        self.assertEqual(payload.get("code"), "backup_active_trash_conflict")
        self.assertEqual(self.active_path(jid).read_bytes(), active_before)
        # replace 备份中只有 trash 副本：移除当前 active，恢复回收站条目 → 无双写
        st, payload = self.http("POST", "/api/backup/restore", dict(body, mode="replace"))
        self.assertEqual(st, 200, payload)
        self.assertTrue(payload.get("ok"), payload)
        self.assertFalse(self.active_path(jid).exists())
        self.assertTrue(self.trash_path(jid).exists())
        entries = {e["id"]: e for e in jt.list_trash(jk.trash_dir(), jk.JOBS)["entries"]}
        self.assertEqual(entries[jid]["state"], "trashed")
        r = jk.restore_job(jid)
        self.assertTrue(r["restored"])
        self.assertTrue(self.active_path(jid).exists())
        self.assertFalse(self.trash_path(jid).exists())


class TrashConcurrencyTests(TrashBase):
    def _concurrent(self, n, fn):
        barrier = threading.Barrier(n)
        results = [None] * n

        def run(i):
            barrier.wait()
            try:
                results[i] = fn(i)
            except Exception as exc:  # noqa: BLE001
                results[i] = exc

        threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
        return results

    def test_concurrent_trash_only_one_succeeds(self):
        jid = "job-conc1"
        self.write_job(jid)
        res = self._concurrent(8, lambda i: jk.trash_job(jid))
        ok = [r for r in res if isinstance(r, dict)]
        errs = [r for r in res if isinstance(r, jt.TrashError)]
        self.assertEqual(len(ok), 1, res)
        self.assertEqual(len(errs), 7, res)
        for e in errs:
            self.assertEqual(e.status, 409)
            self.assertIn(e.code, ("already_trashed", "trash_conflict"))
        self.assertFalse(self.active_path(jid).exists())
        self.assertTrue(self.trash_path(jid).exists())
        self.assertEqual(len(jt.list_trash(jk.trash_dir(), jk.JOBS)["entries"]), 1)

    def test_concurrent_restore_only_one_succeeds(self):
        jid = "job-conc2"
        self.write_job(jid)
        jk.trash_job(jid)
        res = self._concurrent(8, lambda i: jk.restore_job(jid))
        ok = [r for r in res if isinstance(r, dict)]
        errs = [r for r in res if isinstance(r, jt.TrashError)]
        self.assertEqual(len(ok), 1, res)
        self.assertEqual(len(errs), 7, res)
        for e in errs:
            self.assertEqual(e.status, 409)
            self.assertEqual(e.code, "not_trashed")
        self.assertTrue(self.active_path(jid).exists())
        self.assertFalse(self.trash_path(jid).exists())
        self.assertEqual([j["id"] for j in jk.list_jobs()], [jid])

    def test_concurrent_trash_and_update_never_resurrects(self):
        for i in range(6):
            jid = "job-race%d" % i
            self.write_job(jid, title="原始标题")
            barrier = threading.Barrier(2)
            out = {}

            def do_trash():
                barrier.wait()
                try:
                    out["trash"] = jk.trash_job(jid)
                except Exception as exc:  # noqa: BLE001
                    out["trash_err"] = exc

            def do_update():
                barrier.wait()
                try:
                    out["update"] = jk.update_job(jid, {"title": "更新后标题"})
                except Exception as exc:  # noqa: BLE001
                    out["update_err"] = exc

            t1, t2 = threading.Thread(target=do_trash), threading.Thread(target=do_update)
            t1.start(); t2.start(); t1.join(20); t2.join(20)
            self.assertIn("trash", out, out)
            self.assertFalse(self.active_path(jid).exists(), out)
            self.assertTrue(self.trash_path(jid).exists(), out)
            trash_job = json.loads(self.trash_path(jid).read_text(encoding="utf-8"))
            if "update" in out:
                self.assertEqual(trash_job["title"], "更新后标题")
            else:
                self.assertIsInstance(out.get("update_err"), jt.JobTrashedError, out)
                self.assertEqual(trash_job["title"], "原始标题")
            # 恢复后仍能读取且没有本地写复活
            jk.restore_job(jid)
            self.assertEqual(jk.load_job(jid)["id"], jid)
            self.assertFalse(self.trash_path(jid).exists())

    def test_concurrent_capture_same_trashed_url_never_creates_new(self):
        jid = "job-conccap"
        url = "https://example.invalid/job/conccap"
        self.write_job(jid, url=url)
        jk.trash_job(jid)
        res = self._concurrent(6, lambda i: jk.capture({
            "url": url + "?utm_source=thread%d" % i, "title": "并发采集",
            "text": "并发采集正文" * 30}))
        self.assertTrue(all(isinstance(r, jt.TrashError) for r in res), res)
        for r in res:
            self.assertEqual(r.status, 409)
            self.assertEqual(r.code, "trashed_url_conflict")
        self.assertEqual([j["id"] for j in jk.list_jobs()], [])
        self.assertEqual(len(jt.list_trash(jk.trash_dir(), jk.JOBS)["entries"]), 1)
        self.assertTrue(self.trash_path(jid).exists())


class TrashBackupTests(TrashBase):
    def _zip_names(self, zbytes):
        return zipfile.ZipFile(io.BytesIO(zbytes)).namelist()

    def test_export_includes_trash_and_restore_modes_preserve_it(self):
        # 初始：A、B 都 active，先做一个不含回收站数据的旧备份
        self.write_job("job-bk-a", title="A 岗位")
        self.write_job("job-bk-b", title="B 岗位")
        self.make_artifacts("job-bk-b")
        old_backup = jops.export_backup_zip(base=self.base)
        old_names = self._zip_names(old_backup)
        self.assertFalse(any("data/trash/" in n for n in old_names), old_names)

        # B 进回收站后备份：必须包含 jobs 与 meta
        jk.trash_job("job-bk-b")
        b_art = {k: p.read_bytes() for k, p in self.make_artifacts("job-bk-b").items()}
        # 注意：上一行重新写入了产物，先删除以便验证备份不含/不动产物
        for k in ("report", "resume", "greeting", "interview"):
            (jk.KIND_DIR[k] / "job-bk-b.md").unlink()
        z = jops.export_backup_zip(base=self.base)
        names = self._zip_names(z)
        self.assertTrue(any(n.endswith("data/trash/jobs/job-bk-b.json") for n in names), names)
        self.assertTrue(any(n.endswith("data/trash/meta/job-bk-b.json") for n in names), names)
        self.assertFalse(any(n.endswith("data/reports/job-bk-b.md") for n in names), names)
        # 导出不移动/删除回收站文件
        self.assertTrue(self.trash_path("job-bk-b").exists())

        # 把 B 恢复并改成 active 新版本
        jk.restore_job("job-bk-b")
        jk.update_job("job-bk-b", {"title": "B 当前 active 新版本"})
        active_before = self.active_path("job-bk-b").read_bytes()

        # FUNC-02：merge 会把备份里的 trash 副本带回，与当前 active B 双写 → 拒绝且不写任何文件
        with self.assertRaises(jops.BackupConflictError) as cm:
            jops.restore_backup_zip(z, mode="merge", base=self.base)
        self.assertEqual(cm.exception.conflicts, ["job-bk-b"])
        self.assertIn("同时在岗位库和回收站", str(cm.exception))
        self.assertEqual(self.active_path("job-bk-b").read_bytes(), active_before)
        self.assertFalse(self.trash_path("job-bk-b").exists())
        self.assertFalse(any((jk.KIND_DIR[k] / "job-bk-b.md").exists()
                             for k in ("report", "resume", "greeting", "interview")))

        # replace：备份里仅含 trash 副本，当前 active B 被移走 → 无双写、只剩回收站条目
        res = jops.restore_backup_zip(z, mode="replace", base=self.base)
        self.assertTrue(res.get("ok"), res)
        self.assertFalse(self.active_path("job-bk-b").exists())
        self.assertTrue(self.active_path("job-bk-a").exists())
        self.assertEqual(jt.list_trash(jk.trash_dir(), jk.JOBS)["entries"][0]["state"], "trashed")
        self.assertTrue(self.trash_path("job-bk-b").exists())
        # 回收站里的 B 可正常恢复，且不丢产物引用
        r = jk.restore_job("job-bk-b")
        self.assertTrue(r["restored"])
        self.assertTrue(self.active_path("job-bk-b").exists())

        # 让 B 只存在回收站：旧备份（active B、无 trash scope）merge 会双写 → 拒绝
        jk.trash_job("job-bk-b")
        trash_before = self.trash_path("job-bk-b").read_bytes()
        with self.assertRaises(jops.BackupConflictError) as cm:
            jops.restore_backup_zip(old_backup, mode="merge", base=self.base)
        self.assertEqual(cm.exception.conflicts, ["job-bk-b"])
        self.assertFalse(self.active_path("job-bk-b").exists())
        self.assertEqual(self.trash_path("job-bk-b").read_bytes(), trash_before)
        # replace 旧备份：备份无 data/trash scope，当前回收站保留；不能创建 active B → 拒绝
        with self.assertRaises(jops.BackupConflictError) as cm:
            jops.restore_backup_zip(old_backup, mode="replace", base=self.base)
        self.assertEqual(cm.exception.conflicts, ["job-bk-b"])
        self.assertFalse(self.active_path("job-bk-b").exists())
        self.assertEqual(self.trash_path("job-bk-b").read_bytes(), trash_before)

        # 用户先把 B 从回收站恢复（只留一份）后，旧备份 merge 可正常执行
        r = jk.restore_job("job-bk-b")
        self.assertTrue(r["restored"])
        res = jops.restore_backup_zip(old_backup, mode="merge", base=self.base)
        self.assertTrue(res.get("ok"), res)
        self.assertTrue(self.active_path("job-bk-b").exists())
        self.assertFalse(self.trash_path("job-bk-b").exists())

        # 与本次备份无关的当前回收站数据在 merge 中仍被保留
        self.write_job("job-bk-c", title="C 岗位")
        jk.trash_job("job-bk-c")
        c_trash_before = self.trash_path("job-bk-c").read_bytes()
        res = jops.restore_backup_zip(old_backup, mode="merge", base=self.base)
        self.assertTrue(res.get("ok"), res)
        self.assertEqual(self.trash_path("job-bk-c").read_bytes(), c_trash_before)

        # replace 旧备份（此时无冲突）：替换 data/jobs；备份无 data/trash scope，当前回收站数据保留
        res = jops.restore_backup_zip(old_backup, mode="replace", base=self.base)
        self.assertTrue(res.get("ok"), res)
        self.assertTrue(self.trash_path("job-bk-c").exists())
        self.assertEqual(self.trash_path("job-bk-c").read_bytes(), c_trash_before)
        self.assertTrue(self.active_path("job-bk-b").exists())

    def test_backup_does_not_follow_artifacts_or_trash_symlinks(self):
        self.write_job("job-bk-s1")
        self.make_artifacts("job-bk-s1")
        victim = self.root / "secret.txt"
        victim.write_text("SECRET-MARKER", encoding="utf-8")
        # 回收站中的符号链接不应被导出
        self.trash_path("job-bk-link").parent.mkdir(parents=True, exist_ok=True)
        os.symlink(victim, self.trash_path("job-bk-link"))
        # 产物路径若被替换为符号链接，备份不跟随（ops 既有行为）
        (jk.REPORTS / "job-bk-s1.md").unlink()
        os.symlink(victim, jk.REPORTS / "job-bk-s1.md")
        z = jops.export_backup_zip(base=self.base)
        zf = zipfile.ZipFile(io.BytesIO(z))
        names = zf.namelist()
        self.assertFalse(any("job-bk-link" in n for n in names), names)
        self.assertFalse(any("/data/reports/" in n for n in names), names)
        # 其他正常产物照常备份（未被误伤）
        self.assertTrue(any(n.endswith("data/greetings/job-bk-s1.md") for n in names), names)
        leaked = any(b"SECRET-MARKER" in zf.read(n) for n in names)
        self.assertFalse(leaked, names)


if __name__ == "__main__":
    unittest.main()
