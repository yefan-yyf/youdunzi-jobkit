# -*- coding: utf-8 -*-
"""多平台采集模块的纯函数测试（不联网、不启动 Chrome、不读写真实岗位库）。"""
import json
import sys
import tempfile
import types
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_platforms as jp  # noqa: E402


def _q(url):
    return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}


def _card(**kw):
    base = {
        "url": "https://www.liepin.com/job/1001.shtml",
        "title": "抖音运营主管",
        "company": "某某科技有限公司",
        "location": "上海·浦东新区",
        "salary": "15-25K",
        "experience": "3-5年",
        "degree": "本科",
        "tags": ["抖音", "直播"],
        "raw_text": "抖音运营主管\n15-25K\n3-5年\n本科\n上海·浦东新区\n某某科技有限公司\n负责抖音账号和直播运营",
        "summary": "负责抖音账号和直播运营",
    }
    base.update(kw)
    return base


class PlatformConfigTests(unittest.TestCase):
    def test_required_platforms_are_present(self):
        keys = {p["key"] for p in jp.platform_list()}
        self.assertTrue({"liepin", "zhaopin", "51job"}.issubset(keys))
        names = {p["key"]: p["name"] for p in jp.platform_list()}
        self.assertEqual(names["liepin"], "猎聘")
        self.assertEqual(names["zhaopin"], "智联招聘")
        self.assertEqual(names["51job"], "前程无忧")
        self.assertEqual(jp.get_platform("猎聘")["key"], "liepin")

    def test_unknown_platform_is_rejected(self):
        with self.assertRaises(jp.PlatformError):
            jp.build_search_url("boss", "抖音运营", "上海")
        with self.assertRaises(jp.PlatformError):
            jp.get_platform("")

    def test_liepin_url_uses_city_code(self):
        u = jp.build_search_url("liepin", "抖音运营", "上海市")
        self.assertTrue(u.startswith("https://www.liepin.com/zhaopin/?"))
        q = _q(u)
        self.assertEqual(q["key"], "抖音运营")
        self.assertEqual(q["dqs"], "020")
        self.assertNotIn("市", q["key"])

    def test_zhaopin_url_uses_city_code(self):
        u = jp.build_search_url("zhaopin", "抖音运营", "上海")
        self.assertTrue(u.startswith("https://sou.zhaopin.com/?"))
        q = _q(u)
        self.assertEqual(q["kw"], "抖音运营")
        self.assertEqual(q["jl"], "538")

    def test_51job_url_uses_city_code(self):
        u = jp.build_search_url("51job", "抖音运营", "上海")
        self.assertTrue(u.startswith("https://we.51job.com/pc/search?"))
        q = _q(u)
        self.assertEqual(q["keyword"], "抖音运营")
        self.assertEqual(q["jobArea"], "020000")

    def test_unknown_city_is_appended_to_keyword_not_guessed(self):
        u = jp.build_search_url("liepin", "抖音运营", "嘉峪关")
        q = _q(u)
        self.assertEqual(q["key"], "抖音运营 嘉峪关")
        self.assertNotIn("dqs", q)
        u2 = jp.build_search_url("zhaopin", "抖音运营", "嘉峪关")
        q2 = _q(u2)
        self.assertEqual(q2["kw"], "抖音运营 嘉峪关")
        self.assertEqual(q2["jl"], jp.get_platform("zhaopin")["all_city_code"])

    def test_nationwide_city_uses_all_city_code(self):
        q = _q(jp.build_search_url("zhaopin", "抖音运营", "全国"))
        self.assertEqual(q["kw"], "抖音运营")
        self.assertEqual(q["jl"], "489")
        q2 = _q(jp.build_search_url("51job", "抖音运营", "不限"))
        self.assertEqual(q2["jobArea"], "000000")
        self.assertNotIn("jobArea", _q(jp.build_search_url("liepin", "抖音运营", "全国")))

    def test_empty_keyword_rejected(self):
        with self.assertRaises(jp.PlatformError):
            jp.build_search_url("liepin", "  ", "上海")

    def test_platform_url_host_check_is_not_suffix_confusion(self):
        self.assertTrue(jp.is_platform_url("https://www.liepin.com/job/1001.shtml", "liepin"))
        self.assertTrue(jp.is_platform_url("https://m.zhaopin.com/jobdetail/abc", "zhaopin"))
        self.assertFalse(jp.is_platform_url("https://liepin.com.evil.example/job/1001.shtml", "liepin"))
        self.assertFalse(jp.is_platform_url("https://www.51job.com.evil.example/x", "51job"))

    def test_collect_script_is_generated_for_each_platform(self):
        for p in jp.PLATFORMS:
            script = jp.collect_script(p["key"])
            self.assertIn(p["name"], script)
            self.assertIn("document.querySelectorAll", script)

    def test_collect_script_is_read_only_and_keeps_review_excerpt(self):
        for p in jp.PLATFORMS:
            script = jp.collect_script(p["key"])
            for unsafe in ("document.cookie", "fetch(", "XMLHttpRequest", ".click("):
                self.assertNotIn(unsafe, script)
            self.assertIn("PAGE.text = bodyText.slice(0, 1600)", script)
        self.assertIn(jp.NO_CARDS_MESSAGE, jp.CHALLENGE_MESSAGE)


