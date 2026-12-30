#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""求职工作台 · 备份 / 恢复 / 扩展打包 / 只读状态（纯标准库，Python 3.9+）。

这个模块只提供纯函数，不注册路由、不启动服务、不碰网络。任何函数都可以传
``base=`` 指向临时工作台目录（测试用）；默认是 ``jobkit_ops.py`` 所在目录。

建议由 ``jobkit.py`` 接入的路由（需要 lead 补，本模块不自动生效）::

    GET  /tools                 -> 读取 ui/tools.html 返回 text/html
    GET  /api/tools/state       -> json.dumps(tools_state())
    GET  /api/backup/download   -> export_backup_zip() 的 bytes（application/zip）
    POST /api/backup/restore    -> JSON {data: <base64 zip>, mode: merge|replace,
                                          dry_run?: bool, token: <capture_token>}
    GET  /api/extension.zip     -> extension_zip() 的 bytes（application/zip）

下载响应建议用 ``Content-Disposition: attachment; filename="jobkit-backup-<ts>.zip"``。
``restore`` 请求体可能到 67MB（50MB zip 的 base64），**不能**用 jobkit.py 的
``_read_json()`（它限制 5MB），需要先校验 token，再按 Content-Length 读原始字节。
恢复结果是一个 dict，含 ``restored_files`` / ``restored_bytes`` / ``skipped`` /
``warnings`` / ``snapshot`` / ``requires_reload`` 等；出错统一抛 ``BackupError``
（ValueError 子类），消息可直接显示给用户。

安全口径：
- 导出不含 AI 配置 / 调用日志 / 采集令牌 / 浏览器 Cookie 与会话 / 历史快照 / 临时文件。
- 恢复只接受白名单前缀（data/ 下的用户数据目录或文件、profile/ 下指定的用户资料），
  拒绝绝对路径、``..``、反斜杠、符号链接、重复路径、加密 zip 与越界大小。
- 恢复前先写一份 ``data/backups/pre-restore-*.zip`` 当前快照（dry_run 除外）。
- replace 只替换“备份里出现过的目录 / 文件”，不会清空 data/backups、.capture_token、
  ai_config.json、browser-profile 等未包含或明确排除的东西。
"""

from __future__ import annotations

import datetime as dt
import contextlib
import io
import json
import os
import re
import shutil
import stat
import tempfile
import threading
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import jobkit_trash as jtrash

BASE = Path(__file__).resolve().parent
MODULE_DIR = Path(__file__).resolve().parent
EXTENSION_DIR = MODULE_DIR / "extension"

MAX_BACKUP_BYTES = 50 * 1024 * 1024      # 一次备份所包含的用户数据上限（未压缩口径）
MAX_FILE_BYTES = 20 * 1024 * 1024        # 恢复时单个文件上限；导出时超限 PDF 跳过
MAX_ZIP_ENTRIES = 5000                   # 恢复时 zip 条目数上限
BACKUP_FORMAT = "jobkit-backup"
BACKUP_VERSION = 1
BACKUP_ROOT_PREFIX = "jobkit-backup-"
EXTENSION_ZIP_NAME = "jobkit-extension.zip"

# data/ 下永远不进入备份、也不允许被恢复的顶层名字
DATA_DENY = {
    ".capture_token",
    "ai_config.json",
    "ai_log.jsonl",
    "browser-profile",
    "browser-session.json",
    "backups",
    "__pycache__",
    ".DS_Store",
}

# profile/ 下只备份用户资料，不扫整个目录（避免意外带出缓存或其它运行文件）
PROFILE_FILES = {
    "config.json",
    "application.json",
    "browser_sites.json",
    "sources.json",
    "stories.json",
    "事实底稿.md",
    "主简历.md",
    "求职画像.md",
    "resume_library",
}
PROFILE_DIRS = {"resume_library"}
MASTER_RESUME_PREFIXES = ("主简历原件",)

# 备份摘要里固定展示的排除项（给 UI 看；与代码真实行为一致）
EXCLUDED_ITEMS = [
    {"key": "data/ai_config.json", "label": "AI 模型配置与 API Key"},
    {"key": "data/ai_log.jsonl", "label": "AI 调用日志（用量 / 模型）"},
    {"key": "data/.capture_token", "label": "本地采集令牌"},
    {"key": "data/browser-profile/", "label": "受控 Chrome 登录资料（Cookie）"},
    {"key": "data/browser-session.json", "label": "受控 Chrome 会话（运行时）"},
    {"key": "data/backups/", "label": "历史自动快照（避免递归）"},
    {"key": "临时文件", "label": "__pycache__ / .DS_Store / *.tmp / 符号链接"},
]

DATA_LABELS = {
    "jobs": "岗位库",
    "reports": "评估报告",
    "resumes": "定制简历",
    "greetings": "开场白",
    "interview": "面试准备",
    "search": "找岗位记录",
    "screening": "AI 初筛记录",
    "search_exclusions.json": "不合适记录",
    "assessments": "证据评分",
    "resume_workbench": "简历审阅 / 工作台版本",
    "crm": "求职跟进 CRM",
    "sources": "官网来源",
    "onboarding.json": "新手指引进度",
    "trash": "回收站",
    "oracle": "本地排盘档案",
    "platform_runs": "平台抓取记录",
    "fact_ledger.json": "事实底稿出处账本",
}

# SEC-10：data/ 采用“已登记的正向清单”，不再用排除表推断用户数据。
# 允许的目录与文件分开登记，防止同名文件 / 目录混淆；未知项一律跳过并提示。
# 新增持久化数据目录时，必须同步登记到此处，否则不会进入备份（并在 warnings 中说明）。
DATA_ALLOWED_DIRS = {
    "jobs", "reports", "resumes", "greetings", "interview", "search",
    "screening", "assessments", "resume_workbench", "crm", "sources",
    "trash", "oracle", "platform_runs",
}
DATA_ALLOWED_FILES = {
    "search_exclusions.json", "onboarding.json", "fact_ledger.json",
    "crm.json",  # jobkit_onboarding._crm_has_items 仍探测的旧版 CRM 单文件
}
DATA_ALLOWED = DATA_ALLOWED_DIRS | DATA_ALLOWED_FILES

CATEGORY_ORDER = [
    "data/jobs", "data/reports", "data/resumes", "data/greetings",
    "data/interview", "data/search", "data/screening",
    "data/search_exclusions.json", "data/assessments",
    "data/resume_workbench", "data/crm", "data/sources",
    "data/onboarding.json", "data/trash", "data/oracle",
    "data/platform_runs", "data/fact_ledger.json", "profile",
]

_RESTORE_LOCK = threading.RLock()
# 每个工作台（按 resolve 后的 base 路径）进入写盘阶段的恢复“代际”只保存在本进程内。
# 读取/递增都必须在 jobkit_trash.LOCK 下进行，调用方据此检测备份期间是否发生了恢复。
_RESTORE_EPOCH: Dict[str, int] = {}
_TEMP_SUFFIXES = (".tmp", ".temp", ".part", ".swp", ".swx", ".bak~", "~")
_SKIP_DIRS = {"__pycache__", ".git", ".idea", ".vscode", "node_modules"}
_WIN_ABS_RE = re.compile(r"^[A-Za-z]:")


class BackupError(ValueError):
    """备份 / 恢复失败。消息面向用户，可以直接展示。"""


class BackupConflictError(BackupError):
    """FUNC-02：恢复会造成同一岗位 active + trash 双写时拒绝（HTTP 409）。"""

    status = 409

    def __init__(self, message: str, conflicts: Sequence[str]):
        super().__init__(message)
        self.conflicts = list(conflicts)


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _base_path(base: Optional[os.PathLike] = None) -> Path:
    return (Path(base) if base is not None else BASE).expanduser().resolve()


def _now(now: Optional[dt.datetime] = None) -> dt.datetime:
    if now is None:
        return dt.datetime.now().astimezone()
    if now.tzinfo is None:
        return now.astimezone()
    return now


def _is_temp_name(name: str) -> bool:
    """临时文件 / 隐藏文件 / 系统垃圾文件名。"""
    if not name:
        return True
    if name.startswith(".") or name in ("Thumbs.db", "desktop.ini", "__pycache__"):
        return True
    if name.startswith("~$") or name.startswith("._"):
        return True
    low = name.lower()
    return low.endswith(_TEMP_SUFFIXES)


def _is_pdf(rel: str) -> bool:
    return rel.lower().endswith(".pdf")


def _data_top_allowed(name: str) -> bool:
    return bool(name) and name in DATA_ALLOWED


def _profile_allowed_parts(parts: Sequence[str]) -> bool:
    """parts 是相对 profile/ 的路径分段。只允许指定文件 / resume_library 子树。"""
    if not parts:
        return False
    if any(p.startswith(".") or p in _SKIP_DIRS for p in parts):
        return False
    if len(parts) == 1:
        name = parts[0]
        if name in PROFILE_FILES:
            return True
        return any(name.startswith(pre) for pre in MASTER_RESUME_PREFIXES)
    return parts[0] in PROFILE_DIRS


def _is_allowed_rel(rel: str) -> bool:
    """恢复白名单：data/<允许的顶层名>/... 或 profile/<允许的路径>。"""
    if not rel or rel.startswith("/") or "\\" in rel:
        return False
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    if parts[0] == "data":
        if len(parts) < 2 or not _data_top_allowed(parts[1]):
            return False
        if any(_is_temp_name(p) or p in _SKIP_DIRS for p in parts[2:]):
            return False
        if parts[1] in DATA_ALLOWED_FILES:
            return len(parts) == 2
        return len(parts) >= 3
    if parts[0] == "profile":
        return _profile_allowed_parts(parts[1:])
    return False


def _category_of(rel: str) -> Tuple[str, str]:
    parts = rel.split("/")
    if parts[0] == "data" and len(parts) >= 2:
        top = parts[1]
        if top == "search_exclusions.json":
            return "data/search_exclusions.json", DATA_LABELS[top]
        return "data/" + top, DATA_LABELS.get(top) or ("其他数据：" + top)
    if parts[0] == "profile":
        return "profile", "个人资料（简历 / 画像 / 事实 / 配置）"
    return "other", "其他"


def _categories(entries: Iterable[Tuple[str, int]]) -> List[Dict[str, Any]]:
    buckets: Dict[str, Dict[str, Any]] = {}
    for rel, size in entries:
        key, label = _category_of(rel)
        bucket = buckets.setdefault(key, {"key": key, "label": label, "files": 0, "bytes": 0})
        bucket["files"] += 1
        bucket["bytes"] += int(size)

    def order(item: Dict[str, Any]) -> Tuple[int, str]:
        key = item["key"]
        try:
            return CATEGORY_ORDER.index(key), key
        except ValueError:
            return len(CATEGORY_ORDER), key

    return sorted(buckets.values(), key=order)


# ---------------------------------------------------------------------------
# 收集要备份的文件
# ---------------------------------------------------------------------------

def _collect_user_files(base: Path) -> Tuple[List[Tuple[str, Path, int]], List[str]]:
    """返回 ([(相对路径 posix, 实际路径, 字节数)]，warnings)。

    按路径排序、确定性输出；不跟随符号链接；不进入明确排除的目录。
    """
    out: List[Tuple[str, Path, int]] = []
    warnings: List[str] = []

    def walk_dir(root: Path, rel_root: str) -> None:
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dpath = Path(dirpath)
            kept_dirs = []
            for d in sorted(dirnames):
                if _is_temp_name(d) or d in _SKIP_DIRS:
                    continue
                if (dpath / d).is_symlink():
                    warnings.append("已跳过符号链接目录：" + (dpath / d).relative_to(base).as_posix())
                    continue
                kept_dirs.append(d)
            dirnames[:] = kept_dirs
            for fn in sorted(filenames):
                if _is_temp_name(fn):
                    continue
                p = dpath / fn
                if p.is_symlink():
                    warnings.append("已跳过符号链接：" + p.relative_to(base).as_posix())
                    continue
                try:
                    if not p.is_file():
                        continue
                    size = p.stat().st_size
                except OSError as exc:
                    warnings.append("读取失败已跳过：%s（%s）" % (rel_root, exc))
                    continue
                out.append((p.relative_to(base).as_posix(), p, size))

    data_dir = base / "data"
    if data_dir.is_dir() and not data_dir.is_symlink():
        for entry in sorted(data_dir.iterdir(), key=lambda p: p.name):
            name = entry.name
            if name in DATA_DENY or _is_temp_name(name) or name in _SKIP_DIRS:
                continue
            if name not in DATA_ALLOWED:
                warnings.append("已跳过未登记的数据项（不在备份清单内）：data/" + name)
                continue
            if entry.is_symlink():
                warnings.append("已跳过符号链接：data/" + name)
                continue
            if name in DATA_ALLOWED_FILES:
                if not entry.is_file():
                    warnings.append("已跳过类型不符的数据项（应为文件）：data/" + name)
                    continue
                try:
                    size = entry.stat().st_size
                except OSError as exc:
                    warnings.append("读取失败已跳过：data/%s（%s）" % (name, exc))
                    continue
                out.append(("data/" + name, entry, size))
            else:
                if not entry.is_dir():
                    warnings.append("已跳过类型不符的数据项（应为目录）：data/" + name)
                    continue
                walk_dir(entry, "data/" + name)

    profile_dir = base / "profile"
    if profile_dir.is_dir() and not profile_dir.is_symlink():
        for entry in sorted(profile_dir.iterdir(), key=lambda p: p.name):
            if not _profile_allowed_parts([entry.name]):
                continue
            if entry.is_symlink():
                warnings.append("已跳过符号链接：profile/" + entry.name)
                continue
            if entry.is_dir():
                walk_dir(entry, "profile/" + entry.name)
            elif entry.is_file():
                if _is_temp_name(entry.name):
                    continue
                try:
                    size = entry.stat().st_size
                except OSError as exc:
                    warnings.append("读取失败已跳过：profile/%s（%s）" % (entry.name, exc))
                    continue
                out.append(("profile/" + entry.name, entry, size))

    out.sort(key=lambda item: item[0])
    return out, warnings


def _plan_backup_files(
    files: List[Tuple[str, Path, int]],
    max_entries: Optional[int] = None,
) -> Tuple[List[Tuple[str, Path, int]], List[Dict[str, Any]]]:
    """在 50MB 总上限内挑选文件。非 PDF 必须全部放下；PDF 放不下就跳过并说明。

    SEC-04：条目预算包含 manifest.json，默认最多挑 ``MAX_ZIP_ENTRIES - 1`` 个文件，
    保证导出的包一定不会被恢复端的 ZIP 条目上限拒绝。非 PDF 超出条目预算时
    直接给出明确错误（不能为了凑数静默丢用户文件）；PDF 按小到大装入，其余
    在 skipped 里说明原因。
    """
    if max_entries is None:
        max_entries = MAX_ZIP_ENTRIES - 1
    if max_entries < 0:
        raise BackupError("ZIP 条目预算不合法。")

    non_pdf: List[Tuple[str, Path, int]] = []
    pdfs: List[Tuple[str, Path, int]] = []
    skipped: List[Dict[str, Any]] = []

    for rel, path, size in files:
        if size > MAX_FILE_BYTES:
            if _is_pdf(rel):
                skipped.append({"path": rel, "size": size, "reason": "单个文件超过 20MB，未包含"})
                continue
            raise BackupError("文件过大（超过 20MB），无法安全打包：%s" % rel)
        if _is_pdf(rel):
            pdfs.append((rel, path, size))
        else:
            non_pdf.append((rel, path, size))

    if len(non_pdf) > max_entries:
        raise BackupError(
            "用户数据文件有 %d 个，加上备份清单后超过 ZIP 条目数上限 %d；"
            "请先清理过多的小文件，或把部分资料移出工作台后再备份。" % (
                len(non_pdf), max_entries + 1)
        )

    total = sum(item[2] for item in non_pdf)
    if total > MAX_BACKUP_BYTES:
        raise BackupError(
            "用户数据约 %.1fMB，超过 50MB 备份上限，请先清理过大的文件。" % (total / 1048576.0)
        )

    chosen: List[Tuple[str, Path, int]] = list(non_pdf)
    # 小 PDF 优先装进来，放不下的明确列出
    for rel, path, size in sorted(pdfs, key=lambda item: (item[2], item[0])):
        if len(chosen) >= max_entries:
            skipped.append({"path": rel, "size": size, "reason": "ZIP 条目数超过上限，未包含"})
            continue
        if total + size <= MAX_BACKUP_BYTES:
            chosen.append((rel, path, size))
            total += size
        else:
            skipped.append({"path": rel, "size": size, "reason": "备份总大小超过 50MB，已跳过简历 PDF"})

    chosen.sort(key=lambda item: item[0])
    skipped.sort(key=lambda item: item["path"])
    return chosen, skipped


def _read_bytes_checked(path: Path, max_bytes: int) -> bytes:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise BackupError("读取失败：%s（%s）" % (path.name, exc))
    if size > max_bytes:
        raise BackupError("文件过大：%s（%.1fMB）" % (path.name, size / 1048576.0))
    try:
        return path.read_bytes()
    except OSError as exc:
        raise BackupError("读取失败：%s（%s）" % (path.name, exc))


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------

def export_backup_zip(base: Optional[os.PathLike] = None, now: Optional[dt.datetime] = None) -> bytes:
    """把工作台的用户数据打成 zip 字节返回（不落盘，不包含任何密钥 / Cookie）。"""
    base_p = _base_path(base)
    stamp = _now(now)
    root = BACKUP_ROOT_PREFIX + stamp.strftime("%Y%m%d-%H%M%S")

    files, warnings = _collect_user_files(base_p)
    chosen, skipped = _plan_backup_files(files)

    manifest = {
        "format": BACKUP_FORMAT,
        "version": BACKUP_VERSION,
        "app": "求职工作台",
        "created_at": stamp.isoformat(timespec="seconds"),
        "root": root,
        "file_count": len(chosen),
        "total_bytes": sum(item[2] for item in chosen),
        "skipped": skipped,
        "warnings": warnings,
        "excluded": EXCLUDED_ITEMS,
        "note": "这是求职工作台的全量用户数据备份；不含 AI 配置 / 采集令牌 / 浏览器 Cookie。",
    }

    buf = io.BytesIO()
    try:
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.writestr(root + "/manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            for rel, path, size in chosen:
                raw = _read_bytes_checked(path, MAX_FILE_BYTES)
                zf.writestr(root + "/" + rel, raw)
    except OSError as exc:
        raise BackupError("打包备份失败：%s" % exc)

    data = buf.getvalue()
    if len(data) > MAX_BACKUP_BYTES + 2 * 1024 * 1024:
        raise BackupError("压缩后的备份超过 50MB 上限，请先清理过大的文件。")
    # SEC-04：轻量往返校验，确认刚生成的包能被本应用的摘要/恢复约定读回。
    # 条目预算已在 _plan_backup_files 里扣除 manifest；这里直接核对 zip 成员与清单。
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
    except (zipfile.BadZipFile, OSError) as exc:
        raise BackupError("备份打包后无法重新读取：%s" % exc)
    if len(infos) > MAX_ZIP_ENTRIES:
        raise BackupError(
            "备份包含 %d 个 ZIP 条目，超过上限 %d；已取消导出。" % (
                len(infos), MAX_ZIP_ENTRIES)
        )
    summary = backup_summary(data)
    if summary["file_count"] != len(chosen):
        raise BackupError(
            "备份打包后校验失败：清单记录 %d 个文件，实际 %d 个。" % (
                len(chosen), summary["file_count"])
        )
    return data


# ---------------------------------------------------------------------------
# 摘要
# ---------------------------------------------------------------------------

def _read_zip_source(zip_or_path: Any) -> bytes:
    if isinstance(zip_or_path, (bytes, bytearray, memoryview)):
        return bytes(zip_or_path)
    if isinstance(zip_or_path, (str, os.PathLike)):
        path = Path(zip_or_path).expanduser()
        if not path.is_file():
            raise BackupError("找不到备份文件：%s" % path)
        size = path.stat().st_size
        if size > MAX_BACKUP_BYTES + 2 * 1024 * 1024:
            raise BackupError("备份文件超过 50MB 上限。")
        try:
            return path.read_bytes()
        except OSError as exc:
            raise BackupError("读取备份文件失败：%s" % exc)
    raise BackupError("备份内容必须是 zip 字节或文件路径。")


def _is_zip_junk(name: str) -> bool:
    norm = name.replace("\\", "/")
    parts = norm.split("/")
    last = parts[-1] if parts else ""
    return ("__MACOSX" in parts or last == ".DS_Store" or last == "Thumbs.db"
            or (last.startswith("._") and last != ""))


def _strip_common_root(names: Sequence[str]) -> str:
    files = [n for n in names if n and not n.endswith("/") and not _is_zip_junk(n)]
    firsts = {n.replace("\\", "/").split("/", 1)[0] for n in files}
    if len(firsts) == 1:
        only = next(iter(firsts))
        if "/" in files[0].replace("\\", "/") and only not in ("data", "profile", "manifest.json"):
            return only + "/"
    return ""


def backup_summary(zip_or_path: Any) -> Dict[str, Any]:
    """读取备份 zip（bytes 或路径）并返回摘要；不落盘、不执行任何内容。"""
    data = _read_zip_source(zip_or_path)
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise BackupError("这不是有效的 zip 备份文件：%s" % exc)

    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        names = [i.filename for i in infos if not _is_zip_junk(i.filename)]
        root = _strip_common_root(names)
        manifest: Dict[str, Any] = {}
        files: List[Dict[str, Any]] = []
        for info in infos:
            if _is_zip_junk(info.filename):
                continue
            name = info.filename.replace("\\", "/")
            if root and name.startswith(root):
                rel = name[len(root):]
            else:
                rel = name
            if rel == "manifest.json":
                try:
                    obj = json.loads(zf.read(info).decode("utf-8"))
                    if isinstance(obj, dict):
                        manifest = obj
                except Exception:
                    manifest = {}
                continue
            files.append({"path": rel, "size": int(info.file_size)})

    warnings: List[str] = []
    if not manifest:
        warnings.append("备份里没有可读的 manifest.json，以下按文件名统计。")
    if manifest and manifest.get("format") not in (None, BACKUP_FORMAT):
        warnings.append("备份格式标记不是 jobkit-backup，可能不是本工作台生成的备份。")
    file_count = len(files)
    total_bytes = sum(f["size"] for f in files)
    if manifest.get("file_count") is not None and manifest.get("file_count") != file_count:
        warnings.append("manifest 记录的文件数与实际不一致：%s / %s" % (manifest.get("file_count"), file_count))

    created_at = manifest.get("created_at") if isinstance(manifest.get("created_at"), str) else ""
    if not created_at:
        stamps = []
        for info in infos:
            try:
                stamps.append(dt.datetime(*info.date_time).isoformat(timespec="seconds"))
            except Exception:
                pass
        created_at = max(stamps) if stamps else ""

    manifest_skipped = manifest.get("skipped") if isinstance(manifest.get("skipped"), list) else []
    files.sort(key=lambda item: item["path"])
    return {
        "ok": True,
        "format": manifest.get("format") or "",
        "version": manifest.get("version"),
        "created_at": created_at,
        "root": root.rstrip("/") or manifest.get("root") or "",
        "file_count": file_count,
        "total_bytes": total_bytes,
        "zip_bytes": len(data),
        "files": files,
        "categories": _categories([(f["path"], f["size"]) for f in files]),
        "skipped": manifest_skipped,
        "warnings": warnings + ([str(w) for w in manifest.get("warnings", [])]
                                if isinstance(manifest.get("warnings"), list) else []),
        "excluded": manifest.get("excluded") if isinstance(manifest.get("excluded"), list) else EXCLUDED_ITEMS,
    }


# ---------------------------------------------------------------------------
# 恢复：校验 & 解包到内存（先完整验收，再写盘）
# ---------------------------------------------------------------------------

def _normalize_zip_name(raw: str) -> Tuple[str, bool]:
    """返回 (规范化名字, 是否目录)。拒绝一切越界/可疑写法。"""
    if not isinstance(raw, str) or not raw:
        raise BackupError("zip 中有空文件名。")
    if "\x00" in raw or "\\" in raw:
        raise BackupError("zip 中包含非法路径（反斜杠或空字节）：%r" % raw)
    if raw.startswith("/") or _WIN_ABS_RE.match(raw):
        raise BackupError("zip 中包含绝对路径，已拒绝：%s" % raw)
    is_dir = raw.endswith("/")
    name = raw[:-1] if is_dir else raw
    parts = name.split("/")
    if any(p == "" for p in parts):
        raise BackupError("zip 中包含异常的空路径段：%s" % raw)
    if any(p in ("..", ".") for p in parts):
        raise BackupError("zip 中包含越界路径（.. 或 .），已拒绝：%s" % raw)
    return name, is_dir


def _prepare_restore(zip_bytes: bytes) -> Dict[str, Any]:
    """校验 zip 并读出全部用户文件到内存。不改磁盘。"""
    if not isinstance(zip_bytes, (bytes, bytearray, memoryview)):
        raise BackupError("恢复内容必须是 zip 字节。")
    data = bytes(zip_bytes)
    if not data:
        raise BackupError("上传的备份是空文件。")
    if len(data) > MAX_BACKUP_BYTES + 2 * 1024 * 1024:
        raise BackupError("备份文件超过 50MB 上限。")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise BackupError("这不是有效的 zip 备份文件：%s" % exc)

    skipped: List[Dict[str, Any]] = []
    warnings: List[str] = []
    manifest: Dict[str, Any] = {}
    root = ""

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise BackupError("zip 条目数超过 %d 个上限。" % MAX_ZIP_ENTRIES)

        normalized: List[Tuple[zipfile.ZipInfo, str, bool]] = []
        for info in infos:
            name, is_dir = _normalize_zip_name(info.filename)
            if info.flag_bits & 0x1:
                raise BackupError("不支持加密的 zip，请导出未加密的备份。")
            mode = (info.external_attr >> 16) & 0xFFFF
            if mode and stat.S_ISLNK(mode):
                raise BackupError("zip 中包含符号链接，已拒绝：%s" % info.filename)
            if is_dir:
                skipped.append({"path": info.filename, "reason": "目录条目"})
                continue
            if _is_zip_junk(info.filename):
                skipped.append({"path": info.filename, "reason": "系统垃圾文件"})
                continue
            normalized.append((info, name, is_dir))

        # 去掉一个共同的顶层目录（jobkit-backup-.../）
        file_names = [n for _, n, d in normalized if not d]
        if file_names:
            firsts = {n.split("/", 1)[0] for n in file_names}
            if len(firsts) == 1:
                only = next(iter(firsts))
                has_nested = all("/" in n for n in file_names)
                if has_nested and only not in ("data", "profile", "manifest.json"):
                    root = only
        prefix = root + "/" if root else ""

        seen: set = set()
        declared_bytes = 0
        actual_bytes = 0
        files: List[Tuple[str, bytes]] = []

        for info, name, _is_dir in normalized:
            if prefix:
                if not name.startswith(prefix):
                    raise BackupError("zip 中同时存在多种顶层结构，无法安全恢复：%s" % name)
                rel = name[len(prefix):]
            else:
                rel = name

            if rel == "manifest.json":
                if rel in seen:
                    raise BackupError("zip 中存在重复文件：manifest.json")
                seen.add(rel)
                raw = _read_zip_entry(zf, info, MAX_FILE_BYTES)
                try:
                    obj = json.loads(raw.decode("utf-8"))
                    if isinstance(obj, dict):
                        manifest = obj
                except Exception:
                    raise BackupError("manifest.json 不是有效的 JSON。")
                skipped.append({"path": info.filename, "reason": "备份清单（不写入数据）"})
                continue

            if not _is_allowed_rel(rel):
                raise BackupError("备份包含不在恢复白名单内的文件，已拒绝：%s" % rel)
            if rel in seen:
                raise BackupError("zip 中存在重复文件：%s" % rel)
            seen.add(rel)

            if info.file_size > MAX_FILE_BYTES:
                raise BackupError("备份中的单个文件超过 20MB 上限：%s" % rel)
            declared_bytes += info.file_size
            if declared_bytes > MAX_BACKUP_BYTES:
                raise BackupError("备份解压后的总大小超过 50MB 上限。")
            raw = _read_zip_entry(zf, info, MAX_FILE_BYTES)
            actual_bytes += len(raw)
            if actual_bytes > MAX_BACKUP_BYTES:
                raise BackupError("备份解压后的总大小超过 50MB 上限。")

            if rel.lower().endswith(".json"):
                try:
                    json.loads(raw.decode("utf-8-sig"))
                except Exception as exc:
                    raise BackupError("备份中的 JSON 无法解析，已取消恢复：%s（%s）" % (rel, exc))
            files.append((rel, raw))

    if not files:
        raise BackupError("备份里没有可以恢复的用户数据文件。")

    if manifest:
        if manifest.get("format") not in (None, BACKUP_FORMAT):
            warnings.append("备份格式标记不是 jobkit-backup，已按文件内容校验后继续。")
        m_skipped = manifest.get("skipped")
        if isinstance(m_skipped, list) and m_skipped:
            warnings.append("这份备份生成时跳过了 %d 个文件（多为过大的 PDF）：%s" % (
                len(m_skipped),
                "；".join(str(x.get("path", "")) for x in m_skipped[:5] if isinstance(x, dict)),
            ))
        m_warn = manifest.get("warnings")
        if isinstance(m_warn, list):
            warnings.extend(str(x) for x in m_warn[:20])

    files.sort(key=lambda item: item[0])
    return {
        "files": files,
        "skipped": skipped,
        "warnings": warnings,
        "manifest": manifest,
        "root": root,
        "total_bytes": actual_bytes,
    }


def _read_zip_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    try:
        with zf.open(info, "r") as handle:
            raw = handle.read(limit + 1)
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError) as exc:
        raise BackupError("读取 zip 条目失败：%s（%s）" % (info.filename, exc))
    if len(raw) > limit:
        raise BackupError("zip 条目解压后超过上限：%s" % info.filename)
    if len(raw) != info.file_size:
        raise BackupError("zip 条目大小不一致（可能已损坏）：%s" % info.filename)
    return raw


# ---------------------------------------------------------------------------
# SEC-02 / SEC-11：恢复前快照的完整性验证
# ---------------------------------------------------------------------------

def _affected_scopes(files: Sequence[Tuple[str, bytes]]) -> List[str]:
    return sorted({"/".join(rel.split("/")[:2]) for rel, _raw in files})


def _merge_required_files(base: Path, files: Sequence[Tuple[str, bytes]]) -> Dict[str, int]:
    """merge 会覆盖的现有普通文件（相对路径 -> 字节数）。"""
    required: Dict[str, int] = {}
    for rel, _raw in files:
        target = base / rel
        if target.is_symlink():
            raise BackupError("合并目标文件是符号链接，无法安全覆盖，已取消：%s" % rel)
        if not target.exists():
            continue
        if target.is_dir():
            raise BackupError("目标路径冲突：%s 当前是目录，不能覆盖成文件。" % rel)
        if target.is_file():
            try:
                required[rel] = target.stat().st_size
            except OSError as exc:
                raise BackupError("读取现有文件失败，无法保全：%s（%s）" % (rel, exc))
    return required


def _replace_required_files(base: Path, files: Sequence[Tuple[str, bytes]]) -> Dict[str, int]:
    """replace 会随整个 scope 被移走 / 覆盖的现有普通文件。"""
    required: Dict[str, int] = {}
    for scope in _affected_scopes(files):
        target = base / scope
        if target.is_symlink():
            raise BackupError("替换目标 scope 是符号链接，无法安全替换，已取消：%s" % scope)
        if not target.exists():
            continue
        if target.is_file():
            try:
                required[scope] = target.stat().st_size
            except OSError as exc:
                raise BackupError("读取现有文件失败，无法保全：%s（%s）" % (scope, exc))
            continue
        if not target.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
            dpath = Path(dirpath)
            kept: List[str] = []
            for d in sorted(dirnames):
                p = dpath / d
                if p.is_symlink():
                    raise BackupError(
                        "替换目标内包含符号链接，快照无法完整保全，已取消：%s"
                        % p.relative_to(base).as_posix())
                if _is_temp_name(d) or d in _SKIP_DIRS:
                    continue
                kept.append(d)
            dirnames[:] = kept
            for fn in sorted(filenames):
                p = dpath / fn
                if p.is_symlink():
                    raise BackupError(
                        "替换目标内包含符号链接，快照无法完整保全，已取消：%s"
                        % p.relative_to(base).as_posix())
                if _is_temp_name(fn):
                    continue
                try:
                    if not p.is_file():
                        continue
                    size = p.stat().st_size
                except OSError as exc:
                    raise BackupError(
                        "读取现有文件失败，无法保全：%s（%s）"
                        % (p.relative_to(base).as_posix(), exc))
                required[p.relative_to(base).as_posix()] = size
    return required


def _precheck_snapshot_coverage(base: Path, required: Dict[str, int], mode: str) -> None:
    """在写盘前确认：标准恢复前快照会收录所有将被覆盖 / 移除的普通文件。"""
    if not required:
        return
    files, _warnings = _collect_user_files(base)
    try:
        chosen, _skipped = _plan_backup_files(files)
    except BackupError as exc:
        raise BackupError(
            "恢复已取消：当前数据无法生成完整快照（%s）；原目录未改动。" % exc)
    covered = {rel: size for rel, _path, size in chosen}
    missing = [(rel, size) for rel, size in sorted(required.items())
               if covered.get(rel) != size]
    if not missing:
        return
    shown = "；".join("%s（%.1fMB）" % (rel, size / 1048576.0) for rel, size in missing[:8])
    more = "" if len(missing) <= 8 else " 等 %d 个文件" % len(missing)
    action = "替换" if mode == "replace" else "合并"
    raise BackupError(
        "恢复已取消：以下将被%s覆盖或移除的文件无法由恢复前快照完整保全：%s%s。"
        "可能超过单文件 20MB / 总大小 50MB / ZIP 条目上限，或不在备份清单内。"
        "请先移走或缩小这些文件后重试；原目录未改动。" % (action, shown, more)
    )


def _verify_snapshot(base: Path, snapshot_rel: str, required: Dict[str, int]) -> None:
    """打开刚生成的快照，逐项确认将被覆盖 / 移除的文件都在快照中且 CRC 可读。"""
    if not required:
        return
    path = base / snapshot_rel
    try:
        with zipfile.ZipFile(path, "r") as zf:
            bad = zf.testzip()
            if bad is not None:
                raise BackupError("恢复前快照 CRC 校验失败：%s" % bad)
            prefix = ""
            for info in zf.infolist():
                if info.filename.endswith("/manifest.json"):
                    prefix = info.filename[:-len("manifest.json")]
                    break
            if not prefix:
                raise BackupError("恢复前快照缺少 manifest.json")
            got: Dict[str, int] = {}
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name = info.filename
                if not name.startswith(prefix):
                    continue
                rel = name[len(prefix):]
                if rel == "manifest.json":
                    continue
                got[rel] = int(info.file_size)
    except BackupError:
        raise
    except (zipfile.BadZipFile, OSError) as exc:
        raise BackupError(
            "恢复已取消：恢复前快照校验失败（%s）；原目录未改动。" % exc)
    missing = [rel for rel, size in sorted(required.items()) if got.get(rel) != size]
    if missing:
        raise BackupError(
            "恢复已取消：恢复前快照未完整收录将被覆盖或移除的文件（%s）；"
            "原目录未改动，快照保留在 %s 供排查。"
            % ("、".join(missing[:8]), snapshot_rel)
        )


# ---------------------------------------------------------------------------
# FUNC-02：active / trash 同 id 双写检查
# ---------------------------------------------------------------------------

def _job_ids_from_restore_files(files: Sequence[Tuple[str, bytes]]) -> Tuple[set, set]:
    active: set = set()
    trash: set = set()
    for rel, _raw in files:
        parts = rel.split("/")
        if (len(parts) == 3 and parts[0] == "data" and parts[1] == "jobs"
                and parts[2].endswith(".json") and len(parts[2]) > 5):
            active.add(parts[2][:-5])
        elif (len(parts) == 4 and parts[0] == "data" and parts[1] == "trash"
              and parts[2] == "jobs" and parts[3].endswith(".json")
              and len(parts[3]) > 5):
            trash.add(parts[3][:-5])
    return active, trash


def _dir_job_ids(directory: Path) -> set:
    if not directory.is_dir() or directory.is_symlink():
        return set()
    ids: set = set()
    try:
        for p in directory.iterdir():
            if p.name.endswith(".json") and p.is_file():
                ids.add(p.name[:-5])
    except OSError:
        return ids
    return ids


def _current_job_ids(base: Path) -> Tuple[set, set]:
    return (_dir_job_ids(base / "data" / "jobs"),
            _dir_job_ids(base / "data" / "trash" / "jobs"))


def _active_trash_conflicts(base: Path, files: Sequence[Tuple[str, bytes]], mode: str) -> List[str]:
    """恢复后若产生 active 与 trash 同 id，且该 id 由本次备份带入，则返回冲突 id。

    只阻止本次恢复“写入或覆盖”造成的双写；当前已经存在、且本次备份完全不涉及的
    旧冲突不阻断其它数据的恢复。merge / replace 都按恢复后的最终集合判断。
    """
    backup_active, backup_trash = _job_ids_from_restore_files(files)
    curr_active, curr_trash = _current_job_ids(base)
    touched = backup_active | backup_trash
    if mode == "merge":
        final_active = curr_active | backup_active
        final_trash = curr_trash | backup_trash
    else:
        scopes = set(_affected_scopes(files))
        final_active = backup_active if "data/jobs" in scopes else curr_active
        final_trash = backup_trash if "data/trash" in scopes else curr_trash
    return sorted((final_active & final_trash) & touched)


def _raise_active_trash_conflict(conflicts: Sequence[str]) -> None:
    shown = "、".join(conflicts[:12])
    more = "" if len(conflicts) <= 12 else " 等 %d 个岗位" % len(conflicts)
    raise BackupConflictError(
        "恢复已取消：以下岗位会同时在岗位库和回收站中（%s%s），"
        "本应用不允许同一岗位双份。请先整理岗位库与回收站，使同一岗位只保留一份；"
        "或改用不含这些冲突岗位的备份 / 能避免双写的恢复模式后重试。"
        "当前岗位库、回收站与备份均未改动。" % (shown, more),
        conflicts,
    )


# ---------------------------------------------------------------------------
# 恢复：快照、落盘、替换
# ---------------------------------------------------------------------------

def _snapshot(base: Path, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    bdir = base / "data" / "backups"
    bdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    # SEC-11：目录与文件都强制私有权限，不依赖进程 umask。
    if bdir.is_symlink():
        raise BackupError("快照目录 data/backups 是符号链接，出于安全考虑不执行恢复。")
    try:
        os.chmod(bdir, 0o700)
    except OSError:
        pass
    stamp = _now(now)
    stem = "pre-restore-" + stamp.strftime("%Y%m%d-%H%M%S")
    target = bdir / (stem + ".zip")
    n = 1
    while target.exists():
        target = bdir / ("%s-%d.zip" % (stem, n))
        n += 1
    data = export_backup_zip(base, now=stamp)
    fd, tmp_name = tempfile.mkstemp(prefix="." + target.name + ".", suffix=".tmp", dir=str(bdir))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
        os.chmod(target, 0o600)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return {
        "path": target.relative_to(base).as_posix(),
        "bytes": len(data),
        "created_at": stamp.isoformat(timespec="seconds"),
    }


def _check_destination_conflicts(base: Path, files: List[Tuple[str, bytes]]) -> None:
    """merge 前检查：父级不能是普通文件，也不能有符号链接目录。"""
    for rel, _raw in files:
        target = base / rel
        parent = target.parent
        while parent != base and parent != parent.parent:
            if parent.is_symlink():
                raise BackupError("目标路径包含符号链接，已拒绝写入：%s" % parent.relative_to(base).as_posix())
            if parent.exists() and not parent.is_dir():
                raise BackupError("目标路径冲突：%s 当前是文件，无法放入 %s" % (
                    parent.relative_to(base).as_posix(), rel))
            parent = parent.parent


def _check_base_dirs(base: Path) -> None:
    for name in ("data", "profile"):
        entry = base / name
        if entry.is_symlink():
            raise BackupError("工作台的 %s 目录是符号链接，出于安全考虑不执行恢复。" % name)


def _atomic_write(path: Path, raw: bytes) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".restore-tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _apply_merge(base: Path, staging: Path, files: List[Tuple[str, bytes]]) -> None:
    for rel, _raw in files:
        src = staging / rel
        dst = base / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(dst, src.read_bytes())


def _apply_replace(base: Path, staging: Path, files: List[Tuple[str, bytes]]) -> List[str]:
    """替换备份中出现过的顶层 scope（data/<name> 或 profile/<name>）。

    先把旧 scope 移到回滚区，再把 staging 的同名 scope 原子移入；中途任一步失败
    则撤销已完成的 scope。回滚区在 base 内，同一文件系统。
    """
    scopes = sorted({"/".join(rel.split("/")[:2]) for rel, _ in files})
    rollback = Path(tempfile.mkdtemp(prefix=".jobkit-rollback-", dir=str(base)))
    applied: List[str] = []
    try:
        for scope in scopes:
            target = base / scope
            old = rollback / scope
            if target.exists() or target.is_symlink():
                old.parent.mkdir(parents=True, exist_ok=True)
                os.replace(target, old)
            src = staging / scope
            target.parent.mkdir(parents=True, exist_ok=True)
            if not src.exists():
                raise BackupError("恢复暂存区缺少 scope：%s" % scope)
            os.replace(src, target)
            applied.append(scope)
        return scopes
    except Exception as exc:
        # 只自救 data/ 与 profile/ 下的白名单 scope，不大范围动 base
        # 对“旧 scope 已移走、新 scope 还没换入”的那一步也要把旧文件换回去
        for scope in reversed(scopes):
            target = base / scope
            if scope in applied:
                try:
                    if target.is_dir() and not target.is_symlink():
                        shutil.rmtree(target)
                    elif target.exists() or target.is_symlink():
                        target.unlink()
                except OSError:
                    pass
            old = rollback / scope
            if old.exists() or old.is_symlink():
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(old, target)
                except OSError:
                    pass
        raise BackupError("替换恢复中途失败，已尽量回滚：%s" % exc)
    finally:
        shutil.rmtree(rollback, ignore_errors=True)


def restore_backup_zip(
    data: bytes,
    mode: str = "merge",
    dry_run: bool = False,
    base: Optional[os.PathLike] = None,
) -> Dict[str, Any]:
    """恢复备份 zip。

    mode="merge"   覆盖备份里有的同名文件，保留当前多出来的用户数据。
    mode="replace" 只把备份里出现的 scope（如 data/jobs、profile/resume_library）
                   整体替换；其它未出现的目录 / 文件不动，密钥与 Cookie 永远不动。
    dry_run=True   只做完整校验与统计，不写快照、不写数据。

    实际恢复（dry_run=False）先持 ``jobkit_trash.LOCK``，再持本模块原有的
    ``_RESTORE_LOCK``；在第一次写盘前递增该 base 的恢复代际（失败不回滚）。
    dry_run 只持 ``_RESTORE_LOCK``，不递增代际。
    """
    if mode not in ("merge", "replace"):
        raise BackupError("mode 只能是 merge 或 replace。")
    base_p = _base_path(base)

    with contextlib.ExitStack() as locks:
        if not dry_run:
            locks.enter_context(jtrash.LOCK)
        locks.enter_context(_RESTORE_LOCK)
        prepared = _prepare_restore(data)
        files = prepared["files"]
        summary = {
            "ok": True,
            "mode": mode,
            "dry_run": bool(dry_run),
            "restored_files": len(files),
            "restored_bytes": int(prepared["total_bytes"]),
            "skipped": prepared["skipped"],
            "warnings": list(prepared["warnings"]),
            "categories": _categories([(rel, len(raw)) for rel, raw in files]),
            "scopes": sorted({"/".join(rel.split("/")[:2]) for rel, _ in files}),
            "created_at": prepared["manifest"].get("created_at") if isinstance(prepared["manifest"], dict) else "",
            "snapshot": None,
            "requires_reload": True,
        }

        # FUNC-02：active 与 trash 同 id 双写必须在写任何文件之前拦截（dry_run 同样提示）。
        conflicts = _active_trash_conflicts(base_p, files, mode)
        if conflicts:
            _raise_active_trash_conflict(conflicts)

        if dry_run:
            summary["message"] = "校验通过，未写入任何文件（dry run）。"
            return summary

        _check_base_dirs(base_p)
        if mode == "merge":
            _check_destination_conflicts(base_p, files)
            required = _merge_required_files(base_p, files)
        else:
            required = _replace_required_files(base_p, files)
        # SEC-02：先确认现有文件能被恢复前快照完整保全，再递增代际 / 写快照。
        _precheck_snapshot_coverage(base_p, required, mode)
        _bump_restore_epoch(base_p)
        base_p.mkdir(parents=True, exist_ok=True)

        snapshot = _snapshot(base_p)
        summary["snapshot"] = snapshot
        # 对实际生成的快照再核验一次：文件缺失 / CRC 异常时原目录未动。
        _verify_snapshot(base_p, snapshot["path"], required)

        staging = Path(tempfile.mkdtemp(prefix=".jobkit-restore-", dir=str(base_p)))
        try:
            for rel, raw in files:
                dst = staging / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(raw)

            if mode == "merge":
                _apply_merge(base_p, staging, files)
            else:
                _apply_replace(base_p, staging, files)
        except BackupError:
            raise
        except OSError as exc:
            raise BackupError(
                "写入恢复文件失败：%s；恢复前数据已快照到 %s，可再次用 replace 恢复。" % (
                    exc, snapshot.get("path", ""))
            )
        finally:
            shutil.rmtree(staging, ignore_errors=True)

        summary["message"] = (
            "恢复完成，写入 %d 个文件（%.1fKB）。请刷新页面加载新数据。" % (
                len(files), prepared["total_bytes"] / 1024.0)
        )
        return summary


def _bump_restore_epoch(base: Path) -> int:
    """递增某工作台（已解析的 base）的恢复代际。

    调用方必须同时持有 ``jobkit_trash.LOCK`` 与 ``_RESTORE_LOCK``。
    它在第一次写盘（创建 base 目录、恢复前快照、落盘）之前调用；递增不回滚：
    一旦跨过此点，即使后续创建目录、快照或落盘失败，代际也保持增加。
    """
    key = str(base)
    value = _RESTORE_EPOCH.get(key, 0) + 1
    _RESTORE_EPOCH[key] = value
    return value


def restore_epoch(base: Optional[os.PathLike] = None) -> int:
    """返回某工作台当前进程内的备份恢复代际（只读，不写盘）。

    键是 ``base`` 解析后的路径；未发生过恢复时返回 0。记录只存在当前进程内，
    进程重启后归零。读取在 ``jobkit_trash.LOCK`` 下进行，与实际恢复、回收等
    持锁操作串行，因此恢复进行中调用会等待其完成后再返回新代际。
    """
    key = str(_base_path(base))
    with jtrash.LOCK:
        return int(_RESTORE_EPOCH.get(key, 0))


# ---------------------------------------------------------------------------
# 扩展 zip
# ---------------------------------------------------------------------------

def extension_zip() -> bytes:
    """把 extension/ 打包成 zip（根目录 jobkit-extension/），供下载后解压加载。"""
    ext = EXTENSION_DIR
    manifest_path = ext / "manifest.json"
    if not manifest_path.is_file():
        raise BackupError("找不到 Chrome 扩展目录（extension/manifest.json）。")
    try:
        manifest = json.loads(manifest_path.read_text("utf-8"))
    except Exception as exc:
        raise BackupError("扩展 manifest.json 无法解析：%s" % exc)
    if not isinstance(manifest, dict) or manifest.get("manifest_version") != 3:
        raise BackupError("扩展 manifest.json 不是合法的 Manifest V3。")

    buf = io.BytesIO()
    count = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for dirpath, dirnames, filenames in os.walk(ext, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not _is_temp_name(d) and d not in _SKIP_DIRS)
            for fn in sorted(filenames):
                if _is_temp_name(fn):
                    continue
                p = Path(dirpath) / fn
                if p.is_symlink() or not p.is_file():
                    continue
                rel = p.relative_to(ext).as_posix()
                raw = _read_bytes_checked(p, MAX_FILE_BYTES)
                zf.writestr("jobkit-extension/" + rel, raw)
                count += 1
    if count == 0:
        raise BackupError("扩展目录是空的。")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 只读状态 / 健康检查
# ---------------------------------------------------------------------------

def _scan_jobs(base: Path) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    jobs: List[Dict[str, Any]] = []
    invalid: List[Dict[str, str]] = []
    jobs_dir = base / "data" / "jobs"
    if not jobs_dir.is_dir():
        return jobs, invalid
    for path in sorted(jobs_dir.glob("*.json"), key=lambda p: p.name):
        try:
            obj = json.loads(path.read_text("utf-8"))
        except Exception as exc:
            invalid.append({"file": "data/jobs/" + path.name, "error": str(exc)})
            continue
        if isinstance(obj, dict):
            jobs.append(obj)
        else:
            invalid.append({"file": "data/jobs/" + path.name, "error": "JSON 顶层不是对象"})
    return jobs, invalid


def _safe_resume_id(value: Any) -> str:
    if isinstance(value, str) and value and "/" not in value and "\\" not in value and ".." not in value:
        return value
    return ""


def _active_resume_info(base: Path) -> Optional[Dict[str, Any]]:
    """只读推导当前在线简历，不调用会写 index 的 jobkit_resume_lib。"""
    lib = base / "profile" / "resume_library"
    active_id = ""
    try:
        index = json.loads((lib / "index.json").read_text("utf-8"))
        if isinstance(index, dict):
            active_id = _safe_resume_id(index.get("active_id"))
    except Exception:
        pass
    if not active_id and lib.is_dir():
        candidates = sorted(lib.glob("res-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if candidates:
            active_id = candidates[0].stem
    if active_id:
        path = lib / (active_id + ".json")
        if path.is_file():
            try:
                obj = json.loads(path.read_text("utf-8"))
            except Exception:
                obj = None
            if isinstance(obj, dict):
                return {
                    "id": active_id,
                    "name": str(obj.get("name") or active_id),
                    "status": str(obj.get("status") or ""),
                    "updated_at": str(obj.get("updated_at") or ""),
                    "source_filename": str(obj.get("source_filename") or ""),
                }
    master = base / "profile" / "主简历.md"
    if master.is_file():
        try:
            text = master.read_text("utf-8", errors="replace")
        except OSError:
            text = ""
        if text.strip() and "PLACEHOLDER" not in text and "主简历尚未导入" not in text:
            return {"id": "", "name": "主简历.md（旧版镜像）", "status": "", "updated_at": "", "source_filename": ""}
    return None


def _list_backups(base: Path, limit: int = 5) -> List[Dict[str, Any]]:
    bdir = base / "data" / "backups"
    if not bdir.is_dir():
        return []
    found: List[Dict[str, Any]] = []
    for path in bdir.glob("*.zip"):
        if path.name.startswith("."):
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        found.append({
            "name": path.name,
            "path": path.relative_to(base).as_posix(),
            "bytes": st.st_size,
            "kind": "pre-restore" if path.name.startswith("pre-restore-") else "backup",
            "created_at": dt.datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds"),
        })
    found.sort(key=lambda item: (item["created_at"], item["name"]), reverse=True)
    return found[:limit]


def _extension_version() -> str:
    try:
        manifest = json.loads((EXTENSION_DIR / "manifest.json").read_text("utf-8"))
        return str(manifest.get("version") or "0.0.0")
    except Exception:
        return "0.0.0"


def tools_state(base: Optional[os.PathLike] = None) -> Dict[str, Any]:
    """给 /tools 页面用的只读状态汇总（绝不含任何密钥值）。"""
    base_p = _base_path(base)
    jobs, invalid_jobs = _scan_jobs(base_p)
    status_counts = Counter(str(j.get("status") or "待评估") for j in jobs)
    by_status = [
        {"status": name, "count": count}
        for name, count in sorted(status_counts.items(), key=lambda kv: (-kv[1], str(kv[0])))
    ]
    last_updated = ""
    for job in jobs:
        stamp = job.get("updated_at") or job.get("last_seen_at") or job.get("created_at") or ""
        if isinstance(stamp, str) and stamp > last_updated:
            last_updated = stamp

    warnings: List[str] = []
    for item in invalid_jobs[:10]:
        warnings.append("岗位文件解析失败：%s" % item["file"])

    files, collect_warnings = _collect_user_files(base_p)
    warnings.extend(collect_warnings)
    try:
        chosen, skipped = _plan_backup_files(files)
        backup_error = ""
    except BackupError as exc:
        chosen, skipped, backup_error = [], [], str(exc)
        warnings.append(str(exc))

    scope = {
        "files": len(chosen),
        "bytes": sum(item[2] for item in chosen),
        "limit_bytes": MAX_BACKUP_BYTES,
        "categories": _categories([(rel, size) for rel, _p, size in chosen]),
        "skipped": skipped,
        "error": backup_error,
    }
    backups = _list_backups(base_p)
    backup = {
        "scope": scope,
        "latest": backups[0] if backups else None,
        "history": backups,
        "excluded": EXCLUDED_ITEMS,
    }

    script = str((MODULE_DIR / "mcp_server.py").resolve())
    try:
        import mcp_server as _mcp  # 只读、无副作用；没有该文件时也要能降级
        tool_defs = [
            {"name": str(t.get("name", "")), "description": str(t.get("description", ""))}
            for t in getattr(_mcp, "TOOLS", [])
        ]
    except Exception as exc:
        tool_defs = []
        warnings.append("MCP 工具清单读取失败：%s" % exc)

    resume = _active_resume_info(base_p)
    return {
        "ok": True,
        "generated_at": _now().isoformat(timespec="seconds"),
        "jobs": {"total": len(jobs), "by_status": by_status, "last_updated_at": last_updated},
        "active_resume": resume,
        "backup": backup,
        "mcp": {
            "command": "python3 mcp_server.py",
            "script": script,
            "transport": "stdio",
            "config": {"mcpServers": {"jobkit": {"command": "python3", "args": [script]}}},
            "tools": tool_defs,
        },
        "extension": {
            "version": _extension_version(),
            "directory": str((MODULE_DIR / "extension").resolve()),
            "zip_name": EXTENSION_ZIP_NAME,
            "download": "/api/extension.zip",
            "workbench_url": "http://127.0.0.1:8765",
        },
        "warnings": warnings,
    }


def health_report(base: Optional[os.PathLike] = None) -> Dict[str, Any]:
    """轻量只读体检：JSON 是否可解析、当前简历、备份、容量。"""
    base_p = _base_path(base)
    files, warnings = _collect_user_files(base_p)
    invalid: List[Dict[str, str]] = []
    checked = 0
    for rel, path, _size in files:
        if not rel.lower().endswith(".json"):
            continue
        checked += 1
        try:
            json.loads(path.read_text("utf-8"))
        except Exception as exc:
            invalid.append({"path": rel, "error": str(exc)})
    jobs, invalid_jobs = _scan_jobs(base_p)
    for item in invalid_jobs:
        if not any(x["path"] == item["file"] for x in invalid):
            checked += 1
            invalid.append({"path": item["file"], "error": item["error"]})
    resume = _active_resume_info(base_p)
    backups = _list_backups(base_p, limit=100)
    total = sum(item[2] for item in files)
    issues: List[str] = []
    if invalid:
        issues.append("有 %d 个 JSON 文件无法解析。" % len(invalid))
    if not resume:
        issues.append("还没有设置当前在线简历。")
    if total > MAX_BACKUP_BYTES:
        issues.append("用户数据超过 50MB 备份上限。")
    return {
        "ok": not issues,
        "generated_at": _now().isoformat(timespec="seconds"),
        "json": {"checked": checked, "invalid": invalid},
        "jobs": {"total": len(jobs), "invalid": len(invalid_jobs)},
        "active_resume": resume,
        "backup": {"count": len(backups), "latest": backups[0] if backups else None},
        "scope": {"files": len(files), "bytes": total, "limit_bytes": MAX_BACKUP_BYTES},
        "issues": issues,
        "warnings": warnings,
    }


__all__ = [
    "BackupError", "BackupConflictError", "MAX_BACKUP_BYTES", "MAX_FILE_BYTES",
    "MAX_ZIP_ENTRIES", "DATA_DENY", "DATA_ALLOWED", "DATA_ALLOWED_DIRS",
    "DATA_ALLOWED_FILES", "export_backup_zip", "backup_summary",
    "restore_backup_zip", "restore_epoch", "extension_zip", "tools_state",
    "health_report",
]
