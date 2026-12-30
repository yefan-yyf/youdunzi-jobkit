# -*- coding: utf-8 -*-
"""找岗位「全部抓取」里未通过岗位也可手动勾选入库 / 初筛的回归测试。

只使用临时目录、假线程和假初筛记录创建函数：不联网、不启动 Chrome、不读真实 data。
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import jobkit as jk
import jobkit_ai as ja
import jobkit_screen as jscr
import jobkit_search_run as jsr


class _Isolated(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-search-manual-test-")
        base = Path(self._tmp.name)
        self._patches = []
        for obj, name, value in (
            (jk, "DATA", base / "data"),
            (jk, "JOBS", base / "data" / "jobs"),
            (jk, "REPORTS", base / "data" / "reports"),
            (jk, "RESUMES", base / "data" / "resumes"),
            (jk, "GREETINGS", base / "data" / "greetings"),
            (jk, "INTERVIEW", base / "data" / "interview"),
            (jk, "SEARCH_DIR", base / "data" / "search"),
            (jk, "PROFILE", base / "profile"),
            (jk, "UI", base / "ui"),
            (jscr, "DATA", base / "data"),
            (jscr, "PROFILE", base / "profile"),
            (jscr, "SCREEN_DIR", base / "data" / "screening"),
        ):
            p = mock.patch.object(obj, name, value)
            p.start()
            self._patches.append(p)
        (base / "data").mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def make_run(self, items):
        run = {
            "id": "srch-manual-test",
            "status": "done",
            "created_at": "2026-12-29T23:00:00+08:00",
            "queries": ["抖音运营"],
            "city": "上海",
            "pages_requested": 2,
            "criteria": {"city": "上海"},
            "tab": {"id": "search-tab", "title": "BOSS搜索", "url": "https://www.zhipin.com/web/geek/job"},
            "items": items,
        }
        jsr._recount(run)
        jsr._save(run)
        return run

    @staticmethod
    def item(iid, title, match):
        return {
            "id": iid,
            "match": match,
            "manual_excluded": False,
            "title": title,
            "company": "测试公司",
            "location": "上海",
            "salary": "12-20K",
            "url": "https://www.zhipin.com/job_detail/%s.html" % iid,
            "snippet": "负责抖音运营与千川投放，带团队。",
            "job_id": "",
            "reasons": [] if match else ["月薪上限 12K 低于月薪下限 13K", "福利未全部满足，缺少：双休"],
        }


class ImportManualPickTest(_Isolated):
    def test_rejected_item_can_be_imported_manually_and_keeps_reasons_in_note(self):
        r1 = self.item("r1", "未通过岗位R", False)
        h1 = self.item("h1", "已标不合适H", False)
        h1["manual_excluded"] = True
        run = self.make_run([r1, h1])

        # 已标「不合适」的岗位仍必须先撤销；且不产生部分写入。
        with self.assertRaises(jsr.SearchError) as cm:
            jsr.import_selected(run["id"], ["h1"])
        self.assertIn("不合适", str(cm.exception))
        self.assertEqual(list(jk.JOBS.glob("*.json")), [])

        # 空选中 / 本轮不存在的 id 都不会悄悄改成全量导入。
        with self.assertRaises(jsr.SearchError) as cm:
            jsr.import_selected(run["id"], [])
        self.assertIn("先勾选", str(cm.exception))
        with self.assertRaises(jsr.SearchError) as cm:
            jsr.import_selected(run["id"], ["missing-id"])
        self.assertIn("没有可导入的岗位", str(cm.exception))

        added, existed, after = jsr.import_selected(run["id"], ["r1"])
        self.assertEqual((added, existed), (1, 0))
        saved_item = [it for it in after["items"] if it["id"] == "r1"][0]
        self.assertTrue(saved_item["job_id"])
        job = jk.load_job(saved_item["job_id"])
        self.assertIn("手动选择未通过岗位导入", job["notes"])
        self.assertIn("月薪上限 12K 低于月薪下限 13K", job["notes"])
        self.assertIn("福利未全部满足，缺少：双休", job["notes"])
        self.assertIn("当前只有列表卡片摘要", job["notes"])

        # 自动筛选结果仍是命中 false；导入只是允许手动选择，不改写原判定。
        self.assertFalse(saved_item["match"])
        self.assertEqual(after["counts"]["matched"], 0)
        self.assertEqual(after["counts"]["rejected"], 1)

    def test_hit_item_still_uses_existing_note(self):
        m1 = self.item("m1", "命中岗位M", True)
        run = self.make_run([m1])
        added, existed, after = jsr.import_selected(run["id"], ["m1"])
        self.assertEqual((added, existed), (1, 0))
        saved = after["items"][0]
        job = jk.load_job(saved["job_id"])
        self.assertEqual(
            job["notes"],
            "[找岗位] 从搜索列表导入，当前只有列表卡片摘要，JD 尚未打开详情页采集。")

    def test_old_run_item_matching_global_exclusion_is_still_blocked(self):
        r1 = self.item("r1", "未通过岗位R", False)
        run = self.make_run([r1])
        # 老一轮的条目不回写 manual_excluded；但全局「不合适记录」仍须拦住手动导入。
        jsr._write_exclusion_doc({
            "version": 1,
            "items": [{
                "id": "ex-old", "url": r1["url"], "reason": "不合适测试",
                "created_at": "2026-12-30T00:00:00+08:00",
                "updated_at": "2026-12-30T00:00:00+08:00",
            }],
        })
        with self.assertRaises(jsr.SearchError) as cm:
            jsr.import_selected(run["id"], ["r1"])
        self.assertIn("不合适", str(cm.exception))
        self.assertEqual(list(jk.JOBS.glob("*.json")), [])


class ScreenManualPickTest(_Isolated):
    class _InlineThread:
        def __init__(self, target=None, args=(), daemon=None, name=None):
            self.target = target
            self.args = args

        def start(self):
            if self.target:
                self.target(*self.args)

    def test_screen_allows_rejected_manual_item_but_blocks_excluded_item(self):
        r1 = self.item("r1", "未通过岗位R", False)
        h1 = self.item("h1", "已标不合适H", False)
        h1["manual_excluded"] = True
        run = self.make_run([r1, h1])
        seen = {}

        def fake_create(tab, cards, source=None, note=None):
            seen.update(tab=tab, cards=cards, source=source, note=note)
            return {"id": "scr-manual-test", "items": []}

        def fake_worker(rid):
            seen["worker_id"] = rid

        def run_screen(ids):
            with mock.patch.object(ja, "public_config",
                                   return_value={"configured": True, "model": "fake"}):
                return jsr.screen_selected(run["id"], ids)

        self.addCleanup(lambda: jk._SCREEN_ACTIVE.update({"run_id": ""}))
        with mock.patch.object(jscr, "create_run_from_cards", side_effect=fake_create), \
                mock.patch.object(jsr, "_screen_worker", side_effect=fake_worker), \
                mock.patch.object(jsr.threading, "Thread", self._InlineThread):
            with self.assertRaises(jsr.SearchError) as cm:
                run_screen(["h1"])
            self.assertIn("不合适", str(cm.exception))
            self.assertNotIn("cards", seen)

            with self.assertRaises(jsr.SearchError) as cm:
                run_screen([])
            self.assertIn("先勾选要交给 AI 初筛的岗位", str(cm.exception))

            got = run_screen(["r1"])
        self.assertEqual(got["id"], "scr-manual-test")
        self.assertEqual(seen["worker_id"], "scr-manual-test")
        self.assertEqual(seen["source"], "search")
        self.assertEqual(seen["cards"][0]["title"], "未通过岗位R")
        self.assertIn("来自找岗位 srch-manual-test，共 1 条", seen["note"])
        self.assertIn("含手动选中的未通过 1 条", seen["note"])

    def test_old_run_item_matching_global_exclusion_is_still_blocked(self):
        r1 = self.item("r1", "未通过岗位R", False)
        run = self.make_run([r1])
        jsr._write_exclusion_doc({
            "version": 1,
            "items": [{
                "id": "ex-old", "url": r1["url"], "reason": "不合适测试",
                "created_at": "2026-12-30T00:00:00+08:00",
                "updated_at": "2026-12-30T00:00:00+08:00",
            }],
        })
        self.addCleanup(lambda: jk._SCREEN_ACTIVE.update({"run_id": ""}))
        with mock.patch.object(ja, "public_config",
                               return_value={"configured": True, "model": "fake"}):
            with self.assertRaises(jsr.SearchError) as cm:
                jsr.screen_selected(run["id"], ["r1"])
        self.assertIn("不合适", str(cm.exception))
        self.assertEqual(jk._SCREEN_ACTIVE.get("run_id"), "")


if __name__ == "__main__":
    unittest.main()