class UrlNormalizeTests(unittest.TestCase):
    def test_tracking_is_removed_and_http_upgraded(self):
        raw = "http://www.liepin.com/job/123.shtml/?utm_source=foo&f_id=abc&foo=1#frag"
        self.assertEqual(jp.normalize_url(raw, "liepin"), "https://www.liepin.com/job/123.shtml?foo=1")

    def test_51job_detail_keeps_only_job_id(self):
        raw = ("https://we.51job.com/pc/job-detail?jobId=abc123&jobArea=020000"
               "&source=search&random=42")
        self.assertEqual(jp.normalize_url(raw, "51job"),
                         "https://we.51job.com/pc/job-detail?jobId=abc123")

    def test_other_host_and_non_http_scheme_rejected(self):
        self.assertEqual(jp.normalize_url("https://evil.example/job/1", "liepin"), "")
        self.assertEqual(jp.normalize_url("javascript:alert(1)", "liepin"), "")
        self.assertEqual(jp.normalize_url("", "liepin"), "")

    def test_canonical_key_ignores_www_and_tracking(self):
        a = jp.canonical_url_key("https://www.liepin.com/job/123.shtml?utm_source=x&f_id=y", "liepin")
        b = jp.canonical_url_key("https://liepin.com/job/123.shtml", "liepin")
        self.assertEqual(a, "liepin.com/job/123.shtml")
        self.assertEqual(a, b)

    def test_query_order_is_stable(self):
        a = jp.normalize_url("https://www.liepin.com/job/123.shtml?b=2&a=1", "liepin")
        b = jp.normalize_url("https://www.liepin.com/job/123.shtml?a=1&b=2", "liepin")
        self.assertEqual(a, b)
        self.assertEqual(a, "https://www.liepin.com/job/123.shtml?a=1&b=2")


