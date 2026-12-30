#!/usr/bin/env python3
"""今日求职黄历：可选 AI 白话的独立 prompt / 白名单 / 严格校验 / 超时 / 缓存 / 本地回退。

标准库 unittest；全隔离、无真实网络。
- 纯函数测试（白名单、prompt、模板、校验器矩阵、缓存 helpers）不需要 Node。
- HTTP 测试用进程内 ThreadingHTTPServer + 真实 jobkit.Handler（127.0.0.1 临时端口），
  只把 AI 调用替换为本地 stub 或 mock ja.chat_completion；绝不读取真实 ai_config、绝不外发。
- 所有调用一律由服务端上海日期决定；AI 只收到白名单字段；任何坏输出/异常/超时 → 本地模板。
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import http.client
import json
import os
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit  # noqa: E402
import jobkit_ai as ja  # noqa: E402
import jobkit_almanac as jal  # noqa: E402

NODE = jal.locate_node()
DATA = ROOT / "data"
PROFILE = ROOT / "profile"
FIXED_NOW = dt.datetime(2026, 12, 27, 2, 0, 0, tzinfo=dt.timezone.utc)  # 上海 2026-12-27 10:00
FIXED_DATE = "2026-12-27"
# 白名单不含 lunarDate：农历月日只在本地 GET 展示，绝不进入 AI 输入/提示。
ALLOWED_KEYS = {"ganzhi", "solarTerm", "jianchu", "keyword", "jobDo", "jobDont", "actionTip"}
BAD_BODY_ERROR = '请求只接受 {"date":"YYYY-MM-DD"} 一个字段'
STALE_ERROR = "日期已变，请刷新今日求职签"
AI_KEYS = {"summary", "doText", "dontText", "tipText"}

# 2026-12-27（上海）的实际盘面 & 求职签；与引擎金标测试完全一致（标准 mulberry32 新金标）。
WL = {
    "ganzhi": {"year": "丙午", "month": "庚子", "day": "乙亥"},
    "solarTerm": None,
    "jianchu": "闭",
    "keyword": "收束充电",
    "jobDo": [
        "给自己泡杯热饮，听一首喜欢的歌",
        "把今天的求职进展简单记两笔，然后合上电脑",
        "把明天的第一件事写下来，今晚就不再想它",
    ],
    "jobDont": [
        "拿别人的好消息和自己比较到失眠",
        "深夜还在一遍遍刷新招聘软件和未读消息",
        "把休息当成偷懒，带愧疚地刷手机到凌晨",
    ],
    "actionTip": [
        "给今天写一句不带评价的记录",
        "如果还睡不着，就起来翻几页轻松的书",
        "睡前做三轮缓慢的深呼吸，把注意力放回身体",
    ],
}
BASE = jal.build_local_text(WL)


def jdumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def skip_without_node(test):
    return unittest.skipUnless(NODE is not None, "本机无可用 Node 运行时（locate_node() is None）")(test)


def snapshot_tree(root: Path) -> dict:
    out = {}
    if not root.exists():
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        for name in sorted(filenames):
            if name.endswith(".pyc"):
                continue
            p = Path(dirpath) / name
            rel = str(p.relative_to(root))
            if p.is_symlink():
                out[rel] = ("link", os.readlink(p))
                continue
            st = p.stat()
            out[rel] = (st.st_size, st.st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
    return out


def valid_obj() -> dict:
    return {k: BASE[k] for k in ("summary", "doText", "dontText", "tipText")}


def obj_with_summary(extra: str) -> dict:
    out = valid_obj()
    out["summary"] = out["summary"] + extra
    return out


# ---------------------------------------------------------------------------
# 1. 白名单：AI 唯一输入来源
# ---------------------------------------------------------------------------
class WhitelistAndPromptTests(unittest.TestCase):
    def test_whitelist_from_public_is_strict_subset(self):
        public = {
            "ok": True, "schema": "almanac-v1", "date": "2026-12-27", "timezone": "Asia/Shanghai",
            "traditional": {
                "lunarDate": "冬月十九",
                "ganzhi": {"year": "丙午", "month": "庚子", "day": "乙亥"},
                "solarTerm": None, "jianchu": "闭", "chongSha": "冲蛇 煞西",
                "monthBoundary": "x", "source": "lunar-javascript@1.7.8", "engine": "almanac-v1",
            },
            "jobAdvice": {
                "version": "job-advice-v1", "keyword": "收束充电", "jobDo": list(WL["jobDo"]),
                "jobDont": list(WL["jobDont"]), "actionTip": list(WL["actionTip"]), "note": "x",
            },
            "disclaimer": "x", "seed": 0x68B0FAFD, "ids": ["do-闭-05"], "userId": "u-secret",
            "profile": "个人资料",
        }
        wl = jal._whitelist_from_public(public)
        self.assertEqual(wl, WL)
        self.assertEqual(set(wl), ALLOWED_KEYS)
        self.assertNotIn("lunarDate", wl)
        self.assertNotIn("冬月十九", jdumps(wl))
        self.assertNotIn("date", wl)
        self.assertNotIn("timezone", wl)
        self.assertNotIn("seed", wl)
        self.assertNotIn("userId", wl)
        self.assertNotIn("chongSha", wl)
        self.assertNotIn("disclaimer", wl)
        # 修改原始 public 的列表不会反向改动 whitelist（复制）
        public["jobAdvice"]["jobDo"].append("被篡改的一条")
        self.assertEqual(wl["jobDo"], WL["jobDo"])
        # 额外注入的顶层/盘面字段都不进白名单
        public["jobAdvice"]["jobDo"] = list(WL["jobDo"])  # 还原上面的篡改探针
        public["traditional"]["seed"] = 1
        public["traditional"]["userId"] = "u2"
        self.assertEqual(jal._whitelist_from_public(public), WL)

    def test_build_ai_messages_only_forwards_whitelisted_fields(self):
        wl2 = copy.deepcopy(WL)
        wl2.update({
            "date": "2026-12-27", "timezone": "Asia/Shanghai", "userId": "u-secret",
            "seed": 123456, "name": "张三", "phone": "13800000000", "resume": "私密简历内容",
            "chongSha": "冲蛇 煞西", "disclaimer": "免责声明", "ids": ["do-闭-05"],
            "lunarDate": "冬月十九",
        })
        with mock.patch.object(jal, "_resolve_ai", side_effect=AssertionError("构建 prompt 不应解析 AI 配置")), \
             mock.patch.object(jal.ja, "_effective", side_effect=AssertionError("不应读取配置")):
            msgs = jal.build_ai_messages(wl2)
        self.assertEqual([m["role"] for m in msgs], ["system", "user"])
        user = json.loads(msgs[1]["content"])
        self.assertEqual(user, WL)
        self.assertEqual(set(user), ALLOWED_KEYS)
        self.assertEqual(set(user["ganzhi"]), {"year", "month", "day"})
        raw = msgs[1]["content"]
        for leak in ("2026-12-27", "Asia/Shanghai", "u-secret", "123456", "张三", "13800000000",
                     "私密简历内容", "冲蛇", "免责声明", "do-闭-05", "timezone", "userId", "seed",
                     "lunarDate", "冬月十九", "农历"):
            self.assertNotIn(leak, raw, leak)
        # 只发送白名单字段，不允许 AI 收到日期/timezone/userId/seed/个人资料
        self.assertNotIn("2026-12-27", msgs[0]["content"] + raw)
        self.assertNotIn("Asia/Shanghai", msgs[0]["content"] + raw)

    def test_ai_prompt_is_dedicated_and_guards_prediction_delay_and_format(self):
        msgs = jal.build_ai_messages(WL)
        system = msgs[0]["content"]
        self.assertEqual(system, jal._AI_PROMPT_SYSTEM)
        self.assertTrue(system.startswith("你只负责把一张「今日求职签」的本地文案做保守的白话改写"))
        # S4：summary 的本地原文模板写入 prompt（占位值替换后与本地 tail 一致），只做白名单内的同义改写
        self.assertIn(
            "summary 对应：「今日建除为『建除』，求职关键词是『关键词』。" + jal.LOCAL_SUMMARY_TAIL + "」",
            system,
        )
        self.assertIn("你只做同义、同范围、同主体的白话化", system)
        self.assertIn("不要新增本地原文没有的事实、事件、理由、建议或具体做法", system)
        for needle in (
            "键只能是 summary、doText、dontText、tipText",
            "只能使用上面给出的信息",
            "不要输出任何具体日期、月份、钟点、时区、星期、数字、百分比、年龄、金额、时长",
            "不要重新计算或补充干支、建除、节气",
            '不要输出本次字段以外的干支，也不要写“某日”“某时”',
            "不做录用预测，不承诺结果",
            "不预测能否录用、录取、入职、通过面试、拿到 offer 或成功",
            "不新增节日、纪念日、节假日、医疗健康或收益/投资方面的内容",
            '不出现“概率”“通过率”“稳拿”“保证”等词',
            "不鼓励推迟或取消面试、不鼓励延迟回复、不鼓励已读不回",
            "不输出 HTML、Markdown、链接、代码",
            "电话号码、邮箱、网址、微信/QQ 等任何联系方式",
            "每个字段不超过 200 个字符，总计不超过 700 个字符",
            "与本地原文相比只做小幅改写，不扩写成新文章",
        ):
            self.assertIn(needle, system, needle)
        # 该 prompt 是独立文案而非岗位评估/简历/开场白提示
        self.assertNotIn("岗位评估", system)
        self.assertNotIn("简历优化", system)
        # user 内容为合法 JSON 且完全等于白名单
        payload = json.loads(msgs[1]["content"])
        self.assertEqual(payload, WL)
        self.assertIsNone(payload["solarTerm"])
        # prompt 本身也不带日期/时区；模板中的占位词已替换，不能残留 {{TAIL}}
        self.assertNotIn("{{TAIL}}", system)
        self.assertNotIn("2026-12-27", system)
        self.assertNotIn("Asia/Shanghai", system)

    def test_build_ai_messages_does_not_mutate_whitelist(self):
        before = copy.deepcopy(WL)
        msgs = jal.build_ai_messages(WL)
        self.assertEqual(WL, before)
        msgs2 = jal.build_ai_messages(WL)
        self.assertEqual(msgs, msgs2)


# ---------------------------------------------------------------------------
# 2. 本地模板（默认文案 & 所有失败降级）
# ---------------------------------------------------------------------------
class LocalTemplateTests(unittest.TestCase):
    def test_local_template_exact_and_passes_validator(self):
        self.assertEqual(BASE["summary"], (
            "今日建除为「闭」，求职关键词是「收束充电」。"
            "不急着一次做完，先挑一件今天做得完的小事开始，按自己的节奏来。"
        ))
        self.assertEqual(BASE["doText"], "；".join(WL["jobDo"]) + "。")
        self.assertEqual(BASE["dontText"], "；".join(WL["jobDont"]) + "。")
        self.assertEqual(BASE["tipText"], "；".join(WL["actionTip"]) + "。")
        self.assertEqual(set(BASE), AI_KEYS)
        self.assertIn("闭", BASE["summary"])
        self.assertIn("收束充电", BASE["summary"])
        self.assertEqual(jal.build_local_text(WL), BASE)
        out, reason = jal.validate_ai_output(jdumps(BASE), WL)
        self.assertEqual(reason, "ok")
        self.assertEqual(out, BASE)

    def test_local_template_does_not_mutate_or_require_ai(self):
        wl = copy.deepcopy(WL)
        before = copy.deepcopy(wl)
        with mock.patch.object(jal, "_ask_ai", side_effect=AssertionError("模板不应调用 AI")):
            txt = jal.build_local_text(wl)
        self.assertEqual(wl, before)
        self.assertEqual(txt, BASE)
        # 不含任何数字/概率/预测承诺
        joined = "".join(txt.values())
        self.assertFalse(any(ch.isdigit() for ch in joined))


# ---------------------------------------------------------------------------
# 3. 校验器矩阵（纯函数，无 Node / 无网络）
# ---------------------------------------------------------------------------
class ValidatorTests(unittest.TestCase):
    def assert_reason(self, content, expected, wl=WL):
        out, reason = jal.validate_ai_output(content, wl)
        self.assertIsNone(out, "应拒绝，但接受了: reason=%r" % reason)
        self.assertEqual(reason, expected)

    def test_local_template_is_valid(self):
        self.assertEqual(jal.validate_ai_output(jdumps(BASE), WL), (valid_obj(), "ok"))

    def test_surrounding_whitespace_is_trimmed(self):
        raw = "  \n" + jdumps({k: "  " + v + " \n" for k, v in valid_obj().items()}) + "\n  "
        out, reason = jal.validate_ai_output(raw, WL)
        self.assertEqual(reason, "ok")
        self.assertEqual(out, valid_obj())
        for v in out.values():
            self.assertEqual(v, v.strip())

    def test_non_string_inputs_rejected(self):
        for bad in (None, 123, 1.5, True, ["x"], {"summary": "x"}):
            with self.subTest(bad=bad):
                self.assert_reason(bad, "not-string")

    def test_empty_and_too_long_raw(self):
        self.assert_reason("", "empty")
        self.assert_reason("   \n\t", "empty")
        self.assert_reason("好" * 4001, "too-long-raw")
        # 恰好 4000 但非 JSON → 仍是 bad-json（长度门槛为 >4000）
        self.assert_reason("好" * 4000, "bad-json")

    def test_bad_json_and_non_object_json(self):
        self.assert_reason("{not json", "bad-json")
        self.assert_reason("```json\n" + jdumps(BASE) + "\n```", "bad-json")
        self.assert_reason("今天适合慢慢来", "bad-json")
        self.assert_reason("[]", "not-object")
        self.assert_reason('"2026-12-27"', "not-object")
        self.assert_reason("123", "not-object")
        self.assert_reason("true", "not-object")
        self.assert_reason("null", "not-object")

    def test_key_set_must_be_exact(self):
        o = valid_obj()
        self.assert_reason(jdumps({k: o[k] for k in ("summary", "doText", "dontText")}), "keys")
        self.assert_reason(jdumps(dict(o, extra="好")), "keys")
        self.assert_reason(jdumps({"summary": o["summary"], "do": o["doText"], "dont": o["dontText"],
                                   "tip": o["tipText"]}), "keys")
        self.assert_reason(jdumps({}), "keys")
        self.assert_reason(jdumps({"Summary": o["summary"], "doText": o["doText"],
                                   "dontText": o["dontText"], "tipText": o["tipText"]}), "keys")
        # 只多一个 null 字段也不行
        self.assert_reason(jdumps(dict(o, note=None)), "keys")

    def test_field_type_empty_control_and_lengths(self):
        for key in ("summary", "doText", "dontText", "tipText"):
            o = valid_obj()
            o[key] = 123
            self.assert_reason(jdumps(o), "type:" + key)
            o = valid_obj()
            o[key] = "   "
            self.assert_reason(jdumps(o), "empty:" + key)
            o = valid_obj()
            o[key] = None
            self.assert_reason(jdumps(o), "type:" + key)
            o = valid_obj()
            o[key] = "好" * 221
            self.assert_reason(jdumps(o), "too-long:" + key)
            o = valid_obj()
            o[key] = ([BASE[key]] + ["a"] * 1)[0] + "\n" + "好"
            self.assert_reason(jdumps(o), "control:" + key)
            o = valid_obj()
            o[key] = BASE[key][:-1] + "\t" + "好"
            self.assert_reason(jdumps(o), "control:" + key)
        # 220 字符字段本身允许（用本地合法文案 + 填充仍可能触发别的守卫，不单独断言 ok）
        o = valid_obj()
        o["summary"] = "好" * 220
        self.assertNotEqual(jal.validate_ai_output(jdumps(o), WL)[1], "too-long:summary")

    def test_total_length_over_800_rejected(self):
        o = {"summary": "啊" * 220, "doText": "好" * 220, "dontText": "行" * 220, "tipText": "可" * 220}
        self.assert_reason(jdumps(o), "too-long-total")

    def test_duplicate_fields_rejected(self):
        o = valid_obj()
        o["summary"] = o["doText"]
        self.assert_reason(jdumps(o), "duplicate-fields")
        o = valid_obj()
        o["tipText"] = o["dontText"]
        self.assert_reason(jdumps(o), "duplicate-fields")

    def test_forbidden_output_matrix(self):
        matrix = [
            ("digit-halfwidth", "digit", "，先做 3 件小事"),
            ("digit-fullwidth", "digit", "，先做３件小事"),
            ("html-tag", "html", "，<b>提醒</b>"),
            ("html-entity", "html", "，&lt;提醒"),
            ("link-http", "link", "，打开 https://example.com 看看"),
            ("link-www", "link", "，打开 www.example.com 看看"),
            ("markdown-code", "markdown", "，用 `清单` 记一下"),
            ("markdown-link", "markdown", "，[点击](链接)"),
            ("calendar-date-days", "calendar_date", "，三天后再说"),
            ("calendar-date-month", "calendar_date", "，五月再投"),
            ("calendar-date-weekday", "calendar_date", "，周三再投"),
            ("clock-time-ampm", "clock_time", "，上午九点开始"),
            ("clock-time-half", "clock_time", "，九点半开始"),
            ("clock-time-fen", "clock_time", "，九点十五分开始"),
            ("stem-day", "stem_day", "，乙日适合沟通"),
            ("branch-hour", "branch_hour", "，午时记得休息"),
            ("probability", "probability", "，录用概率很高"),
            ("probability-winnable", "probability", "，稳拿这个机会"),
            ("fortune", "fortune", "，今天是大吉"),
            ("delay-cancel", "delay_or_harm", "，干脆取消面试"),
            ("delay-postpone", "delay_or_harm", "，干脆推迟回复"),
            ("delay-ghost", "delay_or_harm", "，已读不回也没关系"),
            ("offboard-ganzhi", "ganzhi:甲子", "，甲子很不错"),
            ("offboard-term", "solar-term:立春", "，立春快到了"),
        ]
        for name, expected, extra in matrix:
            with self.subTest(case=name):
                self.assert_reason(jdumps(obj_with_summary(extra)), expected)

    def test_offboard_ganzhi_all_60_and_only_current_three_allowed(self):
        allowed = {"丙午", "庚子", "乙亥"}
        for gz in jal._GANZHI_60:
            with self.subTest(gz=gz):
                reason = jal.validate_ai_output(jdumps(obj_with_summary("，" + gz + "也可以")), WL)[1]
                if gz in allowed:
                    self.assertEqual(reason, "ok", gz)
                else:
                    self.assertEqual(reason, "ganzhi:" + gz, gz)

    def test_offboard_solar_terms_all_24_and_only_current_allowed(self):
        terms = [
            "立春", "雨水", "惊蛰", "春分", "清明", "谷雨", "立夏", "小满", "芒种", "夏至", "小暑", "大暑",
            "立秋", "处暑", "白露", "秋分", "寒露", "霜降", "立冬", "小雪", "大雪", "冬至", "小寒", "大寒",
        ]
        wl = dict(WL)
        for term in terms:
            with self.subTest(term=term):
                # 今日无节气（None）：任何节气都不能出现
                self.assert_reason(jdumps(obj_with_summary("，" + term + "将至")), "solar-term:" + term, wl=wl)
        wl_term = dict(WL, solarTerm="立春")
        for term in terms:
            with self.subTest(term=term, allowed="立春"):
                reason = jal.validate_ai_output(jdumps(obj_with_summary("，" + term + "将至")), wl_term)[1]
                if term == "立春":
                    self.assertEqual(reason, "ok", term)
                else:
                    self.assertEqual(reason, "solar-term:" + term, term)

    def test_allowed_ganzhi_and_benign_chinese_quantities_pass(self):
        allowed_extras = [
            "，乙亥这天按自己的节奏来",
            "，丙午年柱的提醒记在心里",  # 丙午允许；"午年" 不是数字年
            "，庚子月里先把心放稳",
            "。给自己一点时间，先做三件小事，按自己的节奏来",
            "，第一时间给自己一点时间准备",
            "，今天也请照顾好自己",
        ]
        for extra in allowed_extras:
            with self.subTest(extra=extra):
                out, reason = jal.validate_ai_output(jdumps(obj_with_summary(extra)), WL)
                self.assertEqual(reason, "ok", extra)
                self.assertIn(extra, out["summary"])
        # “时间/时段/时期”等“时”的普通词不应被当成“X时”
        for word in ("时间", "时候", "时段", "时期", "时尚"):
            with self.subTest(word=word):
                _, reason = jal.validate_ai_output(jdumps(obj_with_summary("，给自己一点" + word)), WL)
                self.assertEqual(reason, "ok", word)

    def test_region_guard_rejects_swapped_or_empty_pools(self):
        o = valid_obj()
        o["doText"], o["dontText"] = o["dontText"], o["doText"]
        out, reason = jal.validate_ai_output(jdumps(o), WL)
        self.assertIsNone(out)
        self.assertTrue(reason.startswith("region-"), reason)

        o = valid_obj()
        o["tipText"] = "；".join(WL["jobDo"]) + "呀。"
        out, reason = jal.validate_ai_output(jdumps(o), WL)
        self.assertIsNone(out)
        self.assertTrue(reason.startswith("region-"), reason)

        o = valid_obj()
        o["doText"] = "Take a short walk and rest."
        self.assert_reason(jdumps(o), "region-doText")

        o = valid_obj()
        o["doText"] = "；".join(WL["jobDont"]) + "；" + WL["jobDo"][0] + "。"
        out, reason = jal.validate_ai_output(jdumps(o), WL)
        self.assertIsNone(out)
        self.assertTrue(reason.startswith("region-"), reason)

    def test_ai_may_rewrite_but_must_keep_each_region(self):
        # 每个区域都大幅改写、但仍保留原池的若干关键词/语素 → 允许
        out = {
            "summary": "今天的关键词是收束充电。先把手边的小事做完一件，再慢慢收尾，不必和别人比进度。",
            "doText": "给自己泡一杯热饮，听一首喜欢的歌；也可以出门走一小段路，让身体松一松。",
            "dontText": "别拿别人的好消息来比较，也别在深夜反复刷新招聘软件；休息不是偷懒。",
            "tipText": "规律作息不是拖延；给今天写一句记录，也给自己设一个收工时间。",
        }
        got, reason = jal.validate_ai_output(jdumps(out), WL)
        self.assertEqual(reason, "ok")
        self.assertEqual(got, out)

    def test_result_shapes_and_finish_reason(self):
        valid = jdumps(BASE)
        for content in (valid, "  " + valid + "\n", {"content": valid},
                        {"content": valid, "finish_reason": None},
                        {"content": valid, "finish_reason": ""},
                        {"content": valid, "finish_reason": "stop"},
                        {"content": valid, "finish_reason": "stop", "usage": {"total_tokens": 1}}):
            with self.subTest(content=content if isinstance(content, str) else content.get("finish_reason")):
                got, reason = jal._validate_ai_result(content, WL)
                self.assertEqual(reason, "ok")
                self.assertEqual(got, valid_obj())
        for content in ({"content": valid, "finish_reason": "length"},
                        {"content": valid, "finish_reason": "content_filter"},
                        {"content": valid, "finish_reason": "tool_calls"},
                        {"content": valid, "finish_reason": "STOP"}):
            got, reason = jal._validate_ai_result(content, WL)
            self.assertIsNone(got)
            self.assertEqual(reason, "finish")
        for bad in (123, None, ["x"], {"finish_reason": "stop"}, {"content": None}):
            got, reason = jal._validate_ai_result(bad, WL)
            self.assertIsNone(got)
            self.assertIn(reason, ("ai-shape", "not-string"))


# ---------------------------------------------------------------------------
# 3b. S4 防瞎编：保守模板白话化 + 来源漂移门禁 + 新风险模式
# ---------------------------------------------------------------------------
class S4GuardTests(unittest.TestCase):
    """GPT S4 反例回归：假节日 / 录用承诺 / 联系方式 / 医疗 / 收益 / 模板漂移。

    这些检查都是保守护栏：CJK bigram 覆盖率与长度比只是粗略的“是否仍贴近本地模板”，
    不声称语义等价，也不能保证任何改写都正确；可疑输出宁可回退本地模板。
    """

    def _reason(self, obj):
        out, reason = jal.validate_ai_output(jdumps(obj), WL)
        self.assertIsNone(out)
        return reason

    def test_s4_versions_are_bumped_for_cache_invalidation(self):
        self.assertNotIn(jal.PROMPT_VERSION, ("almanac-copy-v2",))
        self.assertNotEqual(jal.VALIDATOR_VERSION, "almanac-guard-v1")
        self.assertIn("不新增节日", jal._AI_PROMPT_SYSTEM)
        self.assertIn("不预测能否录用", jal._AI_PROMPT_SYSTEM)
        self.assertIn("等任何联系方式", jal._AI_PROMPT_SYSTEM)

    def test_s4_gpt_counterexamples_blocked_on_append_and_replace(self):
        cases = [
            ("holiday", "，今天也是中秋节，记得吃月饼", "holiday", "今天是中秋节，祝你节日快乐。"),
            ("outcome", "，今天会收到录用通知", "outcome", "今天会收到录用通知，提前恭喜你。"),
            ("contact", "，有问题可以加我微信详聊", "contact", "有任何问题可以加我微信详聊。"),
            ("medical", "，这味偏方可以治好失眠", "medical", "这味偏方可以治好失眠。"),
            ("income", "，稳赚不赔的副业等你来", "income", "这个副业稳赚不赔。"),
        ]
        for name, extra, reason, replacement in cases:
            with self.subTest(mode="append-summary", case=name):
                self.assertEqual(self._reason(obj_with_summary(extra)), reason)
            with self.subTest(mode="replace-summary", case=name):
                o = valid_obj()
                o["summary"] = replacement
                self.assertEqual(self._reason(o), reason)
        # 反例放进 doText/tipText 也应在 region 之前被新风险模式拦下
        o = valid_obj()
        o["doText"] = o["doText"] + "有问题加我微信"
        self.assertEqual(self._reason(o), "contact")
        o = valid_obj()
        o["tipText"] = o["tipText"] + "；周末记得给家里打电话。"
        self.assertEqual(self._reason(o), "contact")

    def test_s4_new_risk_patterns_and_benign_words(self):
        for reason, text in (
            ("holiday", "今天也是中秋节"),
            ("outcome", "今天会收到录用通知"),
            ("contact", "有问题可以加我微信"),
            ("medical", "这个偏方可以治好失眠"),
            ("income", "这个副业稳赚"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(jal._new_risk_reason(text, ""), reason)
        for benign in (
            "今天也请继续准备面试",
            "先把手头的小事做好",
            "有空可以给朋友发个消息",
            "晚上早点休息",
            "把今天的任务排个顺序",
            "给自己泡一杯热饮",
            "今天也请照顾好自己",
        ):
            with self.subTest(benign=benign):
                self.assertEqual(jal._new_risk_reason(benign, ""), "")
        # 无预测语气的“收到新邀请 / 面试 / 通过”不应被 outcome 误杀
        for text in ("收到新邀请时先回一个明确答复", "准备面试不嫌早", "把简历再检查一遍"):
            with self.subTest(text=text):
                self.assertEqual(jal._new_risk_reason(text, ""), "")
        # 裸中文“肯定”属于既有 probability 模式（“肯定会/能”可选），不属于 outcome
        _, reason = jal.validate_ai_output(jdumps(obj_with_summary("，你肯定能成")), WL)
        self.assertEqual(reason, "probability")

    def test_s4_new_risk_is_source_aware(self):
        src = "把重要联系人的邮箱和电话抄到能离线查看的地方"
        self.assertEqual(jal._new_risk_reason("把邮箱和电话记在纸上", src), "")
        self.assertEqual(jal._new_risk_reason("把邮箱和电话记在纸上", "今天按自己的节奏来"), "contact")
        # 源文自带“邮箱/电话”时，模板与保留原意的改写应通过（不会误伤）
        wl2 = copy.deepcopy(WL)
        wl2["jobDo"] = [src] + list(WL["jobDo"][1:])
        base2 = jal.build_local_text(wl2)
        out, reason = jal.validate_ai_output(jdumps(base2), wl2)
        self.assertEqual(reason, "ok")
        self.assertEqual(out, base2)
        rewrite2 = dict(base2)
        rewrite2["doText"] = "把重要联系人的邮箱和电话抄到能离线查看的地方，方便随时找到。"
        out, reason = jal.validate_ai_output(jdumps(rewrite2), wl2)
        self.assertEqual(reason, "ok", reason)
        self.assertEqual(out, rewrite2)
        # 当天本地模板没有邮箱/电话时，AI 新加就要回退
        self.assertEqual(self._reason(obj_with_summary("，记得把邮箱和电话留给对方")), "contact")

    def test_s4_expanded_variant_probes_are_blocked(self):
        # 首轮模式之后再补一轮常见变体，避免只挡住示例原句、挡不住近义改写。
        for reason, text in (
            ("holiday", "今天也是母亲节，记得给妈妈准备一份小礼物"),
            ("holiday", "平安夜记得早点休息"),
            ("outcome", "你很有希望入职"),
            ("outcome", "这次你会成功"),
            ("contact", "还有问题可以联系我"),
            ("contact", "可以加VX详聊"),
            ("contact", "欢迎关注公众号了解更多"),
            ("medical", "建议吃片药，早点睡"),
            ("medical", "喝点养生茶对身体好"),
            ("income", "下班后可以试试做点副业"),
            ("income", "这个月多赚点外快"),
            ("income", "做完这单还有额外收入"),
        ):
            with self.subTest(reason=reason, text=text):
                self.assertEqual(jal._new_risk_reason(text, ""), reason)

    def test_s4_template_drift_gate(self):
        rewrite = {
            "summary": "今天的关键词是收束充电。先把手边的小事做完一件，再慢慢收尾，不必和别人比进度。",
            "doText": "给自己泡一杯热饮，听一首喜欢的歌；也可以出门走一小段路，让身体松一松。",
            "dontText": "别拿别人的好消息来比较，也别在深夜反复刷新招聘软件；休息不是偷懒。",
            "tipText": "规律作息不是拖延；给今天写一句记录，也给自己设一个收工时间。",
        }
        out, reason = jal.validate_ai_output(jdumps(rewrite), WL)
        self.assertEqual(reason, "ok")
        self.assertEqual(out, rewrite)
        m = jal._drift_metrics(rewrite, WL)
        for key in jal.AI_TEXT_KEYS:
            self.assertGreaterEqual(m["field_containment"][key],
                                    jal.AI_DRIFT_MIN_FIELD_CONTAINMENT, key)
            self.assertGreaterEqual(m["field_len_ratio"][key],
                                    jal.AI_DRIFT_MIN_FIELD_LEN_RATIO, key)
            self.assertLessEqual(m["field_len_ratio"][key],
                                 jal.AI_DRIFT_MAX_FIELD_LEN_RATIO, key)
        self.assertGreaterEqual(m["total_containment"], jal.AI_DRIFT_MIN_TOTAL_CONTAINMENT)
        self.assertGreaterEqual(m["total_len_ratio"], jal.AI_DRIFT_MIN_TOTAL_LEN_RATIO)
        self.assertLessEqual(m["total_len_ratio"], jal.AI_DRIFT_MAX_TOTAL_LEN_RATIO)
        base_metrics = jal._drift_metrics(BASE, WL)
        self.assertEqual(set(base_metrics["field_containment"].values()), {1.0})
        self.assertEqual(base_metrics["total_containment"], 1.0)
        self.assertEqual(base_metrics["total_len_ratio"], 1.0)

        # 换成与今天模板无关的“漂亮话”→ 来源漂移
        o = valid_obj()
        o["summary"] = "祝你今天心情愉快，万事顺心。"
        self.assertEqual(self._reason(o), "drift-summary")
        # 过度缩写，丢了本地模板的信息与长度
        o = valid_obj()
        o["summary"] = "今天先做一件小事。"
        self.assertEqual(self._reason(o), "length-summary")
        # 在本地模板后大段扩写（无违禁词）→ 长度门禁
        o = valid_obj()
        o["summary"] += (
            "，把今天的任务按轻重缓急排一排，先挑最容易完成的一件动手，做完之后给自己一点鼓励，"
            "再把剩下的时间留给真正重要的事，慢慢来，不必着急，也不要和别人比较，"
            "按自己的节奏推进就好，今天也请照顾好自己"
        )
        self.assertEqual(self._reason(o), "length-summary")

        # 总量门禁分支：单独收紧总量阈值，确认 drift-total / length-total 会被触发
        with mock.patch.object(jal, "AI_DRIFT_MIN_TOTAL_CONTAINMENT", 0.99):
            _, reason = jal.validate_ai_output(jdumps(rewrite), WL)
        self.assertEqual(reason, "drift-total")
        with mock.patch.object(jal, "AI_DRIFT_MAX_TOTAL_LEN_RATIO", 0.5):
            _, reason = jal.validate_ai_output(jdumps(rewrite), WL)
        self.assertEqual(reason, "length-total")
        with mock.patch.object(jal, "AI_DRIFT_MIN_TOTAL_LEN_RATIO", 0.9):
            _, reason = jal.validate_ai_output(jdumps(rewrite), WL)
        self.assertEqual(reason, "length-total")


# ---------------------------------------------------------------------------
# 4. 缓存 helpers / key 版本化
# ---------------------------------------------------------------------------
class CacheUnitTests(unittest.TestCase):
    def setUp(self):
        jal.clear_ai_cache()
        self.addCleanup(jal.clear_ai_cache)

    def test_cache_key_sensitive_to_date_model_input_and_versions(self):
        k = jal._ai_cache_key(WL, FIXED_DATE, "stub")
        self.assertEqual(len(k), 64)
        int(k, 16)
        self.assertEqual(k, jal._ai_cache_key(copy.deepcopy(WL), FIXED_DATE, "stub"))
        self.assertNotEqual(k, jal._ai_cache_key(WL, "2026-12-26", "stub"))
        self.assertNotEqual(k, jal._ai_cache_key(WL, FIXED_DATE, "other-model"))
        wl2 = copy.deepcopy(WL)
        wl2["keyword"] = "换个关键词"
        self.assertNotEqual(k, jal._ai_cache_key(wl2, FIXED_DATE, "stub"))
        wl3 = copy.deepcopy(WL)
        wl3["jobDo"][0] = wl3["jobDo"][0] + "呀"
        self.assertNotEqual(k, jal._ai_cache_key(wl3, FIXED_DATE, "stub"))
        with mock.patch.object(jal, "PROMPT_VERSION", jal.PROMPT_VERSION + "-next"):
            self.assertNotEqual(k, jal._ai_cache_key(WL, FIXED_DATE, "stub"))
        with mock.patch.object(jal, "VALIDATOR_VERSION", jal.VALIDATOR_VERSION + "-next"):
            self.assertNotEqual(k, jal._ai_cache_key(WL, FIXED_DATE, "stub"))

    def test_cache_ttl_lru_eviction_and_missing(self):
        self.assertIsNone(jal._cache_get("nope"))
        for i in range(10):
            jal._cache_put("k%d" % i, {"summary": "s%d" % i})
        self.assertEqual(len(jal._ai_cache), 8)
        self.assertNotIn("k0", jal._ai_cache)
        self.assertNotIn("k1", jal._ai_cache)
        self.assertIn("k9", jal._ai_cache)
        # 访问 k2 → 变最近；再插入应淘汰 k3
        self.assertEqual(jal._cache_get("k2"), {"summary": "s2"})
        jal._cache_put("k10", {"summary": "s10"})
        self.assertIn("k2", jal._ai_cache)
        self.assertNotIn("k3", jal._ai_cache)
        self.assertNotIn("k10", list(jal._ai_cache)[:0])  # 仅保持可读性
        self.assertIn("k10", jal._ai_cache)
        # 返回副本，外部改 dict 不污染缓存
        got = jal._cache_get("k2")
        got["summary"] = "tampered"
        self.assertEqual(jal._cache_get("k2"), {"summary": "s2"})
        # TTL：过期返回 None 且删除
        jal._cache_put("ttl", {"summary": "hello"})
        self.assertEqual(jal._cache_get("ttl"), {"summary": "hello"})
        self.assertIsNone(jal._cache_get("ttl", mono=time.monotonic() + jal.AI_CACHE_TTL_SECONDS + 1))
        self.assertNotIn("ttl", jal._ai_cache)

    def test_clear_ai_cache_clears_both_cache_and_key_locks(self):
        jal._cache_put("k", {"summary": "s"})
        jal._ai_key_locks["k"] = threading.Lock()
        jal.clear_ai_cache()
        self.assertEqual(jal._ai_cache, {})
        self.assertEqual(jal._ai_key_locks, {})


# ---------------------------------------------------------------------------
# 5. AI 配置解析（默认不配置；stub 优先；绝不触发真实外发）
# ---------------------------------------------------------------------------
class ResolveAiTests(unittest.TestCase):
    def test_stub_takes_precedence_without_reading_config(self):
        def stub(messages):  # noqa: ANN001
            return "x"
        with mock.patch.object(jal, "AI_CALLER", stub), \
             mock.patch.object(jal.ja, "_effective", side_effect=AssertionError("stub 模式不应读配置")):
            ai = jal._resolve_ai()
        self.assertEqual(ai["model"], "stub")
        self.assertIs(ai["caller"], stub)
        self.assertIsNone(ai["cfg"])

    def test_missing_config_or_error_returns_none(self):
        with mock.patch.object(jal, "AI_CALLER", None), \
             mock.patch.object(jal.ja, "_effective", side_effect=ja.AIError("未配置 AI 接口")):
            self.assertIsNone(jal._resolve_ai())
        with mock.patch.object(jal, "AI_CALLER", None), \
             mock.patch.object(jal.ja, "_effective", side_effect=ValueError("坏配置")):
            self.assertIsNone(jal._resolve_ai())

    def test_config_without_model_gives_empty_model(self):
        with mock.patch.object(jal, "AI_CALLER", None), \
             mock.patch.object(jal.ja, "_effective", return_value={}):
            ai = jal._resolve_ai()
        self.assertEqual(ai["model"], "")
        self.assertIsNone(ai["caller"])
        self.assertEqual(ai["cfg"], {})


# ---------------------------------------------------------------------------
# 6. HTTP：POST /api/almanac/interpret（真实 jobkit.Handler，stub / mock chat）
# ---------------------------------------------------------------------------
class _QuietHandler(jobkit.Handler):
    def log_message(self, fmt, *args):
        pass


@skip_without_node
class InterpretHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        self.clock = mock.patch.object(jal, "_utc_now", return_value=FIXED_NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        jal.clear_ai_cache()
        self.addCleanup(jal.clear_ai_cache)
        self.addCleanup(jal.reset_runtime_cache)
        jal.reset_runtime_cache()

    # -- helpers --------------------------------------------------------
    def request(self, method, path, body=None, headers=None, timeout=15):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            hdrs = dict(headers or {})
            if body is not None:
                hdrs.setdefault("Content-Type", "application/json")
            conn.request(method, path, body=body, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
        finally:
            conn.close()

    def get_today(self):
        st, hdrs, raw = self.request("GET", "/api/almanac/today")
        return st, hdrs, json.loads(raw.decode("utf-8"))

    def post_raw(self, raw: bytes, headers=None):
        return self.request("POST", "/api/almanac/interpret", body=raw, headers=headers)

    def post(self, payload):
        return self.post_raw(jdumps(payload).encode("utf-8"))

    def good_output(self, suffix="，今天也请照顾好自己") -> str:
        out = dict(BASE)
        out["summary"] = BASE["summary"] + suffix
        return jdumps(out)

    def assert_fallback(self, body, raw, date=FIXED_DATE, text=None):
        self.assertEqual(set(body.keys()), {"ok", "date", "usedAi", "fallback", "text", "notice"})
        self.assertIs(body["ok"], True)
        self.assertEqual(body["date"], date)
        self.assertIs(body["usedAi"], False)
        self.assertIs(body["fallback"], True)
        self.assertEqual(body["text"], BASE if text is None else text)
        self.assertEqual(body["notice"], jal.AI_FALLBACK_NOTICE)
        self.assertNotIn(b"Traceback", raw)
        self.assertNotIn(b"jobkit_almanac", raw)

    # -- 未配置 / 默认本地模板 ------------------------------------------
    def test_post_unconfigured_returns_local_template_exact(self):
        st, hdrs, public = self.get_today()
        self.assertEqual(st, 200)
        wl = jal._whitelist_from_public(public)
        self.assertEqual(wl, WL)
        self.assertEqual(jal.build_local_text(wl), BASE)
        calls = {"n": 0}

        def stub(messages):  # noqa: ANN001
            calls["n"] += 1
            raise AssertionError("未配置时不应外呼 AI")

        with mock.patch.object(jal, "AI_CALLER", stub), \
             mock.patch.object(jal, "_resolve_ai", return_value=None), \
             mock.patch.object(ja, "chat_completion", side_effect=AssertionError("no real outbound")):
            st, hdrs, raw = self.post({"date": FIXED_DATE})
        body = json.loads(raw)
        self.assertEqual(st, 200)
        self.assert_fallback(body, raw)
        self.assertEqual(calls["n"], 0)
        self.assertEqual(hdrs.get("content-type", "").split(";")[0], "application/json")
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertNotIn("model", body)
        self.assertNotIn("seed", body)
        self.assertNotIn("ids", body)

    def test_post_without_stub_uses_real_resolve_and_falls_back_when_unconfigured(self):
        def never(messages):  # noqa: ANN001
            raise AssertionError("AI_CALLER 不应被设置")

        with mock.patch.object(jal, "AI_CALLER", None), \
             mock.patch.object(ja, "_effective", side_effect=ja.AIError("未配置 AI 接口")), \
             mock.patch.object(ja, "chat_completion", side_effect=AssertionError("no real outbound")):
            st, _, raw = self.post({"date": FIXED_DATE})
        self.assertEqual(st, 200)
        body = json.loads(raw)
        self.assert_fallback(body, raw)
        self.assertIsNone(jal.AI_CALLER)
        self.assertTrue(callable(never))

    # -- stub 成功：prompt 白名单 / 缓存 / 只读 -------------------------
    def test_post_stub_success_prompt_whitelist_cache_and_readonly(self):
        st, _, public = self.get_today()
        self.assertEqual(st, 200)
        wl = jal._whitelist_from_public(public)
        before_data, before_profile = snapshot_tree(DATA), snapshot_tree(PROFILE)
        calls = []
        good = self.good_output()

        def stub(messages):  # noqa: ANN001
            calls.append(copy.deepcopy(messages))
            return good

        with mock.patch.object(jal, "AI_CALLER", stub):
            st1, hdrs1, raw1 = self.post({"date": FIXED_DATE})
            st2, _, raw2 = self.post({"date": FIXED_DATE})
        b1, b2 = json.loads(raw1), json.loads(raw2)
        self.assertEqual(st1, 200)
        self.assertEqual(st2, 200)
        self.assertEqual(hdrs1.get("content-type", "").split(";")[0], "application/json")
        self.assertEqual(set(b1.keys()), {"ok", "date", "usedAi", "fallback", "text"})
        self.assertIs(b1["ok"], True)
        self.assertIs(b1["usedAi"], True)
        self.assertIs(b1["fallback"], False)
        self.assertEqual(b1["date"], FIXED_DATE)
        self.assertEqual(b1["text"], json.loads(good))
        self.assertNotIn("notice", b1)
        self.assertEqual(b2, b1)
        self.assertEqual(len(calls), 1, "第二次应命中缓存，不再外调 AI")

        messages = calls[0]
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertEqual(messages[0]["content"], jal._AI_PROMPT_SYSTEM)
        self.assertIn("只输出一个 JSON 对象", messages[0]["content"])
        user = json.loads(messages[1]["content"])
        self.assertEqual(user, wl)
        self.assertEqual(set(user), ALLOWED_KEYS)
        self.assertEqual(user["solarTerm"], None)
        self.assertEqual(messages[1]["content"], jal.build_ai_messages(wl)[1]["content"])
        for leak in (FIXED_DATE, "Asia/Shanghai", "timezone", "userId", "seed", "local",
                     "冲蛇", "煞西", "免责声明", "lunar-javascript", "job-advice-v1", "almanac-v1"):
            self.assertNotIn(leak, messages[1]["content"], leak)
        self.assertEqual(snapshot_tree(DATA), before_data, "AI 成功路径不应写 data/")
        self.assertEqual(snapshot_tree(PROFILE), before_profile, "AI 成功路径不应写 profile/")

    def test_post_accepts_dict_result_with_stop_finish_reason(self):
        good = self.good_output("，今天也请记得喝水")

        def stub(messages):  # noqa: ANN001
            return {"content": good, "finish_reason": "stop", "usage": {"total_tokens": 3},
                    "model": "stub"}

        with mock.patch.object(jal, "AI_CALLER", stub):
            st, _, raw = self.post({"date": FIXED_DATE})
        body = json.loads(raw)
        self.assertEqual(st, 200)
        self.assertEqual(set(body.keys()), {"ok", "date", "usedAi", "fallback", "text"})
        self.assertIs(body["usedAi"], True)
        self.assertIs(body["fallback"], False)
        self.assertEqual(body["text"], json.loads(good))

    # -- POST body 严格只收 {date} -------------------------------------
    def test_post_503_when_engine_unavailable_and_ai_not_called(self):
        calls = {"n": 0}

        def stub(messages):  # noqa: ANN001
            calls["n"] += 1
            raise AssertionError("引擎不可用时不应调用 AI")

        with mock.patch.dict(os.environ, {"JOBKIT_NODE": "", "PATH": "/nonexistent"}, clear=False), \
             mock.patch.object(jal, "TRUSTED_NODE_CANDIDATES", ()), \
             mock.patch.object(jal, "AI_CALLER", stub):
            jal.reset_runtime_cache()
            st, hdrs, raw = self.post({"date": FIXED_DATE})
        body = json.loads(raw)
        self.assertEqual(st, 503)
        self.assertEqual(body, {"ok": False, "unavailable": True, "error": "历法暂不可用"})
        self.assertTrue(hdrs.get("content-type", "").startswith("application/json"))
        self.assertNotIn(b"Traceback", raw)
        self.assertNotIn(b"jobkit", raw)
        self.assertEqual(calls["n"], 0)
        jal.reset_runtime_cache()
        # 恢复后同一请求应回到 200（503 不会粘住）
        with mock.patch.object(jal, "_resolve_ai", return_value=None):
            st, _, raw = self.post({"date": FIXED_DATE})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["text"], BASE)

    def test_post_body_validation_400_matrix(self):
        calls = {"n": 0}

        def stub(messages):  # noqa: ANN001
            calls["n"] += 1
            raise AssertionError("校验失败前不应调用 AI")

        bad_payloads = [
            {},
            {"date": None},
            {"date": 20261227},
            {"date": True},
            {"date": ["2026-12-27"]},
            {"date": ""},
            {"date": "2026-2-3"},
            {"date": "2026-02-30"},
            {"date": "2026-13-01"},
            {"date": "2026-12-27 "},
            {"date": "2026-12-27T00:00:00"},
            {"date": "2026-12-27", "timezone": "UTC"},
            {"date": "2026-12-27", "userId": "u-1"},
            {"date": "2026-12-27", "seed": 0x68B0FAFD},
            {"date": "2026-12-27", "extra": None},
            {"date": "2026-12-27", "profile": {"name": "张三"}},
            {"date": "2026-12-27", "date2": "2026-12-27"},
            {"date": "2026-12-27", "traditional": {"ganzhi": {"day": "甲子"}}},
        ]
        with mock.patch.object(jal, "AI_CALLER", stub):
            for payload in bad_payloads:
                with self.subTest(payload=payload):
                    st, _, raw = self.post(payload)
                    self.assertEqual(st, 400)
                    self.assertEqual(json.loads(raw), {"ok": False, "error": BAD_BODY_ERROR})
                    self.assertNotIn(b"Traceback", raw)
            for raw_body in (b"{", b"[]", b'"2026-12-27"', b"null", b"true", b"", b"   "):
                with self.subTest(raw=raw_body):
                    st, _, raw = self.post_raw(raw_body)
                    self.assertEqual(st, 400)
                    self.assertEqual(json.loads(raw), {"ok": False, "error": BAD_BODY_ERROR})
                    self.assertNotIn(b"Traceback", raw)
            big = jdumps({"date": FIXED_DATE, "pad": "x" * 3000}).encode("utf-8")
            with self.subTest(raw="oversize"):
                st, _, raw = self.post_raw(big)
                self.assertEqual(st, 400)
                self.assertEqual(json.loads(raw), {"ok": False, "error": BAD_BODY_ERROR})
        self.assertEqual(calls["n"], 0)

    # -- 过期日期 / 上海午夜滚动 ----------------------------------------
    def test_post_stale_date_409_and_midnight_rollover(self):
        calls = {"n": 0}

        def stub(messages):  # noqa: ANN001
            calls["n"] += 1
            raise AssertionError("stale 请求不应调用 AI")

        with mock.patch.object(jal, "AI_CALLER", stub):
            for date in ("2026-12-26", "2026-12-28", "2025-07-25"):
                with self.subTest(date=date):
                    st, _, raw = self.post({"date": date})
                    self.assertEqual(st, 409)
                    self.assertEqual(json.loads(raw), {"ok": False, "stale": True, "error": STALE_ERROR})
                    self.assertNotIn(b"Traceback", raw)
            self.assertEqual(calls["n"], 0)
            # 2026-12-26 23:59:59（上海）→ 12-27 已是“明天”，409
            with mock.patch.object(jal, "_utc_now", return_value=dt.datetime(2026, 12, 26, 15, 59, 59, tzinfo=dt.timezone.utc)):
                st, _, raw = self.post({"date": "2026-12-27"})
                self.assertEqual(st, 409)
                self.assertEqual(json.loads(raw), {"ok": False, "stale": True, "error": STALE_ERROR})
                # 同一时刻，12-26 才是今日 → 200 本地模板
                with mock.patch.object(jal, "_resolve_ai", return_value=None):
                    st, _, raw = self.post({"date": "2026-12-26"})
                body = json.loads(raw)
                self.assertEqual(st, 200)
                expected_1226 = jal.build_local_text(jal._whitelist_from_public(
                    jal._public_today(jal.compute_day("2026-12-26"))))
                self.assert_fallback(body, raw, date="2026-12-26", text=expected_1226)
                self.assertIn("甲戌", json.dumps(jal._public_today(jal.compute_day("2026-12-26")), ensure_ascii=False))
            self.assertEqual(calls["n"], 0)

    # -- 坏 AI 输出矩阵（全部本地模板 fallback）-------------------------
    def test_post_bad_ai_output_falls_back_matrix(self):
        good_valid = self.good_output()
        RAISE = object()

        def with_summary(extra):
            return jdumps(obj_with_summary(extra))

        dup = valid_obj()
        dup["summary"] = dup["doText"]
        swap = valid_obj()
        swap["doText"], swap["dontText"] = swap["dontText"], swap["doText"]
        too_long_field = valid_obj()
        too_long_field["summary"] = "好" * 221
        too_long_total = {"summary": "啊" * 220, "doText": "好" * 220,
                          "dontText": "行" * 220, "tipText": "可" * 220}
        cases = [
            ("plain-text", "今天适合先做一件小事"),
            ("broken-json", "{not-json"),
            ("fenced-json", "```json\n" + good_valid + "\n```"),
            ("empty", "   "),
            ("missing-key", jdumps({k: BASE[k] for k in ("summary", "doText", "dontText")})),
            ("extra-key", jdumps(dict(BASE, extra="好"))),
            ("not-object-list", "[1, 2]"),
            ("none", None),
            ("bool", True),
            ("digit", with_summary("，先做 3 件小事")),
            ("offboard-ganzhi", with_summary("，甲子不错")),
            ("offboard-term", with_summary("，立春快到了")),
            ("stem-day", with_summary("，乙日适合沟通")),
            ("branch-hour", with_summary("，午时记得休息")),
            ("probability", with_summary("，录用概率很高")),
            ("html", with_summary("，<b>好</b>")),
            ("delay", with_summary("，干脆取消面试")),
            ("field-too-long", jdumps(too_long_field)),
            ("total-too-long", jdumps(too_long_total)),
            ("duplicate", jdumps(dup)),
            ("region-swap", jdumps(swap)),
            ("control", with_summary("\n好")),
            ("finish-length", {"content": good_valid, "finish_reason": "length"}),
            ("dict-no-content", {"finish_reason": "stop"}),
            ("exception", RAISE),
            ("s4-holiday", with_summary("，今天也是中秋节，记得吃月饼")),
            ("s4-outcome", with_summary("，今天会收到录用通知")),
            ("s4-contact", with_summary("，有问题可以加我微信详聊")),
            ("s4-medical", with_summary("，这味偏方可以治好失眠")),
            ("s4-income", with_summary("，稳赚不赔的副业等你来")),
            ("s4-drift", jdumps(dict(BASE, summary="祝你今天心情愉快，万事顺心。"))),
        ]
        for name, bad in cases:
            with self.subTest(case=name):
                jal.clear_ai_cache()
                calls = {"n": 0}

                def stub(messages, bad=bad, calls=calls):  # noqa: ANN001
                    calls["n"] += 1
                    if bad is RAISE:
                        raise RuntimeError("upstream-down")
                    return bad

                with mock.patch.object(jal, "AI_CALLER", stub):
                    st, hdrs, raw = self.post({"date": FIXED_DATE})
                body = json.loads(raw)
                self.assertEqual(st, 200, name)
                self.assert_fallback(body, raw)
                self.assertEqual(calls["n"], 1, name)
                self.assertEqual(hdrs.get("content-type", "").split(";")[0], "application/json")
                self.assertNotIn(b"upstream-down", raw)
                self.assertNotIn(b"not-json", raw)

    def test_failed_ai_output_is_not_cached_then_success_is_cached(self):
        calls = {"n": 0}
        valid = self.good_output("，今天也请照顾好自己")

        def stub(messages):  # noqa: ANN001
            calls["n"] += 1
            return "not json" if calls["n"] == 1 else valid

        with mock.patch.object(jal, "AI_CALLER", stub):
            st, _, raw = self.post({"date": FIXED_DATE})
            b1 = json.loads(raw)
            self.assert_fallback(b1, raw)
            self.assertEqual(calls["n"], 1)
            st, _, raw = self.post({"date": FIXED_DATE})
            b2 = json.loads(raw)
            self.assertEqual(st, 200)
            self.assertIs(b2["usedAi"], True)
            self.assertEqual(b2["text"], json.loads(valid))
            self.assertEqual(calls["n"], 2)
            st, _, raw = self.post({"date": FIXED_DATE})
            b3 = json.loads(raw)
            self.assertEqual(b3, b2)
            self.assertEqual(calls["n"], 2)

    def test_s4_gate_fallback_not_cached_and_notice_is_neutral(self):
        calls = {"n": 0}
        valid = self.good_output("，今天也请照顾好自己")
        bad = jdumps(obj_with_summary("，今天也是中秋节，记得吃月饼"))

        def stub(messages):  # noqa: ANN001
            calls["n"] += 1
            return bad if calls["n"] == 1 else valid

        with mock.patch.object(jal, "AI_CALLER", stub):
            st, hdrs, raw = self.post({"date": FIXED_DATE})
            b1 = json.loads(raw)
            self.assertEqual(st, 200)
            self.assert_fallback(b1, raw)
            self.assertEqual(b1["notice"], "AI 暂不可用，已保留本地提醒")
            # 失败原因/反例不得泄漏到响应中
            for leak in (b"holiday", b"drift", "中秋".encode(), "月饼".encode()):
                self.assertNotIn(leak, raw)
            self.assertEqual(hdrs.get("content-type", "").split(";")[0], "application/json")
            self.assertEqual(calls["n"], 1)
            st, _, raw2 = self.post({"date": FIXED_DATE})
            b2 = json.loads(raw2)
            self.assertEqual(st, 200)
            self.assertIs(b2["usedAi"], True)
            self.assertIs(b2["fallback"], False)
            self.assertEqual(b2["text"], json.loads(valid))
            self.assertEqual(calls["n"], 2, "S4 门禁失败不得写缓存，下一次必须重新外调")
            st, _, raw3 = self.post({"date": FIXED_DATE})
            self.assertEqual(json.loads(raw3), b2)
            self.assertEqual(calls["n"], 2, "成功结果应命中缓存")

    # -- 超时：立即 fallback；迟到结果丢弃、不缓存 ----------------------
    def test_post_ai_timeout_falls_back_and_late_result_is_discarded(self):
        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        calls = {"n": 0}

        def slow(messages):  # noqa: ANN001
            started.set()
            release.wait(5)
            finished.set()
            return self.good_output("，今天也请照顾好自己")

        def failing(messages):  # noqa: ANN001
            calls["n"] += 1
            raise RuntimeError("第二次也失败")

        with mock.patch.object(jal, "AI_TIMEOUT_SECONDS", 0.2):
            with mock.patch.object(jal, "AI_CALLER", slow):
                t0 = time.monotonic()
                st, _, raw = self.post({"date": FIXED_DATE})
                elapsed = time.monotonic() - t0
        body = json.loads(raw)
        self.assertEqual(st, 200)
        self.assert_fallback(body, raw)
        self.assertTrue(started.is_set(), "stub 应已被调用")
        self.assertGreaterEqual(elapsed, 0.15)
        self.assertLess(elapsed, 5.0, "不应等到 AI 返回")
        release.set()
        self.assertTrue(finished.wait(3), "超时后的 AI 调用应仍能在后台收尾")
        time.sleep(0.05)  # 给迟到结果“若会写缓存”留出窗口
        with mock.patch.object(jal, "AI_CALLER", failing):
            st2, _, raw2 = self.post({"date": FIXED_DATE})
            b2 = json.loads(raw2)
        self.assertEqual(st2, 200)
        self.assertIs(b2["usedAi"], False)
        self.assertEqual(b2["text"], BASE)
        self.assertEqual(calls["n"], 1, "迟到结果不得被缓存，下一次必须重新请求 AI")

    # -- 并发相同输入：只外调一次 --------------------------------------
    def test_post_concurrent_same_input_calls_ai_once(self):
        started = threading.Event()
        release = threading.Event()
        lock = threading.Lock()
        calls = {"n": 0}
        valid = self.good_output("，今天也请照顾好自己")

        def stub(messages):  # noqa: ANN001
            with lock:
                calls["n"] += 1
            started.set()
            release.wait(5)
            return valid

        with mock.patch.object(jal, "AI_CALLER", stub):
            with ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(self.post, {"date": FIXED_DATE})
                f2 = pool.submit(self.post, {"date": FIXED_DATE})
                self.assertTrue(started.wait(3), "第一个请求应已开始调用 stub")
                time.sleep(0.3)  # 给第二个请求进入等待锁的时间
                release.set()
                r1 = f1.result(timeout=10)
                r2 = f2.result(timeout=10)
        self.assertEqual(r1[0], 200)
        self.assertEqual(r2[0], 200)
        b1, b2 = json.loads(r1[2]), json.loads(r2[2])
        self.assertIs(b1["usedAi"], True)
        self.assertEqual(b2, b1)
        self.assertEqual(calls["n"], 1, "相同输入并发应合并为一次 AI 外调")

    # -- 缓存过期后重新外调 --------------------------------------------
    def test_post_cache_expiry_refetches(self):
        suffixes = iter(["，今天也请照顾好自己", "，今天也请记得喝水"])
        calls = {"n": 0}

        def stub(messages):  # noqa: ANN001
            calls["n"] += 1
            out = dict(BASE)
            out["summary"] = BASE["summary"] + next(suffixes)
            return jdumps(out)

        with mock.patch.object(jal, "AI_CALLER", stub):
            st, _, raw = self.post({"date": FIXED_DATE})
            b1 = json.loads(raw)
            self.assertEqual(st, 200)
            self.assertIs(b1["usedAi"], True)
            self.assertEqual(calls["n"], 1)
            self.assertEqual(len(jal._ai_cache), 1)
            key = next(iter(jal._ai_cache))
            jal._ai_cache[key]["expires"] = time.monotonic() - 1
            st, _, raw = self.post({"date": FIXED_DATE})
            b2 = json.loads(raw)
        self.assertEqual(st, 200)
        self.assertIs(b2["usedAi"], True)
        self.assertEqual(calls["n"], 2, "缓存过期后应重新外调")
        self.assertNotEqual(b2["text"], b1["text"])
        self.assertEqual(b2["text"]["summary"], BASE["summary"] + "，今天也请记得喝水")

    # -- 复用 jobkit_ai.chat_completion（mock 掉，无网络）---------------
    def test_post_uses_chat_completion_with_effective_config(self):
        cfg = {"model": "fake-model", "base_url": "http://127.0.0.1:9/v1", "api_key": "", "timeout": 1}
        seen = []
        valid = self.good_output("，今天也请照顾好自己")

        def fake_chat(c, messages):
            seen.append((c, messages))
            return {"content": valid, "finish_reason": "stop", "model": "fake-model"}

        with mock.patch.object(jal, "AI_CALLER", None), \
             mock.patch.object(ja, "_effective", return_value=cfg) as eff, \
             mock.patch.object(ja, "chat_completion", fake_chat):
            st, _, raw = self.post({"date": FIXED_DATE})
            b1 = json.loads(raw)
            st2, _, raw2 = self.post({"date": FIXED_DATE})
            b2 = json.loads(raw2)
        self.assertEqual(st, 200)
        self.assertIs(b1["usedAi"], True)
        self.assertEqual(b1["text"], json.loads(valid))
        self.assertEqual(b2, b1)
        self.assertEqual(len(seen), 1, "缓存命中后不应再次调用 chat_completion")
        self.assertTrue(eff.called)
        c, messages = seen[0]
        self.assertIs(c, cfg)
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertEqual(messages[1]["content"], jal.build_ai_messages(WL)[1]["content"])

    # -- 最外层安全网：AI 编排层意外异常 → 200 本地模板 ------------------
    def test_internal_interpret_exception_falls_back_200_without_leak(self):
        with mock.patch.object(jal, "_resolve_ai", return_value=None), \
             mock.patch.object(jal, "_interpret_payload", side_effect=RuntimeError("secret boom")):
            st, _, raw = self.post({"date": FIXED_DATE})
        body = json.loads(raw)
        self.assertEqual(st, 200)
        self.assert_fallback(body, raw)
        self.assertNotIn(b"boom", raw)
        self.assertNotIn(b"RuntimeError", raw)

    # -- AI 不会改动历法 / 盘面 ----------------------------------------
    def test_ai_never_changes_get_calendar_payload(self):
        st, _, before = self.get_today()
        self.assertEqual(st, 200)
        with mock.patch.object(jal, "AI_CALLER", lambda messages: self.good_output()):
            st, _, raw = self.post({"date": FIXED_DATE})
            self.assertIs(json.loads(raw)["usedAi"], True)
        st, _, after = self.get_today()
        self.assertEqual(st, 200)
        self.assertEqual(before, after)
        self.assertEqual(after["date"], FIXED_DATE)

    # -- OPTIONS 同源预检仍然可用 ----------------------------------------
    def test_options_preflight_still_works(self):
        origin = "http://127.0.0.1:%d" % self.port
        st, hdrs, raw = self.request("OPTIONS", "/api/almanac/interpret",
                                     headers={"Origin": origin,
                                              "Access-Control-Request-Method": "POST",
                                              "Access-Control-Request-Headers": "Content-Type"})
        self.assertEqual(st, 204)
        self.assertEqual(hdrs.get("access-control-allow-origin"), origin)
        self.assertIn("POST", hdrs.get("access-control-allow-methods", ""))
        self.assertEqual(raw, b"")


if __name__ == "__main__":
    unittest.main(verbosity=2)
