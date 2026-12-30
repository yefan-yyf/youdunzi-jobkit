"""task-90 备份/恢复回归：SEC-02/04/10/11 与 FUNC-02（含 HTTP 409 接线）。

全部用临时 base 目录，不读写正式 data/profile。
"""
import base64
import http.client
import io
import json
import os
import stat
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

import jobkit as jk
import jobkit_ops as jo

TOKEN = "test-token-0123456789abcdef"
ROOT = "jobkit-backup-test"


def _zip(files, *, manifest=True):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if manifest:
            meta = {"format": jo.BACKUP_FORMAT, "version": jo.BACKUP_VERSION,
                    "file_count": len(files), "created_at": "2026-12-27T10:00:00+08:00",
                    "root": ROOT, "skipped": [], "warnings": []}
            zf.writestr(ROOT + "/manifest.json", json.dumps(meta, ensure_ascii=False))
        for rel, raw in files.items():
            zf.writestr(ROOT + "/" + rel, raw)
    return buf.getvalue()


def _job(jid):
    return json.dumps({"id": jid, "title": "合成岗位 " + jid}, ensure_ascii=False).encode("utf-8")


class _QuietHandler(jk.Handler):
    def log_message(self, *args, **kwargs):
        return


class OpsBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="jobkit-ops-")
        self.base = Path(self.tmp.name) / "workbench"
        (self.base / "data").mkdir(parents=True)
        (self.base / "profile").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _names(self, data):
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            return zf.namelist()


class BackupAllowlistTests(OpsBase):
    def test_unknown_data_item_is_skipped_with_warning(self):
        jobs = self.base / "data" / "jobs"
        jobs.mkdir(parents=True)
        (jobs / "job-abc123.json").write_bytes(_job("job-abc123"))
        (self.base / "data" / "mystery-secret.txt").write_text("sentinel", encoding="utf-8")
        hidden = self.base / "data" / "private_notes"
        hidden.mkdir()
        (hidden / "x.txt").write_text("sentinel2", encoding="utf-8")
        (self.base / "data" / "ai_config.json").write_text('{"api_key":"sentinel"}', encoding="utf-8")
        (self.base / "data" / "crm.json").write_text('{"contacts":[]}', encoding="utf-8")

        data = jo.export_backup_zip(self.base)
        summary = jo.backup_summary(data)
        paths = {f["path"] for f in summary["files"]}
        self.assertIn("data/jobs/job-abc123.json", paths)
        self.assertIn("data/crm.json", paths)       # 旧版 CRM 单文件仍在正向清单内
        self.assertNotIn("data/mystery-secret.txt", paths)
        self.assertNotIn("data/private_notes/x.txt", paths)
        self.assertNotIn("data/ai_config.json", paths)
        warns = "\n".join(summary["warnings"])
        self.assertIn("已跳过未登记的数据项", warns)
        self.assertIn("data/mystery-secret.txt", warns)
        self.assertIn("data/private_notes", warns)
        # 恢复端仍不接受未知文件，不会因 export 放宽白名单而带回未登记项
        with self.assertRaises(jo.BackupError):
            jo._prepare_restore(_zip({"data/mystery-secret.txt": b"x"}, manifest=False))


class EntryBudgetTests(OpsBase):
    def test_entry_budget_includes_manifest_and_roundtrips(self):
        old = jo.MAX_ZIP_ENTRIES
        jo.MAX_ZIP_ENTRIES = 5
        try:
            jobs = self.base / "data" / "jobs"
            jobs.mkdir(parents=True)
            for i in range(4):
                (jobs / ("job-%05d.json" % i)).write_bytes(_job("job-%05d" % i))
            resumes = self.base / "data" / "resumes"
            resumes.mkdir(parents=True)
            (resumes / "resume.pdf").write_bytes(b"%PDF-1.4 synthetic")

            data = jo.export_backup_zip(self.base)
            names = self._names(data)
            self.assertEqual(len(names), 5)  # 4 个数据文件 + 1 个 manifest
            summary = jo.backup_summary(data)
            self.assertEqual(summary["file_count"], 4)
            self.assertIn("resume.pdf", " ".join(x["path"] for x in summary["skipped"]))
            # 本应用自己导出的包必须能被恢复（含共享的条目上限校验）
            target = Path(self.tmp.name) / "target"
            target.mkdir()
            result = jo.restore_backup_zip(data, mode="replace", base=target)
            self.assertEqual(result["restored_files"], 4)
            self.assertTrue((target / "data" / "jobs" / "job-00000.json").is_file())

            # 超过（含 manifest 的）预算则导出直接失败，而不是造出恢复端拒绝的包
            (jobs / "job-00005.json").write_bytes(_job("job-00005"))
            with self.assertRaises(jo.BackupError) as cm:
                jo.export_backup_zip(self.base)
            self.assertIn("ZIP 条目数上限 5", str(cm.exception))
        finally:
            jo.MAX_ZIP_ENTRIES = old


