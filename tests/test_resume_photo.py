# -*- coding: utf-8 -*-
"""在线简历底稿照片（task-29）：格式校验 / 原子存储 / 并发 / HTTP 接口。

全部在 tempfile 临时目录里跑，使用内嵌的小图片与假数据；不读写真实 profile/data，不联网。
运行：cd 求职工作台 && python3 -m unittest tests.test_resume_photo -v
"""

import base64
import hashlib
import http.client
import io
import json
import os
import socket
import stat
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit as jk  # noqa: E402
import jobkit_ai as ja  # noqa: E402
import jobkit_ops as jops  # noqa: E402
import jobkit_resume_lib as jrl  # noqa: E402
import jobkit_resume_struct as jrs  # noqa: E402


# 2x2 的极小真实图片（由 Pillow 生成后内嵌；测试运行时不需要 Pillow）。
IMG_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAA0JCgsKCA0LCgsODg0PEyAVExISEyccHhcgLikxMC4pLSwzOko+MzZGNywtQFdBRkxOUlNSMj5aYVpQYEpRUk//2wBDAQ4ODhMREyYVFSZPNS01T09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT0//wAARCAACAAIDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDCooorzj7E/9k=")
IMG_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAEklEQVR4nGM8ISfHwMDAxAAGAA0EAQijE05aAAAAAElFTkSuQmCC")
IMG_WEBP = base64.b64decode(
    "UklGRjgAAABXRUJQVlA4ICwAAACQAQCdASoCAAIAAoBCJaACdLoAA5gA/u7/n9CjZRMU//qDP/LQ/9Wh+twAAA==")

IMAGES = {
    "image/jpeg": (IMG_JPEG, "jpg"),
    "image/png": (IMG_PNG, "png"),
    "image/webp": (IMG_WEBP, "webp"),
}
MAX = jrl.MAX_PHOTO_BYTES

RESUME_MD = """# 测试底稿

## 求职意向

抖音运营主管 / 项目负责人 ｜ 上海 ｜ 7 年经验

## 工作经历

- 测试公司｜2023.01–至今｜抖音运营主管
- 负责短视频账号运营、千川投放与直播复盘，带 3 人团队。

## 项目经历

- 从 0 到 1 搭建抖音账号矩阵，单月 GMV 从 0 做到 100 万。
- 负责千川投放预算分配与 ROI 复盘，持续优化素材与人群。
"""


def _chunk(ctype: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)


def _png_from_ihdr(ihdr_payload: bytes, idat_parts, extra_before=b"") -> bytes:
    out = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr_payload) + extra_before
    for part in idat_parts:
        out += _chunk(b"IDAT", part)
    return out + _chunk(b"IEND", b"")


def _palette_png_bytes() -> bytes:
    """2x2 调色板 PNG（color type 3，2 项 PLTE + tRNS）；features-audit F1 回归正例。"""
    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 3, 0, 0, 0)
    palette = bytes([255, 0, 0, 0, 255, 0])  # 红 / 绿
    pixels = (b"\x00" + b"\x00\x01") * 2  # 每行：1 过滤字节 + 2 个调色板索引
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"PLTE", palette)
            + _chunk(b"tRNS", b"\xff\x80") + _chunk(b"IDAT", zlib.compress(pixels))
            + _chunk(b"IEND", b""))


def _pad_png_to(raw: bytes, target: int) -> bytes:
    """在 IEND 前插入一个合法的 tEXt 块，把 PNG 精确撑到 target 字节。"""
    assert raw[-12:-8] == b"IEND" or raw[-8:-4] == b"IEND"
    pad = target - len(raw) - 12 - len(b"Comment\x00")
    if pad < 0:
        raise ValueError("target too small")
    data = b"Comment\x00" + b"x" * pad
    out = raw[:-12] + _chunk(b"tEXt", data) + raw[-12:]
    assert len(out) == target, (len(out), target)
    return out


def _riff(chunks: bytes) -> bytes:
    body = b"WEBP" + chunks
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _riff_chunk(fourcc: bytes, data: bytes) -> bytes:
    out = fourcc + struct.pack("<I", len(data)) + data
    if len(data) & 1:
        out += b"\x00"
    return out


def _vp8l_chunk(width: int, height: int, version: int = 0, pad_len: int = 4) -> bytes:
    bits = (width - 1) | ((height - 1) << 14) | (version << 29)
    data = b"\x2f" + struct.pack("<I", bits) + b"\x00" * pad_len
    return _riff_chunk(b"VP8L", data)