class NormalizeCardTests(unittest.TestCase):
    def test_normal_card_fields(self):
        rec = jp.normalize_card(_card(
            url="https://www.liepin.com/job/1001.shtml?utm_source=search&f_id=abc",
            tags=["抖音", "直播", "抖音", "立即沟通"],
        ), "liepin")
        self.assertIsNotNone(rec)
        self.assertEqual(rec["title"], "抖音运营主管")
        self.assertEqual(rec["company"], "某某科技有限公司")
        self.assertEqual(rec["location"], "上海·浦东新区")
        self.assertEqual(rec["salary"], "15-25K")
        self.assertEqual(rec["experience"], "3-5年")
        self.assertEqual(rec["degree"], "本科")
        self.assertEqual(rec["tags"], ["抖音", "直播"])
        self.assertEqual(rec["source"], "猎聘")
        self.assertEqual(rec["platform"], "liepin")
        self.assertEqual(rec["url"], "https://www.liepin.com/job/1001.shtml")
        self.assertEqual(rec["summary"], "负责抖音账号和直播运营")
        self.assertIn("负责抖音账号", rec["raw_text"])
        self.assertRegex(rec["id"], r"^p-[0-9a-f]{12}$")

    def test_missing_fields_fall_back_to_raw_text(self):
        rec = jp.normalize_card({
            "url": "https://www.liepin.com/job/9001.shtml",
            "raw_text": "抖音运营主管\n15-20K\n3-5年\n本科\n上海·浦东新区\n上海某某科技有限公司\n负责抖音账号和直播运营",
        }, "liepin")
        self.assertEqual(rec["title"], "抖音运营主管")
        self.assertEqual(rec["salary"], "15-20K")
        self.assertEqual(rec["experience"], "3-5年")
        self.assertEqual(rec["degree"], "本科")
        self.assertEqual(rec["location"], "上海·浦东新区")
        self.assertEqual(rec["company"], "上海某某科技有限公司")
        self.assertTrue(rec["summary"])

    def test_tags_accept_string_and_dedupe(self):
        rec = jp.normalize_card(_card(tags="抖音、直播，短视频|抖音;立即沟通"), "liepin")
        self.assertEqual(rec["tags"], ["抖音", "直播", "短视频"])

    def test_empty_raw_record_returns_none(self):
        self.assertIsNone(jp.normalize_card({}, "liepin"))
        self.assertIsNone(jp.normalize_card("not a dict", "liepin"))

    def test_id_is_stable_and_url_sensitive(self):
        a = jp.normalize_card(_card(), "liepin")
        b = jp.normalize_card(_card(url="https://www.liepin.com/job/1001.shtml?utm_medium=x"), "liepin")
        c = jp.normalize_card(_card(url="https://www.liepin.com/job/1002.shtml"), "liepin")
        self.assertEqual(a["id"], b["id"])
        self.assertNotEqual(a["id"], c["id"])

    def test_off_platform_url_is_cleared_but_raw_url_saved(self):
        rec = jp.normalize_card(_card(url="https://evil.example/job/1001.shtml"), "liepin")
        self.assertEqual(rec["url"], "")
        self.assertEqual(rec["raw_url"], "https://evil.example/job/1001.shtml")

    def test_platform_source_is_authoritative(self):
        rec = jp.normalize_card(_card(source="伪造来源"), "51job")
        self.assertEqual(rec["source"], "前程无忧")

    def test_normalizing_again_is_idempotent_for_core_fields(self):
        a = jp.normalize_card(_card(), "zhaopin")
        b = jp.normalize_card(a, "zhaopin")
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(a["title"], b["title"])
        self.assertEqual(a["tags"], b["tags"])
        self.assertEqual(a["url"], b["url"])


