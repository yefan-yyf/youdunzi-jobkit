# -*- coding: utf-8 -*-
"""全改 2/4 回归：AI 凭据绑定 origin、HTTPS 强制、开场白最小化与联系方式脱敏。

全部使用临时目录 / 合成文本与 mock：不读写正式 data/profile，不发真实网络请求，
不调用真实模型。运行：python3 -B -m unittest tests.test_fullfix_ai -q
"""
import json
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_ai as ja  # noqa: E402


class _AiBase(unittest.TestCase):
    """把所有落盘路径切到临时目录，并给当前在线简历一个可替换的合成来源。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "profile").mkdir()
        (self.root / "data").mkdir()
        self.current_resume = {}
        patches = [
            mock.patch.object(ja, "BASE", self.root),
            mock.patch.object(ja, "PROFILE", self.root / "profile"),
            mock.patch.object(ja, "DATA", self.root / "data"),
            mock.patch.object(ja, "CONFIG_PATH", self.root / "data" / "ai_config.json"),
            mock.patch.object(ja, "LOG_PATH", self.root / "data" / "ai_log.jsonl"),
            mock.patch.object(ja, "_current_resume", new=lambda: self.current_resume),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)


class OriginAndUrlPolicyTests(_AiBase):
    def test_origin_normalization(self):
        cases = {
            "https://API.Example.com:443/v1": "https://api.example.com:443",
            "https://api.example.com/v2/chat/completions": "https://api.example.com:443",
            "http://127.0.0.1:8000/v1": "http://127.0.0.1:8000",
            "http://127.0.0.1/v1": "http://127.0.0.1:80",
            "HTTP://LOCALHOST:11434/v1": "http://localhost:11434",
            "http://[::1]:7860/v1": "http://[::1]:7860",
            " https://api.example.com/v1/ ": "https://api.example.com:443",
            "not a url": "",
            "ftp://example.com/v1": "",
        }
        for raw, expected in cases.items():
            self.assertEqual(ja._origin_of(raw), expected, raw)
        self.assertEqual(ja._origin_of("https://api.example.com:8443/v1"),
                         "https://api.example.com:8443")

    def test_remote_plain_http_is_rejected_and_loopback_http_allowed(self):
        allowed = [
            "https://api.example.com/v1",
            "https://api.example.com:8443/v1/",
            "http://127.0.0.1:8000/v1",
            "http://127.0.0.2:9/v1",
            "http://localhost:11434/v1/",
            "http://[::1]:8000/v1",
            "http://[::ffff:127.0.0.1]:8000/v1",
        ]
        for url in allowed:
            self.assertEqual(ja._check_base_url(url), url.rstrip("/"), url)

        rejected = [
            "http://api.example.com/v1",
            "http://localhost.evil.com/v1",
            "http://127.0.0.1.evil.com/v1",
            "http://192.168.1.20/v1",
            "ftp://api.example.com/v1",
            "http://user:pass@api.example.com/v1",
            "http://api.example.com:99999/v1",
            "https://",
        ]
        for url in rejected:
            with self.assertRaises(ja.AIError, msg=url) as cm:
                ja._check_base_url(url)
            self.assertEqual(cm.exception.status, 400, url)

    def test_chat_completion_blocks_remote_http_before_opening(self):
        cfg = {"base_url": "http://api.example.com/v1", "model": "m", "api_key": "sk-test"}
        with mock.patch.object(ja, "_open_url") as op:
            with self.assertRaises(ja.AIError):
                ja.chat_completion(cfg, [{"role": "user", "content": "hi"}])
        op.assert_not_called()

    def test_secure_redirect_handler(self):
        handler = ja._SafeRedirectHandler()

        def req(url):
            return urllib.request.Request(
                url, data=b"{}", headers={"Authorization": "Bearer sk-test", "Content-Type": "application/json"})

        # HTTPS -> HTTP 降级必须拒绝（即使同主机）。
        with self.assertRaises(ja.AIError) as cm:
            handler.redirect_request(
                req("https://api.example.com/v1/chat/completions"), None, 302, "Found", {},
                "http://api.example.com/v1/chat/completions")
        self.assertIn("降级", str(cm.exception))
        self.assertEqual(cm.exception.status, 502)

        # 跨 origin（含 https -> https）必须拒绝，不能把 Bearer/资料带走。
        for target in ("https://evil.example/v1/chat/completions",
                       "https://api.example.com:8443/v1/chat/completions",
                       "https://127.0.0.1:8000/v1/chat/completions"):
            with self.assertRaises(ja.AIError, msg=target) as cm:
                handler.redirect_request(
                    req("https://api.example.com/v1/chat/completions"), None, 302, "Found", {},
                    target)
            self.assertEqual(cm.exception.status, 502)
            self.assertIn("来源", str(cm.exception))

        # 同 origin 的相对地址允许，并保留原请求头。
        new_req = handler.redirect_request(
            req("https://api.example.com/v1/chat/completions"), None, 302, "Found", {},
            "/v2/chat/completions")
        self.assertEqual(new_req.full_url, "https://api.example.com/v2/chat/completions")
        self.assertTrue(any("sk-test" in str(v) for v in new_req.headers.values()))

        # 回环 HTTP 的同 origin 重定向允许；换端口则是跨 origin。
        new_loop = handler.redirect_request(
            req("http://127.0.0.1:8000/v1/chat/completions"), None, 302, "Found", {},
            "/v2/chat/completions")
        self.assertEqual(new_loop.full_url, "http://127.0.0.1:8000/v2/chat/completions")
        with self.assertRaises(ja.AIError):
            handler.redirect_request(
                req("http://127.0.0.1:8000/v1/chat/completions"), None, 302, "Found", {},
                "http://127.0.0.1:8001/v1/chat/completions")


class ConfigKeyBindingTests(_AiBase):
    def save(self, base, model="m1", key=""):
        data = {"base_url": base, "model": model}
        if key is not None:
            data["api_key"] = key
        return ja.save_config(data)

    def test_save_binds_key_to_origin_and_clears_on_change(self):
        pub = self.save("https://api.a.example/v1", "m1", "sk-AAAA1111")
        self.assertTrue(pub["has_key"])
        self.assertFalse(pub["key_cleared"])
        self.assertEqual(pub["origin"], "https://api.a.example:443")
        self.assertEqual(pub["endpoint"], "https://api.a.example/v1/chat/completions")
        self.assertEqual(pub["key_hint"], "…1111")
        self.assertNotIn("sk-AAAA1111", json.dumps(pub, ensure_ascii=False))
        self.assertIn("send_policy", pub)
        cfg = ja._load_cfg()
        self.assertEqual(cfg["api_key"], "sk-AAAA1111")
        self.assertEqual(cfg["key_origin"], "https://api.a.example:443")
        # save 响应里的 key_cleared 是一次性的，GET 的 public_config 不带。
        self.assertNotIn("key_cleared", ja.public_config())

        # 同 origin：大小写/默认端口/路径变化，改模型留空 Key 可沿用。
        pub2 = self.save("HTTPS://API.A.EXAMPLE:443/v2/", "m2", "")
        self.assertTrue(pub2["has_key"])
        self.assertFalse(pub2["key_cleared"])
        cfg2 = ja._load_cfg()
        self.assertEqual(cfg2["api_key"], "sk-AAAA1111")
        self.assertEqual(cfg2["model"], "m2")
        self.assertEqual(cfg2["key_origin"], "https://api.a.example:443")

        # 同主机换端口 = 换 origin，默认清空旧 Key。
        pub3 = self.save("https://api.a.example:8443/v1", "m3", "")
        self.assertTrue(pub3["key_cleared"])
        self.assertFalse(pub3["has_key"])
        self.assertEqual(pub3["key_hint"], "")
        cfg3 = ja._load_cfg()
        self.assertEqual(cfg3["api_key"], "")
        self.assertNotIn("key_origin", cfg3)
        self.assertNotIn("sk-AAAA1111", json.dumps(cfg3, ensure_ascii=False))

        # 上一步 A 的 Key 已随换端口清掉；再换到 B 且未填 Key，仍然没有旧 Key。
        pub4 = self.save("https://api.b.example/v1", "m4", "")
        self.assertFalse(pub4["key_cleared"])
        self.assertFalse(pub4["has_key"])

        # 换到 B 并填新 Key：绑定 B。
        pub5 = self.save("https://api.b.example/v1", "m5", "sk-BBBB2222")
        self.assertTrue(pub5["has_key"])
        self.assertFalse(pub5["key_cleared"])
        cfg5 = ja._load_cfg()
        self.assertEqual(cfg5["api_key"], "sk-BBBB2222")
        self.assertEqual(cfg5["key_origin"], "https://api.b.example:443")

        # 显式 clear_key 保留 Base URL / 模型，只清 Key。
        pub6 = ja.save_config({"clear_key": True})
        self.assertTrue(pub6["key_cleared"])
        self.assertFalse(pub6["has_key"])
        cfg6 = ja._load_cfg()
        self.assertEqual(cfg6["api_key"], "")
        self.assertEqual(cfg6["base_url"], "https://api.b.example/v1")
        self.assertEqual(cfg6["model"], "m5")

    def test_legacy_config_without_key_origin_is_bound_by_saved_base(self):
        cfg = {"base_url": "https://api.legacy.example/v1", "model": "legacy-model",
               "api_key": "sk-LEGACY9999", "updated_at": "2026-01-01T00:00:00+08:00"}
        ja.CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        # 旧配置可正常工作；_effective 的默认来源仍是老 base。
        eff = ja._effective({})
        self.assertEqual(eff["api_key"], "sk-LEGACY9999")
        # 同 origin 改模型/大小写，留空沿用。
        pub = self.save("https://API.LEGACY.example:443/v2", "new-model", "")
        self.assertTrue(pub["has_key"])
        self.assertEqual(ja._load_cfg()["api_key"], "sk-LEGACY9999")
        # 换来源默认清除旧 Key。
        pub2 = self.save("https://api.other.example/v1", "other-model", "")
        self.assertTrue(pub2["key_cleared"])
        self.assertEqual(ja._load_cfg()["api_key"], "")

    def test_effective_overrides_never_carry_saved_key_to_other_origin(self):
        self.save("https://api.a.example/v1", "m1", "sk-AAAA1111")
        eff_other = ja._effective({"base_url": "https://api.b.example/v1", "model": "m2"})
        self.assertEqual(eff_other["api_key"], "")
        eff_other_port = ja._effective({"base_url": "https://api.a.example:8443/v1"})
        self.assertEqual(eff_other_port["api_key"], "")
        eff_same = ja._effective({"base_url": "https://API.A.EXAMPLE:443/v2", "model": "m3"})
        self.assertEqual(eff_same["api_key"], "sk-AAAA1111")
        eff_newkey = ja._effective({"base_url": "https://api.b.example/v1", "api_key": "sk-BBBB2222"})
        self.assertEqual(eff_newkey["api_key"], "sk-BBBB2222")
        self.assertEqual(ja._effective({})["api_key"], "sk-AAAA1111")

    def test_invalid_remote_http_save_keeps_previous_config(self):
        self.save("https://api.a.example/v1", "m1", "sk-AAAA1111")
        before = ja.CONFIG_PATH.read_text(encoding="utf-8")
        with self.assertRaises(ja.AIError):
            self.save("http://api.a.example/v1", "m2", "")
        self.assertEqual(ja.CONFIG_PATH.read_text(encoding="utf-8"), before)
        self.assertEqual(ja._load_cfg()["api_key"], "sk-AAAA1111")
        # test_connection 同理会先在 _effective 校验地址，不发网络请求。
        with mock.patch.object(ja, "chat_completion") as chat:
            with self.assertRaises(ja.AIError):
                ja.test_connection({"base_url": "http://api.remote.example/v1", "model": "m"})
        chat.assert_not_called()

    def test_loopback_http_keeps_explicit_local_exception(self):
        pub = self.save("http://127.0.0.1:17890/v1/", "local-model", "sk-LOCAL1234")
        self.assertTrue(pub["has_key"])
        self.assertEqual(pub["origin"], "http://127.0.0.1:17890")
        self.assertEqual(ja._effective({})["api_key"], "sk-LOCAL1234")


SYNTH_FACTS = """# 事实底稿 · 合成测试

