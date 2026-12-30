# -*- coding: utf-8 -*-
"""本轮四模块升级的 Python 侧回归：新输入字段校验、AI 术语白名单与六爻事实审计。

全部合成数据、临时 data；只调用本地引擎与后端构造，不调用真实 AI/网络。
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


class OracleUpgradeMainTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="oracle-upgrade-main-")
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.object(jo, "DATA", Path(self._tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        _, p = jo.handle_api(
            "POST", "/api/oracle/profiles", {},
            {"label": "王小明", "gender": "female", "calendar": "solar",
             "birth": "1995-08-16", "time": "02:00", "birth_place": "上海",
             "true_solar_time": False, "zi_mode": "zichu"}, True)
        self.assertTrue(p.get("ok"), p)
        self.profile_id = p["profile"]["id"]

    # ---- 输入白名单 -------------------------------------------------------
    def test_birth_input_keys_include_upgrade_fields(self):
        for key in ("school", "target_year", "transit_year", "transit_month",
                    "liuri_start", "liuri_days", "pan_type", "pan_style"):
            self.assertIn(key, jo._BIRTH_INPUT_KEYS, key)

    def test_ziwei_school_and_target_year_validation(self):
        base = {"year": 1995, "month": 8, "day": 16, "hour": 2, "minute": 0,
                "calendar": "solar", "gender": "female"}
        ok = jo._normalize_input("ziwei", dict(base, school="zhongzhou", target_year=2027), None)
        self.assertEqual(ok.get("school"), "zhongzhou")
        self.assertEqual(ok.get("target_year"), 2027)
        # 缺省不写入扩展键，保持旧口径。
        legacy = jo._normalize_input("ziwei", dict(base), None)
        self.assertNotIn("school", legacy)
        self.assertNotIn("target_year", legacy)
        for bad in ("helo", "", "中州", 123, True):
            with self.subTest(school=bad):
                with self.assertRaises(jo.OracleError) as ctx:
                    jo._normalize_input("ziwei", dict(base, school=bad), None)
                self.assertEqual(ctx.exception.code, "school_invalid")
        for bad in (1899, 2201, 2027.5, True, "二〇二七"):
            with self.subTest(target_year=bad):
                with self.assertRaises(jo.OracleError) as ctx:
                    jo._normalize_input("ziwei", dict(base, target_year=bad), None)
                self.assertEqual(ctx.exception.code, "target_year_invalid")

    def test_bazi_transit_and_liuri_validation(self):
        base = {"year": 1995, "month": 8, "day": 16, "hour": 2, "minute": 0,
                "calendar": "solar", "gender": "female"}
        ok = jo._normalize_input("bazi", dict(base, transit_year=2027, transit_month=3,
                                               liuri_start="2027-03-01", liuri_days=3), None)
        self.assertEqual((ok.get("transit_year"), ok.get("transit_month"),
                          ok.get("liuri_start"), ok.get("liuri_days")), (2027, 3, "2027-03-01", 3))
        legacy = jo._normalize_input("bazi", dict(base), None)
        for key in ("transit_year", "transit_month", "liuri_start", "liuri_days"):
            self.assertNotIn(key, legacy)
        bad_cases = [
            ({"transit_year": 1899}, "transit_invalid"),
            ({"transit_year": "二零二七"}, "transit_invalid"),
            ({"transit_year": 2027, "transit_month": 13}, "transit_invalid"),
            ({"transit_year": 2027, "transit_month": 0}, "transit_invalid"),
            ({"transit_year": 2027, "liuri_start": "2027-02-30"}, "liuri_invalid"),
            ({"transit_year": 2027, "liuri_start": "2027/03/01"}, "liuri_invalid"),
            ({"transit_year": 2027, "liuri_days": 32}, "liuri_invalid"),
            ({"transit_year": 2027, "liuri_days": 0}, "liuri_invalid"),
            ({"transit_month": 3}, "transit_invalid"),
            ({"liuri_start": "2027-03-01"}, "liuri_invalid"),
        ]
        for extra, code in bad_cases:
            with self.subTest(extra=extra):
                with self.assertRaises(jo.OracleError) as ctx:
                    jo._normalize_input("bazi", dict(base, **extra), None)
                self.assertEqual(ctx.exception.code, code)

    def test_qimen_pan_type_and_style_validation(self):
        base = {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30}
        for pt in ("hour", "day", "month", "year"):
            ok = jo._normalize_input("qimen", dict(base, pan_type=pt), None)
            self.assertEqual(ok.get("pan_type"), pt)
        for ps in ("zhuan", "fei"):
            ok = jo._normalize_input("qimen", dict(base, pan_style=ps), None)
            self.assertEqual(ok.get("pan_style"), ps)
        legacy = jo._normalize_input("qimen", dict(base), None)
        self.assertNotIn("pan_type", legacy)
        self.assertNotIn("pan_style", legacy)
        for bad in ("hourly", "", "日盘", 1, True):
            with self.subTest(pan_type=bad):
                with self.assertRaises(jo.OracleError) as ctx:
                    jo._normalize_input("qimen", dict(base, pan_type=bad), None)
                self.assertEqual(ctx.exception.code, "pan_type_invalid")
        for bad in ("fly", "", "飞盘", 1, False):
            with self.subTest(pan_style=bad):
                with self.assertRaises(jo.OracleError) as ctx:
                    jo._normalize_input("qimen", dict(base, pan_style=bad), None)
                self.assertEqual(ctx.exception.code, "pan_style_invalid")

    # ---- AI 术语白名单 ---------------------------------------------------
    def test_new_terms_allowed_only_when_present_in_payload(self):
        rec = {
            "module": "liuyao", "local": {"summary": "本地提示"},
            "board": {"chart": {"primary": {"lines": []}, "changed": None}, "analysis": {},
                      "professional": {"sections": [
                          {"id": "timing-candidates", "title": "应期候选（地支触发条件，仅候选）",
                           "items": ["用神旬空，传统规则下关注填实或冲空；此处仅候选条件，不是应验日期。"]}
                      ], "notes": []}},
        }
        good = json.dumps({"summary": "盘面出现应期候选，可关注填实或冲空的条件。",
                           "tips": ["核对岗位职责原文", "准备一个具体案例", "留出复盘时间"]},
                          ensure_ascii=False)
        obj, reason = jo._validate_ai_output(good, rec)
        self.assertEqual(reason, "ok", reason)
        self.assertTrue(obj)
        bad = json.dumps({"summary": "盘面显示伏神逢值，出月再议，应期候选明确。",
                          "tips": ["核对岗位职责原文", "准备一个具体案例", "留出复盘时间"]},
                         ensure_ascii=False)
        obj, reason = jo._validate_ai_output(bad, rec)
        self.assertIsNone(obj)
        self.assertTrue(reason.startswith("term:"), reason)
        # 其他模块新增术语也只在盘面真实出现时放行：八字语境的岁运并临未出现在 payload 即被拦。
        rec_bazi = {"module": "bazi", "local": {"summary": "本地提示"},
                    "board": {"professional": {"sections": [{"id": "transit", "title": "岁运",
                                                              "items": ["流年与月柱的十神关系。"]}]}}}
        bad_bazi = json.dumps({"summary": "命盘出现岁运并临，可作参考。",
                               "tips": ["核对岗位职责原文", "准备一个具体案例", "留出复盘时间"]},
                              ensure_ascii=False)
        obj, reason = jo._validate_ai_output(bad_bazi, rec_bazi)
        self.assertIsNone(obj)
        self.assertEqual(reason, "term:岁运并临")

    def test_new_lexicon_terms_exist_for_each_module(self):
        for term in ("岁运并临", "天乙贵人", "大限四化", "来因宫", "飞盘", "天显时格", "应期候选"):
            joined = (jo._BAZI_PRO_TERMS + jo._ZW_PRO_TERMS + jo._QIMEN_PRO_TERMS + jo._LY_PRO_TERMS)
            self.assertIn(term, joined, term)

    # ---- 六爻事实审计 -----------------------------------------------------
    def _liuyao_rec(self):
        lines = [
            {"position": 1, "liuqin": "父母", "shiYing": None},
            {"position": 2, "liuqin": "兄弟", "shiYing": "世"},
            {"position": 3, "liuqin": "子孙", "shiYing": None},
            {"position": 4, "liuqin": "妻财", "shiYing": None},
            {"position": 5, "liuqin": "官鬼", "shiYing": "应"},
            {"position": 6, "liuqin": "父母", "shiYing": None},
        ]
        return {"module": "liuyao", "local": {"summary": "本地"},
                "board": {"chart": {"primary": {"lines": lines}, "changed": None}, "analysis": {},
                          "professional": {"useSpirit": {"liuqin": "官鬼"}}}}

    def test_liuyao_fact_audit_catches_wrong_positions(self):
        rec = self._liuyao_rec()
        self.assertEqual(jo._audit_liuyao_facts("二爻为世爻，五爻为应爻，用神取官鬼。", rec), [])
        errs = jo._audit_liuyao_facts("二爻为应爻，初爻为妻财，用神取妻财。", rec)
        joined = "|".join(errs)
        self.assertIn("世应:二爻非应爻（实为世）", joined)
        self.assertIn("六亲:初爻为妻财（实为父母）", joined)
        self.assertIn("用神:妻财（实为官鬼）", joined)

    def test_liuyao_fact_audit_ignores_negation_and_candidates(self):
        rec = self._liuyao_rec()
        for ok in ("用神取官鬼或妻财，供对照。", "用神取父母与官鬼两种候选。",
                   "并非初爻为妻财的排法。", "二爻不是应爻。", "用神取官鬼。"):
            with self.subTest(text=ok):
                self.assertEqual(jo._audit_liuyao_facts(ok, rec), [])

    def test_validate_ai_output_fails_on_wrong_liuyao_fact(self):
        rec = self._liuyao_rec()
        payload = json.dumps({"summary": "初爻为妻财，可关注现实沟通节奏。",
                              "tips": ["核对岗位职责原文", "准备一个具体案例", "留出复盘时间"]},
                             ensure_ascii=False)
        obj, reason = jo._validate_ai_output(payload, rec)
        self.assertIsNone(obj)
        self.assertTrue(reason.startswith("fact:"), reason)

    # ---- HTTP 层：新字段被拒时不创建读数 --------------------------------
    def test_invalid_new_fields_rejected_via_http(self):
        cases = [
            ("ziwei", {"year": 1995, "month": 8, "day": 16, "hour": 2, "minute": 0,
                       "calendar": "solar", "gender": "female", "school": "bad"}, "school_invalid"),
            ("bazi", {"year": 1995, "month": 8, "day": 16, "hour": 2, "minute": 0,
                      "calendar": "solar", "gender": "female", "transit_month": 13}, "transit_invalid"),
            ("qimen", {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30,
                       "pan_type": "bad"}, "pan_type_invalid"),
        ]
        for module, inp, code in cases:
            with self.subTest(module=module):
                st, body = jo.handle_api(
                    "POST", "/api/oracle/readings", {},
                    {"module": module, "profile_id": self.profile_id,
                     "question": "这次沟通前该核对什么？", "input": inp}, True)
                self.assertEqual(st, 400, body)
                self.assertEqual(body.get("code"), code)
                self.assertIn(code.split("_")[0], json.dumps(body, ensure_ascii=False))

    # ---- 引擎端到端（依赖各模块引擎升级） --------------------------------
    def _create(self, module, inp):
        st, body = jo.handle_api(
            "POST", "/api/oracle/readings", {},
            {"module": module, "profile_id": self.profile_id,
             "question": "这次与招聘方沟通前，我该先核对什么？", "input": inp}, True)
        self.assertEqual(st, 200, body)
        self.assertTrue(body.get("ok"), body)
        return body["reading"]

    def test_bazi_transit_reading_end_to_end(self):
        r = self._create("bazi", {
            "year": 1995, "month": 8, "day": 16, "hour": 2, "minute": 0,
            "calendar": "solar", "gender": "female", "zi_mode": "zichu",
            "transit_year": 2027, "transit_month": 3, "liuri_start": "2027-03-01", "liuri_days": 3})
        self.assertEqual(r["input"].get("transit_year"), 2027)
        self.assertIn("professional", r["board"])
        ids = [s.get("id") for s in r["board"]["professional"].get("sections", [])]
        self.assertIn("dayun-liunian", ids, ids)
        blob = json.dumps(r["board"]["professional"], ensure_ascii=False)
        self.assertIn("2027", blob)
        self.assertTrue(r.get("local", {}).get("summary"))

    def test_ziwei_school_and_target_year_reading_end_to_end(self):
        r = self._create("ziwei", {
            "year": 1995, "month": 8, "day": 16, "hour": 2, "minute": 0,
            "calendar": "solar", "gender": "female", "school": "zhongzhou", "target_year": 2027})
        self.assertEqual(r["input"].get("school"), "zhongzhou")
        self.assertEqual(r["input"].get("target_year"), 2027)
        prof = r["board"]["professional"]
        ids = [s.get("id") for s in prof.get("sections", [])]
        self.assertIn("yunxian", ids, ids)
        self.assertEqual(r["board"].get("algorithm"), "zhongzhou", r["board"].get("algorithm"))
        blob = json.dumps(prof, ensure_ascii=False)
        self.assertIn("中州派", blob)

    def test_qimen_pan_and_style_reading_end_to_end(self):
        r = self._create("qimen", {
            "year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30,
            "pan_type": "day", "pan_style": "fei"})
        self.assertEqual(r["input"].get("pan_type"), "day")
        self.assertEqual(r["input"].get("pan_style"), "fei")
        board = r["board"]
        self.assertEqual(board.get("pan_type"), "day")
        self.assertEqual(board.get("pan_style"), "fei")
        self.assertIn("professional", board)

    def test_qimen_fei_board_differs_from_zhuan_board(self):
        hour = {"year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30}
        zhuan = self._create("qimen", dict(hour, pan_style="zhuan"))["board"]
        fei = self._create("qimen", dict(hour, pan_style="fei"))["board"]
        self.assertNotEqual(json.dumps(zhuan.get("palaces"), sort_keys=True, ensure_ascii=False),
                            json.dumps(fei.get("palaces"), sort_keys=True, ensure_ascii=False))

    def test_qimen_day_uses_day_pillar_as_ref(self):
        r = self._create("qimen", {
            "year": 2026, "month": 12, "day": 27, "hour": 11, "minute": 30, "pan_type": "day"})
        board = r["board"]
        self.assertEqual(board.get("pan_type"), "day")
        self.assertEqual(board.get("ref_ganzhi"), board["four_pillars"]["day"])


if __name__ == "__main__":
    unittest.main()