class SnapshotCoverageTests(OpsBase):
    def test_replace_refused_when_old_pdf_cannot_be_snapshotted(self):
        jobs = self.base / "data" / "jobs"
        jobs.mkdir(parents=True)
        (jobs / "job-old.json").write_bytes(_job("job-old"))
        big = jobs / "old.pdf"
        with open(big, "wb") as f:
            f.truncate(21 * 1024 * 1024)  # 稀疏 PDF，仅 stat 大小，无需真写 21MB
        backup = _zip({"data/jobs/job-new.json": _job("job-new")})
        epoch = jo.restore_epoch(self.base)

        with self.assertRaises(jo.BackupError) as cm:
            jo.restore_backup_zip(backup, mode="replace", base=self.base)
        msg = str(cm.exception)
        self.assertIn("data/jobs/old.pdf", msg)
        self.assertIn("原目录未改动", msg)
        # 写盘前就拒绝：旧文件、无新文件、无快照、代际未递增
        self.assertEqual((jobs / "job-old.json").read_bytes(), _job("job-old"))
        self.assertFalse((jobs / "job-new.json").exists())
        self.assertFalse((self.base / "data" / "backups").exists())
        self.assertEqual(jo.restore_epoch(self.base), epoch)

    def test_merge_refused_when_overwritten_big_file_not_in_snapshot(self):
        jobs = self.base / "data" / "jobs"
        jobs.mkdir(parents=True)
        big = jobs / "job-big.json"
        with open(big, "wb") as f:
            f.truncate(21 * 1024 * 1024)
        before = big.stat().st_size
        backup = _zip({"data/jobs/job-big.json": _job("job-big")})
        with self.assertRaises(jo.BackupError) as cm:
            jo.restore_backup_zip(backup, mode="merge", base=self.base)
        msg = str(cm.exception)
        self.assertIn("无法生成完整快照", msg)
        self.assertIn("原目录未改动", msg)
        self.assertEqual(big.stat().st_size, before)  # 未被小文件覆盖
        self.assertFalse((self.base / "data" / "backups").exists())