class PhotoValidationTest(unittest.TestCase):
    """纯函数：魔数、结构校验与边界；不落盘。"""

    def assertBad(self, raw, status=400, contains=None):
        with self.assertRaises(jrl.ResumeLibError) as cm:
            jrl._validate_photo_bytes(raw)
        self.assertEqual(cm.exception.status, status, str(cm.exception))
        if contains:
            self.assertIn(contains, str(cm.exception))
        return cm.exception

    def test_accepts_three_real_formats_by_magic(self):
        for mime, (raw, _ext) in IMAGES.items():
            self.assertEqual(jrl._validate_photo_bytes(raw), mime)

    def test_rejects_disguised_and_non_image_bytes(self):
        gif = b"GIF89a" + b"\x00" * 64
        for raw in (gif, b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", b"%PDF-1.4\n...", b"hello world",
                    b"\x00" * 64, b"BM" + b"\x00" * 60):
            self.assertBad(raw, 400, "只支持 JPEG、PNG 或 WebP")

    def test_rejects_empty_and_oversize(self):
        self.assertBad(b"", 400, "空的")
        self.assertBad(b"\xff\xd8\xff" + b"\x00" * (MAX - 3), 400)  # 恰好 5MB，但不是完整图片
        self.assertBad(b"\xff\xd8\xff" + b"\x00" * (MAX - 2), 413, "5MB")

    def test_rejects_truncated_and_corrupted_jpeg(self):
        self.assertBad(IMG_JPEG[:-2], 400, "损坏")
        self.assertBad(IMG_JPEG[:40], 400)
        self.assertBad(IMG_JPEG[:-2] + b"garbage", 400)
        self.assertBad(b"\xff\xd8\xff" + b"\x00" * 30, 400)
        # 追加空白不属于图片内容但结构仍完整，允许（部分下载器会补换行）
        self.assertEqual(jrl._validate_photo_bytes(IMG_JPEG + b"\n"), "image/jpeg")

    def test_rejects_truncated_or_corrupted_png(self):
        self.assertBad(IMG_PNG[:-5], 400)
        # 翻转 IDAT 里一个字节 → CRC 不匹配
        bad_crc = bytearray(IMG_PNG)
        bad_crc[45] ^= 0xFF
        self.assertBad(bytes(bad_crc), 400)
        self.assertBad(IMG_PNG + b"junk", 400)
        self.assertBad(IMG_PNG[:20], 400)

    def test_png_structural_checks_with_valid_crc(self):
        ihdr = IMG_PNG[16:29]
        good_pixels = (b"\x00" + b"\x11" * 6) * 2  # 2x2 RGB：每行 1 过滤字节 + 6 像素字节
        good_idat = zlib.compress(good_pixels)

        def build(idat_parts, extra=b"", tail=b""):
            return _png_from_ihdr(ihdr, idat_parts, extra_before=extra) + tail

        # 合法：IDAT 拆成多块、附加合法辅助块
        self.assertEqual(jrl._validate_photo_bytes(
            build([good_idat[:3], good_idat[3:]], extra=_chunk(b"abCD", b"private"))), "image/png")
        # 像素行数不足
        self.assertBad(build([zlib.compress(b"\x00" * 10)]), 400)
        # zlib 尾部有多余数据
        self.assertBad(build([good_idat + b"x"]), 400)
        # 不是 zlib
        self.assertBad(build([b"not-zlib"]), 400)
        # IEND 后还有数据
        self.assertBad(build([good_idat], tail=b"x"), 400)
        # 未知关键块不能忽略
        self.assertBad(build([good_idat], extra=_chunk(b"ABCD", b"x")), 400)
        # IHDR 尺寸 0
        zero_ihdr = ihdr[:0] + struct.pack(">II", 0, 0) + ihdr[8:]
        self.assertBad(_png_from_ihdr(zero_ihdr, [good_idat]), 400)

    def test_png_palette_with_trns_is_accepted(self):
        """P2 审计回归：color type 3 的 PLTE 调色板 PNG（含 tRNS）必须通过。"""
        ihdr_c = _chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 3, 0, 0, 0))
        idat_c = _chunk(b"IDAT", zlib.compress((b"\x00" + b"\x00\x01") * 2))
        iend = _chunk(b"IEND", b"")
        plte = _chunk(b"PLTE", bytes([255, 0, 0, 0, 255, 0]))
        trns = _chunk(b"tRNS", b"\xff\x80")

        def build(parts):
            return b"\x89PNG\r\n\x1a\n" + b"".join(parts)

        # 正例：真实小调色板+tRNS；无 tRNS；PLTE 前有辅助块；PLTE 256 项上限
        raw = _palette_png_bytes()
        self.assertEqual(jrl._validate_photo_bytes(raw), "image/png")
        self.assertEqual(jrl._validate_photo_bytes(build([ihdr_c, plte, trns, idat_c, iend])), "image/png")
        self.assertEqual(jrl._validate_photo_bytes(build([ihdr_c, plte, idat_c, iend])), "image/png")
        self.assertEqual(jrl._validate_photo_bytes(
            build([ihdr_c, _chunk(b"gAMA", b"\x00\x00\xb1\x8f"), plte, trns, idat_c, iend])), "image/png")
        full_plte = _chunk(b"PLTE", bytes(range(256)) * 3)
        self.assertEqual(jrl._validate_photo_bytes(build([ihdr_c, full_plte, idat_c, iend])), "image/png")

        # 反例：color3 缺 PLTE；PLTE 在 IDAT 后；重复 PLTE；PLTE 在 IHDR 前；tRNS 在 PLTE 前
        self.assertBad(build([ihdr_c, idat_c, iend]), 400, "损坏")
        self.assertBad(build([ihdr_c, idat_c, plte, iend]), 400)
        self.assertBad(build([ihdr_c, plte, plte, idat_c, iend]), 400)
        self.assertBad(build([plte, ihdr_c, idat_c, iend]), 400)
        self.assertBad(build([ihdr_c, trns, plte, idat_c, iend]), 400)
        # 反例：PLTE 长度 4（非 3 倍数）/ 0 字节 / 257 项（>256）
        for bad_plte in (b"\x01\x02\x03\x04", b"", b"\x01\x02\x03" * 257):
            self.assertBad(build([ihdr_c, _chunk(b"PLTE", bad_plte), idat_c, iend]), 400)
        # 反例：调色板项数超过位深可索引范围（depth=1 最多 2 项，3 项非法）
        tiny_ihdr = _chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 1, 3, 0, 0, 0))
        tiny_idat = _chunk(b"IDAT", zlib.compress((b"\x00\x00") * 2))
        self.assertEqual(jrl._validate_photo_bytes(
            build([tiny_ihdr, _chunk(b"PLTE", b"\x01\x02\x03" * 2), tiny_idat, iend])), "image/png")
        self.assertBad(build([tiny_ihdr, _chunk(b"PLTE", b"\x01\x02\x03" * 3), tiny_idat, iend]), 400)
        # 反例：tRNS 对 color3 长度 0 / 超过调色板项数 / 在 IDAT 后 / 重复
        self.assertBad(build([ihdr_c, plte, _chunk(b"tRNS", b""), idat_c, iend]), 400)
        self.assertBad(build([ihdr_c, plte, _chunk(b"tRNS", b"\xff\x80\xff"), idat_c, iend]), 400)
        self.assertBad(build([ihdr_c, plte, idat_c, _chunk(b"tRNS", b"\xff"), iend]), 400)
        self.assertBad(build([ihdr_c, plte, trns, trns, idat_c, iend]), 400)
        # 反例：IDAT 不连续（中间夹辅助块后又来 IDAT）
        self.assertBad(build([ihdr_c, plte, idat_c, _chunk(b"tEXt", b"a\x00b"), idat_c, iend]), 400)

    def test_png_truecolor_optional_plte_and_trns_rules(self):
        """P2 回归：真彩/灰度/带 alpha 的 PLTE、tRNS 允许与禁止规则。"""
        iend = _chunk(b"IEND", b"")
        plte = _chunk(b"PLTE", bytes([255, 0, 0, 0, 255, 0]))

        def build(parts):
            return b"\x89PNG\r\n\x1a\n" + b"".join(parts)

        # color2 真彩：PLTE 可选（合法），tRNS 必须 6 字节
        ihdr_c = _chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
        idat_c = _chunk(b"IDAT", zlib.compress((b"\x00" + b"\x11" * 6) * 2))
        self.assertEqual(jrl._validate_photo_bytes(build([ihdr_c, plte, idat_c, iend])), "image/png")
        self.assertEqual(jrl._validate_photo_bytes(
            build([ihdr_c, plte, _chunk(b"tRNS", b"\x00\x00\x00\x00\x00\x00"), idat_c, iend])), "image/png")
        self.assertEqual(jrl._validate_photo_bytes(
            build([ihdr_c, _chunk(b"tRNS", b"\x00\x00\x00\x00\x00\x00"), plte, idat_c, iend])), "image/png")
        self.assertBad(build([ihdr_c, _chunk(b"PLTE", b"\x01\x02"), idat_c, iend]), 400)
        self.assertBad(build([ihdr_c, _chunk(b"PLTE", b"\x01\x02\x03" * 257), idat_c, iend]), 400)
        self.assertBad(build([ihdr_c, _chunk(b"tRNS", b"\x00\x00"), idat_c, iend]), 400)

        # color0 灰度：PLTE 禁止；tRNS 必须 2 字节
        gray_ihdr = _chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 0, 0, 0, 0))
        gray_idat = _chunk(b"IDAT", zlib.compress((b"\x00" + b"\x11" * 2) * 2))
        self.assertBad(build([gray_ihdr, plte, gray_idat, iend]), 400)
        self.assertEqual(jrl._validate_photo_bytes(
            build([gray_ihdr, _chunk(b"tRNS", b"\x00\x11"), gray_idat, iend])), "image/png")
        self.assertBad(build([gray_ihdr, _chunk(b"tRNS", b"\x00"), gray_idat, iend]), 400)

        # color4 灰度+alpha：PLTE 与 tRNS 都禁止
        ga_ihdr = _chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 4, 0, 0, 0))
        ga_idat = _chunk(b"IDAT", zlib.compress((b"\x00" + b"\x11\x22" * 2) * 2))
        self.assertBad(build([ga_ihdr, plte, ga_idat, iend]), 400)
        self.assertBad(build([ga_ihdr, _chunk(b"tRNS", b"\x00\x11"), ga_idat, iend]), 400)
        self.assertEqual(jrl._validate_photo_bytes(build([ga_ihdr, ga_idat, iend])), "image/png")

        # color6 RGBA：PLTE 可选（合法）；tRNS 禁止
        rgba_ihdr = _chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 6, 0, 0, 0))
        rgba_idat = _chunk(b"IDAT", zlib.compress((b"\x00" + b"\x11\x22\x33\x44" * 2) * 2))
        self.assertEqual(jrl._validate_photo_bytes(build([rgba_ihdr, plte, rgba_idat, iend])), "image/png")
        self.assertBad(build([rgba_ihdr, _chunk(b"tRNS", b"\x00\x11"), rgba_idat, iend]), 400)

    def test_png_exact_5mb_accepted_and_one_byte_more_rejected(self):
        exact = _pad_png_to(IMG_PNG, MAX)
        self.assertEqual(len(exact), MAX)
        self.assertEqual(jrl._validate_photo_bytes(exact), "image/png")
        over = _pad_png_to(IMG_PNG, MAX + 1)
        self.assertBad(over, 413, "5MB")

    def test_webp_structural_checks(self):
        self.assertBad(IMG_WEBP[:-1], 400)
        self.assertBad(IMG_WEBP + b"\x00", 400)
        bad = bytearray(IMG_WEBP)
        bad[23] ^= 0xFF  # VP8 起始码 9d 01 2a
        self.assertBad(bytes(bad), 400)
        bad_riff = bytearray(IMG_WEBP)
        bad_riff[4] ^= 0x01
        self.assertBad(bytes(bad_riff), 400)

        # VP8L 无损分支：合法通过，版本号非 0 拒绝
        self.assertEqual(jrl._validate_photo_bytes(_riff(_vp8l_chunk(2, 2))), "image/webp")
        self.assertBad(_riff(_vp8l_chunk(2, 2, version=1)), 400)
        # 只有 VP8X 画布，没有图像块
        vp8x = b"\x00\x00\x00\x00" + (1).to_bytes(3, "little") + (1).to_bytes(3, "little")
        self.assertBad(_riff(_riff_chunk(b"VP8X", vp8x)), 400)


