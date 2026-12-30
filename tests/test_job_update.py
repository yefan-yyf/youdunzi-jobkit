# -*- coding: utf-8 -*-
"""岗位库「四站更新」回归测试（纯临时目录 + 替身，不联网、不启动 Chrome）。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import jobkit as jk
import jobkit_browser as jb
import jobkit_platforms as jpl
import jobkit_search_run as jsr
import jobkit_update as jup


class _Isolated(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-update-test-")
        self.data_dir = Path(self._tmp.name) / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._patches = [
            mock.patch.object(jk, "DATA", self.data_dir),
            mock.patch.object(jk, "browser_preferred_port", return_value=9223),
            mock.patch.object(jup, "time", wraps=__import__("time")),
        ]
        for p in self._patches:
            p.start()
        self.prefs = {
            "search_queries": ["抖音千川投手", " 千川投手 "],
            "city_include": ["上海", "杭州"],
            "search_pages": 2,
        }
        self._prefs_patch = mock.patch.object(jk, "search_prefs", side_effect=lambda: dict(self.prefs))
        self._prefs_patch.start()

    def tearDown(self):
        self._prefs_patch.stop()
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def state(self):
        return json.loads((self.data_dir / "job_updates.json").read_text(encoding="utf-8"))


class ApiPayloadTest(_Isolated):
    def test_payload_lists_four_sites_conditions_limits_and_known_last_only(self):
        (self.data_dir / "job_updates.json").write_text(json.dumps({
            "boss": {"ok": True, "added": 1, "updated_at": "2026-12-30T01:00:00+08:00"},
            "unknown": {"ok": True, "added": 999},
            "liepin": "bad-data",
        }), encoding="utf-8")
        got = jup.api_payload()
        self.assertTrue(got["ok"])
        self.assertEqual([s["key"] for s in got["sites"]], ["boss", "liepin", "zhaopin", "51job"])
        self.assertEqual([s["name"] for s in got["sites"]], ["BOSS直聘", "猎聘", "智联招聘", "前程无忧"])
        self.assertEqual(got["queries"], ["抖音千川投手", "千川投手"])
        self.assertEqual(got["city"], "上海")
        self.assertEqual(got["last"].keys(), {"boss"})
        self.assertEqual(got["last"]["boss"]["added"], 1)
        self.assertEqual(got["limits"]["boss_queries"], 3)
        self.assertEqual(got["limits"]["platform_records"], jpl.MAX_RECORDS)

    def test_query_plan_trims_city_and_caps_queries_at_three(self):
        q, city = jup._query_plan({"search_queries": [" a ", "", "b", "c", "d"], "city_include": ["", " 上海 "]})
        self.assertEqual(q, ["a", "b", "c"])
        self.assertEqual(city, "上海")

    def test_query_plan_rejects_empty_queries_with_actionable_message(self):
        with self.assertRaises(jup.UpdateError) as cm:
            jup._query_plan({"search_queries": [], "city_include": ["上海"]})
        self.assertIn("先到「搜岗位」", str(cm.exception))


class PlatformUpdateTest(_Isolated):
    def _p_open(self, key, query, city, data_dir=None, preferred_port=None):
        self.assertEqual((key, query, city, preferred_port), ("liepin", "抖音千川投手", "上海", 9223))
        self.assertEqual(data_dir, self.data_dir)
        return {"tab": {"id": "tab-lp"}, "search_url": "https://www.liepin.com/zhaopin/?key=x"}

    def test_liepin_open_wait_collect_import_and_persist_counts(self):
        collect = mock.Mock(return_value={"id": "pl-1", "records": [{"id": "r1"}, {"id": "r2"}]})
        imported = mock.Mock(return_value={"added": 2, "existed": 1})
        with mock.patch.object(jup.jpl, "open_search", side_effect=self._p_open) as opened, \
             mock.patch.object(jup.jb, "get_session", return_value={"port": 9223}), \
             mock.patch.object(jup, "_wait_platform_tab", return_value={"ready": "complete"}) as wait, \
             mock.patch.object(jup.jpl, "collect_from_tab", collect), \
             mock.patch.object(jup.jpl, "import_selected", imported):
            got = jup.update_site("猎聘")

        self.assertTrue(got["ok"])
        self.assertEqual(got["site"], "liepin")
        self.assertEqual((got["scanned"], got["added"], got["existed"], got["skipped"]), (2, 2, 1, 0))
        self.assertEqual(got["run_id"], "pl-1")
        self.assertIn("猎聘：抓取 2 条 · 新增入库 2 个 · 已有 1 个", got["message"])
        self.assertNotIn("猎聘：猎聘：", got["message"])
        self.assertEqual(opened.call_count, 1)
        wait.assert_called_once_with(9223, "tab-lp", "liepin")
        collect.assert_called_once_with("liepin", tab_id="tab-lp", keyword="抖音千川投手", city="上海",
                                        scrolls=jpl.MAX_SCROLLS, port=9223, data_dir=self.data_dir)
        imported.assert_called_once_with("pl-1", ["r1", "r2"], data_dir=self.data_dir)
        self.assertEqual(self.state()["liepin"]["status"], "ok")
        self.assertEqual(self.state()["liepin"]["added"], 2)
        # 更新只读并采用已保存搜索词，不改写用户搜索条件。
        self.assertEqual(self.prefs["search_queries"], ["抖音千川投手", " 千川投手 "])

    def test_platform_existing_jobs_are_reported_without_claiming_new(self):
        with mock.patch.object(jup.jpl, "open_search", return_value={"tab": {"id": "tab-lp"}}), \
             mock.patch.object(jup.jb, "get_session", return_value={"port": 9223}), \
             mock.patch.object(jup, "_wait_platform_tab", return_value={}), \
             mock.patch.object(jup.jpl, "collect_from_tab", return_value={"id": "pl-2", "records": [{"id": "same"}]}), \
             mock.patch.object(jup.jpl, "import_selected", return_value={"added": 0, "existed": 1}):
            got = jup.update_site("zhaopin")
        self.assertTrue(got["ok"])
        self.assertIn("新增入库 0 个 · 已有 1 个", got["message"])
        self.assertEqual(self.state()["zhaopin"]["existed"], 1)

    def test_empty_platform_result_has_single_site_prefix(self):
        with mock.patch.object(jup.jpl, "open_search", return_value={"tab": {"id": "tab-lp"}}), \
             mock.patch.object(jup.jb, "get_session", return_value={"port": 9223}), \
             mock.patch.object(jup, "_wait_platform_tab", return_value={}), \
             mock.patch.object(jup.jpl, "collect_from_tab", return_value={"id": "pl-empty", "records": []}):
            got = jup.update_site("liepin")
        self.assertEqual(got["message"], "猎聘：没有发现新岗位（已入库岗位会按条件自动跳过）")

    def test_platform_login_or_captcha_error_is_shown_and_recorded(self):
        with mock.patch.object(jup.jpl, "open_search", return_value={"tab": {"id": "tab-lp"}}), \
             mock.patch.object(jup.jb, "get_session", return_value={"port": 9223}), \
             mock.patch.object(jup, "_wait_platform_tab", return_value={}), \
             mock.patch.object(jup.jpl, "collect_from_tab",
                               side_effect=jpl.PlatformError("检测到登录/验证码/安全验证页面：请在受控浏览器里自己登录或完成验证码。")):
            with self.assertRaises(jup.UpdateError) as cm:
                jup.update_site("51job")
        self.assertIn("登录", str(cm.exception))
        rec = self.state()["51job"]
        self.assertFalse(rec["ok"])
        self.assertIn("验证码", rec["error"])

    def test_unknown_site_is_rejected_without_touching_state(self):
        with self.assertRaises(jup.UpdateError) as cm:
            jup.update_site("58同城")
        self.assertIn("未知网站", str(cm.exception))
        self.assertFalse((self.data_dir / "job_updates.json").exists())


class BossUpdateTest(_Isolated):
    def test_boss_opens_search_when_missing_then_imports_non_manual_excluded_items(self):
        search_url = "https://www.zhipin.com/web/geek/job?query=%E5%8D%83%E5%B7%9D"
        tabs = iter([[], [{"id": "boss-tab", "url": search_url}], [{"id": "boss-tab", "url": search_url}]])
        start = mock.Mock(return_value={"id": "srch-1"})
        runs = iter([
            {"id": "srch-1", "status": "running", "fetched": 0},
            {"id": "srch-1", "status": "done", "fetched": 12, "matched": 4,
             "items": [{"id": "a", "manual_excluded": False}, {"id": "b", "manual_excluded": False},
                       {"id": "c", "manual_excluded": True}]},
        ])
        imported = mock.Mock(return_value=(2, 1, {"status": "done", "fetched": 12, "matched": 4,
                                                    "items": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}))
        with mock.patch.object(jup.jb, "get_session", return_value={"port": 9223}), \
             mock.patch.object(jup.jb, "list_tabs", side_effect=lambda port: next(tabs)), \
             mock.patch.object(jup.jb, "new_tab", return_value={"id": "boss-tab"}) as new_tab, \
             mock.patch.object(jup.jsr, "is_boss_search_url", side_effect=lambda u: "web/geek/job" in str(u)), \
             mock.patch.object(jup.jsr, "start", start), \
             mock.patch.object(jup.jsr, "get_run", side_effect=lambda rid: next(runs)), \
             mock.patch.object(jup.jsr, "import_selected", imported), \
             mock.patch.object(jup.time, "sleep", return_value=None):
            got = jup.update_site("boss")

        self.assertTrue(got["ok"])
        self.assertEqual((got["scanned"], got["matched"], got["added"], got["existed"], got["skipped"]),
                         (12, 4, 2, 1, 1))
        self.assertIn("初筛命中 4 条", got["message"])
        self.assertIn("跳过「不合适」1 个", got["message"])
        new_tab.assert_called_once()
        self.assertIn("www.zhipin.com/web/geek/job?query=", new_tab.call_args[0][1])
        start.assert_called_once_with()
        imported.assert_called_once()
        self.assertEqual(imported.call_args[0][0], "srch-1")
        self.assertEqual(imported.call_args[0][1], ["a", "b"])
        self.assertEqual(self.state()["boss"]["status"], "ok")
        self.assertEqual(self.state()["boss"]["skipped"], 1)

    def test_boss_without_controlled_chrome_gives_login_guidance(self):
        with mock.patch.object(jup.jb, "get_session", return_value=None):
            with self.assertRaises(jup.UpdateError) as cm:
                jup.update_site("boss")
        self.assertIn("平台登录", str(cm.exception))
        self.assertIn("受控 Chrome", str(cm.exception))
        self.assertFalse(self.state()["boss"]["ok"])

    def test_boss_background_search_error_is_surfaced(self):
        url = "https://www.zhipin.com/web/geek/job?query=x"
        with mock.patch.object(jup.jb, "get_session", return_value={"port": 9223}), \
             mock.patch.object(jup.jb, "list_tabs", return_value=[{"id": "boss-tab", "url": url}]), \
             mock.patch.object(jup.jsr, "is_boss_search_url", return_value=True), \
             mock.patch.object(jup.jsr, "start", return_value={"id": "srch-bad"}), \
             mock.patch.object(jup.jsr, "get_run", return_value={"id": "srch-bad", "status": "error", "error": "检测到登录页"}), \
             mock.patch.object(jup.time, "sleep", return_value=None):
            with self.assertRaises(jup.UpdateError) as cm:
                jup.update_site("boss")
        self.assertIn("BOSS 更新失败：检测到登录页", str(cm.exception))
        self.assertIn("确认 BOSS 登录态", str(cm.exception))

    def test_lock_prevents_overlapping_updates(self):
        self.assertTrue(jup._UPDATE_LOCK.acquire(False))
        try:
            with self.assertRaises(jup.UpdateError) as cm:
                jup.update_site("boss")
            self.assertIn("已有另一个网站在更新", str(cm.exception))
        finally:
            jup._UPDATE_LOCK.release()


class UpdateUiContractTest(unittest.TestCase):
    ROOT = Path(__file__).resolve().parent.parent

    def test_library_mounts_update_controls_with_css_and_script(self):
        html = (self.ROOT / "ui" / "focus.html").read_text(encoding="utf-8")
        self.assertIn('id="job-update-mount"', html)
        self.assertIn('/static/job-update.css', html)
        self.assertIn('/static/job-update.js', html)
        self.assertLess(html.index('id="job-update-mount"'), html.index('id="fl-body"'))

    def test_update_script_requires_click_and_has_no_auto_post_or_interval(self):
        js = (self.ROOT / "ui" / "job-update.js").read_text(encoding="utf-8")
        self.assertIn("mount.addEventListener('click'", js)
        self.assertNotIn("setInterval", js)
        self.assertIn("不自动登录、不点「立即沟通」、不投递、不发消息", js)
        self.assertIn("/api/jobs/update/", js)
        self.assertIn("aria-busy", js)
        self.assertIn("ju:jobs-updated", js)

    def test_library_listens_for_successful_update_and_route_requires_token(self):
        lib = (self.ROOT / "ui" / "focus-library.js").read_text(encoding="utf-8")
        self.assertIn("document.addEventListener('ju:jobs-updated'", lib)
        py = (self.ROOT / "jobkit.py").read_text(encoding="utf-8")
        self.assertIn('if path == "/api/jobs/update":', py)
        self.assertIn('if path.startswith("/api/jobs/update/"):', py)
        self.assertIn('X-Jobkit-Token', py)


if __name__ == "__main__":
    unittest.main()
