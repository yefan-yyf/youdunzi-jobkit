# -*- coding: utf-8 -*-
"""补全 BOSS 完整 JD 的并发写回回归测试。

只使用 tempfile 临时工作台和假浏览器读取，不读写真实 profile/data，不联网。
运行：python3 -B -m unittest tests.test_fetch_jd_race -v
"""
import contextlib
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


FULL_JD = "完整 JD 正文：负责抖音直播与千川投放复盘。" * 20


class FetchJdRaceBase(unittest.TestCase):
    """临时工作台；jk 的持久化路径全部指向 tmp。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-fetch-jd-")
        self.root = Path(self._tmp.name)
        self.base = self.root / "base"
        self.base.mkdir()
        self._saved = {
            name: getattr(jk, name) for name in (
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

    def make_job(self, *, jd="旧 JD 摘要", notes="", url=None):
        self._seq += 1
        if url is None:
            url = "https://www.zhipin.com/job_detail/fetch-jd-%d.html" % self._seq
        job, existed = jk.capture({
            "url": url,
            "title": "补全 JD 并发测试岗位 " + str(self._seq),
            "company": "测试公司",
            "location": "上海",
            "salary": "20-30K",
            "text": jd,
            "source": "BOSS直聘",
        })
        self.assertFalse(existed, "测试夹具应新建岗位")
        if notes:
            jk.update_job(job["id"], {"notes": notes})
        return jk.load_job(job["id"])

    @contextlib.contextmanager
    def blocked_fetch(self, *, text=FULL_JD, href=None, error=None):
        entered = threading.Event()
        release = threading.Event()
        calls = []

        def fake_fetch(port, url, timeout):
            calls.append({"port": port, "url": url, "timeout": timeout})
            entered.set()
            if not release.wait(10):
                raise RuntimeError("测试假抓取超时")
            if error is not None:
                raise error
            return {"text": text, "href": url if href is None else href,
                    "title": "补全 JD 并发测试岗位"}

        with mock.patch.object(jsr, "fetch_detail_text", side_effect=fake_fetch), \
                mock.patch.object(jsr.jb, "get_session", return_value={"port": 1}):
            yield entered, release, calls

    def run_fetch_during(self, jid, action, **fetch_kw):
        """启动真实 fetch_job_jd 线程，等它进入假抓取后执行 action，再放行。"""
        out = {}
        with self.blocked_fetch(**fetch_kw) as (entered, release, calls):
            def worker():
                try:
                    out["detail"] = jsr.fetch_job_jd(jid, timeout=2.0)
                except Exception as exc:  # noqa: BLE001
                    out["error"] = exc

            th = threading.Thread(target=worker, daemon=True)
            th.start()
            try:
                self.assertTrue(entered.wait(5), "假抓取没有开始")
                action()
            finally:
                release.set()
                th.join(10)
            self.assertFalse(th.is_alive(), "fetch_job_jd 线程未结束")
        return out, (calls[0] if calls else {})

    @staticmethod
    def has_jd_event(job):
        return any("补全 BOSS 完整 JD" in str(e.get("text") or "")
                   for e in (job.get("events") or []))


class FetchJdRaceTest(FetchJdRaceBase):
    def test_concurrent_notes_and_status_are_preserved(self):
        job = self.make_job(jd="旧 JD 摘要", notes="初始备注")
        jid = job["id"]
        before_events = len(job["events"])

        def concurrent_update():
            jk.update_job(jid, {"notes": "用户的新备注", "status": "已评估",
                                "score": 88, "verdict": "推荐", "tags": ["人工"]})

        out, call = self.run_fetch_during(jid, concurrent_update)
        self.assertNotIn("error", out, out.get("error"))
        after = jk.load_job(jid)
        self.assertEqual(after["jd"], FULL_JD)
        self.assertEqual(after["notes"], "用户的新备注")
        self.assertEqual(after["status"], "已评估")
        self.assertEqual(after["score"], 88)
        self.assertEqual(after["verdict"], "推荐")
        self.assertEqual(after["tags"], ["人工"])
        self.assertEqual(after["url"], job["url"])
        # 测试操作里 status 变更记 1 条，补全 JD 记 1 条；旧备注等字段没有回滚。
        self.assertEqual(len(after["events"]), before_events + 2)
        self.assertEqual(after["events"][-1]["text"],
                         "补全 BOSS 完整 JD（%d 字）" % len(FULL_JD))
        self.assertEqual(out["detail"]["jd"], FULL_JD)
        self.assertEqual(call["url"], job["url"])

    def test_concurrent_manual_jd_edit_is_not_overwritten(self):
        job = self.make_job(jd="旧 JD 摘要")
        jid = job["id"]

        def edit_jd():
            latest = jk.load_job(jid)
            latest["jd"] = "人工修改后的 JD"
            latest["updated_at"] = jk.now_iso()
            jk.save_job(latest)

        out, _call = self.run_fetch_during(jid, edit_jd)
        err = out.get("error")
        self.assertIsInstance(err, jsr.SearchError)
        self.assertIn("JD", str(err))
        after = jk.load_job(jid)
        self.assertEqual(after["jd"], "人工修改后的 JD")
        self.assertFalse(self.has_jd_event(after), "拒绝的结果不应追加补全事件")

    def test_concurrent_url_change_rejects_old_link_result(self):
        job = self.make_job(jd="旧 JD 摘要", notes="初始备注")
        jid = job["id"]
        new_url = "https://www.zhipin.com/job_detail/fetch-jd-other.html"

        def change_url():
            jk.update_job(jid, {"url": new_url, "notes": "改链接时的新备注"})

        out, _call = self.run_fetch_during(jid, change_url)
        err = out.get("error")
        self.assertIsInstance(err, jsr.SearchError)
        self.assertIn("链接", str(err))
        after = jk.load_job(jid)
        self.assertEqual(after["url"], new_url)
        self.assertEqual(after["jd"], "旧 JD 摘要")
        self.assertEqual(after["notes"], "改链接时的新备注")
        self.assertFalse(self.has_jd_event(after))

    def test_trash_during_fetch_keeps_trash_and_restore_intact(self):
        job = self.make_job(jd="旧 JD 摘要")
        jid = job["id"]

        out, _call = self.run_fetch_during(jid, lambda: jk.trash_job(jid))
        err = out.get("error")
        self.assertIsInstance(err, jtrash.JobTrashedError)
        self.assertIn("补全 JD", str(err))
        self.assertFalse((jk.JOBS / (jid + ".json")).exists())
        self.assertTrue(jtrash.is_trashed(jk.trash_dir(), jid))

        jk.restore_job(jid)
        restored = jk.load_job(jid)
        self.assertEqual(restored["jd"], "旧 JD 摘要")
        self.assertFalse(self.has_jd_event(restored))

    def test_trash_and_restore_during_fetch_rejects_stale_result(self):
        job = self.make_job(jd="旧 JD 摘要", notes="初始备注")
        jid = job["id"]

        def trash_then_restore():
            jk.trash_job(jid)
            jk.restore_job(jid)

        out, _call = self.run_fetch_during(jid, trash_then_restore)
        err = out.get("error")
        self.assertIsInstance(err, jtrash.JobTrashedError)
        self.assertIn("补全 JD", str(err))
        after = jk.load_job(jid)
        self.assertEqual(after["jd"], "旧 JD 摘要")
        self.assertEqual(after["notes"], "初始备注")
        self.assertFalse(self.has_jd_event(after))

        # 恢复完成后重新发起的新任务（开始时间晚于恢复）可以正常写回。
        fresh_out, _call = self.run_fetch_during(jid, lambda: None)
        self.assertNotIn("error", fresh_out, fresh_out.get("error"))
        fresh = jk.load_job(jid)
        self.assertEqual(fresh["jd"], FULL_JD)
        self.assertTrue(self.has_jd_event(fresh))

    def test_fetch_failure_does_not_modify_job(self):
        job = self.make_job(jd="旧 JD 摘要", notes="初始备注")
        jid = job["id"]
        before = jk.load_job(jid)
        with mock.patch.object(jsr, "fetch_detail_text", side_effect=RuntimeError("模拟网络失败")), \
                mock.patch.object(jsr.jb, "get_session", return_value={"port": 1}):
            with self.assertRaises(RuntimeError):
                jsr.fetch_job_jd(jid)
        self.assertEqual(jk.load_job(jid), before)

    def test_notes_placeholder_merged_with_latest_notes(self):
        placeholder = "当前只有列表卡片摘要，JD 尚未打开详情页采集。"
        job = self.make_job(jd="旧 JD 摘要", notes=placeholder)
        jid = job["id"]

        def edit_notes():
            jk.update_job(jid, {"notes": "我补充的备注\n" + placeholder})

        out, _call = self.run_fetch_during(jid, edit_notes)
        self.assertNotIn("error", out, out.get("error"))
        after = jk.load_job(jid)
        self.assertEqual(after["notes"], "我补充的备注\n已从 BOSS 岗位详情页补全 JD。")
        self.assertEqual(after["jd"], FULL_JD)

    def test_canonical_href_updates_url_after_successful_commit(self):
        initial = "https://www.zhipin.com/job_detail/fetch-jd-canon.html?lid=abc#frag"
        canonical = "https://www.zhipin.com/job_detail/fetch-jd-canon.html"
        job = self.make_job(jd="旧 JD 摘要", url=initial)
        jid = job["id"]

        out, _call = self.run_fetch_during(jid, lambda: None, href=canonical)
        self.assertNotIn("error", out, out.get("error"))
        after = jk.load_job(jid)
        self.assertEqual(after["url"], canonical)
        self.assertEqual(after["jd"], FULL_JD)

    def test_invalid_job_id_and_foreign_url_do_not_reach_browser(self):
        with mock.patch.object(jsr.jb, "get_session") as sess, \
                mock.patch.object(jsr, "fetch_detail_text") as fetch:
            with self.assertRaises(KeyError):
                jsr.fetch_job_jd("../../escape")
            sess.assert_not_called()
            fetch.assert_not_called()

        job = self.make_job(jd="旧 JD 摘要",
                            url="https://evil.example/zhipin.com/job_detail/decoy")
        with mock.patch.object(jsr.jb, "get_session") as sess, \
                mock.patch.object(jsr, "fetch_detail_text") as fetch:
            with self.assertRaises(jsr.SearchError):
                jsr.fetch_job_jd(job["id"])
            sess.assert_not_called()
            fetch.assert_not_called()
        self.assertEqual(jk.load_job(job["id"])["jd"], "旧 JD 摘要")

    def test_foreign_href_is_not_saved_over_boss_url(self):
        job = self.make_job(jd="旧 JD 摘要")
        jid = job["id"]
        out, _call = self.run_fetch_during(
            jid, lambda: None, href="https://evil.example/job_detail/fake")
        self.assertNotIn("error", out, out.get("error"))
        after = jk.load_job(jid)
        self.assertEqual(after["url"], job["url"])
        self.assertEqual(after["jd"], FULL_JD)


if __name__ == "__main__":
    unittest.main()
