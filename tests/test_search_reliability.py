# -*- coding: utf-8 -*-
"""找岗位 / AI 初筛 / 完整 JD 复评 / 导入的并发与入口可靠性回归测试。

只使用临时目录和假浏览器 / 假模型：不联网、不启动 Chrome、不读写真实 profile/data。
"""

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import jobkit as jk
import jobkit_fulljd as jfd
import jobkit_screen as jscr
import jobkit_search_run as jsr


OK_JD = (
    "岗位职责：负责抖音直播间投放与内容运营，管理投放预算，复盘 ROI。"
    "任职要求：本科及以上，三年以上千川投放经验，有团队管理经验。"
    "我们重视数据和内容，希望你和团队一起把账号做起来。"
    "工作内容包括直播脚本、投放计划、达人对接、日常数据复盘和跨部门协作。"
)

SEARCH_URL = "https://www.zhipin.com/web/geek/job?query=%E6%8A%96%E9%9F%B3%E8%BF%90%E8%90%A5&city=101020100"

CARD = {
    "title": "抖音运营主管",
    "url": "https://www.zhipin.com/job_detail/abc.html?lid=test",
    "company": "某科技",
    "location": "上海",
    "salary": "20-30K",
    "tags": ["抖音"],
    "snippet": "负责抖音直播运营与千川投放，带团队。",
}


