# -*- coding: utf-8 -*-
"""在线简历库的隔离测试：旧数据缺少 structured 时不能被猜结构后保存。

运行：cd 求职工作台 && python3 -m unittest tests.test_resume_lib -v
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import jobkit_resume_lib as jrl
import jobkit_resume_struct as jrs


RID = "res-261224-999999-old1"
LEGACY_MD = (
    "# 运营主管版\n\n"
    "## 求职意向\n\n"
    "抖音运营经理 / 主管 ｜ 上海 ｜ 工作时长：7 年\n\n"
    "## 工作经历\n\n"
    "- 某公司｜2023.01–至今｜抖音运营主管\n"
)


class ResumeLibLegacyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jr-lib-"))
        self.patcher = mock.patch.multiple(
            jrl,
            PROFILE=self.tmp / "profile",
            LIB=self.tmp / "profile" / "resume_library",
            ORIGINALS=self.tmp / "profile" / "resume_library" / "originals",
            INDEX=self.tmp / "profile" / "resume_library" / "index.json",
            LEGACY_MAIN=self.tmp / "profile" / "主简历.md",
        )
        self.patcher.start()
        jrl._ensure()
        jrl._atomic_json(jrl.INDEX, {"active_id": RID})
        legacy = {
            "id": RID,
            "name": "运营主管版",
            "source_filename": "运营主管版.md",
            "source_text": LEGACY_MD,
            "online_md": LEGACY_MD,
            "status": "parsed",
            "parse_model": "",
            "created_at": "2026-12-24T01:00:00+08:00",
            "updated_at": "2026-12-24T01:00:00+08:00",
            "original_file": "",
        }
        self.raw_path = jrl._resume_path(RID)
        jrl._atomic_json(self.raw_path, legacy)

    def tearDown(self):
        self.patcher.stop()
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_structured_is_not_replaced_by_guessed_structure(self):
        got = jrl.get_resume(RID)
        self.assertFalse(got["has_structured"])
        self.assertIsNone(got["structured"])
        self.assertEqual(got["online_md"], LEGACY_MD)
        self.assertEqual(got["source_text"], LEGACY_MD)

    def test_saving_structured_over_legacy_is_blocked(self):
        guessed = jrs.normalize(jrs.from_markdown(LEGACY_MD))
        with self.assertRaises(jrl.ResumeLibError):
            jrl.save_resume(RID, name="运营主管版", structured=guessed)
        raw = jrl._load_raw(RID)
        self.assertNotIn("structured", raw)
        self.assertEqual(raw["online_md"], LEGACY_MD)
        self.assertEqual(raw.get("manual_edited_at"), None)

    def test_saving_plain_markdown_over_legacy_is_blocked(self):
        with self.assertRaises(jrl.ResumeLibError):
            jrl.save_resume(RID, name="运营主管版", online_md=LEGACY_MD + "\n新内容")
        self.assertEqual(jrl._load_raw(RID)["online_md"], LEGACY_MD)

    def test_save_works_after_structured_exists(self):
        raw = jrl._load_raw(RID)
        struct = jrs.normalize(jrs.from_markdown(LEGACY_MD))
        struct["summary"] = "有真实数据的核心优势。"
        raw["structured"] = struct
        jrl._atomic_json(self.raw_path, raw)
        got = jrl.save_resume(RID, name="运营主管版-已拆分", structured=struct)
        self.assertEqual(got["name"], "运营主管版-已拆分")
        self.assertTrue(got["has_structured"])
        self.assertTrue(got["structured"]["summary"])


if __name__ == "__main__":
    unittest.main()
