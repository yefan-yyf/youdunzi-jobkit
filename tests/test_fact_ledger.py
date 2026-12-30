# -*- coding: utf-8 -*-
"""jobkit_fact_ledger 单测：只用标准库，全部在临时目录里跑，不碰真实 data/ 与 profile/。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_fact_ledger as fl  # noqa: E402


FACTS = """# 事实底稿

## 基本信息
- 姓名：测试员
- 现居上海
- 没导入主简历时不要编，先问本人。

## 工作经历

### 2020.01–2023.06 测试电商｜运营主管
- 负责抖音店铺运营，带领 3 人团队。月 GMV 100 万，ROI 3.5。
- 负责抖音店铺运营，带领 3 人团队。月 GMV 100 万，ROI 3.5。
- 2022.03 起负责投放，月度消耗 20 万。

## 没有确认的数字（只能在必要时口头，且需说明未确认）
- 传闻年 GMV 2000 万。

## 业务判断（面试口径，不写进简历）
- 保本 ROI = 1 ÷ 毛利率
- 薪资口径（不写进简历）：可接受 20K。
"""

RESUME = """# 测试员

## 核心优势
- 8 年抖音电商经验，操盘品牌官旗 0→1。

## 工作经历

### 2020.01–2023.06 测试电商｜运营主管
- 负责抖音店铺运营，带领 3 人团队。月 GMV 100 万，ROI 3.5。
- 年 GMV 3000 万，带领 50 人团队，ROI 18。
- 单场直播 GMV 120 万。
"""


class FactLedgerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp
        self.root = Path(tmp.name)
        self.profile = self.root / "profile"
        self.data = self.root / "data"
        self.library = self.profile / "resume_library"
        self.library.mkdir(parents=True)
        (self.profile / "事实底稿.md").write_text(FACTS, encoding="utf-8")
        (self.library / "index.json").write_text(
            json.dumps({"active_id": "r1"}, ensure_ascii=False), encoding="utf-8"
        )
        (self.library / "r1.json").write_text(
            json.dumps({"name": "测试底稿", "online_md": RESUME}, ensure_ascii=False),
            encoding="utf-8",
        )
        self.orig_paths = (fl.PROFILE_DIR, fl.DATA_DIR, fl.LEDGER_PATH)

        def restore():
            fl.PROFILE_DIR, fl.DATA_DIR, fl.LEDGER_PATH = self.orig_paths

        self.addCleanup(restore)
        fl.PROFILE_DIR = self.profile
        fl.DATA_DIR = self.data
        fl.LEDGER_PATH = self.data / "fact_ledger.json"

    # -- 小工具 ---------------------------------------------------------

    def _write_facts(self, text):
        (self.profile / "事实底稿.md").write_text(text, encoding="utf-8")

    def _write_resume(self, text):
        path = self.library / "r1.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["online_md"] = text
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def _fact(self, fragment):
        state = fl.ledger_state()
        hits = [f for f in state["facts"] if fragment in (f.get("text") or "")]
        self.assertEqual(len(hits), 1, "期望只找到一条包含 %r 的事实，实际 %d 条" % (fragment, len(hits)))
        return hits[0]

    def _source(self, state, key):
        return next(s for s in state["sources"] if s.get("key") == key)

    def _assert_location_consistent(self, state, facts_text, resume_text):
        docs = {
            fl.FACTS_DOCUMENT: facts_text,
            fl.RESUME_DOCUMENT: resume_text,
        }
        for f in state["facts"]:
            text = docs[f["source_document"]]
            lines = text.splitlines()
            self.assertTrue(1 <= f["source_line"] <= len(lines))
            self.assertEqual(f["line_text"], lines[f["source_line"] - 1].strip())
            self.assertIn(f["text"], f["original"])
            self.assertEqual(
                f["line_text"][f["char_start"]:f["char_end"]].strip(),
                f["original"],
                "定位切片应与 original 一致：%r" % f["text"],
            )
            sha = fl._sha256(text)
            self.assertEqual(f["source_sha256"], sha)
            self.assertEqual(f["source_fingerprint"], sha[:16])
            self.assertTrue(f["id"])
            self.assertTrue(f["locator"].startswith(f["source_document"] + ":"))

    def _assert_source_files_untouched(self, before):
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data, "源文档不应被改写：%s" % path)

    # -- 1. 解析、去重、原文定位 ------------------------------------------

    def test_sync_parses_dedupes_and_locates_every_fact(self):
        state = fl.sync_ledger()

        self.assertTrue(state["changed"])
        self.assertTrue(state["initialized"])
        self.assertFalse(state["needs_sync"])
        self.assertTrue(fl.LEDGER_PATH.is_file())
        self.assertEqual(fl.LEDGER_PATH.parent, self.data)
        self.assertEqual(
            state["stats"],
            {
                "total": 19,
                "usable": 18,
                "usable_resume": 16,
                "confirmed": 0,
                "confirmed_total": 0,
                "unconfirmed_usable": 18,
                "blocked": 1,
                "not_for_resume": 2,
                "progress_pct": 0.0,
            },
        )

        facts = state["facts"]
        self.assertEqual(len(facts), 19)
        self.assertEqual(len({f["id"] for f in facts}), 19)
        self.assertEqual(len({f["text"] for f in facts}), 19)
        for f in facts:
            for key in (
                "id", "text", "category", "source_document", "source_line", "source_section",
                "locator", "original", "line_text", "source_fingerprint", "source_sha256",
                "status", "sources", "usable", "resume_allowed",
            ):
                self.assertIn(key, f)
            self.assertEqual(f["status"], "source")
        self.assertEqual({s["key"] for s in state["sources"]}, {"facts", "resume"})
        self.assertFalse(state["needs_sync"])

        # 每条的原文偏移、来源路径与指纹都与源文件一致。
        self._assert_location_consistent(state, FACTS, RESUME)

        # 重复条目只留一条，两个来源行都在；合并进来的当前简历来源也在。
        merged = self._fact("负责抖音店铺运营")
        fact_lines = [
            i for i, line in enumerate(FACTS.splitlines(), 1) if "负责抖音店铺运营" in line
        ]
        self.assertEqual(len(fact_lines), 2)
        source_lines = sorted(
            s["line"] for s in merged["sources"] if s.get("doc_key") == "facts"
        )
        self.assertEqual(source_lines, fact_lines)
        resume_lines = [
            i for i, line in enumerate(RESUME.splitlines(), 1) if "负责抖音店铺运营" in line
        ]
        self.assertEqual(
            [s["line"] for s in merged["sources"] if s.get("doc_key") == "resume"],
            resume_lines,
        )
        self.assertEqual(merged["source_document"], fl.FACTS_DOCUMENT)
        self.assertEqual(merged["source_line"], fact_lines[0])
        self.assertGreaterEqual(len(merged["sources"]), 3)

        # 每个条目只有一行重复？逐条检查 sources 里同一定位不会出现两次。
        for f in facts:
            sigs = [
                (s.get("doc_key"), s.get("line"), s.get("char_start"), s.get("char_end"))
                for s in f["sources"]
            ]
            self.assertEqual(len(sigs), len(set(sigs)))

        # 写作提示不是候选人的事实。
        self.assertFalse(any("不要编" in f["text"] for f in facts))
        # 未确认区和「不写进简历」的标注被保留。
        rumor = self._fact("传闻年 GMV 2000 万")
        self.assertFalse(rumor["usable"])
        self.assertFalse(rumor["resume_allowed"])
        self.assertEqual(rumor["category"], "未确认清单")
        judgment = self._fact("保本 ROI")
        self.assertTrue(judgment["usable"])
        self.assertFalse(judgment["resume_allowed"])
        salary = self._fact("薪资口径")
        self.assertFalse(salary["resume_allowed"])
        # 只在当前在线简历出现的条目：来源文档是当前在线简历。
        only_resume = self._fact("8 年抖音电商经验")
        self.assertEqual(only_resume["source_document"], fl.RESUME_DOCUMENT)
        self.assertEqual(only_resume["category"], "核心优势")
        # 原来的 Markdown 标题行也要保留一段可定位的原文。
        heading = self._fact("2020.01–2023.06 测试电商")
        self.assertEqual(heading["kind"], "heading")
        self.assertEqual(heading["original"], heading["text"])

    # -- 2. 本人确认 / 取消与持久化 ---------------------------------------

    def test_confirmation_note_and_cancel_persist_without_touching_sources(self):
        fl.sync_ledger()
        target = self._fact("传闻年 GMV 2000 万")
        fact_id = target["id"]
        facts_path = self.profile / "事实底稿.md"
        index_path = self.library / "index.json"
        resume_path = self.library / "r1.json"
        before = {
            facts_path: facts_path.read_bytes(),
            index_path: index_path.read_bytes(),
            resume_path: resume_path.read_bytes(),
        }

        # 确认前，未确认区的数字不能当依据。
        before_check = fl.check_text("传闻年 GMV 2000 万。")
        self.assertEqual(before_check["summary"]["unverified"], 1)
        self.assertEqual(before_check["summary"]["supported"], 0)

        state = fl.confirm_fact(fact_id, True, "本人确认")
        self.assertTrue(state["changed"])
        fact = state["fact"]
        self.assertEqual(fact["id"], fact_id)
        self.assertEqual(fact["status"], "confirmed")
        self.assertTrue(fact["confirmed"])
        self.assertTrue(fact["effective_usable"])
        self.assertEqual(fact["note"], "本人确认")
        self.assertTrue(fact["confirmed_at"])
        self.assertEqual(
            (state["stats"]["usable"], state["stats"]["usable_resume"],
             state["stats"]["confirmed"], state["stats"]["blocked"],
             state["stats"]["not_for_resume"], state["stats"]["progress_pct"]),
            (19, 17, 1, 0, 2, 5.3),
        )

        # 确认让这条从「未确认清单」变成可用依据；源文件仍一字未动。
        after_check = fl.check_text("传闻年 GMV 2000 万。")
        self.assertEqual(after_check["summary"]["supported"], 1)
        self.assertEqual(after_check["summary"]["unverified"], 0)
        self.assertEqual(
            after_check["supported"][0]["evidence"][0]["source_document"], fl.FACTS_DOCUMENT
        )
        self._assert_source_files_untouched(before)

        # 只改备注，不改变确认状态。
        state = fl.confirm_fact(fact_id, note="已和本人核对过口径")
        self.assertEqual(state["fact"]["status"], "confirmed")
        self.assertTrue(state["fact"]["effective_usable"])
        self.assertEqual(state["fact"]["note"], "已和本人核对过口径")

        # 落盘了确认状态和备注，且读回来还在。
        on_disk = json.loads(fl.LEDGER_PATH.read_text(encoding="utf-8"))
        disk_fact = next(f for f in on_disk["facts"] if f["id"] == fact_id)
        self.assertEqual(disk_fact["status"], "confirmed")
        self.assertTrue(disk_fact["confirmed"])
        self.assertEqual(disk_fact["note"], "已和本人核对过口径")
        self.assertTrue(on_disk["confirmations"][fact_id]["confirmed"])
        self.assertEqual(on_disk["notes"][fact_id], "已和本人核对过口径")
        reread = fl.ledger_state()
        reread_fact = next(f for f in reread["facts"] if f["id"] == fact_id)
        self.assertEqual(reread_fact["status"], "confirmed")
        self.assertTrue(reread_fact["effective_usable"])
        self.assertEqual(reread_fact["note"], "已和本人核对过口径")

        # 源文档没变时再同步：不应重写账本，也不应丢确认/备注。
        raw_before = fl.LEDGER_PATH.read_bytes()
        again = fl.sync_ledger()
        self.assertFalse(again["changed"])
        self.assertEqual(fl.LEDGER_PATH.read_bytes(), raw_before)
        still = next(f for f in again["facts"] if f["id"] == fact_id)
        self.assertEqual(still["status"], "confirmed")
        self.assertEqual(still["note"], "已和本人核对过口径")

        # 取消确认：只回到「原文 / 未确认」状态，备注保留，源文档不变。
        state = fl.confirm_fact(fact_id, False)
        self.assertFalse(state["fact"]["confirmed"])
        self.assertEqual(state["fact"]["status"], "source")
        self.assertFalse(state["fact"]["effective_usable"])
        self.assertEqual(state["fact"]["note"], "已和本人核对过口径")
        self.assertEqual(
            (state["stats"]["usable"], state["stats"]["usable_resume"],
             state["stats"]["confirmed"], state["stats"]["blocked"]),
            (18, 16, 0, 1),
        )
        canceled_check = fl.check_text("传闻年 GMV 2000 万。")
        self.assertEqual(canceled_check["summary"]["unverified"], 1)
        self.assertEqual(canceled_check["summary"]["supported"], 0)
        self._assert_source_files_untouched(before)

        with self.assertRaises(fl.FactLedgerError) as ctx:
            fl.confirm_fact("f-does-not-exist", True)
        self.assertEqual(ctx.exception.status, 404)
        with self.assertRaises(fl.FactLedgerError):
            fl.confirm_fact(fact_id, True, "长" * (fl.MAX_NOTE_CHARS + 1))

    # -- 3. 数字 / 措辞核对 ----------------------------------------------

    def test_check_text_finds_supported_numbers_and_flags_missing_ones(self):
        fl.sync_ledger()
        before = fl.LEDGER_PATH.read_bytes()

        good = fl.check_text("月 GMV 100 万，ROI 3.5，带领 3 人团队。")
        self.assertEqual(good["summary"], {
            "supported": 3, "partial": 0, "resume_only": 0,
            "unverified": 0, "unsupported": 0, "total": 3,
        })
        self.assertEqual([c["text"] for c in good["claims"]], ["月 GMV 100 万", "ROI 3.5", "带领 3 人团队"])
        for claim in good["claims"]:
            self.assertEqual(claim["status"], "supported")
            self.assertEqual(claim["evidence"][0]["source_document"], fl.FACTS_DOCUMENT)
            self.assertTrue(claim["evidence"][0]["fact_id"])
            self.assertTrue(claim["evidence"][0]["original"])

        bad = fl.check_text("年 GMV 9999 万，带领 77 人团队，ROI 88。")
        self.assertEqual(bad["summary"], {
            "supported": 0, "partial": 0, "resume_only": 0,
            "unverified": 0, "unsupported": 3, "total": 3,
        })
        self.assertEqual(len(bad["unsupported"]), 3)
        self.assertEqual([c["status"] for c in bad["claims"]], ["unsupported"] * 3)
        joined = " ".join(c["text"] for c in bad["claims"])
        for number in ("9999", "77", "88"):
            self.assertIn(number, joined)
        for claim in bad["claims"]:
            self.assertTrue(claim["hard_items"])
            missing = [h for h in claim["hard_items"] if h["level"] == "missing"]
            self.assertTrue(missing)
            self.assertTrue(any(number in missing[0]["label"] for number in ("9999", "77", "88")))
            # 即便同一句的通用专名（GMV / ROI）能在底稿找到，没依据的数字仍然单独标为未找到。
            self.assertFalse(
                any(any(n in str(e.get("match") or "") for n in ("9999", "77", "88"))
                    for e in claim["evidence"])
            )
            self.assertIn("未找到" if "未找到" in claim["reason"] else "没找到", claim["reason"])
            self.assertIn("不代表造假", claim["reason"])
            self.assertNotIn("已证明", claim["reason"])
        self.assertIn("未找到", bad["note"])
        self.assertIn("不是语义证明", bad["note"])

        # 没有可核对数字、措辞也核不出的，只能是「无法判断」，不能说 supported。
        vague = fl.check_text("精通跨境电商独立站操盘。")
        self.assertEqual(vague["summary"]["unverified"], 1)
        self.assertEqual(vague["summary"]["supported"], 0)
        self.assertEqual(vague["claims"][0]["status"], "unverified")
        self.assertIn("请本人核对", vague["claims"][0]["reason"])

        # 只出现在当前在线简历的数字：标 resume_only，不冒称事实底稿支持，也不说造假。
        resume_flag = fl.check_text("年 GMV 3000 万，带领 50 人团队，ROI 18。")
        self.assertEqual(resume_flag["summary"]["resume_only"], 3)
        self.assertEqual(resume_flag["summary"]["supported"], 0)
        for claim in resume_flag["resume_only"]:
            self.assertEqual(claim["evidence"][0]["source_document"], fl.RESUME_DOCUMENT)
            self.assertIn("事实底稿未找到依据", claim["reason"])
        # 普通核对（不 record）不写账本。
        self.assertEqual(fl.LEDGER_PATH.read_bytes(), before)

        # 直接对当前简历对账：能找出只有简历有、底稿没有依据的数字/表述。
        resume_result = fl.check_resume()
        self.assertEqual(resume_result["summary"], {
            "supported": 6, "partial": 0, "resume_only": 6,
            "unverified": 0, "unsupported": 0, "total": 12,
        })
        self.assertEqual(resume_result["resume_sha256"], fl._sha256(RESUME))
        only_texts = [c["text"] for c in resume_result["resume_only"]]
        self.assertIn("年 GMV 3000 万", only_texts)
        self.assertIn("带领 50 人团队", only_texts)
        self.assertIn("ROI 18", only_texts)

        with self.assertRaises(fl.FactLedgerError):
            fl.check_text("   ")

    # -- 4. 源文档变化后应重新索引，且不丢确认状态 -----------------------

    def test_source_change_requires_sync_and_keeps_confirmation(self):
        fl.sync_ledger()
        rumor = self._fact("传闻年 GMV 2000 万")
        fact_id = rumor["id"]
        fl.confirm_fact(fact_id, True, "已确认")
        old_line = rumor["source_line"]
        old_resume_sha = self._source(fl.ledger_state(), "resume")["sha256"]

        # 在未确认区之前插入一条新事实 → 后面的行号都会后移。
        changed_facts = FACTS.replace(
            "- 2022.03 起负责投放，月度消耗 20 万。",
            "- 2022.03 起负责投放，月度消耗 20 万。\n"
            "- 2024.06 起负责抖音商城，操盘 GMV 456 万。",
        )
        self.assertNotEqual(changed_facts, FACTS)
        self._write_facts(changed_facts)
        state = fl.ledger_state()
        self.assertTrue(state["needs_sync"])
        facts_source = self._source(state, "facts")
        self.assertTrue(facts_source["changed"])
        self.assertFalse(facts_source["indexed"])
        self.assertEqual(facts_source["sha256"], fl._sha256(changed_facts))
        # 未同步前还是旧账本，不偷跑出新事实。
        self.assertFalse(any("操盘 GMV 456 万" in f["text"] for f in state["facts"]))

        state = fl.sync_ledger()
        self.assertTrue(state["changed"])
        self.assertFalse(state["needs_sync"])
        self.assertEqual(state["stats"]["total"], 21)
        new_fact = self._fact("操盘 GMV 456 万")
        self.assertEqual(new_fact["source_document"], fl.FACTS_DOCUMENT)
        new_line = next(
            i for i, line in enumerate(changed_facts.splitlines(), 1)
            if "操盘 GMV 456 万" in line
        )
        self.assertEqual(new_fact["source_line"], new_line)
        self.assertIn("操盘 GMV 456 万", [f["text"] for f in state["facts"]])
        moved = self._fact("传闻年 GMV 2000 万")
        self.assertEqual(moved["id"], fact_id)
        self.assertEqual(moved["source_line"], old_line + 1)
        self.assertEqual(moved["status"], "confirmed")
        self.assertEqual(moved["note"], "已确认")
        self.assertTrue(moved["effective_usable"])
        self._assert_location_consistent(state, changed_facts, RESUME)

        # 当前在线简历变更：旧条目移除、新条目出现、来源 sha 更新；确认仍保留。
        changed_resume = RESUME.replace(
            "- 单场直播 GMV 120 万。", "- 主导品牌自播，复购率 35%。"
        )
        self.assertNotEqual(changed_resume, RESUME)
        self._write_resume(changed_resume)
        unsynced = fl.ledger_state()
        self.assertTrue(unsynced["needs_sync"])
        resume_source = self._source(unsynced, "resume")
        self.assertTrue(resume_source["changed"])
        self.assertNotEqual(resume_source["sha256"], old_resume_sha)
        self.assertFalse(any("主导品牌自播" in f["text"] for f in unsynced["facts"]))

        state = fl.sync_ledger()
        self.assertTrue(state["changed"])
        self.assertFalse(state["needs_sync"])
        self.assertEqual(self._source(state, "resume")["sha256"], fl._sha256(changed_resume))
        self.assertTrue(any("复购率 35%" in f["text"] for f in state["facts"]))
        self.assertFalse(any("单场直播 GMV 120 万" in f["text"] for f in state["facts"]))
        self.assertTrue(any("操盘 GMV 456 万" in f["text"] for f in state["facts"]))
        still = self._fact("传闻年 GMV 2000 万")
        self.assertEqual(still["id"], fact_id)
        self.assertEqual(still["status"], "confirmed")
        self.assertEqual(still["note"], "已确认")
        self._assert_location_consistent(state, changed_facts, changed_resume)

        # 再同步一次：内容没变，changed=False，文件字节不变。
        raw = fl.LEDGER_PATH.read_bytes()
        again = fl.sync_ledger()
        self.assertFalse(again["changed"])
        self.assertEqual(fl.LEDGER_PATH.read_bytes(), raw)

    def test_sync_is_idempotent_and_check_can_write_back_only_to_ledger(self):
        first = fl.sync_ledger()
        raw = fl.LEDGER_PATH.read_bytes()
        ids = [f["id"] for f in first["facts"]]
        updated_at = first["ledger_updated_at"]

        second = fl.sync_ledger()
        self.assertFalse(second["changed"])
        self.assertEqual(second["ledger_updated_at"], updated_at)
        self.assertEqual(fl.LEDGER_PATH.read_bytes(), raw)
        self.assertEqual([f["id"] for f in second["facts"]], ids)
        self.assertEqual(second["stats"], first["stats"])

        # job_id 只把紧凑核对记录写进 fact_ledger.json 的 checks，不产生岗位库写入。
        no_record = fl.check_text("月 GMV 100 万。", job_id="job-test", record=False)
        self.assertNotIn("recorded_job_id", no_record)
        self.assertIsNone(fl.ledger_state("job-test")["latest_check"])
        self.assertEqual(fl.LEDGER_PATH.read_bytes(), raw)

        recorded = fl.check_text("年 GMV 9999 万。", job_id="job-test", record=True)
        self.assertEqual(recorded["recorded_job_id"], "job-test")
        state = fl.ledger_state("job-test")
        check = state["latest_check"]
        self.assertIsNotNone(check)
        self.assertEqual(check["job_id"], "job-test")
        self.assertEqual(check["status"], "attention")
        self.assertEqual(check["counts"]["unsupported"], 1)
        self.assertIn("9999", " ".join(check["unsupported"]))
        self.assertIsNone(fl.ledger_state().get("latest_check"))
        self.assertFalse((self.data / "jobs").exists())
        saved = json.loads(fl.LEDGER_PATH.read_text(encoding="utf-8"))
        self.assertIn("job-test", saved["checks"])
        # 记录核对状态不影响源文档或事实内容。
        self.assertEqual({f["id"] for f in saved["facts"]}, set(ids))


if __name__ == "__main__":
    unittest.main()
