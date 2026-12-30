# -*- coding: utf-8 -*-
"""task-21：回收站根目录 / 审计日志的符号链接边界测试。

全部使用 tempfile 临时目录里的模拟数据；不读写真实 profile/data，不联网，
不启动正式服务。运行：
    python3 -m unittest tests.test_trash_paths_extra -v
"""
import datetime as dt
import json
import os
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit as jk  # noqa: E402
import jobkit_trash as jt  # noqa: E402
from tests.test_trash import TrashBase, _job  # noqa: E402


class TrashPathBoundaryTests(TrashBase):
    def outside(self):
        p = self.root / "outside-task21"
        p.mkdir(exist_ok=True)
        return p

    def assertBadDir(self, fn, *args, **kwargs):
        with self.assertRaises(jt.TrashError) as cm:
            fn(*args, **kwargs)
        self.assertEqual(
            (cm.exception.status, cm.exception.code), (500, "bad_dir"), str(cm.exception))
        self.assertIn("符号链接", str(cm.exception))
        return cm.exception

    def snapshot(self, root):
        """只比较普通文件内容；root 下没有目录/链接参与。"""
        return {
            p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file() and not p.is_symlink()
        }

    def test_symlinked_trash_root_is_rejected_without_reading_or_writing_target(self):
        jid = "job-root21"
        self.write_job(jid)
        active = jk.JOBS / (jid + ".json")
        active_before = active.read_bytes()

        outside = self.outside()
        target = outside / "linked-trash"
        (target / "jobs").mkdir(parents=True)
        (target / "meta").mkdir()
        # 目标里有像物业态一样的条目，若未拦截，list/get 会读取、restore 会改动。
        decoy = _job("job-decoy21")
        decoy_path = target / "jobs" / "job-decoy21.json"
        decoy_path.write_text(json.dumps(decoy, ensure_ascii=False), encoding="utf-8")
        (target / "log.jsonl").write_text(
            json.dumps({"at": "2026-12-26T00:00:00+08:00", "action": "trash",
                        "id": "job-decoy21"}) + "\n", encoding="utf-8")
        before = self.snapshot(outside)

        tdir = jk.trash_dir()
        if tdir.is_symlink() or tdir.is_file():
            tdir.unlink()
        elif tdir.exists():
            shutil.rmtree(tdir)
        tdir.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, tdir)
        self.assertTrue(tdir.is_symlink())

        started = (dt.datetime.now().astimezone()
                   - dt.timedelta(seconds=5)).isoformat(timespec="microseconds")
        self.assertBadDir(jt._trash_dirs, tdir)
        self.assertBadDir(jt.list_trash, tdir, jk.JOBS)
        self.assertBadDir(jt.get_trash_entry, "job-decoy21", tdir, jk.JOBS)
        self.assertBadDir(jt.load_trash_jobs, tdir)
        self.assertBadDir(jt.trash_url_index, tdir)
        self.assertBadDir(jt.trash_has, tdir, jid)
        self.assertBadDir(jt.trash_job, jid, jobs_dir=jk.JOBS, trash_dir=tdir)
        self.assertBadDir(jt.restore_job, jid, jobs_dir=jk.JOBS, trash_dir=tdir)
        self.assertBadDir(jt.job_trashed_since, tdir, "job-decoy21", started)
        # 尾斜杠 / 字符串形式也不能绕过根检查。
        self.assertBadDir(jt.list_trash, str(tdir) + os.sep, jk.JOBS)

        self.assertTrue(tdir.is_symlink())
        self.assertEqual(active.read_bytes(), active_before)
        self.assertEqual(self.snapshot(outside), before)

    def test_dangling_symlinked_root_does_not_create_outside_dirs(self):
        jid = "job-root22"
        self.write_job(jid)
        outside = self.outside()
        target = outside / "missing-trash"
        tdir = jk.trash_dir()
        if tdir.is_symlink() or tdir.is_file():
            tdir.unlink()
        elif tdir.exists():
            shutil.rmtree(tdir)
        os.symlink(target, tdir)
        self.assertBadDir(jt.trash_job, jid, jobs_dir=jk.JOBS, trash_dir=tdir)
        self.assertFalse(target.exists())
        self.assertFalse(target.is_symlink())
        self.assertTrue((jk.JOBS / (jid + ".json")).is_file())
        self.assertFalse((tdir / "jobs").exists())  # 不透过悬空链接建目录

    def test_append_log_refuses_symlinked_root_even_when_called_directly(self):
        outside = self.outside()
        target = outside / "linked-root"
        target.mkdir()
        victim = target / "log.jsonl"
        victim.write_text("KEEP-ROOT-LOG\n", encoding="utf-8")
        before = victim.read_bytes()
        link = outside / "root-link"
        os.symlink(target, link)

        jt._append_log(link, {"at": "2026-12-26T10:00:00+08:00",
                              "action": "trash", "id": "job-direct21"})
        self.assertEqual(victim.read_bytes(), before)

    def test_symlinked_log_is_not_followed_and_trash_restore_still_work(self):
        jid1 = "job-log21a"
        jid2 = "job-log21b"
        self.write_job(jid1)
        self.write_job(jid2)
        outside = self.outside()
        victim = outside / "victim-log.jsonl"
        victim.write_text("KEEP-THIS-LINE\n", encoding="utf-8")

        log = jk.trash_dir() / "log.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(victim, log)
        self.assertTrue(log.is_symlink())

        # 直接调用底层日志也不能写到链接目标。
        jt._append_log(jk.trash_dir(), {"at": "2026-12-26T10:00:00+08:00",
                                        "action": "trash", "id": "job-direct22"})
        self.assertEqual(victim.read_text(encoding="utf-8"), "KEEP-THIS-LINE\n")

        # 外部日志即使有匹配 id 的“回收事件”，也只读审计不得追随链接误判。
        now = dt.datetime.now().astimezone()
        since = (now - dt.timedelta(seconds=5)).isoformat(timespec="microseconds")
        external_event = {"at": now.isoformat(timespec="seconds"),
                          "logged_at": now.isoformat(timespec="microseconds"),
                          "action": "trash", "id": "job-ext21"}
        with open(victim, "a", encoding="utf-8") as f:
            f.write(json.dumps(external_event, ensure_ascii=False) + "\n")
        before = victim.read_bytes()
        self.assertFalse(jt.job_trashed_since(jk.trash_dir(), "job-ext21", since))

        # 日志不可写不能影响主操作：移入成功、目标文件未动、链接仍在。
        jk.trash_job(jid1)
        self.assertTrue((jk.trash_dir() / "jobs" / (jid1 + ".json")).is_file())
        self.assertFalse((jk.JOBS / (jid1 + ".json")).exists())
        self.assertTrue(log.is_symlink())
        self.assertEqual(victim.read_bytes(), before)

        # 恢复同样不被坏日志影响，也不追随写外部。
        jk.restore_job(jid1)
        self.assertTrue((jk.JOBS / (jid1 + ".json")).is_file())
        self.assertFalse((jk.trash_dir() / "jobs" / (jid1 + ".json")).exists())
        self.assertTrue(log.is_symlink())
        self.assertEqual(victim.read_bytes(), before)

    def test_dangling_symlinked_log_does_not_create_outside_file(self):
        jid = "job-log23"
        self.write_job(jid)
        outside = self.outside()
        target = outside / "missing-log.jsonl"
        log = jk.trash_dir() / "log.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, log)
        self.assertTrue(log.is_symlink())

        jk.trash_job(jid)
        self.assertFalse(target.exists())
        self.assertFalse(target.is_symlink())
        self.assertTrue((jk.trash_dir() / "jobs" / (jid + ".json")).is_file())
        self.assertFalse((jk.JOBS / (jid + ".json")).exists())
        self.assertTrue(log.is_symlink())

    def test_real_or_missing_trash_root_is_not_overblocked(self):
        jid = "job-root24"
        self.write_job(jid)
        # 正常存在但为空：根检查不能误伤，字符串尾斜杠也可用。
        self.assertEqual(jt.list_trash(str(jk.trash_dir()) + os.sep, jk.JOBS)["entries"], [])
        # 整个 data/trash 还不存在时仍允许首次移入并创建目录。
        if jk.trash_dir().exists():
            shutil.rmtree(jk.trash_dir())
        self.assertFalse(jk.trash_dir().exists())
        res = jk.trash_job(jid)
        self.assertEqual(res["id"], jid)
        self.assertTrue((jk.trash_dir() / "jobs" / (jid + ".json")).is_file())
        self.assertTrue((jk.trash_dir() / "log.jsonl").is_file())
        self.assertFalse((jk.trash_dir() / "log.jsonl").is_symlink())
        jk.restore_job(jid)
        self.assertTrue((jk.JOBS / (jid + ".json")).is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
