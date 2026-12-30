# -*- coding: utf-8 -*-
"""岗位回收站：仅支持用户明确发起的「移入回收站 / 从回收站恢复」。

设计边界（重要）
----------------
* 不提供永久删除接口，也不自动过期 / 自动清理。
* 只移动 data/jobs/<id>.json 这一个岗位主文件；reports / resumes / greetings /
  interview / CRM 等关联文件一个都不动，恢复后按原 id 继续可用。
* 回收站数据在 data/trash/ 下：
      jobs/<id>.json   回收站里的岗位文件（权威状态：它存在就代表岗位在回收站）
      meta/<id>.json   可选快照（移入时间、标题/公司/链接、当时已有产物），可以缺失或损坏
      log.jsonl        追加式操作日志，写入失败不影响主操作
  meta 永远不是判断岗位是否在回收站的前提；进程在两步之间崩溃时，列表用
  岗位文件的 mtime 合成 trashed_at，恢复/移入仍可正常工作。
* 状态变更必须持有 LOCK（jobkit.py 与本模块共用同一把 RLock）。LOCK 只包住
  本地文件读改写，不跨网络请求、AI 流或浏览器操作。
* 永不覆盖：移入时回收站已有同 id 文件则拒绝；恢复时 active 已有同 id 文件
  则拒绝（仅当两份内容完全一致时视为已完成恢复，清掉冗余的回收站副本）。
* 路径安全：只接受 [0-9a-z][0-9a-z-]{5,39} 的岗位 id；所有路径都做目录内
  校验并拒绝符号链接，不使用用户提供的 id 拼接任意路径。回收站根目录本身
  是符号链接时整体拒绝；log.jsonl 是符号链接时绝不追随写入或读取外部文件。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
import threading
import urllib.parse
from pathlib import Path

SAFE_JOB_ID_RE = re.compile(r"[0-9a-z][0-9a-z-]{5,39}")
LOCK = threading.RLock()
META_SCHEMA = 1
ON_CONFLICT_MODES = ("abort", "keep_both")


class TrashError(ValueError):
    """回收站操作失败。继承 ValueError，既有「ValueError → 400」调用方仍安全。"""

    def __init__(self, message, status=400, code="trash_error", extra=None):
        super().__init__(message)
        self.status = int(status)
        self.code = code
        self.extra = dict(extra or {})


class JobTrashedError(KeyError):
    """岗位在回收站，拒绝读取 / 修改 / 用旧对象重建。继承 KeyError 沿用 404。

    POST /api/ai/run 等写接口在 do_POST 里先于 KeyError 单独捕获，返回 409。
    """

    status = 409
    code = "job_trashed"


def normalize_url(url: str) -> str:
    """与既有岗位去重完全相同的 URL 规范化口径（jobkit.normalize_url 委托到这里）。"""
    url = (url or "").strip()
    if not url:
        return ""
    try:
        p = urllib.parse.urlsplit(url)
    except Exception:
        return url
    drop_prefix = ("utm_", "spm", "from", "share", "track", "ref", "source", "ka")
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=False)
         if not k.lower().startswith(drop_prefix)]
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path,
                                    urllib.parse.urlencode(q), ""))


def safe_job_id(jid) -> bool:
    return isinstance(jid, str) and bool(SAFE_JOB_ID_RE.fullmatch(jid))


def _require_id(jid) -> str:
    if not safe_job_id(jid):
        raise TrashError("岗位 id 不合法", 400, "bad_id")
    return jid


def _now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _mtime_iso(path: Path) -> str:
    try:
        return dt.datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(
            timespec="seconds")
    except Exception:
        return ""


def _as_text(value, limit=240) -> str:
    return str(value or "")[:limit]


def _trash_dirs(trash_dir):
    """返回已经校验过位于回收站根目录内的 (root, jobs, meta)。"""
    raw_root = Path(trash_dir)
    # 先查根目录本身：否则 symlink 会被 resolve() 抹平，jobs/meta 的相对
    # 检查会落在链接目标里而放行，后续写操作就跑到回收站外了。
    if raw_root.is_symlink():
        raise TrashError("回收站目录不合法（根目录是符号链接，拒绝操作）", 500, "bad_dir")
    root = raw_root.resolve()
    jobs = root / "jobs"
    meta = root / "meta"
    for d in (jobs, meta):
        try:
            d.resolve().relative_to(root)
        except ValueError:
            raise TrashError("回收站目录不合法", 500, "bad_dir")
    return root, jobs, meta


def _safe_file(directory, jid, label="岗位"):
    """目录内 <safe-id>.json 的路径；拒绝符号链接与任何目录外指向。"""
    jid = _require_id(jid)
    directory = Path(directory).resolve()
    raw = directory / (jid + ".json")
    if raw.is_symlink():
        raise TrashError("%s文件是符号链接，拒绝操作" % label, 409, "symlink")
    resolved = raw.resolve()
    if resolved.parent != directory or resolved.name != raw.name:
        raise TrashError("%s路径不合法" % label, 400, "bad_path")
    return raw


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json_atomic(path: Path, obj) -> None:
    """隐藏临时文件 + fsync + os.replace；临时名唯一，崩溃后不会冒充正式数据。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(
        ".%s.%s.%s.%s.tmp" % (path.name, os.getpid(), threading.get_ident(),
                              secrets.token_hex(4)))
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False, indent=2))
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _append_log(root: Path, event: dict) -> None:
    """审计日志；任何失败都吞掉，绝不因为日志影响移入 / 恢复。

    ``logged_at`` 用微秒时间，只供同一次运行里的迟到结果识别（见
    ``job_trashed_since``）；人类看的 ``at`` 仍是秒级。
    root 或 log.jsonl 是符号链接时不写（O_NOFOLLOW 兜底防竞态），
    绝不追随到回收站外的文件。
    """
    try:
        root = Path(root)
        log_path = root / "log.jsonl"
        if root.is_symlink() or log_path.is_symlink():
            return
        rec = dict(event)
        rec.setdefault("logged_at", dt.datetime.now().astimezone().isoformat(
            timespec="microseconds"))
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(log_path), flags, 0o600)
        try:
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
    except Exception:
        pass


