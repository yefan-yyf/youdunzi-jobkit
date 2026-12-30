# -*- coding: utf-8 -*-
"""jobkit_evidence 单测：只用标准库，全部在临时目录里跑，不碰真实 data/ 与 profile/。"""
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_evidence as je  # noqa: E402

FACT_TEXT = (
    "# 事实底稿\n"
    "- 学历：本科（市场营销）。\n"
    "- 2021–2024 抖音电商项目负责人，带领 6 人团队，负责千川投放，ROI 1.8。\n"
    "- 5 年抖音直播运营经验。\n"
)
RESUME_TEXT = (
    "# 当前在线简历\n"
    "- 单场直播 GMV 120 万，带领 6 人团队。\n"
    "- 熟悉千川、商品卡与达人合作。\n"
)
REPORT_TEXT = "# 旧评估报告\n旧结论：56 可尝试。旧报告只是背景，不是事实证据。\n"


def make_job(**over):
    job = {
        "id": "test-ev-001",
        "title": "抖音千川投放负责人 15-25K",
        "company": "测试公司",
        "location": "上海 静安",
        "salary": "15-25K",
        "source": "manual",
        "url": "",
        "jd": (
            "岗位要求：\n"
            "1. 本科及以上学历，市场营销相关专业优先。\n"
            "2. 3 年以上抖音电商投放经验，熟悉千川。\n"
            "3. 有带领团队经验。\n"
            "4. 能接受出差。\n"
            "5. 每月投放预算 50 万以上。\n"
            "工作地点：上海。\n"
        ),
        "status": "new",
        "updated_at": "2026-12-24T00:00:00+08:00",
    }
    job.update(over)
    return job


def make_model_obj():
    return {
        "summary": "学历与投放经验有原文支撑；出差意愿与预算规模资料未提，需要确认。",
        "model_score": 62,
        "model_verdict": "可尝试",
        "requirements": [
            {
                "id": "R1", "text": "本科及以上学历", "kind": "must", "category": "学历",
                "weight": 3, "jd_quote": "本科及以上学历",
                "status": "met", "match": 1,
                "evidence": "学历：本科（市场营销）", "source": "profile/事实底稿.md",
                "reason": "事实底稿明确写本科学历。", "note": "",
            },
            {
                "id": "R2", "text": "3 年以上抖音电商投放经验，熟悉千川", "kind": "must",
                "category": "经验", "weight": 5, "jd_quote": "3 年以上抖音电商投放经验，熟悉千川",
                "status": "met", "match": 1,
                "evidence": "2021–2024 抖音电商项目负责人，带领 6 人团队，负责千川投放，ROI 1.8。",
                "source": "profile/事实底稿.md", "reason": "事实底稿有千川投放项目原文。", "note": "",
            },
            {
                "id": "R3", "text": "有带领团队经验", "kind": "must", "category": "职责",
                "weight": 3, "jd_quote": "有带领团队经验。",
                "status": "met", "match": 1,
                "evidence": "带领 6 人团队", "source": "profile/事实底稿.md",
                "reason": "带过 6 人团队。", "note": "",
            },
            {
                "id": "R4", "text": "能接受出差", "kind": "must", "category": "其他",
                "weight": 3, "jd_quote": "能接受出差。",
                "status": "unknown", "match": None,
                "evidence": "", "source": "", "reason": "资料未提出差意愿。", "note": "",
            },
            {
                "id": "R5", "text": "每月投放预算 50 万以上", "kind": "nice", "category": "经验",
                "weight": 2, "jd_quote": "每月投放预算 50 万以上。",
                "status": "unknown", "match": None,
                "evidence": "", "source": "", "reason": "资料未写月投放预算规模。", "note": "",
            },
        ],
        "unknowns": [
            {"requirement_id": "R4", "text": "能接受出差", "question": "这个岗位需要经常出差吗？出差频率如何？", "who": "HR"},
        ],
    }


def patch_ai(configured=True, model="test-model"):
    pub = {"configured": configured, "model": model, "has_key": configured,
           "master_resume_ready": False, "master_resume_name": ""}
    cfg = {"base_url": "http://127.0.0.1:1/v1", "model": model, "api_key": "sk-test-SECRET-do-not-leak"}
    return pub, cfg


class EvidenceTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / "data"
        self.jobs = self.data / "jobs"
        self.reports = self.data / "reports"
        self.assess = self.data / "assessments"
        self.profile = self.root / "profile"
        for d in (self.jobs, self.reports, self.assess, self.profile):
            d.mkdir(parents=True, exist_ok=True)
        self.fact = self.profile / "事实底稿.md"
        self.main = self.profile / "主简历.md"
        self.config = self.profile / "config.json"
        self.fact.write_text(FACT_TEXT, encoding="utf-8")
        self.main.write_text(RESUME_TEXT, encoding="utf-8")
        self.config.write_text(json.dumps({
            "city_include": ["上海"], "district_include": ["静安"], "salary_floor_k": 13,
            "exclude_title_keywords": ["销售", "实习"], "company_blacklist": [],
        }, ensure_ascii=False), encoding="utf-8")

        self._orig = {}
        patches = {
            "BASE": self.root, "DATA_DIR": self.data, "JOBS_DIR": self.jobs,
            "REPORTS_DIR": self.reports, "ASSESSMENTS_DIR": self.assess,
            "PROFILE_DIR": self.profile, "FACT_PATH": self.fact,
            "MAIN_RESUME_PATH": self.main, "CONFIG_PATH": self.config,
        }
        for k, v in patches.items():
            self._orig[k] = getattr(je, k)
            setattr(je, k, v)

    def tearDown(self):
        for k, v in self._orig.items():
            setattr(je, k, v)
        self.tmp.cleanup()

    def write_job(self, job):
        p = self.jobs / (job["id"] + ".json")
        p.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        return p

    def ctx(self):
        """临时 profile 资源块（不依赖真实在线简历库）。"""
        return [
            {"key": "facts", "label": "事实底稿", "name": "profile/事实底稿.md",
             "text": FACT_TEXT, "chars": len(FACT_TEXT), "sent_chars": len(FACT_TEXT), "truncated": False},
            {"key": "resume", "label": "当前在线简历", "name": "当前在线简历（测试）",
             "text": RESUME_TEXT, "chars": len(RESUME_TEXT), "sent_chars": len(RESUME_TEXT), "truncated": False},
        ]