class SnapshotPermissionTests(OpsBase):
    def test_snapshot_dir_0700_and_zip_0600(self):
        jobs = self.base / "data" / "jobs"
        jobs.mkdir(parents=True)
        (jobs / "job-abc123.json").write_bytes(_job("job-abc123"))
        bdir = self.base / "data" / "backups"
        bdir.mkdir(mode=0o755)
        os.chmod(bdir, 0o755)
        old_umask = os.umask(0o022)
        try:
            snap = jo._snapshot(self.base)
        finally:
            os.umask(old_umask)
        path = self.base / snap["path"]
        self.assertTrue(path.is_file())
        self.assertEqual(stat.S_IMODE(bdir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        names = self._names(path.read_bytes())
        self.assertTrue(any(n.endswith("/data/jobs/job-abc123.json") for n in names))
        self.assertFalse(any(n.endswith(".tmp") for n in names))
        self.assertEqual([p.name for p in bdir.iterdir()], [path.name])


class ActiveTrashConflictTests(OpsBase):
    def test_merge_conflict_with_current_trash_refuses_before_writes(self):
        trash = self.base / "data" / "trash" / "jobs"
        trash.mkdir(parents=True)
        (trash / "job-dup.json").write_bytes(_job("job-dup"))
        backup = _zip({"data/jobs/job-dup.json": _job("job-dup"),
                       "data/reports/job-dup.md": "# report".encode("utf-8")})
        epoch = jo.restore_epoch(self.base)
        with self.assertRaises(jo.BackupConflictError) as cm:
            jo.restore_backup_zip(backup, mode="merge", base=self.base)
        exc = cm.exception
        self.assertEqual(exc.conflicts, ["job-dup"])
        self.assertIn("job-dup", str(exc))
        self.assertIn("同时在岗位库和回收站", str(exc))
        self.assertFalse((self.base / "data" / "jobs" / "job-dup.json").exists())
        self.assertFalse((self.base / "data" / "reports" / "job-dup.md").exists())
        self.assertFalse((self.base / "data" / "backups").exists())
        self.assertEqual(jo.restore_epoch(self.base), epoch)
        # 也覆盖 409 的 HTTP 契约
        self.assertEqual(getattr(exc, "status", None), 409)

    def test_merge_conflict_when_backup_contains_both_sides(self):
        backup = _zip({"data/jobs/job-both.json": _job("job-both"),
                       "data/trash/jobs/job-both.json": _job("job-both")})
        with self.assertRaises(jo.BackupConflictError) as cm:
            jo.restore_backup_zip(backup, mode="merge", base=self.base)
        self.assertEqual(cm.exception.conflicts, ["job-both"])
        self.assertFalse((self.base / "data" / "jobs" / "job-both.json").exists())
        self.assertFalse((self.base / "data" / "trash" / "jobs" / "job-both.json").exists())

    def test_existing_unrelated_conflict_does_not_block_other_restores(self):
        jobs = self.base / "data" / "jobs"
        trash = self.base / "data" / "trash" / "jobs"
        jobs.mkdir(parents=True)
        trash.mkdir(parents=True)
        (jobs / "job-existing.json").write_bytes(_job("job-existing"))
        (trash / "job-existing.json").write_bytes(_job("job-existing"))
        backup = _zip({"data/reports/job-ready.md": "# ready".encode("utf-8")})
        result = jo.restore_backup_zip(backup, mode="merge", base=self.base)
        self.assertEqual(result["restored_files"], 1)
        self.assertTrue((self.base / "data" / "reports" / "job-ready.md").is_file())
        # 未触碰的旧冲突原样保留，不会被恢复流程偷偷删掉
        self.assertTrue((jobs / "job-existing.json").is_file())
        self.assertTrue((trash / "job-existing.json").is_file())

    def test_replace_conflict_when_trash_holds_same_id(self):
        trash = self.base / "data" / "trash" / "jobs"
        trash.mkdir(parents=True)
        (trash / "job-r.json").write_bytes(_job("job-r"))
        backup = _zip({"data/jobs/job-r.json": _job("job-r")})
        with self.assertRaises(jo.BackupConflictError) as cm:
            jo.restore_backup_zip(backup, mode="replace", base=self.base)
        self.assertEqual(cm.exception.conflicts, ["job-r"])
        self.assertFalse((self.base / "data" / "jobs" / "job-r.json").exists())
        self.assertTrue((trash / "job-r.json").is_file())


class BackupConflictHttpTests(OpsBase):
    def setUp(self):
        super().setUp()
        self.saved_base = jo.BASE
        self.saved_token_file = jk.TOKEN_FILE
        self.saved_data = jk.DATA
        jo.BASE = self.base
        token_file = self.base / "data" / ".capture_token"
        token_file.write_text(TOKEN + "\n", encoding="utf-8")
        jk.TOKEN_FILE = token_file
        jk.DATA = self.base / "data"
        trash = self.base / "data" / "trash" / "jobs"
        trash.mkdir(parents=True)
        (trash / "job-dup.json").write_bytes(_job("job-dup"))
        self.server = jk.ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        try:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=5)
        finally:
            jo.BASE = self.saved_base
            jk.TOKEN_FILE = self.saved_token_file
            jk.DATA = self.saved_data
            super().tearDown()

    def test_http_restore_conflict_returns_409_with_conflicts(self):
        backup = _zip({"data/jobs/job-dup.json": _job("job-dup")})
        body = json.dumps({"data": base64.b64encode(backup).decode("ascii"),
                           "mode": "merge", "token": TOKEN},
                          ensure_ascii=False).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", "/api/backup/restore", body=body,
                     headers={"Host": "127.0.0.1:%d" % self.port,
                              "Content-Type": "application/json",
                              "Connection": "close"})
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        obj = json.loads(raw.decode("utf-8"))
        self.assertEqual(resp.status, 409, obj)
        self.assertEqual(obj.get("code"), "backup_active_trash_conflict")
        self.assertEqual(obj.get("conflicts"), ["job-dup"])
        self.assertIn("job-dup", obj.get("error", ""))
        self.assertFalse((self.base / "data" / "jobs" / "job-dup.json").exists())
        self.assertFalse((self.base / "data" / "backups").exists())


if __name__ == "__main__":
    unittest.main()
