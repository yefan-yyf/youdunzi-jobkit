#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回收站 × CRM 的回归测试：全部在临时目录 / jobkit-* fixture 上运行，不碰真实 data/。

覆盖：
- 岗位进回收站后，旧联系人 / 面试 / 任务 / 资料 / 活动 / 产物 / 时间线仍可查看，
  并明确带 job_state / job_archived 标记，不混入活跃 jobs / by_status / total_jobs；
- 旧记录可完成、改状态、改字段、写联系记录，原 job_id 关联不丢；不删记录；
- 新关联只接受活跃岗位（回收站 / 失联 / 不存在都拒绝），也不能把旧关联改挂到
  另一个非活跃岗位；
- 联系人旧失效关联默认保留（兼容只渲染活跃岗位的旧表单），可显式解除；
- 恢复岗位后自动回到活跃口径；活跃 / 回收站重复时以活跃为准且不重复计数；
- 旧失联岗位（备份恢复 / 手工删文件）不崩溃、标注 missing、仍可维护。
- _read_job 的展示 / 活动标题回退只读普通文件且校验 id：回收站叶子 symlink、
  冒名改 id 的叶文件都不能把外部内容写进 CRM 时间线 / 活动。
- _load_jobs_raw 读活跃岗位时同样不跟随叶子 symlink、拒绝 id 与文件名不一致：
  外部标题 / 事件 / 产物不会进入 crm_state 的 jobs、job_refs、timeline、today、
  artifacts 或统计；旧失效关联仍按 missing 保留，且缺 id 的旧岗位文件继续兼容。

运行（在 求职工作台/ 目录）：
    python3 -m unittest tests.test_crm_trash -v