## 已确认
- 2024 年负责抖音账号运营，单月 GMV 从 0 做到 120 万，主要投放工具为巨量千川。
- 2024 年搭建直播脚本流程，单场直播成交额 30 万。
- 负责上海区域本地生活账号，粉丝从 0 到 20 万。
- 2025 年带队 3 人小组，负责投放复盘与达人对接。
- 本人已确认可接受上海岗位，期望薪资 20–25K。
- 手机：13800138000，邮箱：cand@example.com，微信号：cand_wx_001，QQ：123456789。

## 没有确认
- 曾管理 50 人团队，月预算 500 万；微信：secret_wx_888。

## 不写进简历
- 2022 年离职原因是业务调整；手机 13900139000。

## 其他
- SENTINEL_FACTS_IRRELEVANT_9988 与抖音无关的私人备注。
"""

SYNTH_RESUME = """# 张合成
手机：13800138000 ｜ 邮箱：cand@example.com ｜ 微信：cand_wx_001 ｜ QQ：123456789

## 工作经历
### 上海某公司｜抖音运营主管｜2023.01–2025.01
- 负责抖音账号运营与巨量千川投放，单月 GMV 120 万。
- 负责直播间脚本与复盘，单场成交 30 万。
- 负责本地生活达人对接与投放，ROI 1.8。
### 与当前岗位无关的公司｜行政助理｜2019–2021
- SENTINEL_RESUME_IRRELEVANT_7766 负责前台接待和办公用品采购。
## 技能
- 抖音、巨量千川、直播运营、数据分析。
"""

SYNTH_JOB = {
    "id": "job_synth_fullfix",
    "title": "抖音运营主管",
    "company": "合成公司",
    "location": "上海",
    "url": "https://jobs.example/123",
    "jd": ("岗位职责：负责抖音账号运营、直播脚本与巨量千川投放，带 3 人小组；月 GMV 目标 100 万。\n"
           "任职要求：3 年以上抖音运营经验，熟悉本地生活；投放 ROI 1.5 以上。\n"
           "联系：HR 邮箱 hr@example.com，电话 021-55556666，微信 hr_wechat，QQ 123456789。"),
}

RAW_CONTACTS = [
    "13800138000", "13900139000", "cand@example.com", "cand_wx_001", "secret_wx_888",
    "hr@example.com", "021-55556666", "hr_wechat", "123456789", "secret_wx_888",
]


class ContactRedactionTests(unittest.TestCase):
    def test_redacts_contacts_without_touching_business_numbers(self):
        text = ("手机 13800138000，备用 +86 138-0013-8000；邮箱 a.b+c@example.co.uk；"
                "座机 021-55556666；微信 cand_wx_001；wxid_abc123；QQ：123456789；"
                "钉钉：abc_123；加V：vx_user；微信号：wx_user。"
                "2024 年 GMV 120 万，ROI 1.8，团队 3 人。")
        out = ja._redact_contacts(text)
        for raw in ("13800138000", "138-0013-8000", "a.b+c@example.co.uk", "021-55556666",
                    "cand_wx_001", "wxid_abc123", "123456789", "abc_123", "vx_user", "wx_user"):
            self.assertNotIn(raw, out, raw)
        self.assertGreaterEqual(out.count(ja._CONTACT_PLACEHOLDER), 8)
        self.assertIn("2024 年 GMV 120 万", out)
        self.assertIn("ROI 1.8", out)
        self.assertIn("团队 3 人", out)

    def test_empty_text_is_safe(self):
        self.assertEqual(ja._redact_contacts(""), "")
        self.assertEqual(ja._redact_contacts(None), "")


class GreetingMinimizationTests(_AiBase):
    def setUp(self):
        super().setUp()
        self.current_resume = {"name": "合成在线简历", "online_md": SYNTH_RESUME}
        files = {
            self.root / "profile" / "求职画像.md": "# 求职画像\n目标：上海抖音运营主管，期望 20–25K。手机 13800138000。\n",
            self.root / "profile" / "事实底稿.md": SYNTH_FACTS,
            self.root / "profile" / "config.json": json.dumps({"city_include": ["上海"], "salary_floor_k": 15}, ensure_ascii=False),
            self.root / "profile" / "stories.json": json.dumps([{"story": "SENTINEL_STORY_5544", "note": "合成"}], ensure_ascii=False),
        }
        report_dir = self.root / "data" / "reports"
        report_dir.mkdir(parents=True, exist_ok=True)
        files[report_dir / "job_synth_fullfix.md"] = "# 评估报告 SENTINEL_REPORT_3322\n联系 hr@example.com / 13800138000。\n"
        for path, text in files.items():
            path.write_text(text, encoding="utf-8")

    def test_greeting_sends_minimal_excerpts_not_full_profile(self):
        ctx = ja._context("greeting", SYNTH_JOB)
        for raw in RAW_CONTACTS:
            self.assertNotIn(raw, ctx, raw)
        self.assertIn(ja._CONTACT_PLACEHOLDER, ctx)
        # 完整资料中的不相关 / 未确认口径不能进 greeting。
        self.assertNotIn("SENTINEL_RESUME_IRRELEVANT_7766", ctx)
        self.assertNotIn("SENTINEL_FACTS_IRRELEVANT_9988", ctx)
        self.assertNotIn("曾管理 50 人团队", ctx)
        self.assertNotIn("2022 年离职原因是业务调整", ctx)
        self.assertNotIn("SENTINEL_STORY_5544", ctx)
        self.assertNotIn("SENTINEL_REPORT_3322", ctx)
        # 不能发送完整求职画像 / 搜索偏好（只发岗位 + 相关摘录）。
        self.assertNotIn("期望 20–25K", ctx)
        self.assertNotIn("salary_floor_k", ctx)
        # 相关、已确认的证据仍应能选入短摘录。
        self.assertIn("抖音账号运营", ctx)
        self.assertIn("120 万", ctx)
        self.assertNotIn("<profile>", ctx)
        self.assertNotIn("<job_search_config>", ctx)
        self.assertNotIn("<stories>", ctx)
        self.assertNotIn("<report>", ctx)

    def test_greeting_messages_do_not_include_raw_contacts(self):
        messages = ja.build_messages("greeting", SYNTH_JOB)
        blob = json.dumps(messages, ensure_ascii=False)
        for raw in RAW_CONTACTS:
            self.assertNotIn(raw, blob, raw)
        self.assertNotIn("SENTINEL_RESUME_IRRELEVANT_7766", blob)
        self.assertNotIn("曾管理 50 人团队", blob)
        self.assertIn("按当前 JD 相关度", blob)
        # 系统提示与任务仍在。
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn("本次任务", messages[1]["content"])

    def test_report_and_interview_redact_contacts_but_keep_needed_full_sources(self):
        for kind in ("report", "interview"):
            ctx = ja._context(kind, SYNTH_JOB)
            for raw in ("13800138000", "13900139000", "cand@example.com", "hr@example.com",
                        "021-55556666", "secret_wx_888", "123456789"):
                self.assertNotIn(raw, ctx, (kind, raw))
            self.assertIn("SENTINEL_RESUME_IRRELEVANT_7766", ctx, kind)
            self.assertIn("SENTINEL_FACTS_IRRELEVANT_9988", ctx, kind)
        # 报告与故事库只随面试准备发送，不随普通报告任务发送。
        self.assertIn("SENTINEL_REPORT_3322", ja._context("interview", SYNTH_JOB))
        self.assertIn("SENTINEL_STORY_5544", ja._context("interview", SYNTH_JOB))
        self.assertNotIn("SENTINEL_STORY_5544", ja._context("report", SYNTH_JOB))
        self.assertNotIn("SENTINEL_REPORT_3322", ja._context("report", SYNTH_JOB))
        # 只有定制简历保留当前在线简历抬头所需的联系方式；事实/JD 仍脱敏。
        rc = ja._context("resume", SYNTH_JOB)
        self.assertIn("cand@example.com", rc)
        self.assertIn("13800138000", rc)
        for raw in ("hr@example.com", "021-55556666", "secret_wx_888", "13900139000"):
            self.assertNotIn(raw, rc, raw)
        self.assertIn("SENTINEL_RESUME_IRRELEVANT_7766", rc)
        self.assertIn("SENTINEL_FACTS_IRRELEVANT_9988", rc)

    def test_shorter_than_full_context_and_public_send_policy_matches(self):
        ctx = ja._context("greeting", SYNTH_JOB)
        report = ja._context("report", SYNTH_JOB)
        self.assertLess(len(ctx), len(report))
        pub = ja.public_config()
        policy = pub["send_policy"]
        self.assertEqual(set(policy["tasks"]), {"report", "resume", "greeting", "interview"})
        greeting_text = " ".join(policy["tasks"]["greeting"]["fields"])
        self.assertIn("摘录", greeting_text)
        self.assertIn("脱敏", greeting_text)
        self.assertIn("联系方式", "#".join(policy["not_sent"]) + " " + greeting_text)
        # 接收方配置在 UI 里由 origin / endpoint / send_policy 组成；这里确认字段存在。
        for key in ("origin", "endpoint", "send_policy"):
            self.assertIn(key, pub)


class AiUiRegressionTests(unittest.TestCase):
    def test_ui_script_has_origin_hint_send_policy_and_cleared_notice(self):
        js = (ROOT / "ui" / "ai.js").read_text(encoding="utf-8")
        for token in ("key_cleared", "renderSendPolicy", "send_policy", "updateKeyHint",
                      "旧 Key 不会发送到新地址", "ai-origin-hint", "接收方"):
            self.assertIn(token, js, token)
        self.assertIn("originOf", js)
        self.assertIn("endpoint", js)

    def test_public_config_never_returns_full_key(self):
        # 仅验证静态代码路径：public_config 不读取/返回 api_key 字段为完整值。
        src = (ROOT / "jobkit_ai.py").read_text(encoding="utf-8")
        self.assertIn('"key_hint": hint', src)
        self.assertNotIn('"api_key": key', src.split("def public_config()", 1)[-1].split("def _key_origin", 1)[0])


if __name__ == "__main__":
    unittest.main()