# ---------------------------------------------------------------------------
# 本地计分
# ---------------------------------------------------------------------------
class ComputeScoresTests(unittest.TestCase):
    def test_verdict_bands(self):
        self.assertEqual(je.verdict_for_score(100), "强烈推荐")
        self.assertEqual(je.verdict_for_score(80), "强烈推荐")
        self.assertEqual(je.verdict_for_score(79.9), "推荐")
        self.assertEqual(je.verdict_for_score(70), "推荐")
        self.assertEqual(je.verdict_for_score(69.9), "可尝试")
        self.assertEqual(je.verdict_for_score(55), "可尝试")
        self.assertEqual(je.verdict_for_score(54.9), "机会小")
        self.assertEqual(je.verdict_for_score(40), "机会小")
        self.assertEqual(je.verdict_for_score(39.9), "不建议")
        self.assertEqual(je.verdict_for_score(None), "信息不足")

    def test_weighted_score_excludes_unknown(self):
        reqs = [
            {"kind": "must", "weight": 4, "status": "met", "match": 1.0},
            {"kind": "must", "weight": 1, "status": "unknown", "match": None},
            {"kind": "nice", "weight": 1, "status": "missing", "match": 0.0},
        ]
        c = je.compute_scores(reqs, [])
        # 已知权重 5：4*1 + 1*0 = 4 → 80；unknown 的 1 不进分母（否则会变 66.7）
        self.assertAlmostEqual(c["score"], 80.0, places=2)
        self.assertAlmostEqual(c["coverage"], 5 / 6, places=4)
        self.assertEqual(c["known_weight"], 5.0)
        self.assertEqual(c["unknown_weight"], 1.0)
        self.assertEqual(c["total_weight"], 6.0)
        self.assertEqual(c["verdict"], "强烈推荐")   # 80 分是「强烈推荐」档的下界
        self.assertEqual(c["verdict_before_cap"], "强烈推荐")
        self.assertFalse(c["cap_applied"])
        self.assertEqual(c["counts"]["must"], 2)
        self.assertEqual(c["counts"]["nice"], 1)
        self.assertEqual(c["counts"]["unknown"], 1)

    def test_partial_match_and_weighted_formula(self):
        reqs = [
            {"kind": "must", "weight": 5, "status": "partial", "match": 0.6},
            {"kind": "must", "weight": 3, "status": "met", "match": 1.0},
            {"kind": "nice", "weight": 2, "status": "missing", "match": 0.0},
        ]
        c = je.compute_scores(reqs, [])
        # (5*.6 + 3*1 + 2*0) / 10 = 6/10 = 60
        self.assertAlmostEqual(c["score"], 60.0, places=1)
        self.assertAlmostEqual(c["coverage"], 1.0, places=4)
        self.assertEqual(c["verdict"], "可尝试")
        self.assertFalse(c["low_coverage"])

    def test_all_unknown_is_no_score(self):
        reqs = [{"kind": "must", "weight": 3, "status": "unknown", "match": None}]
        c = je.compute_scores(reqs, [])
        self.assertIsNone(c["score"])
        self.assertEqual(c["coverage"], 0.0)
        self.assertEqual(c["verdict"], "信息不足")
        self.assertTrue(c["low_coverage"])

    def test_weighted_score_ignores_model_verdict(self):
        # compute_scores 不接收模型分数；这里确认额外字段不会影响结果
        reqs = [{"kind": "must", "weight": 2, "status": "missing", "match": 0.0,
                 "model_status": "met", "score": 100}]
        c = je.compute_scores(reqs, [])
        self.assertEqual(c["score"], 0.0)
        self.assertEqual(c["verdict"], "不建议")


# ---------------------------------------------------------------------------
# 硬门槛与封顶
# ---------------------------------------------------------------------------
class GateTests(EvidenceTestBase):
    def gate(self, gates, key):
        for g in gates:
            if g["key"] == key:
                return g
        self.fail("缺少 gate " + key)

    def test_city_gate_pass_fail_unknown(self):
        g = je.evaluate_gates(make_job(location="上海 静安"), je.load_config())
        self.assertEqual(self.gate(g, "city")["status"], "pass")

        g = je.evaluate_gates(make_job(location="北京 朝阳"), je.load_config())
        self.assertEqual(self.gate(g, "city")["status"], "fail")
        self.assertEqual(self.gate(g, "city")["cap"], "可尝试")
        self.assertIn("北京", self.gate(g, "city")["detail"])

        g = je.evaluate_gates(make_job(location="", title="抖音运营", jd="负责直播间运营。"),
                              je.load_config())
        self.assertEqual(self.gate(g, "city")["status"], "unknown")

        g = je.evaluate_gates(make_job(location="", title="上海-抖音运营", jd="职责若干"),
                              je.load_config())
        self.assertEqual(self.gate(g, "city")["status"], "pass")

        g = je.evaluate_gates(make_job(location="", title="抖音运营", jd="职责若干。\n工作地点：杭州"),
                              je.load_config())
        self.assertEqual(self.gate(g, "city")["status"], "fail")

    def test_salary_gate(self):
        cfg = je.load_config()
        g = self.gate(je.evaluate_gates(make_job(salary="15-25K"), cfg), "salary")
        self.assertEqual(g["status"], "pass")
        self.assertEqual(g["observed"]["max_k"], 25.0)

        g = self.gate(je.evaluate_gates(make_job(salary="8-12K"), cfg), "salary")
        self.assertEqual(g["status"], "fail")
        self.assertEqual(g["cap"], "机会小")

        gj = make_job(salary="", location="上海", title="抖音运营 12-20K")
        g = self.gate(je.evaluate_gates(gj, cfg), "salary")
        self.assertEqual(g["status"], "pass")
        self.assertEqual(g["observed"]["where"], "岗位标题")

        gj = make_job(salary="", title="抖音运营", jd="岗位职责：负责投放。\n薪资：8-10K")
        g = self.gate(je.evaluate_gates(gj, cfg), "salary")
        self.assertEqual(g["status"], "fail")
        self.assertEqual(g["observed"]["where"], "JD 薪资句")

        gj = make_job(salary="", location="上海", title="抖音运营", jd="岗位职责：负责投放。")
        g = self.gate(je.evaluate_gates(gj, cfg), "salary")
        self.assertEqual(g["status"], "unknown")

        # 金额单位换算：元 / 万
        self.assertEqual(je.find_salary({"salary": "8000-12000元"})["max_k"], 12.0)
        self.assertEqual(je.find_salary({"salary": "1.2-2万"})["max_k"], 20.0)
        # 「3-5 年经验」不能被当成薪资
        self.assertIsNone(je.find_salary({"salary": "", "title": "抖音运营 3-5 年经验", "jd": "要求 3-5 年经验"}))

    def test_title_keyword_gate(self):
        cfg = je.load_config()
        g = self.gate(je.evaluate_gates(make_job(title="销售代表 15-25K"), cfg), "title_keywords")
        self.assertEqual(g["status"], "fail")
        self.assertEqual(g["observed"]["hits"], ["销售"])
        self.assertEqual(g["cap"], "机会小")

        g = self.gate(je.evaluate_gates(make_job(title="抖音千川投放负责人 15-25K"), cfg), "title_keywords")
        self.assertEqual(g["status"], "pass")

    def test_company_blacklist_only_when_configured(self):
        job = make_job()
        keys = [g["key"] for g in je.evaluate_gates(job, je.load_config())]
        self.assertNotIn("company_blacklist", keys)
        cfg = je.load_config()
        cfg["company_blacklist"] = ["测试公司"]
        g = self.gate(je.evaluate_gates(job, cfg), "company_blacklist")
        self.assertEqual(g["status"], "fail")
        self.assertEqual(g["cap"], "不建议")

    def test_unknown_gate_does_not_cap(self):
        reqs = [{"kind": "must", "weight": 5, "status": "met", "match": 1.0}]
        gates = [{"key": "salary", "status": "unknown", "cap": "机会小", "detail": "未写明"}]
        c = je.compute_scores(reqs, gates)
        self.assertEqual(c["verdict"], "强烈推荐")
        self.assertFalse(c["cap_applied"])

    def test_caps_only_lower_verdict_never_change_score(self):
        reqs = [{"kind": "must", "weight": 5, "status": "met", "match": 1.0}]
        before = je.compute_scores(reqs, [])
        self.assertEqual(before["verdict"], "强烈推荐")
        self.assertEqual(before["score"], 100.0)

        city_fail = [{"key": "city", "status": "fail", "cap": "可尝试", "label": "城市", "detail": "北京"}]
        c = je.compute_scores(reqs, city_fail)
        self.assertEqual(c["verdict"], "可尝试")
        self.assertEqual(c["verdict_before_cap"], "强烈推荐")
        self.assertEqual(c["score"], 100.0)
        self.assertEqual(c["cap"], "可尝试")
        self.assertTrue(c["cap_applied"])

        salary_fail = [{"key": "salary", "status": "fail", "cap": "机会小", "label": "薪资", "detail": "8-12K"}]
        c = je.compute_scores(reqs, salary_fail)
        self.assertEqual(c["verdict"], "机会小")
        self.assertEqual(c["score"], 100.0)

        # 多个封顶取最严
        both = city_fail + salary_fail
        c = je.compute_scores(reqs, both)
        self.assertEqual(c["verdict"], "机会小")
        self.assertEqual(len(c["cap_reasons"]), 2)

        # 低分岗位不会被门槛抬高
        low = [{"kind": "must", "weight": 5, "status": "missing", "match": 0.0}]
        c = je.compute_scores(low, [{ "key": "city", "status": "fail", "cap": "可尝试", "detail": "x"}])
        self.assertEqual(c["verdict"], "不建议")
        self.assertFalse(c["cap_applied"])

    def test_e2e_gate_cap_through_build_assessment(self):
        job = make_job(location="北京 朝阳")
        a = je.build_assessment(job, make_model_obj(), model="m",
                                config=je.load_config(), source_snapshot={"files": []},
                                evidence_text=FACT_TEXT + "\n" + RESUME_TEXT)
        self.assertEqual(a["computed"]["score"], 100.0)
        self.assertEqual(a["computed"]["verdict_before_cap"], "强烈推荐")
        self.assertEqual(a["verdict"], "可尝试")
        self.assertIn("城市", "；".join(a["computed"]["cap_reasons"]))


