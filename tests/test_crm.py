#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""jobkit_crm 的单元测试：全部在临时目录里跑，绝不碰真实 data/。

运行（在 求职工作台/ 目录）：
    python3 -m unittest tests.test_crm -v
"""
import base64
import datetime as dt
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_crm as crm  # noqa: E402


def _fmt(value):
    if isinstance(value, dt.datetime):
        if value.tzinfo is not None:
            value = value.astimezone()
        return value.strftime("%Y-%m-%dT%H:%M")
    return str(value)


def _b64(data):
    return base64.b64encode(data).decode("ascii")


class CrmTestBase(unittest.TestCase):
    def setUp(self):
        self._original = (crm.DATA_DIR, crm.JOBS_DIR, crm.ARTIFACT_DIRS, crm.TRASH_DIR)
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-crm-test-")
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data" / "crm"
        self.jobs_dir = self.root / "data" / "jobs"
        self.jobs_dir.mkdir(parents=True)
        self.artifact_dirs = {
            "report": self.root / "data" / "reports",
            "resume": self.root / "data" / "resumes",
            "greeting": self.root / "data" / "greetings",
            "interview": self.root / "data" / "interview",
        }
        for directory in self.artifact_dirs.values():
            directory.mkdir(parents=True)
        crm.configure(data_dir=self.data_dir, jobs_dir=self.jobs_dir,
                      artifact_dirs=self.artifact_dirs,
                      trash_dir=self.root / "data" / "trash")
        self.now = dt.datetime.now().astimezone().replace(hour=10, minute=0, second=0, microsecond=0)

    def tearDown(self):
        crm.configure(data_dir=self._original[0], jobs_dir=self._original[1],
                      artifact_dirs=self._original[2], trash_dir=self._original[3])
        # 无论子类怎么改临时路径，tearDown 后 TRASH_DIR 都必须回到注入前的值，
        # 否则后续测试（或真实运行）会误读上一个用例已删除的临时回收站。
        self.assertEqual(crm.TRASH_DIR, self._original[3])
        self.assertEqual(crm.DATA_DIR, self._original[0])
        self.assertEqual(crm.JOBS_DIR, self._original[1])
        self._tmp.cleanup()

    # -- 工具 -------------------------------------------------------------
    def write_job(self, jid="job-aaaaaa", **overrides):
        job = {
            "id": jid,
            "title": "抖音运营主管",
            "company": "示例公司",
            "status": "已评估",
            "score": 82,
            "verdict": "推荐",
            "location": "上海",
            "salary": "20-30K",
            "source": "BOSS",
            "url": "https://example.com/job/" + jid,
            "tags": ["抖音", "运营"],
            "notes": "仅用于测试的 fixture",
            "created_at": "2026-12-20T10:00:00+08:00",
            "updated_at": "2026-12-22T10:00:00+08:00",
            "events": [
                {"at": "2026-12-20T10:00:00+08:00", "text": "入库"},
                {"at": "2026-12-22T10:00:00+08:00", "text": "评估完成"},
            ],
        }
        job.update(overrides)
        path = self.jobs_dir / (jid + ".json")
        path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        return job

    def add_task(self, title="给王经理回消息", **fields):
        payload = {"title": title, "priority": "中", "done": False}
        payload.update(fields)
        return crm.add_item("tasks", payload)


class EmptyStateTests(CrmTestBase):
    def test_empty_state_without_store(self):
        self.assertFalse((self.data_dir / "store.json").exists())
        state = crm.crm_state(now=self.now)
        self.assertTrue(state["ok"])
        for key in ("jobs", "contacts", "interviews", "tasks", "companies",
                    "documents", "artifacts", "activities", "timeline"):
            self.assertEqual(state[key], [], key)
        self.assertEqual(state["today"]["total"], 0)
        self.assertEqual(state["stats"]["total_jobs"], 0)
        self.assertEqual(state["statuses"], ["待评估", "已评估", "已投递", "已回复",
                                             "面试中", "已拒", "Offer", "不投"])
        self.assertEqual(state["stats"]["by_status"]["已评估"], 0)
        # 只读 GET 不应该偷偷创建文件
        self.assertFalse((self.data_dir / "store.json").exists())

    def test_paths_are_isolated_in_temp_dir(self):
        self.add_task("隔离测试任务")
        self.assertTrue(str(crm.DATA_DIR).startswith(str(self.root)))
        self.assertEqual(Path(crm.TRASH_DIR).resolve(), (self.root / "data" / "trash").resolve())
        self.assertTrue((self.data_dir / "store.json").is_file())
        self.assertFalse((ROOT / "data" / "crm" / "files").exists()
                         and (ROOT / "data" / "crm" / "files" / "probe").exists())
        state = crm.crm_state(now=self.now)
        self.assertEqual([t["title"] for t in state["tasks"]], ["隔离测试任务"])

    def test_corrupt_store_is_not_overwritten(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self.data_dir / "store.json"
        path.write_text("{not valid json", encoding="utf-8")
        with self.assertRaises(crm.CrmStoreError):
            crm.crm_state()
        with self.assertRaises(crm.CrmStoreError):
            self.add_task("不应写入")
        self.assertEqual(path.read_text(encoding="utf-8"), "{not valid json")

        path.write_text(json.dumps({"version": 1, "tasks": "oops"}), encoding="utf-8")
        with self.assertRaises(crm.CrmStoreError):
            crm.load_store()
        path.write_text(json.dumps({"tasks": [{"title": "缺 id"}]}), encoding="utf-8")
        with self.assertRaises(crm.CrmStoreError):
            crm.load_store()
        path.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
        with self.assertRaises(crm.CrmStoreError):
            crm.load_store()


class ContactTests(CrmTestBase):
    def test_contact_crud_aliases_and_jobs(self):
        self.write_job()
        contact = crm.add_item("contacts", {
            "name": " 王经理 ",
            "role": "招聘负责人",
            "company": "示例公司",
            "channel": "BOSS",
            "contact": "13800000000",
            "job_ids": ["job-aaaaaa"],
            "notes": "约了周四沟通",
        })
        self.assertTrue(contact["id"].startswith("ct-"))
        self.assertEqual(contact["name"], "王经理")
        self.assertEqual(contact["title"], "招聘负责人")
        self.assertEqual(contact["handle"], "13800000000")
        self.assertEqual(contact["linked_job_ids"], ["job-aaaaaa"])
        self.assertEqual(contact["last_contact_at"], "")

        state = crm.crm_state(now=self.now)
        self.assertEqual(len(state["contacts"]), 1)
        self.assertEqual(state["stats"]["contacts"], 1)
        self.assertEqual(state["contacts"][0]["handle"], "13800000000")

        touched = crm.touch_contact(contact["id"], "2026-12-23T09:30")
        self.assertEqual(touched["last_contact_at"], "2026-12-23T09:30")
        texts = [a["text"] for a in crm.crm_state(now=self.now)["activities"]]
        self.assertIn("记录已联系：王经理", texts)
        # 敏感字段不进活动/时间线
        self.assertNotIn("13800000000", json.dumps(crm.load_store()["activities"], ensure_ascii=False))
        self.assertNotIn("13800000000", json.dumps(crm.crm_state(now=self.now)["timeline"],
                                                  ensure_ascii=False))

        updated = crm.update_item("contacts", contact["id"], {"title": "HRBP", "linked_job_ids": []})
        self.assertEqual(updated["title"], "HRBP")
        self.assertEqual(updated["linked_job_ids"], [])
        self.assertEqual(updated["last_contact_at"], "2026-12-23T09:30")

        with self.assertRaises(crm.CrmValidationError):
            crm.update_item("contacts", contact["id"], {"name": "   "})
        with self.assertRaises(crm.CrmValidationError):
            crm.update_item("contacts", contact["id"], {"linked_job_ids": ["job-not-exist"]})
        with self.assertRaises(crm.CrmNotFound):
            crm.update_item("contacts", "ct-missing", {"name": "x"})

        crm.delete_item("contacts", contact["id"])
        self.assertEqual(crm.crm_state(now=self.now)["contacts"], [])
        with self.assertRaises(crm.CrmNotFound):
            crm.delete_item("contacts", contact["id"])

    def test_contact_validation(self):
        with self.assertRaises(crm.CrmValidationError):
            crm.add_item("contacts", {"name": ""})
        with self.assertRaises(crm.CrmValidationError):
            crm.add_item("contacts", {"name": "李四", "last_contact_at": "不是时间"})
        with self.assertRaises(crm.CrmValidationError):
            crm.add_item("contacts", {"name": "李四", "notes": ["列表不行"]})
        with self.assertRaises(crm.CrmValidationError):
            crm.add_item("nonsense", {})


class TaskTests(CrmTestBase):
    def test_task_buckets_sorting_and_toggle(self):
        self.write_job()
        yesterday = self.now.date() - dt.timedelta(days=1)
        tomorrow = self.now.date() + dt.timedelta(days=1)
        five_days = self.now.date() + dt.timedelta(days=5)
        ten_days = self.now.date() + dt.timedelta(days=10)

        overdue = self.add_task("逾期任务", due_at=yesterday.isoformat(), priority="高")
        early = self.add_task("今天上午", due_at=_fmt(self.now - dt.timedelta(hours=2)))
        later_today = self.add_task("今天傍晚", due_at=_fmt(self.now.replace(hour=18)))
        tomorrow_task = self.add_task("明天的事", due_at=tomorrow.isoformat(), priority="低")
        week = self.add_task("五天后", due_at=five_days.isoformat())
        far = self.add_task("十天后", due_at=ten_days.isoformat())
        undated = self.add_task("无日期任务")
        done = self.add_task("已完成的任务", due_at=yesterday.isoformat(), done=True)
        bound = self.add_task("正好第 7 天", due_at=(self.now.date() + dt.timedelta(days=7)).isoformat())

        self.assertTrue(done["done"])
        self.assertTrue(done["done_at"])
        state = crm.crm_state(now=self.now)
        groups = state["today"]["groups"]
        self.assertEqual([x["id"] for x in groups["overdue"]], [overdue["id"], early["id"]])
        self.assertEqual([x["id"] for x in groups["today"]], [later_today["id"]])
        self.assertEqual([x["id"] for x in groups["next7"]],
                         [tomorrow_task["id"], week["id"], bound["id"]])
        self.assertEqual([x["id"] for x in groups["later"]], [far["id"]])
        self.assertEqual([x["id"] for x in groups["undated"]], [undated["id"]])
        self.assertEqual(state["today"]["total"], 8)
        self.assertEqual(state["stats"]["open_tasks"], 8)
        self.assertEqual(state["stats"]["overdue_tasks"], 2)
        self.assertEqual(state["stats"]["completed_tasks"], 1)
        self.assertEqual(state["today"]["group_order"],
                         ["overdue", "today", "next7", "later", "undated"])
        # tasks 列表：未完成在前，完成的排最后
        self.assertEqual(state["tasks"][-1]["id"], done["id"])
        # 待办里的任务 items 带岗位标题占位与优先级
        self.assertEqual(groups["overdue"][0]["kind"], "task")
        self.assertEqual(groups["overdue"][0]["priority"], "高")

        toggled = crm.toggle_task(overdue["id"])
        self.assertTrue(toggled["done"])
        self.assertTrue(toggled["done_at"])
        after = crm.crm_state(now=self.now)
        self.assertNotIn(overdue["id"], [x["id"] for x in after["today"]["groups"]["overdue"]])
        self.assertEqual(after["stats"]["overdue_tasks"], 1)
        self.assertIn("完成任务：逾期任务", [a["text"] for a in after["activities"]])

        reopened = crm.toggle_task(overdue["id"], False)
        self.assertFalse(reopened["done"])
        self.assertEqual(reopened["done_at"], "")
        self.assertIn("重开任务：逾期任务", [a["text"] for a in crm.crm_state(now=self.now)["activities"]])

        # 修改 due 后迁移到「今天」；只改标题不该动 done
        moved = crm.update_item("tasks", undated["id"], {"due_at": _fmt(self.now.replace(hour=20))})
        self.assertEqual(moved["bucket"] if "bucket" in moved else "today", "today")
        bucket = {t["id"]: t["bucket"] for t in crm.crm_state(now=self.now)["tasks"]}
        self.assertEqual(bucket[undated["id"]], "today")

        crm.delete_item("tasks", far["id"])
        self.assertNotIn(far["id"], [t["id"] for t in crm.crm_state(now=self.now)["tasks"]])

    def test_task_validation(self):
        self.write_job()
        with self.assertRaises(crm.CrmValidationError):
            self.add_task("")
        with self.assertRaises(crm.CrmValidationError):
            self.add_task("bad priority", priority="超高")
        with self.assertRaises(crm.CrmValidationError):
            self.add_task("bad job", job_id="job-unknown")
        with self.assertRaises(crm.CrmValidationError):
            self.add_task("bad due", due_at="明天上午")
        with self.assertRaises(crm.CrmValidationError):
            self.add_task("bad done", done="yes")
        with self.assertRaises(crm.CrmValidationError):
            crm.add_item("tasks", {"title": "x" * 201})

    def test_today_board_convenience(self):
        self.write_job()
        self.add_task("今天的任务", due_at=self.now.date().isoformat())
        board = crm.today_board(now=self.now)
        self.assertEqual(board["total"], 1)
        self.assertEqual(board["counts"]["today"], 1)
        self.assertEqual(board["groups"]["today"][0]["job_id"], "")


class CompanyTests(CrmTestBase):
    def test_company_crud_conflicts_and_upsert(self):
        self.write_job(jid="job-aaaaaa", company="甲公司")
        self.write_job(jid="job-bbbbbb", company="乙公司", updated_at="2026-12-21T10:00:00+08:00")
        state = crm.crm_state(now=self.now)
        self.assertEqual({x["name"] for x in state["suggested_companies"]}, {"甲公司", "乙公司"})

        company = crm.add_item("companies", {
            "name": "甲公司", "website": "https://jia.example.com", "industry": "MCN",
            "size": "100-499 人", "notes": "重点看", "watch": True, "blacklist": False,
        })
        self.assertTrue(company["id"].startswith("co-"))
        self.assertTrue(company["watch"])
        self.assertEqual([x["name"] for x in crm.crm_state(now=self.now)["suggested_companies"]],
                         ["乙公司"])
        with self.assertRaises(crm.CrmConflict):
            crm.add_item("companies", {"name": " 甲公司 "})
        with self.assertRaises(crm.CrmValidationError):
            crm.add_item("companies", {"name": "丙公司", "watch": True, "blacklist": True})
        with self.assertRaises(crm.CrmValidationError):
            crm.add_item("companies", {"name": "丙公司", "website": "javascript:alert(1)"})
        with self.assertRaises(crm.CrmValidationError):
            crm.add_item("companies", {"name": "丙公司", "watch": "yes"})

        updated = crm.save_company({"name": "甲公司", "industry": "直播电商", "watch": False,
                                    "blacklist": True})
        self.assertEqual(updated["id"], company["id"])
        self.assertEqual(updated["industry"], "直播电商")
        self.assertTrue(updated["blacklist"])
        self.assertFalse(updated["watch"])
        # 黑名单只做记录，不是改岗位
        job = json.loads((self.jobs_dir / "job-aaaaaa.json").read_text(encoding="utf-8"))
        self.assertEqual(job["status"], "已评估")
        self.assertEqual(job["company"], "甲公司")

        created = crm.save_company({"name": "丙公司", "website": "http://bing.example.com"})
        self.assertTrue(created["id"].startswith("co-"))
        updated_by_id = crm.save_company({"id": created["id"], "notes": "新备注"})
        self.assertEqual(updated_by_id["notes"], "新备注")
        self.assertEqual(len(crm.crm_state(now=self.now)["companies"]), 2)
        self.assertEqual(crm.crm_state(now=self.now)["stats"]["blacklist_companies"], 1)

        crm.delete_item("companies", company["id"])
        self.assertNotIn(company["id"], [c["id"] for c in crm.crm_state(now=self.now)["companies"]])


class InterviewTests(CrmTestBase):
    def test_interview_lifecycle_sections_and_stats(self):
        self.write_job()
        # 没有时间可以，状态默认待面，进入 unscheduled
        unscheduled = crm.add_item("interviews", {"job_id": "job-aaaaaa", "round": "一面"})
        state = crm.crm_state(now=self.now)
        unscheduled = state["interviews"][0]
        self.assertEqual(unscheduled["status"], "待面")

        upcoming = crm.add_item("interviews", {
            "job_id": "job-aaaaaa", "round": "一面", "scheduled_at": _fmt(self.now + dt.timedelta(days=2)),
            "mode": "视频", "interviewer": "李总监", "notes": "准备案例", "status": "待面",
        })
        soon = crm.add_item("interviews", {
            "job_id": "job-aaaaaa", "round": "HR 面", "scheduled_at": _fmt(self.now + dt.timedelta(hours=3)),
            "mode": "电话", "status": "待面",
        })
        past = crm.add_item("interviews", {
            "job_id": "job-aaaaaa", "round": "二面", "scheduled_at": _fmt(self.now - dt.timedelta(days=3)),
            "mode": "现场", "status": "待面",
        })
        done = crm.add_item("interviews", {
            "job_id": "job-aaaaaa", "round": "终面", "scheduled_at": _fmt(self.now - dt.timedelta(days=1)),
            "status": "已面",
        })

        state = crm.crm_state(now=self.now)
        sections = state["interview_sections"]
        self.assertEqual([x["id"] for x in sections["upcoming"]], [soon["id"], upcoming["id"]])
        self.assertEqual([x["id"] for x in sections["unscheduled"]], [unscheduled["id"]])
        self.assertEqual({x["id"] for x in sections["recent"]}, {past["id"], done["id"]})
        board = state["today"]["groups"]
        # 已过期的「待面」进逾期；今天晚些时候的进今天；两天后进 next7；无时间进待定
        self.assertIn(past["id"], [x["id"] for x in board["overdue"] if x["kind"] == "interview"])
        self.assertIn(soon["id"], [x["id"] for x in board["today"] if x["kind"] == "interview"])
        self.assertIn(upcoming["id"], [x["id"] for x in board["next7"] if x["kind"] == "interview"])
        self.assertIn(unscheduled["id"], [x["id"] for x in board["undated"] if x["kind"] == "interview"])
        self.assertNotIn(done["id"], [x["id"] for g in board.values() for x in g])
        self.assertEqual(state["stats"]["pending_interviews"], 4)
        self.assertEqual(state["stats"]["upcoming_interviews"], 2)
        self.assertEqual(state["stats"]["next_interview"]["id"], soon["id"])
        self.assertEqual(state["stats"]["next_interview"]["round"], "HR 面")

        # 待面 + 未来面试 => 该岗位不算「没有下一步」
        crm.update_item("interviews", past["id"], {"status": "未通过"})
        crm.update_item("interviews", done["id"], {"status": "通过"})
        state = crm.crm_state(now=self.now)
        self.assertEqual(state["stats"]["pending_interviews"], 3)
        self.assertEqual(state["stats"]["upcoming_interviews"], 2)
        texts = [a["text"] for a in state["activities"]]
        self.assertTrue(any(t.startswith("面试状态：待面 → 未通过") for t in texts))

        with self.assertRaises(crm.CrmValidationError):
            crm.add_item("interviews", {"job_id": "job-aaaaaa", "round": "三面", "status": "未知"})
        with self.assertRaises(crm.CrmValidationError):
            crm.add_item("interviews", {"round": "三面"})
        with self.assertRaises(crm.CrmValidationError):
            crm.add_item("interviews", {"job_id": "job-aaaaaa", "scheduled_at": "2026-12-25"})
        with self.assertRaises(crm.CrmValidationError):
            crm.update_item("interviews", done["id"], {"status": "待定"})

        crm.delete_item("interviews", unscheduled["id"])
        state = crm.crm_state(now=self.now)
        self.assertEqual(len(state["interviews"]), 4)
        self.assertEqual(state["interview_sections"]["unscheduled"], [])


class DocumentTests(CrmTestBase):
    def upload(self, filename="简历.pdf", content=b"%PDF-1.4 test", **extra):
        payload = {"filename": filename, "content_base64": _b64(content),
                   "category": "简历", "job_id": "", "notes": ""}
        payload.update(extra)
        return crm.upload_document(payload)

    def test_upload_download_update_delete(self):
        self.write_job()
        content = b"%PDF-1.4\n" + b"x" * 100
        doc = self.upload(content=content, job_id="job-aaaaaa", notes="中文备注")
        self.assertTrue(doc["id"].startswith("doc-"))
        self.assertEqual(doc["filename"], "简历.pdf")
        self.assertEqual(doc["size"], len(content))
        self.assertEqual(doc["category"], "简历")
        self.assertEqual(doc["job_id"], "job-aaaaaa")
        self.assertEqual(doc["download_url"], "/api/crm/file/" + doc["id"])
        self.assertNotIn("stored_name", doc)
        self.assertNotIn("path", doc)

        files = self.data_dir / "files"
        stored = [p for p in files.iterdir() if p.name.startswith(doc["id"] + "_")]
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0].suffix, ".pdf")
        self.assertRegex(stored[0].name, r"^doc-[0-9a-f]{12}_[A-Za-z0-9_-]+\.[a-z0-9]+$")
        self.assertEqual(stored[0].read_bytes(), content)
        self.assertEqual(stat.S_IMODE(stored[0].stat().st_mode), 0o600)

        info = crm.document_file(doc["id"])
        self.assertEqual(Path(info["path"]).resolve(), stored[0].resolve())
        self.assertEqual(info["mime"], "application/pdf")
        self.assertEqual(info["filename"], "简历.pdf")
        self.assertEqual(crm.read_document(doc["id"])[0], content)

        state = crm.crm_state(now=self.now)
        self.assertEqual(len(state["documents"]), 1)
        self.assertEqual(state["stats"]["documents_uploaded"], 1)
        self.assertTrue((self.data_dir / "store.json").is_file())

        updated = crm.update_document(doc["id"], {"notes": "改备注", "category": "作品集", "job_id": ""})
        self.assertEqual(updated["notes"], "改备注")
        self.assertEqual(updated["category"], "作品集")
        self.assertEqual(updated["job_id"], "")
        with self.assertRaises(crm.CrmValidationError):
            crm.update_document(doc["id"], {"job_id": "job-nope"})

        deleted = crm.delete_document(doc["id"])
        self.assertEqual(deleted["id"], doc["id"])
        self.assertFalse(stored[0].exists())
        self.assertEqual(crm.crm_state(now=self.now)["documents"], [])
        with self.assertRaises(crm.CrmNotFound):
            crm.document_file(doc["id"])
        with self.assertRaises(crm.CrmNotFound):
            crm.delete_document(doc["id"])

    def test_upload_data_url_and_unicode_filename(self):
        content = b"\x89PNG\r\n\x1a\n" + b"fake png"
        data_url = "data:image/png;base64," + _b64(content)
        doc = crm.upload_document({"filename": "作品集 2026 最终版.PNG", "data_url": data_url,
                                   "category": "作品集"})
        self.assertEqual(doc["ext"], ".png")
        self.assertEqual(doc["mime"], "image/png")
        info = crm.document_file(doc["id"])
        path = Path(info["path"])
        self.assertTrue(path.is_file())
        self.assertIn(doc["id"] + "_", path.name)
        self.assertTrue(path.name.endswith(".png"))
        # 存储名是 ASCII 安全名，原始中文文件名只用于展示
        path.name.encode("ascii")
        self.assertEqual(path.read_bytes(), content)
        self.assertEqual(crm.read_document(doc["id"])[0], content)

    def test_upload_filename_and_type_safety(self):
        bad_names = [
            "../evil.pdf", "..\\evil.pdf", "sub/dir.pdf", "sub\\dir.pdf", "C:/x.pdf",
            "a..pdf", ".hidden.pdf", "evil.exe", "run.sh", "x.js", "x.html", "x.php",
            "x.py", "x.pdf.exe", "x.svg", "x.zip", "noext", "", "   ",
            "evil\x00.pdf", "evil\n.pdf", "x" * 200 + ".pdf",
        ]
        for name in bad_names:
            with self.subTest(name=name):
                with self.assertRaises(crm.CrmValidationError):
                    self.upload(filename=name)
        self.assertFalse((self.data_dir / "files").exists()
                         and any((self.data_dir / "files").iterdir()))
        with self.assertRaises(crm.CrmValidationError):
            crm.upload_document({"filename": 123, "content_base64": _b64(b"x")})
        for good in ("a.pdf", "a.doc", "a.docx", "a.xlsx", "a.png", "a.jpg", "a.jpeg", "a.md", "a.txt"):
            with self.subTest(good=good):
                doc = self.upload(filename=good)
                self.assertEqual(doc["ext"], "." + good.rsplit(".", 1)[1])
                stored = Path(crm.document_file(doc["id"])["path"])
                self.assertEqual(stored.parent, (self.data_dir / "files").resolve())
                self.assertTrue(stored.name.startswith(doc["id"] + "_"))
                self.assertEqual(stored.suffix, "." + good.rsplit(".", 1)[1])
                self.assertTrue(stored.is_file())

    def test_upload_content_limits(self):
        with self.assertRaises(crm.CrmValidationError):
            crm.upload_document({"filename": "a.pdf"})
        with self.assertRaises(crm.CrmValidationError):
            crm.upload_document({"filename": "a.pdf", "content_base64": ""})
        with self.assertRaises(crm.CrmValidationError):
            crm.upload_document({"filename": "a.pdf", "content_base64": "!!!not base64!!!"})
        with self.assertRaises(crm.CrmValidationError):
            crm.upload_document({"filename": "a.pdf", "content_base64": _b64(b"")})
        with self.assertRaises(crm.CrmValidationError):
            crm.upload_document({"filename": "a.pdf", "content_base64": 12345})
        with self.assertRaises(crm.CrmValidationError):
            crm.upload_document({"filename": "a.pdf", "content_base64": _b64(b"x"),
                                 "job_id": "job-nope"})
        too_big = b"x" * (crm.MAX_DOCUMENT_BYTES + 1)
        with self.assertRaises(crm.CrmValidationError) as ctx:
            crm.upload_document({"filename": "big.pdf", "content_base64": _b64(too_big)})
        self.assertIn("5MB", str(ctx.exception))
        self.assertFalse((self.data_dir / "files").exists()
                         and any((self.data_dir / "files").iterdir()))
        self.assertFalse((self.data_dir / "store.json").exists())

        exact = b"y" * crm.MAX_DOCUMENT_BYTES
        doc = crm.upload_document({"filename": "exact.pdf", "content_base64": _b64(exact)})
        self.assertEqual(doc["size"], crm.MAX_DOCUMENT_BYTES)
        self.assertEqual(crm.document_file(doc["id"])["size"], crm.MAX_DOCUMENT_BYTES)

    def test_missing_file_on_disk_is_404(self):
        doc = self.upload()
        for path in (self.data_dir / "files").iterdir():
            path.unlink()
        with self.assertRaises(crm.CrmNotFound):
            crm.document_file(doc["id"])
        # 记录还在：明确提示文件不见了，而不是静默成功
        self.assertEqual(len(crm.crm_state(now=self.now)["documents"]), 1)


class ArtifactTests(CrmTestBase):
    def test_artifacts_links_timeline_and_notes(self):
        self.write_job()
        self.write_job(jid="job-bbbbbb", title="千川投手", company="另一家公司", status="已投递")
        (self.artifact_dirs["report"] / "job-aaaaaa.md").write_text("# 报告", encoding="utf-8")
        (self.artifact_dirs["resume"] / "job-aaaaaa.html").write_text("<h1>简历</h1>", encoding="utf-8")
        (self.artifact_dirs["greeting"] / "job-aaaaaa.md").write_text("你好", encoding="utf-8")
        (self.artifact_dirs["interview"] / "job-bbbbbb.md").write_text("面试准备", encoding="utf-8")
        # 不存在的文件和不在白名单里的扩展名不应该出现在列表
        (self.artifact_dirs["report"] / "job-bbbbbb.md").unlink(missing_ok=True)
        (self.artifact_dirs["report"] / "job-aaaaaa.txt").write_text("ignored", encoding="utf-8")
        (self.artifact_dirs["report"] / "not-a-job.md").write_text("ignored", encoding="utf-8")

        state = crm.crm_state(now=self.now)
        urls = {a["url"] for a in state["artifacts"]}
        self.assertEqual(urls, {
            "/api/file/job-aaaaaa/report.md",
            "/api/file/job-aaaaaa/resume.html",
            "/api/file/job-aaaaaa/greeting.md",
            "/api/file/job-bbbbbb/interview.md",
        })
        self.assertTrue(all(a["source"] == "artifact" for a in state["artifacts"]))
        by_url = {a["url"]: a for a in state["artifacts"]}
        self.assertEqual(by_url["/api/file/job-aaaaaa/report.md"]["kind"], "report")
        self.assertEqual(by_url["/api/file/job-aaaaaa/report.md"]["label"], "评估报告")
        self.assertEqual(by_url["/api/file/job-aaaaaa/report.md"]["job_title"], "抖音运营主管")
        self.assertEqual(state["stats"]["documents_artifacts"], 4)

        job_state = crm.crm_state(now=self.now)
        # timeline 合并了岗位 events（两条 fixture event × 2 个岗位）
        timeline = job_state["timeline"]
        self.assertGreaterEqual(len(timeline), 4)
        self.assertIn("入库", [x["text"] for x in timeline])
        self.assertTrue(all(x["source"] == "job" for x in timeline))

        # 手动 note（带岗位）+ 任务完成 → 出现在 timeline 顶部
        note = crm.add_note("电话沟通，约周三复面", "job-aaaaaa")
        self.assertTrue(note["id"].startswith("act-"))
        self.assertEqual(note["kind"], "note")
        self.assertTrue(note["at"])
        with self.assertRaises(crm.CrmValidationError):
            crm.add_note("", "job-aaaaaa")
        with self.assertRaises(crm.CrmValidationError):
            crm.add_note("x", "job-nope")
        with self.assertRaises(crm.CrmValidationError):
            crm.add_note("x" * 3001)

        task = self.add_task("发感谢信", job_id="job-aaaaaa")
        crm.toggle_task(task["id"])
        state = crm.crm_state(now=self.now)
        texts = [x["text"] for x in state["timeline"]]
        self.assertIn("电话沟通，约周三复面", texts)
        self.assertIn("完成任务：发感谢信", texts)
        self.assertIn("新增任务：发感谢信", texts)
        self.assertEqual(state["timeline"][0]["source"], "crm")
        self.assertTrue(any(x["kind"] == "note" and x["job_id"] == "job-aaaaaa"
                            for x in state["timeline"]))
        self.assertIn("电话沟通，约周三复面", [a["text"] for a in state["activities"]])


class StatsAndReadOnlyTests(CrmTestBase):
    def test_stats_and_applied_without_next(self):
        self.write_job(jid="job-aaaaaa", status="已投递")
        self.write_job(jid="job-bbbbbb", status="已投递", title="千川投手")
        self.write_job(jid="job-cccccc", status="面试中", title="直播运营")
        self.write_job(jid="job-dddddd", status="已评估", title="内容负责人")
        self.write_job(jid="job-eeeeee", status="已回复", title="投放负责人")
        state = crm.crm_state(now=self.now)
        self.assertEqual(state["stats"]["total_jobs"], 5)
        self.assertEqual(state["stats"]["by_status"]["已投递"], 2)
        self.assertEqual(state["stats"]["by_status"]["不投"], 0)
        no_next = {x["id"] for x in state["stats"]["applied_without_next_jobs"]}
        self.assertEqual(no_next, {"job-aaaaaa", "job-bbbbbb", "job-eeeeee"})
        self.assertEqual(state["stats"]["applied_without_next"], 3)

        # 给 job-aaaaaa 建一个未完成任务 → 不再是「无下一步」
        task = self.add_task("跟进", job_id="job-aaaaaa")
        state = crm.crm_state(now=self.now)
        self.assertNotIn("job-aaaaaa",
                         {x["id"] for x in state["stats"]["applied_without_next_jobs"]})
        self.assertEqual(state["stats"]["applied_without_next"], 2)
        crm.toggle_task(task["id"])
        state = crm.crm_state(now=self.now)
        self.assertIn("job-aaaaaa", {x["id"] for x in state["stats"]["applied_without_next_jobs"]})
        # 给 job-bbbbbb 建一个待面面试 → 不算无下一步
        crm.add_item("interviews", {"job_id": "job-bbbbbb", "round": "一面",
                                    "scheduled_at": _fmt(self.now + dt.timedelta(days=1))})
        state = crm.crm_state(now=self.now)
        self.assertNotIn("job-bbbbbb",
                         {x["id"] for x in state["stats"]["applied_without_next_jobs"]})

    def test_jobs_are_read_only(self):
        self.write_job(jid="job-aaaaaa", status="已评估")
        self.write_job(jid="job-bbbbbb", status="已投递", updated_at="2026-12-21T09:00:00+08:00")
        before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.jobs_dir.iterdir()}
        self.add_task("只读测试", job_id="job-aaaaaa")
        crm.add_item("interviews", {"job_id": "job-aaaaaa", "round": "一面",
                                    "scheduled_at": _fmt(self.now + dt.timedelta(days=1))})
        crm.add_item("contacts", {"name": "某 HR", "linked_job_ids": ["job-aaaaaa"]})
        crm.crm_state(now=self.now)
        after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.jobs_dir.iterdir()}
        self.assertEqual(before, after)
        # 模块没有提供改岗位状态的接口
        self.assertFalse(hasattr(crm, "update_job"))
        # state 的 job 视图只读、字段齐全
        jobs = {j["id"]: j for j in crm.crm_state(now=self.now)["jobs"]}
        first = jobs["job-aaaaaa"]
        for field in ("id", "title", "company", "status", "score", "verdict", "location", "salary",
                      "updated_at", "created_at", "events"):
            self.assertIn(field, first)
        self.assertEqual(len(first["events"]), 2)
        self.assertEqual(first["events"][-1]["text"], "评估完成")
        self.assertEqual(jobs["job-bbbbbb"]["status"], "已投递")

    def test_job_files_with_bad_names_are_skipped(self):
        self.write_job()
        (self.jobs_dir / "bad id!.json").write_text("{}", encoding="utf-8")
        (self.jobs_dir / "job-broken2.json").write_text("{oops", encoding="utf-8")
        state = crm.crm_state(now=self.now)
        self.assertEqual(len(state["jobs"]), 1)
        self.assertEqual(len(state["warnings"]), 2)
        self.assertTrue(all("跳过" in w for w in state["warnings"]))
        self.assertNotIn("oops", json.dumps(state, ensure_ascii=False))


class ApiDispatchTests(CrmTestBase):
    def test_api_get_and_post_flow(self):
        self.write_job()
        self.assertTrue(crm.api_get()["ok"])
        result = crm.api_post("/api/crm/tasks", {"title": "投递后跟进", "priority": "高",
                                                "due_at": self.now.date().isoformat(),
                                                "job_id": "job-aaaaaa"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["item"]["title"], "投递后跟进")
        self.assertEqual(result["state"]["tasks"][0]["id"], result["item"]["id"])
        task_id = result["item"]["id"]

        toggled = crm.api_post("tasks/%s/toggle" % task_id, {"done": True})
        self.assertTrue(toggled["ok"])
        self.assertTrue(toggled["item"]["done"])
        updated = crm.api_post("tasks/%s" % task_id, {"title": "改标题", "token": "whatever"})
        self.assertEqual(updated["item"]["title"], "改标题")
        via_body = crm.api_post("tasks", {"id": task_id, "action": "update", "notes": "备注"})
        self.assertEqual(via_body["item"]["notes"], "备注")

        contact = crm.api_post("contacts", {"name": "小王", "handle": "wx_test",
                                            "linked_job_ids": ["job-aaaaaa"]})["item"]
        touched = crm.api_post("contacts/%s/contacted" % contact["id"],
                               {"last_contact_at": "2026-12-23T12:00"})
        self.assertEqual(touched["item"]["last_contact_at"], "2026-12-23T12:00")
        self.assertTrue(touched["ok"])

        note = crm.api_post("notes", {"text": "手动记录一下", "job_id": "job-aaaaaa"})
        self.assertTrue(note["ok"])
        self.assertEqual(note["activity"]["kind"], "note")

        company = crm.api_post("companies", {"name": "示例公司", "watch": True})["item"]
        self.assertTrue(crm.api_post("companies/%s" % company["id"], {"notes": "x"})["ok"])
        self.assertTrue(crm.api_post("companies/%s/delete" % company["id"])["ok"])

        doc = crm.api_post("documents", {"filename": "a.txt", "content_base64": _b64(b"hi")})["item"]
        self.assertTrue(crm.api_post("documents/%s/delete" % doc["id"])["ok"])

        deleted = crm.api_post("tasks/%s/delete" % task_id)
        self.assertTrue(deleted["ok"])
        self.assertTrue(deleted["deleted"]["id"] == task_id)

        missing = crm.api_post("tasks/task-missing", {"title": "x"})
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["http_status"], 404)
        self.assertEqual(crm.api_http_status(missing), 404)
        self.assertIn("error", missing)
        bad = crm.api_post("tasks", {"title": ""})
        self.assertFalse(bad["ok"])
        self.assertEqual(crm.api_http_status(bad), 400)
        self.assertEqual(crm.api_http_status(crm.crm_state()), 200)
        self.assertEqual(crm.api_http_status({"ok": True, "state": {}}), 200)

    def test_unknown_paths_and_empty_post(self):
        result = crm.api_post("wat", {})
        self.assertFalse(result["ok"])
        self.assertEqual(crm.api_http_status(result), 400)
        bad = crm.api_post("tasks/task-x/explode", {})
        self.assertFalse(bad["ok"])
        state_result = crm.api_post("/api/crm", {})
        self.assertTrue(state_result["ok"])
        self.assertIn("state", state_result)
        self.assertTrue(crm.api_post("/api/crm/state")["ok"])
        # 直接调用会抛异常的版本
        with self.assertRaises(crm.CrmValidationError):
            crm.dispatch_post("tasks", {"title": ""})


class ConcurrencyTests(CrmTestBase):
    def test_parallel_adds_do_not_lose_updates(self):
        self.write_job()
        errors = []
        created = []
        lock = threading.Lock()

        def worker(index):
            try:
                item = self.add_task("并发任务 %02d" % index)
                with lock:
                    created.append(item["id"])
            except Exception as exc:  # noqa: BLE001
                with lock:
                    errors.append(repr(exc))

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(set(created)), 12)
        state = crm.crm_state(now=self.now)
        self.assertEqual(len(state["tasks"]), 12)
        self.assertEqual(len({t["id"] for t in state["tasks"]}), 12)
        # 临时文件不残留
        leftovers = [p.name for p in self.data_dir.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_parallel_toggle_and_upload_never_produce_invalid_store(self):
        self.write_job()
        task = self.add_task("并发切换")
        errors = []

        def toggler():
            try:
                crm.toggle_task(task["id"])
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))

        def uploader(index):
            try:
                crm.upload_document({"filename": "doc%d.txt" % index,
                                     "content_base64": _b64(b"content %d" % index)})
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))

        threads = [threading.Thread(target=toggler) for _ in range(4)]
        threads += [threading.Thread(target=uploader, args=(i,)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        state = crm.crm_state(now=self.now)
        self.assertEqual(len(state["documents"]), 4)
        self.assertEqual(len(state["tasks"]), 1)
        files = [p for p in (self.data_dir / "files").iterdir() if not p.name.startswith(".")]
        self.assertEqual(len(files), 4)


if __name__ == "__main__":
    unittest.main()
