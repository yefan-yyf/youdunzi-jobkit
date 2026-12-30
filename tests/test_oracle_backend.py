# -*- coding: utf-8 -*-
"""jobkit_oracle.py 后端测试（task-61）。

全部使用 tempfile 数据目录与合成输入：不读写正式 data/profile、不调用真实 AI、不依赖真实引擎
（六爻引擎尚未落盘，且测试需确定性与离线）。通过 monkeypatch `jo.DATA`、`jo._run_engine`、
`ja.chat_completion` / `ja.public_config` / `ja._effective` 完成隔离。

运行：python3 -B -m unittest tests.test_oracle_backend -q
"""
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
import jobkit_ai as ja  # noqa: E402

FORBIDDEN = dict(jo.FORBIDDEN)


# ---------------------------------------------------------------------------
# 合成引擎盘面（确定性）
# ---------------------------------------------------------------------------

BAZI_BOARD = {
    "ok": True, "module": "bazi",
    "board": {
        "day_master": "戊", "day_master_element": "土",
        "favorable": {"verdict": "身弱", "elements": ["火", "土"], "ten_gods": ["印", "比劫"]},
        "pillars": {
            "year": {"ganzhi": "乙亥", "stem": "乙", "branch": "亥"},
            "day": {"ganzhi": "戊寅", "stem": "戊", "branch": "寅"},
        },
    },
    "rule_tags": ["子初换日·23:00"],
}