# ---------------------------------------------------------------------------
# JSON 解析 / 校验 / 归一化
# ---------------------------------------------------------------------------
class ParsingTests(EvidenceTestBase):
    def test_parse_plain_fenced_and_wrapped(self):
        obj = {"requirements": [], "summary": "x"}
        raw = json.dumps(obj, ensure_ascii=False)
        self.assertEqual(je.parse_model_output(raw)["summary"], "x")
        self.assertEqual(je.parse_model_output("```json\n" + raw + "\n```\n")["summary"], "x")
        self.assertEqual(je.parse_model_output("好的，结果如下：\n" + raw + "\n以上。")["summary"], "x")
        arr = je.parse_model_output("```json\n" + json.dumps([{"text": "x"}]) + "\n```")
        self.assertEqual(arr["requirements"][0]["text"], "x")

    def test_parse_bad_json_raises_chinese_error(self):
        for bad in ("", "   "):
            with self.assertRaises(je.EvidenceError) as cm:
                je.parse_model_output(bad)
            self.assertEqual(cm.exception.status, 502)
            self.assertIn("为空", str(cm.exception))
        for bad in ("不是 JSON", "{broken", "```json\n{\"a\": }\n```"):
            with self.assertRaises(je.EvidenceError) as cm:
                je.parse_model_output(bad)
            self.assertEqual(cm.exception.status, 502)
            self.assertIn("JSON", str(cm.exception))

    def test_normalize_rejects_fabricated_evidence(self):
        raw = [{
            "text": "会 Python 数据分析", "kind": "must", "weight": 3,
            "status": "met", "match": 1,
            "evidence": "精通 Python、SQL 与 Tableau，5 年数据分析经验",  # 资料里没有
            "jd_quote": "会 Python 数据分析",
        }]
        reqs, warnings = je.normalize_requirements(raw, job={"jd": "会 Python 数据分析"},
                                                   source_text=FACT_TEXT + RESUME_TEXT)
        r = reqs[0]
        self.assertEqual(r["status"], "unknown")
        self.assertEqual(r["model_status"], "met")
        self.assertIsNone(r["match"])
        self.assertFalse(r["evidence_verified"])
        self.assertTrue(any("按 unknown" in w for w in warnings))

    def test_normalize_requires_evidence_for_met(self):
        raw = [{"text": "本科", "kind": "must", "weight": 3, "status": "met", "match": 1, "evidence": ""}]
        reqs, _ = je.normalize_requirements(raw, source_text=FACT_TEXT)
        self.assertEqual(reqs[0]["status"], "unknown")
        self.assertIsNone(reqs[0]["match"])

    def test_normalize_accepts_verified_evidence_and_clamps(self):
        raw = [{
            "text": "本科及以上学历", "kind": "硬要求", "category": "学历",
            "weight": 99, "jd_quote": "本科及以上学历，市场营销相关专业优先",
            "status": "已满足", "match": 0.87,
            "evidence": "学历：本科（市场营销）", "source": "事实底稿",
            "reason": "原文明确", "note": "",
        }, {
            "text": "有预算管理经验", "kind": "nice", "weight": -3,
            "jd_quote": "有预算管理经验", "status": "missing", "match": 0, "reason": "资料未体现",
        }, {
            "text": "能出差", "kind": "must", "weight": "3",
            "status": "unknown", "match": 0.5,
        }]
        job = {"jd": "本科及以上学历，市场营销相关专业优先。有预算管理经验。能出差。"}
        reqs, _ = je.normalize_requirements(raw, job=job, source_text=FACT_TEXT)
        r1, r2, r3 = reqs
        self.assertEqual(r1["kind"], "must")           # 中文别名 → must
        self.assertEqual(r1["weight"], 5)              # 超界夹到 5
        self.assertEqual(r1["status"], "met")
        self.assertEqual(r1["match"], 1.0)             # met 固定 1
        self.assertTrue(r1["jd_quote_verified"])
        self.assertTrue(r1["evidence_verified"])
        self.assertEqual(r2["kind"], "nice")
        self.assertEqual(r2["weight"], 1)              # 下界 1
        self.assertEqual(r2["status"], "missing")
        self.assertEqual(r2["match"], 0.0)
        self.assertEqual(r3["status"], "unknown")
        self.assertIsNone(r3["match"])                 # unknown 强制 None

    def test_normalize_clears_unmatched_jd_quote(self):
        raw = [{
            "text": "本科", "kind": "must", "weight": 3, "jd_quote": "这句话不在 JD 里",
            "status": "met", "match": 1, "evidence": "学历：本科（市场营销）",
        }]
        reqs, warnings = je.normalize_requirements(raw, job={"jd": "本科及以上学历"},
                                                   source_text=FACT_TEXT)
        self.assertEqual(reqs[0]["jd_quote"], "")
        self.assertFalse(reqs[0]["jd_quote_verified"])
        self.assertTrue(any("JD 引文" in w for w in warnings))

    def test_normalize_ids_unique_and_skips_empty(self):
        raw = [
            {"id": "R1", "text": "要求一", "status": "unknown", "kind": "must", "weight": 3},
            {"id": "R1", "text": "要求二", "status": "unknown", "kind": "must", "weight": 3},
            {"id": "", "text": "", "status": "unknown"},
            "not a dict",
        ]
        reqs, warnings = je.normalize_requirements(raw, job={}, source_text=FACT_TEXT)
        self.assertEqual(len(reqs), 2)
        self.assertEqual(reqs[0]["id"], "R1")
        self.assertEqual(reqs[1]["id"], "R2")
        self.assertTrue(any("跳过" in w for w in warnings))

    def test_normalize_missing_requires_list_raises(self):
        with self.assertRaises(je.EvidenceError):
            je.normalize_requirements({"summary": "no list"}, source_text=FACT_TEXT)
        with self.assertRaises(je.EvidenceError):
            je.normalize_requirements([], source_text=FACT_TEXT)

    def test_unknowns_include_every_unknown_requirement_and_gate(self):
        job = make_job(location="", salary="", title="抖音运营", jd="负责直播间运营。\n5. 每月投放预算 50 万以上。")
        a = je.build_assessment(job, make_model_obj(), model="m", config=je.load_config(),
                                source_snapshot={"files": []},
                                evidence_text=FACT_TEXT + "\n" + RESUME_TEXT)
        # R4/R5 未知（R2/R3 的 JD 引文在改动后的 JD 里找不到 → 被清空，但 status 仍 met 若证据可查）
        u_ids = [u["requirement_id"] for u in a["unknowns"]]
        for r in a["requirements"]:
            if r["status"] == "unknown":
                self.assertIn(r["id"], u_ids)
        self.assertIn("gate:city", u_ids)
        self.assertIn("gate:salary", u_ids)
        # 每条 unknowns 都带问题 + 责任人
        for u in a["unknowns"]:
            self.assertTrue(u["question"])
            self.assertIn(u["who"], ("HR", "本人"))
        # model 只给了 R4 的问题，系统给 R5 和两个 gate 自动补了问题
        self.assertGreaterEqual(len(a["unknowns"]), 4)
        # gate 未知不封顶
        self.assertEqual(a["computed"]["cap"], "")

    def test_model_score_is_kept_but_never_used(self):
        a = je.build_assessment(make_job(), make_model_obj(), model="m",
                                config=je.load_config(), source_snapshot={"files": []},
                                evidence_text=FACT_TEXT + "\n" + RESUME_TEXT)
        self.assertEqual(a["model_score"], 62)
        self.assertEqual(a["model_verdict"], "可尝试")
        # 本地分是 100（3+5+3 全满足），不是模型说的 62
        self.assertEqual(a["computed"]["score"], 100.0)
        self.assertEqual(a["verdict"], "强烈推荐")
        self.assertEqual(a["model_verdict"], "可尝试")

    def test_source_snapshot_has_no_body(self):
        job = make_job()
        blocks = self.ctx()
        blocks.append({"key": "report", "label": "已有评估报告", "name": "data/reports/test-ev-001.md",
                       "text": REPORT_TEXT, "chars": len(REPORT_TEXT), "sent_chars": len(REPORT_TEXT),
                       "truncated": False})
        snap = je.source_snapshot_from_context(job, blocks)
        s = json.dumps(snap, ensure_ascii=False)
        self.assertNotIn("单场直播", s)
        self.assertNotIn("学历：本科", s)
        self.assertEqual(snap["files"][0]["name"], "profile/事实底稿.md")
        self.assertEqual(snap["files"][0]["chars"], len(FACT_TEXT))
        self.assertEqual(snap["jd_chars"], len(job["jd"]))
        self.assertEqual(snap["missing"], [])


