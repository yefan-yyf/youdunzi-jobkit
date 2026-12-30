# -*- coding: utf-8 -*-
"""四模块所问事项：必填、持久化、分享与 AI 白名单。合成数据，临时 data。"""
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


LIUYAO_BOARD = {
    "ok": True, "module": "liuyao",
    "board": {
        "question": "起卦回显",
        "chart": {"primary": {"name": "乾为天"}, "changed": {"name": "火天大有"}},
        "analysis": {
            "useSpirits": "官鬼", "fixedUseSpirits": "官鬼",
            "signals": [{"tone": "favorable", "text": "积极"}],
            "summary": "本卦乾为天，变卦火天大有",
        },
    },
}
QIMEN_BOARD = {
    "ok": True, "module": "qimen",
    "board": {
        "method": {"name": "拆补法", "dun": "阳遁", "dunju": "阳遁4局·下元"},
        "zhi_fu": {"star": "天禽", "palace_name": "艮"},
        "zhi_shi": {"door": "死门", "palace_name": "巽"},
        "four_pillars": {"year": "丙午", "month": "庚子", "day": "乙亥", "hour": "壬午"},
    },
}
BAZI_BOARD = {"ok": True, "module": "bazi", "board": {"day_master": "戊"}}


class OracleQuestionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="oracle-question-")
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.object(jo, "DATA", Path(self._tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def api(self, method, path, data=None, query=None):
        return jo.handle_api(method, path, query=query, data=data, token_ok=True)

    def install(self, board):
        patcher = mock.patch.object(jo, "_run_engine", return_value=board)
        patcher.start()
        self.addCleanup(patcher.stop)
        return patcher

    def liuyao_data(self, **over):
        data = {
            "module": "liuyao", "question": "这周与招聘方沟通前，我该先准备什么？",
            "input": {"mode": "manual", "lines": [7, 8, 6, 9, 7, 8]},
        }
        data.update(over)
        return data

    def qimen_data(self, **over):
        data = {
            "module": "qimen", "question": "这次沟通还有哪些情况需要先确认？",
            "input": {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30},
        }
        data.update(over)
        return data

    def test_required_for_all_four_modules_without_saving(self):
        for data, code in [
            (self.liuyao_data(question=None), "liuyao"),
            (self.liuyao_data(question="   \n\t"), "liuyao"),
            (self.qimen_data(question=None), "qimen"),
            (self.qimen_data(question="   "), "qimen"),
            ({"module": "bazi", "input": {}}, "bazi-missing"),
            ({"module": "bazi", "question": "   ", "input": {}}, "bazi-blank"),
            ({"module": "ziwei", "input": {}}, "ziwei-missing"),
            ({"module": "ziwei", "question": "\n", "input": {}}, "ziwei-blank"),
        ]:
            with self.subTest(code=code):
                st, body = self.api("POST", "/api/oracle/readings", data)
                self.assertEqual(st, 400, body)
                self.assertEqual(body.get("code"), "question_required")
                self.assertFalse(body.get("ok"))
        st, body = self.api("GET", "/api/oracle/readings")
        self.assertEqual(st, 200)
        self.assertEqual(body["readings"], [])

    def test_length_exactly_200_ok_and_201_rejected(self):
        self.install(LIUYAO_BOARD)
        st, body = self.api("POST", "/api/oracle/readings", self.liuyao_data(question="问" * 200))
        self.assertEqual(st, 200, body)
        self.assertEqual(body["reading"]["question"], "问" * 200)
        st, body = self.api("POST", "/api/oracle/readings", self.liuyao_data(question="问" * 201))
        self.assertEqual(st, 400, body)
        self.assertEqual(body.get("code"), "question_too_long")

    def test_bazi_and_ziwei_require_question_and_persist_it(self):
        self.install(BAZI_BOARD)
        st, body = self.api("POST", "/api/oracle/readings", {
            "module": "bazi", "question": "这周面试前，我该先核对什么？",
            "input": {"year": 1995, "month": 8, "day": 15, "hour": 10, "minute": 30}})
        self.assertEqual(st, 200, body)
        self.assertEqual(body["reading"]["question"], "这周面试前，我该先核对什么？")
        self.assertIn("context", jo._ai_payload(body["reading"]))
        self.assertEqual(jo._ai_payload(body["reading"])["context"]["ask"], "这周面试前，我该先核对什么？")

        self.install({"ok": True, "module": "ziwei", "board": {"soul": "文曲"}})
        st, body = self.api("POST", "/api/oracle/readings", {
            "module": "ziwei", "question": "这次转岗我有机会吗？",
            "input": {"year": 1995, "month": 8, "day": 15, "hour": 10, "minute": 30}})
        self.assertEqual(st, 200, body)
        self.assertEqual(body["reading"]["question"], "这次转岗我有机会吗？")
        self.assertEqual(jo._ai_payload(body["reading"])["context"]["ask"], "这次转岗我有机会吗？")

    def test_question_echoed_by_engine_only_for_liuyao_and_persisted_with_job(self):
        captured = {}
        def fake_run(module, inp):
            captured["inp"] = dict(inp)
            board = json.loads(json.dumps(LIUYAO_BOARD))
            board["board"]["question"] = inp.get("question", "")  # 模拟真实引擎的 input 回显
            return board
        mock.patch.object(jo, "_run_engine", side_effect=fake_run).start()
        self.addCleanup(mock.patch.stopall)
        q = "  这周沟通前，我该先核对哪两个数字？\n"
        st, body = self.api("POST", "/api/oracle/readings", self.liuyao_data(
            question=q, job_id="job-keep", job_label="某岗位 · 合成"))
        self.assertEqual(st, 200, body)
        r = body["reading"]
        self.assertEqual(r["question"], "这周沟通前，我该先核对哪两个数字？")
        self.assertEqual(r["job_id"], "job-keep")
        self.assertEqual(r["job_label"], "某岗位 · 合成")
        self.assertEqual(captured["inp"]["question"], r["question"])
        self.assertEqual(r["board"]["question"], r["question"])
        self.assertEqual(captured["inp"]["mode"], "manual")
        self.assertEqual(captured["inp"]["lines"], [7, 8, 6, 9, 7, 8])

        st, body = self.api("GET", "/api/oracle/readings/" + r["id"])
        self.assertEqual(body["reading"]["question"], r["question"])

        st, body = self.api("GET", "/api/oracle/readings")
        s = body["readings"][0]
        self.assertEqual(s["question"], r["question"])
        self.assertEqual(s["job_label"], "某岗位 · 合成")
        self.assertEqual(s["job_id"], "job-keep")
        self.assertNotIn("board", s)
        self.assertNotIn("input", s)

    def test_qimen_accepts_explicitly_unassigned_job(self):
        self.install(QIMEN_BOARD)
        st, body = self.api("POST", "/api/oracle/readings", self.qimen_data())
        self.assertEqual(st, 200, body)
        r = body["reading"]
        self.assertEqual(r["question"], "这次沟通还有哪些情况需要先确认？")
        self.assertIsNone(r.get("job_id"))
        self.assertIsNone(r.get("job_label"))

    def test_share_never_contains_question_and_excludes_job_by_default(self):
        self.install(LIUYAO_BOARD)
        q = "仅我可见问句QXYZ：应不应该先确认沟通节奏？"
        st, body = self.api("POST", "/api/oracle/readings", self.liuyao_data(
            question=q, job_id="job-keep", job_label="真实标题仅用于显示"))
        self.assertEqual(st, 200, body)
        r = body["reading"]
        for include_job in (False, True):
            with self.subTest(include_job=include_job):
                st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/share",
                                    {"format": "png", "include_job": include_job})
                self.assertEqual(st, 200, body)
                s = body["share"]
                blob = json.dumps(s, ensure_ascii=False)
                self.assertNotIn("QXYZ", blob)
                self.assertNotIn("仅我可见", blob)
                self.assertNotIn("question", blob)
                if include_job:
                    self.assertEqual(s["job_title"], "真实标题仅用于显示")
                else:
                    self.assertIsNone(s["job_title"])
                    self.assertNotIn("真实标题", blob)
                st, detail = self.api("GET", "/api/oracle/shares/" + s["id"])
                self.assertEqual(st, 200)
                self.assertNotIn("QXYZ", json.dumps(detail, ensure_ascii=False))

    def test_ai_payload_only_context_ask_redacts_contact_and_never_sends_job(self):
        self.install(LIUYAO_BOARD)
        q = "面试前帮我联系 a@b.com 或 13800138000，参看 https://example.com/x；岗位是机密招聘"
        st, body = self.api("POST", "/api/oracle/readings", self.liuyao_data(
            question=q, job_id="JOBXYZ", job_label="机密招聘（真实标题）"))
        self.assertEqual(st, 200, body)
        r = body["reading"]
        payload = jo._ai_payload(r)
        self.assertEqual(set(payload), {"module", "board", "local", "context"})
        ask = payload["context"]["ask"]
        self.assertIn("面试前帮我联系", ask)
        self.assertIn("岗位是机密招聘", ask)  # 用户主动写的字不等于结构化岗位名；不发送 job_label
        for banned in ("a@b.com", "13800138000", "https://example.com", "JOBXYZ", "真实标题", "保密招聘"):
            self.assertNotIn(banned, json.dumps(payload, ensure_ascii=False))
        self.assertNotIn("job_id", json.dumps(payload, ensure_ascii=False))
        self.assertNotIn("job_label", json.dumps(payload, ensure_ascii=False))
        self.assertNotIn("JOBXYZ", ask)
        self.assertNotIn("真实标题", ask)
        # 自由文本不回显进 AI 的 board（白名单仅 chart/analysis）；保存在本地记录、只作语境。
        self.assertNotIn("question", payload["board"])
        self.assertNotIn("起卦回显", json.dumps(payload, ensure_ascii=False))

    def test_ai_payload_for_bazi_includes_question_with_length_limit(self):
        self.install(BAZI_BOARD)
        st, body = self.api("POST", "/api/oracle/readings", {
            "module": "bazi", "question": "面试前我要先确认薪资结构还是岗位职责？",
            "input": {"year": 1995, "month": 8, "day": 15, "hour": 10, "minute": 30}})
        self.assertEqual(st, 200, body)
        self.assertEqual(jo._ai_payload(body["reading"])["context"]["ask"],
                         "面试前我要先确认薪资结构还是岗位职责？")
        self.assertEqual(len(jo._question_for_ai("问" * 500)), 200)

    def test_full_url_with_path_and_query_is_redacted(self):
        clean = jo._question_for_ai(
            "看 https://example.com/private/path?token=abc123&q=secret 和 www.example.org/x 还有 http://测试.example.cn/y")
        for banned in ("example.com", "private/path", "token=abc123", "q=secret",
                       "example.org", "测试.example.cn", "/x", "/y"):
            self.assertNotIn(banned, clean)
        self.assertGreaterEqual(clean.count("〔链接〕"), 3)

    def test_question_ai_redacts_im_handles_without_redacting_normal_business_words(self):
        q = "加我微信 abc123；QQ：987654321；WeChat: zhang_888；钉钉 ops-2026；看微信生态投放岗位"
        clean = jo._question_for_ai(q)
        for handle in ("abc123", "987654321", "zhang_888", "ops-2026"):
            self.assertNotIn(handle, clean)
        self.assertIn("看微信生态投放岗位", clean)
        self.assertEqual(clean.count("〔联系方式〕"), 4)


if __name__ == "__main__":
    unittest.main()