"""
import datetime as dt
import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_crm as crm  # noqa: E402
import jobkit_trash as jtrash  # noqa: E402
from tests.test_crm import CrmTestBase, _b64  # noqa: E402

ACTIVE = "job-active01"
OLD = "job-old00001"
OTHER = "job-other00001"
GHOST = "job-ghost001"


def _dt(value):
    return value.strftime("%Y-%m-%dT%H:%M")


class CrmTrashTestBase(CrmTestBase):
    """复用 test_crm 的隔离 fixture，并额外准备 data/trash/jobs。"""

    def setUp(self):
        super().setUp()
        self.trash_dir = self.root / "data" / "trash"
        self.trash_jobs_dir = self.trash_dir / "jobs"
        self.trash_jobs_dir.mkdir(parents=True)
        self.assertEqual(Path(crm.TRASH_DIR).resolve(), self.trash_dir.resolve())

    # -- 回收站 fixture（只动临时目录） ------------------------------------
    def trash_job(self, jid):
        """模拟 jobkit_trash：只把岗位主文件从 data/jobs 挪到 data/trash/jobs。"""
        src = self.jobs_dir / (jid + ".json")
        dst = self.trash_jobs_dir / (jid + ".json")
        os.replace(src, dst)
        return json.loads(dst.read_text(encoding="utf-8"))

    def restore_job(self, jid):
        src = self.trash_jobs_dir / (jid + ".json")
        dst = self.jobs_dir / (jid + ".json")
        os.replace(src, dst)
        return json.loads(dst.read_text(encoding="utf-8"))

    def add_artifact(self, job_id, kind, ext="md", text="# 测试产物\n"):
        path = self.artifact_dirs[kind] / ("%s.%s" % (job_id, ext))
        path.write_text(text, encoding="utf-8")
        return path

    def upload(self, job_id="", filename="资料.txt", content=b"hello"):
        payload = {"filename": filename, "content_base64": _b64(content), "category": "其他"}
        if job_id:
            payload["job_id"] = job_id
        return crm.upload_document(payload)

    def state(self):
        return crm.crm_state(now=self.now)

    def seed_trashed(self):
        """两个岗位 + 一套挂在旧岗位上的 CRM 记录，然后把旧岗位挪进回收站。"""
        self.write_job(ACTIVE, title="活跃岗位", company="活跃公司", status="已投递")
        self.write_job(OLD, title="旧岗位", company="旧公司", status="已投递")
        contact = crm.add_item("contacts", {
            "name": "王经理", "company": "旧公司", "linked_job_ids": [ACTIVE, OLD],
        })
        interview = crm.add_item("interviews", {
            "job_id": OLD, "round": "一面",
            "scheduled_at": _dt(self.now + dt.timedelta(days=2)),
        })
        task = crm.add_item("tasks", {
            "title": "给王经理回消息", "job_id": OLD,
            "due_at": _dt(self.now + dt.timedelta(hours=1)),
        })
        doc = self.upload(OLD, filename="旧岗位作品集.txt", content=b"portfolio")
        self.add_artifact(OLD, "report", "md", "# 旧岗位评估报告\n")
        self.add_artifact(OLD, "resume", "md", "# 旧岗位定制简历\n")
        self.add_artifact(ACTIVE, "resume", "md", "# 活跃岗位定制简历\n")
        crm.add_note("跟进旧岗位", OLD)
        self.trash_job(OLD)
        return {"contact": contact, "interview": interview, "task": task, "doc": doc}


class TrashedRefsReadTests(CrmTrashTestBase):
    def test_old_refs_still_viewable_and_flagged_archived(self):
        ids = self.seed_trashed()
        store_before = (self.data_dir / "store.json").read_bytes()
        state = self.state()

        # 1) 活跃岗位口径不含回收站岗位
        self.assertEqual([j["id"] for j in state["jobs"]], [ACTIVE])
        archived = {j["id"]: j for j in state["archived_jobs"]}
        self.assertEqual(set(archived), {OLD})
        self.assertEqual(archived[OLD]["title"], "旧岗位")
        self.assertEqual(archived[OLD]["company"], "旧公司")
        self.assertTrue(archived[OLD]["archived"])
        self.assertEqual(archived[OLD]["job_state"], "trashed")
        self.assertEqual(state["stats"]["total_jobs"], 1)
        self.assertEqual(state["stats"]["archived_jobs"], 1)
        for status, count in state["stats"]["by_status"].items():
            self.assertEqual(count, 1 if status == "已投递" else 0, status)
        refs = state["job_refs"]
        self.assertEqual(refs[ACTIVE]["job_state"], "active")
        self.assertFalse(refs[ACTIVE]["archived"])
        self.assertEqual(refs[OLD]["job_state"], "trashed")
        self.assertTrue(refs[OLD]["archived"])
        self.assertTrue(refs[OLD]["job_archived"])
        self.assertFalse(refs[ACTIVE]["job_archived"])
        self.assertEqual(refs[OLD]["title"], "旧岗位")
        self.assertNotIn(OLD, [j["id"] for j in state["jobs"]])
        suggestions = {c["name"] for c in state["suggested_companies"]}
        self.assertNotIn("旧公司", suggestions)

        # 2) 联系人：旧关联保留，并给出岗位标题与状态
        contact = state["contacts"][0]
        self.assertEqual(contact["linked_job_ids"], [ACTIVE, OLD])
        views = {v["id"]: v for v in contact["linked_jobs"]}
        self.assertEqual(views[OLD]["title"], "旧岗位")
        self.assertEqual(views[OLD]["company"], "旧公司")
        self.assertEqual(views[OLD]["job_state"], "trashed")
        self.assertTrue(views[OLD]["archived"])
        self.assertTrue(views[OLD]["job_archived"])
        self.assertEqual(views[ACTIVE]["job_state"], "active")
        self.assertFalse(views[ACTIVE]["archived"])
        self.assertFalse(views[ACTIVE]["job_archived"])

        # 3) 面试：仍是待面，但明确标出关联岗位已归档
        interview = [i for i in state["interviews"] if i["id"] == ids["interview"]["id"]][0]
        self.assertEqual(interview["job_id"], OLD)
        self.assertEqual(interview["status"], "待面")
        self.assertEqual(interview["job_title"], "旧岗位")
        self.assertEqual(interview["job_state"], "trashed")
        self.assertTrue(interview["job_archived"])
        self.assertEqual(interview["bucket"], "next7")

        # 4) 任务：仍出现在今日待办，但标记 archived
        task = [t for t in state["tasks"] if t["id"] == ids["task"]["id"]][0]
        self.assertEqual(task["job_id"], OLD)
        self.assertEqual(task["job_title"], "旧岗位")
        self.assertEqual(task["job_state"], "trashed")
        self.assertTrue(task["job_archived"])
        today_items = [it for bucket in state["today"]["groups"].values() for it in bucket]
        by_kind = {it["kind"]: it for it in today_items}
        self.assertEqual(by_kind["task"]["job_state"], "trashed")
        self.assertTrue(by_kind["task"]["job_archived"])
        self.assertEqual(by_kind["task"]["job_title"], "旧岗位")
        self.assertEqual(by_kind["interview"]["job_state"], "trashed")
        self.assertTrue(by_kind["interview"]["job_archived"])
        self.assertEqual(state["today"]["total"], 2)

        # 5) 资料：记录、下载与状态标记都在
        doc = state["documents"][0]
        self.assertEqual(doc["job_id"], OLD)
        self.assertEqual(doc["job_state"], "trashed")
        self.assertTrue(doc["job_archived"])
        self.assertEqual(doc["job_title"], "旧岗位")
        info = crm.document_file(doc["id"])
        self.assertEqual(info["filename"], "旧岗位作品集.txt")
        self.assertEqual(Path(info["path"]).read_bytes(), b"portfolio")

        # 6) 历史产物：回收站岗位的评估报告 / 简历仍列出，不沿用旧的流程状态
        artifacts = {a["id"]: a for a in state["artifacts"]}
        old_report = artifacts["artifact:%s:report.md" % OLD]
        old_resume = artifacts["artifact:%s:resume.md" % OLD]
        active_resume = artifacts["artifact:%s:resume.md" % ACTIVE]
        self.assertEqual(old_report["job_title"], "旧岗位")
        self.assertEqual(old_report["job_state"], "trashed")
        self.assertTrue(old_report["job_archived"])
        self.assertEqual(old_report["job_status"], "")
        self.assertEqual(old_resume["job_state"], "trashed")
        self.assertTrue(old_resume["job_archived"])
        self.assertEqual(active_resume["job_state"], "active")
        self.assertFalse(active_resume["job_archived"])
        self.assertEqual(active_resume["job_status"], "已投递")
        self.assertEqual(state["stats"]["documents_artifacts"], 3)
        self.assertEqual(state["stats"]["archived_artifacts"], 2)

        # 7) 时间线：岗位事件 + CRM 活动都不丢，且标注归档
        timeline = state["timeline"]
        old_entries = [e for e in timeline if e["job_id"] == OLD]
        self.assertGreaterEqual(len(old_entries), 4)
        for entry in old_entries:
            self.assertEqual(entry["job_state"], "trashed", entry)
            self.assertTrue(entry["job_archived"], entry)
            self.assertEqual(entry["job_title"], "旧岗位", entry)
        job_texts = [e["text"] for e in timeline
                     if e["source"] == "job" and e["job_id"] == OLD]
        self.assertEqual(set(job_texts), {"入库", "评估完成"})
        notes = [e for e in timeline if e["source"] == "crm" and e["text"] == "跟进旧岗位"]
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["job_state"], "trashed")

        # 8) 活动流也带状态
        acts = [a for a in state["activities"] if a["job_id"] == OLD]
        self.assertTrue(acts)
        for act in acts:
            self.assertEqual(act["job_state"], "trashed", act)
            self.assertTrue(act["job_archived"], act)

        # 9) 只读：crm_state 不写 store，也不把回收站岗位复活到 data/jobs
        self.assertEqual((self.data_dir / "store.json").read_bytes(), store_before)
        self.assertFalse((self.jobs_dir / (OLD + ".json")).exists())
        self.assertTrue((self.trash_jobs_dir / (OLD + ".json")).exists())

    def test_no_store_created_when_only_trashed_jobs_exist(self):
        self.write_job(OLD)
        self.trash_job(OLD)
        state = self.state()
        self.assertEqual(state["jobs"], [])
        self.assertEqual(state["stats"]["total_jobs"], 0)
        self.assertEqual(state["stats"]["archived_jobs"], 1)
        self.assertFalse((self.data_dir / "store.json").exists())


class TrashedRefsMutateTests(CrmTrashTestBase):
    def test_existing_task_stays_completable_and_editable(self):
        ids = self.seed_trashed()
        task_id = ids["task"]["id"]

        done = crm.toggle_task(task_id)
        self.assertTrue(done["done"])
        self.assertTrue(done["done_at"])
        self.assertEqual(done["job_id"], OLD)
        self.assertEqual(done["job_state"], "trashed")
        self.assertTrue(done["job_archived"])
        state = self.state()
        task = [t for t in state["tasks"] if t["id"] == task_id][0]
        self.assertTrue(task["done"])
        self.assertEqual(task["job_id"], OLD)
        kinds = [it["kind"] for group in state["today"]["groups"].values() for it in group]
        self.assertNotIn("task", kinds)  # 完成后不再占今日待办，但记录还在
        self.assertIn(task_id, [t["id"] for t in state["tasks"]])

        # 改标题 / 备注（不带 job_id）不丢旧关联
        edited = crm.update_item("tasks", task_id, {
            "title": "改：给王经理回消息", "notes": "旧岗位也可以继续跟进",
        })
        self.assertEqual(edited["title"], "改：给王经理回消息")
        self.assertEqual(edited["job_id"], OLD)
        self.assertEqual(edited["job_state"], "trashed")
        # 原样带上旧 job_id 提交也接受
        again = crm.update_item("tasks", task_id, {"job_id": OLD, "priority": "高"})
        self.assertEqual(again["priority"], "高")
        self.assertEqual(again["job_id"], OLD)
        # 重开
        reopened = crm.toggle_task(task_id, False)
        self.assertFalse(reopened["done"])
        self.assertEqual(reopened["job_id"], OLD)
        self.assertEqual(reopened["job_state"], "trashed")

        store = crm.load_store()
        self.assertEqual([t["job_id"] for t in store["tasks"]], [OLD])

    def test_existing_interview_status_and_fields_editable(self):
        ids = self.seed_trashed()
        iid = ids["interview"]["id"]
        for patch, expected in [({"notes": "一面改期"}, "待面"),
                                ({"status": "已面"}, "已面"),
                                ({"status": "通过", "interviewer": "张总"}, "通过")]:
            item = crm.update_item("interviews", iid, patch)
            self.assertEqual(item["status"], expected)
            self.assertEqual(item["job_id"], OLD)
            self.assertEqual(item["job_state"], "trashed")
            self.assertTrue(item["job_archived"])
            self.assertEqual(item["job_title"], "旧岗位")
        # 带旧 job_id 原样提交也接受
        same = crm.update_item("interviews", iid, {
            "job_id": OLD, "round": "二面",
            "scheduled_at": _dt(self.now + dt.timedelta(days=3)),
        })
        self.assertEqual(same["job_id"], OLD)
        self.assertEqual(same["round"], "二面")
        # 走 API 式入口改状态同样可用
        res = crm.api_post("interviews", {"id": iid, "status": "已面"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["item"]["job_id"], OLD)
        self.assertEqual(res["item"]["status"], "已面")
        state = self.state()
        iv = [i for i in state["interviews"] if i["id"] == iid][0]
        self.assertEqual(iv["job_state"], "trashed")
        self.assertEqual([i["job_id"] for i in crm.load_store()["interviews"]], [OLD])

        # 改挂到活跃岗位 = 新关联到活跃岗位，允许
        rebound = crm.update_item("interviews", iid, {"job_id": ACTIVE})
        self.assertEqual(rebound["job_id"], ACTIVE)
        self.assertEqual(rebound["job_state"], "active")
        self.assertFalse(rebound["job_archived"])

    def test_existing_contact_stays_editable_and_keeps_stale_links(self):
        ids = self.seed_trashed()
        cid = ids["contact"]["id"]

        # 旧表单只渲染活跃岗位、提交时可能只剩活跃岗位：旧关联默认保留
        item = crm.update_item("contacts", cid, {
            "name": "王经理（新）", "notes": "改备注", "linked_job_ids": [ACTIVE],
        })
        self.assertEqual(item["name"], "王经理（新）")
        self.assertEqual(item["linked_job_ids"], [ACTIVE, OLD])
        views = {v["id"]: v for v in item["linked_jobs"]}
        self.assertEqual(views[OLD]["job_state"], "trashed")
        self.assertTrue(views[OLD]["archived"])
        self.assertEqual(views[OLD]["title"], "旧岗位")

        # 只改字段、完全不传 linked_job_ids，也保留
        item = crm.update_item("contacts", cid, {"title": "HRBP", "notes": "只改备注"})
        self.assertEqual(item["linked_job_ids"], [ACTIVE, OLD])
        self.assertEqual(item["title"], "HRBP")

        # 记录已联系
        item = crm.touch_contact(cid, at="2026-12-26T09:30")
        self.assertEqual(item["last_contact_at"], "2026-12-26T09:30")
        self.assertEqual(item["linked_job_ids"], [ACTIVE, OLD])

        # 原样带上旧 id 也接受
        item = crm.update_item("contacts", cid, {"linked_job_ids": [ACTIVE, OLD]})
        self.assertEqual(item["linked_job_ids"], [ACTIVE, OLD])

        # 显式解除旧关联
        item = crm.update_item("contacts", cid, {"remove_linked_job_ids": [OLD]})
        self.assertEqual(item["linked_job_ids"], [ACTIVE])
        self.assertEqual([v["id"] for v in item["linked_jobs"]], [ACTIVE])

        # 解除之后不能再把旧岗位加回来
        with self.assertRaises(crm.CrmValidationError) as ctx:
            crm.update_item("contacts", cid, {"linked_job_ids": [ACTIVE, OLD]})
        self.assertIn("回收站", str(ctx.exception))
        self.assertEqual(crm.load_store()["contacts"][0]["linked_job_ids"], [ACTIVE])

    def test_existing_document_notes_editable_and_job_link_safe(self):
        ids = self.seed_trashed()
        did = ids["doc"]["id"]

        item = crm.update_item("documents", did, {"notes": "旧岗位的补充材料"})
        self.assertEqual(item["notes"], "旧岗位的补充材料")
        self.assertEqual(item["job_id"], OLD)
        self.assertEqual(item["job_state"], "trashed")
        self.assertTrue(item["job_archived"])

        item = crm.update_item("documents", did, {"job_id": OLD, "category": "面试"})
        self.assertEqual(item["category"], "面试")
        self.assertEqual(item["job_id"], OLD)

        # 改挂到活跃岗位（新关联）可以
        item = crm.update_item("documents", did, {"job_id": ACTIVE})
        self.assertEqual(item["job_id"], ACTIVE)
        self.assertEqual(item["job_state"], "active")
        self.assertFalse(item["job_archived"])

        # 再改回回收站岗位不行
        with self.assertRaises(crm.CrmValidationError) as ctx:
            crm.update_item("documents", did, {"job_id": OLD})
        self.assertIn("回收站", str(ctx.exception))

        # 清空关联可以；清空后再挂回收站不行
        item = crm.update_item("documents", did, {"job_id": ""})
        self.assertEqual(item["job_id"], "")
        with self.assertRaises(crm.CrmValidationError):
            crm.update_item("documents", did, {"job_id": OLD})
        self.assertEqual(crm.load_store()["documents"][0]["job_id"], "")

        # 改备注 / 分类不影响关联（此时仍是空）
        item = crm.update_item("documents", did, {"notes": "又一次改备注"})
        self.assertEqual(item["job_id"], "")
        self.assertEqual(item["notes"], "又一次改备注")


class NewLinkValidationTests(CrmTrashTestBase):
    def setUp(self):
        super().setUp()
        self.write_job(ACTIVE, title="活跃岗位", company="活跃公司")
        self.write_job(OLD, title="旧岗位", company="旧公司")
        self.contact = crm.add_item("contacts", {"name": "现有联系人", "linked_job_ids": [ACTIVE]})
        self.interview = crm.add_item("interviews", {
            "job_id": ACTIVE, "round": "一面",
            "scheduled_at": _dt(self.now + dt.timedelta(days=1)),
        })
        self.task = crm.add_item("tasks", {
            "title": "现有任务", "job_id": ACTIVE,
            "due_at": _dt(self.now + dt.timedelta(hours=1)),
        })
        self.doc = self.upload(ACTIVE, filename="现有资料.txt")
        self.trash_job(OLD)

    def test_new_records_cannot_link_to_trashed_or_missing_job(self):
        store_before = (self.data_dir / "store.json").read_bytes()
        cases = [
            ("task", lambda: crm.add_item("tasks", {"title": "新任务", "job_id": OLD})),
            ("interview", lambda: crm.add_item("interviews", {
                "job_id": OLD, "round": "一面",
                "scheduled_at": _dt(self.now + dt.timedelta(days=1)),
            })),
            ("contact", lambda: crm.add_item("contacts", {
                "name": "新联系人", "linked_job_ids": [ACTIVE, OLD],
            })),
            ("note", lambda: crm.add_note("新跟进", OLD)),
            ("document", lambda: self.upload(OLD, filename="新资料.txt", content=b"x")),
        ]
        for label, fn in cases:
            with self.subTest(label=label):
                with self.assertRaises(crm.CrmValidationError) as ctx:
                    fn()
                self.assertIn("回收站", str(ctx.exception), label)
                self.assertIn("恢复", str(ctx.exception), label)
        # 失败的请求不落库、不写任何文件
        self.assertEqual((self.data_dir / "store.json").read_bytes(), store_before)
        store = crm.load_store()
        self.assertEqual(len(store["tasks"]), 1)
        self.assertEqual(len(store["interviews"]), 1)
        self.assertEqual(len(store["contacts"]), 1)
        self.assertEqual(len(store["documents"]), 1)
        self.assertEqual([a["text"] for a in store["activities"] if a["text"] == "新跟进"], [])

    def test_existing_records_cannot_be_rebound_to_trashed_or_missing_job(self):
        store_before = (self.data_dir / "store.json").read_bytes()
        cases = [
            ("task", lambda: crm.update_item("tasks", self.task["id"], {"job_id": OLD})),
            ("contact", lambda: crm.update_item("contacts", self.contact["id"],
                                                {"linked_job_ids": [ACTIVE, OLD]})),
            ("contact-replace", lambda: crm.update_item("contacts", self.contact["id"],
                                                        {"linked_job_ids": [OLD]})),
            ("interview", lambda: crm.update_item("interviews", self.interview["id"],
                                                  {"job_id": OLD})),
            ("document", lambda: crm.update_item("documents", self.doc["id"], {"job_id": OLD})),
            ("task-ghost", lambda: crm.update_item("tasks", self.task["id"], {"job_id": GHOST})),
            ("contact-ghost", lambda: crm.update_item("contacts", self.contact["id"],
                                                      {"linked_job_ids": [GHOST]})),
        ]
        for label, fn in cases:
            with self.subTest(label=label):
                with self.assertRaises(crm.CrmValidationError) as ctx:
                    fn()
                msg = str(ctx.exception)
                if label.endswith("ghost"):
                    self.assertIn("不存在或已删除", msg)
                    self.assertNotIn("回收站", msg)
                else:
                    self.assertIn("回收站", msg)
        self.assertEqual((self.data_dir / "store.json").read_bytes(), store_before)
        store = crm.load_store()
        self.assertEqual([t["job_id"] for t in store["tasks"]], [ACTIVE])
        self.assertEqual([i["job_id"] for i in store["interviews"]], [ACTIVE])
        self.assertEqual([d["job_id"] for d in store["documents"]], [ACTIVE])
        self.assertEqual(store["contacts"][0]["linked_job_ids"], [ACTIVE])

    def test_stale_link_cannot_switch_to_another_inactive_job_but_can_to_active(self):
        # 先让两个岗位都处于活跃，才能建立历史关联；随后再一起回收
        self.restore_job(OLD)
        self.write_job(OTHER, title="另一个旧岗位")
        contact = crm.add_item("contacts", {"name": "历史联系人", "linked_job_ids": [OLD]})
        task = crm.add_item("tasks", {"title": "历史任务", "job_id": OLD})
        self.trash_job(OLD)
        self.trash_job(OTHER)

        # 把旧关联改挂到 OTHER（另一个非活跃岗位）不行
        with self.assertRaises(crm.CrmValidationError) as ctx:
            crm.update_item("contacts", contact["id"], {"linked_job_ids": [OTHER]})
        self.assertIn("回收站", str(ctx.exception))
        self.assertEqual(
            [c for c in crm.load_store()["contacts"] if c["id"] == contact["id"]][0]["linked_job_ids"],
            [OLD])
        # 旧关联 + 一个新的非活跃岗位混在一起也不行
        with self.assertRaises(crm.CrmValidationError):
            crm.update_item("contacts", contact["id"], {"linked_job_ids": [OLD, OTHER]})
        self.assertEqual(
            [c for c in crm.load_store()["contacts"] if c["id"] == contact["id"]][0]["linked_job_ids"],
            [OLD])
        # 旧失效关联可以显式解除
        cleared = crm.update_item("contacts", contact["id"], {"remove_linked_job_ids": [OLD]})
        self.assertEqual(cleared["linked_job_ids"], [])

        with self.assertRaises(crm.CrmValidationError):
            crm.update_item("tasks", task["id"], {"job_id": OTHER})
        self.assertEqual(
            [t for t in crm.load_store()["tasks"] if t["id"] == task["id"]][0]["job_id"], OLD)

        # 改挂到活跃岗位 = 新关联到活跃岗位，允许
        active = crm.update_item("tasks", task["id"], {"job_id": ACTIVE})
        self.assertEqual(active["job_id"], ACTIVE)
        self.assertEqual(active["job_state"], "active")
        self.assertFalse(active["job_archived"])


class RestoreAndRobustnessTests(CrmTrashTestBase):
    def test_restoring_job_returns_everything_to_active_scope(self):
        self.write_job(OLD, title="旧岗位", company="旧公司", status="已评估")
        self.write_job(ACTIVE, title="活跃岗位", status="已投递")
        contact = crm.add_item("contacts", {"name": "王经理", "linked_job_ids": [OLD]})
        crm.add_item("tasks", {
            "title": "任务", "job_id": OLD,
            "due_at": _dt(self.now + dt.timedelta(hours=1)),
        })
        self.add_artifact(OLD, "report", "md")
        self.trash_job(OLD)

        before = self.state()
        self.assertEqual([j["id"] for j in before["jobs"]], [ACTIVE])
        self.assertEqual(before["stats"]["archived_jobs"], 1)
        self.assertEqual(before["contacts"][0]["linked_jobs"][0]["job_state"], "trashed")
        self.assertEqual(before["artifacts"][0]["job_state"], "trashed")
        before_today = [it for group in before["today"]["groups"].values() for it in group]
        self.assertTrue(any(it["kind"] == "task" and it["job_state"] == "trashed"
                            for it in before_today))

        # 恢复岗位：回到活跃口径
        self.restore_job(OLD)
        after = self.state()
        self.assertEqual(sorted(j["id"] for j in after["jobs"]), sorted([ACTIVE, OLD]))
        self.assertEqual(after["archived_jobs"], [])
        self.assertEqual(after["stats"]["total_jobs"], 2)
        self.assertEqual(after["stats"]["archived_jobs"], 0)
        self.assertEqual(after["stats"]["by_status"]["已评估"], 1)
        self.assertEqual(after["job_refs"][OLD]["job_state"], "active")
        self.assertFalse(after["job_refs"][OLD]["archived"])

        cview = after["contacts"][0]["linked_jobs"][0]
        self.assertEqual(cview["job_state"], "active")
        self.assertFalse(cview["archived"])
        self.assertEqual(cview["title"], "旧岗位")
        task_item = after["tasks"][0]
        self.assertEqual(task_item["job_state"], "active")
        self.assertFalse(task_item["job_archived"])
        after_today = [it for group in after["today"]["groups"].values() for it in group]
        self.assertTrue(any(it["kind"] == "task" and it["job_state"] == "active"
                            and not it["job_archived"] for it in after_today))
        tl = [e for e in after["timeline"] if e["source"] == "job" and e["job_id"] == OLD]
        self.assertEqual(len(tl), 2)
        self.assertTrue(all(e["job_state"] == "active" and not e["job_archived"] for e in tl))
        art = after["artifacts"][0]
        self.assertEqual(art["job_state"], "active")
        self.assertFalse(art["job_archived"])
        self.assertEqual(art["job_status"], "已评估")
        self.assertEqual(after["stats"]["archived_artifacts"], 0)

        # 恢复后旧联系人可直接继续编辑
        updated = crm.update_item("contacts", contact["id"], {"notes": "恢复后编辑"})
        self.assertEqual(updated["linked_job_ids"], [OLD])

    def test_duplicate_active_and_trash_prefers_active_without_double_count(self):
        self.write_job(OLD, title="旧岗位", company="旧公司", status="已评估")
        self.add_artifact(OLD, "report", "md")
        crm.add_note("跟进入库", OLD)
        # 模拟「先复制回 active、trash 里还没清掉」的中间状态：两处都有
        (self.trash_jobs_dir / (OLD + ".json")).write_bytes(
            (self.jobs_dir / (OLD + ".json")).read_bytes())

        state = self.state()
        self.assertEqual([j["id"] for j in state["jobs"]], [OLD])
        self.assertEqual(state["archived_jobs"], [])
        self.assertEqual(state["stats"]["total_jobs"], 1)
        self.assertEqual(state["stats"]["archived_jobs"], 0)
        self.assertEqual(state["stats"]["by_status"]["已评估"], 1)
        self.assertEqual(state["job_refs"][OLD]["job_state"], "active")
        self.assertFalse(state["job_refs"][OLD]["archived"])
        job_tl = [e for e in state["timeline"]
                  if e["source"] == "job" and e["job_id"] == OLD]
        self.assertEqual(len(job_tl), 2)
        self.assertTrue(all(e["job_state"] == "active" for e in job_tl))
        self.assertEqual(len(state["artifacts"]), 1)
        self.assertEqual(state["artifacts"][0]["job_state"], "active")
        self.assertFalse(state["artifacts"][0]["job_archived"])
        self.assertEqual(state["stats"]["archived_artifacts"], 0)

    def test_corrupt_or_mismatched_trash_files_warn_and_are_ignored(self):
        self.write_job(ACTIVE, title="活跃岗位")
        (self.trash_jobs_dir / "job-badjson001.json").write_text("{bad", encoding="utf-8")
        (self.trash_jobs_dir / "job-mismatch01.json").write_text(
            json.dumps({"id": OTHER, "title": "冒名岗位"}, ensure_ascii=False), encoding="utf-8")
        (self.trash_jobs_dir / "Bad_Name.json").write_text("{}", encoding="utf-8")

        state = self.state()
        self.assertEqual([j["id"] for j in state["jobs"]], [ACTIVE])
        self.assertEqual(state["archived_jobs"], [])
        self.assertEqual(state["stats"]["archived_jobs"], 0)
        joined = "\n".join(state["warnings"])
        self.assertIn("无法解析", joined)
        self.assertIn("不一致", joined)
        self.assertNotIn("Bad_Name", joined)  # 与 jobkit_trash 一样静默跳过不安全文件名
        self.assertNotIn("job-mismatch01", state["job_refs"])
        self.assertNotIn("job-badjson001", state["job_refs"])
        self.assertNotIn(OTHER, state["job_refs"])
        self.assertEqual(state["artifacts"], [])

    def test_symlinked_trash_entry_is_ignored(self):
        self.write_job(OLD, title="正常旧岗位")
        self.trash_job(OLD)
        target = self.root / "outside.json"
        target.write_text(json.dumps({"id": "job-link000001", "title": "链接目标"}),
                          encoding="utf-8")
        link = self.trash_jobs_dir / "job-link000001.json"
        try:
            link.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest("当前文件系统不支持创建符号链接")
        state = self.state()
        self.assertEqual([j["id"] for j in state["archived_jobs"]], [OLD])
        self.assertNotIn("job-link000001", state["job_refs"])

    def test_symlinked_trash_jobs_dir_fails_closed(self):
        """data/trash/jobs 是指向根目录之外的符号链接：拒绝读取，不跟随外部目录。"""
        outside = self.root / "outside-jobs"
        outside.mkdir()
        outside_file = outside / "job-outside01.json"
        outside_file.write_text(json.dumps({"id": "job-outside01", "title": "外部岗位"},
                                           ensure_ascii=False), encoding="utf-8")
        self.trash_jobs_dir.rmdir()
        try:
            self.trash_jobs_dir.symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("当前文件系统不支持创建目录符号链接")

        with self.assertRaises(crm.CrmStoreError) as ctx:
            self.state()
        self.assertIn("回收站目录不合法", str(ctx.exception))
        self.assertNotIn("外部岗位", str(ctx.exception))
        payload = crm.api_get()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["http_status"], 500)
        self.assertIn("回收站目录不合法", payload["error"])
        # fail-closed：外部目录的文件既没被读入，也没被改动
        self.assertEqual([p.name for p in outside.iterdir()], ["job-outside01.json"])
        self.assertIn("外部岗位", outside_file.read_text(encoding="utf-8"))

    def test_symlinked_trash_meta_dir_fails_closed(self):
        """data/trash/meta 是指向根目录之外的符号链接：不读取外部文件冒充归档时间。"""
        self.write_job(OLD, title="旧岗位")
        self.trash_job(OLD)
        outside = self.root / "outside-meta"
        outside.mkdir()
        secret_at = "1999-01-01T00:00:00+08:00"
        (outside / (OLD + ".json")).write_text(json.dumps(
            {"id": OLD, "trashed_at": secret_at}), encoding="utf-8")
        meta_dir = self.trash_dir / "meta"
        try:
            meta_dir.symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("当前文件系统不支持创建目录符号链接")

        with self.assertRaises(crm.CrmStoreError) as ctx:
            self.state()
        self.assertIn("回收站目录不合法", str(ctx.exception))
        self.assertNotIn(secret_at, str(ctx.exception))
        payload = crm.api_get()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["http_status"], 500)
        self.assertNotIn(secret_at, json.dumps(payload, ensure_ascii=False))
        # 岗位本体仍在临时回收站里，没有被误删 / 移动
        self.assertTrue((self.trash_jobs_dir / (OLD + ".json")).is_file())

    def test_symlink_loop_in_trash_dir_fails_closed_as_store_error(self):
        """jobs 目录自指成符号链接环：解析异常必须变成 CrmStoreError（500 JSON），
        而不是让 RuntimeError 冒到路由层。"""
        self.trash_jobs_dir.rmdir()
        try:
            self.trash_jobs_dir.symlink_to(self.trash_jobs_dir)
        except (OSError, NotImplementedError):
            self.skipTest("当前文件系统不支持创建符号链接")

        with self.assertRaises(crm.CrmStoreError) as ctx:
            self.state()
        self.assertIn("回收站目录不合法", str(ctx.exception))
        payload = crm.api_get()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["http_status"], 500)
        self.assertIn("回收站目录不合法", payload["error"])

    def test_optional_trash_meta_supplies_archived_at_and_missing_meta_falls_back_to_mtime(self):
        self.write_job(OLD, title="旧岗位")
        self.trash_job(OLD)
        trash_file = self.trash_jobs_dir / (OLD + ".json")
        # 固定 mtime，便于断言确定性（本地时区、秒级，与 jobkit_trash 一致）
        fixed_ts = dt.datetime(2026, 12, 24, 9, 30, 0).timestamp()
        os.utime(trash_file, (fixed_ts, fixed_ts))
        expected_mtime = dt.datetime.fromtimestamp(
            trash_file.stat().st_mtime).astimezone().isoformat(timespec="seconds")

        # 没有 meta（合法：meta 只是可选快照）：照常列出，按岗位文件 mtime 回退
        state = self.state()
        self.assertEqual(state["archived_jobs"][0]["id"], OLD)
        self.assertEqual(state["archived_jobs"][0]["archived_at"], expected_mtime)

        # 岗位 JSON 里即使残留旧时间字段，meta 缺失时仍以文件 mtime 为准
        # （与 jobkit_trash._entry_from 的口径一致）
        raw = json.loads(trash_file.read_text(encoding="utf-8"))
        raw["trashed_at"] = "1999-01-01T00:00:00+08:00"
        raw["archived_at"] = "1998-01-01T00:00:00+08:00"
        trash_file.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        os.utime(trash_file, (fixed_ts, fixed_ts))
        self.assertEqual(self.state()["archived_jobs"][0]["archived_at"], expected_mtime)

        meta_dir = self.trash_dir / "meta"
        meta_dir.mkdir(parents=True, exist_ok=True)
        meta_path = meta_dir / (OLD + ".json")
        meta_path.write_text(json.dumps({
            "id": OLD, "trashed_at": "2026-12-25T08:00:00+08:00",
        }, ensure_ascii=False), encoding="utf-8")
        state = self.state()
        self.assertEqual(state["archived_jobs"][0]["archived_at"], "2026-12-25T08:00:00+08:00")

        # meta 损坏 / id 不符都不影响：状态仍以 trash/jobs 文件为准
        meta_path.write_text("{bad json", encoding="utf-8")
        self.assertEqual(self.state()["archived_jobs"][0]["archived_at"], expected_mtime)
        meta_path.write_text(json.dumps({"id": OTHER, "trashed_at": "2026-12-25T08:00:00+08:00"}),
                             encoding="utf-8")
        self.assertEqual(self.state()["archived_jobs"][0]["archived_at"], expected_mtime)


class MissingRefTests(CrmTrashTestBase):
    def test_lost_job_refs_degrade_to_missing_and_remain_safe(self):
        self.write_job(OLD, title="失联岗位")
        contact = crm.add_item("contacts", {"name": "旧联系人", "linked_job_ids": [OLD]})
        interview = crm.add_item("interviews", {
            "job_id": OLD, "round": "一面",
            "scheduled_at": _dt(self.now + dt.timedelta(days=1)),
        })
        task = crm.add_item("tasks", {
            "title": "旧任务", "job_id": OLD,
            "due_at": _dt(self.now + dt.timedelta(hours=1)),
        })
        doc = self.upload(OLD, filename="旧资料.txt")
        crm.add_note("失联跟进", OLD)
        # 备份恢复 / 手工清理后只剩 CRM 引用：岗位文件没了，也不在回收站
        (self.jobs_dir / (OLD + ".json")).unlink()

        state = self.state()
        self.assertEqual(state["jobs"], [])
        self.assertEqual(state["archived_jobs"], [])
        self.assertEqual(state["stats"]["archived_jobs"], 0)
        cview = state["contacts"][0]["linked_jobs"][0]
        self.assertEqual(cview["job_state"], "missing")
        self.assertFalse(cview["archived"])
        self.assertEqual(cview["title"], "")
        task_item = state["tasks"][0]
        self.assertEqual(task_item["job_state"], "missing")
        self.assertFalse(task_item["job_archived"])
        self.assertEqual(state["interviews"][0]["job_state"], "missing")
        self.assertFalse(state["interviews"][0]["job_archived"])
        self.assertEqual(state["documents"][0]["job_state"], "missing")
        act = [a for a in state["activities"] if a["text"] == "失联跟进"][0]
        self.assertEqual(act["job_state"], "missing")
        tl_note = [e for e in state["timeline"]
                   if e["source"] == "crm" and e["text"] == "失联跟进"][0]
        self.assertEqual(tl_note["job_state"], "missing")
        self.assertEqual(tl_note["job_title"], OLD)  # 没标题就退回 id，不编造

        # 仍然可维护：改备注 / 完成 / 改状态 / 记录联系 / 改资料备注
        edited = crm.update_item("contacts", contact["id"], {"notes": "失联后仍可编辑"})
        self.assertEqual(edited["linked_job_ids"], [OLD])
        self.assertEqual(edited["linked_jobs"][0]["job_state"], "missing")
        done = crm.toggle_task(task["id"])
        self.assertTrue(done["done"])
        self.assertEqual(done["job_id"], OLD)
        self.assertEqual(done["job_state"], "missing")
        moved = crm.update_item("interviews", interview["id"], {"status": "已面"})
        self.assertEqual(moved["status"], "已面")
        self.assertEqual(moved["job_id"], OLD)
        touched = crm.touch_contact(contact["id"], at="2026-12-26T09:30")
        self.assertEqual(touched["linked_job_ids"], [OLD])
        d = crm.update_item("documents", doc["id"], {"notes": "失联资料备注"})
        self.assertEqual(d["job_id"], OLD)
        self.assertEqual(d["job_state"], "missing")

        # 但不能新建 / 改挂指向失联岗位的关联
        with self.assertRaises(crm.CrmValidationError) as ctx:
            crm.add_item("tasks", {"title": "新任务", "job_id": OLD})
        self.assertIn("不存在或已删除", str(ctx.exception))
        self.assertNotIn("回收站", str(ctx.exception))
        with self.assertRaises(crm.CrmValidationError):
            crm.update_item("tasks", task["id"], {"job_id": GHOST})


class ApiTrashTests(CrmTrashTestBase):
    def test_api_rejects_trashed_link_and_allows_task_completion(self):
        self.write_job(ACTIVE, title="活跃岗位")
        self.write_job(OLD, title="旧岗位")
        task = crm.add_item("tasks", {
            "title": "旧岗位任务", "job_id": OLD,
            "due_at": _dt(self.now + dt.timedelta(hours=1)),
        })
        self.trash_job(OLD)

        bad = crm.api_post("tasks", {"title": "新任务", "job_id": OLD})
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["http_status"], 400)
        self.assertIn("回收站", bad["error"])

        good = crm.api_post("tasks/%s/toggle" % task["id"], {})
        self.assertTrue(good["ok"])
        self.assertEqual(good["item"]["job_id"], OLD)
        self.assertEqual(good["item"]["job_state"], "trashed")
        self.assertTrue(good["item"]["done"])

        state = crm.api_get()
        self.assertTrue(state["ok"])
        self.assertEqual([j["id"] for j in state["jobs"]], [ACTIVE])
        self.assertEqual([j["id"] for j in state["archived_jobs"]], [OLD])

    def test_api_reports_retained_stale_links_and_supports_explicit_remove(self):
        """旧 API 只提交活跃岗位列表（含 []）时不静默删旧关联，但明确返回；
        remove_linked_job_ids 仍可显式解除。"""
        self.write_job(ACTIVE, title="活跃岗位")
        self.write_job(OLD, title="旧岗位")
        contact = crm.add_item("contacts", {
            "name": "王经理", "linked_job_ids": [ACTIVE, OLD],
        })
        self.trash_job(OLD)

        # 旧表单提交「当前活跃岗位」列表：回收站里的旧关联被保留，但明确返回
        result = crm.api_post("contacts/%s" % contact["id"],
                              {"linked_job_ids": [ACTIVE]})
        self.assertTrue(result["ok"])
        self.assertEqual(result["item"]["linked_job_ids"], [ACTIVE, OLD])
        self.assertEqual(result["item"]["retained_stale_job_ids"], [OLD])
        self.assertEqual(result["retained_stale_job_ids"], [OLD])
        self.assertTrue(any("remove_linked_job_ids" in w for w in result["warnings"]))
        self.assertEqual(crm.load_store()["contacts"][0]["linked_job_ids"], [ACTIVE, OLD])

        # 更旧的调用方提交 linked_job_ids=[]：活跃关联按提交清空，但旧失效关联
        # 仍保留并提示，不静默误删
        cleared_by_old_api = crm.api_post("contacts/%s" % contact["id"],
                                          {"linked_job_ids": []})
        self.assertTrue(cleared_by_old_api["ok"])
        self.assertEqual(cleared_by_old_api["item"]["linked_job_ids"], [OLD])
        self.assertEqual(cleared_by_old_api["retained_stale_job_ids"], [OLD])
        self.assertTrue(cleared_by_old_api["warnings"])
        self.assertEqual(crm.load_store()["contacts"][0]["linked_job_ids"], [OLD])

        # 显式解除：API 返回不再提示，store 不再有失效关联
        removed = crm.api_post("contacts/%s" % contact["id"],
                               {"remove_linked_job_ids": [OLD]})
        self.assertTrue(removed["ok"])
        self.assertEqual(removed["item"]["linked_job_ids"], [])
        self.assertNotIn("retained_stale_job_ids", removed)
        self.assertNotIn("retained_stale_job_ids", removed["item"])
        self.assertNotIn("warnings", removed)
        self.assertEqual(crm.load_store()["contacts"][0]["linked_job_ids"], [])

        # 显式解除后，旧岗位（回收站）不能再作为「新关联」加回来（旧 API 也一样）
        again = crm.api_post("contacts", {
            "id": contact["id"], "name": "王经理", "linked_job_ids": [ACTIVE, OLD],
        })
        self.assertFalse(again["ok"])
        self.assertEqual(again["http_status"], 400)
        self.assertIn("回收站", again["error"])
        self.assertEqual(crm.load_store()["contacts"][0]["linked_job_ids"], [])

    def test_api_remove_link_that_turned_stale_after_contact_form_open(self):
        """UI 场景对应的 API 约定：打开表单时还活跃、保存前才被回收的岗位，
        用户取消勾选后带 remove_linked_job_ids 提交，必须真的解除而保留其它旧关联。"""
        self.write_job(ACTIVE, title="活跃岗位")
        self.write_job(OLD, title="旧岗位")
        contact = crm.add_item("contacts", {
            "name": "王经理", "linked_job_ids": [ACTIVE, OLD],
        })
        self.trash_job(OLD)  # 打开表单时 OLD 已在回收站（stale 勾选）
        self.trash_job(ACTIVE)  # 表单已打开、保存前 ACTIVE 才被回收；用户取消勾选它
        result = crm.api_post("contacts/%s" % contact["id"], {
            "name": "王经理", "linked_job_ids": [OLD], "remove_linked_job_ids": [ACTIVE],
        })
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["item"]["linked_job_ids"], [OLD])
        self.assertEqual(result["item"]["retained_stale_job_ids"], [OLD])
        self.assertEqual(crm.load_store()["contacts"][0]["linked_job_ids"], [OLD])


class TrashConcurrencyTests(CrmTrashTestBase):
    """CRM 的校验/保存与 jobkit_trash 的真实 trash_job 共用同一把锁。"""

    def test_contact_update_and_trash_are_serialized(self):
        self.write_job(ACTIVE, title="活跃岗位")
        contact = crm.add_item("contacts", {"name": "王经理", "linked_job_ids": []})
        original_save = crm._save_store
        entered = threading.Event()
        saved_at = []
        errors = []

        def slow_save(store):
            entered.set()
            time.sleep(0.25)
            result = original_save(store)
            saved_at.append(time.monotonic())
            return result

        def updater():
            try:
                crm.update_item("contacts", contact["id"], {"linked_job_ids": [ACTIVE]})
            except Exception as exc:  # noqa: BLE001
                errors.append(("update", repr(exc)))

        trash_at = []

        def trasher():
            try:
                jtrash.trash_job(ACTIVE, jobs_dir=self.jobs_dir, trash_dir=self.trash_dir)
            except Exception as exc:  # noqa: BLE001
                errors.append(("trash", repr(exc)))
            else:
                trash_at.append(time.monotonic())

        with mock.patch.object(crm, "_save_store", slow_save):
            up = threading.Thread(target=updater)
            up.start()
            self.assertTrue(entered.wait(3), "更新没有进入保存阶段")
            tr = threading.Thread(target=trasher)
            tr.start()
            up.join(5)
            tr.join(5)
        self.assertFalse(up.is_alive())
        self.assertFalse(tr.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(saved_at), 1)
        self.assertEqual(len(trash_at), 1)
        # 回收必须等「校验 + 保存」完成之后才发生；不能在慢保存期间插入
        self.assertLess(saved_at[0], trash_at[0])
        state = crm.crm_state(now=self.now)
        self.assertEqual([j["id"] for j in state["jobs"]], [])
        self.assertEqual([j["id"] for j in state["archived_jobs"]], [ACTIVE])
        self.assertEqual(state["contacts"][0]["linked_job_ids"], [ACTIVE])
        self.assertEqual(state["contacts"][0]["linked_jobs"][0]["job_state"], "trashed")

    def test_upload_validation_write_and_trash_are_serialized(self):
        self.write_job(ACTIVE, title="活跃岗位")
        original_write = crm._write_file_atomic
        original_save = crm._save_store
        entered = threading.Event()
        saved_at = []
        errors = []

        def slow_write(path, content):
            entered.set()
            time.sleep(0.25)
            return original_write(path, content)

        def mark_save(store):
            result = original_save(store)
            saved_at.append(time.monotonic())
            return result

        def uploader():
            try:
                crm.upload_document({
                    "filename": "race.txt", "content_base64": _b64(b"race content"),
                    "category": "其他", "job_id": ACTIVE,
                })
            except Exception as exc:  # noqa: BLE001
                errors.append(("upload", repr(exc)))

        trash_at = []

        def trasher():
            try:
                jtrash.trash_job(ACTIVE, jobs_dir=self.jobs_dir, trash_dir=self.trash_dir)
            except Exception as exc:  # noqa: BLE001
                errors.append(("trash", repr(exc)))
            else:
                trash_at.append(time.monotonic())

        with mock.patch.object(crm, "_write_file_atomic", slow_write), \
                mock.patch.object(crm, "_save_store", mark_save):
            up = threading.Thread(target=uploader)
            up.start()
            self.assertTrue(entered.wait(3), "上传没有进入写盘阶段")
            tr = threading.Thread(target=trasher)
            tr.start()
            up.join(5)
            tr.join(5)
        self.assertFalse(up.is_alive())
        self.assertFalse(tr.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(saved_at), 1)
        self.assertEqual(len(trash_at), 1)
        # 资料写盘 + store 保存完成后，岗位才被移入回收站（旧关联保留）
        self.assertLess(saved_at[0], trash_at[0])
        state = crm.crm_state(now=self.now)
        self.assertEqual(state["jobs"], [])
        self.assertEqual([d["job_id"] for d in state["documents"]], [ACTIVE])
        self.assertEqual(state["documents"][0]["job_state"], "trashed")
        files = [p for p in (self.data_dir / "files").iterdir() if not p.name.startswith(".")]
        self.assertEqual(len(files), 1)


class ReadJobFallbackSafetyTests(CrmTrashTestBase):
    """_read_job 只用于展示标题 / 活动事件，回退到回收站时也必须拒绝叶子
    symlink 与 id 不一致的叶文件，不能把外部标题写进 CRM。"""

    def _activity_texts(self):
        return [a.get("text", "") for a in crm.crm_state(now=self.now)["activities"]]

    def _outside_job_file(self, title):
        outside = self.root / "outside-job.json"
        outside.write_text(
            json.dumps({"id": OLD, "title": title}, ensure_ascii=False), encoding="utf-8",
        )
        return outside

    def test_read_job_refuses_trash_leaf_symlink(self):
        self.write_job(OLD, title="正常旧岗位")
        iv = crm.add_item("interviews", {"job_id": OLD, "round": "一面"})
        self.trash_job(OLD)
        outside = self._outside_job_file("外部机密标题LEAK")
        link = self.trash_jobs_dir / (OLD + ".json")
        link.unlink()
        try:
            link.symlink_to(outside)
        except OSError as exc:  # pragma: no cover - 少数文件系统不支持
            self.skipTest("当前文件系统不支持 symlink：%s" % exc)
        self.assertTrue(link.is_symlink())
        self.assertIsNone(crm._read_job(OLD), "回收站叶子 symlink 不得被跟随读取")
        self.assertEqual(crm._job_title(OLD), OLD, "被拒绝的外部标题不能顶替岗位 id")
        before = crm.crm_state(now=self.now)
        self.assertNotIn("外部机密标题LEAK", json.dumps(before, ensure_ascii=False))

        # 旧面试仍可编辑写备注，活动标题回退成岗位 id，而不是外部标题
        crm.update_item("interviews", iv["id"], {"notes": "补充：电话沟通"})
        after = crm.crm_state(now=self.now)
        self.assertNotIn("外部机密标题LEAK", json.dumps(after, ensure_ascii=False))
        store_file = (self.data_dir / "store.json").read_text(encoding="utf-8")
        self.assertNotIn("外部机密标题LEAK", store_file)
        texts = [a.get("text", "") for a in after["activities"]]
        self.assertIn("新增面试：一面 · 正常旧岗位", texts)
        self.assertIn("更新面试：一面 · " + OLD, texts)
        # 活动 / 时间线里仍保留旧岗位 id，不丢关联
        self.assertIn(OLD, json.dumps(after["timeline"], ensure_ascii=False))
        self.assertEqual(after["interviews"][0]["job_id"], OLD)

    def test_read_job_refuses_mismatched_id_in_trash(self):
        self.write_job(OLD, title="正常旧岗位")
        iv = crm.add_item("interviews", {"job_id": OLD, "round": "一面"})
        self.trash_job(OLD)
        path = self.trash_jobs_dir / (OLD + ".json")
        path.write_text(
            json.dumps({"id": OTHER, "title": "冒名外部标题MISMATCH"}, ensure_ascii=False),
            encoding="utf-8",
        )
        self.assertIsNone(crm._read_job(OLD), "文件内 id 与请求 jid 不一致时不得当作该岗位读取")
        self.assertEqual(crm._job_title(OLD), OLD)
        crm.update_item("interviews", iv["id"], {"notes": "补充"})
        after = crm.crm_state(now=self.now)
        self.assertNotIn("冒名外部标题MISMATCH", json.dumps(after, ensure_ascii=False))
        self.assertNotIn(
            "冒名外部标题MISMATCH",
            (self.data_dir / "store.json").read_text(encoding="utf-8"),
        )
        self.assertIn("更新面试：一面 · " + OLD, self._activity_texts())

    def test_read_job_allows_missing_id_in_trash_and_backfills_jid(self):
        self.write_job(OLD, title="正常旧岗位")
        self.trash_job(OLD)
        path = self.trash_jobs_dir / (OLD + ".json")
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw.pop("id", None)
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        got = crm._read_job(OLD)
        self.assertIsInstance(got, dict)
        self.assertEqual(got.get("id"), OLD)
        self.assertEqual(got.get("title"), "正常旧岗位")

    def test_read_job_refuses_mismatched_id_in_active_dir(self):
        self.write_job(ACTIVE, title="活跃岗位")
        path = self.jobs_dir / (ACTIVE + ".json")
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["id"] = OTHER
        raw["title"] = "活跃冒名外部标题"
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        self.assertIsNone(crm._read_job(ACTIVE))
        self.assertEqual(crm._job_title(ACTIVE), ACTIVE)

    def test_read_job_refuses_active_leaf_symlink(self):
        outside = self.root / "outside-active-job.json"
        outside.write_text(
            json.dumps({"id": ACTIVE, "title": "活跃外部标题LEAK"}, ensure_ascii=False),
            encoding="utf-8",
        )
        link = self.jobs_dir / (ACTIVE + ".json")
        try:
            link.symlink_to(outside)
        except OSError as exc:  # pragma: no cover
            self.skipTest("当前文件系统不支持 symlink：%s" % exc)
        self.assertIsNone(crm._read_job(ACTIVE))
        self.assertEqual(crm._job_title(ACTIVE), ACTIVE)


class ActiveJobsLoaderSafetyTests(CrmTrashTestBase):
    """task-26：crm_state 不能经由活跃岗位叶子 symlink / 冒名 id 吐外部内容。"""

    EVIL = "job-evil0001"

    def _swap_active_file_for_symlink(self, jid, payload):
        outside = self.root / ("outside-%s.json" % jid)
        outside.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        link = self.jobs_dir / (jid + ".json")
        if link.exists() or link.is_symlink():
            link.unlink()
        try:
            link.symlink_to(outside)
        except OSError as exc:  # pragma: no cover - 平台不支持 symlink
            self.skipTest("当前文件系统不支持 symlink：%s" % exc)
        return outside

    def _seed_active_refs(self, jid):
        contact = crm.add_item("contacts", {
            "name": "王经理", "company": "正常旧公司", "linked_job_ids": [ACTIVE, jid],
        })
        interview = crm.add_item("interviews", {
            "job_id": jid, "round": "一面",
            "scheduled_at": _dt(self.now + dt.timedelta(days=2)),
        })
        task = crm.add_item("tasks", {
            "title": "跟进旧岗位", "job_id": jid,
            "due_at": _dt(self.now + dt.timedelta(hours=1)),
        })
        doc = self.upload(jid, filename="旧岗位资料.txt", content=b"hello")
        self.add_artifact(jid, "report", "md", "# 旧岗位评估报告\n")
        crm.add_note("旧岗位联系记录", jid)
        return {"contact": contact, "interview": interview, "task": task, "doc": doc}

    def test_active_leaf_symlink_is_skipped_across_crm_state(self):
        self.write_job(ACTIVE, title="活跃岗位", company="活跃公司", status="已投递")
        self.write_job(self.EVIL, title="正常旧岗位", company="正常旧公司", status="已投递")
        ids = self._seed_active_refs(self.EVIL)
        self._swap_active_file_for_symlink(self.EVIL, {
            "id": self.EVIL,
            "title": "外部机密标题LEAK",
            "company": "外部公司LEAK",
            "status": "已投递",
            "notes": "外部岗位备注LEAK",
            "events": [{"at": "2026-12-20T10:00:00+08:00", "text": "外部事件LEAK"}],
        })

        # 底层加载：只读普通文件，symlink 被跳过且带 warning；_read_job 同样拒绝。
        jobs, raw_warnings = crm._load_jobs_raw()
        self.assertEqual([j["id"] for j in jobs], [ACTIVE])
        self.assertTrue(any("符号链接" in w and (self.EVIL + ".json") in w
                            for w in raw_warnings), raw_warnings)
        self.assertIsNone(crm._read_job(self.EVIL))

        state = self.state()
        blob = json.dumps(state, ensure_ascii=False)
        for secret in ("外部机密标题LEAK", "外部公司LEAK", "外部事件LEAK", "外部岗位备注LEAK"):
            self.assertNotIn(secret, blob)

        # jobs / job_refs / archived_jobs / stats 不把外部文件当活跃岗位。
        self.assertEqual([j["id"] for j in state["jobs"]], [ACTIVE])
        self.assertEqual(state["archived_jobs"], [])
        self.assertNotIn(self.EVIL, state["job_refs"])
        self.assertEqual(state["stats"]["total_jobs"], 1)
        self.assertEqual(sum(state["stats"]["by_status"].values()), 1)
        self.assertTrue(any("符号链接" in w and (self.EVIL + ".json") in w
                            for w in state["warnings"]), state["warnings"])

        # 旧联系人关联保留，但明确标 missing；没有外部标题/公司被顶替进来。
        contact = next(c for c in state["contacts"] if c["id"] == ids["contact"]["id"])
        self.assertEqual(contact["linked_job_ids"], [ACTIVE, self.EVIL])
        views = {v["id"]: v for v in contact["linked_jobs"]}
        self.assertEqual(views[ACTIVE]["job_state"], "active")
        self.assertEqual(views[self.EVIL]["job_state"], "missing")
        self.assertEqual(views[self.EVIL]["title"], "")
        self.assertEqual(views[self.EVIL]["company"], "")

        # 面试 / 任务 / 文档记录不丢，job_id 不变，只是降级为 missing。
        interview = next(i for i in state["interviews"] if i["id"] == ids["interview"]["id"])
        self.assertEqual(interview["job_id"], self.EVIL)
        self.assertEqual(interview["job_state"], "missing")
        self.assertEqual(interview["job_title"], "")
        task = next(t for t in state["tasks"] if t["id"] == ids["task"]["id"])
        self.assertEqual(task["job_id"], self.EVIL)
        self.assertEqual(task["job_state"], "missing")
        self.assertEqual(task["job_title"], "")
        doc = next(d for d in state["documents"] if d["id"] == ids["doc"]["id"])
        self.assertEqual(doc["job_id"], self.EVIL)
        self.assertEqual(doc["job_state"], "missing")
        self.assertEqual(doc["job_title"], "")
        # 今日面板同样只按 missing 展示旧任务 / 旧面试，不带外部岗位标题。
        today_items = [it for group in state["today"]["groups"].values()
                       for it in group if it.get("job_id") == self.EVIL]
        self.assertTrue(today_items)
        for item in today_items:
            self.assertEqual(item["job_state"], "missing")
            self.assertEqual(item["job_title"], "")
        # 外部 symlink 岗位的产物文件不会被扫进 artifacts。
        self.assertTrue(all(a.get("job_id") != self.EVIL for a in state["artifacts"]))

        # timeline 的旧活动仍在，但岗位标题/状态只能回退到 jid + missing，
        # 不能出现外部 job 的标题或外部 events。
        evil_entries = [e for e in state["timeline"] if e.get("job_id") == self.EVIL]
        self.assertTrue(evil_entries)
        for entry in evil_entries:
            self.assertEqual(entry["job_state"], "missing")
            self.assertEqual(entry["job_title"], self.EVIL)
            self.assertEqual(entry["job_company"], "")
            self.assertNotEqual(entry["kind"], "job")

        # 旧记录仍可维护、旧失效关联默认保留（数据不静默丢失）。
        updated = crm.update_item("tasks", ids["task"]["id"], {"done": True})
        self.assertTrue(updated["done"])
        self.assertEqual(updated["job_id"], self.EVIL)
        kept = crm.update_item("contacts", ids["contact"]["id"], {"notes": "改了备注"})
        self.assertEqual(kept["linked_job_ids"], [ACTIVE, self.EVIL])

    def test_active_file_with_mismatched_id_is_not_trusted(self):
        self.write_job(ACTIVE, title="活跃岗位", company="活跃公司", status="已投递")
        self.write_job(self.EVIL, title="正常旧岗位", company="正常旧公司", status="已投递")
        task = crm.add_item("tasks", {"title": "跟进旧岗位", "job_id": self.EVIL})
        path = self.jobs_dir / (self.EVIL + ".json")
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["id"] = OTHER
        raw["title"] = "冒名外部标题MISMATCH"
        raw["company"] = "冒名外部公司MISMATCH"
        raw["events"] = [{"at": "2026-12-20T10:00:00+08:00", "text": "冒名外部事件MISMATCH"}]
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

        state = self.state()
        blob = json.dumps(state, ensure_ascii=False)
        for secret in ("冒名外部标题MISMATCH", "冒名外部公司MISMATCH", "冒名外部事件MISMATCH"):
            self.assertNotIn(secret, blob)
        self.assertEqual([j["id"] for j in state["jobs"]], [ACTIVE])
        self.assertNotIn(self.EVIL, state["job_refs"])
        self.assertNotIn(OTHER, state["job_refs"])
        self.assertEqual(state["archived_jobs"], [])
        self.assertEqual(state["stats"]["total_jobs"], 1)
        self.assertTrue(any("不一致" in w and (self.EVIL + ".json") in w
                            for w in state["warnings"]), state["warnings"])

        # 旧任务保留并降级 missing；被跳过的 id 不能被当作活跃岗位新关联。
        view = next(t for t in state["tasks"] if t["id"] == task["id"])
        self.assertEqual(view["job_id"], self.EVIL)
        self.assertEqual(view["job_state"], "missing")
        self.assertEqual(view["job_title"], "")
        self.assertNotIn(self.EVIL, crm._known_job_ids())
        self.assertNotIn(OTHER, crm._known_job_ids())
        with self.assertRaises(crm.CrmValidationError) as ctx:
            crm.add_item("interviews", {"job_id": self.EVIL, "round": "一面"})
        self.assertIn("不存在", str(ctx.exception))

    def test_valid_and_legacy_active_jobs_still_load(self):
        """正常旧数据兼容：合法岗位照常读取；缺 id 的旧文件按文件名补 id。"""
        self.write_job(ACTIVE, title="活跃岗位", company="活跃公司")
        legacy = "job-legacy01"
        (self.jobs_dir / (legacy + ".json")).write_text(
            json.dumps({"title": "无 id 旧岗位", "company": "旧公司", "status": "已评估"},
                       ensure_ascii=False),
            encoding="utf-8",
        )
        jobs, warnings = crm._load_jobs_raw()
        self.assertEqual({j["id"] for j in jobs}, {ACTIVE, legacy})
        self.assertEqual(warnings, [])
        self.assertEqual(next(j for j in jobs if j["id"] == legacy)["title"], "无 id 旧岗位")

        state = self.state()
        self.assertEqual({j["id"] for j in state["jobs"]}, {ACTIVE, legacy})
        self.assertIn(legacy, state["job_refs"])
        self.assertEqual(state["job_refs"][legacy]["job_state"], "active")
        self.assertEqual(state["stats"]["total_jobs"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
