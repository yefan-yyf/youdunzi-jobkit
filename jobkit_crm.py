#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""求职 CRM + 今日待办 —— 只依赖 Python 3.9+ 标准库。

这一层只负责「求职过程」的数据：联系人、面试轮次、任务、公司档案、资料、
手动活动记录。岗位本体（data/jobs/*.json）始终**只读**，状态变更仍由前端
调用现有 `PUT /api/jobs/<id>`，本模块不会写岗位文件。

存储：
    data/crm/store.json     联系人 / 面试 / 任务 / 公司 / 文档元数据 / 活动
    data/crm/files/         用户上传的资料（≤5MB，白名单扩展名，安全文件名）
    data/reports|resumes|greetings|interview/  现有 AI 产物（只读，派生链接）
    data/trash/jobs/<id>.json  已移入回收站的岗位（只读；由 jobkit_trash 维护）

回收站与岗位关联（只读、绝不移动/恢复岗位文件）：
  * 活跃岗位 = data/jobs/*.json；回收站岗位永远不算活跃岗位。``state["jobs"]``
    只含活跃岗位，回收站岗位单列在 ``state["archived_jobs"]``，也不参与
    ``suggested_companies`` / ``stats.total_jobs`` 等「活跃岗位」口径。
  * 旧 CRM 记录（联系人 / 面试 / 任务 / 资料 / 活动）里指向回收站或失联岗位
    的关联仍可查看、完成、修改；**新建关联或把关联改指向非活跃岗位**会被拒绝，
    提示里会说明岗位在回收站。岗位恢复回 data/jobs 后同一 id 自动重新活跃。
  * 回收站岗位的历史 events 和已有报告/简历等产物仍进入 CRM 时间线/产物列表，
    但都带 ``job_state="trashed"`` / ``job_archived=true`` 标记，不冒充活跃岗位。
  * 旧版联系人表单只渲染活跃岗位的复选框，整表保存时不会提交旧失效关联；为避免
    静默解绑，``update_item("contacts", ...)`` 默认保留原先已关联、现已失效的
    岗位（只允许用 ``remove_linked_job_ids=[...]`` 显式解除）。新加入的岗位仍
    必须是活跃岗位。

并发：与 jobkit_trash 共用同一把 threading.RLock（``_LOCK is jobkit_trash.LOCK``），
外加同目录临时文件 + os.replace 原子写。CRM 的「校验岗位活跃度 → 写盘 / 保存
store」与 jobkit_trash 的移入 / 恢复 / 备份恢复互斥，因此不会出现校验通过后
岗位被移入回收站、却仍新建关联 / 资料的情况。全项目只取这一把锁（RLock 可
重入），不存在两把锁的获取顺序，也就没有锁次序死锁。没有跨进程文件锁；服务
本身是单进程。

测试注入：改模块级 ``DATA_DIR`` / ``JOBS_DIR`` / ``ARTIFACT_DIRS`` /
``TRASH_DIR``，或调用 ``configure(data_dir=..., jobs_dir=..., artifact_dirs=...,
trash_dir=...)``。测试绝不能指向真实 data 目录（tests/test_crm.py 使用临时目录）。

主要接口：
    crm_state(now=None) -> dict
    add_item(kind, data) / update_item(kind, id, patch) / delete_item(kind, id)
    toggle_task(id, done=None) / touch_contact(id, at=None) / add_note(text, job_id)
    save_company(data)
    upload_document(payload) / update_document(id, patch) / delete_document(id)
    document_file(id) / read_document(id)
    today_board(now=None)
    api_get(query=None) / api_post(path, data) / api_http_status(payload)

路由约定（建议在 jobkit.py 里接）：
    GET  /api/crm                 -> api_get(query)
    POST /api/crm/<kind>[/<id>][/<action>]  -> api_post(path, body)
    GET  /api/crm/file/<doc_id>   -> document_file(doc_id) 后按附件下载
POST 的 token 校验、请求大小限制由 jobkit.py 的 Handler 统一做；本模块不碰 token。
"""
from __future__ import annotations

import base64
import binascii
import copy
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import tempfile
import unicodedata
import urllib.parse
from pathlib import Path

import jobkit_trash as jtrash

BASE = Path(__file__).resolve().parent
# 模块级路径 —— 测试可注入
DATA_DIR = BASE / "data" / "crm"
JOBS_DIR = BASE / "data" / "jobs"
TRASH_DIR = BASE / "data" / "trash"
ARTIFACT_DIRS = {
    "report": BASE / "data" / "reports",
    "resume": BASE / "data" / "resumes",
    "greeting": BASE / "data" / "greetings",
    "interview": BASE / "data" / "interview",
}

STATUSES = ["待评估", "已评估", "已投递", "已回复", "面试中", "已拒", "Offer", "不投"]
TASK_PRIORITIES = ["高", "中", "低"]
INTERVIEW_STATUSES = ["待面", "已面", "通过", "未通过", "取消"]
ARTIFACT_KINDS = ("report", "resume", "greeting", "interview")
ARTIFACT_LABELS = {
    "report": "评估报告",
    "resume": "定制简历",
    "greeting": "开场白",
    "interview": "面试准备",
}
ARTIFACT_EXTS = ("md", "html", "pdf")

ALLOWED_DOCUMENT_EXTS = (".pdf", ".doc", ".docx", ".xlsx", ".png", ".jpg", ".jpeg", ".md", ".txt")
MAX_DOCUMENT_BYTES = 5 * 1024 * 1024
DOCUMENT_CATEGORIES = ["简历", "作品集", "证书", "评估", "开场白", "面试", "其他"]
MIME_BY_EXT = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}

SAFE_JOB_ID_RE = re.compile(r"[0-9a-z][0-9a-z-]{5,39}")
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_STORE_KEYS = ("contacts", "interviews", "tasks", "companies", "documents", "activities")
_MAX_ACTIVITIES = 800
TODAY_GROUPS = ["overdue", "today", "next7", "later", "undated"]
TODAY_GROUP_LABELS = {
    "overdue": "逾期",
    "today": "今天",
    "next7": "未来 7 天",
    "later": "更远",
    "undated": "待定",
}
_LABELS = {
    "contacts": "联系人",
    "interviews": "面试",
    "tasks": "任务",
    "companies": "公司档案",
    "documents": "资料",
}
_KIND_ALIASES = {
    "contact": "contacts", "contacts": "contacts",
    "interview": "interviews", "interviews": "interviews",
    "task": "tasks", "tasks": "tasks",
    "company": "companies", "companies": "companies", "companys": "companies",
    "document": "documents", "documents": "documents", "doc": "documents", "docs": "documents",
    "note": "notes", "notes": "notes",
}
_ID_PREFIX = {
    "contacts": "ct",
    "interviews": "itv",
    "tasks": "task",
    "companies": "co",
    "documents": "doc",
    "activities": "act",
}
_APPLIED_STATES = ("已投递", "已回复")
# 与回收站共用同一把可重入锁：CRM 的校验 + 保存与 trash_job / restore_job /
# 备份恢复天然互斥。只存在这一把锁，所有路径都先取它，因此不会出现两把锁
# 交叉等待（例如上传文档时先持 CRM 锁再要回收站锁）的死锁。
_LOCK = jtrash.LOCK


class CrmError(Exception):
    """CRM 层的基类异常；http_status 给路由层做响应码提示。"""

    http_status = 400


class CrmValidationError(CrmError, ValueError):
    http_status = 400


class CrmNotFound(CrmError, LookupError):
    http_status = 404


class CrmConflict(CrmError):
    http_status = 409


class CrmStoreError(CrmError):
    http_status = 500


# ---------------------------------------------------------------------------
# 路径 / 时间 / 小工具
# ---------------------------------------------------------------------------

def configure(data_dir=None, jobs_dir=None, artifact_dirs=None, trash_dir=None):
    """测试或嵌入时注入路径。只改模块级变量，不动任何文件。

    trash_dir 省略时按 data_dir / jobs_dir 推导到同级的 data/trash（与
    jobkit.trash_dir() 的默认布局一致），避免测试误读真实回收站。
    """
    global DATA_DIR, JOBS_DIR, ARTIFACT_DIRS, TRASH_DIR
    if data_dir is not None:
        DATA_DIR = Path(data_dir)
    if jobs_dir is not None:
        JOBS_DIR = Path(jobs_dir)
    if artifact_dirs is not None:
        ARTIFACT_DIRS = {k: Path(v) for k, v in dict(artifact_dirs).items()}
    if trash_dir is not None:
        TRASH_DIR = Path(trash_dir)
    else:
        anchor = Path(JOBS_DIR) if jobs_dir is not None else Path(DATA_DIR)
        TRASH_DIR = anchor.resolve().parent / "trash"
    return {
        "data_dir": str(DATA_DIR),
        "jobs_dir": str(JOBS_DIR),
        "artifact_dirs": {k: str(v) for k, v in ARTIFACT_DIRS.items()},
        "trash_dir": str(TRASH_DIR),
    }


def _store_path():
    return Path(DATA_DIR) / "store.json"


def _files_dir():
    return Path(DATA_DIR) / "files"


def _now():
    return dt.datetime.now().astimezone()


def _now_iso():
    return _now().isoformat(timespec="seconds")


def _coerce_now(now=None):
    if now is None:
        return _now()
    if isinstance(now, dt.datetime):
        value = now
    elif isinstance(now, dt.date):
        value = dt.datetime.combine(now, dt.time.min)
    else:
        value, _ = _parse_when(now, "now")
    if value.tzinfo is None:
        return value.astimezone()
    return value.astimezone()


def _parse_when(value, field="时间"):
    """解析成 (本地时区 aware datetime, 是否只有日期)。支持 ISO 或 2026-12-24 这类写法。"""
    if isinstance(value, dt.datetime):
        parsed, date_only = value, False
    elif isinstance(value, dt.date):
        parsed = dt.datetime(value.year, value.month, value.day)
        date_only = True
    else:
        text = str(value if value is not None else "").strip()
        if not text:
            raise CrmValidationError("%s不能为空" % field)
        if _DATE_ONLY_RE.match(text):
            try:
                parsed = dt.datetime.strptime(text, "%Y-%m-%d")
            except ValueError:
                raise CrmValidationError("%s不是有效的日期" % field)
            date_only = True
        else:
            date_only = False
            candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
            try:
                parsed = dt.datetime.fromisoformat(candidate)
            except ValueError:
                parsed = None
                for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d"):
                    try:
                        parsed = dt.datetime.strptime(text, fmt)
                        break
                    except ValueError:
                        continue
                if parsed is None:
                    raise CrmValidationError("%s格式不对，请用 2026-12-24 或 2026-12-24T14:30" % field)
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    else:
        parsed = parsed.astimezone()
    return parsed, date_only


def _fmt_when(parsed, date_only=False):
    if date_only:
        return parsed.strftime("%Y-%m-%d")
    return parsed.strftime("%Y-%m-%dT%H:%M:%S" if parsed.second else "%Y-%m-%dT%H:%M")


def _norm_when(value, field, allow_date_only=True, required=False):
    if value is None:
        value = ""
    if isinstance(value, str) and not value.strip():
        if required:
            raise CrmValidationError("%s不能为空" % field)
        return ""
    parsed, date_only = _parse_when(value, field)
    if date_only and not allow_date_only:
        raise CrmValidationError("%s要写到具体时刻（例如 2026-12-25T14:00）" % field)
    return _fmt_when(parsed, date_only)


def _ts_or(value, fallback=0.0):
    try:
        return _parse_when(value)[0].timestamp()
    except Exception:
        return fallback


def _bucket(when, now):
    """任务/面试的时间桶：overdue / today / next7 / later / undated。"""
    text = str(when or "").strip()
    if not text:
        return "undated"
    try:
        parsed, date_only = _parse_when(text, "时间")
    except CrmValidationError:
        return "undated"
    if date_only:
        today = now.date()
        day = parsed.date()
        if day < today:
            return "overdue"
        if day == today:
            return "today"
        return "next7" if (day - today).days <= 7 else "later"
    if parsed < now:
        return "overdue"
    if parsed.date() == now.date():
        return "today"
    return "next7" if (parsed.date() - now.date()).days <= 7 else "later"


def _as_text(value, field, max_len, required=False, default=""):
    if value is None:
        value = default
    if isinstance(value, bool):
        value = "true" if value else "false"
    if isinstance(value, (list, tuple, dict, set)):
        raise CrmValidationError("%s必须是文字" % field)
    text = str(value).strip()
    if required and not text:
        raise CrmValidationError("%s不能为空" % field)
    if len(text) > max_len:
        raise CrmValidationError("%s最多 %s 个字" % (field, max_len))
    return text


def _as_bool(value, field):
    if isinstance(value, bool):
        return value
    raise CrmValidationError("%s必须是 true 或 false" % field)


# ---------------------------------------------------------------------------
# store 读写 / 校验
# ---------------------------------------------------------------------------

def _empty_store():
    return {
        "version": 1,
        "contacts": [],
        "interviews": [],
        "tasks": [],
        "companies": [],
        "documents": [],
        "activities": [],
    }


def load_store():
    """读 store。不存在 -> 空 state；存在但损坏 -> 明确报错（绝不静默覆盖）。"""
    with _LOCK:
        path = _store_path()
        if not path.exists():
            return _empty_store()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise CrmStoreError(
                "CRM 数据文件 store.json 不是有效 JSON，已停止操作、没有改动它。请检查 data/crm/store.json"
            ) from exc
        if not isinstance(raw, dict):
            raise CrmStoreError("CRM 数据文件校验失败：store.json 顶层应该是对象")
        store = _empty_store()
        try:
            if isinstance(raw.get("version"), int):
                store["version"] = raw["version"]
        except Exception:  # noqa: BLE001
            pass
        for key in _STORE_KEYS:
            value = raw.get(key, [])
            if value is None:
                value = []
            if not isinstance(value, list):
                raise CrmStoreError("CRM 数据校验失败：%s 应该是列表" % key)
            items = []
            for index, item in enumerate(value):
                if not isinstance(item, dict):
                    raise CrmStoreError("CRM 数据校验失败：%s 第 %s 条不是对象" % (key, index + 1))
                item_id = item.get("id")
                if not isinstance(item_id, str) or not item_id.strip():
                    raise CrmStoreError("CRM 数据校验失败：%s 第 %s 条缺少 id" % (key, index + 1))
                items.append(item)
            seen = set()
            for item in items:
                if item["id"] in seen:
                    raise CrmStoreError("CRM 数据校验失败：%s 有重复 id %s" % (key, item["id"]))
                seen.add(item["id"])
            store[key] = items
        return copy.deepcopy(store)


def _save_store(store):
    """同目录临时文件 + fsync + os.replace；权限 600。调用方需持锁。"""
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(store, ensure_ascii=False, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".store-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _new_id(store, key, prefix=None):
    prefix = (prefix or _ID_PREFIX.get(key) or "id") + "-"
    existing = {str(x.get("id")) for x in store.get(key, [])}
    for _ in range(200):
        candidate = prefix + secrets.token_hex(6)
        if candidate not in existing:
            return candidate
    raise CrmError("无法生成新记录 id，请稍后再试")


def _find(store, key, item_id):
    wanted = str(item_id if item_id is not None else "").strip()
    if not wanted:
        raise CrmNotFound("找不到这条%s记录" % _LABELS.get(key, "数据"))
    for item in store.get(key, []):
        if item.get("id") == wanted:
            return item
    raise CrmNotFound("找不到这条%s记录，可能已被删除" % _LABELS.get(key, "数据"))


def _append_activity(store, kind, text, job_id="", ref_id=""):
    if "activities" not in store or not isinstance(store["activities"], list):
        store["activities"] = []
    entry = {
        "id": _new_id(store, "activities"),
        "at": _now_iso(),
        "kind": kind,
        "text": str(text or "")[:600],
        "job_id": str(job_id or ""),
        "ref_id": str(ref_id or ""),
    }
    store["activities"].append(entry)
    if len(store["activities"]) > _MAX_ACTIVITIES:
        store["activities"] = store["activities"][-_MAX_ACTIVITIES:]
    return entry


def _kind(kind):
    key = str(kind if kind is not None else "").strip().lower()
    if key not in _KIND_ALIASES:
        raise CrmValidationError("不支持的数据类型")
    return _KIND_ALIASES[key]


def _apply_aliases(key, data):
    """接受 role/contact 等别名，统一成规范字段。返回新 dict。"""
    out = dict(data or {})
    if key == "contacts":
        if "title" not in out and "role" in out:
            out["title"] = out.get("role")
        if "handle" not in out and "contact" in out:
            out["handle"] = out.get("contact")
        if "linked_job_ids" not in out and "job_ids" in out:
            out["linked_job_ids"] = out.get("job_ids")
    elif key == "interviews":
        if "status" not in out and "result" in out:
            out["status"] = out.get("result")
    return out


# ---------------------------------------------------------------------------
# 只读岗位库（绝不写 data/jobs）
# ---------------------------------------------------------------------------

def _load_jobs_raw():
    """只读 data/jobs/*.json（绝不跟随叶子符号链接）。返回 (jobs, warnings)。

    非法文件名 / 叶子符号链接 / 非普通文件 / id 与文件名不一致 → 跳过并记
    warning（与 _load_trash_jobs_raw、jobkit.list_jobs 的只读口径一致），
    解析失败或格式不对也跳过。兼容旧数据：缺少 id 的旧岗位文件按文件名
    补 id 后仍会读入。
    """
    jobs = []
    warnings = []
    directory = Path(JOBS_DIR)
    if not directory.exists():
        return jobs, warnings
    for path in sorted(directory.glob("*.json")):
        if not SAFE_JOB_ID_RE.fullmatch(path.stem):
            warnings.append("跳过文件名不合规的岗位文件：%s" % path.name)
            continue
        if path.is_symlink():
            warnings.append("跳过符号链接岗位文件：%s" % path.name)
            continue
        if not path.is_file():
            warnings.append("跳过非普通岗位文件：%s" % path.name)
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            warnings.append("跳过无法解析的岗位文件：%s" % path.name)
            continue
        if not isinstance(raw, dict):
            warnings.append("跳过格式不对的岗位文件：%s" % path.name)
            continue
        if not raw.get("id"):
            raw["id"] = path.stem
        elif raw.get("id") != path.stem:
            warnings.append("跳过 id 与文件名不一致的岗位文件：%s" % path.name)
            continue
        jobs.append(raw)
    jobs.sort(key=lambda j: str(j.get("updated_at") or j.get("created_at") or ""), reverse=True)
    return jobs, warnings


def _trash_dirs_checked():
    """返回已校验位于回收站根目录内的 (root, jobs, meta)。

    与 jobkit_trash._trash_dirs 同一 fail-closed 口径：回收站根目录解析后，
    jobs / meta 两个子目录的解析结果必须仍落在根目录内；任一是指向根目录
    之外的符号链接就拒绝读取（抛 CrmStoreError），既不跟随外部目录，也不
    静默当作空回收站。
    """
    try:
        return jtrash._trash_dirs(TRASH_DIR)
    except (jtrash.TrashError, OSError, RuntimeError) as exc:
        raise CrmStoreError(
            "回收站目录不合法（jobs / meta 子目录是符号链接或指向回收站之外，"
            "已拒绝读取）：%s" % exc)


def _trash_jobs_dir():
    return _trash_dirs_checked()[1]


def _trash_meta_dir():
    return _trash_dirs_checked()[2]


def _trash_mtime_iso(jid):
    """回收站岗位文件的 mtime，meta 缺失 / 损坏时作为归档时间回退。

    口径与 jobkit_trash._mtime_iso 一致（本地时区、秒级）。
    """
    text = str(jid or "")
    if not SAFE_JOB_ID_RE.fullmatch(text):
        return ""
    path = _trash_jobs_dir() / (text + ".json")
    try:
        if path.is_symlink() or not path.is_file():
            return ""
        return dt.datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(
            timespec="seconds")
    except Exception:  # noqa: BLE001
        return ""


def _trash_meta(jid):
    """可选回收站元数据（data/trash/meta/<id>.json）：只用于展示移入时间。

    按 jobkit_trash 的约定 meta 是可选快照，可能缺失或损坏；缺失 / 损坏时直接
    返回 {}，岗位是否在回收站只以 data/trash/jobs/<id>.json 为准。
    """
    text = str(jid or "")
    if not SAFE_JOB_ID_RE.fullmatch(text):
        return {}
    path = _trash_meta_dir() / (text + ".json")
    if path.is_symlink():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(raw, dict) or str(raw.get("id") or "") != text:
        return {}
    return raw


def _load_trash_jobs_raw():
    """只读 data/trash/jobs/*.json（回收站权威位置）。返回 (jobs, warnings)。

    回收站由 jobkit_trash 维护，这里只把它当作「可展示的旧岗位」读取，不能把
    读到的岗位当成活跃岗位。非法文件名 / id 与文件名不一致的文件跳过（与
    jobkit_trash.load_trash_jobs 的口径一致），解析失败才留 warning。
    """
    jobs = []
    warnings = []
    directory = _trash_jobs_dir()
    if not directory.is_dir():
        return jobs, warnings
    for path in sorted(directory.glob("*.json")):
        jid = path.stem
        if not SAFE_JOB_ID_RE.fullmatch(jid):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            warnings.append("跳过无法解析的回收站岗位文件：%s" % path.name)
            continue
        if not isinstance(raw, dict):
            warnings.append("跳过格式不对的回收站岗位文件：%s" % path.name)
            continue
        if raw.get("id") not in (None, "", jid):
            warnings.append("跳过 id 与文件名不一致的回收站岗位文件：%s" % path.name)
            continue
        raw["id"] = jid
        jobs.append(raw)
    jobs.sort(key=lambda j: str(j.get("updated_at") or j.get("created_at") or ""), reverse=True)
    return jobs, warnings


def _job_ref_index(raw_jobs=None, trashed_jobs=None):
    """jid -> {state: active|trashed, title, company} 的只读快照。

    活跃优先：同一个 id 同时出现在 data/jobs 与 data/trash/jobs 时按活跃处理
    （恢复流程以活跃文件为准）。不在索引里的引用 = missing（历史/失联）。
    """
    if raw_jobs is None:
        raw_jobs, _ = _load_jobs_raw()
    if trashed_jobs is None:
        trashed_jobs, _ = _load_trash_jobs_raw()
    index = {}
    for job in raw_jobs:
        jid = str(job.get("id") or "")
        if not jid:
            continue
        index[jid] = {
            "state": "active",
            "title": str(job.get("title") or "未命名岗位"),
            "company": str(job.get("company") or ""),
        }
    for job in trashed_jobs:
        jid = str(job.get("id") or "")
        if not jid or jid in index:
            continue
        index[jid] = {
            "state": "trashed",
            "title": str(job.get("title") or "未命名岗位"),
            "company": str(job.get("company") or ""),
        }
    return index


def _job_ref_state(jid, job_index):
    jid = str(jid or "")
    if not jid:
        return ""
    info = (job_index or {}).get(jid)
    return info["state"] if info else "missing"


def _job_state_fields(jid, job_index):
    """公开记录附带的关联岗位展示字段（记录里的 job_id 本身不变）。"""
    jid = str(jid or "")
    info = (job_index or {}).get(jid) if jid else None
    if info:
        state = info["state"]
        title = info["title"]
        company = info["company"]
    else:
        state = "missing" if jid else ""
        title = ""
        company = ""
    return {
        "job_title": title,
        "job_company": company,
        "job_state": state,
        "job_archived": state == "trashed",
    }


def _known_job_ids():
    jobs, _ = _load_jobs_raw()
    return {str(j.get("id")) for j in jobs if j.get("id")}


def _read_job(jid):
    """只读单个岗位（活跃优先，其次回收站）。仅用于展示标题 / 事件，绝不用来
    判断岗位是否活跃；活跃判定一律用 _known_job_ids() / _job_ref_index()。

    只接受普通文件：叶子路径是符号链接时拒绝跟随（不读取回收站 / 活跃目录之外
    的目标）；文件内 id 与请求的 jid 不一致（缺失时按文件名补齐）也拒绝，
    避免把外部内容当成岗位标题写进 CRM 活动 / 时间线。"""
    text = str(jid or "")
    if not SAFE_JOB_ID_RE.fullmatch(text):
        return None
    for directory in (Path(JOBS_DIR), _trash_jobs_dir()):
        path = directory / (text + ".json")
        try:
            if path.is_symlink() or not path.is_file():
                continue
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(raw, dict):
            continue
        if raw.get("id") not in (None, "", text):
            continue
        raw["id"] = text
        return raw
    return None


def _job_title(jid):
    """展示用标题：活跃或回收站里的岗位都给真标题；找不到回退成 id。"""
    raw = _read_job(jid)
    title = str((raw or {}).get("title") or "").strip()
    return (title or str(jid or "岗位"))[:80]


def _job_summary(job):
    events = job.get("events") if isinstance(job.get("events"), list) else []
    clean_events = []
    for event in events:
        if isinstance(event, dict):
            clean_events.append({
                "at": str(event.get("at") or ""),
                "text": str(event.get("text") or "")[:500],
            })
    return {
        "id": str(job.get("id") or ""),
        "title": str(job.get("title") or "") or "未命名岗位",
        "company": str(job.get("company") or ""),
        "status": str(job.get("status") or ""),
        "score": job.get("score"),
        "verdict": str(job.get("verdict") or ""),
        "location": str(job.get("location") or ""),
        "salary": str(job.get("salary") or ""),
        "source": str(job.get("source") or ""),
        "url": str(job.get("url") or ""),
        "tags": [str(t) for t in (job.get("tags") or []) if str(t).strip()][:20] if isinstance(job.get("tags"), list) else [],
        "created_at": str(job.get("created_at") or ""),
        "updated_at": str(job.get("updated_at") or ""),
        "first_seen_at": str(job.get("first_seen_at") or job.get("created_at") or ""),
        "last_seen_at": str(job.get("last_seen_at") or job.get("updated_at") or ""),
        "posted_at": str(job.get("posted_at") or ""),
        "events": clean_events[-8:],
        "event_count": len(clean_events),
    }


# ---------------------------------------------------------------------------
# 规范化（增改共用）
# ---------------------------------------------------------------------------

def _unknown_job_message(jid):
    """非活跃岗位的统一报错：回收站岗位说清楚要恢复，其他按不存在处理。"""
    info = _job_ref_index().get(str(jid))
    if info and info["state"] == "trashed":
        return "关联的岗位不存在或已删除（已在回收站，请先恢复岗位）：%s" % str(jid)[:48]
    return "关联的岗位不存在或已删除：%s" % str(jid)[:48]


def _removed_linked_ids(patch):
    """update_item("contacts", ...) 里显式要求解除关联的岗位 id 集合。"""
    raw = None
    if isinstance(patch, dict):
        for name in ("remove_linked_job_ids", "unlink_job_ids"):
            if patch.get(name) not in (None, ""):
                raw = patch.get(name)
                break
    if raw is None:
        return set()
    if isinstance(raw, str):
        items = re.split(r"[,，、\n]+", raw)
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        raise CrmValidationError("要解除的岗位格式不对")
    return {str(x if x is not None else "").strip() for x in items if str(x).strip()}


def _job_id_list(value, job_ids, field="关联岗位", previous=None, keep_stale=False):
    """规范化多岗位引用。

    job_ids 只含活跃岗位。previous 是这条记录原先已关联的岗位：原先已关联、
    现在已失效（回收站 / 失联）的 id 允许原样保留（不算「新建关联」），但把
    关联改指向另一个非活跃岗位仍会被拒绝。keep_stale=True 时，本次提交里
    漏掉的旧失效关联自动保留（兼容只渲染活跃岗位的旧联系人表单）；需要解除
    请走 update_item 的 remove_linked_job_ids。
    """
    if value is None:
        raw_items = []
    elif isinstance(value, str):
        raw_items = re.split(r"[,，、\n]+", value)
    elif isinstance(value, (list, tuple, set)):
        raw_items = list(value)
    else:
        raise CrmValidationError("%s格式不对" % field)
    if isinstance(previous, str):
        prev_raw = [previous]
    elif isinstance(previous, (list, tuple, set)):
        prev_raw = list(previous)
    else:
        prev_raw = []
    prev = []
    for raw in prev_raw:
        jid = str(raw if raw is not None else "").strip()
        if jid and jid not in prev:
            prev.append(jid)
    prev_set = set(prev)
    out = []
    seen = set()
    for raw in raw_items:
        jid = str(raw if raw is not None else "").strip()
        if not jid:
            continue
        if jid not in job_ids and jid not in prev_set:
            raise CrmValidationError(_unknown_job_message(jid))
        if jid not in seen:
            seen.add(jid)
            out.append(jid)
    if keep_stale:
        # 旧失效关联默认保留（保持原顺序）；活跃岗位的增删仍按提交列表精确执行。
        merged_out = []
        for old in prev:
            if old in job_ids:
                if old in seen:
                    merged_out.append(old)
            else:
                merged_out.append(old)
        for jid in out:
            if jid not in merged_out:
                merged_out.append(jid)
        out = merged_out
    if len(out) > 100:
        raise CrmValidationError("关联岗位太多（最多 100 个）")
    return out


def _one_job_id(value, job_ids, field="关联岗位", required=False, previous=""):
    jid = str(value if value is not None else "").strip()
    if not jid:
        if required:
            raise CrmValidationError("%s不能为空" % field)
        return ""
    if jid in job_ids:
        return jid
    prev = str(previous if previous is not None else "").strip()
    if prev and jid == prev:
        return jid  # 维持原有失效关联，不算新建关联
    raise CrmValidationError(_unknown_job_message(jid))


def _normalize_contact(data, job_ids, previous=None, keep_stale=False):
    return {
        "name": _as_text(data.get("name"), "联系人姓名", 80, required=True),
        "title": _as_text(data.get("title"), "职位/角色", 80),
        "company": _as_text(data.get("company"), "公司", 120),
        "channel": _as_text(data.get("channel"), "联系渠道", 40),
        "handle": _as_text(data.get("handle"), "联系方式", 200),
        "linked_job_ids": _job_id_list(data.get("linked_job_ids"), job_ids,
                                        previous=previous, keep_stale=keep_stale),
        "notes": _as_text(data.get("notes"), "备注", 3000),
        "last_contact_at": _norm_when(data.get("last_contact_at"), "最近联系时间", allow_date_only=True),
    }


def _normalize_company(data):
    name = _as_text(data.get("name"), "公司名称", 120, required=True)
    website = _as_text(data.get("website"), "官网", 300)
    if website:
        try:
            parts = urllib.parse.urlsplit(website)
            ok = parts.scheme in ("http", "https") and bool(parts.netloc) and not re.search(r"\s", website)
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            raise CrmValidationError("官网要以 http:// 或 https:// 开头，例如 https://example.com")
    watch = _as_bool(data.get("watch", False), "关注 watch")
    blacklist = _as_bool(data.get("blacklist", False), "屏蔽 blacklist")
    if watch and blacklist:
        raise CrmValidationError("同一家公司不能同时标记「关注」和「屏蔽」")
    return {
        "name": name,
        "website": website,
        "industry": _as_text(data.get("industry"), "行业", 80),
        "size": _as_text(data.get("size"), "规模", 80),
        "notes": _as_text(data.get("notes"), "备注", 3000),
        "watch": watch,
        "blacklist": blacklist,
    }


def _normalize_interview(data, job_ids, previous_job_id=""):
    job_id = _one_job_id(data.get("job_id"), job_ids, "面试关联的岗位", required=True,
                         previous=previous_job_id)
    status = _as_text(data.get("status") or "待面", "面试状态", 20)
    if status not in INTERVIEW_STATUSES:
        raise CrmValidationError("面试状态只能是：" + " / ".join(INTERVIEW_STATUSES))
    round_name = _as_text(data.get("round"), "面试轮次", 60) or "面试"
    return {
        "job_id": job_id,
        "round": round_name,
        "scheduled_at": _norm_when(data.get("scheduled_at"), "面试时间", allow_date_only=False),
        "mode": _as_text(data.get("mode"), "面试形式", 40),
        "interviewer": _as_text(data.get("interviewer"), "面试官", 120),
        "notes": _as_text(data.get("notes"), "面试备注", 3000),
        "status": status,
    }


def _normalize_task(data, job_ids, previous_job_id=""):
    priority = _as_text(data.get("priority") or "中", "优先级", 10)
    if priority not in TASK_PRIORITIES:
        raise CrmValidationError("优先级只能是：" + " / ".join(TASK_PRIORITIES))
    done = _as_bool(data.get("done", False), "完成状态 done")
    return {
        "title": _as_text(data.get("title"), "任务标题", 200, required=True),
        "due_at": _norm_when(data.get("due_at"), "截止时间", allow_date_only=True),
        "job_id": _one_job_id(data.get("job_id"), job_ids, "任务关联的岗位",
                              previous=previous_job_id),
        "priority": priority,
        "notes": _as_text(data.get("notes"), "任务备注", 3000),
        "done": done,
    }


# ---------------------------------------------------------------------------
# 对外小视图
# ---------------------------------------------------------------------------

def _linked_job_views(jids, job_index):
    out = []
    for jid in jids:
        info = job_index.get(jid) or {}
        state = info.get("state") or "missing"
        out.append({
            "id": jid,
            "title": info.get("title") or "",
            "company": info.get("company") or "",
            "job_state": state,
            "archived": state == "trashed",
            "job_archived": state == "trashed",
        })
    return out


def _public_contact(item, job_index=None):
    if job_index is None:
        job_index = _job_ref_index()
    raw_linked = item.get("linked_job_ids") if isinstance(item.get("linked_job_ids"), list) else []
    linked = [str(x) for x in raw_linked if str(x).strip()]
    return {
        "id": item["id"],
        "name": str(item.get("name") or ""),
        "title": str(item.get("title") or ""),
        "company": str(item.get("company") or ""),
        "channel": str(item.get("channel") or ""),
        "handle": str(item.get("handle") or ""),
        "linked_job_ids": linked,
        "linked_jobs": _linked_job_views(linked, job_index),
        "notes": str(item.get("notes") or ""),
        "last_contact_at": str(item.get("last_contact_at") or ""),
        "created_at": str(item.get("created_at") or ""),
        "updated_at": str(item.get("updated_at") or ""),
    }


def _public_company(item):
    return {
        "id": item["id"],
        "name": str(item.get("name") or ""),
        "website": str(item.get("website") or ""),
        "industry": str(item.get("industry") or ""),
        "size": str(item.get("size") or ""),
        "notes": str(item.get("notes") or ""),
        "watch": bool(item.get("watch")),
        "blacklist": bool(item.get("blacklist")),
        "created_at": str(item.get("created_at") or ""),
        "updated_at": str(item.get("updated_at") or ""),
    }


def _public_interview(item, now=None, job_index=None):
    if job_index is None:
        job_index = _job_ref_index()
    out = {
        "id": item["id"],
        "job_id": str(item.get("job_id") or ""),
        "round": str(item.get("round") or "面试"),
        "scheduled_at": str(item.get("scheduled_at") or ""),
        "mode": str(item.get("mode") or ""),
        "interviewer": str(item.get("interviewer") or ""),
        "notes": str(item.get("notes") or ""),
        "status": str(item.get("status") or "待面"),
        "created_at": str(item.get("created_at") or ""),
        "updated_at": str(item.get("updated_at") or ""),
    }
    out.update(_job_state_fields(out["job_id"], job_index))
    if now is not None:
        out["bucket"] = _bucket(out["scheduled_at"], now)
    return out


def _public_task(item, now=None, job_index=None):
    if job_index is None:
        job_index = _job_ref_index()
    out = {
        "id": item["id"],
        "title": str(item.get("title") or ""),
        "due_at": str(item.get("due_at") or ""),
        "job_id": str(item.get("job_id") or ""),
        "priority": str(item.get("priority") or "中"),
        "notes": str(item.get("notes") or ""),
        "done": bool(item.get("done")),
        "done_at": str(item.get("done_at") or ""),
        "created_at": str(item.get("created_at") or ""),
        "updated_at": str(item.get("updated_at") or ""),
    }
    out.update(_job_state_fields(out["job_id"], job_index))
    if now is not None:
        out["bucket"] = _bucket(out["due_at"], now)
    return out


def _public_activity(item, job_index=None):
    if job_index is None:
        job_index = _job_ref_index()
    jid = str(item.get("job_id") or "")
    out = {
        "id": item["id"],
        "at": str(item.get("at") or ""),
        "kind": str(item.get("kind") or "note"),
        "text": str(item.get("text") or ""),
        "job_id": jid,
        "ref_id": str(item.get("ref_id") or ""),
    }
    out.update(_job_state_fields(jid, job_index))
    return out


def _public_document(item, job_index=None):
    if job_index is None:
        job_index = _job_ref_index()
    doc_id = str(item["id"])
    out = {
        "id": doc_id,
        "filename": str(item.get("filename") or ""),
        "category": str(item.get("category") or "其他"),
        "job_id": str(item.get("job_id") or ""),
        "notes": str(item.get("notes") or ""),
        "uploaded_at": str(item.get("uploaded_at") or ""),
        "size": int(item.get("size") or 0),
        "ext": str(item.get("ext") or ""),
        "mime": str(item.get("mime") or "application/octet-stream"),
        "sha256": str(item.get("sha256") or ""),
        "download_url": "/api/crm/file/" + urllib.parse.quote(doc_id, safe=""),
    }
    out.update(_job_state_fields(out["job_id"], job_index))
    return out


def _public_item(key, item, now=None, job_index=None):
    if key == "contacts":
        return _public_contact(item, job_index)
    if key == "companies":
        return _public_company(item)
    if key == "interviews":
        return _public_interview(item, now, job_index)
    if key == "tasks":
        return _public_task(item, now, job_index)
    if key == "documents":
        return _public_document(item, job_index)
    if key == "activities":
        return _public_activity(item, job_index)
    return copy.deepcopy(item)


# ---------------------------------------------------------------------------
# 活动 / 时间线 / 派生视图
# ---------------------------------------------------------------------------

def _task_sort_key(task, now):
    bucket = _bucket(task.get("due_at"), now)
    try:
        order = TODAY_GROUPS.index(bucket)
    except ValueError:
        order = len(TODAY_GROUPS)
    ts = _ts_or(task.get("due_at"), float("inf"))
    try:
        pri = TASK_PRIORITIES.index(task.get("priority") or "中")
    except ValueError:
        pri = 99
    return (1 if task.get("done") else 0, order, ts, pri, str(task.get("created_at") or ""))


def _contact_sort_key(contact):
    ts = _ts_or(contact.get("last_contact_at"), float("-inf"))
    return (-ts, str(contact.get("name") or "").casefold())


def _interview_upcoming_sort(item):
    return (_ts_or(item.get("scheduled_at"), float("inf")), str(item.get("created_at") or ""))


def _interview_recent_sort(item):
    return (-_ts_or(item.get("scheduled_at"), float("-inf")), str(item.get("created_at") or ""))


def _build_interview_sections(interviews, now):
    upcoming, recent, unscheduled = [], [], []
    for item in interviews:
        pending = item.get("status") == "待面"
        when = item.get("scheduled_at") or ""
        if pending and not when:
            unscheduled.append(item)
        elif pending and _ts_or(when, float("-inf")) >= now.timestamp():
            upcoming.append(item)
        else:
            recent.append(item)
    upcoming.sort(key=_interview_upcoming_sort)
    recent.sort(key=_interview_recent_sort)
    unscheduled.sort(key=lambda x: (-_ts_or(x.get("created_at"), 0.0), str(x.get("title") or "")))
    return {"upcoming": upcoming, "recent": recent, "unscheduled": unscheduled}


def _build_today(tasks, interviews, raw_jobs, now, job_index=None):
    index = _job_ref_index(raw_jobs) if job_index is None else job_index
    job_titles = {jid: info["title"] for jid, info in index.items()}
    job_companies = {jid: info["company"] for jid, info in index.items()}
    groups = {key: [] for key in TODAY_GROUPS}
    for task in tasks:
        if task.get("done"):
            continue
        bucket = _bucket(task.get("due_at"), now)
        jid = task.get("job_id") or ""
        state = _job_ref_state(jid, index)
        groups[bucket].append({
            "kind": "task",
            "id": task["id"],
            "title": task.get("title") or "未命名任务",
            "due_at": task.get("due_at") or "",
            "job_id": jid,
            "job_title": job_titles.get(jid, ""),
            "job_company": job_companies.get(jid, ""),
            "job_state": state,
            "job_archived": state == "trashed",
            "priority": task.get("priority") or "中",
            "bucket": bucket,
            "status": "",
            "mode": "",
            "round": "",
            "interviewer": "",
            "notes": task.get("notes") or "",
            "created_at": task.get("created_at") or "",
        })
    for interview in interviews:
        if interview.get("status") != "待面":
            continue
        bucket = _bucket(interview.get("scheduled_at"), now)
        jid = interview.get("job_id") or ""
        state = _job_ref_state(jid, index)
        title = (interview.get("round") or "面试") + (" · " + job_titles[jid] if job_titles.get(jid) else "")
        groups[bucket].append({
            "kind": "interview",
            "id": interview["id"],
            "title": title,
            "due_at": interview.get("scheduled_at") or "",
            "job_id": jid,
            "job_title": job_titles.get(jid, ""),
            "job_company": job_companies.get(jid, ""),
            "job_state": state,
            "job_archived": state == "trashed",
            "priority": "面试",
            "bucket": bucket,
            "status": interview.get("status") or "",
            "mode": interview.get("mode") or "",
            "round": interview.get("round") or "",
            "interviewer": interview.get("interviewer") or "",
            "notes": interview.get("notes") or "",
            "created_at": interview.get("created_at") or "",
        })
    for bucket in TODAY_GROUPS:
        groups[bucket].sort(key=lambda it: (
            _ts_or(it.get("due_at"), float("inf")),
            TASK_PRIORITIES.index(it["priority"]) if it.get("priority") in TASK_PRIORITIES else -1,
            str(it.get("created_at") or ""),
            str(it.get("title") or ""),
        ))
    counts = {key: len(groups[key]) for key in TODAY_GROUPS}
    return {
        "now": now.isoformat(timespec="seconds"),
        "group_order": list(TODAY_GROUPS),
        "group_labels": dict(TODAY_GROUP_LABELS),
        "groups": groups,
        "counts": counts,
        "total": sum(counts.values()),
    }


def _build_timeline(raw_jobs, store, limit=120, trashed_jobs=None, job_index=None):
    if job_index is None:
        job_index = _job_ref_index(raw_jobs, trashed_jobs)
    entries = []
    active_ids = {str(j.get("id") or "") for j in raw_jobs}
    job_sources = [(j, "active") for j in raw_jobs]
    job_sources += [(j, "trashed") for j in (trashed_jobs or [])
                    if str(j.get("id") or "") and str(j.get("id") or "") not in active_ids]
    for job, state in job_sources:
        jid = str(job.get("id") or "")
        title = str(job.get("title") or "未命名岗位")
        company = str(job.get("company") or "")
        events = job.get("events") if isinstance(job.get("events"), list) else []
        for event in events:
            if not isinstance(event, dict):
                continue
            text = str(event.get("text") or "").strip()
            if not text:
                continue
            entries.append({
                "at": str(event.get("at") or ""),
                "kind": "job",
                "source": "job",
                "text": text[:500],
                "job_id": jid,
                "job_title": title,
                "job_company": company,
                "job_state": state,
                "job_archived": state == "trashed",
                "ref_id": "",
                "id": "",
            })
    for activity in store.get("activities", []):
        jid = str(activity.get("job_id") or "")
        info = job_index.get(jid) if jid else None
        if info:
            job_title = info["title"]
            job_company = info["company"]
            state = info["state"]
        else:
            job_title = _job_title(jid) if jid else ""
            job_company = ""
            state = "missing" if jid else ""
        entries.append({
            "at": str(activity.get("at") or ""),
            "kind": str(activity.get("kind") or "note"),
            "source": "crm",
            "text": str(activity.get("text") or "")[:600],
            "job_id": jid,
            "job_title": job_title,
            "job_company": job_company,
            "job_state": state,
            "job_archived": state == "trashed",
            "ref_id": str(activity.get("ref_id") or ""),
            "id": str(activity.get("id") or ""),
        })
    entries.sort(key=lambda entry: _ts_or(entry.get("at"), 0.0), reverse=True)
    return entries[:limit]


def _artifact_entries(raw_jobs, trashed_jobs=None):
    out = []
    directories = dict(ARTIFACT_DIRS or {})
    active_ids = {str(j.get("id") or "") for j in raw_jobs}
    job_sources = [(j, "active") for j in raw_jobs]
    job_sources += [(j, "trashed") for j in (trashed_jobs or [])
                    if str(j.get("id") or "") and str(j.get("id") or "") not in active_ids]
    for job, state in job_sources:
        jid = str(job.get("id") or "")
        if not SAFE_JOB_ID_RE.fullmatch(jid):
            continue
        for kind in ARTIFACT_KINDS:
            directory = directories.get(kind)
            if not directory:
                continue
            directory = Path(directory)
            for ext in ARTIFACT_EXTS:
                path = directory / (jid + "." + ext)
                try:
                    if not path.is_file():
                        continue
                    stat = path.stat()
                except OSError:
                    continue
                out.append({
                    "id": "artifact:%s:%s.%s" % (jid, kind, ext),
                    "source": "artifact",
                    "kind": kind,
                    "label": ARTIFACT_LABELS[kind],
                    "ext": ext,
                    "job_id": jid,
                    "job_title": str(job.get("title") or "未命名岗位"),
                    "job_company": str(job.get("company") or ""),
                    # 回收站岗位不再沿用旧的流程状态（否则会看起来像还在推进）；
                    # 展示状态一律以 job_state / job_archived 为准。
                    "job_status": "" if state == "trashed" else str(job.get("status") or ""),
                    "job_state": state,
                    "job_archived": state == "trashed",
                    "filename": "%s.%s.%s" % (jid, kind, ext),
                    "url": "/api/file/%s/%s.%s" % (jid, kind, ext),
                    "size": int(stat.st_size),
                    "mtime": dt.datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds"),
                })
    return out


def _build_stats(jobs, contacts, interviews, tasks, companies, documents, artifacts, today, now,
                 job_index=None):
    if job_index is None:
        job_index = _job_ref_index()
    by_status = {status: 0 for status in STATUSES}
    for job in jobs:
        status = job.get("status") or ""
        if status in by_status:
            by_status[status] += 1
    open_tasks = [t for t in tasks if not t.get("done")]
    overdue = [t for t in open_tasks if _bucket(t.get("due_at"), now) == "overdue"]
    pending_interviews = [iv for iv in interviews if iv.get("status") == "待面"]
    upcoming = [iv for iv in pending_interviews
                if iv.get("scheduled_at") and _ts_or(iv.get("scheduled_at"), 0.0) >= now.timestamp()]
    upcoming.sort(key=_interview_upcoming_sort)
    next_interview = None
    if upcoming:
        nxt = upcoming[0]
        nxt_jid = nxt.get("job_id") or ""
        nxt_info = job_index.get(nxt_jid) if nxt_jid else None
        nxt_state = nxt_info["state"] if nxt_info else ("missing" if nxt_jid else "")
        next_interview = {
            "id": nxt["id"],
            "job_id": nxt_jid,
            "job_title": nxt_info["title"] if nxt_info else (_job_title(nxt_jid) if nxt_jid else ""),
            "job_state": nxt_state,
            "job_archived": nxt_state == "trashed",
            "round": nxt.get("round") or "面试",
            "scheduled_at": nxt.get("scheduled_at") or "",
            "mode": nxt.get("mode") or "",
            "status": nxt.get("status") or "",
        }
    with_next = {str(t.get("job_id")) for t in open_tasks if t.get("job_id")}
    with_next |= {str(iv.get("job_id")) for iv in pending_interviews if iv.get("job_id")}
    no_next = []
    for job in jobs:
        if (job.get("status") or "") in _APPLIED_STATES and job.get("id") not in with_next:
            no_next.append({
                "id": job["id"],
                "title": job.get("title") or "未命名岗位",
                "company": job.get("company") or "",
                "status": job.get("status") or "",
                "updated_at": job.get("updated_at") or "",
            })
    return {
        "total_jobs": len(jobs),
        "by_status": by_status,
        "open_tasks": len(open_tasks),
        "completed_tasks": sum(1 for t in tasks if t.get("done")),
        "overdue_tasks": len(overdue),
        "upcoming_interviews": len(upcoming),
        "pending_interviews": len(pending_interviews),
        "next_interview": next_interview,
        "applied_without_next": len(no_next),
        "applied_without_next_jobs": no_next,
        "contacts": len(contacts),
        "companies": len(companies),
        "watch_companies": sum(1 for c in companies if c.get("watch")),
        "blacklist_companies": sum(1 for c in companies if c.get("blacklist")),
        "documents_uploaded": len(documents),
        "documents_artifacts": len(artifacts),
        "archived_artifacts": sum(1 for a in artifacts if a.get("job_archived")),
        # 回收站岗位独立计数，不混进 total_jobs / by_status 等「活跃岗位」口径。
        "archived_jobs": sum(1 for info in job_index.values() if info["state"] == "trashed"),
        "today_total": today.get("total", 0),
    }


def _suggested_companies(jobs, companies):
    known = {str(c.get("name") or "").strip().casefold() for c in companies if str(c.get("name") or "").strip()}
    counts = {}
    for job in jobs:
        name = str(job.get("company") or "").strip()
        if not name or name.casefold() in known:
            continue
        counts[name] = counts.get(name, 0) + 1
    items = [{"name": name, "job_count": count} for name, count in counts.items()]
    items.sort(key=lambda x: (-x["job_count"], x["name"]))
    return items[:50]


# ---------------------------------------------------------------------------
# 读：聚合 state
# ---------------------------------------------------------------------------

def crm_state(now=None):
    """一次性返回 CRM 页需要的全部数据（job 本体只读）。"""
    with _LOCK:
        return _crm_state_locked(now)


def _crm_state_locked(now=None):
    current = _coerce_now(now)
    raw_jobs, warnings = _load_jobs_raw()
    trashed_jobs, trash_warnings = _load_trash_jobs_raw()
    warnings = list(warnings) + list(trash_warnings)
    store = load_store()
    job_index = _job_ref_index(raw_jobs, trashed_jobs)
    active_ids = {str(j.get("id") or "") for j in raw_jobs if j.get("id")}

    jobs = [_job_summary(j) for j in raw_jobs]
    archived_jobs = []
    for job in trashed_jobs:
        jid = str(job.get("id") or "")
        if not jid or jid in active_ids:
            continue
        meta = _trash_meta(jid)
        summary = _job_summary(job)
        summary.update({
            "job_state": "trashed",
            "archived": True,
            "job_archived": True,
            # 与 jobkit_trash._entry_from 同一口径：meta 快照优先，缺失 / 损坏
            # 时回退到回收站岗位文件的 mtime（job 文件内的旧时间字段不参与，
            # 避免把岗位数据里残留的过期时间当成当前归档时间）。
            "archived_at": str(meta.get("trashed_at") or _trash_mtime_iso(jid)
                               or job.get("trashed_at") or job.get("archived_at")
                               or ""),
        })
        archived_jobs.append(summary)
    archived_jobs.sort(key=lambda j: (_ts_or(j.get("archived_at") or j.get("updated_at"), 0.0),
                                      str(j.get("id") or "")), reverse=True)
    job_refs = {
        jid: {
            "id": jid,
            "title": info["title"],
            "company": info["company"],
            "job_state": info["state"],
            "archived": info["state"] == "trashed",
            "job_archived": info["state"] == "trashed",
        }
        for jid, info in job_index.items()
    }
    contacts = sorted((_public_contact(c, job_index) for c in store["contacts"]), key=_contact_sort_key)
    companies = sorted((_public_company(c) for c in store["companies"]),
                       key=lambda c: (0 if c.get("watch") else 1, str(c.get("name") or "").casefold()))
    interviews = [_public_interview(iv, current, job_index) for iv in store["interviews"]]
    interviews.sort(key=lambda iv: (-_ts_or(iv.get("scheduled_at"), float("-inf")),
                                    str(iv.get("created_at") or "")))
    tasks = [_public_task(t, current, job_index) for t in store["tasks"]]
    tasks.sort(key=lambda t: _task_sort_key(t, current))
    documents = [_public_document(d, job_index) for d in store["documents"]]
    documents.sort(key=lambda d: (-_ts_or(d.get("uploaded_at"), 0.0), str(d.get("filename") or "").casefold()))
    artifacts = _artifact_entries(raw_jobs, trashed_jobs)

    today = _build_today(tasks, interviews, raw_jobs, current, job_index)
    sections = _build_interview_sections(interviews, current)
    timeline = _build_timeline(raw_jobs, store, trashed_jobs=trashed_jobs, job_index=job_index)
    activities = [_public_activity(a, job_index) for a in store["activities"]]
    activities.sort(key=lambda a: (-_ts_or(a.get("at"), 0.0), str(a.get("id") or "")))
    stats = _build_stats(jobs, contacts, interviews, tasks, companies, documents, artifacts, today, current,
                         job_index=job_index)

    return {
        "ok": True,
        "generated_at": _now_iso(),
        "now": current.isoformat(timespec="seconds"),
        "statuses": list(STATUSES),
        "task_priorities": list(TASK_PRIORITIES),
        "interview_statuses": list(INTERVIEW_STATUSES),
        "document_categories": list(DOCUMENT_CATEGORIES),
        "allowed_document_exts": list(ALLOWED_DOCUMENT_EXTS),
        "max_document_bytes": MAX_DOCUMENT_BYTES,
        "jobs": jobs,
        "archived_jobs": archived_jobs,
        "job_refs": job_refs,
        "contacts": contacts,
        "interviews": interviews,
        "tasks": tasks,
        "companies": companies,
        "documents": documents,
        "artifacts": artifacts,
        "activities": activities,
        "timeline": timeline,
        "today": today,
        "interview_sections": sections,
        "stats": stats,
        "suggested_companies": _suggested_companies(jobs, companies),
        "warnings": warnings,
    }


def today_board(now=None):
    """便利入口：只取今日待办派生结果。"""
    return crm_state(now=now)["today"]


# ---------------------------------------------------------------------------
# 联系人 / 面试 / 任务 / 公司：增改删
# ---------------------------------------------------------------------------

def _merged(existing, patch, key):
    merged = dict(existing or {})
    for k, v in _apply_aliases(key, patch).items():
        if k not in ("id", "created_at", "updated_at", "action", "token"):
            merged[k] = v
    return merged


def add_item(kind, data):
    key = _kind(kind)
    if key == "notes":
        return add_note((data or {}).get("text") or (data or {}).get("note"),
                        (data or {}).get("job_id") or "")
    if key == "documents":
        raise CrmValidationError("上传资料请用 upload_document(payload)")
    payload = _apply_aliases(key, data if isinstance(data, dict) else {})
    with _LOCK:
        store = load_store()
        job_ids = _known_job_ids()
        stamp = _now_iso()
        if key == "contacts":
            fields = _normalize_contact(payload, job_ids)
            text = "新增联系人：" + fields["name"]
        elif key == "interviews":
            fields = _normalize_interview(payload, job_ids)
            text = "新增面试：%s · %s" % (fields["round"], _job_title(fields["job_id"]))
        elif key == "tasks":
            fields = _normalize_task(payload, job_ids)
            text = "新增任务：" + fields["title"]
        elif key == "companies":
            fields = _normalize_company(payload)
            _check_company_name(store, fields["name"])
            text = "新增公司档案：" + fields["name"]
        else:
            raise CrmValidationError("不支持的数据类型")
        item = {"id": _new_id(store, key)}
        item.update(fields)
        item["created_at"] = stamp
        item["updated_at"] = stamp
        if key == "tasks":
            item["done_at"] = stamp if fields.get("done") else ""
        store[key].append(item)
        _append_activity(store, _activity_kind(key), text,
                         job_id=fields.get("job_id", ""), ref_id=item["id"])
        _save_store(store)
        return _public_item(key, item)


def _activity_kind(key):
    return {
        "contacts": "contact",
        "interviews": "interview",
        "tasks": "task",
        "companies": "company",
        "documents": "document",
    }.get(key, "note")


def _check_company_name(store, name, exclude_id=None):
    wanted = str(name or "").strip().casefold()
    for company in store.get("companies", []):
        if company.get("id") == exclude_id:
            continue
        if str(company.get("name") or "").strip().casefold() == wanted:
            raise CrmConflict("已有同名公司档案，直接编辑那一条就好")


def update_item(kind, item_id, patch):
    key = _kind(kind)
    if not isinstance(patch, dict):
        raise CrmValidationError("更新内容格式不对")
    if key == "documents":
        return update_document(item_id, patch)
    if key == "notes":
        raise CrmValidationError("活动记录不能修改")
    with _LOCK:
        store = load_store()
        item = _find(store, key, item_id)
        job_ids = _known_job_ids()
        stamp = _now_iso()
        merged = _merged(item, patch, key)
        old = copy.deepcopy(item)
        aliased_patch = _apply_aliases(key, patch)
        changed_keys = []
        retained_stale = []
        if key == "contacts":
            # 旧失效关联（回收站 / 失联）原样保留；只允许解除，不允许新建到非活跃岗位。
            fields = _normalize_contact(merged, job_ids,
                                        previous=old.get("linked_job_ids"),
                                        keep_stale=True)
            removals = _removed_linked_ids(aliased_patch)
            if removals:
                fields["linked_job_ids"] = [x for x in fields["linked_job_ids"]
                                            if x not in removals]
            # 旧 API 只提交活跃岗位的 linked_job_ids（包括 []) 时，原先已失效的
            # 关联不会静默解除；把仍然保留的失效关联明确返回，调用方可知情，
            # 需要解除请传 remove_linked_job_ids。
            old_stale = {str(x) for x in (old.get("linked_job_ids") or []) if str(x)} - job_ids
            retained_stale = [x for x in fields["linked_job_ids"] if x in old_stale]
        elif key == "interviews":
            fields = _normalize_interview(merged, job_ids,
                                          previous_job_id=old.get("job_id") or "")
        elif key == "tasks":
            fields = _normalize_task(merged, job_ids,
                                     previous_job_id=old.get("job_id") or "")
        elif key == "companies":
            fields = _normalize_company(merged)
            _check_company_name(store, fields["name"], exclude_id=item["id"])
        else:
            raise CrmValidationError("不支持的数据类型")
        for field, value in fields.items():
            if old.get(field) != value:
                changed_keys.append(field)
        changed = bool(changed_keys)
        # 任务 done / done_at
        if key == "tasks":
            was_done = bool(old.get("done"))
            is_done = bool(fields.get("done"))
            if is_done and not was_done:
                fields["done_at"] = stamp
                changed_keys.append("done_at")
            elif not is_done:
                fields["done_at"] = ""
                if old.get("done_at"):
                    changed_keys.append("done_at")
            else:
                fields["done_at"] = str(old.get("done_at") or "") or stamp
        # 写回：保留 id / created_at，替换其余规范字段
        item.clear()
        item["id"] = old["id"]
        item.update(fields)
        item["created_at"] = old.get("created_at") or stamp
        item["updated_at"] = stamp

        change_text = None
        act_kind = _activity_kind(key)
        if key == "tasks":
            if old.get("done") != fields.get("done"):
                change_text = ("完成任务：" if fields.get("done") else "重开任务：") + fields["title"]
                act_kind = "task"
            elif changed:
                change_text = "更新任务：" + fields["title"]
        elif key == "interviews":
            if old.get("status") != fields.get("status"):
                change_text = "面试状态：%s → %s（%s）" % (
                    old.get("status") or "待面", fields["status"], fields["round"])
            elif changed:
                change_text = "更新面试：%s · %s" % (fields["round"], _job_title(fields["job_id"]))
        elif key == "contacts":
            if old.get("last_contact_at") != fields.get("last_contact_at"):
                change_text = "记录已联系：" + fields["name"]
            elif changed:
                change_text = "更新联系人：" + fields["name"]
        elif key == "companies":
            if changed:
                change_text = "更新公司档案：" + fields["name"]
        if change_text:
            job_ref = fields.get("job_id") if key in ("tasks", "interviews") else ""
            _append_activity(store, act_kind, change_text, job_id=job_ref or "", ref_id=item["id"])
        _save_store(store)
        result = _public_item(key, item)
        if retained_stale:
            result["retained_stale_job_ids"] = retained_stale
        return result


def delete_item(kind, item_id):
    key = _kind(kind)
    if key == "documents":
        return delete_document(item_id)
    if key == "notes":
        raise CrmValidationError("活动记录不能通过这个接口删除")
    with _LOCK:
        store = load_store()
        item = _find(store, key, item_id)
        store[key].remove(item)
        label = {
            "contacts": "删除联系人：" + str(item.get("name") or ""),
            "interviews": "删除面试：%s · %s" % (item.get("round") or "面试", _job_title(item.get("job_id") or "")),
            "tasks": "删除任务：" + str(item.get("title") or ""),
            "companies": "删除公司档案：" + str(item.get("name") or ""),
        }.get(key, "删除记录")
        _append_activity(store, _activity_kind(key), label,
                         job_id=(item.get("job_id") or "") if key in ("tasks", "interviews") else "",
                         ref_id=item["id"])
        _save_store(store)
        return _public_item(key, item)


def toggle_task(task_id, done=None):
    with _LOCK:
        store = load_store()
        task = _find(store, "tasks", task_id)
        if done is None:
            target = not bool(task.get("done"))
        else:
            target = _as_bool(done, "完成状态 done")
        return update_item("tasks", task_id, {"done": target})


def touch_contact(contact_id, at=None):
    with _LOCK:
        when = _now_iso() if at is None else _norm_when(at, "最近联系时间", allow_date_only=True, required=True)
        return update_item("contacts", contact_id, {"last_contact_at": when})


def add_note(text, job_id="", at=None):
    text = _as_text(text, "记录内容", 3000, required=True)
    jid = str(job_id if job_id is not None else "").strip()
    with _LOCK:
        job_ids = _known_job_ids()
        if jid and jid not in job_ids:
            raise CrmValidationError(_unknown_job_message(jid))
        store = load_store()
        entry = _append_activity(store, "note", text, job_id=jid)
        if at is not None:
            entry["at"] = _norm_when(at, "记录时间", allow_date_only=False, required=True)
        _save_store(store)
        return _public_activity(entry)


def save_company(data):
    """公司档案 upsert：带 id → 更新；否则同名 → 更新；都不存在 → 新增。"""
    payload = data if isinstance(data, dict) else {}
    with _LOCK:
        store = load_store()
        target = None
        cid = str(payload.get("id") or "").strip()
        if cid:
            target = _find(store, "companies", cid)
        else:
            name = str(payload.get("name") or "").strip().casefold()
            if name:
                for company in store["companies"]:
                    if str(company.get("name") or "").strip().casefold() == name:
                        target = company
                        break
        if target is not None:
            return update_item("companies", target["id"], payload)
        return add_item("companies", payload)


# ---------------------------------------------------------------------------
# 文档资料：上传 / 更新 / 删除 / 下载
# ---------------------------------------------------------------------------

def _check_upload_filename(filename):
    if not isinstance(filename, str):
        raise CrmValidationError("缺少文件名")
    name = filename.strip()
    if not name:
        raise CrmValidationError("缺少文件名")
    if len(name) > 180:
        raise CrmValidationError("文件名太长（最多 180 个字符）")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise CrmValidationError("文件名里有不可见的控制字符")
    if "/" in name or "\\" in name:
        raise CrmValidationError("文件名不能包含路径分隔符")
    if name in (".", "..") or ".." in name:
        raise CrmValidationError("文件名不能包含 ..")
    if name.startswith("."):
        raise CrmValidationError("不支持隐藏文件")
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_DOCUMENT_EXTS:
        raise CrmValidationError(
            "不支持的文件类型。允许：" + " ".join(ALLOWED_DOCUMENT_EXTS)
        )
    return name, ext


def _decode_upload_content(payload):
    raw = None
    for key in ("content_base64", "content", "data_url", "data", "base64"):
        value = payload.get(key)
        if value not in (None, ""):
            raw = value
            break
    if raw is None:
        raise CrmValidationError("没有收到文件内容")
    if not isinstance(raw, str):
        raise CrmValidationError("文件内容要是 base64 字符串")
    if raw.startswith("data:"):
        head, sep, rest = raw.partition(",")
        if not sep or ";base64" not in head.lower():
            raise CrmValidationError("data URL 必须是 base64 形式")
        raw = rest
    raw = re.sub(r"\s+", "", raw)
    if not raw:
        raise CrmValidationError("文件是空的")
    if len(raw) > ((MAX_DOCUMENT_BYTES + 2) // 3) * 4 + 16:
        raise CrmValidationError("文件太大，单个文件最多 5MB")
    try:
        content = base64.b64decode(raw.encode("ascii"), validate=True)
    except (binascii.Error, ValueError, UnicodeEncodeError):
        raise CrmValidationError("文件内容不是有效的 base64")
    if not content:
        raise CrmValidationError("文件是空的")
    if len(content) > MAX_DOCUMENT_BYTES:
        raise CrmValidationError("文件太大，单个文件最多 5MB")
    return content


def _safe_stored_name(doc_id, filename, ext):
    stem = filename[: -len(ext)] if filename.lower().endswith(ext) else os.path.splitext(filename)[0]
    ascii_stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    ascii_stem = re.sub(r"[^A-Za-z0-9_-]+", "_", ascii_stem).strip("_-.")[:60] or "file"
    name = "%s_%s%s" % (doc_id, ascii_stem, ext)
    if not re.fullmatch(r"doc-[0-9a-f]{12}_[A-Za-z0-9_-]{1,60}\.[a-z0-9]{2,5}", name):
        raise CrmError("生成安全文件名失败")
    return name


def _write_file_atomic(final_path, content):
    directory = final_path.parent
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    fd, tmp = tempfile.mkstemp(prefix=".upload-", suffix=".tmp", dir=str(directory))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, final_path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def upload_document(payload):
    """payload: {filename, content_base64(或 data/data_url), category, job_id, notes}。"""
    if not isinstance(payload, dict):
        raise CrmValidationError("上传内容格式不对")
    filename, ext = _check_upload_filename(payload.get("filename") or payload.get("name"))
    content = _decode_upload_content(payload)
    category = _as_text(payload.get("category") or payload.get("kind") or "其他", "资料类别", 40) or "其他"
    notes = _as_text(payload.get("notes"), "资料备注", 3000)
    job_id = str(payload.get("job_id") or "").strip()
    mime = MIME_BY_EXT.get(ext, "application/octet-stream")
    digest = hashlib.sha256(content).hexdigest()

    with _LOCK:
        # 校验必须与随后的写文件 + 保存 store 在同一把共享锁内（与
        # jobkit_trash.trash_job 互斥）；否则校验通过后岗位可能刚好被移入
        # 回收站，仍然写出一份指向已回收岗位的新资料。
        if job_id and job_id not in _known_job_ids():
            raise CrmValidationError(_unknown_job_message(job_id))
        store = load_store()
        doc_id = _new_id(store, "documents")
        stored_name = _safe_stored_name(doc_id, filename, ext)
        directory = _files_dir()
        directory.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
        final_path = (directory / stored_name).resolve()
        if final_path.parent != directory.resolve():
            raise CrmStoreError("资料保存路径不合法")
        _write_file_atomic(final_path, content)
        record = {
            "id": doc_id,
            "filename": filename,
            "stored_name": stored_name,
            "ext": ext,
            "size": len(content),
            "mime": mime,
            "category": category,
            "job_id": job_id,
            "notes": notes,
            "uploaded_at": _now_iso(),
            "sha256": digest,
        }
        store["documents"].append(record)
        _append_activity(store, "document", "上传资料：" + filename[:120],
                         job_id=job_id, ref_id=doc_id)
        try:
            _save_store(store)
        except Exception:
            try:
                final_path.unlink()
            except OSError:
                pass
            raise
        return _public_document(record)


def _document_path(record):
    stored = str(record.get("stored_name") or "")
    if (not stored or "/" in stored or "\\" in stored or stored in (".", "..")
            or ".." in stored or stored.startswith(".")):
        raise CrmStoreError("资料记录损坏：文件名不合法")
    directory = _files_dir().resolve()
    path = (directory / stored).resolve()
    if path.parent != directory:
        raise CrmStoreError("资料记录损坏：路径不在 data/crm/files 内")
    return path


def _find_document(store, doc_id):
    wanted = str(doc_id if doc_id is not None else "").strip()
    for record in store.get("documents", []):
        if record.get("id") == wanted:
            return record
    raise CrmNotFound("找不到这条资料记录，可能已被删除")


def document_file(doc_id):
    """给路由层下载用：返回 {path, filename, mime, size}；文件不在 → 404。"""
    with _LOCK:
        store = load_store()
        record = _find_document(store, doc_id)
        path = _document_path(record)
        if not path.is_file():
            raise CrmNotFound("资料记录还在，但磁盘上的文件不见了")
        return {
            "path": str(path),
            "filename": str(record.get("filename") or path.name),
            "mime": str(record.get("mime") or "application/octet-stream"),
            "size": int(path.stat().st_size),
        }


def read_document(doc_id):
    """返回 (bytes, filename, mime)。"""
    info = document_file(doc_id)
    try:
        content = Path(info["path"]).read_bytes()
    except OSError:
        raise CrmNotFound("资料文件读取失败，可能已不在磁盘上")
    return content, info["filename"], info["mime"]


def update_document(doc_id, patch):
    if not isinstance(patch, dict):
        raise CrmValidationError("更新内容格式不对")
    with _LOCK:
        store = load_store()
        record = _find_document(store, doc_id)
        changed = False
        if "category" in patch:
            category = _as_text(patch.get("category") or "其他", "资料类别", 40) or "其他"
            if category != record.get("category"):
                record["category"] = category
                changed = True
        if "notes" in patch or "job_id" in patch:
            notes = _as_text(patch.get("notes", record.get("notes")), "资料备注", 3000) \
                if "notes" in patch else str(record.get("notes") or "")
            old_job_id = str(record.get("job_id") or "")
            if "job_id" in patch:
                job_id = str(patch.get("job_id") or "").strip()
                # 维持原失效关联（回收站 / 失联）可以；把资料改挂到另一个非活跃岗位
                # 或新建到非活跃岗位都不行；清空关联始终可以。
                if job_id and job_id != old_job_id and job_id not in _known_job_ids():
                    raise CrmValidationError(_unknown_job_message(job_id))
            else:
                job_id = old_job_id
            if notes != record.get("notes") or job_id != record.get("job_id"):
                record["notes"] = notes
                record["job_id"] = job_id
                changed = True
        if changed:
            record["updated_at"] = _now_iso()
            _append_activity(store, "document", "更新资料：" + str(record.get("filename") or "")[:120],
                             job_id=str(record.get("job_id") or ""), ref_id=str(record.get("id") or ""))
            _save_store(store)
        return _public_document(record)


def delete_document(doc_id):
    with _LOCK:
        store = load_store()
        record = _find_document(store, doc_id)
        path = _document_path(record)
        store["documents"].remove(record)
        _append_activity(store, "document", "删除资料：" + str(record.get("filename") or "")[:120],
                         job_id=str(record.get("job_id") or ""), ref_id=str(record.get("id") or ""))
        _save_store(store)
        try:
            path.unlink()
        except OSError:
            pass
        return _public_document(record)


# ---------------------------------------------------------------------------
# 路由分发（token 校验由 jobkit.py 做）
# ---------------------------------------------------------------------------

def _route_parts(path):
    text = str(path if path is not None else "")
    if "?" in text:
        text = text.split("?", 1)[0]
    text = urllib.parse.urlsplit(text).path.strip("/")
    for prefix in ("api/crm", "crm", "api"):
        if text == prefix:
            text = ""
            break
        if text.startswith(prefix + "/"):
            text = text[len(prefix) + 1:]
            break
    return [urllib.parse.unquote(part) for part in text.split("/") if part]


def _error_payload(exc):
    status = getattr(exc, "http_status", 400) or 400
    return {"ok": False, "error": str(exc), "http_status": int(status)}


def api_http_status(payload):
    """api_post/api_get 返回体里的建议 HTTP 状态码。"""
    if isinstance(payload, dict):
        try:
            return int(payload.get("http_status") or 200)
        except (TypeError, ValueError):
            return 200
    return 200


def api_get(query=None):
    """GET /api/crm 的返回体。query 目前不用，保留便于以后加过滤。"""
    try:
        return crm_state()
    except CrmError as exc:
        return _error_payload(exc)


def _attach_retained_stale_notice(result):
    """联系人更新保留了旧失效关联时，在 POST 返回顶层明确提示（不静默）。"""
    if not isinstance(result, dict):
        return result
    item = result.get("item")
    if not isinstance(item, dict):
        return result
    ids = item.get("retained_stale_job_ids")
    if not ids:
        return result
    result["retained_stale_job_ids"] = list(ids)
    message = ("原先关联的岗位已不在活跃岗位库，旧关联已原样保留（未解除）：%s。"
               "如需解除，请在更新该联系人时传 remove_linked_job_ids。" %
               "、".join(str(x) for x in ids))
    existing = result.get("warnings")
    warnings = list(existing) if isinstance(existing, list) else []
    warnings.append(message)
    result["warnings"] = warnings
    return result


def dispatch_post(path, data=None):
    """会抛 CrmError 的版本，供有统一异常处理的调用方使用。

    整个写操作与返回的 state 快照在同一把共享锁内完成（与 jobkit_trash
    的移入 / 恢复互斥）；内部函数取的是同一把可重入锁，不会自锁。
    """
    with _LOCK:
        return _attach_retained_stale_notice(_dispatch_post_locked(path, data))


def _dispatch_post_locked(path, data=None):
    payload = data if isinstance(data, dict) else {}
    parts = _route_parts(path)
    if not parts or parts[0].lower() in ("state", "refresh"):
        return {"ok": True, "state": crm_state()}
    head = parts[0].lower()
    if head in ("note", "notes"):
        entry = add_note(payload.get("text") or payload.get("note") or payload.get("body"),
                         payload.get("job_id") or "")
        return {"ok": True, "item": entry, "activity": entry, "state": crm_state()}
    key = _kind(head)
    rest = parts[1:]
    action = ""
    if len(rest) >= 2:
        action = str(rest[1] or "").strip().lower()
    if not action:
        possible = payload.get("action") or payload.get("op")
        if isinstance(possible, str):
            action = possible.strip().lower()

    if key == "documents":
        if not rest:
            if action in ("upload", "add", "create", "new", ""):
                doc = upload_document(payload)
                return {"ok": True, "item": doc, "document": doc, "state": crm_state()}
            raise CrmValidationError("不支持的资料操作")
        doc_id = rest[0]
        if action in ("delete", "remove", "del"):
            doc = delete_document(doc_id)
            return {"ok": True, "item": doc, "deleted": doc, "state": crm_state()}
        if action in ("", "update", "edit", "save"):
            doc = update_document(doc_id, payload)
            return {"ok": True, "item": doc, "document": doc, "state": crm_state()}
        raise CrmValidationError("不支持的资料操作")

    if not rest:
        item_id = str(payload.get("id") or "").strip()
        if item_id and action in ("", "update", "edit", "save"):
            item = update_item(key, item_id, payload)
            return {"ok": True, "item": item, "state": crm_state()}
        if action in ("", "add", "create", "new", "save"):
            if action == "save" and key == "companies":
                item = save_company(payload)
            else:
                item = add_item(key, payload)
            return {"ok": True, "item": item, "state": crm_state()}
        raise CrmValidationError("不支持的操作")

    item_id = rest[0]
    if action in ("delete", "remove", "del"):
        item = delete_item(key, item_id)
        return {"ok": True, "item": item, "deleted": item, "state": crm_state()}
    if action in ("toggle", "check") and key == "tasks":
        done = payload.get("done") if "done" in payload else None
        item = toggle_task(item_id, done)
        return {"ok": True, "item": item, "state": crm_state()}
    if action in ("contacted", "touch", "contact") and key == "contacts":
        item = touch_contact(item_id, payload.get("at") or payload.get("last_contact_at"))
        return {"ok": True, "item": item, "state": crm_state()}
    if action in ("", "update", "edit", "save"):
        item = update_item(key, item_id, payload)
        return {"ok": True, "item": item, "state": crm_state()}
    raise CrmValidationError("不支持的操作")


def api_post(path, data=None):
    """POST /api/crm/... 的 JSON-ready 返回体（错误时 ok:false + error + http_status）。"""
    try:
        return dispatch_post(path, data)
    except CrmError as exc:
        return _error_payload(exc)


if __name__ == "__main__":  # pragma: no cover - 手工排查用：只打印数量，不打印联系方式
    snapshot = crm_state()
    print("CRM 数据目录：", DATA_DIR)
    print("岗位 %(total_jobs)s · 联系人 %(contacts)s · 面试 %(pending_interviews)s 待面 · "
          "未完成任务 %(open_tasks)s · 待办合计 %(today_total)s" % snapshot["stats"])
