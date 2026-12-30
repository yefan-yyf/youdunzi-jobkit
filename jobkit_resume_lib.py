"""求职工作台 · 多份在线简历库（本地 JSON，无第三方依赖）。

- 原始上传文件放 profile/resume_library/originals/
- 每份简历一份 profile/resume_library/res-*.json
- index.json 记录 active_id（当前在线简历）
- 当前在线简历的正文同步写到 profile/主简历.md，兼容旧的资料路径

所有数据都只在本地；这里不调用模型。AI 拆分在 jobkit_ai.parse_resume_text()。
"""
from __future__ import annotations

import base64
import datetime as dt
import functools
import hashlib
import json
import os
import secrets
import shutil
import struct
import threading
import urllib.parse
import zlib
from pathlib import Path

import jobkit_resume_io as jrio
import jobkit_resume_struct as jrs

BASE = Path(__file__).resolve().parent
PROFILE = BASE / "profile"
LIB = PROFILE / "resume_library"
ORIGINALS = LIB / "originals"
INDEX = LIB / "index.json"
LEGACY_MAIN = PROFILE / "主简历.md"
PHOTOS = LIB / "photos"
_DEFAULT_PHOTOS = PHOTOS

MAX_NAME = 80
MAX_MD = 200_000
MAX_PHOTO_BYTES = 5 * 1024 * 1024
PLACEHOLDER_TEXT = "<!-- PLACEHOLDER: 当前没有在线简历。请到「简历库」上传一份。 -->\n"

_PHOTO_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
_PHOTO_FILE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
_MAX_PHOTO_DIM = 30000
_MAX_PHOTO_PIXELS = 60_000_000
_MAX_PHOTO_RAW = 256 * 1024 * 1024
_HEX = frozenset("0123456789abcdef")
_LOCK = threading.RLock()


class ResumeLibError(ValueError):
    """可以直接给用户看的错误。"""

    def __init__(self, message: str = "", status: int = 400):
        super().__init__(message)
        self.status = status


def _locked(fn):
    """模块内读写串行化（RLock 可重入），避免并发写互相覆盖或读到半状态。"""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with _LOCK:
            return fn(*args, **kwargs)

    return wrapper


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _ensure() -> None:
    ORIGINALS.mkdir(parents=True, exist_ok=True)


