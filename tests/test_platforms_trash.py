# -*- coding: utf-8 -*-
"""多平台旧采集记录遇到已回收岗位时的回归测试。

只使用 tempfile 临时工作台和假 capture，不读写真实 profile/data，不联网。
运行：python3 -m unittest tests.test_platforms_trash -v
"""
import json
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
import jobkit_platforms as jp  # noqa: E402
import jobkit_trash as jtrash  # noqa: E402


def _card(tag, **kw):
    """构造一张猎聘卡片（tag 只用于保证 URL/标题/公司唯一）。"""
    base = {
        "url": "https://www.liepin.com/job/%s.shtml" % tag,
        "title": "抖音运营主管 " + tag,
        "company": "测试公司 " + tag,
        "location": "上海·浦东新区",
        "salary": "15-25K",
        "experience": "3-5年",
        "degree": "本科",
        "tags": ["抖音", "直播"],
        "raw_text": "抖音运营主管 " + tag + "\n15-25K\n3-5年\n本科\n上海·浦东新区\n"
                    "测试公司 " + tag + "\n负责抖音账号和直播运营，管理投放预算与数据复盘",
        "summary": "负责抖音账号和直播运营",
    }
    base.update(kw)
    return base


class PlatformTrashBase(unittest.TestCase):
    """临时工作台；jk 的持久化路径与平台 run 都落在 tmp。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-platform-trash-")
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

    def run_path(self, rid):
        return jk.DATA / jp.RUNS_DIR_NAME / (rid + ".json")

    def make_job(self, tag):
        job, existed = jk.capture({
            "url": "https://www.liepin.com/job/trash-%s.shtml" % tag,
            "title": "回收站旧岗位 " + tag,
            "company": "旧公司 " + tag,
            "location": "上海",
            "salary": "20-30K",
            "text": "负责抖音直播运营与投放复盘。",
            "source": "猎聘",
        })
        self.assertFalse(existed, "测试夹具应新建岗位")
        return job

    def save_run(self, cards):
        run = jp.save_run(cards, "liepin", keyword="抖音运营", data_dir=jk.DATA)
        path = self.run_path(run["id"])
        self.assertTrue(path.exists())
        return run, path

    def rewrite_run(self, run):
        path = self.run_path(run["id"])
        path.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def rec_by_url(self, run, url):
        for rec in run["records"]:
            if rec.get("url") == url:
                return rec
        self.fail("没有找到测试记录：%s" % url)

    def active_ids(self):
        return {j.get("id") for j in jk.list_jobs()}

    def read_run(self, path):
        return json.loads(path.read_text(encoding="utf-8"))


class PlatformTrashImportTest(PlatformTrashBase):
    def test_mixed_batch_blocked_before_any_save(self):
        old = self.make_job("pmix")
        jk.trash_job(old["id"])
        new_url = "https://www.liepin.com/job/new-pmix-1.shtml"
        run, path = self.save_run([
            _card("new-pmix-1", url=new_url),
            _card("old-pmix-1", url=old["url"], title=old.get("title"),
                  company=old.get("company")),
        ])
        old_rec = self.rec_by_url(run, old["url"])
        new_rec = self.rec_by_url(run, new_url)
        old_rec["job_id"] = old["id"]
        self.rewrite_run(run)
        before = path.read_bytes()

        with self.assertRaises(jp.PlatformError) as ctx:
            jp.import_selected(run["id"], [new_rec["id"], old_rec["id"]], data_dir=jk.DATA)

        msg = str(ctx.exception)
        self.assertIn("回收站", msg)
        self.assertIn("恢复", msg)
        self.assertIn(old["id"], msg)
        self.assertEqual(path.read_bytes(), before, "整批阻断时平台 run 不应有任何变化")
        self.assertEqual(self.active_ids(), set(), "新岗位也不应被部分保存")
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))
        got = self.read_run(path)
        self.assertEqual(self.rec_by_url(got, new_url).get("job_id", ""), "")
        self.assertEqual(self.rec_by_url(got, old["url"])["job_id"], old["id"])
        self.assertEqual(got.get("imported_count"), 0)

    def test_changed_url_still_blocked(self):
        old = self.make_job("pchanged")
        jk.trash_job(old["id"])
        run, path = self.save_run([_card("pchanged", url=old["url"], title=old.get("title"),
                                         company=old.get("company"))])
        rec = run["records"][0]
        rec["job_id"] = old["id"]
        rec["url"] = "https://www.liepin.com/job/a-different-url-pchanged.shtml"
        self.rewrite_run(run)
        before = path.read_bytes()

        with self.assertRaises(jp.PlatformError) as ctx:
            jp.import_selected(run["id"], [rec["id"]], data_dir=jk.DATA)

        self.assertIn(old["id"], str(ctx.exception))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.read_run(path)["records"][0]["job_id"], old["id"])
        self.assertEqual(self.active_ids(), set())
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))

    def test_empty_url_still_blocked(self):
        old = self.make_job("pempty")
        jk.trash_job(old["id"])
        run, path = self.save_run([_card("pempty", url=old["url"], title=old.get("title"),
                                         company=old.get("company"))])
        rec = run["records"][0]
        rec["job_id"] = old["id"]
        rec["url"] = ""
        self.rewrite_run(run)
        before = path.read_bytes()

        with self.assertRaises(jp.PlatformError) as ctx:
            jp.import_selected(run["id"], [rec["id"]], data_dir=jk.DATA)

        self.assertIn(old["id"], str(ctx.exception))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.read_run(path)["records"][0]["job_id"], old["id"])
        self.assertEqual(self.active_ids(), set())
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))

    def test_restore_then_import_is_idempotent(self):
        old = self.make_job("prestore")
        jk.trash_job(old["id"])
        new_url = "https://www.liepin.com/job/new-prestore-1.shtml"
        run, path = self.save_run([
            _card("new-prestore-1", url=new_url),
            _card("old-prestore-1", url=old["url"], title=old.get("title"),
                  company=old.get("company")),
        ])
        old_rec = self.rec_by_url(run, old["url"])
        new_rec = self.rec_by_url(run, new_url)
        old_rec["job_id"] = old["id"]
        self.rewrite_run(run)
        ids = [new_rec["id"], old_rec["id"]]

        with self.assertRaises(jp.PlatformError):
            jp.import_selected(run["id"], ids, data_dir=jk.DATA)
        self.assertEqual(self.active_ids(), set())

        jk.restore_job(old["id"])
        res = jp.import_selected(run["id"], ids, data_dir=jk.DATA)
        self.assertEqual((res["added"], res["existed"]), (1, 1))
        new_id = self.rec_by_url(res["run"], new_url)["job_id"]
        self.assertTrue(new_id)
        self.assertNotEqual(new_id, old["id"])
        self.assertEqual(self.rec_by_url(res["run"], old["url"])["job_id"], old["id"])
        self.assertEqual(res["run"].get("imported_count"), 2)
        self.assertEqual(self.active_ids(), {old["id"], new_id})

        res2 = jp.import_selected(run["id"], ids, data_dir=jk.DATA)
        self.assertEqual((res2["added"], res2["existed"]), (0, 2))
        self.assertEqual(self.rec_by_url(res2["run"], new_url)["job_id"], new_id)
        self.assertEqual(self.rec_by_url(res2["run"], old["url"])["job_id"], old["id"])
        self.assertEqual(self.active_ids(), {old["id"], new_id})
        self.assertEqual(len(list((jk.DATA / "trash" / "jobs").glob("*.json"))), 0)

    def test_missing_old_job_still_reimports(self):
        run, path = self.save_run([_card("pmissing")])
        rec = run["records"][0]
        rec["job_id"] = "jmissing-pl-1"
        self.rewrite_run(run)
        res = jp.import_selected(run["id"], [rec["id"]], data_dir=jk.DATA)
        self.assertEqual((res["added"], res["existed"]), (1, 0))
        got = self.read_run(path)["records"][0]
        self.assertTrue(got["job_id"])
        self.assertNotEqual(got["job_id"], "jmissing-pl-1")
        self.assertEqual(self.active_ids(), {got["job_id"]})

    def test_loop_guard_does_not_clear_old_job_id(self):
        old = self.make_job("ploop")
        run, path = self.save_run([_card("ploop", url=old["url"], title=old.get("title"),
                                         company=old.get("company"))])
        rec = run["records"][0]
        rec["job_id"] = old["id"]
        self.rewrite_run(run)
        jk.trash_job(old["id"])
        before = path.read_bytes()

        # 模拟「预检已通过、随后被不守锁的外部写者移入回收站」的窄窗口。
        with mock.patch.object(jp, "_trashed_old_ids", return_value=[]), \
                mock.patch.object(jp, "_trashed_url_conflicts", return_value=[]):
            with self.assertRaises(jp.PlatformError) as ctx:
                jp.import_selected(run["id"], [rec["id"]], data_dir=jk.DATA)

        msg = str(ctx.exception)
        self.assertIn("回收站", msg)
        self.assertIn("旧关联没有清空", msg)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.read_run(path)["records"][0]["job_id"], old["id"])
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))
        self.assertEqual(self.active_ids(), set())

    def test_loop_trash_dir_error_is_not_treated_as_missing(self):
        old = self.make_job("ploop-trash-error")
        run, path = self.save_run([_card("ploop-trash-error", url=old["url"],
                                         title=old.get("title"),
                                         company=old.get("company"))])
        rec = run["records"][0]
        rec["job_id"] = old["id"]
        self.rewrite_run(run)
        jk.trash_job(old["id"])
        before = path.read_bytes()

        # 循环里读回收站失败：不能落进宽 except 当成「旧岗位不存在」而清空 job_id。
        with mock.patch.object(jp, "_trashed_old_ids", return_value=[]), \
                mock.patch.object(jp, "_trashed_url_conflicts", return_value=[]), \
                mock.patch.object(jtrash, "is_trashed",
                                  side_effect=jtrash.TrashError("回收站元数据损坏")):
            with self.assertRaises(jtrash.TrashError):
                jp.import_selected(run["id"], [rec["id"]], data_dir=jk.DATA)

        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.read_run(path)["records"][0]["job_id"], old["id"])
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))
        self.assertEqual(self.active_ids(), set())

    def test_new_run_url_conflict_blocks_mixed_batch_before_save(self):
        old = self.make_job("purl-new-run")
        old["url"] = old["url"] + "?utm_source=test&from=feed"
        jk.save_job(old)
        jk.trash_job(old["id"])
        conflict_url = "https://www.liepin.com/job/trash-purl-new-run.shtml"
        run, path = self.save_run([
            _card("pnew-ok"),
            _card("purl-new-run", url=conflict_url, title="只有链接的新条目",
                  company="链接新公司"),
        ])
        new_rec = self.rec_by_url(run, "https://www.liepin.com/job/pnew-ok.shtml")
        conflict_rec = self.rec_by_url(run, conflict_url)
        before = path.read_bytes()

        with self.assertRaises(jp.PlatformError) as ctx:
            jp.import_selected(run["id"], [new_rec["id"], conflict_rec["id"]],
                               data_dir=jk.DATA)

        msg = str(ctx.exception)
        for needle in ("URL 命中回收站", old["id"], "未导入", "恢复"):
            self.assertIn(needle, msg)
        self.assertEqual(path.read_bytes(), before, "URL 冲突应在任何一条保存前整批阻断")
        self.assertEqual(self.active_ids(), set(), "前面的正常条目也不应被部分保存")
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))
        got = self.read_run(path)
        self.assertEqual(self.rec_by_url(got, new_rec["url"]).get("job_id", ""), "")
        self.assertEqual(self.rec_by_url(got, conflict_url).get("job_id", ""), "")
        self.assertEqual(got.get("imported_count"), 0)

    def test_new_run_active_url_takes_priority_over_trash_url(self):
        active = self.make_job("purl-active")
        old = self.make_job("purl-trash-same")
        old["url"] = active["url"]
        jk.save_job(old)
        jk.trash_job(old["id"])
        run, path = self.save_run([
            _card("purl-active", url=active["url"] + "?utm_source=search"),
        ])
        rec = run["records"][0]
        self.assertEqual(rec["url"], active["url"], "平台规范化应去掉跟踪参数")

        res = jp.import_selected(run["id"], [rec["id"]], data_dir=jk.DATA)

        self.assertEqual((res["added"], res["existed"]), (0, 1),
                         "有效岗位同 URL 时 capture 应先命中 active")
        self.assertEqual(self.rec_by_url(res["run"], active["url"])["job_id"], active["id"])
        self.assertEqual(self.active_ids(), {active["id"]})
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))

    def test_new_run_empty_url_without_old_id_is_not_identifiable(self):
        old = self.make_job("purl-empty-new-run")
        jk.trash_job(old["id"])
        run, path = self.save_run([
            _card("purl-empty", url="", title=old.get("title"),
                  company=old.get("company")),
        ])
        rec = run["records"][0]
        self.assertEqual(rec.get("url"), "")

        # 空 URL 没有稳定身份：这不是「忽略回收站」，而是现有数据无法识别。
        res = jp.import_selected(run["id"], [rec["id"]], data_dir=jk.DATA)

        self.assertEqual((res["added"], res["existed"]), (1, 0))
        moved = self.rec_by_url(res["run"], "")
        new_id = moved["job_id"]
        self.assertTrue(new_id)
        self.assertNotEqual(new_id, old["id"])
        self.assertEqual(self.active_ids(), {new_id})
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))

    def test_url_preflight_runs_while_holding_trash_lock(self):
        old = self.make_job("purl-lock")
        jk.trash_job(old["id"])
        run, path = self.save_run([
            _card("pnew-url-lock"),
            _card("purl-lock", url=old["url"], title="锁测试链接",
                  company="锁测试链接公司"),
        ])
        new_rec = self.rec_by_url(run, "https://www.liepin.com/job/pnew-url-lock.shtml")
        url_rec = self.rec_by_url(run, old["url"])
        real = jp._trashed_url_conflicts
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
                jp.import_selected(run["id"], [new_rec["id"], url_rec["id"]],
                                   data_dir=jk.DATA)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        with mock.patch.object(jp, "_trashed_url_conflicts", side_effect=slow):
            thread = threading.Thread(target=work, name="platform-url-preflight-lock")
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
        self.assertIsInstance(errors[0], jp.PlatformError)
        self.assertIn(old["id"], str(errors[0]))
        self.assertEqual(self.active_ids(), set())

    def test_import_holds_trash_lock_until_batch_finishes(self):
        old = self.make_job("pconcurrent")
        new_url = "https://www.liepin.com/job/new-pconcurrent-1.shtml"
        run, path = self.save_run([
            _card("new-pconcurrent-1", url=new_url),
            _card("old-pconcurrent-1", url=old["url"], title=old.get("title"),
                  company=old.get("company")),
        ])
        old_rec = self.rec_by_url(run, old["url"])
        new_rec = self.rec_by_url(run, new_url)
        old_rec["job_id"] = old["id"]
        self.rewrite_run(run)
        ids = [new_rec["id"], old_rec["id"]]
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
                import_result["value"] = jp.import_selected(run["id"], ids, data_dir=jk.DATA)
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
            t_import = threading.Thread(target=do_import, name="platform-import")
            t_import.start()
            try:
                self.assertTrue(entered.wait(4), "导入应已进入 capture")
                t_trash = threading.Thread(target=do_trash, name="platform-trash")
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
        res = import_result["value"]
        self.assertEqual((res["added"], res["existed"]), (1, 1))
        got = self.read_run(path)
        self.assertEqual(self.rec_by_url(got, old["url"])["job_id"], old["id"])
        self.assertTrue(trash_done.is_set())
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), old["id"]))
        self.assertEqual(self.active_ids(), {self.rec_by_url(got, new_url)["job_id"]})

    def test_concurrent_imports_do_not_overwrite_each_others_job_id(self):
        run, path = self.save_run([_card("pconc-a"), _card("pconc-b")])
        rec_a, rec_b = run["records"]
        real_capture = jk.capture
        release = threading.Event()
        entered = threading.Event()
        calls = {"n": 0}

        def capture_one_waits(payload):
            calls["n"] += 1
            if calls["n"] == 1:
                entered.set()
                if not release.wait(8):
                    raise RuntimeError("测试等待释放 capture 超时")
            return real_capture(payload)

        results = {}
        errors = []

        def worker(key, rid):
            try:
                results[key] = jp.import_selected(run["id"], [rid], data_dir=jk.DATA)
            except BaseException as exc:  # noqa: BLE001
                errors.append((key, exc))

        with mock.patch.object(jk, "capture", side_effect=capture_one_waits):
            first = threading.Thread(target=worker, args=("a", rec_a["id"]))
            second = threading.Thread(target=worker, args=("b", rec_b["id"]))
            first.start()
            try:
                self.assertTrue(entered.wait(4), "第一个导入应已进入 capture")
                second.start()
                # 给第二个导入排队机会，确认它不会绕过锁抢在第一个前写 run。
                time.sleep(0.15)
                self.assertTrue(second.is_alive(), "第二个导入应等待回收站锁")
            finally:
                release.set()
            first.join(10)
            second.join(10)

        self.assertFalse(first.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(sorted(results), ["a", "b"])
        got = self.read_run(path)
        job_a = self.rec_by_url(got, rec_a["url"])["job_id"]
        job_b = self.rec_by_url(got, rec_b["url"])["job_id"]
        self.assertTrue(job_a)
        self.assertTrue(job_b)
        self.assertNotEqual(job_a, job_b)
        self.assertEqual(self.active_ids(), {job_a, job_b})
        self.assertEqual(got.get("imported_count"), 2)


if __name__ == "__main__":
    unittest.main()
