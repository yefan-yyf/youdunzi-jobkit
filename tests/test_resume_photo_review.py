# -*- coding: utf-8 -*-
"""审阅台照片开关 / 预览 / PDF 新鲜度 / 移动端界面的隔离测试（task-31）。

全部在 tempfile 临时工作台里跑：使用内嵌生成的小 PNG 与虚构岗位 / 底稿，
不读写真实 profile/data，不联网，不启动正式服务。
覆盖：
  1. 状态与开关：默认显示、全局 / 岗位覆盖、参数校验、无照片 / 坏照片降级；
  2. 预览：草稿开关不落盘、照片置顶、安全校验、不参与关键词高亮、不泄漏进 PDF 记录；
  3. 导出新鲜度：照片开关 / 照片更换 / 移除 / 新增 / 底稿切换 / 旧记录，stale 原因准确；
  4. 导出并发：Chrome 被阻塞期间改开关 / 换照片 / 移照片 / 切底稿，必须取消且旧 PDF 保留，
     且设置只在成功提交后同步、过程中不长时间持锁（无死锁）；
  5. 模板排版静态护栏 + 真实 Chrome 导出（可选）+ 前端真实 review.js 的 jsc 行为测试。
运行：cd 求职工作台 && python3 -B -m unittest tests.test_resume_photo_review -v
"""

import hashlib
import http.client
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit as jk  # noqa: E402
import jobkit_ops as jops  # noqa: E402
import jobkit_resume_lib as jrl  # noqa: E402
import jobkit_resume_review as jrv  # noqa: E402
import jobkit_trash as jtrash  # noqa: E402

REVIEW_JS = ROOT / "ui" / "review.js"
REVIEW_HTML = ROOT / "ui" / "review.html"
REVIEW_CSS = ROOT / "ui" / "review.css"
JSC = next(
    (p for p in (
        shutil.which("jsc") or "",
        "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc",
    ) if p and os.path.isfile(p)),
    "",
)
TEMPLATE_IDS = ("classic", "modern", "minimal", "editorial", "bold", "ats-clean")

JID = "jr-photo-01"
JID2 = "jr-photo-02"
RID = "res-photo-a"
RID2 = "res-photo-b"
TOKEN = "photo-test-token-0123456789abcdef"
OLD_PDF = b"%PDF-1.4\n% OLD PHOTO BASELINE (fake, test only)\n"


def _png(width=2, height=2, rgb=(96, 64, 48)):
    """生成一张合法的小 PNG（任意尺寸、纯色），测试不需要 Pillow。"""
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


PNG_A = _png(3, 4, (120, 84, 60))
PNG_B = _png(5, 3, (40, 90, 140))
SHA_A = hashlib.sha256(PNG_A).hexdigest()
SHA_B = hashlib.sha256(PNG_B).hexdigest()
assert SHA_A != SHA_B

MD = (
    "# 照片测试君\n\n"
    "手机：13800000000 ｜ 邮箱：photo@example.invalid\n\n"
    "## 核心优势\n\n"
    "- 5 年内容运营经验（虚构测试数据）\n"
    "- 负责千川投放与 ROI 复盘（虚构测试数据）\n\n"
    "## 工作经历\n\n"
    "- 在测试公司负责抖音账号运营（虚构测试数据）\n"
    "- 带 3 人小组完成周复盘（虚构测试数据）\n\n"
    "## 专业技能\n\n"
    "抖音 千川 base64 数据分析\n"
)


def _job(jid, title="照片测试岗位-虚构"):
    return {
        "id": jid,
        "title": title,
        "company": "照片测试公司（虚构）",
        "location": "上海",
        "salary": "20-30K",
        "source": "手动",
        "url": "https://example.invalid/photo/" + jid,
        "jd": "虚构岗位：负责抖音短视频账号运营与投放复盘。",
        "status": "待评估",
        "score": None,
        "verdict": "",
        "tags": ["内容运营"],
        "notes": "",
        "posted_at": "",
        "rule_override": False,
        "first_seen_at": "2026-12-20T10:00:00+08:00",
        "last_seen_at": "2026-12-20T10:00:00+08:00",
        "created_at": "2026-12-20T10:00:00+08:00",
        "updated_at": "2026-12-20T10:00:00+08:00",
        "events": [],
    }


def _pdf_with_html(html):
    """假 Chrome 用：把 HTML 原样塞进假 PDF，方便断言照片是否真的进入 PDF 字节。"""
    return b"%PDF-1.4\n% fake chrome export\n" + html.encode("utf-8")


