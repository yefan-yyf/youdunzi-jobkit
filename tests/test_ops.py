# -*- coding: utf-8 -*-
"""扩展能力测试：备份 / 恢复、扩展 zip、状态汇总、只读 MCP server。

全部使用临时目录里的假数据，不读写真实 data/ 与 profile/。
运行：python3 -m unittest discover -s tests -v
"""
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_ops as ops  # noqa: E402
import mcp_server as mcp  # noqa: E402


# ---------------------------------------------------------------------------
# 临时工作台测试数据
# ---------------------------------------------------------------------------

def _put(base, rel, content):
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    elif isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _populate(base, junk=True):
    """建一个假工作台。junk=True 时额外放入应被备份/恢复排除的杂项和密钥。"""
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)

    _put(base, "data/jobs/j1.json", {
        "id": "j1", "title": "抖音运营主管", "company": "甲科技", "location": "上海",
        "salary": "20-30K", "source": "BOSS直聘", "url": "https://example.invalid/j1",
        "status": "待评估", "score": None, "verdict": "",
        "jd": "岗位 JD：负责抖音短视频账号运营、内容策划与投放复盘。要求熟悉抖音生态。",
        "tags": ["抖音", "运营"],
        "events": [{"at": "2026-01-01T10:00:00+08:00", "text": "状态：待评估"}],
        "created_at": "2026-01-01T10:00:00+08:00", "updated_at": "2026-01-01T10:00:00+08:00",
    })
    _put(base, "data/jobs/j2.json", {
        "id": "j2", "title": "直播投放经理", "company": "乙科技", "location": "上海",
        "salary": "25-35K", "source": "猎聘", "url": "https://example.invalid/j2",
        "status": "已投递", "score": 85, "verdict": "可看",
        "jd": "负责直播投放与千川计划优化，侧重 ROI 复盘。",
        "tags": ["千川"],
        "events": [{"at": "2026-01-02T09:00:00+08:00", "text": "状态：待评估 → 已投递"}],
        "created_at": "2026-01-02T09:00:00+08:00", "updated_at": "2026-01-02T09:00:00+08:00",
    })
    _put(base, "data/reports/j1.md", "# 评估报告 j1\nREPORT-MARKER")
    _put(base, "data/resumes/j1.md", "# 定制简历 j1\nRESUME-MARKER")
    _put(base, "data/resumes/j1.pdf", b"%PDF-1.4 sample custom resume")
    _put(base, "data/greetings/j1.md", "您好，GREETING-MARKER")
    _put(base, "data/interview/j1.md", "# 面试准备 j1\nINTERVIEW-MARKER")
    _put(base, "data/search/srch-1.json", {"id": "srch-1", "status": "done"})
    _put(base, "data/screening/scr-1.json", {"id": "scr-1", "status": "done"})
    _put(base, "data/assessments/a1.json", {
        "job_id": "j1", "generated_at": "2026-01-03T10:00:00+08:00",
        "verdict": "推荐",
        "computed": {"score": 82, "coverage": 0.75, "coverage_pct": 75, "counts": {"match": 3}},
        "gates": [{"status": "pass"}, {"status": "fail"}],
        "summary": "证据评分测试摘要", "model": "test-model",
    })
    _put(base, "data/resume_workbench/rw-1.json", {"id": "rw-1"})
    _put(base, "data/crm/store.json", {"tasks": [
        {"id": "t1", "title": "跟进甲科技", "due_at": "2020-01-01T00:00:00+08:00",
         "job_id": "j1", "priority": "高", "done": False, "notes": "测试任务",
         "created_at": "2019-12-01T00:00:00+08:00", "updated_at": "2020-01-01T00:00:00+08:00"},
        {"id": "t2", "title": "已完成任务", "done": True, "job_id": "j2",
         "done_at": "2026-01-04T10:00:00+08:00", "created_at": "2026-01-01T10:00:00+08:00"},
    ]})
    _put(base, "data/sources/s1.json", {"id": "s1", "name": "官网"})
    _put(base, "data/search_exclusions.json", {"items": [{"url": "https://example.invalid/x", "reason": "测试"}]})
    _put(base, "data/onboarding.json", {"done": True})
    _put(base, "data/future_data/notes.txt", "FUTURE-DIR-CONTENT")

    _put(base, "profile/config.json", {"name": "测试用户"})
    _put(base, "profile/事实底稿.md", "# 事实底稿\nFACT-MARKER-123")
    _put(base, "profile/主简历.md", "# 主简历\nRESUME-MASTER-MARKER-456")
    _put(base, "profile/求职画像.md", "# 求职画像\nPROFILE-MARKER")
    _put(base, "profile/stories.json", {"stories": [{"title": "story-1"}]})
    _put(base, "profile/application.json", {"applications": []})
    _put(base, "profile/browser_sites.json", {"sites": []})
    _put(base, "profile/sources.json", {"sources": []})
    _put(base, "profile/resume_library/index.json", {"active_id": "res-1"})
    _put(base, "profile/resume_library/res-1.json", {
        "id": "res-1", "name": "主简历-测试", "status": "已核对",
        "updated_at": "2026-01-05T10:00:00+08:00", "source_filename": "简历.pdf",
        "online_md": "# 在线简历\nONLINE-RESUME-MARKER",
    })
    _put(base, "profile/resume_library/简历.pdf", b"%PDF-1.4 small resume")
    _put(base, "profile/主简历原件-v1.pdf", b"%PDF-1.4 source resume")

    if not junk:
        return base

    # 永远不能进入备份 / 不能被恢复覆盖的敏感或运行时数据。
    _put(base, "data/.capture_token", "SECRET-CAPTURE-TOKEN-9f8e")
    _put(base, "data/ai_config.json", {"api_key": "SECRET-AI-KEY", "base_url": "http://127.0.0.1:9"})
    _put(base, "data/ai_log.jsonl", '{"note":"SECRET-AI-LOG"}\n')
    _put(base, "data/browser-profile/Cookies", "SECRET-COOKIE=abc")
    _put(base, "data/browser-profile/Local State", '{"secret":"SECRET-BROWSER-STATE"}')
    _put(base, "data/browser-session.json", '{"port":9222,"secret":"SECRET-SESSION"}')
    _put(base, "data/backups/old.zip", b"OLD-BACKUP-BYTES")

    # 临时文件 / 隐藏文件 / 允许列表外的 profile 文件。
    _put(base, "data/__pycache__/junk.pyc", b"JUNK-PYC")
    _put(base, "data/jobs/.hidden-job.json", {"id": "hidden"})
    _put(base, "data/jobs/.DS_Store", b"JUNK-DS")
    _put(base, "data/jobs/j1.tmp", "TEMP-CONTENT")
    _put(base, "data/jobs/._j1.json", "APPLEJUNK")
    _put(base, "data/jobs/j2.temp", "TEMP-2")
    _put(base, "profile/extra.json", {"should": "not include"})
    _put(base, "profile/.hidden-profile.md", "HIDDEN-PROFILE")
    _put(base, "profile/resume_library/.hidden-resume.json", "HIDDEN-RESUME")
    _put(base, "profile/resume_library/temp.tmp", "TEMP-RESUME")
    return base