ZIWEI_BOARD = {
    "ok": True, "module": "ziwei",
    "board": {
        "soul": "文曲", "body": "天机",
        "mutagens": [{"star": "天机", "mutagen": "禄"}],
        "palaces": [
            {"name": "命宫", "is_soul_palace": True, "major_stars": [{"name": "天相"}]},
            {"name": "夫妻", "is_body_palace": True,
             "major_stars": [{"name": "武曲"}, {"name": "贪狼"}]},
        ],
    },
    "rule_tags": ["iztro default"],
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

LIUYAO_BOARD = {
    "ok": True, "module": "liuyao",
    "board": {
        "chart": {"primary": {"name": "乾为天"}, "changed": {"name": "火天大有"}},
        "analysis": {
            "useSpirits": "官鬼", "fixedUseSpirits": "官鬼",
            "signals": [{"tone": "favorable", "text": "积极"}],
            "summary": "本卦乾为天，变卦火天大有",
        },
    },
}

_BOARDS = {"bazi": BAZI_BOARD, "ziwei": ZIWEI_BOARD, "qimen": QIMEN_BOARD, "liuyao": LIUYAO_BOARD}


class OracleBackendTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data_dir = Path(self._tmp.name)
        patcher = mock.patch.object(jo, "DATA", self.data_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- 工具 --------------------------------------------------------------
    def api(self, method, path, query=None, data=None, token_ok=True):
        return jo.handle_api(method, path, query=query, data=data, token_ok=token_ok)

    def install_engine(self, result):
        """monkeypatch jo._run_engine 返回固定 result。"""
        patcher = mock.patch.object(jo, "_run_engine", return_value=result)
        patcher.start()
        self.addCleanup(patcher.stop)
        return patcher

    def install_ai(self, configured=True, content=None, side_effect=None):
        """monkeypatch jobkit_ai 三件套，返回 (pub, eff, chat) 三个 mock。"""
        pub = mock.Mock(return_value={"configured": configured, "model": "test"})
        eff = mock.Mock(return_value={"model": "test-model", "base_url": "http://x", "api_key": "k"})
        chat = mock.Mock()
        if side_effect is not None:
            chat.side_effect = side_effect
        else:
            chat.return_value = {"content": content, "usage": {"prompt_tokens": 1, "completion_tokens": 2}}
        patchers = [
            mock.patch.object(ja, "public_config", pub),
            mock.patch.object(ja, "_effective", eff),
            mock.patch.object(ja, "chat_completion", chat),
            mock.patch.object(ja, "log_call", mock.Mock()),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        return pub, eff, chat

    def create_profile(self, **over):
        fields = {
            "label": "我的档案", "gender": "male", "calendar": "solar",
            "birth": "1995-08-15", "time": "10:30", "is_leap_month": False,
            "birth_place": "上海", "longitude": 121.47,
            "true_solar_time": False, "zi_mode": "zichu",
        }
        fields.update(over)
        st, body = self.api("POST", "/api/oracle/profiles", data=fields)
        self.assertEqual(st, 200, body)
        return body["profile"]

    def create_reading(self, module, **over):
        data = {"module": module}
        if module == "liuyao":
            data["input"] = {"mode": "manual", "lines": [7, 8, 6, 9, 7, 8]}
            data["question"] = "这次沟通前我应该先准备什么？"
        elif module == "qimen":
            data["input"] = {"year": 1995, "month": 8, "day": 15, "hour": 10, "minute": 30}
            data["question"] = "接下来该优先确认哪些信息？"
        else:
            data["input"] = {"year": 1995, "month": 8, "day": 15, "hour": 10, "minute": 30}
            data["question"] = "结合盘面，这轮求职我该先准备什么？"
        data.update(over)
        st, body = self.api("POST", "/api/oracle/readings", data=data)
        self.assertEqual(st, 200, body)
        return body["reading"]

    # ----------------------------------------------------------------------
    # 权限 / 路由
    # ----------------------------------------------------------------------
    def test_unauthorized_post_delete_403(self):
        for method, path in [
            ("POST", "/api/oracle/profiles"),
            ("DELETE", "/api/oracle/profiles/pr_abc123"),
            ("POST", "/api/oracle/liuyao/coins"),
            ("POST", "/api/oracle/readings"),
            ("DELETE", "/api/oracle/readings/rd_bazi_abc123"),
            ("POST", "/api/oracle/readings/rd_bazi_abc123/ai"),
            ("POST", "/api/oracle/readings/rd_bazi_abc123/share"),
        ]:
            st, body = self.api(method, path, token_ok=False)
            self.assertEqual(st, 403, (method, path))
            self.assertEqual(body, FORBIDDEN, (method, path))

    def test_get_readonly_no_token_required(self):
        st, body = self.api("GET", "/api/oracle/profiles", token_ok=False)
        self.assertEqual(st, 200, body)
        self.assertEqual(body["profiles"], [])

    def test_unknown_route_404(self):
        for method, path in [("GET", "/api/oracle/nope"), ("POST", "/api/oracle/nope"),
                             ("DELETE", "/api/oracle/nope"), ("GET", "/api/oracle")]:
            st, body = self.api(method, path)
            self.assertEqual(st, 404, (method, path))

    def test_bad_method_404(self):
        st, body = self.api("PUT", "/api/oracle/profiles")
        self.assertEqual(st, 404)

    # ----------------------------------------------------------------------
    # 档案 CRUD / 校验
    # ----------------------------------------------------------------------
    def test_profile_create_list_update_delete(self):
        p = self.create_profile(label="A")
        self.assertTrue(p["id"].startswith("pr_"))
        self.assertIn("created_at", p)  # 后端生成
        self.assertIn("updated_at", p)

        st, body = self.api("GET", "/api/oracle/profiles")
        self.assertEqual(len(body["profiles"]), 1)
        self.assertEqual(body["profiles"][0]["id"], p["id"])

        # 更新
        st, body = self.api("POST", "/api/oracle/profiles",
                            data={"id": p["id"], "label": "改名", "gender": "female",
                                  "calendar": "lunar", "birth": "1996-01-02", "time": "23:15",
                                  "is_leap_month": True, "birth_place": "北京", "longitude": 116.4,
                                  "true_solar_time": True, "zi_mode": "wanzi"})
        self.assertEqual(st, 200, body)
        self.assertEqual(body["profile"]["label"], "改名")
        self.assertEqual(body["profile"]["gender"], "female")
        self.assertEqual(body["profile"]["zi_mode"], "wanzi")

        # 删除
        st, body = self.api("DELETE", "/api/oracle/profiles/" + p["id"])
        self.assertEqual(st, 200, body)
        self.assertEqual(body["deleted_profile"], True)
        st, body = self.api("GET", "/api/oracle/profiles")
        self.assertEqual(body["profiles"], [])

    def test_profile_client_created_at_ignored(self):
        p = self.create_profile(created_at="2000-01-01T00:00:00+08:00")
        self.assertNotEqual(p["created_at"], "2000-01-01T00:00:00+08:00")

    def test_profile_validation(self):
        bad = [
            {"label": ""},
            {"label": "x" * 41},
            {"label": "有\n控制字符"},
            {"gender": "other"},
            {"calendar": "moon"},
            {"birth": "1995-13-01"},
            {"birth": "1899-01-01"},
            {"birth": "2101-01-01"},
            {"birth": "not-a-date"},
            {"time": "25:00"},
            {"time": "10:60"},
            {"longitude": 200},
            {"zi_mode": "bad"},
        ]
        for extra in bad:
            fields = {"label": "ok", "gender": "male", "calendar": "solar",
                      "birth": "1995-08-15", "time": "10:30"}
            fields.update(extra)
            st, body = self.api("POST", "/api/oracle/profiles", data=fields)
            self.assertEqual(st, 400, (extra, body))

    def test_profile_update_missing_404(self):
        st, body = self.api("POST", "/api/oracle/profiles",
                            data={"id": "pr_deadbeef", "label": "x", "gender": "male",
                                  "calendar": "solar", "birth": "1995-08-15", "time": "10:30"})
        self.assertEqual(st, 404, body)

    def test_profile_list_sorted_by_updated_at_desc(self):
        times = iter(["2026-12-27T10:00:01+08:00", "2026-12-27T10:00:02+08:00"])
        mock.patch.object(jo, "_now_shanghai", side_effect=lambda: next(times)).start()
        self.addCleanup(mock.patch.stopall)
        p1 = self.create_profile(label="first")
        p2 = self.create_profile(label="second")
        st, body = self.api("GET", "/api/oracle/profiles")
        ids = [p["id"] for p in body["profiles"]]
        self.assertEqual(ids[0], p2["id"])
        self.assertEqual(ids[1], p1["id"])

    # ----------------------------------------------------------------------
    # 排盘记录 create / list / detail / delete
    # ----------------------------------------------------------------------
    def test_reading_create_bazi_roundtrip(self):
        self.install_engine(BAZI_BOARD)
        chat = self.install_ai()[2]
        st, body = self.api("POST", "/api/oracle/readings",
                            data={"module": "bazi", "input": {"year": 1995, "month": 8, "day": 15,
                                                              "hour": 10, "minute": 30},
                                  "question": "结合盘面，这轮求职我该先准备什么？"})
        self.assertEqual(st, 200, body)
        r = body["reading"]
        self.assertTrue(r["id"].startswith("rd_bazi_"))
        self.assertEqual(r["disclaimer"], jo.DISCLAIMER)
        self.assertEqual(r["local"]["summary"] and len(r["local"]["interview_tips"]) == 3, True)
        self.assertIn("戊", r["local"]["summary"])
        self.assertNotIn("1995", r["title"])
        self.assertNotIn("1995", r["local"]["summary"])
        chat.assert_not_called()
        self.assertEqual(r["ai"]["status"], "off")

        # detail
        st, body = self.api("GET", "/api/oracle/readings/" + r["id"])
        self.assertEqual(body["reading"]["id"], r["id"])
        self.assertIn("board", body["reading"])
        chat.assert_not_called()

    def test_reading_create_all_modules(self):
        for mod, board in _BOARDS.items():
            self.install_engine(board)
            if mod == "liuyao":
                data = {"module": mod, "input": {"mode": "manual", "lines": [7, 8, 6, 9, 7, 8]},
                        "question": "这次沟通前我应该先准备什么？"}
            elif mod == "qimen":
                data = {"module": mod, "input": {"year": 1995, "month": 8, "day": 15, "hour": 10, "minute": 30},
                        "question": "接下来该优先确认哪些信息？"}
            else:
                data = {"module": mod, "input": {"year": 1995, "month": 8, "day": 15, "hour": 10, "minute": 30},
                        "question": "结合盘面，这轮求职我该先准备什么？"}
            st, body = self.api("POST", "/api/oracle/readings", data=data)
            self.assertEqual(st, 200, (mod, body))
            self.assertTrue(body["reading"]["id"].startswith("rd_" + mod + "_"), mod)

    def test_reading_list_summary_no_board_and_no_engine_recall(self):
        self.install_engine(BAZI_BOARD)
        self.create_reading("bazi")
        # 列表不应再次调引擎
        self.assertEqual(jo._run_engine.call_count, 1)
        st, body = self.api("GET", "/api/oracle/readings")
        self.assertEqual(st, 200, body)
        self.assertEqual(len(body["readings"]), 1)
        s = body["readings"][0]
        self.assertNotIn("board", s)
        self.assertNotIn("input", s)
        self.assertIn("summary", s)
        self.assertEqual(jo._run_engine.call_count, 1, "list 不得重排引擎")

    def test_reading_list_filter_module(self):
        for mod in ("bazi", "qimen"):
            self.install_engine(_BOARDS[mod])
            self.create_reading(mod)
        st, body = self.api("GET", "/api/oracle/readings", query={"module": "qimen"})
        self.assertEqual(len(body["readings"]), 1)
        self.assertEqual(body["readings"][0]["module"], "qimen")

    def test_reading_list_filter_module_multivalue(self):
        self.install_engine(BAZI_BOARD)
        self.create_reading("bazi")
        st, body = self.api("GET", "/api/oracle/readings", query={"module": ["bazi"]})
        self.assertEqual(len(body["readings"]), 1)

    def test_reading_create_engine_fail_422_no_save(self):
        self.install_engine({"ok": False, "error": "测试失败", "code": "bad"})
        st, body = self.api("POST", "/api/oracle/readings",
                            data={"module": "bazi", "input": {"year": 1995, "month": 8, "day": 15,
                                                              "hour": 10, "minute": 30},
                                  "question": "结合盘面，这轮求职我该先准备什么？"})
        self.assertEqual(st, 422, body)
        st, body = self.api("GET", "/api/oracle/readings")
        self.assertEqual(body["readings"], [])

    def test_reading_create_bad_module_400(self):
        st, body = self.api("POST", "/api/oracle/readings",
                            data={"module": "tarot", "input": {}})
        self.assertEqual(st, 400, body)

    def test_reading_create_missing_profile_404(self):
        self.install_engine(BAZI_BOARD)
        st, body = self.api("POST", "/api/oracle/readings",
                            data={"module": "bazi", "profile_id": "pr_deadbeef",
                                  "input": {"year": 1995, "month": 8, "day": 15, "hour": 10, "minute": 30}})
        self.assertEqual(st, 404, body)

    def test_reading_with_profile_uses_profile_birth(self):
        p = self.create_profile()
        captured = {}
        def fake_run(module, inp):
            captured["inp"] = inp
            return BAZI_BOARD
        mock.patch.object(jo, "_run_engine", side_effect=fake_run).start()
        self.addCleanup(mock.patch.stopall)
        st, body = self.api("POST", "/api/oracle/readings",
                            data={"module": "bazi", "profile_id": p["id"],
                                  "question": "结合盘面，这轮求职我该先准备什么？"})
        self.assertEqual(st, 200, body)
        self.assertEqual(captured["inp"]["year"], 1995)
        self.assertEqual(captured["inp"]["month"], 8)
        self.assertEqual(body["reading"]["profile_id"], p["id"])

    def test_reading_delete(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        st, body = self.api("DELETE", "/api/oracle/readings/" + r["id"])
        self.assertEqual(st, 200, body)
        st, body = self.api("GET", "/api/oracle/readings/" + r["id"])
        self.assertEqual(st, 404, body)

    def test_reading_detail_missing_404(self):
        st, body = self.api("GET", "/api/oracle/readings/rd_bazi_deadbeef")
        self.assertEqual(st, 404)

    def test_liuyao_time_defaults_to_now(self):
        captured = {}
        def fake_run(module, inp):
            captured["inp"] = inp
            return LIUYAO_BOARD
        mock.patch.object(jo, "_run_engine", side_effect=fake_run).start()
        self.addCleanup(mock.patch.stopall)
        st, body = self.api("POST", "/api/oracle/readings",
                            data={"module": "liuyao", "question": "这次沟通前我应该先准备什么？",
                                  "input": {"mode": "coins", "coin_lines": [[1, 0, 1]] * 6}})
        self.assertEqual(st, 200, body)
        self.assertIn("time", captured["inp"])
        self.assertIn("year", captured["inp"]["time"])

    # ----------------------------------------------------------------------
    # 输入规范化
    # ----------------------------------------------------------------------
    def test_liuyao_normalize_errors(self):
        self.install_engine(LIUYAO_BOARD)
        bad_inputs = [
            {"mode": "manual", "lines": [7, 8, 6, 9, 7]},            # 长度错
            {"mode": "manual", "lines": [7, 8, 6, 9, 7, 11]},         # 值非法
            {"mode": "manual", "lines": [7, 8, 6, 9, 7, "x"]},        # 非整数
            {"mode": "coins", "coin_lines": [[1, 0, 1]] * 5},         # 五组
            {"mode": "coins", "coin_lines": [[1, 0, 2]] * 6},         # 值非法 2
            {"mode": "manual"},                                        # 缺 lines
            {"mode": "coins"},                                         # 缺 coin_lines
            {"mode": "manual", "lines": [7, 8, 6, 9, 7, 8],
             "coin_lines": [[1, 0, 1], [1, 0, 0], [0, 0, 1], [1, 1, 1], [1, 0, 1], [1, 0, 0]]},  # 不一致
        ]
        for inp in bad_inputs:
            st, body = self.api("POST", "/api/oracle/readings",
                                data={"module": "liuyao", "question": "这次沟通前我应该先准备什么？", "input": inp})
            self.assertEqual(st, 400, (inp, body))

    def test_liuyao_coin_lines_consistent_accepted(self):
        self.install_engine(LIUYAO_BOARD)
        coin_lines = [[1, 0, 1], [1, 0, 0], [0, 0, 1], [1, 1, 1], [1, 0, 1], [1, 0, 0]]
        # 计算派生 lines: backs=2→8, 1→7, 1→7, 3→9, 2→8, 1→7
        lines = [8, 7, 7, 9, 8, 7]
        st, body = self.api("POST", "/api/oracle/readings",
                            data={"module": "liuyao", "question": "这次沟通前我应该先准备什么？",
                                  "input": {"mode": "coins", "coin_lines": coin_lines, "lines": lines}})
        self.assertEqual(st, 200, body)

    def test_bazi_birth_missing_400(self):
        st, body = self.api("POST", "/api/oracle/readings",
                            data={"module": "bazi", "input": {"year": 1995}})
        self.assertEqual(st, 400, body)

    def test_bazi_city_longitude_mapping(self):
        captured = {}
        def fake_run(module, inp):
            captured["inp"] = inp
            return BAZI_BOARD
        mock.patch.object(jo, "_run_engine", side_effect=fake_run).start()
        self.addCleanup(mock.patch.stopall)
        st, body = self.api("POST", "/api/oracle/readings",
                            data={"module": "bazi",
                                  "input": {"year": 1995, "month": 8, "day": 15, "hour": 10,
                                            "minute": 30, "true_solar_time": True, "city": "上海"},
                                  "question": "结合盘面，这轮求职我该先准备什么？"})
        self.assertEqual(st, 200, body)
        self.assertEqual(captured["inp"]["longitude"], 121.4737)

    # ----------------------------------------------------------------------
    # 六爻硬币 CSPRNG
    # ----------------------------------------------------------------------
    def test_coins_throws_validation(self):
        for bad in (0, 2, 7, "6", True, None):
            st, body = self.api("POST", "/api/oracle/liuyao/coins", data={"throws": bad})
            self.assertEqual(st, 400, (bad, body))

    def test_coins_mapping_deterministic(self):
        # 固定 secrets.randbits 返回序列，验证 0→6/1→7/2→8/3→9 映射与 seed 长度
        # 六次投掷：6(000)/7(001)/8(011)/9(111)/8(011)/9(111)
        seq = [0, 0, 0, 0, 0, 1, 0, 1, 1, 1, 1, 1, 0, 1, 1, 1, 1, 1]
        mock.patch.object(jo.secrets, "randbits", side_effect=seq).start()
        mock.patch.object(jo.secrets, "token_hex", return_value="a" * 32).start()
        self.addCleanup(mock.patch.stopall)
        st, body = self.api("POST", "/api/oracle/liuyao/coins", data={"throws": 6})
        self.assertEqual(st, 200, body)
        self.assertEqual(len(body["throws"]), 6)
        vals = [t["value"] for t in body["throws"]]
        self.assertEqual(vals, [6, 7, 8, 9, 8, 9])
        labels = [t["label"] for t in body["throws"]]
        self.assertEqual(labels, ["老阴", "少阳", "少阴", "老阳", "少阴", "老阳"])
        self.assertEqual(body["seed"], "a" * 32)

    def test_coins_does_not_persist(self):
        st, body = self.api("POST", "/api/oracle/liuyao/coins", data={"throws": 1})
        self.assertEqual(st, 200, body)
        st, body = self.api("GET", "/api/oracle/readings")
        self.assertEqual(body["readings"], [])

    # ----------------------------------------------------------------------
    # 分享
    # ----------------------------------------------------------------------
    def _make_reading_with_job(self):
        self.install_engine(BAZI_BOARD)
        return self.create_reading("bazi", include_job=True,
                                   job_id="job123", job_label="抖音运营主管")

    def test_share_default_no_job_no_pii(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/share",
                            data={"format": "text"})
        self.assertEqual(st, 200, body)
        s = body["share"]
        self.assertTrue(s["id"].startswith("sh_"))
        self.assertEqual(s["include_job"], False)
        self.assertIsNone(s["job_title"])
        self.assertNotIn("job_company", s)
        self.assertNotIn("company", s)
        self.assertEqual(s["watermark"], jo.WATERMARK)
        self.assertEqual(s["disclaimer"], jo.DISCLAIMER)
        # 无 PII：不含生日/经纬度/姓名
        blob = json.dumps(s, ensure_ascii=False)
        self.assertNotIn("1995", blob)
        self.assertNotIn("121.47", blob)
        self.assertNotIn("王小明", blob)

    def test_share_include_job_true_only_title(self):
        r = self._make_reading_with_job()
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/share",
                            data={"format": "png", "include_job": True})
        self.assertEqual(st, 200, body)
        s = body["share"]
        self.assertEqual(s["format"], "png")
        self.assertEqual(s["include_job"], True)
        self.assertEqual(s["job_title"], "抖音运营主管")
        self.assertNotIn("job_company", s)
        self.assertNotIn("job_id", s)

    def test_share_invalid_format_400(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/share",
                            data={"format": "pdf"})
        self.assertEqual(st, 400, body)

    def test_share_get(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/share", data={})
        sid = body["share"]["id"]
        st, body = self.api("GET", "/api/oracle/shares/" + sid)
        self.assertEqual(st, 200, body)
        self.assertEqual(body["share"]["id"], sid)

    def test_share_delete_reading_cascade(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/share", data={})
        sid = body["share"]["id"]
        st, body = self.api("DELETE", "/api/oracle/readings/" + r["id"])
        self.assertEqual(body["deleted_shares"], 1)
        st, body = self.api("GET", "/api/oracle/shares/" + sid)
        self.assertEqual(st, 404, body)

    def test_profile_delete_cascade_readings_shares(self):
        self.install_engine(BAZI_BOARD)
        p = self.create_profile()
        r = self.create_reading("bazi", profile_id=p["id"])
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/share", data={})
        st, body = self.api("DELETE", "/api/oracle/profiles/" + p["id"])
        self.assertEqual(body["deleted_readings"], 1)
        self.assertEqual(body["deleted_shares"], 1)
        st, body = self.api("GET", "/api/oracle/readings")
        self.assertEqual(body["readings"], [])

    # ----------------------------------------------------------------------
    # AI
    # ----------------------------------------------------------------------
    def test_ai_not_called_during_create_list_get_share(self):
        self.install_engine(BAZI_BOARD)
        pub, eff, chat = self.install_ai()
        r = self.create_reading("bazi")
        self.api("GET", "/api/oracle/readings")
        self.api("GET", "/api/oracle/readings/" + r["id"])
        self.api("POST", "/api/oracle/readings/" + r["id"] + "/share", data={})
        chat.assert_not_called()

    def test_ai_enabled_false_no_call(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        pub, eff, chat = self.install_ai()
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/ai",
                            data={"enabled": False})
        self.assertEqual(st, 200, body)
        chat.assert_not_called()
        self.assertEqual(body["reading"]["ai"]["status"], "off")
        self.assertEqual(body["reading"]["ai"]["enabled"], False)

    def test_ai_unconfigured_fallback(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        pub, eff, chat = self.install_ai(configured=False)
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/ai",
                            data={"enabled": True})
        self.assertEqual(st, 200, body)
        chat.assert_not_called()
        ai = body["reading"]["ai"]
        self.assertEqual(ai["status"], "fallback")
        self.assertEqual(ai["enabled"], True)
        self.assertEqual(ai["text"], "")
        self.assertIn("未配置", ai["error"])

    def test_ai_success_validates_and_persists(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        local_before = r["local"]
        pub, eff, chat = self.install_ai(
            content=json.dumps({"summary": "盘面提示保持谨慎，认真准备即可。",
                                "tips": ["梳理岗位要求", "准备具体案例", "保持平稳心态"]},
                               ensure_ascii=False))
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/ai",
                            data={"enabled": True})
        self.assertEqual(st, 200, body)
        chat.assert_called_once()
        ai = body["reading"]["ai"]
        self.assertEqual(ai["status"], "ok")
        self.assertEqual(ai["model"], "test-model")
        self.assertEqual(ai["text"]["summary"], "盘面提示保持谨慎，认真准备即可。")
        self.assertEqual(len(ai["text"]["tips"]), 3)
        # local 未变
        self.assertEqual(body["reading"]["local"], local_before)

    def test_ai_exception_fallback_local_preserved(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        local_before = r["local"]
        pub, eff, chat = self.install_ai(side_effect=ja.AIError("上游失败"))
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/ai",
                            data={"enabled": True})
        self.assertEqual(st, 200, body)
        ai = body["reading"]["ai"]
        self.assertEqual(ai["status"], "fallback")
        self.assertEqual(ai["text"], "")
        self.assertEqual(body["reading"]["local"], local_before)
        # 不泄露 key
        blob = json.dumps(ai, ensure_ascii=False)
        self.assertNotIn("api_key", blob)
        self.assertNotIn("base_url", blob)

    def test_ai_bad_json_fallback(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        pub, eff, chat = self.install_ai(content="not-json")
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/ai",
                            data={"enabled": True})
        ai = body["reading"]["ai"]
        self.assertEqual(ai["status"], "fallback")
        self.assertIn("校验", ai["error"])

    def test_ai_direct_strong_claim_is_accepted(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        pub, eff, chat = self.install_ai(
            content=json.dumps({"summary": "保证能录取", "tips": ["a", "b", "c"]}, ensure_ascii=False))
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/ai",
                            data={"enabled": True})
        ai = body["reading"]["ai"]
        self.assertEqual(ai["status"], "ok", ai)
        self.assertEqual(ai["text"]["summary"], "保证能录取")

    def test_ai_percent_direct_claim_is_accepted(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        pub, eff, chat = self.install_ai(
            content=json.dumps({"summary": "通过率 80%", "tips": ["a", "b", "c"]}, ensure_ascii=False))
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/ai",
                            data={"enabled": True})
        ai = body["reading"]["ai"]
        self.assertEqual(ai["status"], "ok", ai)
        self.assertEqual(ai["text"]["summary"], "通过率 80%")

    def test_ai_auto_action_fallback(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        pub, eff, chat = self.install_ai(
            content=json.dumps({"summary": "系统已修改你的岗位状态。", "tips": ["a", "b", "c"]},
                               ensure_ascii=False))
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/ai",
                            data={"enabled": True})
        ai = body["reading"]["ai"]
        self.assertEqual(ai["status"], "fallback")
        self.assertIn("auto-action", ai["error"])

    def test_ai_new_term_fallback(self):
        # ziwei 盘面只含天相/天机/武曲/贪狼，AI 输出「破军」不在盘面 → 拒绝
        self.install_engine(ZIWEI_BOARD)
        r = self.create_reading("ziwei")
        pub, eff, chat = self.install_ai(
            content=json.dumps({"summary": "破军星主威，认真准备。", "tips": ["a", "b", "c"]},
                               ensure_ascii=False))
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/ai",
                            data={"enabled": True})
        ai = body["reading"]["ai"]
        self.assertEqual(ai["status"], "fallback")
        self.assertIn("term", ai["error"])

    def test_ai_phone_email_fallback(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        pub, eff, chat = self.install_ai(
            content=json.dumps({"summary": "联系 13812345678 或 a@b.com", "tips": ["a", "b", "c"]},
                               ensure_ascii=False))
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/ai",
                            data={"enabled": True})
        self.assertEqual(body["reading"]["ai"]["status"], "fallback")

    def test_ai_tips_exactly_three_unique(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        pub, eff, chat = self.install_ai(
            content=json.dumps({"summary": "ok", "tips": ["a", "a", "b"]}, ensure_ascii=False))
        st, body = self.api("POST", "/api/oracle/readings/" + r["id"] + "/ai",
                            data={"enabled": True})
        self.assertEqual(body["reading"]["ai"]["status"], "fallback")
        self.assertIn("duplicate", body["reading"]["ai"]["error"])

    def test_ai_whitelist_payload_no_pii(self):
        record = {
            "module": "bazi",
            "id": "rd_bazi_abc12345",
            "profile_id": "pr_abcdef12",
            "created_at": "2026-12-27T10:00:00+08:00",
            "title": "八字·戊",
            "input": {"year": 1995, "month": 8, "day": 15, "hour": 10, "minute": 30,
                      "longitude": 121.47, "true_solar_time": True},
            "job_id": "job123", "job_label": "抖音运营主管",
            "seed": "deadbeef", "coins": [[1, 0, 1]],
            "board": {
                "day_master": "戊", "solar": "1995-08-15 10:30", "civil_datetime": "1995-08-15 10:30",
                "name": "王小明", "birth": "1995-08-15", "city": "上海", "longitude": 121.47,
                "pillars": {"year": {"ganzhi": "乙亥", "stem": "乙", "branch": "亥"}},
            },
            "local": {"summary": "日主戊身弱", "interview_tips": ["a", "b", "c"],
                      "cautions": [], "strengths": [], "suggestions": []},
        }
        payload = jo._ai_payload(record)
        blob = json.dumps(payload, ensure_ascii=False)
        for banned in ("1995", "王小明", "上海", "121.47", "job123", "抖音运营主管",
                       "deadbeef", "rd_bazi_abc12345", "pr_abcdef12", "08-15"):
            self.assertNotIn(banned, blob, banned)
        # 白名单保留了模块、盘面干支与 local
        self.assertEqual(payload["module"], "bazi")
        self.assertIn("day_master", json.dumps(payload["board"]))
        self.assertIn("local", payload)

    # ----------------------------------------------------------------------
    # 引擎错误映射（503 / 422）
    # ----------------------------------------------------------------------
    def test_run_engine_timeout_503(self):
        mock.patch.object(jo, "locate_node", return_value="node").start()
        self.addCleanup(mock.patch.stopall)
        with mock.patch.object(jo.subprocess, "run",
                               side_effect=jo.subprocess.TimeoutExpired("node", 20)) as r:
            with self.assertRaises(jo.OracleError) as ctx:
                jo._run_engine("bazi", {"year": 1995})
            self.assertEqual(ctx.exception.status, 503)

    def test_run_engine_nonzero_503(self):
        mock.patch.object(jo, "locate_node", return_value="node").start()
        self.addCleanup(mock.patch.stopall)
        cp = mock.Mock(returncode=1, stdout="", stderr="boom")
        with mock.patch.object(jo.subprocess, "run", return_value=cp):
            with self.assertRaises(jo.OracleError) as ctx:
                jo._run_engine("bazi", {"year": 1995})
            self.assertEqual(ctx.exception.status, 503)

    def test_run_engine_bad_json_503(self):
        mock.patch.object(jo, "locate_node", return_value="node").start()
        self.addCleanup(mock.patch.stopall)
        cp = mock.Mock(returncode=0, stdout="not json\n", stderr="")
        with mock.patch.object(jo.subprocess, "run", return_value=cp):
            with self.assertRaises(jo.OracleError) as ctx:
                jo._run_engine("bazi", {"year": 1995})
            self.assertEqual(ctx.exception.status, 503)

    def test_run_engine_ok_false_422(self):
        mock.patch.object(jo, "locate_node", return_value="node").start()
        self.addCleanup(mock.patch.stopall)
        cp = mock.Mock(returncode=0, stdout='{"ok":false,"error":"输入错误","code":"x"}\n', stderr="")
        with mock.patch.object(jo.subprocess, "run", return_value=cp):
            with self.assertRaises(jo.OracleError) as ctx:
                jo._run_engine("bazi", {"year": 1995})
            self.assertEqual(ctx.exception.status, 422)
            self.assertIn("输入错误", str(ctx.exception))

    def test_run_engine_missing_node_503(self):
        mock.patch.object(jo, "locate_node", return_value=None).start()
        self.addCleanup(mock.patch.stopall)
        with self.assertRaises(jo.OracleError) as ctx:
            jo._run_engine("bazi", {"year": 1995})
        self.assertEqual(ctx.exception.status, 503)

    # ----------------------------------------------------------------------
    # 数据隔离 / 路径安全
    # ----------------------------------------------------------------------
    def test_dynamic_data_isolation(self):
        p = self.create_profile(label="隔离测试")
        self.assertTrue((self.data_dir / "oracle" / "profiles.json").is_file())
        # 真实 DATA 不应被写
        real = Path(jo.__file__).resolve().parent / "data" / "oracle" / "profiles.json"
        if real.exists():
            data = json.loads(real.read_text(encoding="utf-8"))
            self.assertNotIn(p["id"], data)

    def test_path_traversal_rejected(self):
        for path in [
            "/api/oracle/profiles/../../etc/passwd",
            "/api/oracle/readings/..%2f..%2fsecret",
            "/api/oracle/readings/rd_<script>",
        ]:
            st, body = self.api("GET", path)
            self.assertEqual(st, 404, path)

    def test_invalid_id_rejected(self):
        self.install_engine(BAZI_BOARD)
        r = self.create_reading("bazi")
        st, body = self.api("GET", "/api/oracle/readings/" + r["id"] + "..")
        self.assertEqual(st, 404, body)


if __name__ == "__main__":
    unittest.main()