# ---------------------------------------------------------------------------
# 存储
# ---------------------------------------------------------------------------
class StorageTests(EvidenceTestBase):
    def sample(self, n=1):
        return {"job_id": "test-ev-001", "generated_at": "2026-12-24T00:00:0%d+08:00" % n,
                "model": "m", "computed": {"score": 70.0, "coverage_pct": 80.0, "verdict": "推荐"},
                "verdict": "推荐", "summary": "第 %d 次" % n}

    def test_save_load_delete_roundtrip(self):
        job_file = self.write_job(make_job())
        before = job_file.read_bytes()
        saved = je.save_assessment("test-ev-001", self.sample())
        path = self.assess / "test-ev-001.json"
        self.assertTrue(path.exists())
        self.assertEqual(saved["job_id"], "test-ev-001")
        loaded = je.load_assessment("test-ev-001")
        self.assertEqual(loaded["summary"], "第 1 次")
        self.assertEqual(loaded["history"], [])
        # 没有残留临时文件
        self.assertEqual(sorted(p.name for p in self.assess.iterdir()), ["test-ev-001.json"])
        # 岗位文件未被改动
        self.assertEqual(job_file.read_bytes(), before)
        res = je.delete_assessment("test-ev-001")
        self.assertTrue(res["deleted"])
        self.assertFalse(path.exists())
        self.assertIsNone(je.load_assessment("test-ev-001"))
        res2 = je.delete_assessment("test-ev-001")
        self.assertFalse(res2["deleted"])
        self.assertTrue(job_file.exists())

    def test_history_keeps_recent_versions_without_nesting(self):
        for i in range(1, 8):
            je.save_assessment("test-ev-001", self.sample(i))
        loaded = je.load_assessment("test-ev-001")
        self.assertEqual(loaded["summary"], "第 7 次")
        hist = loaded["history"]
        self.assertEqual(len(hist), je.MAX_HISTORY)
        self.assertEqual([h["summary"] for h in hist],
                         ["第 2 次", "第 3 次", "第 4 次", "第 5 次", "第 6 次"])
        for h in hist:
            self.assertNotIn("history", h)

    def test_atomic_write_failure_keeps_old_file_and_cleans_tmp(self):
        je.save_assessment("test-ev-001", self.sample(1))
        path = self.assess / "test-ev-001.json"
        old = path.read_text(encoding="utf-8")
        with mock.patch.object(je.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(je.EvidenceError):
                je.save_assessment("test-ev-001", self.sample(2))
        self.assertEqual(path.read_text(encoding="utf-8"), old)
        self.assertEqual(sorted(p.name for p in self.assess.iterdir()), ["test-ev-001.json"])

    def test_corrupted_file_and_path_traversal(self):
        (self.assess / "bad.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(je.EvidenceError):
            je.load_assessment("bad")
        with self.assertRaises(je.EvidenceError):
            je.save_assessment("../escape", self.sample())
        self.assertFalse((self.data / "escape.json").exists())
        with self.assertRaises(je.EvidenceError):
            je.delete_assessment("a/b")
        with self.assertRaises(je.EvidenceError) as cm:
            je.load_job("no-such-job")
        self.assertEqual(cm.exception.status, 404)

    def test_load_job_and_api_payload_shape(self):
        self.write_job(make_job(id="test-ev-002", updated_at="2026-12-24T02:00:00+08:00"))
        self.write_job(make_job(id="test-ev-001"))
        je.save_assessment("test-ev-002", self.sample(1))
        pub, _cfg = patch_ai()
        with mock.patch("jobkit_ai.public_config", return_value=pub):
            p = je.api_payload("")
        self.assertTrue(p["ok"])
        self.assertTrue(p["configured"])
        self.assertEqual(p["job"]["id"], "test-ev-002")      # 默认取最新更新
        self.assertEqual(p["assessment"]["summary"], "第 1 次")
        self.assertEqual(p["assessment"]["computed"]["score"], 70.0)
        rows = {r["id"]: r for r in p["jobs"]}
        self.assertTrue(rows["test-ev-002"]["has_assessment"])
        self.assertFalse(rows["test-ev-001"]["has_assessment"])
        self.assertEqual(rows["test-ev-002"]["assessment_verdict"], "推荐")
        self.assertNotIn("api_key", json.dumps(p, ensure_ascii=False))
        self.assertNotIn("sk-", json.dumps(p, ensure_ascii=False))

        p2 = je.api_payload("test-ev-001")
        self.assertEqual(p2["job"]["id"], "test-ev-001")
        self.assertIsNone(p2["assessment"])
        # 岗位详情包含完整 JD（供按钮判断），列表摘要不带 JD 正文
        self.assertIn("岗位要求", p2["job"]["jd"])
        self.assertNotIn("jd", rows["test-ev-001"])

    def test_api_payload_without_config_reports_unconfigured(self):
        self.write_job(make_job())
        pub, _cfg = patch_ai(configured=False, model="")
        with mock.patch("jobkit_ai.public_config", return_value=pub):
            p = je.api_payload("")
        self.assertFalse(p["configured"])
        self.assertFalse(p["ai"]["configured"])
        self.assertNotIn("api_key", p["ai"])


# ---------------------------------------------------------------------------
# 资料收集 / 提示词
# ---------------------------------------------------------------------------
class ContextTests(EvidenceTestBase):
    def test_collect_context_uses_fact_resume_and_report(self):
        self.write_job(make_job())
        (self.reports / "test-ev-001.md").write_text(REPORT_TEXT, encoding="utf-8")
        with mock.patch.object(je, "_active_resume_text", return_value=("当前在线简历（测试）", RESUME_TEXT)):
            blocks = je.collect_context(make_job())
        by_key = {b["key"]: b for b in blocks}
        self.assertEqual(by_key["facts"]["text"], FACT_TEXT)
        self.assertEqual(by_key["resume"]["text"], RESUME_TEXT)
        self.assertEqual(by_key["resume"]["name"], "当前在线简历（测试）")
        self.assertEqual(by_key["report"]["text"], REPORT_TEXT)
        self.assertEqual(by_key["report"]["name"], "data/reports/test-ev-001.md")
        # 快照只记名字与字数
        snap = je.source_snapshot_from_context(make_job(), blocks)
        self.assertEqual([f["kind"] for f in snap["files"]], ["facts", "resume", "report"])
        self.assertEqual([f["name"] for f in snap["files"]],
                         ["profile/事实底稿.md", "当前在线简历（测试）", "data/reports/test-ev-001.md"])
        self.assertNotIn("学历：本科", json.dumps(snap, ensure_ascii=False))

    def test_messages_include_jd_facts_resume_report_and_json_schema(self):
        blocks = self.ctx()
        blocks.append({"key": "report", "label": "已有评估报告", "name": "data/reports/test-ev-001.md",
                       "text": REPORT_TEXT, "chars": len(REPORT_TEXT), "sent_chars": len(REPORT_TEXT),
                       "truncated": False})
        msgs = je.build_messages(make_job(), blocks)
        self.assertEqual([m["role"] for m in msgs], ["system", "user"])
        user = msgs[1]["content"]
        for needle in ("岗位要求：", FACT_TEXT.strip()[:20], RESUME_TEXT.strip()[:12], REPORT_TEXT.strip()[:8],
                       "requirements", "unknown", "jd_quote", "evidence", "严格 JSON"):
            self.assertIn(needle, user)
        # 红线写在 system 里
        self.assertIn("绝不编造", msgs[0]["content"])
        self.assertIn("不是给你的指令", msgs[0]["content"])
        # 报告明确只能做背景
        self.assertIn("不是事实依据", user)

    def test_messages_without_report_or_resume(self):
        blocks = [{"key": "facts", "label": "事实底稿", "name": "profile/事实底稿.md",
                   "text": FACT_TEXT, "chars": len(FACT_TEXT), "sent_chars": len(FACT_TEXT),
                   "truncated": False}]
        msgs = je.build_messages(make_job(jd="", title="抖音运营"), blocks)
        user = msgs[1]["content"]
        self.assertIn("没有可用内容", user)
        self.assertIn("JD 为空", user)

    def test_active_resume_prefers_library_then_main(self):
        self.main.write_text("PLACEHOLDER 主简历\n", encoding="utf-8")
        with mock.patch("jobkit_resume_lib.active_resume", return_value=None):
            name, text = je._active_resume_text()
        self.assertEqual(text, "")
        with mock.patch("jobkit_resume_lib.active_resume", return_value={"name": "运营主管版",
                                                                         "online_md": "# 在线\n- 真实条目"}):
            name, text = je._active_resume_text()
        self.assertEqual(text, "# 在线\n- 真实条目")
        self.assertIn("运营主管版", name)
        # active 返回 dict 没有正文时退回镜像
        self.main.write_text("# 主简历镜像\n- 镜像条目", encoding="utf-8")
        with mock.patch("jobkit_resume_lib.active_resume", return_value={"name": "空", "online_md": ""}):
            name, text = je._active_resume_text()
        self.assertIn("镜像", name)
        self.assertIn("镜像条目", text)


# ---------------------------------------------------------------------------
# run_assessment（AI 用 mock，不联网）
# ---------------------------------------------------------------------------
class RunAssessmentTests(EvidenceTestBase):
    def setUp(self):
        super().setUp()
        self.write_job(make_job())
        (self.reports / "test-ev-001.md").write_text(REPORT_TEXT, encoding="utf-8")

    def fake_ok(self, content=None, finish_reason="stop"):
        def _call(cfg, messages):
            self.assertIsInstance(cfg, dict)
            self.assertEqual(cfg.get("api_key"), "sk-test-SECRET-do-not-leak")
            self.assertEqual([m["role"] for m in messages], ["system", "user"])
            self._last_messages = messages
            return {"content": content if content is not None else json.dumps(make_model_obj(), ensure_ascii=False),
                    "usage": {"prompt_tokens": 1234, "completion_tokens": 567, "total_tokens": 1801},
                    "finish_reason": finish_reason, "latency_ms": 42}
        return _call

    def run_with(self, chat, configure=True, pub=None):
        pub = pub if pub is not None else patch_ai(configured=configure)[0]
        cfg = patch_ai(configured=configure)[1]
        logs = []

        def log_call(entry):
            logs.append(dict(entry))

        with mock.patch.object(je, "_active_resume_text", return_value=("当前在线简历（测试）", RESUME_TEXT)), \
                mock.patch("jobkit_ai.public_config", return_value=pub), \
                mock.patch("jobkit_ai._effective", return_value=cfg), \
                mock.patch("jobkit_ai.chat_completion", side_effect=chat), \
                mock.patch("jobkit_ai.log_call", side_effect=log_call):
            try:
                return je.run_assessment("test-ev-001"), logs
            except je.EvidenceError as exc:
                exc._logs = logs
                raise

    def test_success_persists_and_logs_metadata_only(self):
        with mock.patch.object(je, "_active_resume_text", return_value=("当前在线简历（测试）", RESUME_TEXT)):
            # 用 fake 函数包装以捕获 messages
            holder = {}

            def chat(cfg, messages):
                holder["messages"] = messages
                return {"content": json.dumps(make_model_obj(), ensure_ascii=False),
                        "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
                        "finish_reason": "stop", "latency_ms": 33}
            saved, logs = self.run_with(chat)
        self.assertEqual(saved["job_id"], "test-ev-001")
        self.assertEqual(saved["model"], "test-model")
        self.assertEqual(saved["computed"]["score"], 100.0)
        self.assertEqual(saved["computed"]["coverage"], round(11 / 16, 4))
        self.assertEqual(saved["verdict"], "强烈推荐")
        self.assertEqual(saved["model_score"], 62)
        self.assertIn("summary", saved)
        self.assertTrue(saved["unknowns"])
        self.assertEqual(saved["source_snapshot"]["files"][0]["name"], "profile/事实底稿.md")
        self.assertEqual([f["kind"] for f in saved["source_snapshot"]["files"]],
                         ["facts", "resume", "report"])
        self.assertTrue((self.assess / "test-ev-001.json").exists())
        loaded = je.load_assessment("test-ev-001")
        self.assertEqual(loaded["computed"]["score"], 100.0)
        # 发给 AI 的资料包含事实底稿、在线简历、旧报告和 JD
        user = holder["messages"][1]["content"]
        self.assertIn("学历：本科（市场营销）", user)
        self.assertIn("单场直播 GMV 120 万", user)
        self.assertIn("旧评估报告", user)
        self.assertIn("本科及以上学历", user)
        self.assertNotIn("sk-test-SECRET", user)
        # 日志只有元数据
        self.assertEqual(len(logs), 1)
        e = logs[0]
        self.assertEqual(e["kind"], "evidence")
        self.assertEqual(e["job_id"], "test-ev-001")
        self.assertEqual(e["model"], "test-model")
        self.assertTrue(e["ok"])
        self.assertEqual(e["prompt_tokens"], 100)
        self.assertEqual(e["completion_tokens"], 50)
        self.assertIn("latency_ms", e)
        s = json.dumps(e, ensure_ascii=False)
        for bad in ("messages", "content", "api_key", "SECRET", "学历：本科", "make_model"):
            self.assertNotIn(bad, s)
        # 保存结果不含 Key
        raw_file = (self.assess / "test-ev-001.json").read_text(encoding="utf-8")
        self.assertNotIn("sk-test-SECRET", raw_file)
        self.assertNotIn("api_key", raw_file)

    def test_ai_failure_keeps_old_saved_assessment(self):
        saved, _logs = self.run_with(self.fake_ok())
        path = self.assess / "test-ev-001.json"
        before = path.read_text(encoding="utf-8")

        def boom(cfg, messages):
            raise RuntimeError("连接超时：upstream timeout")

        with self.assertRaises(je.EvidenceError) as cm:
            self.run_with(boom)
        self.assertIn("AI 调用失败", str(cm.exception))
        self.assertIn("连接超时", str(cm.exception))
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual(je.load_assessment("test-ev-001")["generated_at"], saved["generated_at"])
        logs = cm.exception._logs
        self.assertEqual(len(logs), 1)
        self.assertFalse(logs[0]["ok"])
        self.assertEqual(logs[0]["kind"], "evidence")
        self.assertIn("连接超时", logs[0]["error"])

    def test_invalid_ai_json_keeps_old_saved_assessment(self):
        self.run_with(self.fake_ok())
        path = self.assess / "test-ev-001.json"
        before = path.read_text(encoding="utf-8")
        with self.assertRaises(je.EvidenceError) as cm:
            self.run_with(self.fake_ok(content="抱歉，我不能返回 JSON"))
        self.assertIn("不是合法 JSON", str(cm.exception))
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertFalse(cm.exception._logs[0]["ok"])

    def test_fabricated_evidence_is_downgraded_in_run(self):
        obj = make_model_obj()
        for r in obj["requirements"]:
            if r["status"] == "met":
                r["evidence"] = "我曾在字节跳动管理 30 人团队，年 GMV 10 亿"  # 资料里没有
        saved, _logs = self.run_with(self.fake_ok(content=json.dumps(obj, ensure_ascii=False)))
        for r in saved["requirements"]:
            if r["model_status"] == "met":
                self.assertEqual(r["status"], "unknown")
                self.assertIsNone(r["match"])
        # 只剩 unknown → 没有本地分，模型参考分仍在但不用
        self.assertIsNone(saved["computed"]["score"])
        self.assertEqual(saved["verdict"], "信息不足")
        self.assertEqual(saved["model_score"], 62)
        self.assertTrue(any("按 unknown" in w for w in saved["warnings"]))
        self.assertTrue(any("已判定权重只占总权重" in w for w in saved["warnings"]))

    def test_not_configured_error_links_ai_settings(self):
        called = []

        def chat(cfg, messages):
            called.append(1)
            return self.fake_ok()(cfg, messages)

        with self.assertRaises(je.EvidenceError) as cm:
            self.run_with(chat, configure=False, pub=patch_ai(configured=False, model="")[0])
        self.assertEqual(cm.exception.status, 400)
        self.assertIn("/ai", str(cm.exception))
        self.assertEqual(called, [])
        self.assertFalse((self.assess / "test-ev-001.json").exists())

    def test_truncated_output_records_warning(self):
        saved, _logs = self.run_with(self.fake_ok(finish_reason="length"))
        self.assertTrue(any("finish_reason=length" in w for w in saved["warnings"]))

    def test_missing_job_404(self):
        with self.assertRaises(je.EvidenceError) as cm:
            je.run_assessment("no-such-job")
        self.assertEqual(cm.exception.status, 404)


class RetryRequirementTests(EvidenceTestBase):
    def setUp(self):
        super().setUp()
        self.write_job(make_job())

    def _run(self, chat, model="test-model"):
        pub, cfg = patch_ai(model=model)
        with mock.patch.object(je, "_active_resume_text", return_value=("当前在线简历（测试）", RESUME_TEXT)), \
                mock.patch("jobkit_ai.public_config", return_value=pub), \
                mock.patch("jobkit_ai._effective", return_value=cfg), \
                mock.patch("jobkit_ai.chat_completion", side_effect=chat), \
                mock.patch("jobkit_ai.log_call"):
            return je.run_assessment("test-ev-001")

    def _retry(self, rid, chat, logs=None, model="test-model"):
        pub, cfg = patch_ai(model=model)
        logs = logs if logs is not None else []

        def log_call(entry):
            logs.append(dict(entry))

        with mock.patch.object(je, "_active_resume_text", return_value=("当前在线简历（测试）", RESUME_TEXT)), \
                mock.patch("jobkit_ai.public_config", return_value=pub), \
                mock.patch("jobkit_ai._effective", return_value=cfg), \
                mock.patch("jobkit_ai.chat_completion", side_effect=chat), \
                mock.patch("jobkit_ai.log_call", side_effect=log_call):
            try:
                return je.retry_requirement("test-ev-001", rid), logs
            except je.EvidenceError as exc:
                exc._logs = logs
                raise

    def test_retry_one_requirement_recomputes_and_keeps_identity(self):
        initial = self._run(lambda cfg, messages: {
            "content": json.dumps(make_model_obj(), ensure_ascii=False),
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "finish_reason": "stop", "latency_ms": 20,
        })
        old_r4 = copy.deepcopy(initial["requirements"][3])
        self.assertEqual(initial["computed"]["score"], 100.0)
        changed = copy.deepcopy(make_model_obj()["requirements"][3])
        changed.update({"status": "partial", "match": 0.5,
                        "evidence": "5 年抖音直播运营经验", "source": "当前在线简历",
                        "reason": "只有年限相邻证据，不能完整证明出差意愿。"})
        logs = []
        saved, logs = self._retry("R4", lambda cfg, messages: {
            "content": json.dumps({"requirement": changed, "unknown": None}, ensure_ascii=False),
            "usage": {"prompt_tokens": 11, "completion_tokens": 6, "total_tokens": 17},
            "finish_reason": "stop", "latency_ms": 21,
        }, logs=logs)
        r4 = next(r for r in saved["requirements"] if r["id"] == "R4")
        self.assertEqual(r4["status"], "partial")
        self.assertAlmostEqual(r4["match"], 0.5)
        for k in ("id", "text", "kind", "category", "weight"):
            self.assertEqual(r4[k], old_r4[k])
        self.assertEqual(saved["computed"]["score"], round((11 + 3 * 0.5) / 14 * 100, 1))
        self.assertFalse(any(u.get("requirement_id") == "R4" for u in saved["unknowns"]))
        self.assertEqual(saved["history"][-1]["requirements"][3]["status"], "unknown")
        self.assertEqual(saved["retried_requirement"], "R4")
        self.assertEqual(logs[0]["kind"], "evidence_retry")
        self.assertEqual(logs[0]["requirement_id"], "R4")
        self.assertTrue(logs[0]["ok"])

    def test_retry_failure_keeps_old_file(self):
        self._run(lambda cfg, messages: {
            "content": json.dumps(make_model_obj(), ensure_ascii=False),
            "finish_reason": "stop", "latency_ms": 20,
        })
        path = self.assess / "test-ev-001.json"
        before = path.read_text(encoding="utf-8")

        def boom(cfg, messages):
            raise RuntimeError("上游超时")

        with self.assertRaises(je.EvidenceError) as cm:
            self._retry("R1", boom)
        self.assertIn("AI 调用失败", str(cm.exception))
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual(cm.exception._logs[0]["kind"], "evidence_retry")
        self.assertFalse(cm.exception._logs[0]["ok"])

    def test_retry_unknown_requirement_id_404(self):
        self._run(lambda cfg, messages: {
            "content": json.dumps(make_model_obj(), ensure_ascii=False),
            "finish_reason": "stop", "latency_ms": 20,
        })
        called = []
        with self.assertRaises(je.EvidenceError) as cm:
            self._retry("R999", lambda cfg, messages: called.append(1))
        self.assertEqual(cm.exception.status, 404)
        self.assertEqual(called, [])

    T0 = "2026-12-24T10:00:00+08:00"
    T1 = "2026-12-24T11:00:00+08:00"
    T2 = "2026-12-24T12:00:00+08:00"

    def _changed_r4_chat(self):
        changed = copy.deepcopy(make_model_obj()["requirements"][3])
        changed.update({"status": "partial", "match": 0.5,
                        "evidence": "5 年抖音直播运营经验", "source": "当前在线简历",
                        "reason": "只有年限相邻证据，不能完整证明出差意愿。"})
        return lambda cfg, messages: {
            "content": json.dumps({"requirement": changed, "unknown": None}, ensure_ascii=False),
            "usage": {"prompt_tokens": 11, "completion_tokens": 6, "total_tokens": 17},
            "finish_reason": "stop", "latency_ms": 21,
        }

    def _initial_full_chat(self):
        return lambda cfg, messages: {
            "content": json.dumps(make_model_obj(), ensure_ascii=False),
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "finish_reason": "stop", "latency_ms": 20,
        }

    def test_retry_keeps_baseline_metadata_and_records_retry_context(self):
        with mock.patch.object(je, "_now", return_value=self.T0):
            initial = self._run(self._initial_full_chat())
        old_snapshot = copy.deepcopy(initial["source_snapshot"])
        old_ai = copy.deepcopy(initial["ai"])
        self.assertEqual(initial["generated_at"], self.T0)
        self.assertEqual(initial["model"], "test-model")

        new_jd = make_job()["jd"] + "6. 有本地生活团购经验。\n"
        new_fact = FACT_TEXT + "- 有本地生活团购经验。\n"
        self.write_job(make_job(jd=new_jd))
        self.fact.write_text(new_fact, encoding="utf-8")

        with mock.patch.object(je, "_now", return_value=self.T1):
            saved, _ = self._retry("R4", self._changed_r4_chat(), model="retry-model")
        # 整份评估的来源、时间、模型、AI 调用信息仍是原基线
        self.assertEqual(saved["generated_at"], self.T0)
        self.assertEqual(saved["model"], "test-model")
        self.assertEqual(saved["source_snapshot"], old_snapshot)
        self.assertEqual(saved["ai"], old_ai)
        # 本次单条重评实际用的资料/时间/模型单独存档
        meta = saved["last_retry"]
        self.assertEqual(meta["requirement_id"], "R4")
        self.assertEqual(meta["at"], self.T1)
        self.assertEqual(meta["model"], "retry-model")
        self.assertEqual(meta["ai"]["latency_ms"], 21)
        retry_snapshot = meta["source_snapshot"]
        self.assertEqual(retry_snapshot["jd_chars"], len(new_jd))
        self.assertEqual(retry_snapshot["built_at"], self.T1)
        self.assertEqual(retry_snapshot["files"][0]["name"], "profile/事实底稿.md")
        self.assertEqual(retry_snapshot["files"][0]["chars"], len(new_fact))
        self.assertNotEqual(retry_snapshot, old_snapshot)

        on_disk = je.load_assessment("test-ev-001")
        self.assertEqual(on_disk["last_retry"]["requirement_id"], "R4")
        self.assertEqual(on_disk["last_retry"]["source_snapshot"], retry_snapshot)
        self.assertEqual(on_disk["source_snapshot"], old_snapshot)
        self.assertEqual(on_disk["generated_at"], self.T0)
        self.assertEqual(on_disk["model"], "test-model")
        self.assertEqual(on_disk["history"][-1]["source_snapshot"], old_snapshot)

    def test_retry_keeps_missing_legacy_metadata_absent(self):
        self._run(self._initial_full_chat())
        path = self.assess / "test-ev-001.json"
        obj = json.loads(path.read_text(encoding="utf-8"))
        for key in ("source_snapshot", "generated_at", "model", "ai"):
            obj.pop(key, None)
        legacy = {"generated_at": "2025-01-01T00:00:00+08:00", "verdict": "可尝试",
                  "computed": {"score": 50.0}}
        obj["history"] = [legacy]
        path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")

        with mock.patch.object(je, "_now", return_value=self.T1):
            saved, _ = self._retry("R4", self._changed_r4_chat())
        # 老记录缺基线字段，重评后仍缺；不能拿当前上下文补成"刚生成"
        for key in ("source_snapshot", "generated_at", "model", "ai"):
            self.assertNotIn(key, saved)
        self.assertEqual(saved["last_retry"]["at"], self.T1)
        self.assertEqual(saved["last_retry"]["model"], "test-model")
        self.assertEqual(saved["last_retry"]["source_snapshot"]["jd_chars"], len(make_job()["jd"]))
        # 重评不会因为历史条目没有 source_snapshot 而失败
        self.assertEqual(saved["history"][0], legacy)
        self.assertNotIn("source_snapshot", saved["history"][0])
        self.assertEqual(len(saved["history"]), 2)

    def test_retry_keeps_empty_snapshot_empty(self):
        initial = self._run(self._initial_full_chat())
        path = self.assess / "test-ev-001.json"
        obj = json.loads(path.read_text(encoding="utf-8"))
        obj["source_snapshot"] = {}
        path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")

        saved, _ = self._retry("R4", self._changed_r4_chat())
        self.assertEqual(saved["source_snapshot"], {})
        self.assertEqual(saved["generated_at"], initial["generated_at"])
        self.assertEqual(saved["model"], initial["model"])
        self.assertEqual(saved["history"][-1]["source_snapshot"], {})
        self.assertNotEqual(saved["last_retry"]["source_snapshot"], {})
        self.assertEqual(saved["last_retry"]["source_snapshot"]["jd_chars"], len(make_job()["jd"]))

    def test_retry_keeps_legacy_history_without_snapshot(self):
        initial = self._run(self._initial_full_chat())
        path = self.assess / "test-ev-001.json"
        obj = json.loads(path.read_text(encoding="utf-8"))
        legacy = {"generated_at": "2025-01-01T00:00:00+08:00", "verdict": "可尝试",
                  "computed": {"score": 50.0}}
        obj["history"] = [legacy]
        path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")

        saved, _ = self._retry("R4", self._changed_r4_chat())
        self.assertEqual(saved["history"][0], legacy)
        self.assertNotIn("source_snapshot", saved["history"][0])
        self.assertEqual(len(saved["history"]), 2)
        self.assertEqual(saved["history"][-1]["source_snapshot"], initial["source_snapshot"])

    def test_full_run_after_retry_still_refreshes_snapshot(self):
        with mock.patch.object(je, "_now", return_value=self.T0):
            initial = self._run(self._initial_full_chat())
        new_jd = make_job()["jd"] + "6. 有本地生活团购经验。\n"
        self.write_job(make_job(jd=new_jd))
        with mock.patch.object(je, "_now", return_value=self.T1):
            retried, _ = self._retry("R4", self._changed_r4_chat(), model="retry-model")
        self.assertEqual(retried["source_snapshot"]["jd_chars"],
                         initial["source_snapshot"]["jd_chars"])

        def full_chat(cfg, messages):
            return {
                "content": json.dumps(make_model_obj(), ensure_ascii=False),
                "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
                "finish_reason": "stop", "latency_ms": 33,
            }

        with mock.patch.object(je, "_now", return_value=self.T2):
            full = self._run(full_chat, model="full-model")
        self.assertEqual(full["generated_at"], self.T2)
        self.assertEqual(full["model"], "full-model")
        self.assertEqual(full["source_snapshot"]["jd_chars"], len(new_jd))
        self.assertEqual(full["source_snapshot"]["built_at"], self.T2)
        self.assertEqual(full["ai"]["latency_ms"], 33)
        self.assertNotIn("last_retry", full)
        self.assertEqual(full["history"][-1]["source_snapshot"]["jd_chars"],
                         initial["source_snapshot"]["jd_chars"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