def _atomic_replace(path: Path, data: bytes) -> None:
    """唯一临时名 + fsync + os.replace，失败清理临时文件、不破坏旧文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.{secrets.token_hex(4)}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _atomic_text(path: Path, text: str) -> None:
    _atomic_replace(path, text.encode("utf-8"))


def _atomic_json(path: Path, obj) -> None:
    _atomic_replace(path, json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8"))


def _clean_text(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.rstrip() for ln in text.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines).strip()


def _read_index() -> dict:
    _ensure()
    try:
        got = json.loads(INDEX.read_text(encoding="utf-8"))
        if isinstance(got, dict):
            return got
    except Exception:
        pass
    return {"active_id": ""}


def _resume_path(rid: str) -> Path:
    if not rid or not isinstance(rid, str) or not rid.replace("-", "").isalnum() or "/" in rid or "\\" in rid:
        raise ResumeLibError("简历编号不合法")
    return LIB / ("res-" + rid.split("res-", 1)[-1] + ".json")


def _new_id() -> str:
    _ensure()
    for _ in range(20):
        rid = "res-" + dt.datetime.now().strftime("%y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
        if not _resume_path(rid).exists():
            return rid
    raise ResumeLibError("暂时无法生成简历编号，请重试")


def _load_raw(rid: str) -> dict:
    path = _resume_path(rid)
    try:
        st = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ResumeLibError("找不到这份在线简历", status=404)
    except Exception:
        raise ResumeLibError("这份在线简历的数据读取失败")
    if not isinstance(st, dict) or not st.get("id"):
        raise ResumeLibError("这份在线简历的数据损坏了")
    return st


def _files() -> list[Path]:
    _ensure()
    return sorted(
        (p for p in LIB.glob("res-*.json") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )


def _status_label(st: dict) -> str:
    if not isinstance(st.get("structured"), dict):
        return "待重新拆分"
    if st.get("manual_edited_at"):
        return "已手动编辑"
    return {"raw": "原始文字", "parsed": "AI 已拆分", "legacy": "旧版导入"}.get(st.get("status") or "", "在线简历")


def _public(st: dict, with_text: bool = False) -> dict:
    """列表 / 详情共用的安全字段（metadata 可公开，正文仅详情返回）。"""
    online = str(st.get("online_md") or "")
    source = str(st.get("source_text") or "")
    structured = st.get("structured")
    out = {
        "id": st.get("id", ""),
        "name": st.get("name", ""),
        "source_filename": st.get("source_filename", ""),
        "status": st.get("status", "raw"),
        "status_label": _status_label(st),
        "chars": len(source),
        "online_chars": len(online),
        "has_original": bool(st.get("original_file")),
        "parse_model": st.get("parse_model", ""),
        "parsed_at": st.get("parsed_at", ""),
        "parse_error": st.get("parse_error", ""),
        "manual_edited_at": st.get("manual_edited_at", ""),
        "created_at": st.get("created_at", ""),
        "updated_at": st.get("updated_at", ""),
        "snippet": " ".join(online.split())[:120],
        "has_structured": isinstance(structured, dict),
        "module_count": jrs.count_items(structured or {}),
    }
    photo = _public_photo(st)
    out["has_photo"] = photo is not None
    out["photo"] = photo
    if with_text:
        out["online_md"] = online
        out["source_text"] = source
        # 旧数据没有 structured 时不要现场猜一份结构给编辑界面。
        # 猜出来的内容一旦被保存，就会覆盖原文；必须由用户明确点「AI 重新拆分原文」。
        out["structured"] = jrs.normalize(structured) if isinstance(structured, dict) else None
    return out


# ---- 底稿照片（本地文件，仅 JPEG/PNG/WebP，<= 5MB）-----------------------
def _photos_dir() -> Path:
    """照片目录。

    测试常只替换 LIB；此时回退到 LIB/"photos"。若显式替换了 PHOTOS，则用 PHOTOS。
    """
    if PHOTOS != _DEFAULT_PHOTOS:
        return Path(PHOTOS)
    return Path(LIB) / "photos"


def _photo_prefix(st: dict) -> str:
    """一份简历照片文件的专属前缀（即 res-*.json 的 stem）。"""
    try:
        return _resume_path(str(st.get("id") or "")).stem
    except ResumeLibError:
        return ""


def _sniff_photo_mime(raw: bytes) -> str:
    if raw[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return ""


_SOF_MARKERS = frozenset({0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF})


def _valid_jpeg(raw: bytes) -> bool:
    """检查 JPEG 的基本结构：SOF 尺寸、SOS 扫描头、文件以 EOI 收尾。"""
    body = raw.rstrip(b"\x00\t\r\n ")
    if not body.endswith(b"\xff\xd9"):
        return False
    n = len(raw)
    i = 2
    saw_sof = False
    while i < n:
        if raw[i] != 0xFF:
            return False
        while i < n and raw[i] == 0xFF:
            i += 1
        if i >= n:
            return False
        marker = raw[i]
        i += 1
        if marker == 0xD9:  # EOI：正常应在尾部，提前出现没有扫描数据
            return False
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:  # TEM / RST 无长度
            continue
        if i + 2 > n:
            return False
        seg_len = int.from_bytes(raw[i:i + 2], "big")
        if seg_len < 2 or i + seg_len > n:
            return False
        payload = raw[i + 2:i + seg_len]
        i += seg_len
        if marker in _SOF_MARKERS:
            if len(payload) < 6:
                return False
            precision = payload[0]
            height = int.from_bytes(payload[1:3], "big")
            width = int.from_bytes(payload[3:5], "big")
            comps = payload[5]
            if precision not in (8, 12, 16):
                return False
            if not (0 < width <= _MAX_PHOTO_DIM and 0 < height <= _MAX_PHOTO_DIM):
                return False
            if width * height > _MAX_PHOTO_PIXELS:
                return False
            if comps <= 0 or len(payload) < 6 + 3 * comps:
                return False
            saw_sof = True
        elif marker == 0xDA:  # SOS：之后是熵编码数据；以尾部 EOI 校验完整性
            if not saw_sof or len(payload) < 4:
                return False
            return True
    return False


_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_PNG_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}


def _png_expected_size(width: int, height: int, depth: int, color: int, interlace: int) -> int:
    bits = _PNG_CHANNELS[color] * depth

    def row_bytes(w: int) -> int:
        return 1 + (w * bits + 7) // 8

    if interlace == 0:
        return height * row_bytes(width)
    total = 0
    for x0, y0, dx, dy in ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
                           (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)):
        pw = (width - x0 + dx - 1) // dx if width > x0 else 0
        ph = (height - y0 + dy - 1) // dy if height > y0 else 0
        if pw > 0 and ph > 0:
            total += ph * row_bytes(pw)
    return total


def _valid_png(raw: bytes) -> bool:
    """校验 PNG：签名、块 CRC、IHDR 合法性、PLTE/tRNS 规则、IDAT 连续可解压、IEND 收尾。

    说明：合法调色板图（color type 3，必须有 PLTE，可带 tRNS）以及带建议调色板的
    真彩图（color type 2/6，PLTE 可选）都要通过；PLTE 必须在 IHDR 后、首个 IDAT 前，
    长度是 3 的倍数且 1..256 项；color type 0/4 不允许 PLTE。IDAT 必须连续出现。
    """
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        return False
    n = len(raw)
    pos = 8
    seen_ihdr = False
    seen_plte = False
    palette_entries = 0
    seen_trns = False
    seen_idat = False
    idat_ended = False
    seen_iend = False
    idat = []
    width = height = depth = color = interlace = -1
    while pos < n:
        if pos + 12 > n:
            return False
        length = int.from_bytes(raw[pos:pos + 4], "big")
        ctype = raw[pos + 4:pos + 8]
        if length > 0x7FFFFFFF or pos + 12 + length > n:
            return False
        data = raw[pos + 8:pos + 8 + length]
        crc = int.from_bytes(raw[pos + 8 + length:pos + 12 + length], "big")
        if (zlib.crc32(ctype + data) & 0xFFFFFFFF) != crc:
            return False
        pos += 12 + length
        if not seen_ihdr and (ctype != b"IHDR" or length != 13):
            return False
        # IDAT 必须连续出现：中间插了任何别的块后，再出现 IDAT 即非法
        if seen_idat and ctype != b"IDAT":
            idat_ended = True
        if ctype == b"IHDR":
            if seen_ihdr:
                return False
            width, height, depth, color, comp, filt, interlace = struct.unpack(">IIBBBBB", data)
            if not (0 < width <= _MAX_PHOTO_DIM and 0 < height <= _MAX_PHOTO_DIM):
                return False
            if width * height > _MAX_PHOTO_PIXELS:
                return False
            if color not in _PNG_CHANNELS or depth not in _PNG_DEPTHS[color]:
                return False
            if comp != 0 or filt != 0 or interlace not in (0, 1):
                return False
            seen_ihdr = True
        elif ctype == b"PLTE":
            # 最多一个、必须在首个 IDAT 前；长度是 3 的倍数、1..256 项；
            # color 0/4 禁止，color 3 必需，color 2/6 可选（建议调色板）。
            if seen_plte or seen_idat:
                return False
            if length % 3 != 0 or not (3 <= length <= 768):
                return False
            if color in (0, 4):
                return False
            palette_entries = length // 3
            if color == 3 and palette_entries > (1 << depth):
                return False  # 调色板项数不能超过位深可索引的范围
            seen_plte = True
        elif ctype == b"tRNS":
            # tRNS 是合法的辅助块：最多一个、必须在首个 IDAT 前；
            # color3 必须跟在 PLTE 后且不超过调色板项数；color0 2 字节、color2 6 字节；4/6 不允许。
            if seen_trns or seen_idat:
                return False
            if color == 3:
                if not seen_plte or not (1 <= length <= palette_entries):
                    return False
            elif color == 0:
                if length != 2:
                    return False
            elif color == 2:
                if length != 6:
                    return False
            else:
                return False
            seen_trns = True
        elif ctype == b"IDAT":
            if idat_ended:
                return False
            seen_idat = True
            idat.append(data)
        elif ctype == b"IEND":
            if length != 0 or not seen_idat:
                return False
            seen_iend = True
            if pos != n:
                return False
            break
        elif not (ctype[0] & 0x20):
            return False  # 未知的关键块（首字母大写）不能安全忽略
    if not (seen_ihdr and seen_idat and seen_iend):
        return False
    if color == 3 and not seen_plte:
        return False  # 调色板 PNG 缺少必需的 PLTE
    expected = _png_expected_size(width, height, depth, color, interlace)
    if expected <= 0 or expected > _MAX_PHOTO_RAW:
        return False
    try:
        dec = zlib.decompressobj()
        total = 0
        for piece in idat:
            buf = piece
            while buf:
                out = dec.decompress(buf, 1 << 20)
                total += len(out)
                if total > expected:
                    return False
                tail = dec.unconsumed_tail
                if not out and len(tail) == len(buf):
                    return False
                buf = tail
        total += len(dec.flush())
        if total > expected:
            return False
        if not dec.eof or dec.unused_data:
            return False
        return total == expected
    except zlib.error:
        return False


def _valid_webp(raw: bytes) -> bool:
    """校验 WebP：RIFF 长度、块边界、VP8/VP8L 关键头与画布尺寸。"""
    if len(raw) < 20 or raw[:4] != b"RIFF" or raw[8:12] != b"WEBP":
        return False
    if int.from_bytes(raw[4:8], "little") + 8 != len(raw):
        return False
    pos = 12
    n = len(raw)
    chunks = {}
    while pos < n:
        if pos + 8 > n:
            return False
        fourcc = raw[pos:pos + 4]
        size = int.from_bytes(raw[pos + 4:pos + 8], "little")
        pos += 8
        if pos + size > n:
            return False
        chunks[fourcc] = raw[pos:pos + size]
        pos += size
        if (size & 1) and pos < n:
            pos += 1
    if pos != n:
        return False
    if b"VP8X" in chunks:
        d = chunks[b"VP8X"]
        if len(d) < 10:
            return False
        w = 1 + int.from_bytes(d[4:7], "little")
        h = 1 + int.from_bytes(d[7:10], "little")
        if not (0 < w <= _MAX_PHOTO_DIM and 0 < h <= _MAX_PHOTO_DIM):
            return False
        if w * h > _MAX_PHOTO_PIXELS:
            return False
    if b"ANIM" in chunks or b"ANMF" in chunks:
        return bool(chunks.get(b"ANMF"))  # 动图 WebP：容器完整且带帧
    if b"VP8 " in chunks:
        d = chunks[b"VP8 "]
        if len(d) < 10 or d[3:6] != b"\x9d\x01\x2a":
            return False
        w = int.from_bytes(d[6:8], "little") & 0x3FFF
        h = int.from_bytes(d[8:10], "little") & 0x3FFF
        return 0 < w <= _MAX_PHOTO_DIM and 0 < h <= _MAX_PHOTO_DIM and w * h <= _MAX_PHOTO_PIXELS
    if b"VP8L" in chunks:
        d = chunks[b"VP8L"]
        if len(d) < 5 or d[0] != 0x2F:
            return False
        bits = int.from_bytes(d[1:5], "little")
        if (bits >> 29) != 0:
            return False
        w = (bits & 0x3FFF) + 1
        h = ((bits >> 14) & 0x3FFF) + 1
        return 0 < w <= _MAX_PHOTO_DIM and 0 < h <= _MAX_PHOTO_DIM and w * h <= _MAX_PHOTO_PIXELS
    return False


def _validate_photo_bytes(raw: bytes) -> str:
    """按魔数识别并校验照片；返回 image/jpeg|png|webp，不合格抛 ResumeLibError。"""
    if not raw:
        raise ResumeLibError("照片文件是空的，请重新选择图片")
    if len(raw) > MAX_PHOTO_BYTES:
        raise ResumeLibError("照片太大，最多 5MB", status=413)
    mime = _sniff_photo_mime(raw)
    if not mime:
        raise ResumeLibError("只支持 JPEG、PNG 或 WebP 格式的照片")
    check = {"image/jpeg": _valid_jpeg, "image/png": _valid_png, "image/webp": _valid_webp}[mime]
    if not check(raw):
        raise ResumeLibError("照片文件已损坏或不完整，请重新选择")
    return mime


def _check_photo_meta(meta) -> dict | None:
    """校验照片元数据结构；任何字段异常都视为没有可用照片。"""
    if not isinstance(meta, dict):
        return None
    mime = meta.get("mime")
    file = meta.get("file")
    sha = meta.get("sha256")
    size = meta.get("bytes")
    name = meta.get("filename", "")
    updated = meta.get("updated_at", "")
    if mime not in _PHOTO_EXT:
        return None
    if not isinstance(file, str) or not file or len(file) > 200:
        return None
    if not isinstance(sha, str) or len(sha) != 64 or any(c not in _HEX for c in sha.lower()):
        return None
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0 or size > MAX_PHOTO_BYTES:
        return None
    if not isinstance(name, str) or not isinstance(updated, str):
        return None
    return {"mime": mime, "file": file, "sha256": sha.lower(), "bytes": size,
            "filename": name, "updated_at": updated}


def _stored_photo_path(name: str) -> Path | None:
    """把元数据里的文件基名解析到 PHOTOS 内的真实普通文件（防穿越/符号链接逃逸）。"""
    if not isinstance(name, str) or not name or name != Path(name).name or name in (".", ".."):
        return None
    photos = _photos_dir()
    try:
        base = photos.resolve()
        candidate = photos / name
        if candidate.is_symlink():
            return None
        resolved = candidate.resolve()
        if resolved.parent != base:
            return None
        if not resolved.is_file():
            return None
        return resolved
    except (OSError, ValueError):
        return None


def _valid_photo(st: dict) -> tuple[dict, bytes, Path] | None:
    """实际读取并校验照片：元数据、归属前缀、文件位置、大小、sha256、魔数内容全部一致才有效。"""
    meta = _check_photo_meta(st.get("photo"))
    if not meta:
        return None
    prefix = _photo_prefix(st)
    if not prefix or not meta["file"].startswith(prefix + "."):
        return None
    path = _stored_photo_path(meta["file"])
    if path is None:
        return None
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if len(raw) != meta["bytes"] or len(raw) > MAX_PHOTO_BYTES:
        return None
    if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
        return None
    try:
        mime = _validate_photo_bytes(raw)
    except ResumeLibError:
        return None
    if mime != meta["mime"]:
        return None
    return meta, raw, path


def _public_photo(st: dict) -> dict | None:
    got = _valid_photo(st)
    if got is None:
        return None
    meta = got[0]
    rid = str(st.get("id") or "")
    return {
        "url": "/api/resumes/photo/" + urllib.parse.quote(rid, safe=""),
        "mime": meta["mime"],
        "bytes": meta["bytes"],
        "sha256": meta["sha256"],
        "filename": meta["filename"],
        "updated_at": meta["updated_at"],
    }


def _photo_filename(filename, ext: str) -> str:
    given = str(filename or "").strip()
    if not given:
        return "照片." + ext
    raw = jrio.safe_filename(given).strip()
    if not raw or raw == "resume":
        return "照片." + ext
    if len(raw) > 120:
        stem, suffix = os.path.splitext(raw)
        suffix = suffix[:20]
        raw = ((stem[:120 - len(suffix)] if stem else "") or "照片") + suffix
    return raw


def _cleanup_photo_files(st: dict) -> None:
    """尽力清理一份简历名下所有照片文件（照片替换/移除/删除时调用；调用方持锁）。"""
    prefix = _photo_prefix(st)
    if not prefix:
        return
    photos = _photos_dir()
    try:
        found = list(photos.glob(prefix + ".*"))
    except OSError:
        return
    for p in found:
        if not p.name.lower().endswith(_PHOTO_FILE_EXTS):
            continue
        real = _stored_photo_path(p.name)
        if real is None:
            continue
        try:
            real.unlink()
        except OSError:
            pass


def _read_active_state() -> dict | None:
    """只读地找到当前底稿（不建目录、不迁移、不写索引），供 active_photo 用。"""
    idx = None
    try:
        idx = json.loads(INDEX.read_text(encoding="utf-8"))
    except Exception:
        idx = None
    rid = str(idx.get("active_id") or "") if isinstance(idx, dict) else ""
    if rid:
        try:
            st = json.loads(_resume_path(rid).read_text(encoding="utf-8"))
            if isinstance(st, dict) and st.get("id"):
                return st
        except Exception:
            pass
    try:
        files = [p for p in LIB.glob("res-*.json") if p.is_file()]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        files = []
    for p in files:
        try:
            st = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(st, dict) and st.get("id"):
            return st
    return None


@_locked
def set_photo(rid: str, raw: bytes, filename: str = "") -> dict:
    """给一份在线简历设置/替换照片（仅 JPEG/PNG/WebP，<= 5MB）。

    新文件先原子落盘，再原子改 JSON；JSON 失败回滚新文件、旧照片保持可用；
    成功后才清理旧照片文件。不动简历的 updated_at（照片有自己的 updated_at）。
    """
    if isinstance(raw, (bytearray, memoryview)):
        raw = bytes(raw)
    if not isinstance(raw, bytes):
        raise ResumeLibError("照片数据格式不对，请重新选择图片")
    mime = _validate_photo_bytes(raw)
    ext = _PHOTO_EXT[mime]
    safe_name = _photo_filename(filename, ext)
    sha = hashlib.sha256(raw).hexdigest()
    st = _load_raw(rid)
    prefix = _photo_prefix(st)
    if not prefix:
        raise ResumeLibError("这份在线简历的数据损坏了")
    old = _check_photo_meta(st.get("photo"))
    old_file = old["file"] if old else ""
    stored_file = "%s.%s.%s" % (prefix, sha[:16], ext)
    photos = _photos_dir()
    try:
        photos.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ResumeLibError("照片保存失败，请检查本机目录权限后重试", status=500) from exc
    try:
        _atomic_replace(photos / stored_file, raw)
    except OSError as exc:
        raise ResumeLibError("照片保存失败，请稍后重试", status=500) from exc
    meta = {"mime": mime, "bytes": len(raw), "sha256": sha, "filename": safe_name,
            "updated_at": now_iso(), "file": stored_file}
    st["photo"] = meta
    try:
        _atomic_json(_resume_path(rid), st)
    except Exception as exc:
        # 旧 JSON 未被替换（或替换失败）：删掉这次新写且旧记录不引用的文件。
        if old_file != stored_file:
            try:
                (photos / stored_file).unlink()
            except OSError:
                pass
        raise ResumeLibError("照片保存失败，请稍后重试", status=500) from exc
    # JSON 已指向新照片，旧照片（若换了文件）可以安全删除。
    if old_file and old_file != stored_file and old_file.startswith(prefix + "."):
        old_path = _stored_photo_path(old_file)
        if old_path is not None:
            try:
                old_path.unlink()
            except OSError:
                pass
    return get_resume(rid)


@_locked
def remove_photo(rid: str) -> dict:
    """移除一份在线简历的照片（幂等，无照片时不写盘）。"""
    st = _load_raw(rid)
    if "photo" not in st:
        return get_resume(rid)
    st.pop("photo", None)
    try:
        _atomic_json(_resume_path(rid), st)
    except Exception as exc:
        raise ResumeLibError("移除照片失败，请稍后重试", status=500) from exc
    _cleanup_photo_files(st)
    return get_resume(rid)


@_locked
def photo_path(rid: str) -> Path | None:
    """返回该简历当前有效照片在本机的路径；缺失/损坏/校验失败返回 None。

    简历编号本身不合法时抛 ResumeLibError（与其他 lib 接口一致）。
    """
    _resume_path(rid)  # 只校验格式
    try:
        st = _load_raw(rid)
    except ResumeLibError:
        return None
    got = _valid_photo(st)
    return got[2] if got else None


@_locked
def read_photo(rid: str) -> tuple[bytes, str] | None:
    """返回该简历照片的一致快照 (bytes, mime)；缺失/损坏/校验失败返回 None。

    与 photo_path 同样的校验；HTTP GET 直接用它，避免“校验完再读盘”之间被换文件。
    """
    _resume_path(rid)  # 只校验格式
    try:
        st = _load_raw(rid)
    except ResumeLibError:
        return None
    got = _valid_photo(st)
    if got is None:
        return None
    return got[1], got[0]["mime"]


@_locked
def active_photo() -> dict | None:
    """当前底稿的照片（只读：不建目录、不迁移、不修索引，也不写任何文件）。

    返回 resume_id/resume_name/mime/bytes/sha256/updated_at/filename/data_uri；
    没有当前简历、没有照片、文件缺失/损坏/超限时严格返回 None。
    """
    st = _read_active_state()
    if not st:
        return None
    got = _valid_photo(st)
    if got is None:
        return None
    meta, raw, _path = got
    try:
        b64 = base64.b64encode(raw).decode("ascii")
    except Exception:
        return None
    return {
        "resume_id": str(st.get("id") or ""),
        "resume_name": str(st.get("name") or ""),
        "mime": meta["mime"],
        "bytes": meta["bytes"],
        "sha256": meta["sha256"],
        "updated_at": meta["updated_at"],
        "filename": meta["filename"],
        "data_uri": "data:%s;base64,%s" % (meta["mime"], b64),
    }


def _sync_legacy(st: dict | None) -> None:
    """把当前在线简历同步到 profile/主简历.md（旧的资料入口）。"""
    if st:
        text = str(st.get("online_md") or st.get("source_text") or "").strip()
        if text:
            _atomic_text(LEGACY_MAIN, text + "\n")
            return
    _atomic_text(LEGACY_MAIN, PLACEHOLDER_TEXT)


@_locked
def migrate_legacy() -> dict | None:
    """把旧版唯一的 profile/主简历.md 自动转成一份在线简历（只做一次）。"""
    _ensure()
    if _files():
        return None
    if not LEGACY_MAIN.exists():
        return None
    try:
        text = _clean_text(LEGACY_MAIN.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not text or "PLACEHOLDER" in text or "主简历尚未导入" in text:
        return None
    rid = _new_id()
    original = ""
    for f in PROFILE.glob("主简历原件.*"):
        if f.is_file():
            try:
                dest = ORIGINALS / (rid + f.suffix.lower())
                shutil.copyfile(f, dest)
                try:
                    os.chmod(dest, 0o600)
                except OSError:
                    pass
                original = "originals/" + dest.name
            except Exception:
                original = ""
            break
    now = now_iso()
    st = {
        "id": rid,
        "name": "旧版主简历",
        "source_filename": Path(original).name if original else "主简历.md",
        "source_text": text,
        "online_md": text,
        "structured": jrs.from_markdown(text),
        "status": "legacy",
        "parse_model": "",
        "parse_error": "",
        "created_at": now,
        "updated_at": now,
        "original_file": original,
    }
    _atomic_json(_resume_path(rid), st)
    idx = _read_index()
    idx["active_id"] = rid
    idx["updated_at"] = now
    _atomic_json(INDEX, idx)
    return st


@_locked
def active_resume() -> dict | None:
    """返回当前激活的在线简历（含正文）；无则 None。"""
    _ensure()
    migrate_legacy()
    idx = _read_index()
    rid = idx.get("active_id", "")
    if rid:
        try:
            return _load_raw(rid)
        except ResumeLibError:
            pass
    files = _files()
    if not files:
        return None
    # 索引丢了或 active_id 失效时，按最新一份修复，避免永远用不了。
    try:
        st = json.loads(files[0].read_text(encoding="utf-8"))
        if isinstance(st, dict) and st.get("id"):
            idx["active_id"] = st["id"]
            _atomic_json(INDEX, idx)
            return st
    except Exception:
        return None
    return None


def active_id() -> str:
    st = active_resume()
    return st.get("id", "") if st else ""


@_locked
def list_resumes() -> dict:
    _ensure()
    migrate_legacy()
    active = active_id()
    return {
        "active_id": active,
        "resumes": [_public(_load_raw(p.stem), False) for p in _files()],
    }


@_locked
def get_resume(rid: str) -> dict:
    st = _load_raw(rid)
    out = _public(st, True)
    out["active"] = active_id() == rid
    return out


@_locked
def _set_active(rid: str) -> dict:
    st = _load_raw(rid)
    idx = _read_index()
    idx["active_id"] = rid
    idx["updated_at"] = now_iso()
    _atomic_json(INDEX, idx)
    _sync_legacy(st)
    return st


@_locked
def import_bytes(filename: str, raw: bytes, name: str = "") -> dict:
    """上传并保存一份新的在线简历（原始文字先作为在线简历）。"""
    name0 = jrio.safe_filename(str(filename or "简历"))
    if not raw:
        raise ResumeLibError("文件是空的")
    if len(raw) > jrio.MAX_FILE_BYTES:
        raise ResumeLibError("文件太大，最多 20MB")
    ext = Path(name0).suffix.lower()
    if ext not in (".docx", ".pdf", ".md", ".markdown", ".txt"):
        raise ResumeLibError("不支持的文件格式。请上传 .docx、.pdf、.md 或 .txt 简历")
    text = _clean_text(jrio.extract_to_markdown(name0, raw))
    if len(text) < 100:
        raise ResumeLibError("提取出的文字太少，可能不是简历文件，或 PDF 是扫描件。请换一份可复制文字的 .docx / .pdf。")
    _ensure()
    rid = _new_id()
    dest = ORIGINALS / (rid + ext)
    _atomic_replace(dest, raw)
    now = now_iso()
    display = (name or "").strip() or Path(name0).stem[:MAX_NAME] or "未命名简历"
    st = {
        "id": rid,
        "name": display[:MAX_NAME],
        "source_filename": name0,
        "source_text": text,
        "online_md": text,
        "structured": jrs.from_markdown(text),
        "status": "raw",
        "parse_model": "",
        "parse_error": "",
        "created_at": now,
        "updated_at": now,
        "original_file": "originals/" + dest.name,
    }
    try:
        _atomic_json(_resume_path(rid), st)
    except Exception:
        try:
            dest.unlink()
        except OSError:
            pass
        raise
    _set_active(rid)
    return get_resume(rid)


def parse_resume(rid: str) -> tuple[dict, dict]:
    """调用 AI 把原始文字拆成结构化在线简历。返回 (resume_detail, ai_info)。"""
    import jobkit_ai as ja

    with _LOCK:
        st = _load_raw(rid)
        src = str(st.get("source_text") or "").strip()
    if len(src) < 100:
        raise ResumeLibError("这份简历的原始文字太少，无法拆分")
    try:
        info = ja.parse_resume_text(src, str(st.get("source_filename") or ""))
    except Exception as exc:
        # AI 调用可能很慢：不能拿调用前的旧快照覆盖期间新增的照片/编辑。
        with _LOCK:
            try:
                latest = _load_raw(rid)
                latest["parse_error"] = str(exc)[:500]
                latest["updated_at"] = now_iso()
                _atomic_json(_resume_path(rid), latest)
            except Exception:
                pass
        raise
    with _LOCK:
        try:
            latest = _load_raw(rid)
        except ResumeLibError:
            raise ResumeLibError("这份在线简历在拆分过程中被删除了，请刷新后重试")
        structured = info.get("structured")
        if isinstance(structured, dict) and structured:
            latest["structured"] = jrs.normalize(structured)
            latest["online_md"] = jrs.to_markdown(latest["structured"]).strip()
        else:
            latest["online_md"] = str(info.get("online_md") or "").strip()
            latest["structured"] = jrs.from_markdown(latest["online_md"])
        latest["status"] = "parsed"
        latest["parse_model"] = info.get("model", "")
        latest["parse_error"] = ""
        latest["parsed_at"] = now_iso()
        latest["parse_updated_at"] = latest["parsed_at"]
        latest["updated_at"] = latest["parsed_at"]
        try:
            _atomic_json(_resume_path(rid), latest)
        except OSError as exc:
            raise ResumeLibError("保存拆分结果失败，请稍后重试", status=500) from exc
        if active_id() == rid:
            _sync_legacy(latest)
        return get_resume(rid), info


@_locked
def save_resume(rid: str, name: str = "", online_md: str = "", structured=None) -> dict:
    """保存名称和在线简历。

    新界面传 ``structured``（模块化 JSON）；旧的 Markdown 调用方式仍然可用。
    保存时总是从结构化数据重新生成 online_md（AI 阅读版 / 兼容镜像）。
    """
    st = _load_raw(rid)
    if not isinstance(st.get("structured"), dict) and (structured is not None or online_md):
        raise ResumeLibError(
            "这份旧版简历还没有拆成模块，不能直接保存。"
            "请先点「AI 重新拆分原文」，核对生成的结构后再修改和保存。"
        )
    name = (name if name is not None else st.get("name", "")).strip()
    if not name:
        raise ResumeLibError("简历名称不能为空")
    if len(name) > MAX_NAME:
        raise ResumeLibError("简历名称最多 %d 个字" % MAX_NAME)
    if structured is not None:
        st["structured"] = jrs.normalize(structured)
        if not jrs.has_content(st["structured"]):
            raise ResumeLibError("在线简历是空的，请至少填一个模块")
        md = _clean_text(jrs.to_markdown(st["structured"]))
    else:
        md = _clean_text(online_md)
        st["structured"] = jrs.from_markdown(md)
    if len(md) < 30:
        raise ResumeLibError("在线简历太短了，至少写 30 个字")
    if len(md) > MAX_MD:
        raise ResumeLibError("在线简历太长了")
    now = now_iso()
    st["name"] = name
    st["online_md"] = md
    st["manual_edited_at"] = now
    st["updated_at"] = now
    _atomic_json(_resume_path(rid), st)
    if active_id() == rid:
        _sync_legacy(st)
    return get_resume(rid)


@_locked
def set_active(rid: str) -> dict:
    _set_active(rid)
    return get_resume(rid)


@_locked
def delete_resume(rid: str) -> dict:
    st = _load_raw(rid)
    path = _resume_path(rid)
    original = st.get("original_file") or ""
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise ResumeLibError("删除简历失败，请稍后重试", status=500) from exc
    _cleanup_photo_files(st)
    if original:
        try:
            (LIB / original).unlink()
        except OSError:
            pass
    idx = _read_index()
    if idx.get("active_id") == rid:
        left = _files()
        new_id = ""
        if left:
            try:
                new_id = json.loads(left[0].read_text(encoding="utf-8")).get("id", "")
            except Exception:
                new_id = ""
        idx["active_id"] = new_id
        idx["updated_at"] = now_iso()
        _atomic_json(INDEX, idx)
        _sync_legacy(_load_raw(new_id) if new_id else None)
    return list_resumes()


@_locked
def original_path(rid: str) -> Path | None:
    st = _load_raw(rid)
    rel = st.get("original_file") or ""
    if not rel:
        return None
    p = (LIB / rel).resolve()
    try:
        p.relative_to(LIB.resolve())
    except ValueError:
        return None
    return p if p.is_file() else None
