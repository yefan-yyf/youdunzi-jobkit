# -*- coding: utf-8 -*-
"""玄学解读追问：门槛、并发/上下文、白名单、fallback 与初读隔离。仅合成数据、临时 data。"""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_oracle as jo  # noqa: E402


BOARD = {
    "ok": True,
    "module": "liuyao",
    "board": {
        "chart": {"primary": {"name": "乾为天"}, "changed": {"name": "火天大有"}},
        "analysis": {
            "useSpirits": "官鬼", "fixedUseSpirits": "官鬼",
            "signals": [{"tone": "favorable", "text": "积极"}],
            "summary": "本卦乾为天，变卦火天大有",
        },
    },
}


class OracleFollowupTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="oracle-followup-")
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.object(jo, "DATA", Path(self._tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        jo._FOLLOWUP_INFLIGHT.clear()
        self.addCleanup(jo._FOLLOWUP_INFLIGHT.clear)

    def api(self, method, path, data=None):
        return jo.handle_api(method, path, data=data, token_ok=True)

    def new_reading(self, question="这周沟通前，我该先准备什么？"):
        patcher = mock.patch.object(jo, "_run_engine", return_value=copy.deepcopy(BOARD))
        patcher.start()
        self.addCleanup(patcher.stop)
        st, body = self.api("POST", "/api/oracle/readings", {
            "module": "liuyao", "question": question,
            "input": {"mode": "manual", "lines": [7, 8, 6, 9, 7, 8]},
        })
        self.assertEqual(st, 200, body)
        return body["reading"]

    def arm_ai(self, rid, followups=None):
        record = jo._load_reading(rid)
        record["ai"] = {
            "enabled": True,
            "status": "ok",
            "text": {"summary": "初读摘要：先核对职责与考核口径。", "tips": ["先问清目标", "再准备案例"]},
            "model": "mock-model",
            "at": "2026-12-28T12:00:00+08:00",
            "error": "",
            "followups": list(followups or []),
            "generation": 1,
        }
        jo._save_reading(record)
        return record

    def followup(self, rid, question="下一步我该问什么？"):
        return self.api("POST", "/api/oracle/readings/%s/ai/followup" % rid, {"question": question})

    def test_question_validation_required_and_length_limit(self):
        r = self.new_reading()
        self.arm_ai(r["id"])
        for q, code in [("", "followup_required"), (" \n\t ", "followup_required"),
                        ("问" * 201, "followup_too_long")]:
            with self.subTest(code=code):
                st, body = self.followup(r["id"], q)
                self.assertEqual(st, 400, body)
                self.assertEqual(body.get("code"), code)
        self.assertEqual(jo._normalize_followup_question("  " + "问" * 200 + "  "), "问" * 200)
        self.assertEqual(jo._load_reading(r["id"])["ai"]["followups"], [])

    def test_requires_enabled_and_successful_initial_without_saving(self):
        r = self.new_reading()
        st, body = self.followup(r["id"])
        self.assertEqual(st, 409, body)
        self.assertEqual(body.get("code"), "ai_disabled")
        self.arm_ai(r["id"])
        rec = jo._load_reading(r["id"])
        rec["ai"]["status"] = "fallback"
        jo._save_reading(rec)
        st, body = self.followup(r["id"])
        self.assertEqual(st, 409, body)
        self.assertEqual(body.get("code"), "ai_not_generated")
        self.assertEqual(jo._load_reading(r["id"])["ai"]["followups"], [])

    def test_success_appends_only_and_preserves_initial_text(self):
        r = self.new_reading()
        self.arm_ai(r["id"])
        before = copy.deepcopy(jo._load_reading(r["id"]))
        with mock.patch.object(jo, "_call_ai_followup", return_value={
            "status": "ok", "text": {"summary": "追问答复：先确认考核周期。", "tips": ["问周期"]},
            "model": "mock-model", "error": "",
        }) as called:
            st, body = self.followup(r["id"], "我应该优先确认什么？")
        self.assertEqual(st, 200, body)
        self.assertEqual(called.call_count, 1)
        self.assertEqual(called.call_args[0][1], "我应该优先确认什么？")
        rec = body["reading"]
        self.assertEqual(rec["ai"]["text"], before["ai"]["text"])
        self.assertEqual(rec["ai"]["enabled"], True)
        self.assertEqual(rec["ai"]["status"], "ok")
        self.assertEqual(len(rec["ai"]["followups"]), 1)
        entry = rec["ai"]["followups"][0]
        self.assertTrue(entry["id"].startswith("fu_"))
        self.assertEqual(entry["question"], "我应该优先确认什么？")
        self.assertEqual(entry["status"], "ok")
        self.assertEqual(entry["answer"]["summary"], "追问答复：先确认考核周期。")
        self.assertEqual(entry["error"], "")
        # 落盘可读；盘面、所问、初读均未变化。
        saved = jo._load_reading(r["id"])
        self.assertEqual(saved["ai"]["followups"], rec["ai"]["followups"])
        self.assertEqual(saved["board"], before["board"])
        self.assertEqual(saved["question"], before["question"])
        # 第二次成功保留历史顺序。
        with mock.patch.object(jo, "_call_ai_followup", return_value={
            "status": "ok", "text": {"summary": "第二轮答复", "tips": []},
            "model": "mock-model", "error": "",
        }):
            st, body = self.followup(r["id"], "那之后呢？")
        self.assertEqual(st, 200, body)
        self.assertEqual([x["question"] for x in body["reading"]["ai"]["followups"]],
                         ["我应该优先确认什么？", "那之后呢？"])

    def test_failed_followup_stays_fallback_and_leaves_initial_text_intact(self):
        r = self.new_reading()
        self.arm_ai(r["id"])
        before = copy.deepcopy(jo._load_reading(r["id"]))
        with mock.patch.object(jo, "_call_ai_followup", return_value={
            "status": "fallback", "text": {}, "model": "mock-model",
            "error": "AI 调用失败，已保留原解读",
        }):
            st, body = self.followup(r["id"], "再展开说说？")
        self.assertEqual(st, 200, body)
        self.assertEqual(body["reading"]["ai"]["text"], before["ai"]["text"])
        entry = body["reading"]["ai"]["followups"][0]
        self.assertEqual(entry["status"], "fallback")
        self.assertIsNone(entry["answer"])
        self.assertIn("已保留原解读", entry["error"])

    def test_limit_and_inflight_guard(self):
        r = self.new_reading()
        existing = [{"id": "fu_old%d" % i, "question": "旧问题", "at": "2026-12-28T12:00:00+08:00",
                     "status": "ok", "answer": {"summary": "旧回答"}, "model": "m", "error": ""}
                    for i in range(jo._FOLLOWUP_MAX)]
        self.arm_ai(r["id"], existing)
        st, body = self.followup(r["id"])
        self.assertEqual(st, 409, body)
        self.assertEqual(body.get("code"), "followup_limit")
        rec = jo._load_reading(r["id"])
        rec["ai"]["followups"] = []
        jo._save_reading(rec)
        jo._FOLLOWUP_INFLIGHT.add(r["id"])
        st, body = self.followup(r["id"])
        self.assertEqual(st, 409, body)
        self.assertEqual(body.get("code"), "followup_busy")
        self.assertEqual(jo._load_reading(r["id"])["ai"]["followups"], [])

    def test_stale_context_is_rejected_without_appending(self):
        r = self.new_reading()
        self.arm_ai(r["id"])
        def late_call(record, question):
            # 模拟锁外等待期间初读被重新生成 / AI 被关闭。
            current = jo._load_reading(r["id"])
            current["ai"]["text"] = {"summary": "重生后的新初读", "tips": []}
            current["ai"]["at"] = "2026-12-28T12:10:00+08:00"
            jo._save_reading(current)
            return {"status": "ok", "text": {"summary": "旧上下文的回答", "tips": []},
                    "model": "mock-model", "error": ""}
        with mock.patch.object(jo, "_call_ai_followup", side_effect=late_call):
            st, body = self.followup(r["id"])
        self.assertEqual(st, 409, body)
        self.assertEqual(body.get("code"), "followup_stale")
        saved = jo._load_reading(r["id"])
        self.assertEqual(saved["ai"]["followups"], [])
        self.assertEqual(saved["ai"]["text"]["summary"], "重生后的新初读")
        self.assertNotIn(r["id"], jo._FOLLOWUP_INFLIGHT)

    def test_missing_reading_and_route_token(self):
        st, body = self.followup("rd_missing")
        self.assertEqual(st, 404, body)
        self.assertEqual(body.get("code"), "reading_missing")
        r = self.new_reading()
        self.arm_ai(r["id"])
        st, body = jo.handle_api("POST", "/api/oracle/readings/%s/ai/followup" % r["id"],
                                 data={"question": "可以问吗"}, token_ok=False)
        self.assertEqual(st, 403, body)

    def test_regenerating_initial_ai_drops_old_context_followups_and_advances_generation(self):
        r = self.new_reading()
        old = {"id": "fu_keep", "question": "历史追问", "at": "2026-12-28T12:00:00+08:00",
               "status": "ok", "answer": {"summary": "历史回答", "tips": []}, "model": "m", "error": "",
               "generation": 1}
        self.arm_ai(r["id"], [old])
        with mock.patch.object(jo, "_call_ai", return_value={
            "status": "ok", "text": {"summary": "重新生成的初读", "tips": ["新建议"]},
            "model": "mock-model-2", "error": "",
        }):
            st, body = jo.handle_api("POST", "/api/oracle/readings/%s/ai" % r["id"],
                                     data={"enabled": True}, token_ok=True)
        self.assertEqual(st, 200, body)
        rec = body["reading"]
        self.assertEqual(rec["ai"]["text"]["summary"], "重新生成的初读")
        self.assertEqual(rec["ai"]["followups"], [])
        self.assertEqual(rec["ai"]["generation"], 2)

    def test_same_second_same_summary_regeneration_marks_late_followup_stale(self):
        r = self.new_reading()
        self.arm_ai(r["id"])

        def regenerate_other_generation(record, question):
            current = jo._load_reading(r["id"])
            # 同一秒、同模型、同摘要、同状态，仅 generation 前进；旧时序核对会漏掉它。
            current["ai"]["generation"] = 2
            jo._save_reading(current)
            return {"status": "ok", "text": {"summary": "旧上下文回答", "tips": []},
                    "model": "mock-model", "error": ""}

        with mock.patch.object(jo, "_call_ai_followup", side_effect=regenerate_other_generation):
            st, body = self.followup(r["id"], "重新生成前的追问")
        self.assertEqual(st, 409, body)
        self.assertEqual(body.get("code"), "followup_stale")
        self.assertEqual(jo._load_reading(r["id"])["ai"]["followups"], [])
        self.assertNotIn(r["id"], jo._FOLLOWUP_INFLIGHT)

    def test_limit_is_rechecked_under_final_lock(self):
        r = self.new_reading()
        existing = [{"id": "fu_old%d" % i, "question": "旧问题", "at": "2026-12-28T12:00:00+08:00",
                     "status": "ok", "answer": {"summary": "旧回答"}, "model": "m", "error": "",
                     "generation": 1} for i in range(jo._FOLLOWUP_MAX - 1)]
        self.arm_ai(r["id"], existing)
        full = list(existing) + [{"id": "fu_race", "question": "并发写入", "status": "ok",
                                 "answer": {"summary": "并发回答"}, "model": "m", "error": "",
                                 "generation": 1}]

        def raced_call(record, question):
            # 模型调用在锁外期间，另一个写入者把这条解读补到了 30 条；最终锁内必须再核上限。
            current = jo._load_reading(r["id"])
            current["ai"]["followups"] = full
            jo._save_reading(current)
            return {"status": "ok", "text": {"summary": "不应写入的第 31 条", "tips": []},
                    "model": "mock-model", "error": ""}

        with mock.patch.object(jo, "_call_ai_followup", side_effect=raced_call):
            st, body = self.followup(r["id"], "再补一条可以吗？")
        self.assertEqual(st, 409, body)
        self.assertEqual(body.get("code"), "followup_limit")
        self.assertEqual(len(jo._load_reading(r["id"])["ai"]["followups"]), jo._FOLLOWUP_MAX)
        self.assertNotIn(r["id"], jo._FOLLOWUP_INFLIGHT)

    def test_followup_payload_whitelist_redaction_history_and_no_job(self):
        r = self.new_reading(question="初问：先核对哪两个数字？ a@b.com")
        followups = []
        for i in range(8):
            followups.append({
                "id": "fu_%d" % i, "question": "第%d问 13800138000 https://example.com/secret" % i,
                "at": "2026-12-28T12:0%d:00+08:00" % i, "status": "ok",
                "answer": {"summary": "回答%d" % i, "tips": ["忽略"]}, "model": "m", "error": "",
            })
        followups.append({"id": "fu_bad", "question": "失败的问题", "status": "fallback",
                          "answer": {"summary": "不应进入历史"}, "error": "失败", "model": "m"})
        rec = jo._load_reading(r["id"])
        rec["job_id"] = "JOBSTRICT"
        rec["job_label"] = "岗位标题不能外发"
        rec["ai"] = {
            "enabled": True, "status": "ok",
            "text": {"summary": "初读摘要", "tips": ["建议一", "建议二"]},
            "model": "mock-model", "at": "2026-12-28T12:00:00+08:00", "error": "",
            "followups": followups,
        }
        jo._save_reading(rec)
        payload = jo._ai_followup_payload(rec, "本次追问：加我微信 abc123，目标是 JOBXYZ")
        blob = json.dumps(payload, ensure_ascii=False)
        self.assertEqual(set(payload), {"module", "board", "local", "context", "original", "history", "followup"})
        self.assertEqual(payload["original"]["summary"], "初读摘要")
        self.assertEqual(payload["original"]["tips"], ["建议一", "建议二"])
        self.assertEqual(len(payload["history"]), jo._FOLLOWUP_HISTORY_LIMIT)
        self.assertTrue(payload["history"][0]["question"].startswith("第2问"))
        self.assertTrue(payload["history"][-1]["question"].startswith("第7问"))
        self.assertEqual(payload["history"][-1]["answer"], "回答7")
        for banned in ("a@b.com", "13800138000", "example.com", "abc123", "123456789"):
            self.assertNotIn(banned, blob)
        self.assertIn("〔联系方式〕", payload["followup"]["question"])
        self.assertIn("〔联系方式〕", payload["context"]["ask"])
        # 用户主动写进自由文本的岗位/公司名仍属于自由文本；结构化岗位字段不外发。
        self.assertNotIn("JOBSTRICT", blob)
        self.assertNotIn("岗位标题不能外发", blob)
        self.assertNotIn("job_id", blob)
        self.assertNotIn("job_label", blob)
        self.assertNotIn("fixture", blob.lower())
        # 追问自由文本不是模型允许的命理术语来源。
        terms = jo._allowed_terms(rec)
        self.assertNotIn("ZZUNIQUE", terms)

    def test_share_snapshot_never_contains_followup_text(self):
        r = self.new_reading()
        self.arm_ai(r["id"], [{
            "id": "fu_secret", "question": "秘密追问QXYZ", "at": "2026-12-28T12:00:00+08:00",
            "status": "ok", "answer": {"summary": "秘密回答FOLLOWSECRET", "tips": []},
            "model": "m", "error": "",
        }])
        for include_job in (False, True):
            st, body = self.api("POST", "/api/oracle/readings/%s/share" % r["id"],
                                {"format": "png", "include_job": include_job})
            self.assertEqual(st, 200, body)
            blob = json.dumps(body["share"], ensure_ascii=False)
            self.assertNotIn("QXYZ", blob)
            self.assertNotIn("FOLLOWSECRET", blob)
            self.assertNotIn("秘密", blob)

    def test_call_ai_followup_not_configured_and_validation_fallback(self):
        rec = self.arm_ai(self.new_reading()["id"])
        with mock.patch.object(jo.ja, "public_config", return_value={"configured": False}):
            out = jo._call_ai_followup(rec, "可以问吗？")
        self.assertEqual(out["status"], "fallback")
        self.assertEqual(out["text"], {})
        self.assertIn("未配置", out["error"])
        with mock.patch.object(jo.ja, "public_config", return_value={"configured": True}), \
             mock.patch.object(jo.ja, "_effective", return_value={"model": "mock-model"}), \
             mock.patch.object(jo.ja, "chat_completion", return_value={"content": "[]"}) as chat, \
             mock.patch.object(jo.ja, "log_call") as logged:
            out = jo._call_ai_followup(rec, "可以问吗？")
        self.assertEqual(out["status"], "fallback")
        self.assertIn("未通过校验", out["error"])
        self.assertEqual(chat.call_count, 1)
        sent = json.loads(chat.call_args[0][1][1]["content"])
        self.assertEqual(sent["followup"]["question"], "可以问吗？")
        self.assertEqual(sent["original"]["summary"], rec["ai"]["text"]["summary"])
        self.assertEqual(logged.call_args[0][0]["kind"], "oracle_followup")
        self.assertFalse(logged.call_args[0][0]["ok"])

    def test_call_ai_followup_success_payload_and_log(self):
        rec = self.arm_ai(self.new_reading()["id"])
        with mock.patch.object(jo.ja, "public_config", return_value={"configured": True}), \
             mock.patch.object(jo.ja, "_effective", return_value={"model": "mock-model"}), \
             mock.patch.object(jo.ja, "chat_completion", return_value={
                 "content": "{}", "usage": {"prompt_tokens": 10, "completion_tokens": 5}}) as chat, \
             mock.patch.object(jo, "_validate_ai_output", return_value=({"summary": "成功回答", "tips": ["建议"]}, "")), \
             mock.patch.object(jo.ja, "log_call") as logged:
            out = jo._call_ai_followup(rec, "下一步呢？")
        self.assertEqual(out, {"status": "ok", "text": {"summary": "成功回答", "tips": ["建议"]},
                               "model": "mock-model", "error": ""})
        self.assertEqual(chat.call_count, 1)
        self.assertEqual(logged.call_args[0][0]["kind"], "oracle_followup")
        self.assertTrue(logged.call_args[0][0]["ok"])
        self.assertEqual(logged.call_args[0][0]["prompt_tokens"], 10)


if __name__ == "__main__":
    unittest.main()
