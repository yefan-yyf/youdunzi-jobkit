# -*- coding: utf-8 -*-
"""找岗位旧运行记录遇到已回收岗位时的回归测试。

只使用 tempfile 临时工作台和假 capture，不读写真实 profile/data，不联网。
运行：python3 -m unittest tests.test_search_trash -v
"""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit as jk  # noqa: E402
import jobkit_search_run as jsr  # noqa: E402
import jobkit_trash as jtrash  # noqa: E402


def _item(iid, **kw):
    base = {
        "id": iid,
        "url": "https://www.zhipin.com/job_detail/%s.html" % iid,
        "title": "抖音运营主管 " + iid,
        "company": "测试公司 " + iid,
        "job_key": "测试公司 " + iid + "|抖音运营主管 " + iid,
        "location": "上海",
        "salary": "20-30K",
        "experience": "3-5年",
        "degree": "本科",
        "tags": ["抖音"],
        "snippet": "负责抖音直播运营、千川投放与数据复盘。",
        "match": True,
        "reasons": [],
        "warnings": [],
        "job_id": "",
        "extra": {},
    }
    base.update(kw)
    return base


class SearchTrashBase(unittest.TestCase):
    """临时工作台；jk 的持久化路径全部指向 tmp。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-search-trash-")
        self.root = Path(self._tmp.name)
        self.base = self.root / "base"
        self.base.mkdir()
        self._saved = {
            n: getattr(jk, n) for n in (
                "DATA", "JOBS", "REPORTS", "RESUMES", "GREETINGS", "INTERVIEW",
                "SEARCH_DIR", "UI", "PROFILE", "TOKEN_FILE", "STORY_FILE", "KIND_DIR")
        }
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
        jtrash._EPOCHS.clear()
        self._seq = 0

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(jk, name, value)
        jtrash._EPOCHS.clear()
        self._tmp.cleanup()

    def _next(self):
        self._seq += 1
        return self._seq

    def make_job(self, tag):
        job, existed = jk.capture({
            "url": "https://www.zhipin.com/job_detail/trash-%s.html" % tag,
            "title": "回收站旧岗位 " + tag,
            "company": "旧公司 " + tag,
            "location": "上海",
            "salary": "20-30K",
            "text": "负责抖音直播运营与投放复盘。",
            "source": "BOSS直聘",
        })
        self.assertFalse(existed, "测试夹具应新建岗位")
        return job

    def save_run(self, items, rid=None):
        if rid is None:
            rid = "srch-tr%05d" % self._next()
        run = {
            "id": rid,
            "status": "done",
            "created_at": "2026-12-20T10:00:00+08:00",
            "updated_at": "2026-12-20T10:00:00+08:00",
            "items": items,
        }
        path = jk.SEARCH_DIR / (rid + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
        return rid, path

    def active_ids(self):
        return {j.get("id") for j in jk.list_jobs()}

    def read_run(self, path):
        return json.loads(path.read_text(encoding="utf-8"))


class SearchTrashImportTest(SearchTrashBase):
    def test_mixed_batch_blocked_before_any_change(self):
        old = self.make_job("mix")
        jk.trash_job(old["id"])
        new_url = "https://www.zhipin.com/job_detail/new-mix-1.html"
        items = [
            _item("it-new-mix", url=new_url, title="新岗位", company="新公司"),
            _item("it-old-mix", url=old["url"], title=old.get("title"), company=old.get("company"),
                  job_id=old["id"]),
        ]
        rid, path = self.save_run(items)
        before = path.read_bytes()

        with self.assertRaises(jsr.SearchError) as ctx:
            jsr.import_selected(rid, ["it-new-mix", "it-old-mix"])

        msg = str(ctx.exception)
        self.assertIn("回收站", msg)
        self.assertIn("恢复", msg)
        self.assertIn(old["id"], msg)
        self.assertEqual(path.read_bytes(), before, "整批阻断时 run 文件不应有任何变化")
        self.assertEqual(self.active_ids(), set(), "新岗位也不应被部分导入")
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))
        run = self.read_run(path)
        self.assertEqual(run["items"][0]["job_id"], "")
        self.assertEqual(run["items"][1]["job_id"], old["id"])

    def test_changed_url_still_blocked(self):
        old = self.make_job("changed")
        jk.trash_job(old["id"])
        items = [_item("it-changed", url="https://www.zhipin.com/job_detail/a-different-url.html",
                       title=old.get("title"), company=old.get("company"), job_id=old["id"])]
        rid, path = self.save_run(items)
        before = path.read_bytes()

        with self.assertRaises(jsr.SearchError) as ctx:
            jsr.import_selected(rid, ["it-changed"])

        self.assertIn(old["id"], str(ctx.exception))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.read_run(path)["items"][0]["job_id"], old["id"])
        self.assertEqual(self.active_ids(), set())
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))

    def test_empty_url_still_blocked(self):
        old = self.make_job("empty-url")
        jk.trash_job(old["id"])
        items = [_item("it-empty-url", url="", title=old.get("title"),
                       company=old.get("company"), job_id=old["id"])]
        rid, path = self.save_run(items)
        before = path.read_bytes()

        with self.assertRaises(jsr.SearchError) as ctx:
            jsr.import_selected(rid, ["it-empty-url"])

        self.assertIn(old["id"], str(ctx.exception))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.read_run(path)["items"][0]["job_id"], old["id"])
        self.assertEqual(self.active_ids(), set())
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))

    def test_restore_then_import_is_idempotent(self):
        old = self.make_job("restore")
        jk.trash_job(old["id"])
        items = [
            _item("it-new-restore", title="恢复后新岗位", company="恢复后新公司"),
            _item("it-old-restore", title=old.get("title"), company=old.get("company"),
                  job_id=old["id"]),
        ]
        rid, path = self.save_run(items)

        with self.assertRaises(jsr.SearchError):
            jsr.import_selected(rid, ["it-new-restore", "it-old-restore"])
        self.assertEqual(self.active_ids(), set())

        jk.restore_job(old["id"])
        added, existed, run = jsr.import_selected(rid, ["it-new-restore", "it-old-restore"])
        self.assertEqual((added, existed), (1, 1))
        new_id = run["items"][0]["job_id"]
        self.assertTrue(new_id)
        self.assertNotEqual(new_id, old["id"])
        self.assertEqual(run["items"][1]["job_id"], old["id"])
        self.assertEqual(self.active_ids(), {old["id"], new_id})

        added2, existed2, run2 = jsr.import_selected(rid, ["it-new-restore", "it-old-restore"])
        self.assertEqual((added2, existed2), (0, 2))
        self.assertEqual(run2["items"][0]["job_id"], new_id)
        self.assertEqual(run2["items"][1]["job_id"], old["id"])
        self.assertEqual(self.active_ids(), {old["id"], new_id})
        self.assertEqual(len(list((jk.DATA / "trash" / "jobs").glob("*.json"))), 0)

    def test_missing_old_job_still_reimports(self):
        rid, path = self.save_run([_item("it-missing", title="缺旧岗位", company="缺旧公司",
                                         job_id="j-missing-old-1")])
        added, existed, run = jsr.import_selected(rid, ["it-missing"])
        self.assertEqual((added, existed), (1, 0))
        new_id = run["items"][0]["job_id"]
        self.assertTrue(new_id)
        self.assertNotEqual(new_id, "j-missing-old-1")
        self.assertEqual(self.active_ids(), {new_id})

    def test_loop_guard_does_not_clear_old_job_id(self):
        old = self.make_job("loop-guard")
        rid, path = self.save_run([_item("it-loop", title=old.get("title"),
                                         company=old.get("company"), job_id=old["id"],
                                         url=old["url"])])
        jk.trash_job(old["id"])
        before = path.read_bytes()

        # 模拟「预检已通过、随后被不守锁的外部写者移入回收站」的窄窗口。
        with mock.patch.object(jsr, "_trashed_old_ids", return_value=[]), \
                mock.patch.object(jsr, "_trashed_url_conflicts", return_value=[]):
            with self.assertRaises(jsr.SearchError) as ctx:
                jsr.import_selected(rid, ["it-loop"])

        msg = str(ctx.exception)
        self.assertIn("回收站", msg)
        self.assertIn("旧关联没有清空", msg)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.read_run(path)["items"][0]["job_id"], old["id"])
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))
        self.assertEqual(self.active_ids(), set())

    def test_loop_trash_dir_error_is_not_treated_as_missing(self):
        old = self.make_job("loop-trash-error")
        rid, path = self.save_run([_item("it-loop-error", title=old.get("title"),
                                         company=old.get("company"), job_id=old["id"],
                                         url=old["url"])])
        jk.trash_job(old["id"])
        before = path.read_bytes()

        # 循环里读回收站失败：不能落进宽 except 当成「旧岗位不存在」而清空 job_id。
        with mock.patch.object(jsr, "_trashed_old_ids", return_value=[]), \
                mock.patch.object(jsr, "_trashed_url_conflicts", return_value=[]), \
                mock.patch.object(jtrash, "is_trashed",
                                  side_effect=jtrash.TrashError("回收站元数据损坏")):
            with self.assertRaises(jtrash.TrashError):
                jsr.import_selected(rid, ["it-loop-error"])

        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.read_run(path)["items"][0]["job_id"], old["id"])
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))
        self.assertEqual(self.active_ids(), set())

    def test_unselected_trashed_item_does_not_block(self):
        old = self.make_job("unselected")
        jk.trash_job(old["id"])
        items = [
            _item("it-new-unselected", title="只选新岗位", company="只选新公司"),
            _item("it-old-unselected", title=old.get("title"), company=old.get("company"),
                  job_id=old["id"]),
        ]
        rid, path = self.save_run(items)
        added, existed, run = jsr.import_selected(rid, ["it-new-unselected"])
        self.assertEqual((added, existed), (1, 0))
        self.assertEqual(run["items"][1]["job_id"], old["id"])
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))
        self.assertEqual(self.active_ids(), {run["items"][0]["job_id"]})

    def test_new_run_url_conflict_blocks_mixed_batch_before_import(self):
        old = self.make_job("newrun-url")
        jk.trash_job(old["id"])
        # 新 run 没有旧 job_id；URL 带跟踪参数，仍应命中回收站里的规范 URL。
        conflict_url = old["url"] + "?utm_source=search&from=feed"
        items = [
            _item("it-new-ok", title="正常新岗位", company="正常新公司"),
            _item("it-url-only", url=conflict_url, title="只有链接的新条目",
                  company="链接新公司"),
        ]
        rid, path = self.save_run(items)
        before = path.read_bytes()

        with self.assertRaises(jsr.SearchError) as ctx:
            jsr.import_selected(rid, ["it-new-ok", "it-url-only"])

        msg = str(ctx.exception)
        for needle in ("URL 命中回收站", old["id"], "未导入", "恢复"):
            self.assertIn(needle, msg)
        self.assertEqual(path.read_bytes(), before, "URL 冲突应在任何一条导入前整批阻断")
        self.assertEqual(self.active_ids(), set(), "前面的正常条目也不应被部分导入")
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))
        run = self.read_run(path)
        self.assertEqual(run["items"][0]["job_id"], "")
        self.assertEqual(run["items"][1]["job_id"], "")
        self.assertEqual(run["items"][1]["url"], conflict_url)

    def test_new_run_active_url_takes_priority_over_trash_url(self):
        active = self.make_job("url-active")
        old = self.make_job("url-trash-same")
        old["url"] = active["url"]
        jk.save_job(old)
        jk.trash_job(old["id"])
        items = [_item("it-active-url", url=active["url"] + "?utm_source=search",
                       title="同链接新条目", company="同链接公司")]
        rid, path = self.save_run(items)

        added, existed, run = jsr.import_selected(rid, ["it-active-url"])

        self.assertEqual((added, existed), (0, 1), "有效岗位同 URL 时 capture 应先命中 active")
        self.assertEqual(run["items"][0]["job_id"], active["id"])
        self.assertEqual(self.active_ids(), {active["id"]})
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))

    def test_new_run_empty_url_without_old_id_is_not_identifiable(self):
        old = self.make_job("newrun-empty-url")
        jk.trash_job(old["id"])
        items = [_item("it-empty-new-run", url="", title=old.get("title"),
                       company=old.get("company"), snippet="负责抖音直播运营与投放复盘。")]
        rid, path = self.save_run(items)

        # 空 URL 没有稳定身份：这不是「忽略回收站」，而是现有数据无法识别。
        added, existed, run = jsr.import_selected(rid, ["it-empty-new-run"])

        self.assertEqual((added, existed), (1, 0))
        new_id = run["items"][0]["job_id"]
        self.assertTrue(new_id)
        self.assertNotEqual(new_id, old["id"])
        self.assertEqual(self.active_ids(), {new_id})
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))

    def test_url_preflight_runs_while_holding_trash_lock(self):
        old = self.make_job("urllock")
        jk.trash_job(old["id"])
        rid, path = self.save_run([
            _item("it-new-urllock", title="锁测试新岗位", company="锁测试新公司"),
            _item("it-url-urllock", url=old["url"] + "?utm_source=search",
                  title="锁测试链接", company="锁测试链接公司"),
        ])
        real = jsr._trashed_url_conflicts
        entered = threading.Event()
        release = threading.Event()
        errors = []

        def slow(jk_arg, entries):
            entered.set()
            if not release.wait(8):
                raise RuntimeError("测试等待释放 URL 预检超时")
            return real(jk_arg, entries)

        def work():
            try:
                jsr.import_selected(rid, ["it-new-urllock", "it-url-urllock"])
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        with mock.patch.object(jsr, "_trashed_url_conflicts", side_effect=slow):
            thread = threading.Thread(target=work, name="search-url-preflight-lock")
            thread.start()
            try:
                self.assertTrue(entered.wait(4), "导入应进入 URL 预检")
                acquired = jtrash.LOCK.acquire(timeout=0.5)
                if acquired:
                    jtrash.LOCK.release()
                self.assertFalse(acquired, "URL 预检期间应一直持有回收站锁")
            finally:
                release.set()
                thread.join(8)

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], jsr.SearchError)
        self.assertIn(old["id"], str(errors[0]))
        self.assertEqual(self.active_ids(), set())

    def test_import_holds_trash_lock_until_batch_finishes(self):
        old = self.make_job("concurrent")
        new_url = "https://www.zhipin.com/job_detail/new-concurrent-1.html"
        items = [
            _item("it-new-conc", url=new_url, title="并发新岗位", company="并发新公司"),
            _item("it-old-conc", title=old.get("title"), company=old.get("company"),
                  job_id=old["id"], url=old["url"]),
        ]
        rid, path = self.save_run(items)
        real_capture = jk.capture
        entered = threading.Event()
        release = threading.Event()

        def slow_capture(payload):
            entered.set()
            if not release.wait(8):
                raise RuntimeError("测试等待释放 capture 超时")
            return real_capture(payload)

        import_result = {}
        import_errors = []

        def do_import():
            try:
                import_result["value"] = jsr.import_selected(
                    rid, ["it-new-conc", "it-old-conc"])
            except BaseException as exc:  # noqa: BLE001
                import_errors.append(exc)

        trash_done = threading.Event()
        trash_started = threading.Event()
        trash_errors = []

        def do_trash():
            trash_started.set()
            try:
                jk.trash_job(old["id"])
            except BaseException as exc:  # noqa: BLE001
                trash_errors.append(exc)
            finally:
                trash_done.set()

        with mock.patch.object(jk, "capture", side_effect=slow_capture):
            t_import = threading.Thread(target=do_import, name="search-import")
            t_import.start()
            try:
                self.assertTrue(entered.wait(4), "导入应已进入 capture")
                t_trash = threading.Thread(target=do_trash, name="search-trash")
                t_trash.start()
                self.assertTrue(trash_started.wait(4))
                self.assertFalse(
                    trash_done.wait(0.3),
                    "导入持锁期间，同进程的移入回收站不应在批量结束前完成")
            finally:
                release.set()
            t_import.join(10)
            t_trash.join(10)

        self.assertFalse(t_import.is_alive())
        self.assertFalse(t_trash.is_alive())
        self.assertEqual(import_errors, [])
        self.assertEqual(trash_errors, [])
        added, existed, run = import_result["value"]
        self.assertEqual((added, existed), (1, 1))
        self.assertEqual(run["items"][1]["job_id"], old["id"])
        self.assertTrue(trash_done.is_set())
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))
        self.assertEqual(self.active_ids(), {run["items"][0]["job_id"]})
        self.assertEqual(self.read_run(path)["items"][1]["job_id"], old["id"])


if __name__ == "__main__":
    unittest.main()