class DedupeTests(unittest.TestCase):
    def test_same_url_with_www_and_tracking_merges_and_keeps_richest(self):
        a = jp.normalize_card(_card(
            url="https://www.liepin.com/job/500.shtml?utm_source=a",
            salary="12-18K", tags=["直播"], raw_text="短原文",
        ), "liepin")
        b = jp.normalize_card(_card(
            url="https://liepin.com/job/500.shtml",
            salary="", tags=["抖音", "直播"], raw_text="更长的原文" * 100,
        ), "liepin")
        out = jp.dedupe_records([a, b])
        self.assertEqual(len(out), 1)
        rec = out[0]
        self.assertEqual(rec["salary"], "12-18K")
        self.assertEqual(set(rec["tags"]), {"抖音", "直播"})
        self.assertIn("更长的原文", rec["raw_text"])
        self.assertEqual(rec["url"], "https://liepin.com/job/500.shtml")
        self.assertIn("https://www.liepin.com/job/500.shtml", rec.get("also_urls", []))

    def test_same_title_company_location_merges_different_urls(self):
        a = jp.normalize_card(_card(url="https://www.liepin.com/job/501.shtml"), "liepin")
        b = jp.normalize_card(_card(url="https://www.liepin.com/job/502.shtml"), "liepin")
        out = jp.dedupe_records([a, b])
        self.assertEqual(len(out), 1)
        self.assertEqual(len(out[0].get("also_urls", [])), 1)

    def test_different_location_is_not_merged(self):
        a = jp.normalize_card(_card(url="https://www.liepin.com/job/503.shtml", location="上海"), "liepin")
        b = jp.normalize_card(_card(url="https://www.liepin.com/job/504.shtml", location="北京"), "liepin")
        self.assertEqual(len(jp.dedupe_records([a, b])), 2)

    def test_duplicate_ids_are_made_unique(self):
        # 没 URL、没公司、没地点时两次同标题的记录无法按 URL / 同公司岗位去重，
        # 但返回的 id 仍然必须唯一，避免 UI 勾选时串行。
        a = jp.normalize_card({"title": "A", "raw_text": "A"}, "liepin")
        b = jp.normalize_card({"title": "A", "raw_text": "B"}, "liepin")
        out = jp.dedupe_records([a, b])
        self.assertEqual(len(out), 2)
        self.assertNotEqual(out[0]["id"], out[1]["id"])


class StorageTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / "data"

    def tearDown(self):
        self._tmp.cleanup()

    def _save(self, **kw):
        records = kw.pop("records", None) or [
            _card(),
            _card(url="https://www.liepin.com/job/1002.shtml", title="直播运营", company="另一家公司"),
        ]
        return jp.save_run(records, kw.pop("platform", "liepin"), data_dir=self.data_dir, **kw)

    def test_save_get_list_delete_roundtrip(self):
        run = self._save(keyword="抖音运营", city="上海市",
                         page_url="https://www.liepin.com/zhaopin/?key=test", page_title="搜索")
        self.assertTrue(run["id"].startswith("pl-"))
        self.assertEqual(run["count"], 2)
        self.assertEqual(run["platform_name"], "猎聘")
        self.assertEqual(run["source"], "猎聘")
        self.assertEqual(run["city"], "上海")
        self.assertEqual(run["keyword"], "抖音运营")
        path = self.data_dir / "platform_runs" / (run["id"] + ".json")
        self.assertTrue(path.exists())
        on_disk = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(on_disk["records"]), 2)
        self.assertIn("raw_text", on_disk["records"][0])

        got = jp.get_run(run["id"], data_dir=self.data_dir)
        self.assertEqual(got["id"], run["id"])
        runs = jp.list_runs(data_dir=self.data_dir)
        self.assertEqual(runs[0]["id"], run["id"])
        self.assertEqual(runs[0]["count"], 2)
        self.assertEqual(jp.api_payload(data_dir=self.data_dir)["runs"][0]["id"], run["id"])

        self.assertTrue(jp.delete_run(run["id"], data_dir=self.data_dir))
        self.assertFalse(jp.delete_run(run["id"], data_dir=self.data_dir))
        with self.assertRaises(jp.PlatformError) as ctx:
            jp.get_run(run["id"], data_dir=self.data_dir)
        self.assertEqual(ctx.exception.status, 404)

    def test_save_dedupes_and_caps_at_80(self):
        records = [_card(url="https://www.liepin.com/job/%d.shtml" % i, title="岗位%d" % i)
                   for i in range(85)]
        records.append(_card(url="https://www.liepin.com/job/0.shtml?utm_source=x"))
        run = self._save(records=records)
        self.assertEqual(run["count"], jp.MAX_RECORDS)
        self.assertEqual(len(run["records"]), jp.MAX_RECORDS)

    def test_bad_run_id_never_touches_files(self):
        with self.assertRaises(jp.PlatformError):
            jp.get_run("../data/jobs/x", data_dir=self.data_dir)
        with self.assertRaises(jp.PlatformError):
            jp.delete_run("pl-261224-000000-zzzz", data_dir=self.data_dir)
        self.assertFalse((self.data_dir / "platform_runs").exists())

    def test_save_empty_records_rejected(self):
        with self.assertRaises(jp.PlatformError):
            jp.save_run([], "liepin", data_dir=self.data_dir)

    def test_second_run_listed_first_or_cleanly(self):
        first = self._save(records=[_card()], run_id="pl-261224-030000-aaaa")
        second = self._save(records=[_card(url="https://www.liepin.com/job/1003.shtml")],
                            run_id="pl-261224-030001-bbbb")
        runs = jp.list_runs(data_dir=self.data_dir)
        self.assertEqual([r["id"] for r in runs][:2], [second["id"], first["id"]])
        self.assertTrue(jp.delete_run(first["id"], data_dir=self.data_dir))
        self.assertEqual([r["id"] for r in jp.list_runs(data_dir=self.data_dir)], [second["id"]])