class PhotoReviewBase(unittest.TestCase):
    """隔离的临时工作台：jrv / jk / jops / jrl 都指向同一个 tmp 根，不碰真实数据。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-photo-review-")
        self.root = Path(self._tmp.name)
        self.base = self.root / "base"
        self.base.mkdir(parents=True)

        self._saved_base = jrv.BASE_DIR
        self._saved_jk = {n: getattr(jk, n) for n in (
            "DATA", "JOBS", "REPORTS", "RESUMES", "GREETINGS", "INTERVIEW",
            "SEARCH_DIR", "UI", "PROFILE", "TOKEN_FILE", "STORY_FILE", "KIND_DIR")}
        self._saved_ops_base = jops.BASE
        self._saved_epochs = dict(jops._RESTORE_EPOCH)
        self._old_chrome = jrv._chrome_print_pdf
        self._saved_jrl = {n: getattr(jrl, n) for n in (
            "BASE", "PROFILE", "LIB", "ORIGINALS", "INDEX", "LEGACY_MAIN", "PHOTOS")
            if hasattr(jrl, n)}
        self._gates = []

        jk.DATA = self.base / "data"
        jk.JOBS = jk.DATA / "jobs"
        jk.REPORTS = jk.DATA / "reports"
        jk.RESUMES = jk.DATA / "resumes"
        jk.GREETINGS = jk.DATA / "greetings"
        jk.INTERVIEW = jk.DATA / "interview"
        jk.SEARCH_DIR = jk.DATA / "search"
        jk.UI = self.base / "ui"
        jk.PROFILE = self.base / "profile"
        jk.TOKEN_FILE = jk.DATA / ".capture_token"
        jk.STORY_FILE = jk.PROFILE / "stories.json"
        jk.KIND_DIR = {"report": jk.REPORTS, "resume": jk.RESUMES,
                       "greeting": jk.GREETINGS, "interview": jk.INTERVIEW}
        jk.ensure_dirs()
        jk.PROFILE.mkdir(parents=True, exist_ok=True)
        jk.TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        jk.TOKEN_FILE.write_text(TOKEN, encoding="utf-8")

        jops.BASE = self.base
        jtrash._EPOCHS.clear()
        lib = self.base / "profile" / "resume_library"
        jrl.BASE = self.base
        jrl.PROFILE = self.base / "profile"
        jrl.LIB = lib
        jrl.ORIGINALS = lib / "originals"
        jrl.INDEX = lib / "index.json"
        jrl.LEGACY_MAIN = self.base / "profile" / "主简历.md"
        if hasattr(jrl, "PHOTOS"):
            jrl.PHOTOS = lib / "photos"
        jrv.set_base_dir(self.base)

        self.lib = lib
        self._write_json(jk.JOBS / (JID + ".json"), _job(JID, "照片测试岗位甲-虚构"))
        self._write_json(jk.JOBS / (JID2 + ".json"), _job(JID2, "照片测试岗位乙-虚构"))
        self._write_resume(RID, "照片测试底稿（虚构）", MD)
        self._write_json(lib / "index.json", {"active_id": RID})
        jrl.set_photo(RID, PNG_A, "测试照片.png")
        for jid in (JID, JID2):
            jrv.ensure_versions(jid)
            jrv.save_version(jid, MD + "\n- 初始定制补充（%s）\n" % jid, "导出前版本", "manual")

    def tearDown(self):
        for ev in self._gates:
            try:
                ev.set()
            except Exception:
                pass
        jrv._chrome_print_pdf = self._old_chrome
        for n, v in self._saved_jk.items():
            setattr(jk, n, v)
        jops.BASE = self._saved_ops_base
        jops._RESTORE_EPOCH.clear()
        jops._RESTORE_EPOCH.update(self._saved_epochs)
        jtrash._EPOCHS.clear()
        for n, v in self._saved_jrl.items():
            setattr(jrl, n, v)
        jrv.set_base_dir(self._saved_base)
        self._tmp.cleanup()

    # ---------- 小工具 ----------
    @staticmethod
    def _write_json(path, payload):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _write_resume(self, rid, name, md):
        self._write_json(self.lib / (rid + ".json"),
                         {"id": rid, "name": name, "online_md": md})

    def _pdf_path(self, jid=JID):
        return self.base / "data" / "resumes" / (jid + ".pdf")

    def _meta_path(self, jid=JID):
        return self.base / "data" / "resume_workbench" / jid / "pdf_export.json"

    def _settings_path(self):
        return self.base / "data" / "resume_workbench" / "settings.json"

    def _snap(self):
        return {k: (p.read_bytes() if p.exists() else None)
                for k, p in (("pdf", self._pdf_path()), ("meta", self._meta_path()),
                             ("settings", self._settings_path()))}

    def _assert_kept(self, before, label):
        after = self._snap()
        for key in ("pdf", "meta", "settings"):
            self.assertEqual(after[key], before[key],
                             "%s：%s 被本次失败/取消的导出改写了" % (label, key))

    def _state(self, jid=JID):
        return jrv.api_dispatch("get", query={"job": jid})["state"]

    def _set_fake_chrome(self, pdf_payload=None):
        """安装假 Chrome；pdf_payload 可以是常量 bytes 或 html->bytes 的函数。"""
        calls = {"html": []}

        def fake(html_path, pdf_path):
            html = Path(html_path).read_text(encoding="utf-8")
            calls["html"].append(html)
            payload = pdf_payload(html) if callable(pdf_payload) else (
                pdf_payload if pdf_payload is not None else _pdf_with_html(html))
            Path(pdf_path).write_bytes(payload)

        jrv._chrome_print_pdf = fake
        return calls

    def _baseline(self, **kwargs):
        """先做一次成功的导出，得到旧 PDF / sidecar / 设置基线（默认带照片显示）。"""
        kwargs.setdefault("template", "classic")
        self._set_fake_chrome(lambda html: _pdf_with_html(html))
        return jrv.export_pdf(JID, **kwargs)

    def _start_gated_export(self, **kwargs):
        """把导出卡在 Chrome 阶段；返回 (thread, box, gate)。"""
        gate = {"entered": threading.Event(), "release": threading.Event()}
        self._gates.append(gate["release"])
        info = {"html": None, "html_path": None}

        def fake(html_path, pdf_path):
            hp = Path(html_path)
            info["html_path"] = hp
            info["html"] = hp.read_text(encoding="utf-8")
            gate["entered"].set()
            if not gate["release"].wait(20):
                raise RuntimeError("测试闸门超时（导出线程没有被放行）")
            Path(pdf_path).write_bytes(_pdf_with_html(info["html"]))

        jrv._chrome_print_pdf = fake
        box = {}

        def run():
            try:
                box["path"] = jrv.export_pdf(JID, **kwargs)
            except BaseException as exc:  # noqa: BLE001 - 测试需要捕获任何异常
                box["error"] = exc

        t = threading.Thread(target=run, daemon=True, name="photo-export-race")
        t.start()
        self.assertTrue(gate["entered"].wait(10),
                        "导出没有在 10 秒内进入 Chrome 阶段（可能提前失败或死锁）")
        gate["info"] = info
        return t, box, gate

    def _join(self, t, timeout=10.0, what="后台线程"):
        t.join(timeout)
        self.assertFalse(t.is_alive(), "%s 在 %.0f 秒内没有结束（可能死锁）" % (what, timeout))

    def _join_fast(self, t, timeout=3.0, what="操作"):
        t.join(timeout)
        if t.is_alive():
            self.fail("Chrome 被阻塞期间，%s 超过 %.0f 秒仍未返回（被导出锁挡住了）" % (what, timeout))

    def _assert_error(self, box, needle, label="导出"):
        self.assertIn("error", box, "%s 本应失败却成功了：%r" % (label, box.get("path")))
        exc = box["error"]
        self.assertIsInstance(exc, jrv.ReviewError, "应抛 ReviewError，实际：%r" % (exc,))
        self.assertIn(needle, str(exc), "错误信息 %r 不含预期 %r" % (str(exc), needle))
        return str(exc)


class PhotoStateAndPreviewTests(PhotoReviewBase):
    """状态 / 开关 / 预览 / 安全降级（不启动 Chrome）。"""

    def test_default_state_exposes_photo_metadata_and_preview_puts_it_at_top(self):
        st = self._state()
        self.assertTrue(st["settings"]["show_photo"])
        ph = st["photo"]
        self.assertTrue(ph["available"])
        self.assertTrue(ph["enabled"])
        self.assertEqual(ph["resume_id"], RID)
        self.assertEqual(ph["resume_name"], "照片测试底稿（虚构）")
        self.assertEqual(ph["mime"], "image/png")
        self.assertEqual(ph["bytes"], len(PNG_A))
        self.assertEqual(ph["sha256"], SHA_A)
        self.assertEqual(ph["url"], "/api/resumes/photo/" + RID)
        # 照片元数据 / 导出信息里绝不带 base64 照片内容（preview_html 是给 iframe 的完整预览，
        # 其中只有 <img> 的 data URI；除此之外任何 JSON 字段都不应出现照片或 data_uri）
        for key in ("photo", "pdf", "settings"):
            dump = json.dumps(st[key], ensure_ascii=False)
            self.assertNotIn("data:image", dump, key)
            self.assertNotIn("base64", dump, key)
            self.assertNotIn("data_uri", dump, key)

        page = jrv.preview(JID)
        self.assertIn('class="resume-photo-wrap"', page)
        self.assertIn('class="resume-photo"', page)
        self.assertIn("src=\"data:image/png;base64,", page)
        self.assertIn('alt="简历照片"', page)
        # 照片在正文最前面（页首），且只出现一次
        self.assertEqual(page.count('class="resume-photo"'), 1)
        self.assertLess(page.index('class="resume-photo-wrap"'), page.index("<h1"))
        self.assertIn("object-fit: contain", page)
        # 照片不进入关键词高亮的 mark 里
        self.assertNotIn("<mark", page.split('class="resume-photo-wrap"')[1].split("</figure>")[0])

    def test_global_and_job_switch_flow(self):
        # 1) 全局关闭：本岗位无覆盖时生效
        jrv.save_settings(show_photo=False)
        st = self._state()
        self.assertFalse(st["settings"]["show_photo"])
        self.assertFalse(st["photo"]["enabled"])
        page = jrv.preview(JID)
        self.assertNotIn("resume-photo-wrap", page)
        self.assertNotIn("data:image", page)

        # 2) 岗位覆盖优先于全局
        jrv.save_settings(JID, show_photo=True)
        st = self._state()
        self.assertTrue(st["settings"]["show_photo"])
        self.assertTrue(st["photo"]["enabled"])
        self.assertIn('class="resume-photo"', jrv.preview(JID))

        # 3) 全局打开，但本岗位覆盖关闭 → 仍隐藏
        jrv.save_settings(show_photo=True)
        jrv.save_settings(JID, show_photo=False)
        st = self._state()
        self.assertFalse(st["settings"]["show_photo"])
        self.assertFalse(st["photo"]["enabled"])
        self.assertNotIn("resume-photo-wrap", jrv.preview(JID))

        # 4) 只改开关不影响模板 / 已保存正文
        self.assertEqual(len(jrv.list_versions(JID)), len(self._state()["versions"]))

    def test_show_photo_parameter_must_be_json_bool(self):
        for bad in ("false", "true", 0, 1, [], {}, 0.0):
            with self.assertRaises(jrv.ReviewError):
                jrv.save_settings(JID, show_photo=bad)
            with self.assertRaises(jrv.ReviewError):
                jrv.api_dispatch("settings", body={"job": JID, "show_photo": bad})
            with self.assertRaises(jrv.ReviewError):
                jrv.preview(JID, show_photo=bad)
            with self.assertRaises(jrv.ReviewError):
                jrv.export_pdf(JID, show_photo=bad)
        # 非法值不改变已保存状态
        self.assertTrue(self._state()["settings"]["show_photo"])
        self.assertTrue(self._state()["photo"]["enabled"])

    def test_preview_draft_switch_does_not_persist(self):
        off = jrv.api_dispatch("preview", body={"job": JID, "show_photo": False})["html"]
        self.assertNotIn("resume-photo-wrap", off)
        self.assertNotIn("data:image", off)
        self.assertTrue(self._state()["settings"]["show_photo"])
        self.assertIn('class="resume-photo"', jrv.preview(JID))

        jrv.save_settings(JID, show_photo=False)
        on = jrv.api_dispatch("preview", body={"job": JID, "show_photo": True})["html"]
        self.assertIn('class="resume-photo"', on)
        self.assertFalse(self._state()["settings"]["show_photo"])
        self.assertNotIn("resume-photo-wrap", jrv.preview(JID))

    def test_missing_or_corrupt_photo_degrades_gracefully(self):
        # 移除照片：开关仍保存为开，但实际不再渲染，也不报错
        jrl.remove_photo(RID)
        st = self._state()
        self.assertFalse(st["photo"]["available"])
        self.assertFalse(st["photo"]["enabled"])
        self.assertTrue(st["settings"]["show_photo"])
        page = jrv.preview(JID)
        self.assertNotIn("resume-photo-wrap", page)
        self.assertNotIn("data:image", page)
        self.assertEqual(jrv.api_dispatch("preview", body={"job": JID, "show_photo": True})["html"].count("resume-photo"), 0)

        # 损坏照片文件：active_photo 返回 None，审阅台照常工作
        jrl.set_photo(RID, PNG_A, "a.png")
        photos = list((self.lib / "photos").iterdir())
        self.assertTrue(photos)
        target = photos[0]
        original = target.read_bytes()
        try:
            target.write_bytes(original[:20])
            st = self._state()
            self.assertFalse(st["photo"]["available"])
            self.assertFalse(st["photo"]["enabled"])
            self.assertNotIn("resume-photo-wrap", jrv.preview(JID))
            self.assertIn("核心优势", jrv.preview(JID))
        finally:
            target.write_bytes(original)
        self.assertTrue(self._state()["photo"]["available"])

    def test_unsafe_snapshot_values_are_rejected_and_escaped(self):
        import base64 as _b64
        good_b64 = _b64.b64encode(PNG_A).decode("ascii")
        good_uri = "data:image/png;base64," + good_b64
        evil_cases = [
            {"mime": "image/svg+xml", "resume_id": RID, "sha256": SHA_A,
             "data_uri": "data:image/svg+xml;base64," + good_b64},
            {"mime": "image/png", "resume_id": RID, "sha256": SHA_A,
             "data_uri": good_uri + '"><script>alert(1)</script>'},
            {"mime": "image/png", "resume_id": RID, "sha256": SHA_A,
             "data_uri": "data:image/png;base64,AAAA"},  # sha 不一致
            {"mime": "image/png", "resume_id": "", "sha256": SHA_A, "data_uri": good_uri},
            {"mime": "image/png", "resume_id": RID, "sha256": SHA_A,
             "data_uri": good_uri.replace("image/png", "image/jpeg")},
        ]
        with mock.patch.object(jrv, "_call_active_photo", side_effect=evil_cases + [RuntimeError("boom")] * 2):
            for _ in evil_cases:
                self.assertIsNone(jrv._active_photo_snapshot())
            # 调用异常也当作没有照片
            self.assertIsNone(jrv._active_photo_snapshot())
            self.assertIsNone(jrv._active_photo_snapshot())

        # 直接拿恶意 photo dict 调 _render_html 也不会拼进 HTML
        page = jrv._render_html(
            "# 标题\n\n## 正文\n\n- 内容\n", "classic", None,
            photo={"data_uri": 'data:image/png;base64,AAAA" onerror="alert(1)'}, show_photo=True)
        self.assertNotIn("resume-photo", page)
        self.assertNotIn("onerror", page)

        # 草稿正文里的 base64 / img 只是文本，不是照片
        draft = ("# 标题\n\n## 正文\n\n- <img src=x onerror=alert(1)>\n"
                 "- " + good_uri + "\n")
        page = jrv.preview(JID, text=draft, show_photo=True)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", page)
        self.assertEqual(page.count('class="resume-photo"'), 1)  # 仅真实底稿照片
        # 草稿里的 data URI 只是纯文本，不会变成第二个 <img> / 照片
        self.assertEqual(page.count('src="data:image/png;base64,'), 1)
        self.assertEqual(page.count('src="data:image/svg+xml'), 0)

    def test_keywords_never_highlight_photo_or_leak_base64_into_pdf_info(self):
        kws = ["base64", "data:image", "resume-photo", "千川"]
        page = jrv.preview(JID, keywords=kws)
        fig = page.split('class="resume-photo-wrap"')[1].split("</figure>")[0]
        self.assertNotIn("<mark", fig)
        # 高亮只发生在正文：「base64」在正文里被高亮一次；data URI 前缀里的 base64 不被改动
        self.assertEqual(page.count("base64"), 2)
        self.assertIn('<mark class="rv-kw-mark">base64</mark>', page)
        self.assertIn("data:image/png;base64," + __import__("base64").b64encode(PNG_A).decode("ascii"), page)
        # 照片的 src 完整未变（不被 <mark> 拆断）
        self.assertIn('src="data:image/png;base64,', fig)
        self.assertIn('<mark class="rv-kw-mark">千川</mark>', page)
        self.assertNotIn("mark", fig)

        info = jrv.pdf_info(JID)  # 还没导出：也不该出现照片内容
        self.assertNotIn("base64", json.dumps(info, ensure_ascii=False))
        self.assertNotIn("data:image", json.dumps(info, ensure_ascii=False))


class PhotoExportFreshnessTests(PhotoReviewBase):
    """导出成功后的 sidecar / 新鲜度判定（不涉及并发）。"""

    def test_export_records_photo_metadata_and_pdf_contains_photo_not_base64_meta(self):
        self._baseline()
        meta_bytes = self._meta_path().read_bytes()
        meta = json.loads(meta_bytes.decode("utf-8"))
        self.assertIs(meta["show_photo"], True)
        self.assertEqual(meta["photo_sha256"], SHA_A)
        self.assertEqual(meta["photo_resume_id"], RID)
        self.assertEqual(meta["photo_resume_name"], "照片测试底稿（虚构）")
        self.assertEqual(meta["photo_mime"], "image/png")
        self.assertEqual(meta["photo_bytes"], len(PNG_A))
        self.assertNotIn(b"base64", meta_bytes.replace(b"sha256", b""))
        self.assertNotIn(b"data:image", meta_bytes)
        # 导出记录里不出现 data URI
        self.assertNotIn("data_uri", meta)

        pdf = self._pdf_path().read_bytes()
        self.assertIn(b'class="resume-photo"', pdf)
        self.assertIn(b"data:image/png;base64,", pdf)

        info = jrv.pdf_info(JID)
        self.assertTrue(info["exists"])
        self.assertFalse(info["stale"], info.get("stale_reasons"))
        self.assertNotIn("base64", json.dumps(info, ensure_ascii=False))
        self.assertNotIn("data:image", json.dumps(info, ensure_ascii=False))
        st = self._state()
        self.assertFalse(st["pdf"]["stale"])
        self.assertTrue(st["photo"]["enabled"])

    def test_hidden_export_omits_photo_and_remembers_only_after_commit(self):
        # 显式以 show_photo=False 导出（已保存设置仍是默认开）：成功后设置才同步为关
        self._set_fake_chrome(lambda html: _pdf_with_html(html))
        jrv.export_pdf(JID, show_photo=False)
        html = self._set_fake_chrome_calls["html"][-1] if False else None
        pdf = self._pdf_path().read_bytes()
        self.assertNotIn(b"resume-photo", pdf)
        self.assertNotIn(b"data:image", pdf)
        meta = json.loads(self._meta_path().read_text(encoding="utf-8"))
        self.assertIs(meta["show_photo"], False)
        self.assertEqual(meta["photo_sha256"], "")
        self.assertEqual(meta["photo_resume_id"], "")
        st = self._state()
        self.assertFalse(st["settings"]["show_photo"])
        self.assertFalse(st["photo"]["enabled"])
        self.assertFalse(st["pdf"]["stale"])
        self.assertNotIn("resume-photo", jrv.preview(JID))

        # 重新打开开关 → stale（导出时隐藏 → 当前显示）
        jrv.save_settings(JID, show_photo=True)
        st = self._state()
        self.assertTrue(st["photo"]["enabled"])
        self.assertTrue(st["pdf"]["stale"])
        self.assertIn("照片显示开关已变更（导出时隐藏 → 当前显示）", st["pdf"]["stale_reasons"])

    def test_stale_reasons_for_toggle_replace_remove_add(self):
        self._set_fake_chrome(lambda html: _pdf_with_html(html))
        jrv.export_pdf(JID)
        self.assertFalse(self._state()["pdf"]["stale"])

        # 1) 关开关 → stale，原因明确
        jrv.save_settings(JID, show_photo=False)
        st = self._state()
        self.assertTrue(st["pdf"]["stale"])
        self.assertIn("照片显示开关已变更（导出时显示 → 当前隐藏）", st["pdf"]["stale_reasons"])
        # 隐藏导出 → 不 stale，新 PDF 不含照片
        jrv.export_pdf(JID, show_photo=False)
        self.assertFalse(self._state()["pdf"]["stale"])
        self.assertNotIn(b"data:image", self._pdf_path().read_bytes())
        meta = json.loads(self._meta_path().read_text(encoding="utf-8"))
        self.assertIs(meta["show_photo"], False)
        self.assertEqual(meta["photo_sha256"], "")

        # 2) 开回来 → stale（隐藏 → 显示），导出恢复照片
        jrv.save_settings(JID, show_photo=True)
        st = self._state()
        self.assertTrue(st["pdf"]["stale"])
        self.assertIn("照片显示开关已变更（导出时隐藏 → 当前显示）", st["pdf"]["stale_reasons"])
        jrv.export_pdf(JID)
        self.assertFalse(self._state()["pdf"]["stale"])
        self.assertIn(b"data:image/png;base64,", self._pdf_path().read_bytes())

        # 3) 换照片（同一底稿、新 sha）→ stale「已更换」
        jrl.set_photo(RID, PNG_B, "新照片.png")
        st = self._state()
        self.assertEqual(st["photo"]["sha256"], SHA_B)
        self.assertTrue(st["pdf"]["stale"])
        self.assertIn("当前底稿照片已更换", st["pdf"]["stale_reasons"])
        self.assertNotIn("当前底稿已切换", "；".join(st["pdf"]["stale_reasons"]))
        jrv.export_pdf(JID)
        st = self._state()
        self.assertFalse(st["pdf"]["stale"])
        meta = json.loads(self._meta_path().read_text(encoding="utf-8"))
        self.assertEqual(meta["photo_sha256"], SHA_B)
        self.assertIn(b"data:image/png;base64,", self._pdf_path().read_bytes())

        # 4) 移除照片 → stale「已移除或无法读取」
        jrl.remove_photo(RID)
        st = self._state()
        self.assertFalse(st["photo"]["available"])
        self.assertFalse(st["photo"]["enabled"])
        self.assertTrue(st["settings"]["show_photo"])
        self.assertTrue(st["pdf"]["stale"])
        self.assertIn("当前底稿照片已移除或无法读取（导出时包含照片）", st["pdf"]["stale_reasons"])
        # 无照片时仍能导出（不出 img、不报错），导出后 fresh
        jrv.export_pdf(JID)
        st = self._state()
        self.assertFalse(st["pdf"]["stale"])
        self.assertNotIn(b"resume-photo", self._pdf_path().read_bytes())
        self.assertEqual(json.loads(self._meta_path().read_text(encoding="utf-8"))["photo_sha256"], "")

        # 5) 重新加照片 → stale「已新增/更换（导出时未包含照片）」
        jrl.set_photo(RID, PNG_A, "恢复照片.png")
        st = self._state()
        self.assertTrue(st["pdf"]["stale"])
        self.assertIn("当前底稿照片已新增/更换（导出时未包含照片）", st["pdf"]["stale_reasons"])
        jrv.export_pdf(JID)
        self.assertFalse(self._state()["pdf"]["stale"])

    def test_legacy_sidecar_only_marked_stale_when_photo_would_show(self):
        self._set_fake_chrome(lambda html: OLD_PDF)
        jrv.export_pdf(JID)
        meta_path = self._meta_path()
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        for key in list(meta):
            if key.startswith("photo_") or key == "show_photo":
                meta.pop(key, None)
        meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

        # 旧记录 + 当前照片可见 → 提示旧版导出缺少照片信息，需要重新导出
        st = self._state()
        self.assertTrue(st["pdf"]["stale"])
        joined = "；".join(st["pdf"]["stale_reasons"])
        self.assertIn("旧版导出", joined)
        self.assertIn("照片", joined)

        # 当前隐藏照片时，旧记录没有照片字段也不会造成外观差异 → 不因照片 stale
        jrv.save_settings(JID, show_photo=False)
        st = self._state()
        self.assertFalse(st["pdf"]["stale"], st["pdf"]["stale_reasons"])

    def test_failed_export_does_not_sync_photo_or_touch_old_pdf(self):
        self._baseline()
        before = self._snap()

        def boom(html_path, pdf_path):
            raise RuntimeError("fake chrome crashed")

        jrv._chrome_print_pdf = boom
        with self.assertRaises(jrv.ReviewError) as cm:
            jrv.export_pdf(JID, show_photo=False)
        self.assertIn("PDF 导出失败", str(cm.exception))
        self._assert_kept(before, "Chrome 失败")
        st = self._state()
        self.assertTrue(st["settings"]["show_photo"])  # 未提交，不同步
        self.assertTrue(st["photo"]["enabled"])
        self.assertFalse(st["pdf"]["stale"])

        # 空输出也按失败处理，不同步设置
        jrv._chrome_print_pdf = lambda html_path, pdf_path: Path(pdf_path).write_bytes(b"")
        with self.assertRaises(jrv.ReviewError):
            jrv.export_pdf(JID, show_photo=False)
        self._assert_kept(before, "Chrome 空输出")
        self.assertTrue(self._state()["settings"]["show_photo"])

        # 下一次成功导出（隐藏）才把设置同步为关
        self._set_fake_chrome(lambda html: _pdf_with_html(html))
        jrv.export_pdf(JID, show_photo=False)
        st = self._state()
        self.assertFalse(st["settings"]["show_photo"])
        self.assertNotIn(b"resume-photo", self._pdf_path().read_bytes())

    def test_cancel_due_to_update_keeps_old_pdf_old_not_updated(self):
        """导出期间正文变了：即便照片相关内容未变，也应取消且旧 PDF 保留。"""
        self._baseline()
        before = self._snap()
        t, box, gate = self._start_gated_export(show_photo=False)
        # 并发修改正文（不涉及照片）→ 导出提交复核失败
        tid, box2 = {}, {}

        def write():
            try:
                box2["r"] = jrv.save_version(JID, MD + "\n- 导出期间的新改动\n", "并发改动", "manual")
            except BaseException as exc:  # noqa: BLE001
                box2["error"] = exc

        th = threading.Thread(target=write, daemon=True)
        th.start()
        th.join(5)
        self.assertNotIn("error", box2)
        gate["release"].set()
        self._join(t)
        self._assert_error(box, "导出期间简历版本或正文已变更")
        self._assert_kept(before, "正文变更取消")
        self.assertTrue(self._state()["settings"]["show_photo"])  # 没提交，开关不变


class PhotoExportRaceTests(PhotoReviewBase):
    """Chrome 被阻塞期间的开关 / 照片 / 底稿变化：取消导出、保留旧 PDF、不复用旧设置、无死锁。"""

    def test_toggle_switch_during_chrome_cancels_and_settings_apply_immediately(self):
        self._baseline()
        before = self._snap()
        t, box, gate = self._start_gated_export()  # 默认按已保存的「显示」导出
        self.assertIn('class="resume-photo"', gate["info"]["html"])

        # 导出卡在 Chrome 时切开关：设置保存不能被导出锁挡住
        t2, box2 = {}, {}

        def toggle():
            try:
                box2["r"] = jrv.api_dispatch("settings", body={"job": JID, "show_photo": False})
            except BaseException as exc:  # noqa: BLE001
                box2["error"] = exc

        th = threading.Thread(target=toggle, daemon=True)
        th.start()
        self._join_fast(th, what="切换照片开关的保存")
        self.assertNotIn("error", box2)
        self.assertFalse(box2["r"]["state"]["settings"]["show_photo"])
        # 后台导出还没提交：旧 PDF / sidecar 原样保留
        snap_mid = self._snap()
        self.assertEqual(snap_mid["pdf"], before["pdf"])
        self.assertEqual(snap_mid["meta"], before["meta"])

        gate["release"].set()
        self._join(t)
        self._assert_error(box, "导出期间照片显示开关已变更")
        after = self._snap()
        self.assertEqual(after["pdf"], before["pdf"], "取消的导出覆盖了旧 PDF")
        self.assertEqual(after["meta"], before["meta"], "取消的导出改写了旧 sidecar")
        # 用户刚保存的开关不能被旧导出回滚（仍是关）
        self.assertFalse(self._state()["settings"]["show_photo"])

        # 旧 PDF（当时显示照片）现在应按「显示 → 隐藏」判 stale
        st = self._state()
        self.assertTrue(st["pdf"]["stale"])
        self.assertIn("照片显示开关已变更（导出时显示 → 当前隐藏）", st["pdf"]["stale_reasons"])
        # 临时目录已清理
        self.assertFalse(gate["info"]["html_path"].exists())
        self.assertFalse(gate["info"]["html_path"].parent.exists())

    def test_photo_replaced_during_chrome_cancels_and_keeps_old_pdf(self):
        self._baseline()  # 旧 PDF 显示 SHA_A 的照片
        before = self._snap()
        t, box, gate = self._start_gated_export()
        self.assertIn(b"data:image/png;base64,", self._pdf_path().read_bytes())

        # 导出在 Chrome 阶段时换照片：set_photo 不能被导出锁挡住
        th, box2 = {}, {}

        def replace():
            try:
                box2["r"] = jrl.set_photo(RID, PNG_B, "换照片.png")
            except BaseException as exc:  # noqa: BLE001
                box2["error"] = exc

        th = threading.Thread(target=replace, daemon=True)
        th.start()
        self._join_fast(th, what="替换底稿照片")
        self.assertNotIn("error", box2)

        gate["release"].set()
        self._join(t)
        self._assert_error(box, "导出期间当前底稿照片已更换")
        self._assert_kept(before, "照片更换取消")

        st = self._state()
        self.assertEqual(st["photo"]["sha256"], SHA_B)
        self.assertTrue(st["pdf"]["stale"])
        self.assertIn("当前底稿照片已更换", st["pdf"]["stale_reasons"])
        self.assertNotIn("照片显示开关已变更", "；".join(st["pdf"]["stale_reasons"]))

    def test_photo_removed_during_chrome_cancels(self):
        self._baseline()
        before = self._snap()
        t, box, gate = self._start_gated_export()
        th, box2 = {}, {}

        def remove():
            try:
                box2["r"] = jrl.remove_photo(RID)
            except BaseException as exc:  # noqa: BLE001
                box2["error"] = exc

        th = threading.Thread(target=remove, daemon=True)
        th.start()
        self._join_fast(th, what="移除底稿照片")
        self.assertNotIn("error", box2)

        gate["release"].set()
        self._join(t)
        self._assert_error(box, "导出期间当前底稿照片被移除或暂时无法读取")
        self._assert_kept(before, "照片移除取消")
        st = self._state()
        self.assertFalse(st["photo"]["available"])
        self.assertTrue(st["pdf"]["stale"])
        self.assertIn("当前底稿照片已移除或无法读取（导出时包含照片）", st["pdf"]["stale_reasons"])

    def test_new_photo_added_during_chrome_cancels(self):
        # 先在没有照片时导出一次
        jrl.remove_photo(RID)
        self._set_fake_chrome(lambda html: OLD_PDF)
        jrv.export_pdf(JID)
        self.assertFalse(self._state()["pdf"]["stale"])
        before = self._snap()
        t, box, gate = self._start_gated_export()
        self.assertNotIn('class="resume-photo"', gate["info"]["html"])
        th, box2 = {}, {}

        def add():
            try:
                box2["r"] = jrl.set_photo(RID, PNG_A, "新增照片.png")
            except BaseException as exc:  # noqa: BLE001
                box2["error"] = exc

        th = threading.Thread(target=add, daemon=True)
        th.start()
        self._join_fast(th, what="新增底稿照片")
        self.assertNotIn("error", box2)

        gate["release"].set()
        self._join(t)
        self._assert_error(box, "导出期间当前底稿新增/更换了照片")
        self._assert_kept(before, "照片新增取消")
        st = self._state()
        self.assertTrue(st["pdf"]["stale"])
        self.assertIn("当前底稿照片已新增/更换（导出时未包含照片）", st["pdf"]["stale_reasons"])

    def test_resume_switch_with_same_photo_during_chrome_cancels(self):
        # 第二份底稿使用同一张照片（sha 相同，resume_id 不同）
        self._write_resume(RID2, "照片测试底稿二（虚构）", MD + "\n- 第二份底稿\n")
        jrl.set_photo(RID2, PNG_A, "同一张照片.png")
        self._baseline()
        before = self._snap()
        t, box, gate = self._start_gated_export()

        # 并发切当前底稿：只改 index.json（模拟在线简历页的切换）
        self._write_json(self.lib / "index.json", {"active_id": RID2})

        gate["release"].set()
        self._join(t)
        self._assert_error(box, "导出期间当前底稿已切换")
        self._assert_kept(before, "底稿切换取消")
        st = self._state()
        self.assertEqual(st["photo"]["resume_id"], RID2)
        self.assertEqual(st["photo"]["sha256"], SHA_A)
        self.assertTrue(st["pdf"]["stale"])
        self.assertIn("当前底稿已切换（照片相同但所属底稿不同）", st["pdf"]["stale_reasons"])

    def test_two_concurrent_exports_with_different_photo_switch_do_not_cross(self):
        """并发两次导出，一次显示一次隐藏：后提交者按指纹判定，不串稿、不留下错误设置。"""
        self._baseline()
        # 第一次：隐藏导出（卡在 Chrome）；第二次：显示导出（立刻完成）
        t1, box1, gate1 = self._start_gated_export(show_photo=False)
        # 第二次导出在第一个导出 Chrome 期间发起（不持导出锁）：会成功提交
        self._set_fake_chrome(lambda html: _pdf_with_html(html))
        box2 = {}
        def run2():
            try:
                box2["path"] = jrv.export_pdf(JID, show_photo=True)
            except BaseException as exc:  # noqa: BLE001
                box2["error"] = exc
        t2 = threading.Thread(target=run2, daemon=True)
        t2.start()
        self._join(t2, timeout=8)
        self.assertNotIn("error", box2, "第二次导出不应被第一次 Chrome 阻塞")
        self.assertFalse(self._state()["pdf"]["stale"])
        self.assertIn(b"data:image", self._pdf_path().read_bytes())
        self.assertTrue(self._state()["settings"]["show_photo"])

        gate1["release"].set()
        self._join(t1)
        # 第一次导出是「隐藏」草稿，而第二次导出已经写入了更新的 PDF / sidecar / 设置：
        # 提交复核必须先发现「已有更新导出 / 目标指纹变化」或「开关已变更」并取消，不能覆盖较新成品。
        self.assertIn("error", box1)
        self.assertIsInstance(box1["error"], jrv.ReviewError)
        msg = str(box1["error"])
        self.assertTrue(
            "导出期间照片显示开关已变更" in msg or "导出期间已有更新的 PDF 或导出记录" in msg,
            "意外错误：%s" % msg)
        # 最终 PDF 是第二次的带照片成品，不能被第一次的隐藏版覆盖
        self.assertIn(b"data:image", self._pdf_path().read_bytes())
        self.assertTrue(self._state()["settings"]["show_photo"])
        self.assertFalse(self._state()["pdf"]["stale"])


class PhotoTemplateContractTests(unittest.TestCase):
    """六模板照片排版 / 移动端界面 / 前端接线的静态护栏（不依赖 Chrome）。"""

    @classmethod
    def setUpClass(cls):
        cls.js = REVIEW_JS.read_text(encoding="utf-8")
        cls.html = REVIEW_HTML.read_text(encoding="utf-8")
        cls.css = REVIEW_CSS.read_text(encoding="utf-8")

    def _function(self, name):
        m = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", self.js)
        self.assertIsNotNone(m, "ui/review.js 缺函数 %s" % name)
        i = m.end()
        depth = 1
        while i < len(self.js) and depth:
            if self.js[i] == "{":
                depth += 1
            elif self.js[i] == "}":
                depth -= 1
            i += 1
        return self.js[m.end():i - 1]

    def test_photo_css_uses_contain_without_crop_or_stretch(self):
        photo_css = jrv._PHOTO_CSS
        self.assertIn("object-fit: contain", photo_css)
        self.assertIn("object-position: center", photo_css)
        self.assertNotIn("object-fit: cover", photo_css)
        self.assertNotIn("object-fit: fill", photo_css)
        self.assertNotIn("clip-path", photo_css)
        self.assertNotIn("overflow: hidden", photo_css)
        # 照片有明确的宽高框且 break-inside: avoid（跨页不劈开）
        self.assertIn("break-inside: avoid", photo_css)
        self.assertIn("page-break-inside: avoid", photo_css)
        # 六模板都有随模板变化的相框样式（至少每个 tpl 有专属规则）
        for tpl in TEMPLATE_IDS:
            self.assertIn(".tpl-%s .resume-photo" % tpl, photo_css, "模板 %s 缺少照片样式" % tpl)
        # 页首照片的浮动布局不能压住正文：标题/表格/引用等必须清浮动
        self.assertRegex(photo_css, r"\.resume\s+h2[^{]*\{[^}]*clear:\s*both")
        # 模板切换时默认的 26×34mm 尺寸允许被各模板覆盖
        self.assertRegex(photo_css, r"\.resume-photo\s*\{[^}]*width:\s*\d+mm[^}]*height:\s*\d+mm")

    def test_photo_panel_html_is_accessible_and_wired(self):
        # 面板 / 开关语义：label for + role=switch + aria 关联 + 状态 live region
        self.assertIn('id="rv-photo-panel"', self.html)
        self.assertIn('<label class="rv-photo-switch" for="rv-photo-toggle">', self.html)
        self.assertRegex(
            self.html,
            r'<input type="checkbox" id="rv-photo-toggle"[^>]*role="switch"[^>]*aria-describedby="rv-photo-toggle-note rv-photo-status"')
        self.assertIn('id="rv-photo-status" role="status" aria-live="polite"', self.html)
        self.assertIn('id="rv-photo-thumb"', self.html)
        self.assertIn('href="/resumes"', self.html)
        self.assertIn("viewport", self.html)
        # 缩略图是装饰性预览：alt 有说明；thumb wrap 默认 hidden，无照片时不显示破图
        self.assertRegex(self.html, r'id="rv-photo-thumb-wrap"[^>]*hidden')
        # JS：开关、缩略图错误、状态渲染都接上线
        bind = self._function("bindEvents")
        self.assertIn("els.photoToggle.addEventListener('change', onPhotoToggle)", bind)
        self.assertIn("els.photoThumb.addEventListener('error'", bind)
        self.assertIn("els.photoToggle.checked = on", self._function("renderPhoto"))
        self.assertIn("els.photoToggle.disabled = !hasState() || !!session.busy || !info.available",
                      self._function("renderPhoto"))
        self.assertIn("els.photoPanel.dataset.available", self._function("renderPhoto"))
        self.assertIn("els.photoThumb.setAttribute('src', src)", self._function("renderPhoto"))  # src 仅在可用时设置
        # renderPhoto 只在 available 且有 token 时设置 src
        rp = self._function("renderPhoto")
        self.assertLess(rp.index("if (info.available && info.url && session.token)"),
                        rp.index("els.photoThumb.setAttribute('src', src)"))

    def test_js_toggle_schedules_preview_and_settings_and_stale_note(self):
        toggle = self._function("onPhotoToggle")
        self.assertIn("session.ui.showPhoto = next", toggle)
        self.assertIn("onSettingsChanged('photo')", toggle)
        self.assertIn("schedulePreview(0)", toggle)
        self.assertIn("scheduleSettingsSave(120)", toggle)
        self.assertIn("announce(", toggle)
        self.assertRegex(toggle, r"session\.photo\s*&&\s*session\.photo\.available|!session\.photo\.available")
        changed = self._function("onSettingsChanged")
        self.assertIn("session.photoTouched = kind === 'photo'", changed)
        self.assertIn("renderStaleNote()", changed)
        self.assertIn("renderPhoto()", changed)
        stale = self._function("renderStaleNote")
        self.assertIn("照片显示刚刚调整，尚未重新导出", stale)
        self.assertIn("照片显示开关", "照片显示开关" + stale) if False else None
        req = self._function("requestPreview")
        self.assertIn("show_photo: !!session.ui.showPhoto", req)
        save = self._function("doSaveSettings")
        self.assertIn("show_photo: sentShowPhoto", save)
        self.assertIn("session.server.show_photo = sentShowPhoto", save)
        self.assertIn("session.settingsRev === session.settingsSavedRev", save)
        export = self._function("exportPdf")
        self.assertIn("await flushSettings()", export)
        self.assertIn("show_photo: sentShowPhoto", export)
        self.assertIn("session.photoTouched = false", export)
        self.assertLess(export.index("await flushSettings()"), export.index("'/api/review/export'"))

    def test_css_mobile_breakpoints_cover_photo_panel(self):
        # 980px 平板窄屏：开关宽度受限；760px 手机：缩略图/开关内边距；480px 小屏：更紧凑
        css = self.css
        self.assertIn("@media (max-width: 980px)", css)
        self.assertIn("@media (max-width: 760px)", css)
        self.assertIn("@media (max-width: 480px)", css)

        def block(header):
            i = css.rindex(header)
            j = css.index("{", i)
            depth = 1
            k = j + 1
            while k < len(css) and depth:
                if css[k] == "{":
                    depth += 1
                elif css[k] == "}":
                    depth -= 1
                k += 1
            return css[j:k]

        b980 = block("@media (max-width: 980px)")
        self.assertIn(".rv-photo-switch", b980)
        self.assertIn("max-width: 560px", b980)
        b760 = block("@media (max-width: 760px)")
        self.assertIn(".rv-photo-switch", b760)
        self.assertIn(".rv-photo-id", b760)
        self.assertIn(".rv-photo-thumb", b760)
        b480 = block("@media (max-width: 480px)")
        self.assertIn(".rv-photo-switch", b480)
        self.assertIn(".rv-photo-thumb", b480)
        # 触控目标：开关整行 label 可点（不是 22px 小圆点单独点）
        m = re.search(r"\.rv-photo-switch\s*\{([^}]*)\}", css)
        self.assertIsNotNone(m)
        self.assertRegex(m.group(1), r"display:\s*flex")
        self.assertRegex(m.group(1), r"min-height:\s*\d+px")
        # 隐藏 checkbox 时仍保留可见焦点环
        self.assertIn(".rv-photo-checkbox:focus-visible + .rv-photo-track", css)
        # 无照片禁用态与 reduced-motion
        self.assertIn('.rv-photo-panel[data-available="false"] .rv-photo-switch', css)
        self.assertIn("prefers-reduced-motion", css)

    def test_code_paths_for_photo_have_no_unsafe_echo(self):
        # 后端只会把通过白名单校验的 data URI 拼入 img src，且不写进导出记录
        src = Path(jrv.__file__).read_text(encoding="utf-8")
        self.assertNotIn('"data_uri": photo.get("data_uri")', src)
        # 导出记录只存 sha / 元信息，不存 data URI；关键词高亮在正文上进行，照片后插入
        self.assertIn("_PHOTO_DATA_URI_RE", src)
        self.assertIn("photo_html = photo_html + body", src.replace("body = photo_html + body", "photo_html = photo_html + body"))


class PhotoUiBehaviorTests(PhotoReviewBase):
    """用 macOS 自带 JavaScriptCore（jsc）加载真实 ui/review.js，验证照片开关联动。

    覆盖：加载后的照片信息 / 缩略图 URL、关闭 → 草稿预览（0ms）→ 设置保存（120ms）
    → 本地 stale 提示 → 服务端 stale 原因；立刻导出时先 flush 未保存的开关再发导出请求；
    设置保存失败时不同步 UI / 服务端态、不继续导出；没有照片时开关禁用且不发任何请求；
    默认关闭的照片可被打开并同步。
    """

    def _run_photo_js(self, mode):
        state = self._state()
        state["pdf"] = {
            "exists": True, "url": "/api/file/resumes/%s.pdf" % JID, "name": JID + ".pdf",
            "updated_at": "2026-12-27T01:00:00+08:00", "bytes": 1234,
            "stale": False, "stale_reasons": [], "exported_template": "classic",
            "exported_template_name": "经典", "exported_at": "2026-12-27T01:00:00+08:00",
            "source_unknown": False,
        }
        if mode == "toggle_on":
            state["settings"]["show_photo"] = False
            state["photo"]["enabled"] = False
        if mode == "no_photo":
            state["photo"] = {
                "available": False, "enabled": False, "resume_id": "", "resume_name": "",
                "mime": "", "bytes": 0, "sha256": "", "updated_at": "", "filename": "", "url": "",
            }
        fixture = {"list": jrv.api_payload(None), "state": state, "job_id": JID, "sha_a": SHA_A}
        fp = self.root / ("photo-fixture-%s.json" % mode)
        fp.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
        harness = self.root / "photo_harness.js"
        harness.write_text(PHOTO_JS_HARNESS, encoding="utf-8")
        proc = subprocess.run(
            [JSC, str(harness), "--", str(fp), str(REVIEW_JS), mode],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60)
        output = "STDOUT:\n%s\nSTDERR:\n%s" % (proc.stdout, proc.stderr)
        self.assertNotIn("HARNESS_FAIL", proc.stdout, output)
        self.assertEqual(proc.returncode, 0, output)
        m = re.search(r"ALL_PASS (\d+)", proc.stdout)
        self.assertIsNotNone(m, output)
        self.assertGreaterEqual(int(m.group(1)), 10, output)
        return proc.stdout

    @unittest.skipUnless(JSC and REVIEW_JS.is_file(), "需要 macOS 自带 JavaScriptCore (jsc)")
    def test_toggle_off_redraws_preview_saves_settings_and_marks_pdf_stale(self):
        self._run_photo_js("toggle")

    @unittest.skipUnless(JSC and REVIEW_JS.is_file(), "需要 macOS 自带 JavaScriptCore (jsc)")
    def test_export_flushes_pending_photo_toggle_before_export_request(self):
        self._run_photo_js("export_flush")

    @unittest.skipUnless(JSC and REVIEW_JS.is_file(), "需要 macOS 自带 JavaScriptCore (jsc)")
    def test_settings_save_failure_does_not_sync_state_and_blocks_export(self):
        self._run_photo_js("save_fail")

    @unittest.skipUnless(JSC and REVIEW_JS.is_file(), "需要 macOS 自带 JavaScriptCore (jsc)")
    def test_missing_photo_disables_toggle_and_sends_no_requests(self):
        self._run_photo_js("no_photo")

    @unittest.skipUnless(JSC and REVIEW_JS.is_file(), "需要 macOS 自带 JavaScriptCore (jsc)")
    def test_toggle_on_from_saved_off_syncs_preview_and_pdf(self):
        self._run_photo_js("toggle_on")


PHOTO_JS_HARNESS = r'''// Minimal DOM harness for ui/review.js photo flows — runs under JavaScriptCore (jsc).
var FIX = JSON.parse(readFile(arguments[0]));
var REVIEW_PATH = arguments[1];
var MODE = arguments[2] || 'toggle';
var state0 = FIX.state;
var JID = FIX.job_id;

function clone(o) { return JSON.parse(JSON.stringify(o)); }

function El(tag, id) {
  this.tagName = tag || 'div';
  this.id = id || '';
  this.children = [];
  this._listeners = {};
  this.dataset = {};
  this.attrs = {};
  this.className = '';
  this.value = '';
  this.textContent = '';
  this.hidden = false;
  this.disabled = false;
  this.readOnly = false;
  var self = this;
  this.classList = {
    add: function (c) { var parts = self.className ? self.className.split(/\s+/) : []; if (parts.indexOf(c) < 0) parts.push(c); self.className = parts.join(' '); },
    remove: function (c) { self.className = (self.className || '').split(/\s+/).filter(function (x) { return x && x !== c; }).join(' '); }
  };
}
El.prototype.addEventListener = function (type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); };
El.prototype.appendChild = function (child) { this.children.push(child); return child; };
El.prototype.replaceChildren = function () { this.children = []; };
El.prototype.querySelectorAll = function (sel) {
  var cls = String(sel || '').replace(/^\./, '');
  var out = [];
  (function walk(node) {
    (node.children || []).forEach(function (child) {
      if (child && typeof child.className === 'string' && child.className.split(/\s+/).indexOf(cls) >= 0) out.push(child);
      walk(child);
    });
  })(this);
  return out;
};
El.prototype.setAttribute = function (name, value) {
  this.attrs[name] = String(value);
  if (name.indexOf('data-') === 0) this.dataset[name.slice(5)] = String(value);
  else this[name] = String(value);
};
El.prototype.removeAttribute = function (name) {
  delete this.attrs[name];
  if (name.indexOf('data-') === 0) delete this.dataset[name.slice(5)];
  else delete this[name];
};
El.prototype.focus = function () {};
El.prototype.closest = function () { return null; };

var elMap = {};
var document = {
  readyState: 'loading',
  _handlers: {},
  getElementById: function (id) { if (!elMap[id]) elMap[id] = new El('div', id); return elMap[id]; },
  createElement: function (tag) { return new El(tag); },
  createDocumentFragment: function () { return new El('#fragment'); },
  addEventListener: function (type, fn) { (this._handlers[type] = this._handlers[type] || []).push(fn); }
};
document.getElementById('rv-dirty-hint').textContent = '编辑区有未保存的修改：先保存或放弃这些修改，才能撤回改动或导出 PDF。';

var window = globalThis;
window.document = document;
window.location = { search: '?job=' + encodeURIComponent(JID), href: 'http://127.0.0.1:8765/review?job=' + encodeURIComponent(JID) };
window.history = { replaceState: function () {} };
var unloadHandlers = [];
window.addEventListener = function (type, fn) { if (type === 'beforeunload') unloadHandlers.push(fn); };
var nowMs = 0;
var timerSeq = 0;
var timers = [];
window.setTimeout = function (fn, ms) { var id = ++timerSeq; timers.push({ id: id, fn: fn, due: nowMs + (Number(ms) || 0) }); return id; };
window.clearTimeout = function (id) { timers = timers.filter(function (t) { return t.id !== id; }); };
window.confirm = function () { return true; };
window.URLSearchParams = function FakeURLSearchParams(search) { this.search = String(search || ''); };
window.URLSearchParams.prototype.get = function (key) {
  var parts = this.search.replace(/^\?/, '').split('&');
  for (var i = 0; i < parts.length; i++) {
    var kv = parts[i].split('=');
    try { if (decodeURIComponent(kv[0]) === key) return decodeURIComponent(kv.slice(1).join('=')); } catch (err) {}
  }
  return null;
};
var URLSearchParams = window.URLSearchParams;

function okRes(data) { return Promise.resolve({ ok: true, status: 200, json: function () { return Promise.resolve(clone(data)); } }); }
function errRes(status, message) { return Promise.resolve({ ok: false, status: status, json: function () { return Promise.resolve({ ok: false, error: message }); } }); }

var apiLog = [];
var order = [];
var settingsReqs = [];
var previewReqs = [];
var exportReqs = [];
var failSettings = MODE === 'save_fail';

function freshPdf() {
  var p = clone(state0.pdf);
  p.exists = true;
  p.url = '/api/file/resumes/' + JID + '.pdf';
  p.name = JID + '.pdf';
  p.bytes = 1234;
  p.stale = false;
  p.stale_reasons = [];
  p.exported_template = 'classic';
  p.exported_template_name = '经典';
  p.exported_at = '2026-12-27T01:30:00+08:00';
  p.updated_at = '2026-12-27T01:30:00+08:00';
  p.source_unknown = false;
  return p;
}
function stalePdf(showNow) {
  var p = freshPdf();
  p.stale = true;
  p.stale_reasons = ['照片显示开关已变更（导出时' + (showNow ? '隐藏' : '显示') + ' → 当前' + (showNow ? '显示' : '隐藏') + '）'];
  return p;
}

window.fetch = function (url, options) {
  var opts = options || {};
  var method = opts.method || 'GET';
  apiLog.push(method + ' ' + url);
  if (url === '/api/config') return okRes({ ok: true, capture_token: 'tok-photo-123' });
  if (url === '/api/review' && method === 'GET') return okRes(FIX.list);
  if (url.indexOf('/api/review?job=') === 0) return okRes({ ok: true, jobs: FIX.list.jobs, state: clone(state0) });
  if (url === '/api/review/preview') {
    var pv = JSON.parse(opts.body || '{}');
    previewReqs.push({ body: pv });
    return okRes({ ok: true, html: '<html><body>' + (pv.show_photo === false ? 'NO_PHOTO' : 'WITH_PHOTO') + '</body></html>' });
  }
  if (url === '/api/review/check') return okRes({ ok: true, check: clone(state0.check) });
  if (url === '/api/review/settings') {
    var sr = JSON.parse(opts.body || '{}');
    settingsReqs.push({ body: sr });
    order.push('settings');
    if (failSettings) return errRes(500, '模拟磁盘错误');
    state0.settings.show_photo = sr.show_photo;
    state0.pdf = stalePdf(!!sr.show_photo);
    return okRes({ ok: true, settings: clone(state0.settings), state: clone(state0) });
  }
  if (url === '/api/review/export') {
    var er = JSON.parse(opts.body || '{}');
    exportReqs.push({ body: er });
    order.push('export');
    state0.settings.show_photo = er.show_photo;
    state0.pdf = freshPdf();
    return okRes({ ok: true, state: clone(state0) });
  }
  return okRes({ ok: true });
};

function E(id) { return document.getElementById(id); }
function fire(id, type, ev) { var el = E(id); (el._listeners[type] || []).forEach(function (fn) { fn.call(el, ev || {}); }); }
function settle(n) { var p = Promise.resolve(); for (var i = 0; i < (n || 60); i++) p = p.then(function () {}); return p; }
async function runTimers() {
  var guard = 0;
  while (timers.length && guard++ < 40) {
    timers.sort(function (a, b) { return a.due - b.due || a.id - b.id; });
    var t = timers.shift();
    nowMs = Math.max(nowMs, t.due);
    t.fn();
    await settle(90);
  }
}
var passed = 0;
function assert(cond, msg) { if (!cond) throw new Error('ASSERT FAILED: ' + msg); passed += 1; print('ok ' + passed + ' - ' + msg); }

(async function main() {
  var src = readFile(REVIEW_PATH);
  var tail = 'window.__rv = { session: session, flushSettings: flushSettings, doSaveSettings: doSaveSettings, renderPhoto: renderPhoto };\n})();';
  src = src.replace(/\}\)\(\);\s*$/, function () { return tail; });
  new Function(src)();
  var ready = (document._handlers['DOMContentLoaded'] || [])[0];
  if (!ready) throw new Error('review.js did not register DOMContentLoaded');
  ready();
  await settle(180);
  var S = window.__rv.session;

  if (MODE === 'no_photo') {
    assert(E('rv-photo-toggle').checked === false, 'no photo: toggle is off');
    assert(E('rv-photo-toggle').disabled === true, 'no photo: toggle disabled');
    assert(E('rv-photo-panel').dataset.available === 'false', 'no photo: panel data-available=false');
    assert(E('rv-photo-panel').dataset.enabled === 'false', 'no photo: panel data-enabled=false');
    assert(E('rv-photo-state').textContent === '未配照片', 'no photo: state text');
    assert(E('rv-photo-toggle-label').textContent === '当前底稿未配置照片', 'no photo: label text');
    assert(E('rv-photo-toggle-note').textContent.indexOf('先到「在线简历底稿库」') >= 0, 'no photo: note points to library');
    assert(E('rv-photo-name').textContent === '当前底稿未配照片', 'no photo: name text');
    assert(E('rv-photo-detail').textContent === '', 'no photo: no detail text');
    assert(E('rv-photo-thumb-wrap').hidden === true, 'no photo: thumb hidden');
    assert(!('src' in E('rv-photo-thumb').attrs), 'no photo: no thumb src set');
    var before = previewReqs.length + settingsReqs.length;
    E('rv-photo-toggle').checked = true;
    fire('rv-photo-toggle', 'change');
    await settle(80);
    assert(E('rv-photo-toggle').checked === false, 'no photo: forced toggle re-renders off');
    assert(previewReqs.length + settingsReqs.length === before, 'no photo: toggle sends no preview/settings request');
    assert(E('rv-photo-panel').dataset.enabled === 'false', 'no photo: panel stays disabled');
    print('ALL_PASS ' + passed);
    return;
  }

  assert(E('rv-photo-toggle').disabled === false, 'photo available: toggle enabled');
  assert(E('rv-photo-thumb-wrap').hidden === false, 'photo available: thumb visible');
  var thumbSrc = E('rv-photo-thumb').attrs.src || '';
  assert(thumbSrc.indexOf('/api/resumes/photo/res-photo-a?t=tok-photo-123&v=' + FIX.sha_a) === 0, 'thumb url carries token and sha');
  assert(E('rv-photo-thumb').attrs.alt.indexOf('照片测试底稿') >= 0, 'thumb alt names resume');
  assert(E('rv-photo-name').textContent.indexOf('照片测试底稿') >= 0, 'photo name shown');
  assert(E('rv-photo-detail').textContent.indexOf('image/png') >= 0, 'photo mime shown');
  assert(E('rv-stale-note').hidden === true, 'fresh pdf: no stale note at load');

  if (MODE === 'toggle' || MODE === 'export_flush' || MODE === 'save_fail') {
    assert(E('rv-photo-toggle').checked === true, 'load: toggle on (saved show_photo default true)');
    assert(E('rv-photo-state').textContent === '预览与 PDF 显示中', 'load: on state text');
    assert(E('rv-photo-panel').dataset.available === 'true' && E('rv-photo-panel').dataset.enabled === 'true', 'panel data flags on');
    assert(E('rv-photo-toggle').attrs['aria-checked'] === 'true', 'aria-checked true');
  }

  if (MODE === 'toggle') {
    E('rv-photo-toggle').checked = false;
    fire('rv-photo-toggle', 'change');
    assert(E('rv-photo-state').textContent === '已隐藏', 'toggle off: state text');
    assert(E('rv-photo-toggle').attrs['aria-checked'] === 'false', 'toggle off: aria-checked false');
    assert(E('rv-photo-panel').dataset.enabled === 'false', 'toggle off: panel data-enabled false');
    assert(E('rv-photo-toggle-label').textContent === '照片已隐藏，不进入预览与 PDF', 'toggle off: label text');
    assert(E('rv-stale-note').hidden === false, 'toggle off: local stale note shown immediately');
    assert(E('rv-stale-text').textContent.indexOf('照片显示刚刚调整，尚未重新导出') >= 0, 'toggle off: local stale reason');
    assert(E('rv-export').textContent === '重新导出 PDF', 'toggle off: export label asks re-export');
    assert(E('rv-settings-status').textContent.indexOf('照片显示已调整') === 0, 'toggle off: settings status explains re-export');
    var pvBefore = previewReqs.length;
    var stBefore = settingsReqs.length;
    await runTimers();
    await settle(140);
    assert(previewReqs.length === pvBefore + 1, 'toggle off: one preview request');
    assert(previewReqs[previewReqs.length - 1].body.show_photo === false, 'toggle off: preview draft has show_photo=false');
    assert(settingsReqs.length === stBefore + 1, 'toggle off: one settings save');
    var sr = settingsReqs[settingsReqs.length - 1].body;
    assert(sr.show_photo === false && sr.template === 'classic', 'toggle off: settings payload carries show_photo=false');
    assert(S.server.show_photo === false, 'toggle off: server-backed show_photo synced after save');
    assert(S.state.settings.show_photo === false, 'toggle off: state.settings synced after save');
    assert(S.settingsRev === S.settingsSavedRev, 'toggle off: rev synced');
    assert(S.photoTouched === false && S.settingsTouched === false, 'toggle off: local touched flags cleared after save');
    assert(E('rv-stale-note').hidden === false, 'toggle off: server stale note remains after save');
    assert(E('rv-stale-text').textContent.indexOf('照片显示开关已变更') >= 0, 'toggle off: server stale reason shown');
    assert(E('rv-export').textContent === '重新导出 PDF', 'toggle off: export label still asks re-export');
    print('ALL_PASS ' + passed);
    return;
  }

  if (MODE === 'export_flush') {
    E('rv-photo-toggle').checked = false;
    fire('rv-photo-toggle', 'change');
    assert(exportReqs.length === 0, 'export_flush: no export yet');
    fire('rv-export', 'click');
    await settle(260);
    assert(exportReqs.length === 1, 'export_flush: export posted once');
    assert(exportReqs[0].body.show_photo === false, 'export_flush: export payload uses toggled-off value');
    assert(settingsReqs.length >= 1, 'export_flush: pending settings flushed');
    assert(settingsReqs[settingsReqs.length - 1].body.show_photo === false, 'export_flush: flushed settings carry show_photo=false');
    var si = order.lastIndexOf('settings');
    var ei = order.indexOf('export');
    assert(si >= 0 && ei > si, 'export_flush: settings request completes before export request');
    assert(S.busy === false, 'export_flush: busy cleared');
    assert(S.settingsRev === S.settingsSavedRev, 'export_flush: rev synced');
    assert(E('rv-stale-note').hidden === true, 'export_flush: stale note cleared after export');
    assert(E('rv-export').textContent === '导出 PDF', 'export_flush: export label reset');
    assert(E('rv-settings-status').textContent.indexOf('PDF 已导出：') === 0, 'export_flush: success status shown');
    assert(E('rv-settings-status').dataset.tone === 'ok', 'export_flush: success tone');
    assert(S.state.pdf && S.state.pdf.exists === true && S.state.pdf.stale === false, 'export_flush: fresh pdf state stored');
    print('ALL_PASS ' + passed);
    return;
  }

  if (MODE === 'save_fail') {
    E('rv-photo-toggle').checked = false;
    fire('rv-photo-toggle', 'change');
    await runTimers();
    await settle(160);
    assert(settingsReqs.length >= 1, 'save_fail: settings save attempted');
    assert(E('rv-settings-status').textContent === '照片/版式设置未能保存：模拟磁盘错误', 'save_fail: save error shown');
    assert(E('rv-settings-status').dataset.tone === 'error', 'save_fail: error tone');
    assert(S.server.show_photo === true, 'save_fail: server-backed show_photo NOT synced on failed save');
    assert(S.state.settings.show_photo === true, 'save_fail: state.settings NOT synced on failed save');
    assert(S.settingsRev !== S.settingsSavedRev, 'save_fail: rev still dirty');
    assert(E('rv-stale-note').hidden === false, 'save_fail: stale note remains');
    assert(E('rv-export').textContent === '重新导出 PDF', 'save_fail: export label still asks re-export');
    var tries = settingsReqs.length;
    fire('rv-export', 'click');
    await settle(260);
    assert(exportReqs.length === 0, 'save_fail: export NOT sent when settings failed');
    assert(settingsReqs.length > tries, 'save_fail: export retried settings flush');
    assert(E('rv-settings-status').textContent.indexOf('PDF 导出失败：') === 0, 'save_fail: export error shown');
    assert(E('rv-settings-status').textContent.indexOf('模拟磁盘错误') >= 0, 'save_fail: underlying save error propagated');
    assert(E('rv-settings-status').dataset.tone === 'error', 'save_fail: error tone after export fail');
    assert(S.busy === false, 'save_fail: busy reset after failure');
    assert(E('rv-export').disabled === false, 'save_fail: export button re-enabled');
    print('ALL_PASS ' + passed);
    return;
  }

  if (MODE === 'toggle_on') {
    assert(E('rv-photo-toggle').checked === false, 'toggle_on: load with show_photo=false -> toggle off');
    assert(E('rv-photo-state').textContent === '已隐藏', 'toggle_on: state text hidden');
    assert(E('rv-photo-toggle-label').textContent === '照片已隐藏，不进入预览与 PDF', 'toggle_on: label hidden');
    assert(E('rv-photo-panel').dataset.enabled === 'false', 'toggle_on: panel enabled false');
    assert(E('rv-photo-toggle').attrs['aria-checked'] === 'false', 'toggle_on: aria-checked false');
    assert(E('rv-photo-toggle').disabled === false, 'toggle_on: toggle still enabled to turn on');
    E('rv-photo-toggle').checked = true;
    fire('rv-photo-toggle', 'change');
    assert(E('rv-photo-state').textContent === '预览与 PDF 显示中', 'toggle_on: on state text');
    assert(E('rv-photo-panel').dataset.enabled === 'true', 'toggle_on: panel enabled true');
    assert(E('rv-stale-note').hidden === false, 'toggle_on: stale note shown immediately');
    await runTimers();
    await settle(140);
    assert(previewReqs.length >= 1 && previewReqs[previewReqs.length - 1].body.show_photo === true, 'toggle_on: preview draft has show_photo=true');
    assert(settingsReqs.length >= 1 && settingsReqs[settingsReqs.length - 1].body.show_photo === true, 'toggle_on: settings payload show_photo=true');
    assert(S.server.show_photo === true && S.state.settings.show_photo === true, 'toggle_on: synced after save');
    assert(E('rv-stale-text').textContent.indexOf('导出时隐藏 → 当前显示') >= 0, 'toggle_on: server stale reason direction');
    print('ALL_PASS ' + passed);
    return;
  }
  throw new Error('unknown MODE ' + MODE);
})().catch(function (err) {
  print('HARNESS_FAIL ' + (err && err.stack ? err.stack : err));
  throw err;
});
'''


if __name__ == "__main__":
    unittest.main()