def wait_until(pred, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return bool(pred())


class SearchUrlAndJdQualityTest(unittest.TestCase):
    """BOSS 搜索页是单数 /web/geek/job；岗位详情 URL 不应被误判成搜索页。"""

    def test_boss_search_url_accepts_real_list_urls_only(self):
        self.assertTrue(jsr.is_boss_search_url(
            "https://www.zhipin.com/web/geek/job?query=x&city=101020100"))
        self.assertTrue(jsr.is_boss_search_url("https://www.zhipin.com/web/geek/jobs"))
        self.assertTrue(jsr.is_boss_search_url("https://www.zhipin.com/web/geek/job/"))
        self.assertTrue(jsr.is_boss_search_url("http://zhipin.com/web/geek/job#top"))

        self.assertFalse(jsr.is_boss_search_url(
            "https://www.zhipin.com/job_detail/abc.html?lid=x&securityId=y"))
        self.assertFalse(jsr.is_boss_search_url(
            "https://www.zhipin.com/job_detail/abc.html?from=https://www.zhipin.com/web/geek/job"))
        self.assertFalse(jsr.is_boss_search_url(
            "https://www.zhipin.com/job_detail/abc.html?from=https://www.zhipin.com/web/geek/jobs"))
        self.assertFalse(jsr.is_boss_search_url("https://www.zhipin.com/web/geek/job-detail?x=1"))
        self.assertFalse(jsr.is_boss_search_url("https://www.zhipin.com/web/geek/jobsx"))
        self.assertFalse(jsr.is_boss_search_url("https://example.com/web/geek/job?query=x"))
        self.assertFalse(jsr.is_boss_search_url(""))

    def test_jd_quality_flags_real_singular_search_url_without_seo_title(self):
        # 之前只匹配 /web/geek/jobs；真实搜索页是单数 /job 且标题未必带 SEO 字样，
        # 正文只要较长就会被误判为 ok。
        job = {"title": "抖音运营招聘-BOSS直聘", "url": SEARCH_URL,
               "company": "", "location": "", "salary": "", "jd": OK_JD * 2}
        q = jk.jd_quality(job)
        self.assertEqual(q["level"], "not_job")

    def test_jd_quality_does_not_flag_job_detail_url_with_search_like_query(self):
        for url in (
            "https://www.zhipin.com/job_detail/abc.html?from=https://www.zhipin.com/web/geek/job",
            "https://www.zhipin.com/job_detail/abc.html?from=https://www.zhipin.com/web/geek/jobs",
        ):
            job = {"title": "抖音运营主管", "company": "某科技", "location": "上海",
                   "salary": "20-30K", "url": url, "jd": OK_JD}
            q = jk.jd_quality(job)
            self.assertEqual(q["level"], "ok", (url, q))
            self.assertEqual(q["chars"], len(OK_JD))

    def test_pick_boss_tab_prefers_singular_search_tab_over_home(self):
        tabs = [
            {"id": "home", "title": "BOSS直聘", "url": "https://www.zhipin.com/"},
            {"id": "search", "title": "「抖音运营」上海招聘-BOSS直聘", "url": SEARCH_URL},
            {"id": "job", "title": "抖音运营主管",
             "url": "https://www.zhipin.com/job_detail/abc.html"},
        ]
        with mock.patch.object(jsr.jb, "list_tabs", return_value=tabs):
            picked = jsr._pick_boss_tab(9222)
        self.assertEqual(picked["id"], "search")

    def test_pick_boss_tab_ignores_detail_tab_with_search_like_query(self):
        tabs = [
            {"id": "detail", "title": "抖音运营主管",
             "url": "https://www.zhipin.com/job_detail/abc.html"
                    "?from=https://www.zhipin.com/web/geek/jobs"},
            {"id": "search", "title": "「抖音运营」上海招聘-BOSS直聘", "url": SEARCH_URL},
        ]
        with mock.patch.object(jsr.jb, "list_tabs", return_value=tabs):
            picked = jsr._pick_boss_tab(9222)
        self.assertEqual(picked["id"], "search")


class _IsolatedDataTest(unittest.TestCase):
    """所有写入都指向临时目录。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-search-test-")
        base = Path(self._tmp.name)
        self.base = base
        self._patches = []
        jobkit_values = {
            "DATA": base / "data",
            "JOBS": base / "data" / "jobs",
            "REPORTS": base / "data" / "reports",
            "RESUMES": base / "data" / "resumes",
            "GREETINGS": base / "data" / "greetings",
            "INTERVIEW": base / "data" / "interview",
            "SEARCH_DIR": base / "data" / "search",
            "PROFILE": base / "profile",
            "UI": base / "ui",
        }
        for name, value in jobkit_values.items():
            p = mock.patch.object(jk, name, value)
            p.start()
            self._patches.append(p)
        screen_values = {
            "DATA": base / "data",
            "PROFILE": base / "profile",
            "SCREEN_DIR": base / "data" / "screening",
        }
        for name, value in screen_values.items():
            p = mock.patch.object(jscr, name, value)
            p.start()
            self._patches.append(p)
        (base / "data").mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def assertGuardFree(self, acquire, release, rid):
        if acquire(rid):
            release(rid)
            return
        self.fail("run guard for %s was not released" % rid)

    def makeScreenRun(self, done=True, grade="推荐"):
        run = jscr.create_run_from_cards(
            {"id": "tab-screen", "title": "职位搜索", "url": SEARCH_URL},
            [dict(CARD)], source="search", note="测试")
        rid = run["id"]
        run = jscr.load_run(rid)
        if done:
            it = run["items"][0]
            it["grade"] = grade
            it["fit"] = 86
            it["reason"] = "测试"
            run["status"] = "done"
            run["phase"] = "完成"
            run["graded"] = 1
            jscr._save(run)
            run = jscr.load_run(rid)
        return run


class ScreeningConcurrencyTest(_IsolatedDataTest):
    def test_grade_run_waits_for_transient_guard_holder(self):
        """后台线程刚启动时，别的请求短暂拿到 guard 后应被等过去，不能静默退出。"""
        run = self.makeScreenRun(done=False)
        rid = run["id"]
        entered = threading.Event()
        release = threading.Event()
        attempt = threading.Event()
        real_load = jscr.load_run
        real_acquire = jscr.acquire_run_guard
        comp_errors = []

        def slow_load(run_id):
            if threading.current_thread().name == "competitor":
                entered.set()
                release.wait(5)
            return real_load(run_id)

        def observe_acquire(run_id, *args, **kwargs):
            if threading.current_thread().name == "grade-worker":
                attempt.set()
            return real_acquire(run_id, *args, **kwargs)

        def competitor():
            try:
                jfd.start(rid)
            except jfd.DeepError as e:
                comp_errors.append(e)
            except Exception as e:  # noqa: BLE001
                comp_errors.append(e)

        def fake_grade_items(run_, items, cfg, ctx, save_fn=None):
            for it in items:
                it["grade"] = "推荐"
                it["fit"] = 88
                it["reason"] = "测试"
            run_["graded"] = len(items)
            return True

        th = threading.Thread(target=jscr.grade_run, args=(rid,), daemon=True,
                              name="grade-worker")
        comp = threading.Thread(target=competitor, daemon=True, name="competitor")
        th_started = False
        with mock.patch.object(jscr, "load_run", side_effect=slow_load), \
                mock.patch.object(jscr, "acquire_run_guard", side_effect=observe_acquire), \
                mock.patch.object(jscr.ja, "_effective", return_value={"model": "test-model"}), \
                mock.patch.object(jscr, "_context", return_value={}), \
                mock.patch.object(jscr, "_grade_items", side_effect=fake_grade_items), \
                mock.patch.object(jfd.ja, "public_config",
                                  return_value={"configured": True, "model": "test-model"}), \
                mock.patch.object(jfd.jb, "get_session",
                                  side_effect=AssertionError("初筛未完成时不应启动完整 JD 复评")):
            comp.start()
            try:
                self.assertTrue(entered.wait(3), "竞争对手没有短暂拿到 guard")
                th.start()
                th_started = True
                self.assertTrue(attempt.wait(3), "grade_run 没有尝试获取 guard")
                th.join(0.5)
                self.assertTrue(th.is_alive(), "guard 被短暂占用时 grade_run 不应直接退出")
                self.assertEqual(real_load(rid)["status"], "running")
            finally:
                release.set()
                comp.join(3)
                if th_started:
                    th.join(3)
            self.assertFalse(th.is_alive())
            self.assertEqual(len(comp_errors), 1)
            self.assertIsInstance(comp_errors[0], jfd.DeepError)
        final = jscr.load_run(rid)
        self.assertEqual(final["status"], "done")
        self.assertEqual(final["items"][0]["grade"], "推荐")
        self.assertGuardFree(jscr.acquire_run_guard, jscr.release_run_guard, rid)

    def test_run_screening_waits_for_transient_guard_holder(self):
        """读列表的后台线程同样要等过短暂的 guard 占用，不能留下永久 running。"""
        run = jscr.create_run(
            {"id": "tab-1", "title": "职位搜索", "url": SEARCH_URL}, 0)
        rid = run["id"]
        entered = threading.Event()
        release = threading.Event()
        attempt = threading.Event()
        extracted = threading.Event()
        closed = threading.Event()
        real_load = jscr.load_run
        real_acquire = jscr.acquire_run_guard
        comp_errors = []

        class FakeTabSession:
            def close(self):
                closed.set()

        def slow_load(run_id):
            if threading.current_thread().name == "competitor":
                entered.set()
                release.wait(5)
            return real_load(run_id)

        def observe_acquire(run_id, *args, **kwargs):
            if threading.current_thread().name == "screen-worker":
                attempt.set()
            return real_acquire(run_id, *args, **kwargs)

        def fake_extract(ts):
            extracted.set()
            return {"url": SEARCH_URL, "title": "「抖音运营」上海招聘-BOSS直聘",
                    "cards": [dict(CARD)]}

        def fake_grade_items(run_, items, cfg, ctx, save_fn=None):
            for it in items:
                it["grade"] = "可看"
                it["fit"] = 70
                it["reason"] = "测试"
            run_["graded"] = len(items)
            return True

        def competitor():
            try:
                jfd.start(rid)
            except jfd.DeepError as e:
                comp_errors.append(e)
            except Exception as e:  # noqa: BLE001
                comp_errors.append(e)

        th = threading.Thread(target=jscr.run_screening, args=(rid, 9222, "tab-1"),
                              daemon=True, name="screen-worker")
        comp = threading.Thread(target=competitor, daemon=True, name="competitor")
        th_started = False
        with mock.patch.object(jscr, "load_run", side_effect=slow_load), \
                mock.patch.object(jscr, "acquire_run_guard", side_effect=observe_acquire), \
                mock.patch.object(jscr.ja, "_effective", return_value={"model": "test-model"}), \
                mock.patch.object(jscr, "_context", return_value={}), \
                mock.patch.object(jscr.jb, "_tab_session", return_value=FakeTabSession()), \
                mock.patch.object(jscr, "_extract", side_effect=fake_extract), \
                mock.patch.object(jscr, "_grade_items", side_effect=fake_grade_items), \
                mock.patch.object(jfd.ja, "public_config",
                                  return_value={"configured": True, "model": "test-model"}), \
                mock.patch.object(jfd.jb, "get_session",
                                  side_effect=AssertionError("初筛未完成时不应启动完整 JD 复评")):
            comp.start()
            try:
                self.assertTrue(entered.wait(3), "竞争对手没有短暂拿到 guard")
                th.start()
                th_started = True
                self.assertTrue(attempt.wait(3), "run_screening 没有尝试获取 guard")
                th.join(0.5)
                self.assertTrue(th.is_alive(), "guard 被短暂占用时 run_screening 不应直接退出")
                self.assertEqual(real_load(rid)["status"], "running")
            finally:
                release.set()
                comp.join(3)
                if th_started:
                    th.join(3)
            self.assertFalse(th.is_alive())
            self.assertEqual(len(comp_errors), 1)
            self.assertIsInstance(comp_errors[0], jfd.DeepError)
        self.assertTrue(extracted.is_set(), "run_screening 等待后没有真正读取列表")
        self.assertTrue(closed.wait(1), "读取标签页后没有关闭临时会话")
        final = jscr.load_run(rid)
        self.assertEqual(final["status"], "done")
        self.assertEqual([it["grade"] for it in final["items"]], ["可看"])
        self.assertGuardFree(jscr.acquire_run_guard, jscr.release_run_guard, rid)

    def test_mark_error_waits_for_transient_guard_holder(self):
        """mark_error 即使遇到竞态也不能静默丢错，等锁释放后应写入 error。"""
        run = self.makeScreenRun(done=False)
        rid = run["id"]
        self.assertTrue(jscr.acquire_run_guard(rid))
        real_acquire = jscr.acquire_run_guard
        attempt = threading.Event()

        def observe_acquire(run_id, *args, **kwargs):
            if threading.current_thread().name == "marker":
                attempt.set()
            return real_acquire(run_id, *args, **kwargs)

        th = threading.Thread(target=jscr.mark_error, args=(rid, "模拟错误"),
                              daemon=True, name="marker")
        with mock.patch.object(jscr, "acquire_run_guard", side_effect=observe_acquire):
            th.start()
            try:
                self.assertTrue(attempt.wait(3), "mark_error 没有尝试获取 guard")
                th.join(0.5)
                self.assertTrue(th.is_alive(), "guard 被短暂占用时 mark_error 不应静默返回")
                self.assertEqual(jscr.load_run(rid)["status"], "running")
            finally:
                jscr.release_run_guard(rid)
                th.join(3)
            self.assertFalse(th.is_alive())
        final = jscr.load_run(rid)
        self.assertEqual(final["status"], "error")
        self.assertEqual(final["error"], "模拟错误")
        self.assertGuardFree(jscr.acquire_run_guard, jscr.release_run_guard, rid)

    def test_grade_run_holds_guard_and_blocks_deep_and_import(self):
        run = self.makeScreenRun(done=False)
        rid = run["id"]
        iid = run["items"][0]["id"]
        entered = threading.Event()
        release = threading.Event()

        def fake_grade_items(run_, items, cfg, ctx, save_fn=None):
            entered.set()
            release.wait(5)
            for it in items:
                it["grade"] = "推荐"
                it["fit"] = 88
                it["reason"] = "测试"
            run_["graded"] = len(items)
            return True

        th = threading.Thread(target=jscr.grade_run, args=(rid,), daemon=True)
        with mock.patch.object(jscr.ja, "_effective", return_value={"model": "test-model"}), \
                mock.patch.object(jscr, "_context", return_value={}), \
                mock.patch.object(jscr, "_grade_items", side_effect=fake_grade_items), \
                mock.patch.object(jfd.ja, "public_config",
                                  return_value={"configured": True, "model": "test-model"}), \
                mock.patch.object(jfd.jb, "get_session",
                                  side_effect=AssertionError("初筛还没结束时不应启动完整 JD 复评")):
            th.start()
            try:
                self.assertTrue(entered.wait(3), "grade_run 没有进入 AI 判断")
                with self.assertRaises(jfd.DeepError) as cm:
                    jfd.start(rid)
                self.assertIn("正在初筛", str(cm.exception))
                with self.assertRaises(ValueError) as cm2:
                    jk.screening_import(rid, iid)
                self.assertIn("还在运行", str(cm2.exception))
                self.assertFalse(jscr.acquire_run_guard(rid))
            finally:
                release.set()
                th.join(3)
        self.assertFalse(th.is_alive())
        final = jscr.load_run(rid)
        self.assertEqual(final["status"], "done")
        self.assertEqual(final["items"][0]["grade"], "推荐")
        self.assertGuardFree(jscr.acquire_run_guard, jscr.release_run_guard, rid)

    def test_run_screening_holds_guard_while_reading_cards(self):
        run = jscr.create_run(
            {"id": "tab-1", "title": "职位搜索", "url": SEARCH_URL}, 0)
        rid = run["id"]
        entered = threading.Event()
        release = threading.Event()
        closed = threading.Event()

        class FakeTabSession:
            def close(self):
                closed.set()

        def fake_extract(ts):
            entered.set()
            release.wait(5)
            return {"url": SEARCH_URL, "title": "「抖音运营」上海招聘-BOSS直聘",
                    "cards": [dict(CARD)]}

        def fake_grade_items(run_, items, cfg, ctx, save_fn=None):
            for it in items:
                it["grade"] = "可看"
                it["fit"] = 70
                it["reason"] = "测试"
            run_["graded"] = len(items)
            return True

        th = threading.Thread(target=jscr.run_screening, args=(rid, 9222, "tab-1"), daemon=True)
        with mock.patch.object(jscr.ja, "_effective", return_value={"model": "test-model"}), \
                mock.patch.object(jscr, "_context", return_value={}), \
                mock.patch.object(jscr.jb, "_tab_session", return_value=FakeTabSession()), \
                mock.patch.object(jscr, "_extract", side_effect=fake_extract), \
                mock.patch.object(jscr, "_grade_items", side_effect=fake_grade_items), \
                mock.patch.object(jfd.ja, "public_config",
                                  return_value={"configured": True, "model": "test-model"}), \
                mock.patch.object(jfd.jb, "get_session",
                                  side_effect=AssertionError("初筛还没结束时不应启动完整 JD 复评")):
            th.start()
            try:
                self.assertTrue(entered.wait(3), "run_screening 没有进入读卡片阶段")
                with self.assertRaises(jfd.DeepError):
                    jfd.start(rid)
                with self.assertRaises(ValueError) as cm:
                    jk.screening_import(rid, "it-0001")
                self.assertIn("还在运行", str(cm.exception))
                self.assertFalse(jscr.acquire_run_guard(rid))
            finally:
                release.set()
                th.join(3)
        self.assertFalse(th.is_alive())
        self.assertTrue(closed.wait(1), "读取标签页后没有关闭临时会话")
        final = jscr.load_run(rid)
        self.assertEqual(final["status"], "done")
        self.assertEqual([it["grade"] for it in final["items"]], ["可看"])
        self.assertGuardFree(jscr.acquire_run_guard, jscr.release_run_guard, rid)

    def test_deep_start_refuses_running_screen_and_releases_guard(self):
        run = self.makeScreenRun(done=False)
        rid = run["id"]
        with mock.patch.object(jfd.ja, "public_config",
                               return_value={"configured": True, "model": "test-model"}), \
                mock.patch.object(jfd.jb, "get_session",
                                  side_effect=AssertionError("初筛还在跑时不应连接浏览器")):
            with self.assertRaises(jfd.DeepError) as cm:
                jfd.start(rid)
            self.assertIn("初筛还在跑", str(cm.exception))
            self.assertGuardFree(jscr.acquire_run_guard, jscr.release_run_guard, rid)

            # 没有后台线程时，screening_import 也必须拒绝 running 的初筛并在之后释放锁。
            with self.assertRaises(ValueError) as cm2:
                jk.screening_import(rid, "it-0001")
            self.assertIn("还在跑", str(cm2.exception))
            self.assertGuardFree(jscr.acquire_run_guard, jscr.release_run_guard, rid)

            # 让 run 看起像已经完成；校验 deep 入口的写入路径能被正常释放。
            run = jscr.load_run(rid)
            run["status"] = "partial"
            jscr._save(run)
            with self.assertRaises(jfd.DeepError):
                jfd.start(rid, ["no-such-id"])
            self.assertGuardFree(jscr.acquire_run_guard, jscr.release_run_guard, rid)

    def test_deep_worker_holds_guard_and_blocks_import_until_finished(self):
        run = self.makeScreenRun(done=True)
        rid = run["id"]
        iid = run["items"][0]["id"]
        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        def fake_worker_locked(run_id, port):
            started.set()
            release.wait(5)
            r = jscr.load_run(run_id)
            r["deep_status"] = "done"
            r["deep_phase"] = "完成"
            jscr._save(r)
            finished.set()

        with mock.patch.object(jfd.ja, "public_config",
                               return_value={"configured": True, "model": "test-model"}), \
                mock.patch.object(jfd.jb, "get_session", return_value={"port": 9222}), \
                mock.patch.object(jfd, "_worker_locked", side_effect=fake_worker_locked):
            got = jfd.start(rid)
            self.assertEqual(got["deep_status"], "running")
            try:
                self.assertTrue(started.wait(3), "完整 JD 后台线程没有启动")
                with self.assertRaises(jfd.DeepError) as cm:
                    jfd.start(rid)
                self.assertIn("正在初筛、补全 JD 或导入", str(cm.exception))
                with self.assertRaises(ValueError) as cm2:
                    jk.screening_import(rid, iid)
                self.assertIn("还在运行", str(cm2.exception))
                self.assertFalse(jscr.acquire_run_guard(rid))
            finally:
                release.set()
                self.assertTrue(finished.wait(3))

            def guard_free():
                if jscr.acquire_run_guard(rid):
                    jscr.release_run_guard(rid)
                    return True
                return False

            self.assertTrue(wait_until(guard_free, 3), "完整 JD 结束后没有释放 write guard")
            job, existed, after = jk.screening_import(rid, iid)
            self.assertFalse(existed)
            self.assertEqual(job["id"], after["items"][0]["job_id"])
            self.assertTrue((jk.JOBS / (job["id"] + ".json")).exists())
            self.assertEqual(after["deep_status"], "done")


class SearchRunConcurrencyTest(_IsolatedDataTest):
    def test_search_worker_holds_guard_until_done_then_import_succeeds(self):
        item = {
            "id": "it-0001", "match": True, "manual_excluded": False,
            "title": "抖音运营主管", "company": "某科技", "location": "上海",
            "salary": "20-30K", "url": "https://www.zhipin.com/job_detail/abc.html?lid=test",
            "snippet": "负责抖音直播运营与千川投放，带团队。", "job_id": "",
        }
        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        def fake_worker_locked(rid):
            try:
                started.set()
                release.wait(5)
                run = jsr._load(rid)
                run["items"] = [dict(item)]
                jsr._recount(run)
                jsr._finish(run, "done", "完成：测试")
                finished.set()
            finally:
                with jsr._LOCK:
                    if jsr._ACTIVE.get("run_id") == rid:
                        jsr._ACTIVE["run_id"] = ""

        tab = {"id": "search-tab", "title": "「抖音运营」上海招聘-BOSS直聘", "url": SEARCH_URL}
        prefs = {"search_queries": ["抖音运营"], "search_pages": 1, "skip_seen": False}
        with mock.patch.object(jsr.jb, "get_session", return_value={"port": 9222}), \
                mock.patch.object(jsr, "_pick_boss_tab", return_value=tab), \
                mock.patch.object(jsr, "_worker_locked", side_effect=fake_worker_locked):
            run = jsr.start(prefs)
            rid = run["id"]
            try:
                self.assertEqual(run["status"], "running")
                self.assertTrue(started.wait(3), "找岗位后台线程没有启动")
                with self.assertRaises(jsr.SearchError) as cm:
                    jsr.import_selected(rid, ["it-0001"])
                self.assertIn("还在跑或正在处理", str(cm.exception))
                with self.assertRaises(jsr.SearchError):
                    jsr.mark_excluded(rid, "it-0001", "测试原因")
                with self.assertRaises(jsr.SearchError):
                    jsr.remove_exclusion("ex-0001", rid)
                with self.assertRaises(jsr.SearchError):
                    jsr.start(prefs)
                self.assertFalse(jsr._acquire_run_guard(rid))
            finally:
                release.set()
                self.assertTrue(finished.wait(3))

            def guard_free():
                if jsr._acquire_run_guard(rid):
                    jsr._release_run_guard(rid)
                    return True
                return False

            self.assertTrue(wait_until(guard_free, 3), "找岗位结束后没有释放 write guard")
            added, existed, done = jsr.import_selected(rid, ["it-0001"])
            self.assertEqual((added, existed), (1, 0))
            self.assertTrue(done["items"][0]["job_id"])
            self.assertTrue((jk.JOBS / (done["items"][0]["job_id"] + ".json")).exists())
            added2, existed2, _ = jsr.import_selected(rid, ["it-0001"])
            self.assertEqual((added2, existed2), (0, 1))
            self.assertEqual(len(list(jk.JOBS.glob("*.json"))), 1)


class SearchStaleReaperTest(_IsolatedDataTest):
    """_reap_stale 与 start / worker 的并发交错：必须在同一把 run guard 内重读再写。"""

    def _item(self):
        return {
            "id": "it-0001", "match": True, "manual_excluded": False,
            "title": "抖音运营主管", "company": "某科技", "location": "上海",
            "salary": "20-30K", "url": "https://www.zhipin.com/job_detail/abc.html?lid=test",
            "snippet": "负责抖音直播运营与千川投放，带团队。", "job_id": "",
        }

    def _tab_and_prefs(self):
        tab = {"id": "search-tab", "title": "「抖音运营」上海招聘-BOSS直聘", "url": SEARCH_URL}
        prefs = {"search_queries": ["抖音运营"], "search_pages": 1, "skip_seen": False}
        return tab, prefs

    def _assert_guard_free(self, rid):
        def guard_free():
            if jsr._acquire_run_guard(rid):
                jsr._release_run_guard(rid)
                return True
            return False

        self.assertTrue(wait_until(guard_free, 3), "找岗位结束后没有释放 write guard")

    def _fake_worker(self, started, release, finished):
        def fake_worker_locked(rid):
            try:
                started.set()
                release.wait(5)
                run = jsr._load(rid)
                run["items"] = [self._item()]
                jsr._recount(run)
                jsr._finish(run, "done", "完成：测试")
            finally:
                with jsr._LOCK:
                    if jsr._ACTIVE.get("run_id") == rid:
                        jsr._ACTIVE["run_id"] = ""
                finished.set()

        return fake_worker_locked

    def test_reap_stale_still_marks_orphan_but_not_active_or_guarded_run(self):
        rid = "srch-261226-190000-abc123"
        jsr._save({
            "id": rid, "status": "running", "phase": "正在读取", "error": "",
            "items": [], "created_at": jsr._now(), "updated_at": jsr._now(),
            "finished_at": "",
        })
        prev_active = jsr._ACTIVE.get("run_id")

        # active 标记还在（即使 guard 意外空闲）不能回收。
        jsr._ACTIVE["run_id"] = rid
        try:
            jsr._reap_stale()
            self.assertEqual(jsr._load(rid)["status"], "running")
        finally:
            jsr._ACTIVE["run_id"] = prev_active

        # 拿不到同一把 run guard（worker / 导入 / 标记正在处理）时跳过，不写旧快照。
        self.assertTrue(jsr._acquire_run_guard(rid))
        try:
            jsr._reap_stale()
            self.assertEqual(jsr._load(rid)["status"], "running")
        finally:
            jsr._release_run_guard(rid)

        # 真正没有 active、也没有 guard 的孤儿 running 才回收。
        jsr._reap_stale()
        final = jsr._load(rid)
        self.assertEqual(final["status"], "error")
        self.assertEqual(final["phase"], "上次找岗位被中断")
        self.assertIn("上次找岗位没有正常结束", final["error"])
        self.assertTrue(final["finished_at"])
        self._assert_guard_free(rid)

    def test_reap_stale_skips_run_started_after_active_snapshot(self):
        """复现窗口：reaper 先读旧 _ACTIVE（空）→ start 写出新 run → reaper 扫到 running。"""
        tab, prefs = self._tab_and_prefs()
        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        real_dir = jsr._dir
        at_scan = threading.Event()
        resume = threading.Event()
        gated = {"used": False}
        reaper = threading.Thread(target=jsr._reap_stale, daemon=True, name="reaper")

        def gated_dir():
            if threading.current_thread() is reaper and not gated["used"]:
                gated["used"] = True
                at_scan.set()
                resume.wait(5)
            return real_dir()

        with mock.patch.object(jsr, "_dir", side_effect=gated_dir), \
                mock.patch.object(jsr.jb, "get_session", return_value={"port": 9222}), \
                mock.patch.object(jsr, "_pick_boss_tab", return_value=tab), \
                mock.patch.object(jsr, "_worker_locked",
                                  side_effect=self._fake_worker(started, release, finished)):
            reaper.start()
            rid = ""
            try:
                self.assertTrue(at_scan.wait(3), "_reap_stale 没有开始扫描")
                run = jsr.start(prefs)
                rid = run["id"]
                self.assertTrue(started.wait(3), "找岗位后台线程没有启动")
                resume.set()
                reaper.join(3)
                self.assertFalse(reaper.is_alive(), "_reap_stale 没有结束")
                # 旧实现此时已拿旧 _ACTIVE 快照把新 run 写成了 error。
                self.assertEqual(jsr._load(rid)["status"], "running",
                                 "重扫把刚启动的 run 误标成了 error")
            finally:
                resume.set()
                release.set()
                reaper.join(3)
        self.assertTrue(finished.wait(3), "找岗位后台线程没有完成")
        final = jsr._load(rid)
        self.assertEqual(final["status"], "done")
        self.assertEqual([it["id"] for it in final["items"]], ["it-0001"])
        self._assert_guard_free(rid)

    def test_reap_stale_does_not_overwrite_result_with_stale_snapshot(self):
        """复现窗口：reaper 已读 running 旧快照，worker 写入 done 后，reaper 再保存。"""
        tab, prefs = self._tab_and_prefs()
        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        real_dir = jsr._dir
        real_save = jsr._save
        at_scan = threading.Event()
        resume = threading.Event()
        reap_at_save = threading.Event()
        allow_save = threading.Event()
        gated = {"used": False}
        reaper = threading.Thread(target=jsr._reap_stale, daemon=True, name="reaper")

        def gated_dir():
            if threading.current_thread() is reaper and not gated["used"]:
                gated["used"] = True
                at_scan.set()
                resume.wait(5)
            return real_dir()

        def gated_save(run):
            # 只在 reaper 线程拦截写盘：模拟"已读到 running 旧快照、写回前被切走"。
            if threading.current_thread() is reaper:
                reap_at_save.set()
                allow_save.wait(5)
            return real_save(run)

        with mock.patch.object(jsr, "_dir", side_effect=gated_dir), \
                mock.patch.object(jsr, "_save", side_effect=gated_save), \
                mock.patch.object(jsr.jb, "get_session", return_value={"port": 9222}), \
                mock.patch.object(jsr, "_pick_boss_tab", return_value=tab), \
                mock.patch.object(jsr, "_worker_locked",
                                  side_effect=self._fake_worker(started, release, finished)):
            reaper.start()
            rid = ""
            try:
                self.assertTrue(at_scan.wait(3), "_reap_stale 没有开始扫描")
                run = jsr.start(prefs)
                rid = run["id"]
                self.assertTrue(started.wait(3), "找岗位后台线程没有启动")
                resume.set()
                # 旧实现读到 running 后会走到被拦住的 _save；新实现会直接跳过并结束。
                deadline = time.time() + 3
                while (time.time() < deadline and reaper.is_alive()
                       and not reap_at_save.is_set()):
                    time.sleep(0.01)
                # 让 worker 完成并写入 done，然后放行旧快照写回。
                release.set()
                self.assertTrue(finished.wait(3), "找岗位后台线程没有完成")
                allow_save.set()
                reaper.join(3)
                self.assertFalse(reaper.is_alive(), "_reap_stale 没有结束")
            finally:
                resume.set()
                release.set()
                allow_save.set()
                reaper.join(3)
        final = jsr._load(rid)
        self.assertEqual(final["status"], "done",
                         "陈旧 running 快照覆盖了 worker 已写回的 done 结果")
        self.assertEqual([it["id"] for it in final["items"]], ["it-0001"])
        self._assert_guard_free(rid)


class SearchStartPrefsRaceTest(_IsolatedDataTest):
    """start() 先判活动 run 再保存条件：失败的重复/并发启动不能覆盖正在跑的条件。"""

    TAB = {"id": "search-tab", "title": "「抖音运营」上海招聘-BOSS直聘", "url": SEARCH_URL}

    def _prefs(self, query):
        return {"search_queries": [query], "search_pages": 1, "skip_seen": False}

    def _fake_worker(self, started, release, finished, calls):
        def fake_worker_locked(rid):
            calls.append(rid)
            try:
                started.set()
                release.wait(5)
                run = jsr._load(rid)
                jsr._finish(run, "done", "完成：测试")
            finally:
                with jsr._LOCK:
                    if jsr._ACTIVE.get("run_id") == rid:
                        jsr._ACTIVE["run_id"] = ""
                finished.set()
        return fake_worker_locked

    def test_restart_while_active_rejects_before_saving_prefs(self):
        """运行中重复启动必须报"已有一轮"且不改写 config.json。"""
        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        calls = []
        first = self._prefs("抖音运营")
        overwrite = self._prefs("直播运营")
        with mock.patch.object(jsr.jb, "get_session", return_value={"port": 9222}), \
                mock.patch.object(jsr, "_pick_boss_tab", return_value=self.TAB), \
                mock.patch.object(jsr, "_worker_locked",
                                  side_effect=self._fake_worker(started, release, finished, calls)):
            run = jsr.start(first)
            rid = run["id"]
            try:
                self.assertTrue(started.wait(3), "找岗位后台线程没有启动")
                before = jk.search_prefs()
                before_text = (jk.PROFILE / "config.json").read_text(encoding="utf-8")
                with self.assertRaises(jsr.SearchError) as cm:
                    jsr.start(overwrite)
                self.assertIn("已有一轮找岗位在跑", str(cm.exception))
                self.assertEqual(jk.search_prefs(), before)
                self.assertEqual((jk.PROFILE / "config.json").read_text(encoding="utf-8"),
                                 before_text)
                self.assertEqual(jsr._load(rid)["queries"], ["抖音运营"])
            finally:
                release.set()
                self.assertTrue(finished.wait(3), "找岗位后台线程没有完成")

    def test_concurrent_start_failure_cannot_overwrite_winner_prefs(self):
        """A 正保存条件时 B 同时启动：只有抢到 _LOCK 的 A 能保存并启动，B 直接失败。"""
        started = threading.Event()
        release_worker = threading.Event()
        finished = threading.Event()
        worker_calls = []
        a_saved = threading.Event()
        b_saved = threading.Event()
        release_a = threading.Event()
        runs, errors = {}, {}
        a_prefs = self._prefs("抖音运营")
        b_prefs = self._prefs("直播运营")
        original_save = jk.save_search_prefs

        def gated_save(patch):
            # A 停在保存条件这一步，给 B 同时启动的机会；旧实现下 B 能绕过 A 抢先保存并启动。
            name = threading.current_thread().name
            if name == "start-A":
                a_saved.set()
                release_a.wait(5)
            elif name == "start-B":
                b_saved.set()
            return original_save(patch)

        def call_start(key, prefs):
            try:
                runs[key] = jsr.start(prefs)
            except Exception as exc:
                errors[key] = exc

        threads = [
            threading.Thread(target=call_start, args=("A", a_prefs),
                             name="start-A", daemon=True),
            threading.Thread(target=call_start, args=("B", b_prefs),
                             name="start-B", daemon=True),
        ]
        with mock.patch.object(jk, "save_search_prefs", side_effect=gated_save), \
                mock.patch.object(jsr.jb, "get_session", return_value={"port": 9222}), \
                mock.patch.object(jsr, "_pick_boss_tab", return_value=self.TAB), \
                mock.patch.object(jsr, "_worker_locked",
                                  side_effect=self._fake_worker(started, release_worker,
                                                                finished, worker_calls)):
            threads[0].start()
            try:
                self.assertTrue(a_saved.wait(3), "A 没有进入保存条件")
                threads[1].start()
                b_got_through = b_saved.wait(0.5)
                release_a.set()
                threads[0].join(3)
                threads[1].join(3)
                if runs:
                    self.assertTrue(started.wait(3), "找岗位后台线程没有启动")
                    release_worker.set()
                    self.assertTrue(finished.wait(3), "找岗位后台线程没有完成")
            finally:
                release_a.set()
                release_worker.set()
                for th in threads:
                    if th.ident is not None:
                        th.join(3)

        self.assertFalse(b_got_through, "B 在 A 持有 _LOCK 时也保存了条件，可能覆盖活动 run 的配置")
        self.assertEqual(sorted(runs), ["A"])
        self.assertEqual(sorted(errors), ["B"])
        self.assertIn("已有一轮找岗位在跑", str(errors["B"]))
        self.assertEqual(worker_calls, [runs["A"]["id"]])
        self.assertEqual(runs["A"]["queries"], ["抖音运营"])
        self.assertEqual(jsr._load(runs["A"]["id"])["queries"], ["抖音运营"])
        self.assertEqual(jk.search_prefs()["search_queries"], ["抖音运营"])


if __name__ == "__main__":
    unittest.main()