def _make_zip(entries):
    """手工造 zip；条目名按原样写入，用于测试路径校验。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            if isinstance(data, str):
                data = data.encode("utf-8")
            info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    return buf.getvalue()


def _zip_names(data):
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return [info.filename for info in zf.infolist() if not info.is_dir()]


# ---------------------------------------------------------------------------
# 导出 / 摘要
# ---------------------------------------------------------------------------

class BackupExportTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-backup-test-")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name) / "base"
        _populate(self.base, junk=True)

    def test_export_contains_scope_and_excludes_secrets(self):
        data = ops.export_backup_zip(base=self.base)
        self.assertIsInstance(data, bytes)
        self.assertLessEqual(len(data), ops.MAX_BACKUP_BYTES + 2 * 1024 * 1024)

        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = [i.filename for i in zf.infolist() if not i.is_dir()]
            roots = {name.split("/", 1)[0] for name in names}
            self.assertEqual(len(roots), 1, names)
            root = next(iter(roots))
            self.assertTrue(root.startswith(ops.BACKUP_ROOT_PREFIX), root)
            manifest_name = root + "/manifest.json"
            self.assertIn(manifest_name, names)
            manifest = json.loads(zf.read(manifest_name).decode("utf-8"))
            contents = b"".join(zf.read(n) for n in names if n != manifest_name)

        expected = [
            "data/jobs/j1.json", "data/jobs/j2.json", "data/reports/j1.md",
            "data/resumes/j1.md", "data/resumes/j1.pdf", "data/greetings/j1.md",
            "data/interview/j1.md", "data/search/srch-1.json", "data/screening/scr-1.json",
            "data/assessments/a1.json", "data/resume_workbench/rw-1.json",
            "data/crm/store.json", "data/sources/s1.json",
            "data/search_exclusions.json", "data/onboarding.json",
            "profile/config.json", "profile/事实底稿.md", "profile/主简历.md",
            "profile/求职画像.md", "profile/stories.json", "profile/application.json",
            "profile/browser_sites.json", "profile/sources.json",
            "profile/resume_library/index.json", "profile/resume_library/res-1.json",
            "profile/resume_library/简历.pdf", "profile/主简历原件-v1.pdf",
        ]
        for rel in expected:
            self.assertIn(root + "/" + rel, names, rel)

        joined = "\n".join(names)
        for bad in ("data/.capture_token", "data/ai_config.json", "data/ai_log.jsonl",
                    "data/browser-profile", "data/browser-session.json", "data/backups",
                    "__pycache__", ".hidden-job.json", ".DS_Store", "/._", "j1.tmp",
                    "j2.temp", "profile/extra.json", ".hidden-profile.md",
                    ".hidden-resume.json", "temp.tmp", "data/future_data"):
            self.assertNotIn(bad, joined, bad)

        for secret in (b"SECRET-CAPTURE-TOKEN-9f8e", b"SECRET-AI-KEY", b"SECRET-AI-LOG",
                       b"SECRET-COOKIE", b"SECRET-BROWSER-STATE", b"SECRET-SESSION",
                       b"OLD-BACKUP-BYTES", b"JUNK-PYC", b"APPLEJUNK", b"TEMP-CONTENT",
                       b"HIDDEN-PROFILE", b"HIDDEN-RESUME", b"JUNK-DS"):
            self.assertNotIn(secret, contents, secret)

        self.assertEqual(manifest["format"], ops.BACKUP_FORMAT)
        self.assertEqual(manifest["version"], ops.BACKUP_VERSION)
        self.assertEqual(manifest["file_count"], len(names) - 1)
        self.assertEqual(manifest["root"], root)
        self.assertIn("已跳过未登记的数据项（不在备份清单内）：data/future_data",
                      manifest["warnings"])
        excluded_keys = {item["key"] for item in manifest["excluded"]}
        self.assertIn("data/.capture_token", excluded_keys)
        self.assertIn("data/ai_config.json", excluded_keys)
        self.assertIn("data/browser-profile/", excluded_keys)

        summary = ops.backup_summary(data)
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["format"], ops.BACKUP_FORMAT)
        self.assertEqual(summary["file_count"], len(names) - 1)
        self.assertEqual(summary["total_bytes"], manifest["total_bytes"])
        self.assertEqual(summary["zip_bytes"], len(data))
        self.assertEqual({f["path"] for f in summary["files"]},
                         {n[len(root) + 1:] for n in names if n != manifest_name})
        self.assertEqual(summary["warnings"],
                         ["已跳过未登记的数据项（不在备份清单内）：data/future_data"])
        category_keys = {c["key"] for c in summary["categories"]}
        for key in ("data/jobs", "data/reports", "data/resumes", "data/greetings",
                    "data/interview", "data/search", "data/screening",
                    "data/search_exclusions.json", "data/assessments",
                    "data/resume_workbench", "data/crm", "data/sources", "profile"):
            self.assertIn(key, category_keys)

        # 同一份备份从路径读取也能得到相同摘要。
        path = Path(self._tmp.name) / "backup.zip"
        path.write_bytes(data)
        from_path = ops.backup_summary(path)
        self.assertEqual(from_path["file_count"], summary["file_count"])
        self.assertEqual(from_path["total_bytes"], summary["total_bytes"])
        self.assertEqual({f["path"] for f in from_path["files"]},
                         {f["path"] for f in summary["files"]})

        # 摘要本身也不能泄密。
        dumped = json.dumps(summary, ensure_ascii=False)
        self.assertNotIn("SECRET-", dumped)

    def test_large_pdf_is_skipped_and_reported(self):
        big = self.base / "profile" / "resume_library" / "超大附件.pdf"
        with open(big, "wb") as handle:
            handle.truncate(ops.MAX_FILE_BYTES + 1)
        data = ops.export_backup_zip(base=self.base)
        summary = ops.backup_summary(data)
        skipped = {item["path"]: item for item in summary["skipped"]}
        rel = "profile/resume_library/超大附件.pdf"
        self.assertIn(rel, skipped)
        self.assertIn("20MB", skipped[rel]["reason"])
        self.assertFalse(any(n.endswith("超大附件.pdf") for n in _zip_names(data)))
        paths = {f["path"] for f in summary["files"]}
        self.assertIn("profile/resume_library/简历.pdf", paths)
        self.assertNotIn(rel, paths)
        self.assertEqual(summary["file_count"], len(paths))

    def test_summary_rejects_garbage(self):
        with self.assertRaises(ops.BackupError):
            ops.backup_summary(b"this is not a zip file")
        with self.assertRaises(ops.BackupError):
            ops.backup_summary(Path(self._tmp.name) / "missing.zip")


# ---------------------------------------------------------------------------
# 恢复
# ---------------------------------------------------------------------------

class RestoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-restore-test-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.source = self.tmp / "source"
        _populate(self.source, junk=True)
        self.zdata = ops.export_backup_zip(base=self.source)
        self.summary = ops.backup_summary(self.zdata)

    def _target(self):
        target = self.tmp / "target"
        _populate(target, junk=True)
        return target

    @staticmethod
    def _protected_before(target):
        rels = ["data/.capture_token", "data/ai_config.json", "data/ai_log.jsonl",
                "data/browser-profile/Cookies", "data/browser-profile/Local State",
                "data/browser-session.json"]
        return {rel: (target / rel).read_bytes() for rel in rels}

    def _snapshot_paths(self, snapshot_path):
        return {f["path"] for f in ops.backup_summary(snapshot_path)["files"]}

    def test_merge_restores_files_and_snapshots_previous_state(self):
        target = self._target()
        protected = self._protected_before(target)

        # 目标比备份更新：改过 j1、删过报告、加了备份外的岗位和简历。
        changed = json.loads((self.source / "data/jobs/j1.json").read_text("utf-8"))
        changed["status"] = "已拒"
        changed["title"] = "TARGET-ONLY-TITLE"
        _put(target, "data/jobs/j1.json", changed)
        _put(target, "data/jobs/old-only.json", {"id": "old-only", "title": "只在目标库"})
        (target / "data/reports/j1.md").unlink()
        (target / "profile/stories.json").unlink()
        _put(target, "profile/resume_library/res-old.json", {"id": "res-old"})
        (target / "profile/事实底稿.md").write_text("# 目标旧版本\nTARGET-OLD-FACT", encoding="utf-8")

        backups_before = {p.name for p in (target / "data/backups").glob("*.zip")}
        result = ops.restore_backup_zip(self.zdata, mode="merge", base=target)

        self.assertTrue(result["ok"])
        self.assertEqual(result["mode"], "merge")
        self.assertFalse(result["dry_run"])
        self.assertTrue(result["requires_reload"])
        self.assertEqual(result["restored_files"], self.summary["file_count"])
        self.assertEqual(result["restored_bytes"], self.summary["total_bytes"])
        self.assertIn("data/jobs", result["scopes"])
        self.assertIn("profile/resume_library", result["scopes"])

        snapshot = result["snapshot"]
        self.assertIsInstance(snapshot, dict)
        snap_path = target / snapshot["path"]
        self.assertTrue(snapshot["path"].startswith("data/backups/pre-restore-"))
        self.assertTrue(snap_path.is_file())
        self.assertEqual(snapshot["bytes"], snap_path.stat().st_size)
        self.assertGreater(snapshot["bytes"], 0)

        snap_paths = self._snapshot_paths(snap_path)
        self.assertIn("data/jobs/old-only.json", snap_paths)
        with zipfile.ZipFile(snap_path) as zf:
            fact_names = [n for n in zf.namelist() if n.endswith("/profile/事实底稿.md")]
            self.assertEqual(len(fact_names), 1)
            self.assertIn("TARGET-OLD-FACT", zf.read(fact_names[0]).decode("utf-8"))

        for rel in ("data/jobs/j1.json", "data/reports/j1.md", "profile/stories.json",
                    "profile/事实底稿.md", "data/resumes/j1.pdf"):
            self.assertEqual((target / rel).read_bytes(), (self.source / rel).read_bytes(), rel)
        self.assertTrue((target / "data/jobs/old-only.json").exists())
        self.assertTrue((target / "profile/resume_library/res-old.json").exists())

        for rel, raw in protected.items():
            self.assertEqual((target / rel).read_bytes(), raw, rel)
        backups_after = {p.name for p in (target / "data/backups").glob("*.zip")}
        self.assertTrue(backups_before <= backups_after)
        self.assertIn(snap_path.name, backups_after)

    def test_dry_run_changes_nothing(self):
        target = self._target()
        changed = json.loads((self.source / "data/jobs/j1.json").read_text("utf-8"))
        changed["status"] = "已拒"
        _put(target, "data/jobs/j1.json", changed)
        removed = target / "data/reports/j1.md"
        removed.unlink()
        before_job = (target / "data/jobs/j1.json").read_bytes()
        before_snapshots = sorted(p.name for p in (target / "data/backups").glob("*.zip"))

        result = ops.restore_backup_zip(self.zdata, mode="merge", dry_run=True, base=target)

        self.assertTrue(result["ok"])
        self.assertTrue(result["dry_run"])
        self.assertIsNone(result["snapshot"])
        self.assertEqual(result["restored_files"], self.summary["file_count"])
        self.assertEqual(result["restored_bytes"], self.summary["total_bytes"])
        self.assertIn("dry run", result["message"])
        self.assertFalse(removed.exists())
        self.assertEqual((target / "data/jobs/j1.json").read_bytes(), before_job)
        after_snapshots = sorted(p.name for p in (target / "data/backups").glob("*.zip"))
        self.assertEqual(before_snapshots, after_snapshots)

    def test_replace_drops_old_scope_members_but_protects_secrets(self):
        target = self._target()
        protected = self._protected_before(target)
        _put(target, "data/jobs/old-only.json", {"id": "old-only"})
        _put(target, "data/reports/old-report.md", "OLD-REPORT")
        _put(target, "profile/resume_library/res-old.json", {"id": "res-old"})
        _put(target, "data/custom-scope/keep.txt", "OUT-OF-SCOPE-USER-DATA")
        _put(target, "profile/extra.json", {"target": "only"})
        (target / "profile/事实底稿.md").write_text("# 目标旧版本\nOLD-FACT-BEFORE-REPLACE", encoding="utf-8")

        result = ops.restore_backup_zip(self.zdata, mode="replace", base=target)

        self.assertTrue(result["ok"])
        self.assertEqual(result["mode"], "replace")
        self.assertEqual(result["restored_files"], self.summary["file_count"])
        self.assertFalse((target / "data/jobs/old-only.json").exists())
        self.assertFalse((target / "data/reports/old-report.md").exists())
        self.assertFalse((target / "profile/resume_library/res-old.json").exists())
        # 备份里没有涉及的 scope 不动。
        self.assertTrue((target / "data/custom-scope/keep.txt").exists())
        self.assertTrue((target / "profile/extra.json").exists())
        for rel in ("data/jobs/j1.json", "data/reports/j1.md", "profile/事实底稿.md",
                    "profile/resume_library/res-1.json"):
            self.assertEqual((target / rel).read_bytes(), (self.source / rel).read_bytes(), rel)
        for rel, raw in protected.items():
            self.assertEqual((target / rel).read_bytes(), raw, rel)

        snapshot = result["snapshot"]
        snap_path = target / snapshot["path"]
        self.assertTrue(snap_path.is_file())
        snap_paths = self._snapshot_paths(snap_path)
        self.assertIn("data/jobs/old-only.json", snap_paths)
        with zipfile.ZipFile(snap_path) as zf:
            fact_names = [n for n in zf.namelist() if n.endswith("/profile/事实底稿.md")]
            self.assertIn("OLD-FACT-BEFORE-REPLACE", zf.read(fact_names[0]).decode("utf-8"))

    def test_rejects_zip_slip_absolute_denied_and_unknown_paths(self):
        target = self._target()
        before = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
        bad_names = [
            "../evil.txt", "/tmp/evil.txt", "data/jobs/../../evil.json",
            "data/jobs\\evil.json", "data/.capture_token", "data/ai_config.json",
            "data/ai_log.jsonl", "data/browser-profile/x", "profile/extra.json",
            "other/file.txt", "profile/../data/jobs/x.json", "profile/.hidden.md",
        ]
        for name in bad_names:
            with self.subTest(name=name):
                with self.assertRaises(ops.BackupError):
                    ops.restore_backup_zip(_make_zip({name: "x"}), mode="merge",
                                           dry_run=True, base=target)
        after = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
        self.assertEqual(before, after)
        self.assertFalse((self.tmp / "evil.txt").exists())

        # 非 dry-run：必须先做完整校验，绝不先创建快照或写出越界文件。
        bad_with_good = _make_zip({"data/jobs/j1.json": "{}", "../escape-here.txt": "x"})
        with self.assertRaises(ops.BackupError):
            ops.restore_backup_zip(bad_with_good, mode="merge", base=target)
        after2 = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file())
        self.assertEqual(before, after2)
        self.assertFalse((target.parent / "escape-here.txt").exists())

    def test_invalid_json_is_rejected_before_any_write(self):
        target = self._target()
        job_before = (target / "data/jobs/j1.json").read_bytes()
        snapshots_before = sorted(p.name for p in (target / "data/backups").glob("*.zip"))
        bad = _make_zip({"data/jobs/bad.json": "{ this is not json"})
        with self.assertRaises(ops.BackupError) as ctx:
            ops.restore_backup_zip(bad, mode="replace", base=target)
        self.assertIn("JSON", str(ctx.exception))
        self.assertEqual((target / "data/jobs/j1.json").read_bytes(), job_before)
        self.assertFalse((target / "data/jobs/bad.json").exists())
        self.assertEqual(sorted(p.name for p in (target / "data/backups").glob("*.zip")),
                         snapshots_before)

    def test_rejects_bad_zip_and_bad_mode(self):
        target = self._target()
        for payload in (b"", b"definitely not a zip", b"PK\x03\x04broken"):
            with self.assertRaises(ops.BackupError):
                ops.restore_backup_zip(payload, mode="merge", base=target)
        with self.assertRaises(ops.BackupError):
            ops.restore_backup_zip(self.zdata, mode="overwrite", base=target)


# ---------------------------------------------------------------------------
# 扩展打包 / 页面只读状态
# ---------------------------------------------------------------------------

class ExtensionAndStateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-state-test-")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name) / "base"
        _populate(self.base, junk=False)

    def test_extension_zip_is_loadable_source_bundle(self):
        data = ops.extension_zip()
        self.assertIsInstance(data, bytes)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = [i.filename for i in zf.infolist() if not i.is_dir()]
            self.assertTrue(names)
            self.assertTrue(all(n.startswith("jobkit-extension/") for n in names))
            rels = {n[len("jobkit-extension/"):] for n in names}
            self.assertEqual(rels, {"manifest.json", "background.js", "popup.html",
                                    "popup.js", "popup.css"})
            manifest = json.loads(zf.read("jobkit-extension/manifest.json"))
            html = zf.read("jobkit-extension/popup.html").decode("utf-8")
            background = zf.read("jobkit-extension/background.js").decode("utf-8")
            popup_js = zf.read("jobkit-extension/popup.js").decode("utf-8")
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertEqual(set(manifest["permissions"]), {"activeTab", "scripting"})
        self.assertEqual(set(manifest["host_permissions"]),
                         {"http://127.0.0.1:8765/*", "http://localhost:8765/*"})
        self.assertEqual(manifest["action"]["default_popup"], "popup.html")
        self.assertEqual(manifest["background"]["service_worker"], "background.js")
        for raw in (html, background, popup_js):
            self.assertNotIn("eval(", raw)
            self.assertNotIn("new Function", raw)
        self.assertNotIn("<script>", html)

    def test_tools_state_and_health_report_are_redacted(self):
        # 放入一份真实格式的备份，/api/tools/state 的“最近备份”才有内容可读。
        _put(self.base, "data/backups/backup-20260106-120000.zip",
             ops.export_backup_zip(base=self.base))
        state = ops.tools_state(base=self.base)
        self.assertTrue(state["ok"])
        self.assertEqual(state["jobs"]["total"], 2)
        self.assertEqual({x["status"]: x["count"] for x in state["jobs"]["by_status"]},
                         {"待评估": 1, "已投递": 1})
        self.assertEqual(state["jobs"]["last_updated_at"], "2026-01-02T09:00:00+08:00")
        self.assertEqual(state["active_resume"]["id"], "res-1")
        self.assertEqual(state["active_resume"]["name"], "主简历-测试")
        self.assertGreater(state["backup"]["scope"]["files"], 0)
        self.assertFalse(state["backup"]["scope"]["error"])
        self.assertTrue(state["backup"]["latest"])
        self.assertIn("data/jobs", {c["key"] for c in state["backup"]["scope"]["categories"]})
        self.assertIn("data/.capture_token", {x["key"] for x in state["backup"]["excluded"]})
        self.assertEqual(state["mcp"]["command"], "python3 mcp_server.py")
        self.assertEqual(state["mcp"]["transport"], "stdio")
        server = state["mcp"]["config"]["mcpServers"]["jobkit"]
        self.assertEqual(server["command"], "python3")
        self.assertEqual(server["args"], [str((ROOT / "mcp_server.py").resolve())])
        self.assertEqual({t["name"] for t in state["mcp"]["tools"]},
                         {t["name"] for t in mcp.TOOLS})
        self.assertEqual(state["extension"]["version"], "1.0.0")
        self.assertTrue(state["extension"]["directory"].endswith("extension"))
        self.assertEqual(state["warnings"],
                         ["已跳过未登记的数据项（不在备份清单内）：data/future_data"])

        dumped = json.dumps(state, ensure_ascii=False)
        for secret in ("SECRET-CAPTURE-TOKEN-9f8e", "SECRET-AI-KEY", "SECRET-COOKIE",
                       "SECRET-BROWSER-STATE", "SECRET-SESSION", "SECRET-AI-LOG"):
            self.assertNotIn(secret, dumped)
        self.assertNotIn('"api_key"', dumped)
        self.assertNotIn('"capture_token":', dumped)

        health = ops.health_report(base=self.base)
        self.assertTrue(health["ok"], health)
        self.assertEqual(health["jobs"]["total"], 2)
        self.assertEqual(health["jobs"]["invalid"], 0)
        self.assertEqual(health["json"]["invalid"], [])
        self.assertEqual(health["active_resume"]["id"], "res-1")
        self.assertGreater(health["scope"]["files"], 0)
        self.assertEqual(health["scope"]["bytes"], state["backup"]["scope"]["bytes"])


# ---------------------------------------------------------------------------
# MCP server
# ---------------------------------------------------------------------------

class McpServerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-mcp-test-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.base = self.tmp / "base"
        _populate(self.base, junk=False)

    def _call(self, name, args=None):
        result = mcp.handle_tool_call(name, args, base=self.base)
        self.assertIn("content", result)
        self.assertIsInstance(result["content"], list)
        self.assertEqual(len(result["content"]), 1)
        self.assertEqual(result["content"][0]["type"], "text")
        self.assertIsInstance(result["content"][0]["text"], str)
        payload = json.loads(result["content"][0]["text"])
        return result, payload

    def test_tool_definitions(self):
        self.assertEqual(len(mcp.TOOLS), 7)
        names = [t["name"] for t in mcp.TOOLS]
        self.assertEqual(set(names), {
            "jobkit_list_jobs", "jobkit_get_job", "jobkit_get_active_resume",
            "jobkit_list_tasks", "jobkit_get_funnel", "jobkit_list_assessments",
            "jobkit_search_jobs",
        })
        self.assertEqual(len(set(names)), len(names))
        for tool in mcp.TOOLS:
            self.assertTrue(tool["description"].strip())
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertEqual(tool["inputSchema"].get("additionalProperties"), False)
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            self.assertFalse(tool["annotations"]["destructiveHint"])
            self.assertNotIn("write", tool["name"])
            self.assertNotIn("apply", tool["name"])
        self.assertFalse(mcp._TOOL_NAMES & {"jobkit_update_job", "jobkit_delete_job"})

    def test_initialize_notifications_list_ping(self):
        init = mcp.handle_message({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "unit-test", "version": "1.0"}},
        }, base=self.base)
        result = init["result"]
        self.assertEqual(init["jsonrpc"], "2.0")
        self.assertEqual(init["id"], 1)
        self.assertEqual(result["protocolVersion"], "2025-03-26")
        self.assertIn("tools", result["capabilities"])
        self.assertEqual(result["serverInfo"]["name"], mcp.SERVER_NAME)
        self.assertEqual(result["serverInfo"]["version"], mcp.SERVER_VERSION)
        self.assertTrue(result["instructions"])

        unknown = mcp.handle_message({
            "jsonrpc": "2.0", "id": 2, "method": "initialize",
            "params": {"protocolVersion": "1999-01-01"},
        }, base=self.base)
        self.assertEqual(unknown["result"]["protocolVersion"], mcp.LATEST_PROTOCOL_VERSION)

        self.assertIsNone(mcp.handle_message(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}, base=self.base))

        ping = mcp.handle_message({"jsonrpc": "2.0", "id": 3, "method": "ping"}, base=self.base)
        self.assertEqual(ping["result"], {})

        listed = mcp.handle_message(
            {"jsonrpc": "2.0", "id": 4, "method": "tools/list"}, base=self.base)
        self.assertEqual(listed["result"]["tools"], mcp.TOOLS)

    def test_protocol_and_tool_errors_do_not_crash(self):
        unknown_method = mcp.handle_message(
            {"jsonrpc": "2.0", "id": 9, "method": "unknown/method"}, base=self.base)
        self.assertEqual(unknown_method["error"]["code"], -32601)
        parse_error = mcp.handle_raw_message("{bad json", base=self.base)
        self.assertEqual(parse_error["error"]["code"], -32700)
        self.assertIsNone(parse_error["id"])
        bad_request = mcp.handle_message(
            {"jsonrpc": "2.0", "id": 10, "method": "tools/call",
             "params": {"name": "jobkit_list_jobs", "arguments": []}}, base=self.base)
        self.assertEqual(bad_request["result"]["isError"], True)
        self.assertIn("arguments", json.loads(bad_request["result"]["content"][0]["text"])["error"])

        result, payload = self._call("jobkit_no_such_tool", {})
        self.assertTrue(result["isError"])
        self.assertFalse(payload["ok"])
        self.assertIn("未知工具", payload["error"])

        result, payload = self._call("jobkit_list_jobs", {"limit": 0})
        self.assertTrue(result["isError"])
        self.assertFalse(payload["ok"])
        result, payload = self._call("jobkit_list_jobs", {"limit": 999})
        self.assertTrue(result["isError"])
        result, payload = self._call("jobkit_list_jobs", {"status": 123})
        self.assertTrue(result["isError"])
        result, payload = self._call("jobkit_list_jobs", {"unknown_arg": 1})
        self.assertTrue(result["isError"])
        result, payload = self._call("jobkit_get_job", {})
        self.assertTrue(result["isError"])
        result, payload = self._call("jobkit_get_job", {"id": "../escape"})
        self.assertTrue(result["isError"])
        result, payload = self._call("jobkit_search_jobs", {"query": "x" * 201})
        self.assertTrue(result["isError"])

        # 顶层不是对象 / 空 batch。
        self.assertEqual(mcp.handle_message("nope", base=self.base)["error"]["code"], -32600)
        self.assertEqual(mcp.handle_message([], base=self.base)["error"]["code"], -32600)

    def test_list_jobs_status_filter_and_limit(self):
        result, payload = self._call("jobkit_list_jobs", {})
        self.assertFalse(result["isError"])
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["matched"], 2)
        self.assertEqual(payload["returned"], 2)
        self.assertFalse(payload["truncated"])
        self.assertEqual(payload["status_counts"], {"待评估": 1, "已投递": 1})
        first = next(j for j in payload["jobs"] if j["id"] == "j1")
        self.assertEqual(first["title"], "抖音运营主管")
        self.assertIn("抖音", first["jd_preview"])
        self.assertNotIn("jd", first)  # 列表不返回完整 JD
        self.assertTrue(first["has_report"])
        self.assertTrue(first["has_resume"])
        self.assertTrue(first["has_resume_pdf"])
        self.assertTrue(first["has_greeting"])
        self.assertTrue(first["has_interview"])

        result, payload = self._call("jobkit_list_jobs", {"status": "已投递"})
        self.assertFalse(result["isError"])
        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["matched"], 1)
        self.assertEqual([j["id"] for j in payload["jobs"]], ["j2"])

        result, payload = self._call("jobkit_list_jobs", {"status": "不存在"})
        self.assertFalse(result["isError"])
        self.assertEqual(payload["matched"], 0)
        self.assertEqual(payload["jobs"], [])

        result, payload = self._call("jobkit_list_jobs", {"limit": 1})
        self.assertTrue(payload["truncated"])
        self.assertEqual(payload["returned"], 1)
        self.assertEqual(len(payload["jobs"]), 1)

        dumped = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("SECRET-AI-KEY", dumped)
        self.assertNotIn("SECRET-CAPTURE", dumped)

    def test_get_job_and_active_resume(self):
        result, payload = self._call("jobkit_get_job", {"id": "j1"})
        self.assertFalse(result["isError"])
        self.assertEqual(payload["job"]["id"], "j1")
        self.assertEqual(payload["job"]["company"], "甲科技")
        self.assertIn("抖音", payload["job"]["jd_excerpt"])
        self.assertFalse(payload["job"]["jd_truncated"])
        self.assertEqual(payload["job"]["jd_chars"], len(payload["job"]["jd_excerpt"]))
        self.assertIn("events", payload["job"])
        artifacts = payload["artifacts"]
        self.assertTrue(any(a["kind"] == "report" and a["format"] == "md" for a in artifacts))
        self.assertTrue(any(a["kind"] == "resume" and a["format"] == "pdf" for a in artifacts))
        for artifact in artifacts:
            self.assertTrue(artifact["url"].startswith("/api/file/j1/"))
        self.assertEqual(payload["links"]["detail"], "/job/j1")
        dumped = result["content"][0]["text"]
        self.assertNotIn("SECRET-AI-KEY", dumped)
        self.assertNotIn("SECRET-CAPTURE", dumped)

        result, payload = self._call("jobkit_get_job", {"id": "missing"})
        self.assertTrue(result["isError"])
        self.assertIn("未找到", payload["error"])

        result, payload = self._call("jobkit_get_active_resume", {})
        self.assertFalse(result["isError"])
        self.assertTrue(payload["has_active_resume"])
        self.assertEqual(payload["active_id"], "res-1")
        self.assertEqual(payload["name"], "主简历-测试")
        self.assertIn("ONLINE-RESUME-MARKER", payload["content"])
        self.assertFalse(payload["truncated"])

    def test_tasks_funnel_assessments(self):
        result, payload = self._call("jobkit_list_tasks", {})
        self.assertFalse(result["isError"])
        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["open"], 1)
        self.assertEqual(payload["done"], 1)
        self.assertEqual(payload["overdue"], 1)
        self.assertEqual(payload["returned"], 2)
        task = next(t for t in payload["tasks"] if t["id"] == "t1")
        self.assertTrue(task["overdue"])
        self.assertEqual(task["job_id"], "j1")
        result, payload = self._call("jobkit_list_tasks", {"status": "open"})
        self.assertEqual(payload["returned"], 1)
        self.assertEqual(payload["tasks"][0]["id"], "t1")
        result, payload = self._call("jobkit_list_tasks", {"job_id": "j2"})
        self.assertEqual([t["id"] for t in payload["tasks"]], ["t2"])
        result, payload = self._call("jobkit_list_tasks", {"status": "bogus"})
        self.assertTrue(result["isError"])

        result, payload = self._call("jobkit_get_funnel", {})
        self.assertFalse(result["isError"])
        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["counts"], {
            "total": 2, "evaluated": 1, "applied": 1, "replied": 0,
            "interview": 0, "offer": 0, "rejected": 0, "skipped": 0,
        })
        self.assertEqual(len(payload["steps"]), 6)
        self.assertEqual(payload["steps"][0]["key"], "total")
        self.assertEqual(payload["steps"][0]["count"], 2)
        self.assertEqual(payload["steps"][0]["rate_from_prev"], 100.0)
        self.assertEqual(payload["steps"][1]["count"], 1)
        self.assertEqual(payload["steps"][1]["rate_from_prev"], 50.0)

        result, payload = self._call("jobkit_list_assessments", {})
        self.assertFalse(result["isError"])
        self.assertEqual(payload["total"], 1)
        item = payload["items"][0]
        self.assertEqual(item["job_id"], "j1")
        self.assertEqual(item["title"], "抖音运营主管")
        self.assertEqual(item["verdict"], "推荐")
        self.assertEqual(item["score"], 82)
        self.assertEqual(item["coverage_pct"], 75)
        self.assertEqual(item["gates_failed"], 1)
        self.assertEqual(item["summary"], "证据评分测试摘要")
        result, payload = self._call("jobkit_list_assessments", {"job_id": "j2"})
        self.assertEqual(payload["total"], 0)
        self.assertEqual(payload["items"], [])

    def test_search_jobs_local_only_and_limits_20(self):
        result, payload = self._call("jobkit_search_jobs", {"query": "抖音"})
        self.assertFalse(result["isError"])
        self.assertEqual(payload["total_matches"], 1)
        self.assertEqual(payload["returned"], 1)
        self.assertEqual(payload["limit"], 20)
        self.assertFalse(payload["truncated"])
        self.assertEqual(payload["results"][0]["id"], "j1")
        self.assertIn("抖音", payload["results"][0]["excerpt"])
        self.assertNotIn("jd", payload["results"][0])
        dumped = result["content"][0]["text"]
        self.assertNotIn("SECRET-AI-KEY", dumped)
        self.assertNotIn("SECRET-CAPTURE", dumped)

        result, payload = self._call("jobkit_search_jobs", {"query": "甲科技"})
        self.assertEqual([r["id"] for r in payload["results"]], ["j1"])
        result, payload = self._call("jobkit_search_jobs", {"query": "抖音 千川"})
        self.assertEqual(payload["total_matches"], 0)
        result, payload = self._call("jobkit_search_jobs", {"query": "   "})
        self.assertEqual(payload["total_matches"], 2)
        self.assertEqual(payload["returned"], 2)

        # 25 个匹配岗位时也只返回 20 条。
        many = self.tmp / "many"
        for i in range(25):
            _put(many, "data/jobs/job-%02d.json" % i, {
                "id": "job-%02d" % i,
                "title": "测试岗位 %d" % i, "company": "批量公司",
                "jd": "批量 JD 内容", "status": "待评估",
                "updated_at": "2026-01-01T00:00:%02d+08:00" % i,
            })
        result = mcp.handle_tool_call("jobkit_search_jobs", {"query": "测试岗位"}, base=many)
        payload = json.loads(result["content"][0]["text"])
        self.assertFalse(result["isError"])
        self.assertEqual(payload["total_matches"], 25)
        self.assertEqual(payload["returned"], 20)
        self.assertEqual(payload["limit"], 20)
        self.assertTrue(payload["truncated"])
        self.assertEqual(len(payload["results"]), 20)

    def test_stdio_subprocess_line_protocol(self):
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                        "clientInfo": {"name": "unit-test", "version": "1.0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "jobkit_list_jobs", "arguments": {"status": "已投递"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "ping"},
            {"jsonrpc": "2.0", "id": 5, "method": "does/not/exist"},
        ]
        payload_text = "\n".join(json.dumps(m, ensure_ascii=False) for m in requests)
        payload_text += "\n{not-json\n"
        proc = subprocess.run(
            [sys.executable, str(ROOT / "mcp_server.py"), "--base", str(self.base)],
            input=payload_text, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        # notifications/initialized 不回复；其余每个请求（含坏 JSON）一行。
        self.assertEqual(len(lines), 6, proc.stdout)
        responses = [json.loads(line) for line in lines]
        for response in responses:
            self.assertEqual(response["jsonrpc"], "2.0")
        by_id = {r["id"]: r for r in responses if r.get("id") is not None}
        self.assertEqual(set(by_id), {1, 2, 3, 4, 5})
        self.assertEqual(by_id[1]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(len(by_id[2]["result"]["tools"]), 7)
        call = by_id[3]["result"]
        self.assertFalse(call["isError"])
        payload = json.loads(call["content"][0]["text"])
        self.assertEqual(payload["matched"], 1)
        self.assertEqual([j["id"] for j in payload["jobs"]], ["j2"])
        self.assertEqual(by_id[4]["result"], {})
        self.assertEqual(by_id[5]["error"]["code"], -32601)
        parse_errors = [r for r in responses if r.get("id") is None and "error" in r]
        self.assertEqual(len(parse_errors), 1)
        self.assertEqual(parse_errors[0]["error"]["code"], -32700)

    def test_content_length_framing_is_tolerated(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode("utf-8")
        framed = b"Content-Length: %d\r\n\r\n" % len(body) + body
        out = io.BytesIO()
        rc = mcp.serve(stdin=io.BytesIO(framed), stdout=out, base=self.base)
        self.assertEqual(rc, 0)
        head, separator, data = out.getvalue().partition(b"\r\n\r\n")
        self.assertTrue(separator)
        self.assertTrue(head.startswith(b"Content-Length:"))
        response = json.loads(data.decode("utf-8"))
        self.assertEqual(response["id"], 1)
        self.assertEqual(response["result"], {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
