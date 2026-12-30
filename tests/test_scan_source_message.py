"""DOC-09: scan 缺少 sources.json 时不应提示复制不存在的示例文件。"""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import jobkit as jk


class ScanSourceGuidanceTest(unittest.TestCase):
    def test_missing_source_lists_inline_minimal_example(self):
        old = jk.PROFILE
        try:
            with tempfile.TemporaryDirectory(prefix="jobkit-scan-") as tmp:
                jk.PROFILE = Path(tmp)
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(jk._load_sources(), [])
                text = out.getvalue()
                self.assertIn("请手动创建", text)
                self.assertIn('"sources"', text)
                self.assertIn('"url"', text)
                self.assertNotIn("cp ", text)
        finally:
            jk.PROFILE = old

    def test_existing_example_still_prints_copy_command(self):
        old = jk.PROFILE
        try:
            with tempfile.TemporaryDirectory(prefix="jobkit-scan-") as tmp:
                jk.PROFILE = Path(tmp)
                (jk.PROFILE / "sources.example.json").write_text('{"sources": []}')
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(jk._load_sources(), [])
                self.assertIn("cp ", out.getvalue())
        finally:
            jk.PROFILE = old


if __name__ == "__main__":
    unittest.main()
