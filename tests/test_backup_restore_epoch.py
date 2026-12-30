# -*- coding: utf-8 -*-
"""备份恢复代际与恢复锁顺序测试。

全部在临时目录里造最小工作台，不使用真实 data/ 或 profile/ 数据。
运行：python3 -B -m unittest tests.test_backup_restore_epoch -v
"""
import io
import json
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_ops as ops  # noqa: E402
import jobkit_trash as jtrash  # noqa: E402


def _put(base, rel, content):
    path = Path(base) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    elif isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _populate(base):
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    _put(base, "data/jobs/j1.json", {
        "id": "j1", "title": "临时岗位", "status": "待评估",
        "jd": "这是临时测试岗位的 JD，不来自真实数据。",
    })
    _put(base, "data/reports/j1.md", "# 临时报告")
    _put(base, "profile/事实底稿.md", "# 临时事实底稿\n仅测试")
    return base


class RestoreEpochTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-restore-epoch-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.source = _populate(self.tmp / "source")
        self.zdata = ops.export_backup_zip(base=self.source)

    def _target(self, name="target"):
        return _populate(self.tmp / name)

    def test_dry_run_does_not_increment_or_write(self):
        target = self._target()
        before = {p.relative_to(target).as_posix(): p.read_bytes()
                  for p in target.rglob("*") if p.is_file()}
        (target / "data/jobs/j1.json").write_text('{"id":"j1","title":"旧值"}', encoding="utf-8")
        before["data/jobs/j1.json"] = (target / "data/jobs/j1.json").read_bytes()

        self.assertEqual(ops.restore_epoch(target), 0)
        result = ops.restore_backup_zip(self.zdata, mode="merge", dry_run=True, base=target)

        self.assertTrue(result["dry_run"])
        self.assertEqual(ops.restore_epoch(target), 0)
        self.assertEqual(before["data/jobs/j1.json"],
                         (target / "data/jobs/j1.json").read_bytes())
        self.assertFalse((target / "data/backups").exists())
        self.assertEqual(list(target.glob(".jobkit-restore-*")), [])

    def test_invalid_requests_fail_before_epoch_bump(self):
        target = self._target()
        with self.assertRaises(ops.BackupError):
            ops.restore_backup_zip(b"not-a-zip", base=target)
        self.assertEqual(ops.restore_epoch(target), 0)

        with self.assertRaises(ops.BackupError):
            ops.restore_backup_zip(self.zdata, mode="unknown", base=target)
        self.assertEqual(ops.restore_epoch(target), 0)

    def test_merge_conflict_fails_before_epoch_bump(self):
        target = self.tmp / "conflict"
        (target / "data").mkdir(parents=True)
        (target / "data/jobs").write_text("当前是文件，无法作为目录", encoding="utf-8")
        with self.assertRaises(ops.BackupError):
            ops.restore_backup_zip(self.zdata, mode="merge", base=target)
        self.assertEqual(ops.restore_epoch(target), 0)

    def test_failure_after_bump_keeps_generation(self):
        target = self._target()
        self.assertEqual(ops.restore_epoch(target), 0)

        # _snapshot 是第一次写盘；它失败时也已跨过递增点。
        with mock.patch.object(ops, "_snapshot", side_effect=ops.BackupError("模拟快照失败")):
            with self.assertRaises(ops.BackupError):
                ops.restore_backup_zip(self.zdata, mode="merge", base=target)
        self.assertEqual(ops.restore_epoch(target), 1)

        # 落盘阶段失败同样不回滚。
        with mock.patch.object(ops, "_apply_merge", side_effect=ops.BackupError("模拟落盘失败")):
            with self.assertRaises(ops.BackupError):
                ops.restore_backup_zip(self.zdata, mode="merge", base=target)
        self.assertEqual(ops.restore_epoch(target), 2)

        # 失败后仍可正常恢复，代际继续递增。
        result = ops.restore_backup_zip(self.zdata, mode="merge", base=target)
        self.assertTrue(result["ok"])
        self.assertEqual(ops.restore_epoch(target), 3)
        self.assertEqual((target / "data/jobs/j1.json").read_bytes(),
                         (self.source / "data/jobs/j1.json").read_bytes())

    def test_real_restore_increments_only_its_resolved_base(self):
        target = self._target("target-a")
        other = self._target("target-b")
        alias = self.tmp / "target-a-alias"
        alias.symlink_to(target, target_is_directory=True)
        self.assertEqual(ops.restore_epoch(target), 0)
        self.assertEqual(ops.restore_epoch(other), 0)

        result = ops.restore_backup_zip(self.zdata, mode="merge", base=alias)

        self.assertTrue(result["ok"])
        self.assertEqual(ops.restore_epoch(target), 1)
        self.assertEqual(ops.restore_epoch(alias), 1)
        self.assertEqual(ops.restore_epoch(str(target) + "/."), 1)
        self.assertEqual(ops.restore_epoch(other), 0)
        self.assertEqual(ops.restore_epoch(self.source), 0)

        ops.restore_backup_zip(self.zdata, mode="replace", base=target)
        self.assertEqual(ops.restore_epoch(target), 2)
        self.assertEqual(ops.restore_epoch(other), 0)

    def test_default_base_argument_is_read_only(self):
        self.assertEqual(ops.restore_epoch(), ops.restore_epoch(base=ops.BASE))
        self.assertIsInstance(ops.restore_epoch(), int)

    def test_actual_restore_locks_trash_then_restore_lock(self):
        target = self._target()
        events = []

        class RecordingLock:
            def __init__(self, name):
                self.name = name

            def __enter__(self):
                events.append("enter:" + self.name)
                return self

            def __exit__(self, exc_type, exc, tb):
                events.append("exit:" + self.name)
                return False

        with mock.patch.object(ops.jtrash, "LOCK", RecordingLock("trash")), \
                mock.patch.object(ops, "_RESTORE_LOCK", RecordingLock("restore")):
            result = ops.restore_backup_zip(self.zdata, mode="merge", base=target)

        self.assertTrue(result["ok"])
        self.assertEqual(events, [
            "enter:trash", "enter:restore", "exit:restore", "exit:trash",
        ])

    def test_restore_epoch_waits_for_trash_lock(self):
        target = self._target()
        entered = threading.Event()
        release = threading.Event()

        def hold_trash_lock():
            with jtrash.LOCK:
                entered.set()
                release.wait(5)

        holder = threading.Thread(target=hold_trash_lock, daemon=True)
        holder.start()
        self.assertTrue(entered.wait(2), "持锁线程未启动")
        executor = ThreadPoolExecutor(max_workers=1)
        try:
            future = executor.submit(ops.restore_epoch, target)
            time.sleep(0.15)
            self.assertFalse(future.done(), "restore_epoch 必须等待 jtrash.LOCK")
            release.set()
            self.assertEqual(future.result(timeout=3), 0)
            self.assertFalse(future.cancelled())
        finally:
            release.set()
            executor.shutdown(wait=True)
            holder.join(3)
        self.assertEqual(ops.restore_epoch(target), 0)

    def test_restore_epoch_waits_for_inflight_restore_and_sees_new_value(self):
        target = self._target()
        entered = threading.Event()
        release = threading.Event()
        original_apply = ops._apply_merge

        def slow_apply(base, staging, files):
            entered.set()
            self.assertTrue(release.wait(5), "测试未及时释放恢复线程")
            return original_apply(base, staging, files)

        outcome = {}

        def run_restore():
            try:
                outcome["result"] = ops.restore_backup_zip(
                    self.zdata, mode="merge", base=target)
            except BaseException as exc:  # 让主线程能看到线程里的失败
                outcome["error"] = exc

        with mock.patch.object(ops, "_apply_merge", side_effect=slow_apply):
            restorer = threading.Thread(target=run_restore, daemon=True)
            restorer.start()
            try:
                self.assertTrue(entered.wait(3), "恢复线程未进入写盘阶段")
                executor = ThreadPoolExecutor(max_workers=1)
                try:
                    future = executor.submit(ops.restore_epoch, target)
                    time.sleep(0.15)
                    self.assertFalse(future.done(), "恢复进行中时 restore_epoch 应等待")
                    release.set()
                    self.assertEqual(future.result(timeout=5), 1)
                finally:
                    release.set()
                    executor.shutdown(wait=True)
            finally:
                release.set()
                restorer.join(5)
        self.assertFalse(restorer.is_alive(), "恢复线程未结束")
        self.assertNotIn("error", outcome, outcome.get("error"))
        self.assertTrue(outcome.get("result", {}).get("ok"))
        self.assertEqual(ops.restore_epoch(target), 1)

    def test_reentrant_restore_while_holding_trash_lock(self):
        target = self._target()
        with jtrash.LOCK:
            dry = ops.restore_backup_zip(self.zdata, mode="merge", dry_run=True, base=target)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(ops.restore_epoch(target), 0)
            result = ops.restore_backup_zip(self.zdata, mode="merge", base=target)
            self.assertTrue(result["ok"])
            self.assertEqual(ops.restore_epoch(target), 1)
        self.assertEqual(ops.restore_epoch(target), 1)

    def test_concurrent_restores_are_serialized_per_base(self):
        target_a = self._target("target-a")
        target_b = self._target("target-b")
        tasks = [target_a, target_b, target_a, target_b, target_a, target_b, target_a, target_b]

        def restore_one(base):
            result = ops.restore_backup_zip(self.zdata, mode="merge", base=base)
            return result["ok"]

        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(restore_one, tasks))

        self.assertTrue(all(results))
        self.assertEqual(ops.restore_epoch(target_a), 4)
        self.assertEqual(ops.restore_epoch(target_b), 4)
        self.assertEqual((target_a / "data/jobs/j1.json").read_bytes(),
                         (self.source / "data/jobs/j1.json").read_bytes())
        self.assertEqual((target_b / "data/jobs/j1.json").read_bytes(),
                         (self.source / "data/jobs/j1.json").read_bytes())

    def test_non_jobkit_zip_is_rejected_without_epoch_bump(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("manifest.json", "not a jobkit backup")
        target = self._target()
        with self.assertRaises(ops.BackupError):
            ops.restore_backup_zip(buf.getvalue(), base=target)
        self.assertEqual(ops.restore_epoch(target), 0)


if __name__ == "__main__":
    unittest.main()