def _snapshot(root: Path):
    out = []
    for p in sorted(root.rglob("*")):
        st = p.stat()
        rel = p.relative_to(root).as_posix()
        if p.is_dir():
            out.append(("d", rel, st.st_mtime_ns))
        elif p.is_file():
            out.append(("f", rel, st.st_size, st.st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest()))
    return out


class QuietHandler(jk.Handler):
    def log_message(self, fmt, *args):
        pass


class ResumePhotoBase(unittest.TestCase):
    """临时工作台 + 可选的隔离 HTTP 服务基类（本身没有 test_*）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jobkit-photo-test-")
        self.root = Path(self._tmp.name)
        self.base = self.root / "base"
        self.base.mkdir()
        # --- jobkit 全局 ---
        self._saved_jk = {n: getattr(jk, n) for n in (
            "DATA", "JOBS", "REPORTS", "RESUMES", "GREETINGS", "INTERVIEW",
            "SEARCH_DIR", "UI", "PROFILE", "TOKEN_FILE", "STORY_FILE", "KIND_DIR")}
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
        self.token = "test-token-0123456789abcdef"
        jk.TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        jk.TOKEN_FILE.write_text(self.token, encoding="utf-8")
        # --- jobkit_resume_lib 全局 ---
        prof = self.base / "profile"
        lib = prof / "resume_library"
        self._jrl = mock.patch.multiple(
            jrl,
            BASE=self.base,
            PROFILE=prof,
            LIB=lib,
            ORIGINALS=lib / "originals",
            INDEX=lib / "index.json",
            LEGACY_MAIN=prof / "主简历.md",
            PHOTOS=lib / "photos",
        )
        self._jrl.start()
        self._saved_ops_base = jops.BASE
        jops.BASE = self.base
        self._srv = None
        self.port = 0

    def tearDown(self):
        if self._srv is not None:
            try:
                self._srv.shutdown()
                self._srv.server_close()
            except Exception:
                pass
            self._srv = None
        self._jrl.stop()
        for n, v in self._saved_jk.items():
            setattr(jk, n, v)
        jops.BASE = self._saved_ops_base
        self._tmp.cleanup()

    # ---------- 数据夹具 ----------
    def add_resume(self, name="测试底稿", markdown=RESUME_MD):
        return jrl.import_bytes("底稿.md", markdown.encode("utf-8"), name)

    def set_raw_photo(self, rid, raw, filename="照片.jpg"):
        return jrl.set_photo(rid, raw, filename)

    def photo_files(self):
        photos = self.base / "profile" / "resume_library" / "photos"
        if not photos.is_dir():
            return []
        return sorted(p.name for p in photos.iterdir() if p.is_file() and not p.is_symlink())

    def tmp_leftovers(self):
        return [p.relative_to(self.root).as_posix() for p in self.root.rglob("*.tmp") if p.is_file()]

    def write_resume(self, rid, name="测试底稿", extra=None):
        """手工写一份简历 JSON（用于不存在/旧数据等测试）。"""
        md = RESUME_MD
        st = {"id": rid, "name": name, "source_filename": "底稿.md", "source_text": md,
              "online_md": md, "structured": jrs.from_markdown(md), "status": "parsed",
              "parse_model": "", "parse_error": "", "created_at": "2026-12-27T00:00:00+08:00",
              "updated_at": "2026-12-27T00:00:00+08:00", "original_file": ""}
        st.update(extra or {})
        jrl._atomic_json(jrl._resume_path(rid), st)
        return st

    # ---------- HTTP ----------
    def start_server(self):
        if self._srv is None:
            from http.server import ThreadingHTTPServer
            srv = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
            srv.daemon_threads = True
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            self._srv = srv
            self.port = srv.server_address[1]
        return self.port

    def http(self, method, path, body=None, token=None, extra_headers=None):
        self.start_server()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        headers = {"Connection": "close"}
        payload = None
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                payload = bytes(body)
                headers["Content-Type"] = "application/octet-stream"
            else:
                payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
                headers["Content-Type"] = "application/json"
        if token:
            headers["X-Jobkit-Token"] = token
        if extra_headers:
            headers.update(extra_headers)
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        ctype = hdrs.get("content-type", "")
        parsed = None
        if "application/json" in ctype:
            try:
                parsed = json.loads(data.decode("utf-8"))
            except Exception:
                parsed = None
        status = resp.status
        conn.close()
        return status, parsed, data, hdrs


class PhotoLibTest(ResumePhotoBase):
    # ---------- 基础 ----------
    def test_new_resume_has_no_photo(self):
        resume = self.add_resume()
        rid = resume["id"]
        self.assertFalse(resume["has_photo"])
        self.assertIsNone(resume["photo"])
        got = jrl.get_resume(rid)
        self.assertFalse(got["has_photo"])
        self.assertIsNone(got["photo"])
        self.assertIsNone(jrl.photo_path(rid))
        self.assertIsNone(jrl.read_photo(rid))
        self.assertIsNone(jrl.active_photo())
        listed = jrl.list_resumes()["resumes"][0]
        self.assertFalse(listed["has_photo"])
        self.assertIsNone(listed["photo"])
        self.assertEqual(self.photo_files(), [])

    def test_set_photo_each_format_metadata_and_file(self):
        resume = self.add_resume()
        rid = resume["id"]
        before = jrl.get_resume(rid)
        for mime, (raw, ext) in IMAGES.items():
            got = jrl.set_photo(rid, raw, "我的 照片." + ext)
            self.assertTrue(got["has_photo"])
            photo = got["photo"]
            self.assertEqual(photo["mime"], mime)
            self.assertEqual(photo["bytes"], len(raw))
            self.assertEqual(photo["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(photo["filename"], "我的 照片." + ext)
            self.assertEqual(photo["url"], "/api/resumes/photo/" + rid)
            self.assertNotIn("token", photo["url"].lower())
            self.assertNotIn("file", photo)
            self.assertTrue(photo["updated_at"])
            # 设置照片不改简历自身的 updated_at
            self.assertEqual(got["updated_at"], before["updated_at"])

            files = self.photo_files()
            self.assertEqual(len(files), 1)
            expected = "%s.%s.%s" % (rid, photo["sha256"][:16], ext)
            self.assertEqual(files[0], expected)
            path = jrl.photo_path(rid)
            self.assertIsNotNone(path)
            self.assertEqual(path, (self.base / "profile" / "resume_library" / "photos" / expected).resolve())
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(jrl.read_photo(rid), (raw, mime))
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

            got2 = jrl.get_resume(rid)
            self.assertTrue(got2["has_photo"])
            self.assertEqual(got2["photo"]["sha256"], photo["sha256"])
            listed = jrl.list_resumes()
            item = [r for r in listed["resumes"] if r["id"] == rid][0]
            self.assertTrue(item["has_photo"])
            self.assertEqual(item["photo"]["mime"], mime)
            self.assertNotIn("online_md", item)

            active = jrl.active_photo()
            self.assertIsNotNone(active)
            self.assertEqual(active["resume_id"], rid)
            self.assertEqual(active["resume_name"], "测试底稿")
            self.assertEqual(active["mime"], mime)
            self.assertEqual(active["bytes"], len(raw))
            self.assertEqual(active["sha256"], photo["sha256"])
            self.assertEqual(active["filename"], "我的 照片." + ext)
            self.assertEqual(active["updated_at"], photo["updated_at"])
            self.assertEqual(active["data_uri"], "data:%s;base64,%s" % (mime, base64.b64encode(raw).decode("ascii")))
            self.assertEqual(self.tmp_leftovers(), [])

    def test_palette_png_with_trns_round_trip(self):
        """P2 审计回归：调色板+tRNS 的照片能真实保存、读取并进入 active_photo。"""
        rid = self.add_resume()["id"]
        raw = _palette_png_bytes()
        got = jrl.set_photo(rid, raw, "调色板头像.png")
        self.assertTrue(got["has_photo"])
        self.assertEqual(got["photo"]["mime"], "image/png")
        self.assertEqual(got["photo"]["bytes"], len(raw))
        self.assertEqual(got["photo"]["filename"], "调色板头像.png")
        self.assertEqual(jrl.read_photo(rid), (raw, "image/png"))
        self.assertEqual(jrl.photo_path(rid).read_bytes(), raw)
        active = jrl.active_photo()
        self.assertEqual(active["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(active["mime"], "image/png")
        self.assertEqual(base64.b64decode(active["data_uri"].split(",", 1)[1]), raw)
        self.assertEqual(self.tmp_leftovers(), [])

    def test_photo_survives_save_and_save_survives_photo(self):
        resume = self.add_resume()
        rid = resume["id"]
        jrl.set_photo(rid, IMG_JPEG, "头像.jpg")
        struct = jrs.from_markdown(RESUME_MD + "\n- 新增一条保存内容用于测试。\n")
        saved = jrl.save_resume(rid, name="改名后的底稿", structured=struct)
        self.assertEqual(saved["name"], "改名后的底稿")
        self.assertTrue(saved["has_photo"])
        self.assertEqual(saved["photo"]["mime"], "image/jpeg")
        self.assertIsNotNone(jrl.photo_path(rid))
        # 反过来：保存后换照片，不丢保存内容
        jrl.set_photo(rid, IMG_PNG, "新头像.png")
        again = jrl.get_resume(rid)
        self.assertEqual(again["name"], "改名后的底稿")
        self.assertIn("新增一条保存内容", again["online_md"])
        self.assertEqual(again["photo"]["mime"], "image/png")

    def test_photo_filename_sanitization_and_default(self):
        resume = self.add_resume()
        rid = resume["id"]
        got = jrl.set_photo(rid, IMG_JPEG, "../../evil/../照片 1.jpg")
        self.assertEqual(got["photo"]["filename"], "照片 1.jpg")
        # 没有提供文件名时给中文默认名
        got = jrl.set_photo(rid, IMG_PNG, "")
        self.assertEqual(got["photo"]["filename"], "照片.png")
        # 超长文件名被截断但仍保留扩展名
        got = jrl.set_photo(rid, IMG_WEBP, "长" * 300 + ".webp")
        self.assertLessEqual(len(got["photo"]["filename"]), 120)
        self.assertTrue(got["photo"]["filename"].endswith(".webp"))
        self.assertEqual(len(self.photo_files()), 1)
        self.assertEqual(self.tmp_leftovers(), [])

    # ---------- 替换 / 移除 / 删除 ----------
    def test_replace_photo_cleans_old_file(self):
        rid = self.add_resume()["id"]
        jrl.set_photo(rid, IMG_JPEG, "旧.jpg")
        old = self.photo_files()
        jrl.set_photo(rid, IMG_PNG, "新.png")
        files = self.photo_files()
        self.assertEqual(len(files), 1)
        self.assertNotEqual(files, old)
        self.assertTrue(files[0].endswith(".png"))
        self.assertEqual(jrl.get_resume(rid)["photo"]["filename"], "新.png")
        self.assertEqual(jrl.active_photo()["mime"], "image/png")

    def test_replace_with_same_bytes_updates_metadata_only(self):
        rid = self.add_resume()["id"]
        jrl.set_photo(rid, IMG_JPEG, "一.jpg")
        first = self.photo_files()
        got = jrl.set_photo(rid, IMG_JPEG, "二.jpg")
        self.assertEqual(self.photo_files(), first)
        self.assertEqual(got["photo"]["filename"], "二.jpg")
        self.assertTrue(got["has_photo"])

    def test_remove_photo_is_idempotent_and_cleans_files(self):
        resume = self.add_resume()
        rid = resume["id"]
        before = resume["updated_at"]
        jrl.set_photo(rid, IMG_JPEG, "头像.jpg")
        got = jrl.remove_photo(rid)
        self.assertFalse(got["has_photo"])
        self.assertIsNone(got["photo"])
        self.assertEqual(got["updated_at"], before)
        self.assertNotIn("photo", jrl._load_raw(rid))
        self.assertEqual(self.photo_files(), [])
        self.assertIsNone(jrl.active_photo())
        self.assertIsNone(jrl.photo_path(rid))
        self.assertIsNone(jrl.read_photo(rid))
        # 幂等
        again = jrl.remove_photo(rid)
        self.assertFalse(again["has_photo"])
        self.assertNotIn("photo", jrl._load_raw(rid))

    def test_delete_resume_removes_only_its_photo_files(self):
        r1 = self.add_resume("第一份")
        r2 = self.add_resume("第二份")  # 最新导入 → active
        rid1, rid2 = r1["id"], r2["id"]
        jrl.set_photo(rid1, IMG_JPEG, "一.jpg")
        jrl.set_photo(rid2, IMG_PNG, "二.png")
        self.assertEqual(len(self.photo_files()), 2)
        lib = jrl.delete_resume(rid1)
        ids = [r["id"] for r in lib["resumes"]]
        self.assertNotIn(rid1, ids)
        self.assertIn(rid2, ids)
        left = self.photo_files()
        self.assertEqual(len(left), 1)
        self.assertTrue(left[0].startswith(rid2 + "."))
        self.assertFalse(jrl._resume_path(rid1).exists())
        self.assertIsNone(jrl.photo_path(rid1))
        self.assertTrue(jrl.get_resume(rid2)["has_photo"])
        self.assertEqual(jrl.active_photo()["resume_id"], rid2)
        # 删除当前 active 的第二份 → 照片也应清理
        jrl.delete_resume(rid2)
        self.assertEqual(self.photo_files(), [])
        self.assertIsNone(jrl.active_photo())
        self.assertEqual(self.tmp_leftovers(), [])

    # ---------- 损坏 / 篡改 / 路径 ----------
    def test_missing_or_corrupted_file_is_treated_as_no_photo(self):
        rid = self.add_resume()["id"]
        jrl.set_photo(rid, IMG_PNG, "头像.png")
        stored = jrl.photo_path(rid)
        # 1) 文件被删
        stored.unlink()
        self.assertFalse(jrl.get_resume(rid)["has_photo"])
        self.assertIsNone(jrl.photo_path(rid))
        self.assertIsNone(jrl.active_photo())
        # 2) 文件内容被破坏（大小/哈希不符）
        jrl.set_photo(rid, IMG_PNG, "头像.png")
        stored = jrl.photo_path(rid)
        stored.write_bytes(IMG_PNG + b"x")
        self.assertFalse(jrl.get_resume(rid)["has_photo"])
        self.assertIsNone(jrl.read_photo(rid))
        # 3) 元数据 sha 被改
        jrl.set_photo(rid, IMG_PNG, "头像.png")
        st = jrl._load_raw(rid)
        st["photo"]["sha256"] = "0" * 64
        jrl._atomic_json(jrl._resume_path(rid), st)
        self.assertFalse(jrl.get_resume(rid)["has_photo"])
        # 4) 重新上传可恢复
        got = jrl.set_photo(rid, IMG_WEBP, "恢复.webp")
        self.assertTrue(got["has_photo"])
        self.assertEqual(got["photo"]["mime"], "image/webp")

    def test_tampered_metadata_cannot_escape_photos_dir(self):
        rid = self.add_resume()["id"]
        raw = IMG_JPEG
        sha = hashlib.sha256(raw).hexdigest()
        # 目录外放一份同名/同内容文件
        outside = self.base / "profile" / "outside.jpg"
        outside.write_bytes(raw)
        photos = self.base / "profile" / "resume_library" / "photos"
        photos.mkdir(parents=True, exist_ok=True)
        # 通过符号链接逃逸：photos 内的链接指向目录外文件
        link = photos / (rid + ".link.jpg")
        try:
            link.symlink_to(outside)
            symlink_ok = True
        except (OSError, NotImplementedError):
            symlink_ok = False
        st = jrl._load_raw(rid)
        base_meta = {"mime": "image/jpeg", "bytes": len(raw), "sha256": sha,
                     "filename": "x.jpg", "updated_at": "t"}
        for fname in ("../outside.jpg", "../../outside.jpg", "sub/x.jpg", "", "a/b/../../outside.jpg",
                      rid + ".x/../../outside.jpg"):
            meta = dict(base_meta, file=fname)
            st["photo"] = meta
            jrl._atomic_json(jrl._resume_path(rid), st)
            self.assertFalse(jrl.get_resume(rid)["has_photo"], fname)
            self.assertIsNone(jrl.photo_path(rid), fname)
            self.assertIsNone(jrl.active_photo(), fname)
        if symlink_ok:
            st["photo"] = dict(base_meta, file=link.name)
            jrl._atomic_json(jrl._resume_path(rid), st)
            self.assertFalse(jrl.get_resume(rid)["has_photo"], "symlink")
            self.assertIsNone(jrl.photo_path(rid), "symlink")
        # 直接检查内部路径解析
        self.assertIsNone(jrl._stored_photo_path("../outside.jpg"))
        self.assertIsNone(jrl._stored_photo_path(""))
        self.assertIsNone(jrl._stored_photo_path("."))
        self.assertIsNone(jrl._stored_photo_path("a/b.jpg"))

    def test_invalid_rids_are_rejected(self):
        rid = self.add_resume()["id"]
        jrl.set_photo(rid, IMG_JPEG, "a.jpg")
        for bad in ("../x", "res-../x", "a/b", "a b", "res-..x"):
            with self.assertRaises(ValueError):
                jrl.set_photo(bad, IMG_JPEG, "a.jpg")
            with self.assertRaises(ValueError):
                jrl.remove_photo(bad)
            with self.assertRaises(ValueError):
                jrl.photo_path(bad)
            with self.assertRaises(ValueError):
                jrl.read_photo(bad)
            with self.assertRaises(ValueError):
                jrl.get_resume(bad)
        # 合法格式但不存在的编号：不抛错，返回空
        self.assertIsNone(jrl.photo_path("res-261227-000000-nope"))
        self.assertIsNone(jrl.read_photo("res-261227-000000-nope"))
        with self.assertRaises(jrl.ResumeLibError) as cm:
            jrl.set_photo("res-261227-000000-nope", IMG_JPEG, "a.jpg")
        self.assertEqual(cm.exception.status, 404)

    # ---------- 失败原子性 ----------
    def test_json_write_failure_keeps_old_photo_and_removes_new_file(self):
        rid = self.add_resume()["id"]
        jrl.set_photo(rid, IMG_JPEG, "旧.jpg")
        old_files = self.photo_files()
        old_resume = jrl.get_resume(rid)
        with mock.patch.object(jrl, "_atomic_json", side_effect=OSError("disk full")):
            with self.assertRaises(jrl.ResumeLibError) as cm:
                jrl.set_photo(rid, IMG_PNG, "新.png")
            self.assertEqual(cm.exception.status, 500)
            self.assertNotIn("disk full", str(cm.exception))
        self.assertEqual(self.photo_files(), old_files)
        got = jrl.get_resume(rid)
        self.assertTrue(got["has_photo"])
        self.assertEqual(got["photo"]["sha256"], old_resume["photo"]["sha256"])
        self.assertEqual(got["photo"]["mime"], "image/jpeg")
        self.assertEqual(self.tmp_leftovers(), [])

    def test_photo_file_write_failure_keeps_old_photo(self):
        rid = self.add_resume()["id"]
        jrl.set_photo(rid, IMG_JPEG, "旧.jpg")
        old_files = self.photo_files()
        with mock.patch.object(jrl, "_atomic_replace", side_effect=OSError("no space")):
            with self.assertRaises(jrl.ResumeLibError) as cm:
                jrl.set_photo(rid, IMG_PNG, "新.png")
            self.assertEqual(cm.exception.status, 500)
        self.assertEqual(self.photo_files(), old_files)
        got = jrl.get_resume(rid)
        self.assertTrue(got["has_photo"])
        self.assertEqual(got["photo"]["mime"], "image/jpeg")
        self.assertEqual(self.tmp_leftovers(), [])

    def test_atomic_json_helper_keeps_old_content_on_failure(self):
        path = self.root / "x.json"
        jrl._atomic_json(path, {"v": 1})
        with mock.patch("jobkit_resume_lib.os.replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                jrl._atomic_json(path, {"v": 2})
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"v": 1})
        self.assertEqual([p.name for p in self.root.glob("x.json*") if p.name != "x.json"], [])

    def test_failed_parse_still_records_error_and_keeps_photo(self):
        rid = self.add_resume()["id"]
        jrl.set_photo(rid, IMG_JPEG, "头像.jpg")

        def boom(src, fname):
            jrl.set_photo(rid, IMG_PNG, "期间换的.png")  # AI 调用期间用户换了照片
            raise RuntimeError("AI 超时")

        with mock.patch.object(ja, "parse_resume_text", side_effect=boom):
            with self.assertRaises(RuntimeError):
                jrl.parse_resume(rid)
        got = jrl.get_resume(rid)
        self.assertEqual(got["parse_error"], "AI 超时")
        self.assertTrue(got["has_photo"])
        self.assertEqual(got["photo"]["mime"], "image/png")

    def test_parse_reloads_latest_so_photo_set_during_ai_is_not_lost(self):
        rid = self.add_resume()["id"]
        jrl.set_photo(rid, IMG_JPEG, "旧.jpg")
        new_struct = jrs.from_markdown(RESUME_MD + "\n- 新增：AI 拆分出的条目。\n")

        def fake_parse(src, fname):
            # 模拟 AI 调用期间（不持锁）用户并发换了照片
            jrl.set_photo(rid, IMG_WEBP, "期间换的.webp")
            return {"structured": new_struct, "model": "fake-model", "latency_ms": 3, "usage": {}}

        with mock.patch.object(ja, "parse_resume_text", side_effect=fake_parse):
            detail, info = jrl.parse_resume(rid)
        self.assertTrue(detail["has_photo"])
        self.assertEqual(detail["photo"]["mime"], "image/webp")
        self.assertIn("AI 拆分出的条目", detail["online_md"])
        self.assertEqual(detail["parse_model"], "fake-model")
        self.assertEqual(info["model"], "fake-model")

    # ---------- 只读 / 回退 ----------
    def test_active_photo_is_strictly_read_only_when_nothing_exists(self):
        before = _snapshot(self.root)
        self.assertIsNone(jrl.active_photo())
        self.assertEqual(_snapshot(self.root), before)

    def test_active_photo_is_read_only_and_falls_back_to_newest(self):
        r1 = self.add_resume("旧底稿")
        r2 = self.add_resume("新底稿")  # active
        rid1, rid2 = r1["id"], r2["id"]
        jrl.set_photo(rid1, IMG_PNG, "一.png")
        jrl.set_photo(rid2, IMG_JPEG, "二.jpg")
        # 让 r1 的 JSON mtime 更新，只是校验“回退按 mtime 选最新”，然后删 index
        os.utime(jrl._resume_path(rid2), (time.time() - 50, time.time() - 50))
        jrl.INDEX.unlink()
        before = _snapshot(self.root)
        active = jrl.active_photo()
        self.assertEqual(_snapshot(self.root), before)  # 不修 index、不写任何文件
        self.assertIsNotNone(active)
        self.assertEqual(active["resume_id"], rid1)
        self.assertEqual(active["mime"], "image/png")

    def test_active_photo_strict_none_for_corrupt_or_oversize(self):
        rid = self.add_resume()["id"]
        jrl.set_photo(rid, IMG_JPEG, "头像.jpg")
        stored = jrl.photo_path(rid)
        # 把文件篡改成非图片（sha 已不匹配）
        stored.write_bytes(b"not image")
        self.assertIsNone(jrl.active_photo())
        # 元数据声明的尺寸超过 5MB
        st = jrl._load_raw(rid)
        st["photo"]["bytes"] = MAX + 1
        jrl._atomic_json(jrl._resume_path(rid), st)
        self.assertIsNone(jrl.active_photo())
        self.assertFalse(jrl.get_resume(rid)["has_photo"])

    # ---------- 并发 ----------
    def test_concurrent_set_photo_and_save_keep_consistent_state(self):
        rid = self.add_resume()["id"]
        errors = []
        saved_struct = jrs.from_markdown(RESUME_MD + "\n- 并发保存的新条目。\n")
        stop = threading.Barrier(4)

        def photo_worker(key):
            try:
                stop.wait(timeout=5)
                for i in range(6):
                    # 三个线程分别反复上传三种格式
                    mime = key
                    data = IMAGES[mime][0]
                    jrl.set_photo(rid, data, "%s-%d.%s" % (key, i, IMAGES[mime][1]))
            except Exception as exc:  # pragma: no cover - 失败时打印
                errors.append(repr(exc))

        def save_worker():
            try:
                stop.wait(timeout=5)
                for i in range(6):
                    jrl.save_resume(rid, name="并发底稿", structured=saved_struct)
            except Exception as exc:  # pragma: no cover
                errors.append(repr(exc))

        threads = [threading.Thread(target=photo_worker, args=(m,)) for m in IMAGES] + \
                  [threading.Thread(target=save_worker)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(errors, [])
        got = jrl.get_resume(rid)
        self.assertTrue(got["has_photo"])
        self.assertIn(got["photo"]["mime"], IMAGES)
        self.assertIn("并发保存的新条目", got["online_md"])
        self.assertEqual(len(self.photo_files()), 1)
        active = jrl.active_photo()
        self.assertEqual(active["sha256"], got["photo"]["sha256"])
        self.assertEqual(self.tmp_leftovers(), [])

    def test_two_resumes_photos_do_not_interfere(self):
        r1 = self.add_resume("一")
        r2 = self.add_resume("二")
        rid1, rid2 = r1["id"], r2["id"]
        jrl.set_photo(rid1, IMG_JPEG, "一.jpg")
        jrl.set_photo(rid2, IMG_PNG, "二.png")
        self.assertEqual(len(self.photo_files()), 2)
        jrl.set_photo(rid1, IMG_WEBP, "一改.webp")
        self.assertEqual(len(self.photo_files()), 2)
        self.assertEqual(jrl.get_resume(rid1)["photo"]["mime"], "image/webp")
        self.assertEqual(jrl.get_resume(rid2)["photo"]["mime"], "image/png")
        self.assertTrue(all(f.startswith(rid1 + ".") or f.startswith(rid2 + ".") for f in self.photo_files()))

    def test_backup_contains_photo_file(self):
        rid = self.add_resume()["id"]
        jrl.set_photo(rid, IMG_JPEG, "头像.jpg")
        data = jops.export_backup_zip(base=self.base)
        import zipfile
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
            photo_names = [n for n in names if "/resume_library/photos/" in n]
            self.assertEqual(len(photo_names), 1)
            self.assertTrue(photo_names[0].endswith(self.photo_files()[0]))
            self.assertFalse(any(n.endswith(".tmp") for n in names))
            self.assertEqual(zf.read(photo_names[0]), IMG_JPEG)

    def test_new_resume_import_cleans_original_on_json_failure(self):
        with mock.patch.object(jrl, "_atomic_json", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                jrl.import_bytes("底稿.md", RESUME_MD.encode("utf-8"), "失败")
        originals = list((self.base / "profile" / "resume_library" / "originals").glob("*"))
        self.assertEqual(originals, [])
        self.assertEqual(self.tmp_leftovers(), [])


class PhotoHTTPTest(ResumePhotoBase):
    def _url(self, rid, token=None, extra=""):
        q = []
        if token is not None:
            q.append("t=" + token)
        if extra:
            q.append(extra)
        return "/api/resumes/photo/" + rid + (("?" + "&".join(q)) if q else "")

    def _set_photo(self, rid, raw=None, filename="照片.jpg"):
        return jrl.set_photo(rid, raw or IMG_JPEG, filename)

    def test_get_photo_requires_token_before_existence(self):
        rid = self.add_resume()["id"]
        self._set_photo(rid)
        cases = [
            self._url(rid),  # 缺 token
            self._url(rid, "wrong-token"),
            self._url("res-261227-000000-nope"),  # 不存在的编号，不认证不得探测
            self._url("res-261227-000000-nope", "wrong-token"),
            "/api/resumes/photo/..%2F..%2Fetc",  # 非法路径同样先 403
        ]
        for path in cases:
            status, data, raw, hdrs = self.http("GET", path)
            self.assertEqual(status, 403, path)
            self.assertIn("application/json", hdrs.get("content-type", ""))
            self.assertIsInstance(data, dict)
            self.assertFalse(data.get("ok"))
            self.assertNotIn(rid.encode(), raw)
            self.assertNotIn(b"\xff\xd8\xff", raw)

    def test_get_photo_returns_bytes_with_correct_mime_and_headers(self):
        rid = self.add_resume()["id"]
        for mime, (raw, ext) in IMAGES.items():
            self._set_photo(rid, raw, "头像." + ext)
            # 查询串令牌
            status, data, body, hdrs = self.http("GET", self._url(rid, self.token))
            self.assertEqual(status, 200, mime)
            self.assertEqual(body, raw)
            self.assertEqual(hdrs.get("content-type"), mime)
            self.assertEqual(hdrs.get("content-length"), str(len(raw)))
            self.assertEqual(hdrs.get("cache-control"), "no-store")
            self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
            self.assertEqual(hdrs.get("referrer-policy"), "no-referrer")
            # 请求头令牌
            status, data, body, hdrs = self.http("GET", self._url(rid), token=self.token)
            self.assertEqual(status, 200)
            self.assertEqual(body, raw)
            self.assertEqual(hdrs.get("content-type"), mime)

    def test_get_photo_404_cases_do_not_leak_paths(self):
        rid = self.add_resume()["id"]
        status, data, raw, hdrs = self.http("GET", self._url(rid, self.token))
        self.assertEqual(status, 404)
        self.assertIn("application/json", hdrs.get("content-type", ""))
        self.assertFalse(data["ok"])
        # 不存在的简历
        status, data, raw, hdrs = self.http("GET", self._url("res-261227-000000-nope", self.token))
        self.assertEqual(status, 404)
        self.assertFalse(data["ok"])
        # 非法编号
        status, data, raw, hdrs = self.http("GET", self._url("..%2F..%2Fetc", self.token))
        self.assertEqual(status, 404)
        self.assertFalse(data["ok"])
        # 照片文件损坏
        self._set_photo(rid)
        jrl.photo_path(rid).write_bytes(b"corrupted")
        status, data, raw, hdrs = self.http("GET", self._url(rid, self.token))
        self.assertEqual(status, 404)
        text = raw.decode("utf-8")
        self.assertNotIn(str(self.base), text)
        self.assertNotIn("resume_library", text)
        self.assertNotIn("Traceback", text)

    def test_post_photo_requires_token(self):
        rid = self.add_resume()["id"]
        cases = [
            "/api/resumes/photo?id=" + rid,
            "/api/resumes/photo?id=" + rid + "&t=wrong-token",
        ]
        for path in cases:
            status, data, raw, hdrs = self.http("POST", path, body=IMG_JPEG)
            self.assertEqual(status, 403, path)
            self.assertFalse(data["ok"])
        self.assertEqual(self.photo_files(), [])
        self.assertFalse(jrl.get_resume(rid)["has_photo"])

    def test_post_photo_raw_body_with_query_token(self):
        rid = self.add_resume()["id"]
        path = "/api/resumes/photo?id=%s&t=%s&filename=%s" % (
            rid, self.token, urllib.parse.quote("头像 1.png"))
        status, data, raw, hdrs = self.http("POST", path, body=IMG_PNG)
        self.assertEqual(status, 200, raw[:300])
        self.assertTrue(data["ok"])
        photo = data["resume"]["photo"]
        self.assertTrue(data["resume"]["has_photo"])
        self.assertEqual(photo["mime"], "image/png")
        self.assertEqual(photo["bytes"], len(IMG_PNG))
        self.assertEqual(photo["sha256"], hashlib.sha256(IMG_PNG).hexdigest())
        self.assertEqual(photo["filename"], "头像 1.png")
        self.assertEqual(photo["url"], "/api/resumes/photo/" + rid)
        self.assertEqual([r["id"] for r in data["library"]["resumes"]], [rid])
        self.assertTrue(data["library"]["resumes"][0]["has_photo"])
        self.assertEqual(len(self.photo_files()), 1)
        # 明文响应里没有本机路径/文件名/令牌
        text = raw.decode("utf-8")
        self.assertNotIn(self.token, text)
        self.assertNotIn(str(self.base), text)
        self.assertNotIn("resume_library", text)
        # GET 拿回同样字节
        status, data2, body, hdrs = self.http("GET", self._url(rid, self.token))
        self.assertEqual(status, 200)
        self.assertEqual(body, IMG_PNG)
        self.assertEqual(hdrs.get("content-type"), "image/png")

    def test_post_photo_header_token_and_default_filename(self):
        rid = self.add_resume()["id"]
        status, data, raw, hdrs = self.http("POST", "/api/resumes/photo?id=" + rid,
                                           body=IMG_WEBP, token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(data["resume"]["photo"]["mime"], "image/webp")
        self.assertEqual(data["resume"]["photo"]["filename"], "照片.webp")

    def test_post_palette_png_with_trns_over_http(self):
        """P2 审计回归：调色板+tRNS PNG 走完整 HTTP 上传并能 GET 回原字节。"""
        rid = self.add_resume()["id"]
        palette_png = _palette_png_bytes()
        path = "/api/resumes/photo?id=%s&t=%s&filename=%s" % (
            rid, self.token, urllib.parse.quote("调色板头像.png"))
        status, data, raw, hdrs = self.http("POST", path, body=palette_png)
        self.assertEqual(status, 200, raw[:300])
        self.assertTrue(data["ok"])
        self.assertTrue(data["resume"]["has_photo"])
        self.assertEqual(data["resume"]["photo"]["mime"], "image/png")
        self.assertEqual(data["resume"]["photo"]["bytes"], len(palette_png))
        self.assertEqual(data["resume"]["photo"]["sha256"], hashlib.sha256(palette_png).hexdigest())
        self.assertEqual(data["resume"]["photo"]["filename"], "调色板头像.png")
        status, data2, body, hdrs = self.http("GET", self._url(rid, self.token))
        self.assertEqual(status, 200)
        self.assertEqual(body, palette_png)
        self.assertEqual(hdrs.get("content-type"), "image/png")
        self.assertEqual(self.tmp_leftovers(), [])

    def test_post_photo_rejects_bad_payloads_and_keeps_old_photo(self):
        rid = self.add_resume()["id"]
        self._set_photo(rid, IMG_JPEG, "旧.jpg")
        old = jrl.get_resume(rid)["photo"]["sha256"]
        url = "/api/resumes/photo?id=" + rid + "&t=" + self.token
        # 伪装成图片的 GIF / 文本 / SVG
        for bad in (b"GIF89a" + b"\x00" * 50, b"<svg></svg>", b"hello"):
            status, data, raw, hdrs = self.http("POST", url, body=bad)
            self.assertEqual(status, 400, bad[:10])
            self.assertFalse(data["ok"])
            self.assertIn("只支持 JPEG、PNG 或 WebP 格式的照片", data["error"])
        # 截断的 PNG
        status, data, raw, hdrs = self.http("POST", url, body=IMG_PNG[:-6])
        self.assertEqual(status, 400)
        self.assertIn("损坏", data["error"])
        # 空 body
        status, data, raw, hdrs = self.http("POST", url, body=b"")
        self.assertEqual(status, 400)
        self.assertIn("没有收到照片", data["error"])
        # 缺 id
        status, data, raw, hdrs = self.http("POST", "/api/resumes/photo?t=" + self.token, body=IMG_JPEG)
        self.assertEqual(status, 400)
        self.assertIn("缺少简历编号", data["error"])
        # 简历不存在
        status, data, raw, hdrs = self.http(
            "POST", "/api/resumes/photo?id=res-261227-000000-nope&t=" + self.token, body=IMG_JPEG)
        self.assertEqual(status, 404)
        self.assertFalse(data["ok"])
        # 非法编号
        status, data, raw, hdrs = self.http(
            "POST", "/api/resumes/photo?id=..%2F..%2Fx&t=" + self.token, body=IMG_JPEG)
        self.assertEqual(status, 400)
        # 旧照片始终还在
        got = jrl.get_resume(rid)
        self.assertTrue(got["has_photo"])
        self.assertEqual(got["photo"]["sha256"], old)
        self.assertEqual(self.photo_files(), ["%s.%s.jpg" % (rid, old[:16])])
        for path in (str(self.base), "resume_library", "Traceback"):
            self.assertNotIn(path, raw.decode("utf-8", "replace"))

    def test_post_photo_oversize_413_without_reading_body(self):
        rid = self.add_resume()["id"]
        self.start_server()
        s = socket.create_connection(("127.0.0.1", self.port), timeout=15)
        try:
            req = ("POST /api/resumes/photo?id=%s&t=%s HTTP/1.0\r\n"
                   "Host: 127.0.0.1:%d\r\nX-Jobkit-Token: %s\r\n"
                   "Content-Type: application/octet-stream\r\nContent-Length: %d\r\n\r\n") % (
                rid, self.token, self.port, self.token, MAX + 1)
            s.sendall(req.encode("ascii"))
            chunks = []
            while True:
                part = s.recv(65536)
                if not part:
                    break
                chunks.append(part)
        finally:
            s.close()
        resp = b"".join(chunks)
        head, _, body = resp.partition(b"\r\n\r\n")
        self.assertIn(b" 413 ", head.split(b"\r\n")[0])
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["error"], "照片太大，最多 5MB")
        self.assertEqual(self.photo_files(), [])
        self.assertFalse(jrl.get_resume(rid)["has_photo"])
        # 正常 http.client 把 5MB+1 全部发完，也应稳定拿到 413（而不是 BrokenPipe）
        big = _pad_png_to(IMG_PNG, MAX + 1)
        status, data, raw, hdrs = self.http(
            "POST", "/api/resumes/photo?id=" + rid + "&t=" + self.token, body=big)
        self.assertEqual(status, 413, raw[:200])
        self.assertEqual(data["error"], "照片太大，最多 5MB")
        self.assertEqual(self.photo_files(), [])
        self.assertFalse(jrl.get_resume(rid)["has_photo"])

    def test_post_photo_exact_5mb_boundary_accepted(self):
        rid = self.add_resume()["id"]
        exact = _pad_png_to(IMG_PNG, MAX)
        status, data, raw, hdrs = self.http(
            "POST", "/api/resumes/photo?id=" + rid + "&t=" + self.token, body=exact)
        self.assertEqual(status, 200, raw[:300])
        self.assertTrue(data["resume"]["has_photo"])
        self.assertEqual(data["resume"]["photo"]["bytes"], MAX)
        self.assertEqual(len(self.photo_files()), 1)
        status, data2, body, hdrs = self.http("GET", self._url(rid, self.token))
        self.assertEqual(status, 200)
        self.assertEqual(len(body), MAX)
        self.assertEqual(body, exact)

    def test_post_photo_remove_json(self):
        rid = self.add_resume()["id"]
        self._set_photo(rid, IMG_JPEG, "头像.jpg")
        # 无令牌 / 错令牌
        status, data, raw, hdrs = self.http("POST", "/api/resumes/photo-remove", body={"id": rid})
        self.assertEqual(status, 403)
        self.assertTrue(jrl.get_resume(rid)["has_photo"])
        # 正确令牌：X-Jobkit-Token
        status, data, raw, hdrs = self.http("POST", "/api/resumes/photo-remove",
                                           body={"id": rid}, token=self.token)
        self.assertEqual(status, 200, raw[:300])
        self.assertTrue(data["ok"])
        self.assertFalse(data["resume"]["has_photo"])
        self.assertIsNone(data["resume"]["photo"])
        self.assertFalse(data["library"]["resumes"][0]["has_photo"])
        self.assertEqual(self.photo_files(), [])
        self.assertIsNone(jrl.active_photo())
        # GET 已 404
        status, data, raw, hdrs = self.http("GET", self._url(rid, self.token))
        self.assertEqual(status, 404)
        # 再次移除（幂等）+ 令牌放在 JSON body 里
        status, data, raw, hdrs = self.http("POST", "/api/resumes/photo-remove",
                                           body={"id": rid, "token": self.token})
        self.assertEqual(status, 200)
        self.assertFalse(data["resume"]["has_photo"])
        # 非法 JSON
        status, data, raw, hdrs = self.http("POST", "/api/resumes/photo-remove",
                                           body=b"{not json", token=self.token)
        self.assertEqual(status, 400)
        # 不存在的简历
        status, data, raw, hdrs = self.http("POST", "/api/resumes/photo-remove",
                                           body={"id": "res-261227-000000-nope"}, token=self.token)
        self.assertEqual(status, 404)
        self.assertFalse(data["ok"])

    def test_resume_list_and_detail_photo_metadata_without_paths_or_tokens(self):
        rid = self.add_resume()["id"]
        self._set_photo(rid, IMG_PNG, "头像.png")
        status, data, raw, hdrs = self.http("GET", "/api/resumes")
        self.assertEqual(status, 200)
        item = data["resumes"][0]
        self.assertTrue(item["has_photo"])
        self.assertEqual(item["photo"]["mime"], "image/png")
        self.assertEqual(item["photo"]["url"], "/api/resumes/photo/" + rid)
        status, data, raw, hdrs = self.http("GET", "/api/resumes/" + rid)
        self.assertEqual(status, 200)
        self.assertTrue(data["resume"]["has_photo"])
        self.assertEqual(data["resume"]["photo"]["sha256"], hashlib.sha256(IMG_PNG).hexdigest())
        text = raw.decode("utf-8")
        for secret in (self.token, str(self.base), "resume_library", "photos/"):
            self.assertNotIn(secret, text)
        # photo["url"] 没带令牌；自己加 ?t= 能取到
        photo_url = data["resume"]["photo"]["url"]
        status, d2, body, hdrs = self.http("GET", photo_url + "?t=" + self.token)
        self.assertEqual(status, 200)
        self.assertEqual(body, IMG_PNG)

    def test_log_message_redacts_tokens(self):
        buf = io.StringIO()
        with mock.patch("sys.stderr", buf):
            jk.Handler.log_message(object(), '"GET %s HTTP/1.1" 200 -',
                                   "/api/resumes/photo/res-x?t=SECRET-TOKEN-123&x=1")
            jk.Handler.log_message(object(), '"GET %s HTTP/1.1" 200 -',
                                   "/api/resumes/photo/res-x?token=SECRET-TOKEN-456")
            jk.Handler.log_message(object(), '"GET %s HTTP/1.1" 200 -', "/api/resumes?normal=1")
        out = buf.getvalue()
        self.assertNotIn("SECRET-TOKEN-123", out)
        self.assertNotIn("SECRET-TOKEN-456", out)
        self.assertIn("t=***", out)
        self.assertIn("token=***", out)
        self.assertIn("normal=1", out)

    def test_get_photo_with_encoded_rid_and_missing_token(self):
        rid = self.add_resume()["id"]
        self._set_photo(rid)
        # 百分号编码过的合法 rid 仍能解析
        status, data, body, hdrs = self.http(
            "GET", "/api/resumes/photo/" + rid.replace("-", "%2D") + "?t=" + self.token)
        self.assertEqual(status, 200)
        self.assertEqual(body, IMG_JPEG)


if __name__ == "__main__":
    unittest.main(verbosity=2)