class ImportTests(unittest.TestCase):
    def test_to_job_payload_has_capture_fields(self):
        rec = jp.normalize_card(_card(), "liepin")
        payload = jp.to_job_payload(rec)
        self.assertEqual(payload["url"], rec["url"])
        self.assertEqual(payload["title"], rec["title"])
        self.assertEqual(payload["source"], "猎聘")
        self.assertIn("raw_text", rec)
        self.assertTrue(payload["text"])
        self.assertIn("负责抖音账号", payload["text"])

    def test_import_selected_only_selected_ids_and_is_idempotent(self):
        fake = types.ModuleType("jobkit")
        jobs = {}

        def load_job(jid):
            if jid not in jobs:
                raise KeyError(jid)
            return jobs[jid]

        def save_job(job):
            jobs[job["id"]] = job

        def add_event(job, text):
            job.setdefault("events", []).append({"at": "now", "text": text})

        def capture(payload):
            for job in jobs.values():
                if job.get("url") == payload.get("url"):
                    return job, True
            jid = "job-%d" % (len(jobs) + 1)
            job = {"id": jid, "title": payload["title"], "url": payload["url"],
                   "notes": "", "jd": payload["text"], "events": []}
            jobs[jid] = job
            return job, False

        fake.load_job, fake.save_job, fake.add_event, fake.capture = load_job, save_job, add_event, capture
        old = sys.modules.get("jobkit")
        sys.modules["jobkit"] = fake
        try:
            with tempfile.TemporaryDirectory() as td:
                data_dir = Path(td) / "data"
                run = jp.save_run([_card(), _card(url="https://www.liepin.com/job/2002.shtml",
                                                  title="直播运营")],
                                  "liepin", keyword="抖音运营", data_dir=data_dir)
                ids = [r["id"] for r in run["records"]]
                self.assertEqual(len(ids), 2)

                res = jp.import_selected(run["id"], [ids[0]], data_dir=data_dir)
                self.assertEqual(res["added"], 1)
                self.assertEqual(res["existed"], 0)
                self.assertEqual(len(jobs), 1)
                got = jp.get_run(run["id"], data_dir=data_dir)
                self.assertEqual(got["records"][0]["job_id"], "job-1")
                self.assertEqual(got["records"][1].get("job_id", ""), "")
                self.assertEqual(got["imported_count"], 1)

                res2 = jp.import_selected(run["id"], [ids[0]], data_dir=data_dir)
                self.assertEqual(res2["added"], 0)
                self.assertEqual(res2["existed"], 1)
                self.assertEqual(len(jobs), 1)

                with self.assertRaises(jp.PlatformError):
                    jp.import_selected(run["id"], [], data_dir=data_dir)
        finally:
            if old is None:
                sys.modules.pop("jobkit", None)
            else:
                sys.modules["jobkit"] = old


if __name__ == "__main__":
    unittest.main()
