# -*- coding: utf-8 -*-
"""审阅台关键词高亮的隔离测试（不需要浏览器，不碰真实 data/）。

运行：cd 求职工作台 && python3 -m unittest tests.test_review_ux -v
"""

import html
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

import jobkit_resume_review as jrv

JID = "job-ux001"
MARK_RE = re.compile(r'<mark class="rv-kw-mark">(.*?)</mark>', re.S)


class ReviewHighlightCase(unittest.TestCase):
    def setUp(self):
        self._old_base = jrv.BASE_DIR
        self.tmp = Path(tempfile.mkdtemp(prefix="jr-ux-"))
        (self.tmp / "data" / "jobs").mkdir(parents=True)
        (self.tmp / "profile" / "resume_library").mkdir(parents=True)
        jrv.set_base_dir(self.tmp)
        job = {"id": JID, "title": "抖音运营主管", "tags": ["千川"], "search_keywords": "抖音 运营"}
        (self.tmp / "data" / "jobs" / (JID + ".json")).write_text(
            json.dumps(job, ensure_ascii=False), encoding="utf-8")
        self.md = (
            "# 张三\n\n"
            "- 抖音运营与千川投放，熟悉 C++ 和 ROI\n\n"
            "## 项目经历\n\n"
            "- 负责 A/B 测试，转化率提升 20%\n"
        )
        (self.tmp / "profile" / "resume_library" / "index.json").write_text(
            json.dumps({"active_id": "res-ux"}, ensure_ascii=False), encoding="utf-8")
        (self.tmp / "profile" / "resume_library" / "res-ux.json").write_text(
            json.dumps({"id": "res-ux", "name": "测试", "online_md": self.md}, ensure_ascii=False),
            encoding="utf-8")

    def tearDown(self):
        jrv.set_base_dir(self._old_base)
        shutil.rmtree(str(self.tmp), ignore_errors=True)

    def _visible_text(self, page):
        body = page.split('<article class="resume"', 1)[1].split("</article>", 1)[0]
        return html.unescape(re.sub(r"</?mark[^>]*>", "", body))

    def test_highlight_only_visible_text_and_keeps_text_attributes(self):
        page = jrv.preview(JID, "classic", {}, text=self.md, keywords=["抖音运营", "千川", "c++", "a/b"])
        marks = MARK_RE.findall(page)
        self.assertIn("抖音运营", marks)
        self.assertIn("千川", marks)
        # 英文按字面、忽略大小写；+ 是普通字符，不能当正则量词。
        self.assertIn("C++", marks)
        # 大小写不敏感，保留原文写法。
        self.assertTrue(any(m.lower() == "千川" for m in marks))
        # 不把关键词写进 href / class / title 等属性里。
        self.assertEqual(page.count('class="resume"'), 1)
        head = page.split('<article class="resume"', 1)[0].split("</style>", 1)[1]
        self.assertNotIn("rv-kw-mark", head)
        # 去掉 mark 后可见文字与无高亮时完全一致（不改正文）。
        plain = jrv.preview(JID, "classic", {}, text=self.md)
        self.assertEqual(self._visible_text(page), self._visible_text(plain))
        # 标签序列（去掉 mark 包裹）与无高亮 HTML 一致。
        strip = lambda s: re.findall(r"<[^>]+>", s.replace('<mark class="rv-kw-mark">', "").replace("</mark>", ""))
        self.assertEqual(strip(page), strip(plain))

    def test_regex_special_and_entity_keywords_do_not_break_html(self):
        md = "- C++ / a.b / (x) / [量词] / Python &amp; 抖音\n"
        page = jrv.preview(JID, keywords=["(", "[", ".*", "a.b", "C++", "&"], text=md)
        # 特殊字符都按字面匹配：a.b / C++ / ( / [ 都只命中真实文字，不崩。
        self.assertIn('<mark class="rv-kw-mark">a.b</mark>', page)
        self.assertIn('<mark class="rv-kw-mark">C++</mark>', page)
        self.assertIn('<mark class="rv-kw-mark">(</mark>', page)
        self.assertIn('<mark class="rv-kw-mark">[</mark>', page)
        # 实体解码后匹配，输出仍是安全文本（& 不会把 &amp; 截断成坏实体）。
        self.assertIn('<mark class="rv-kw-mark">&amp;</mark>', page)
        self.assertIn("alert", jrv.preview(JID, keywords=["alert"], text="<script>alert(1)</script>"))
        # 空关键词 / 空白 / 空列表：不高亮，也不报错。
        for kws in ("", [], ["  ", ""], None):
            self.assertNotIn("<mark", jrv.preview(JID, keywords=kws, text=self.md))

    def test_state_and_settings_keep_highlight_after_refresh(self):
        # 首次 state 使用默认关键词，预览 HTML 里已有关键词 mark。
        st0 = jrv.api_payload(JID)["state"]
        # 默认关键词里“抖音运营”比“抖音”长，命中长词。
        self.assertIn('<mark class="rv-kw-mark">抖音运营</mark>', st0["preview_html"])
        # 保存自定义关键词后，刷新 state 仍按它高亮。
        jrv.api_dispatch("settings", body={"job": JID, "keywords": ["C++"]})
        st1 = jrv.api_payload(JID)["state"]
        self.assertIn('<mark class="rv-kw-mark">C++</mark>', st1["preview_html"])
        self.assertNotIn('<mark class="rv-kw-mark">抖音</mark>', st1["preview_html"])
        # 清空后不高亮，且不误用默认关键词。
        jrv.api_dispatch("settings", body={"job": JID, "keywords": []})
        st2 = jrv.api_payload(JID)["state"]
        self.assertNotIn("<mark", st2["preview_html"])

    def test_api_preview_accepts_values_without_saving_and_default_is_plain(self):
        jrv.api_dispatch("settings", body={"job": JID, "keywords": ["抖音"]})
        # API 预览不传 keywords 时沿用已保存的覆盖关键词（与预检口径一致）。
        page = jrv.api_dispatch("preview", body={"job": JID, "text": self.md})["html"]
        self.assertIn('<mark class="rv-kw-mark">抖音</mark>', page)
        # 本次请求显式传的 keywords 覆盖已保存值，且不落盘。
        page2 = jrv.api_dispatch(
            "preview", body={"job": JID, "text": self.md, "keywords": "C#,C++"})["html"]
        self.assertIn('<mark class="rv-kw-mark">C++</mark>', page2)
        self.assertNotIn('<mark class="rv-kw-mark">抖音</mark>', page2)
        self.assertEqual(jrv.api_payload(JID)["state"]["settings"]["keywords"], ["抖音"])
        # 直接调用 preview() 不传 keywords 时保持旧行为：不加高亮。
        self.assertNotIn("<mark", jrv.preview(JID, text=self.md))


if __name__ == "__main__":
    unittest.main()