_TRASH_LOG_ACTIONS = ("trash", "restore", "restore_idempotent")
# 同一进程内的最近一次移入/恢复时间；审计日志写入失败时仍能识别迟到结果
# （重启后没有进行中的 AI 任务，无需持久化）。只在 LOCK 内更新。
_EPOCHS = {}


def _note_mutation(jid: str) -> None:
    _EPOCHS[jid] = dt.datetime.now().astimezone()


def job_trashed_since(trash_dir, jid: str, since_iso: str) -> bool:
    """只读审计：岗位在 ``since_iso`` 之后（含）是否被移入或恢复过。

    用于阻止「AI 生成期间被移入回收站、之后又恢复」时，晚到的旧结果覆盖
    当前岗位/产物。只读审计日志，找不到日志或旧格式记录返回 False；主防
    线仍是 ``get_job``/``load_job`` 的回收态校验。
    """
    if not safe_job_id(jid) or not since_iso:
        return False
    try:
        since = dt.datetime.fromisoformat(str(since_iso))
        if since.tzinfo is None:
            since = since.astimezone()
    except Exception:
        return False
    # 根目录 / jobs / meta 非法（如符号链接）时直接拒绝，不能拿外部日志判断。
    root, _jobs, _meta = _trash_dirs(trash_dir)
    try:
        mark = _EPOCHS.get(jid)
        if mark is not None and mark >= since:
            return True
    except Exception:
        pass
    log_path = root / "log.jsonl"
    if log_path.is_symlink() or not log_path.is_file():
        return False
    try:
        raw_lines = log_path.read_text(
            encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return False
    for line in raw_lines:
        try:
            ev = json.loads(line)
            if ev.get("id") != jid or ev.get("action") not in _TRASH_LOG_ACTIONS:
                continue
            raw_ts = ev.get("logged_at") or ev.get("at")
            if not raw_ts:
                continue
            ts = dt.datetime.fromisoformat(str(raw_ts))
            if ts.tzinfo is None:
                ts = ts.astimezone()
            if ts >= since:
                return True
        except Exception:
            continue
    return False


def _artifact_snapshot(artifacts) -> dict:
    out = {}
    if isinstance(artifacts, dict):
        for k, v in artifacts.items():
            try:
                out[str(k)[:32]] = bool(v)
            except Exception:
                pass
    return out


def trash_has(trash_dir, jid) -> bool:
    """回收站 jobs 目录里是否存在该 id 的条目（可能是文件、目录或符号链接）。"""
    if not safe_job_id(jid):
        return False
    root, jobs, _meta = _trash_dirs(trash_dir)
    p = _safe_file(jobs, jid, "回收站岗位")
    return p.exists() or p.is_symlink()


def is_trashed(trash_dir, jid) -> bool:
    """岗位是否在回收站。路径异常时抛 TrashError（fail-closed，不静默放行写入）。"""
    return trash_has(trash_dir, jid)


def _load_trash_job(path: Path):
    raw = _read_json(path)
    if not isinstance(raw, dict):
        raise ValueError("not a dict")
    return raw


def _job_id_matches(raw: dict, jid: str) -> bool:
    fid = raw.get("id")
    return fid is None or str(fid) == jid


def trash_job(jid, *, jobs_dir, trash_dir, now=None, artifacts=None) -> dict:
    """把正常岗位文件原子移入回收站。不触碰任何关联文件；不覆盖已有回收站条目。"""
    with LOCK:
        jid = _require_id(jid)
        root, tjobs, tmeta = _trash_dirs(trash_dir)
        src = _safe_file(jobs_dir, jid, "岗位")
        dst = _safe_file(tjobs, jid, "回收站岗位")
        mpath = _safe_file(tmeta, jid, "回收站元数据")
        if not src.exists():
            if dst.exists():
                raise TrashError("岗位 %s 已经在回收站里" % jid, 409, "already_trashed",
                                 {"id": jid})
            raise TrashError("找不到岗位 %s" % jid, 404, "not_found", {"id": jid})
        if dst.exists():
            raise TrashError(
                "回收站里已有同 ID 岗位，拒绝覆盖；当前正常列表和回收站各有一份同 ID 数据，"
                "未做任何改动", 409, "trash_conflict",
                {"id": jid, "active_exists": True, "trash_exists": True})
        try:
            job = _load_trash_job(src)
        except Exception:
            raise TrashError("岗位文件损坏，未移入回收站", 500, "corrupt_job", {"id": jid})
        if not _job_id_matches(job, jid):
            raise TrashError("岗位文件里的 id 与文件名不一致，拒绝移动", 409, "id_mismatch",
                             {"id": jid})
        stamp = str(now or _now_iso())
        meta = {
            "schema": META_SCHEMA,
            "id": jid,
            "original_file": "data/jobs/%s.json" % jid,
            "trashed_at": stamp,
            "trashed_by": "user",
            "action": "trash",
            "title": _as_text(job.get("title")),
            "company": _as_text(job.get("company")),
            "url": _as_text(job.get("url"), 2000),
            "artifacts": _artifact_snapshot(artifacts),
        }
        tjobs.mkdir(parents=True, exist_ok=True)
        tmeta.mkdir(parents=True, exist_ok=True)
        try:
            # 同一锁内已确认 dst 不存在；os.replace 原子完成 jobs→trash。
            os.replace(str(src), str(dst))
        except OSError as exc:
            raise TrashError("移入回收站失败：%s" % exc, 500, "trash_failed", {"id": jid})
        # 岗位文件是权威状态：上面这一步成功，岗位就已经安全在回收站了。
        _note_mutation(jid)
        # meta 只是可选快照，写入失败不回滚（回滚反而可能在回滚失败时丢状态）。
        meta_written = False
        try:
            _write_json_atomic(mpath, meta)
            meta_written = True
        except Exception:
            meta_written = False
        _append_log(root, {"at": stamp, "action": "trash", "id": jid,
                           "title": meta["title"], "company": meta["company"],
                           "meta_written": meta_written})
        return {"id": jid, "trashed_at": stamp, "meta_written": meta_written,
                "artifacts": meta["artifacts"], "warnings": (
                    [] if meta_written else ["回收站元数据未写入；岗位文件已安全移入，"
                                             "列表会用文件时间显示移入时间。"])}


def _remove_meta(mpath: Path) -> None:
    try:
        if mpath.is_symlink() or mpath.exists():
            mpath.unlink()
    except OSError:
        pass


def _active_url_conflicts(jobs_dir, url_key: str, exclude_id: str = "") -> list:
    """扫描正常列表里与 url_key 同规范化链接的其它岗位。只读，不修改任何文件。"""
    conflicts = []
    if not url_key:
        return conflicts
    directory = Path(jobs_dir)
    try:
        paths = sorted(directory.glob("*.json"))
    except OSError:
        return conflicts
    for ap in paths:
        aid = ap.stem
        if aid == exclude_id or not safe_job_id(aid) or ap.is_symlink():
            continue
        try:
            other = _read_json(ap)
        except Exception:
            continue
        if not isinstance(other, dict):
            continue
        fid = other.get("id")
        if fid is not None and str(fid) != aid:
            continue
        if normalize_url(other.get("url") or "") != url_key:
            continue
        conflicts.append({
            "id": aid,
            "title": _as_text(other.get("title")),
            "company": _as_text(other.get("company")),
            "url": _as_text(other.get("url"), 2000),
            "reason": "same_normalized_url",
        })
    return conflicts


def restore_job(jid, *, jobs_dir, trash_dir, on_conflict="abort", now=None) -> dict:
    """把回收站岗位移回 data/jobs。绝不覆盖正常列表；默认遇同链接冲突不恢复。

    on_conflict:
      * "abort"（默认）——正常列表有同规范化 URL 的其它岗位时返回 409 并列出冲突。
      * "keep_both"——用户明确选择保留两份，仍会恢复（随后既有去重提示会把它们标为疑似重复）。
    同 id 的 active 文件无论哪种模式都不会被覆盖。
    """
    with LOCK:
        jid = _require_id(jid)
        if on_conflict not in ON_CONFLICT_MODES:
            raise TrashError("on_conflict 只能是 abort 或 keep_both", 400, "bad_conflict_mode")
        root, tjobs, tmeta = _trash_dirs(trash_dir)
        dst = _safe_file(tjobs, jid, "回收站岗位")
        src = _safe_file(jobs_dir, jid, "岗位")
        mpath = _safe_file(tmeta, jid, "回收站元数据")
        if not dst.exists():
            if src.exists():
                raise TrashError("岗位 %s 不在回收站里（当前在正常岗位列表）" % jid, 409,
                                 "not_trashed", {"id": jid})
            raise TrashError("回收站里找不到岗位 %s" % jid, 404, "trash_not_found",
                             {"id": jid})
        try:
            trash_job_data = _load_trash_job(dst)
        except Exception:
            raise TrashError("回收站里的岗位文件损坏，未恢复；文件仍保留在回收站", 500,
                             "corrupt_trash_job", {"id": jid})
        if not _job_id_matches(trash_job_data, jid):
            raise TrashError("回收站文件里的 id 与文件名不一致，拒绝恢复", 409,
                             "id_mismatch", {"id": jid})
        stamp = str(now or _now_iso())
        warnings = []
        title = _as_text(trash_job_data.get("title"))
        company = _as_text(trash_job_data.get("company"))

        if src.exists():
            # 备份合并 / 旧备份恢复等可能造成 active 与 trash 同 id 双份。
            try:
                active_data = _read_json(src)
            except Exception:
                active_data = None
            if active_data is not None and active_data == trash_job_data:
                # 正常列表已有完全相同的数据：恢复目标已达成，清理冗余回收站副本。
                try:
                    dst.unlink()
                except OSError as exc:
                    raise TrashError("清理回收站冗余副本失败，未完成恢复：%s" % exc, 500,
                                     "restore_failed", {"id": jid})
                _note_mutation(jid)
                _remove_meta(mpath)
                _append_log(root, {"at": stamp, "action": "restore_idempotent",
                                   "id": jid, "title": title, "company": company})
                return {"id": jid, "restored": True, "already_active": True,
                        "on_conflict": on_conflict, "url_conflicts": [], "warnings": warnings}
            raise TrashError(
                "正常列表里已有同 ID 岗位且内容与回收站副本不同，拒绝覆盖；两份都保留，"
                "请核对后再处理", 409, "active_id_conflict",
                {"id": jid, "conflict": "same_id_different_content",
                 "active_exists": True, "trash_exists": True,
                 "trash_title": title, "trash_company": company})

        url_key = normalize_url(trash_job_data.get("url") or "")
        url_conflicts = _active_url_conflicts(jobs_dir, url_key, exclude_id=jid)
        if url_conflicts and on_conflict == "abort":
            ids = "、".join(c["id"] for c in url_conflicts)
            raise TrashError(
                "正常岗位里已有同链接的岗位（%s），未恢复；确认要保留两份可显式使用 "
                "on_conflict=keep_both 重试" % ids, 409, "url_conflict",
                {"id": jid, "conflicts": url_conflicts})
        if url_conflicts:
            warnings.append("正常列表里已有同链接岗位（%s）；已按 on_conflict=keep_both 恢复，"
                            "保留两份并等待既有去重提示" % "、".join(c["id"] for c in url_conflicts))
        try:
            os.replace(str(dst), str(src))
        except OSError as exc:
            raise TrashError("恢复失败：%s" % exc, 500, "restore_failed", {"id": jid})
        # 岗位文件已经回到 data/jobs（权威状态成功）。清 meta 失败只会留下被列表忽略的孤儿。
        _note_mutation(jid)
        _remove_meta(mpath)
        _append_log(root, {"at": stamp, "action": "restore", "id": jid,
                           "title": title, "company": company,
                           "on_conflict": on_conflict,
                           "url_conflicts": [c["id"] for c in url_conflicts]})
        return {"id": jid, "restored": True, "already_active": False,
                "on_conflict": on_conflict, "url_conflicts": url_conflicts,
                "warnings": warnings}


def _entry_from(trash_path: Path, meta, active_exists: bool) -> dict:
    jid = trash_path.stem
    warnings = []
    raw = None
    corrupt = False
    try:
        raw = _load_trash_job(trash_path)
    except Exception:
        corrupt = True
        warnings.append("回收站岗位文件无法解析；文件仍保留，恢复会被拒绝")
    meta_dict = meta if isinstance(meta, dict) else {}
    stamp = meta_dict.get("trashed_at")
    stamp = str(stamp) if isinstance(stamp, str) and stamp.strip() else ""
    source = "meta"
    if not stamp:
        stamp = _mtime_iso(trash_path)
        source = "file_mtime"
    entry = {
        "id": jid,
        "title": _as_text((raw or {}).get("title")) or ("（损坏的回收站岗位文件）" if corrupt else ""),
        "company": _as_text((raw or {}).get("company")),
        "location": _as_text((raw or {}).get("location")),
        "salary": _as_text((raw or {}).get("salary")),
        "url": _as_text((raw or {}).get("url"), 2000),
        "source": _as_text((raw or {}).get("source"), 80),
        "status": _as_text((raw or {}).get("status"), 40),
        "score": (raw or {}).get("score"),
        "verdict": _as_text((raw or {}).get("verdict"), 40),
        "trashed_at": stamp,
        "trashed_at_source": source if stamp else "",
        "artifacts": _artifact_snapshot(meta_dict.get("artifacts")),
        "active_exists": bool(active_exists),
        "state": "conflict_same_id" if active_exists else "trashed",
        "corrupt": corrupt,
        "warnings": warnings,
    }
    if active_exists:
        entry["warnings"] = entry["warnings"] + [
            "正常列表里也存在同 ID 岗位（旧备份/合并可能造成）；回收站副本不会被自动覆盖或删除"]
    return entry


def list_trash(trash_dir, jobs_dir=None) -> dict:
    """列出回收站条目（只读）。返回 {"entries": [...], "warnings": [...]}。"""
    with LOCK:
        root, tjobs, tmeta = _trash_dirs(trash_dir)
        entries, warnings = [], []
        if not tjobs.is_dir():
            return {"entries": entries, "warnings": warnings}
        for p in sorted(tjobs.glob("*.json")):
            jid = p.name[:-5]
            if not safe_job_id(jid):
                warnings.append("跳过文件名不合规的回收站文件：%s" % p.name)
                continue
            if p.is_symlink() or not p.is_file():
                warnings.append("跳过符号链接或非普通文件的回收站条目：%s" % p.name)
                continue
            meta = None
            try:
                mp = _safe_file(tmeta, jid, "回收站元数据")
                if mp.exists() and not mp.is_symlink():
                    meta = _read_json(mp)
            except Exception:
                meta = None
            active_exists = False
            if jobs_dir is not None:
                try:
                    ap = _safe_file(jobs_dir, jid, "岗位")
                    active_exists = ap.exists() or ap.is_symlink()
                except Exception:
                    active_exists = False
            try:
                entries.append(_entry_from(p, meta, active_exists))
            except Exception as exc:  # noqa: BLE001 —— 单个坏条目不影响整份列表
                warnings.append("读取回收站条目 %s 失败：%s" % (jid, str(exc)[:120]))
        entries.sort(key=lambda e: (e.get("trashed_at") or "", e.get("id") or ""), reverse=True)
        return {"entries": entries, "warnings": warnings}


def get_trash_entry(jid, trash_dir, jobs_dir=None) -> dict:
    """读取单个回收站条目及岗位正文（只读；损坏文件抛 TrashError）。"""
    with LOCK:
        jid = _require_id(jid)
        root, tjobs, tmeta = _trash_dirs(trash_dir)
        p = _safe_file(tjobs, jid, "回收站岗位")
        if not p.exists():
            raise TrashError("回收站里找不到岗位 %s" % jid, 404, "trash_not_found", {"id": jid})
        try:
            raw = _load_trash_job(p)
        except Exception:
            raise TrashError("回收站里的岗位文件损坏，无法读取", 500, "corrupt_trash_job",
                             {"id": jid})
        meta = None
        try:
            mp = _safe_file(tmeta, jid, "回收站元数据")
            if mp.exists() and not mp.is_symlink():
                meta = _read_json(mp)
        except Exception:
            meta = None
        active_exists = False
        if jobs_dir is not None:
            try:
                ap = _safe_file(jobs_dir, jid, "岗位")
                active_exists = ap.exists() or ap.is_symlink()
            except Exception:
                active_exists = False
        return {"entry": _entry_from(p, meta, active_exists), "job": raw}


def trash_url_index(trash_dir) -> list:
    """回收站条目里可用于 URL 冲突提示的索引（只读，容错损坏文件/缺失 meta）。"""
    with LOCK:
        root, tjobs, tmeta = _trash_dirs(trash_dir)
        out = []
        if not tjobs.is_dir():
            return out
        for p in sorted(tjobs.glob("*.json")):
            jid = p.name[:-5]
            if not safe_job_id(jid) or p.is_symlink() or not p.is_file():
                continue
            title = company = url = ""
            valid = False
            try:
                raw = _load_trash_job(p)
                title = _as_text(raw.get("title"))
                company = _as_text(raw.get("company"))
                url = _as_text(raw.get("url"), 2000)
                valid = True
            except Exception:
                try:
                    mp = _safe_file(tmeta, jid, "回收站元数据")
                    if mp.exists() and not mp.is_symlink():
                        meta = _read_json(mp)
                        if isinstance(meta, dict):
                            title = _as_text(meta.get("title"))
                            company = _as_text(meta.get("company"))
                            url = _as_text(meta.get("url"), 2000)
                except Exception:
                    pass
            out.append({"id": jid, "title": title, "company": company, "url": url,
                        "url_key": normalize_url(url), "valid": valid})
        return out


def load_trash_jobs(trash_dir) -> list:
    """读回所有可解析、id 与文件名一致的回收站岗位原文（只读；供重复提示用）。"""
    with LOCK:
        root, tjobs, _tmeta = _trash_dirs(trash_dir)
        out = []
        if not tjobs.is_dir():
            return out
        for p in sorted(tjobs.glob("*.json")):
            jid = p.name[:-5]
            if not safe_job_id(jid) or p.is_symlink() or not p.is_file():
                continue
            try:
                raw = _load_trash_job(p)
            except Exception:
                continue
            if str(raw.get("id") or "") != jid:
                continue
            out.append(raw)
        return out
