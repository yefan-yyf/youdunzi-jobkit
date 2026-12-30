# -*- coding: utf-8 -*-
"""简历审阅工作台后端（版本 / 逐块 diff / 模板预览 / PDF / 本地 ATS 预检）。

只使用 Python 3.9+ 标准库。**不在模块顶层 import jobkit**：生成 HTML 和 PDF 时
才会在函数内部惰性 ``import jobkit as jk``，避免和 jobkit.py 的循环导入。

目录约定
--------
* 当前成品仍是 ``data/resumes/<job_id>.md``（保存 / 撤回 / 恢复 / AI 生成后都同步）。
* 版本库在 ``data/resume_workbench/<job_id>/``：``versions.json`` + ``vNNNN.md``。
* 设置（模板 / 版式 / 关键词）在 ``data/resume_workbench/settings.json``。
* PDF 导出到 ``data/resumes/<job_id>.pdf``，可用现有 ``/api/file/<job_id>/resume.pdf``
  访问（这正好是 jobkit.py 的 /api/file/ 规则里允许的 kind=resume, ext=pdf）。
* 本模块所有公开函数都从模块级 ``BASE_DIR`` 派生路径；测试 / 嵌入时可调用
  ``set_base_dir(tmp_path)`` 整体切到临时目录，绝不碰真实 data。

建议由 jobkit.py 接入的最小路由（token 校验仍由 jobkit.py 的 POST 入口统一做）::

    import jobkit_resume_review as jrv

    # GET /review
    self._send(200, read_ui("review.html"), "text/html; charset=utf-8")

    # GET /api/review?job=<id>
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
    self._json(jrv.api_dispatch("get", query=q))       # 未带 job 时返回岗位列表

    # POST /api/review/save | reject | restore | export | check | preview | settings
    action = path.rsplit("/", 1)[-1]
    body = json.loads(body_text or "{}")              # 已经过 token 校验
    self._json(jrv.api_dispatch(action, body=body))

``api_dispatch`` 统一返回 ``{"ok": True, ...}``；所有校验失败都是 ``ReviewError``
（``ValueError`` 子类），由路由层转成 ``{"ok": False, "error": 中文信息}`` 即可。

AI 生成结果接入（改 jobkit.py 时）
----------------------------------
在现有 ``jobkit_ai.apply_ai_result`` 把 md 覆盖 *之前* 调一次::

    jrv.record_generation(job_id, None, new_markdown, model)

``before=None`` 会在锁内自动读取当时的 ``data/resumes/<job_id>.md``（或当前版本），
存成生成前快照，并新建一个 ``source="ai"`` 的 after 版本（如果 after 与旧版相同则复用）。
如果只能覆盖之后才调用，请把旧 md 显式传入 ``before=old_text``；两种顺序都可，
但**推荐写前调用**：``before=None`` 才能稳定取到旧内容。函数自身也会把当前 md 写成
after，随后 jobkit 再写一次同样的内容没有影响。手动 ``save_version(..., source="ai")``
同样会带上 AI 来源标记。

关于 ATS：``check_resume`` 是本地确定性规则预检，不是真实 ATS，也不代表任何招聘平台
的筛选结果；分数只是自查用的加权分。
"""

from __future__ import annotations

import base64
import difflib
import hashlib
import html
import json
import os
import re
import tempfile
import threading
import urllib.parse
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import jobkit_fact_ledger as jfacts
import jobkit_ops as jops
import jobkit_trash as jtrash


class ReviewError(ValueError):
    """可展示给用户的中文错误（路由层可按 400 返回）。"""


# ---------------------------------------------------------------------------
# 路径与基础设施
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
JOBS_DIR = DATA_DIR / "jobs"
REPORTS_DIR = DATA_DIR / "reports"
RESUMES_DIR = DATA_DIR / "resumes"
WORKBENCH_DIR = DATA_DIR / "resume_workbench"
PROFILE_DIR = BASE_DIR / "profile"

_LOCK = threading.RLock()
_MAX_TEXT = 200000
_JOB_RE = re.compile(r"^[0-9a-z][0-9a-z-]{5,39}$")
_VID_RE = re.compile(r"^v[0-9]{4,8}$")
_SCHEMA = 1


def set_base_dir(base_dir: Any) -> Path:
    """把全部路径切到另一个工作台根目录（给测试 / 嵌入用），返回新根目录。"""
    global BASE_DIR, DATA_DIR, JOBS_DIR, REPORTS_DIR, RESUMES_DIR, WORKBENCH_DIR, PROFILE_DIR
    root = Path(base_dir).expanduser().resolve()
    BASE_DIR = root
    DATA_DIR = root / "data"
    JOBS_DIR = DATA_DIR / "jobs"
    REPORTS_DIR = DATA_DIR / "reports"
    RESUMES_DIR = DATA_DIR / "resumes"
    WORKBENCH_DIR = DATA_DIR / "resume_workbench"
    PROFILE_DIR = root / "profile"
    return root


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _check_job_id(job_id: Any) -> str:
    jid = str(job_id or "").strip()
    if not _JOB_RE.fullmatch(jid):
        raise ReviewError("岗位编号不合法")
    return jid


def _check_vid(vid: Any) -> str:
    s = str(vid or "").strip()
    if not _VID_RE.fullmatch(s):
        raise ReviewError("版本编号不合法")
    return s


def _atomic_text(path: Path, text: str) -> None:
    """同目录临时文件 + os.replace，避免写一半留下残文件。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _atomic_json(path: Path, payload: Any) -> None:
    _atomic_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _read_text(path: Path) -> str:
    path = Path(path)
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except IsADirectoryError:
        raise ReviewError("路径不是文件：%s" % path.name)
    except UnicodeDecodeError:
        raise ReviewError("文件不是 UTF-8 文本：%s" % path.name)


def _normalize(text: Any) -> str:
    """统一换行 / 末尾换行；纯空白视为空。保留行内空格与缩进。"""
    s = str(text if text is not None else "")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    if not s.strip():
        return ""
    return s.rstrip("\n") + "\n"


def _lines(text: str) -> List[str]:
    t = _normalize(text)
    if not t:
        return []
    return t[:-1].split("\n")


def _join_lines(lines: Sequence[str]) -> str:
    if not lines:
        return ""
    return "\n".join(lines) + "\n"


def _clean_label(value: Any, limit: int = 80) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _short(value: Any, limit: int = 28) -> str:
    s = re.sub(r"\s+", " ", str(value or "")).strip()
    return s if len(s) <= limit else s[: max(1, limit - 1)] + "…"


# ---------------------------------------------------------------------------
# 岗位 / 在线简历
# ---------------------------------------------------------------------------


def _work_dir(job_id: str) -> Path:
    return WORKBENCH_DIR / job_id


def _versions_path(job_id: str) -> Path:
    return _work_dir(job_id) / "versions.json"


def _md_path(job_id: str) -> Path:
    return RESUMES_DIR / (job_id + ".md")


def _pdf_path(job_id: str) -> Path:
    return RESUMES_DIR / (job_id + ".pdf")


def _pdf_meta_path(job_id: str) -> Path:
    """导出伴随记录：记下导出时的正文指纹、模板、版式，用来判断 PDF 是否过期。"""
    return _work_dir(job_id) / "pdf_export.json"


def _settings_path() -> Path:
    return WORKBENCH_DIR / "settings.json"


def _load_job(job_id: str) -> Optional[dict]:
    p = JOBS_DIR / (job_id + ".json")
    if not p.is_file():
        return None
    try:
        got = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(got, dict):
            return got
    except Exception:
        return None
    return None


def _job_company(job: Optional[dict]) -> str:
    if not isinstance(job, dict):
        return ""
    return str(job.get("company") or job.get("company_name") or "").strip()


def _job_brief(job_id: str, job: Optional[dict]) -> Dict[str, Any]:
    job = job if isinstance(job, dict) else {}
    md = _md_path(job_id)
    pdf = _pdf_path(job_id)
    return {
        "id": job_id,
        "title": str(job.get("title") or "").strip(),
        "company": _job_company(job),
        "location": str(job.get("location") or "").strip(),
        "salary": str(job.get("salary") or "").strip(),
        "status": str(job.get("status") or "").strip(),
        "score": job.get("score"),
        "has_resume": bool(_read_text(md).strip()),
        "has_pdf": bool(pdf.is_file()),
    }


def _list_jobs() -> List[Dict[str, Any]]:
    out: List[Tuple[float, Dict[str, Any]]] = []
    try:
        files = list(JOBS_DIR.glob("*.json")) if JOBS_DIR.is_dir() else []
    except OSError:
        files = []
    for p in files:
        jid = p.stem
        if not _JOB_RE.fullmatch(jid):
            continue
        job = _load_job(jid)
        if not isinstance(job, dict):
            continue
        try:
            mtime = p.stat().st_mtime
        except OSError:
            mtime = 0.0
        out.append((mtime, _job_brief(jid, job)))
    out.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in out]


def _load_online_resume():
    """读取当前在线简历（只读，不迁移不写入）。返回 (markdown, info)。"""
    info: Dict[str, Any] = {"available": False, "name": "", "id": "", "source": ""}
    lib = PROFILE_DIR / "resume_library"
    files: List[Path] = []
    try:
        files = [p for p in lib.glob("res-*.json") if p.is_file()] if lib.is_dir() else []
    except OSError:
        files = []
    idx: Optional[dict] = None
    try:
        raw = json.loads((lib / "index.json").read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            idx = raw
    except Exception:
        idx = None
    chosen: Optional[Path] = None
    if isinstance(idx, dict):
        active = str(idx.get("active_id") or "").strip()
        if active and not active.startswith("res-"):
            active = "res-" + active
        for f in files:
            if f.stem == active:
                chosen = f
                break
    if chosen is None and files:
        try:
            chosen = max(files, key=lambda p: p.stat().st_mtime)
        except OSError:
            chosen = files[0]
    if chosen is not None:
        try:
            rec = json.loads(chosen.read_text(encoding="utf-8"))
        except Exception:
            rec = None
        if isinstance(rec, dict):
            text = str(rec.get("online_md") or rec.get("source_text") or "").strip()
            if text and "PLACEHOLDER" not in text and "主简历尚未导入" not in text:
                info.update(
                    available=True,
                    name=str(rec.get("name") or "当前在线简历"),
                    id=str(rec.get("id") or chosen.stem),
                    source="library",
                )
                return _normalize(text), info
    legacy = PROFILE_DIR / "主简历.md"
    if legacy.is_file():
        try:
            text = legacy.read_text(encoding="utf-8").strip()
        except Exception:
            text = ""
        if text and "PLACEHOLDER" not in text and "主简历尚未导入" not in text and "尚未设置当前在线简历" not in text:
            info.update(available=True, name="主简历.md（旧入口）", id="legacy", source="legacy")
            return _normalize(text), info
    return "", info


# ---------------------------------------------------------------------------
# 版本库
# ---------------------------------------------------------------------------

_SOURCE_LABELS = {
    "base": "在线简历基准",
    "import": "已有定制版",
    "manual": "手动编辑",
    "ai": "AI 生成",
    "reject": "撤回修改",
    "restore": "版本恢复",
    "detected": "外部改动",
    "generation-before": "AI 生成前快照",
}
_SOURCE_DEFAULT_LABEL = {
    "base": "在线简历基准",
    "import": "已有定制版",
    "manual": "手动保存",
    "ai": "AI 生成",
    "reject": "撤回修改",
    "detected": "检测到外部改动",
    "generation-before": "AI 生成前快照",
}


def _clean_source(source: Any) -> str:
    s = str(source or "manual").strip().lower()
    if re.fullmatch(r"[a-z][a-z0-9_-]{0,23}", s):
        return s
    return "manual"


def _read_meta(job_id: str) -> Optional[dict]:
    p = _versions_path(job_id)
    if not p.is_file():
        return None
    try:
        meta = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ReviewError("版本索引 versions.json 读取失败（%s）；未自动覆盖，请先备份检查" % exc)
    if not isinstance(meta, dict) or not isinstance(meta.get("versions"), list):
        raise ReviewError("版本索引 versions.json 格式异常；未自动覆盖，请先备份检查")
    return meta


def _version_file(job_id: str, vid: str) -> Path:
    return _work_dir(job_id) / (_check_vid(vid) + ".md")


def _version_text(job_id: str, rec: dict) -> str:
    vid = _check_vid(rec.get("id"))
    p = _version_file(job_id, vid)
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ReviewError("找不到版本 %s 的正文文件，版本库可能不完整" % vid)
    except UnicodeDecodeError:
        raise ReviewError("版本 %s 的正文不是 UTF-8 文本" % vid)
    sha = str(rec.get("sha") or "")
    if sha and hashlib.sha256(text.encode("utf-8")).hexdigest()[:16] != sha:
        raise ReviewError("版本 %s 的正文校验失败，文件可能被改动过" % vid)
    return text


def _find_version(meta: dict, vid: str) -> Optional[dict]:
    for rec in meta.get("versions", []):
        if isinstance(rec, dict) and rec.get("id") == vid:
            return rec
    return None


def _new_version(
    job_id: str,
    meta: dict,
    text: str,
    label: Any = "",
    source: str = "manual",
    note: Any = "",
    model: Any = "",
) -> dict:
    """只负责落版本文件并追加记录；调用方负责设 current / 写 meta / 写 md。"""
    norm = _normalize(text)
    used = {str(v.get("id")) for v in meta.get("versions", []) if isinstance(v, dict)}
    seq = int(meta.get("next_seq") or 1)
    if seq < 1:
        seq = 1
    while ("v%04d" % seq) in used or (WORKBENCH_DIR / job_id / ("v%04d" % seq + ".md")).exists():
        seq += 1
    vid = "v%04d" % seq
    _atomic_text(_version_file(job_id, vid), norm)
    src = _clean_source(source)
    default_label = _SOURCE_DEFAULT_LABEL.get(src, src)
    rec: Dict[str, Any] = {
        "id": vid,
        "seq": seq,
        "label": _clean_label(label) or default_label,
        "source": src,
        "note": _clean_label(note, 500),
        "created_at": _now(),
        "chars": len(norm),
        "sha": hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16],
    }
    if model:
        rec["model"] = _short(model, 80)
    meta.setdefault("versions", []).append(rec)
    meta["next_seq"] = seq + 1
    meta["updated_at"] = rec["created_at"]
    return rec


def _public_version(rec: dict, meta: dict) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "id": rec.get("id", ""),
        "seq": rec.get("seq", 0),
        "label": rec.get("label", ""),
        "source": rec.get("source", "manual"),
        "source_label": _SOURCE_LABELS.get(str(rec.get("source") or ""), str(rec.get("source") or "")),
        "note": rec.get("note", ""),
        "created_at": rec.get("created_at", ""),
        "chars": rec.get("chars", 0),
        "sha": rec.get("sha", ""),
        "is_current": bool(meta.get("current_vid")) and rec.get("id") == meta.get("current_vid"),
        "is_base": rec.get("id") == meta.get("base_vid"),
    }
    if rec.get("model"):
        out["model"] = rec.get("model")
    return out


# 注意：旧 PDF 不再在保存新版本 / 恢复版本 / 撤回改动时删除。
# 导出记录（data/resumes/<job>_versions/pdf_export.json）里存着导出时的正文指纹、
# 模板与版式参数，_pdf_freshness 会据此把旧 PDF 标成 stale 并给出原因；界面会明确
# 写「旧版」并禁用/改文案为「重新导出 PDF」。没有导出记录的旧 PDF 也不会被删，
# 而是按「来源未知」标 stale，交由用户决定是否重新导出。
# 这样刷新页面或换模板之后，旧 PDF 仍可核对，也不会被当成最新版误投递。


def _read_current_md(job_id: str) -> str:
    return _normalize(_read_text(_md_path(job_id)))


def ensure_versions(job_id: str) -> dict:
    """确保版本索引存在且与 data/resumes/<job>.md 对齐；返回 meta。

    * 首次：以当前在线简历 markdown 作为 ``base`` 快照（拿不到时用最早的 md 或空）。
    * 已有索引：若 md 被外部改写且不等于任何版本，补一个 source="detected" 的版本；
      文件名内容等于旧版本时只移动 current 指针；md 被清空则 current 置空（历史保留）。
    * current_vid 为空字符串表示"还没有定制简历"：预览会回退到在线简历基准。
    """
    with _LOCK:
        jid = _check_job_id(job_id)
        work = _work_dir(jid)
        meta = _read_meta(jid)
        md = _read_current_md(jid)
        if meta is None:
            meta = {
                "schema": _SCHEMA,
                "job_id": jid,
                "created_at": _now(),
                "updated_at": _now(),
                "next_seq": 1,
                "base_vid": "",
                "current_vid": "",
                "versions": [],
                "generations": [],
            }
            online_text, online_info = _load_online_resume()
            if online_text:
                base_text = online_text
                base_label = "当前在线简历（基准）"
                base_note = "首次建立审阅基准时，从当前在线简历取的快照"
            elif md:
                base_text = md
                base_label = "当前版本（无在线基准）"
                base_note = "当时拿不到在线简历，用最早的定制版作为基准"
            else:
                base_text = ""
                base_label = "空白基准"
                base_note = "建立审阅时在线简历与定制简历都为空"
            base_rec = _new_version(jid, meta, base_text, label=base_label, source="base", note=base_note)
            meta["base_vid"] = base_rec["id"]
            meta["current_vid"] = ""
            if md:
                if md == base_text:
                    meta["current_vid"] = base_rec["id"]
                else:
                    cur = _new_version(
                        jid, meta, md, label="已有定制版", source="import",
                        note="初始化时从 data/resumes/%s.md 导入" % jid,
                    )
                    meta["current_vid"] = cur["id"]
            meta["updated_at"] = _now()
            work.mkdir(parents=True, exist_ok=True)
            _atomic_json(_versions_path(jid), meta)
            return meta

        # --- 已有索引：容错 + 与 md 对齐 ---------------------------------
        changed = False
        versions = [v for v in meta.get("versions", []) if isinstance(v, dict) and v.get("id")]
        meta["versions"] = versions
        known = {v["id"] for v in versions}
        base_vid = meta.get("base_vid") or ""
        if base_vid not in known:
            base_vid = next((v["id"] for v in versions if v.get("source") == "base"), "")
            if not base_vid and versions:
                base_vid = versions[0]["id"]
            if not base_vid:
                rec = _new_version(jid, meta, "", label="空白基准", source="base", note="修复空的版本库")
                base_vid = rec["id"]
            meta["base_vid"] = base_vid
            changed = True

        cur_vid = meta.get("current_vid") or ""
        if cur_vid and cur_vid not in known:
            cur_vid = ""
            changed = True

        if md:
            same_as_current = False
            if cur_vid:
                try:
                    same_as_current = _version_text(jid, _find_version(meta, cur_vid)) == md
                except ReviewError:
                    same_as_current = False
            if not same_as_current:
                found = ""
                for rec in reversed(versions):
                    try:
                        if _version_text(jid, rec) == md:
                            found = rec["id"]
                            break
                    except ReviewError:
                        continue
                if found:
                    cur_vid = found
                else:
                    rec = _new_version(
                        jid, meta, md, label="检测到外部改动", source="detected",
                        note="data/resumes/%s.md 在审阅台之外被改写，自动留档" % jid,
                    )
                    cur_vid = rec["id"]
                changed = True
        else:
            if cur_vid:
                cur_vid = ""
                changed = True

        if cur_vid != (meta.get("current_vid") or ""):
            meta["current_vid"] = cur_vid
            changed = True
        if changed:
            meta["updated_at"] = _now()
            _atomic_json(_versions_path(jid), meta)
        return meta


def list_versions(job_id: str) -> List[Dict[str, Any]]:
    """版本历史，新的在前；只读摘要（不含正文）。"""
    with _LOCK:
        jid = _check_job_id(job_id)
        meta = ensure_versions(jid)
        out: List[Dict[str, Any]] = []
        for rec in sorted(meta.get("versions", []), key=lambda v: int(v.get("seq") or 0), reverse=True):
            try:
                text = _version_text(jid, rec)
            except ReviewError:
                text = ""
            item = _public_version(rec, meta)
            preview = re.sub(r"\s+", " ", text).strip()
            item["preview"] = _short(preview, 120)
            out.append(item)
        return out


def _find_by_text(job_id: str, meta: dict, text: str) -> Optional[dict]:
    for rec in reversed(meta.get("versions", [])):
        try:
            if _version_text(job_id, rec) == text:
                return rec
        except ReviewError:
            continue
    return None


def _set_current(job_id: str, meta: dict, rec: Optional[dict]) -> None:
    """把 meta.current_vid 指向 rec（None 表示清空）并落 meta + md。

    旧 PDF 与导出记录保留不动：导出记录与当前正文/模板/版式的差异由
    _pdf_freshness 判定为 stale，界面据此标「旧版」并呼吁重新导出。
    """
    if rec is None:
        meta["current_vid"] = ""
        meta["updated_at"] = _now()
        _atomic_json(_versions_path(job_id), meta)
        try:
            _md_path(job_id).unlink()
        except FileNotFoundError:
            pass
        return
    text = _version_text(job_id, rec)
    meta["current_vid"] = rec["id"]
    meta["updated_at"] = _now()
    _atomic_json(_versions_path(job_id), meta)
    _atomic_text(_md_path(job_id), text)


def save_version(
    job_id: str,
    text: str,
    label: str = "",
    source: str = "manual",
    note: str = "",
) -> Dict[str, Any]:
    """手动 / 外部调用方保存一个新版本，并让它成为当前在线定制简历。

    内容与库中某个版本完全一致时不重复存文件，只把 current 指过去并返回
    ``reused=True``（但仍会同步 md）。返回版本摘要。
    """
    with _LOCK:
        jid = _check_job_id(job_id)
        norm = _normalize(text)
        if not norm:
            raise ReviewError("简历内容为空，未保存")
        if len(norm) > _MAX_TEXT:
            raise ReviewError("简历内容过长（超过 %d 字符），未保存" % _MAX_TEXT)
        meta = ensure_versions(jid)
        found = _find_by_text(jid, meta, norm)
        if found is not None:
            _set_current(jid, meta, found)
            rec = _public_version(found, meta)
            rec["reused"] = True
            return rec
        rec = _new_version(
            jid, meta, norm,
            label=_clean_label(label) or _SOURCE_DEFAULT_LABEL.get(_clean_source(source), "手动保存"),
            source=source, note=note,
        )
        _set_current(jid, meta, rec)
        out = _public_version(rec, meta)
        out["reused"] = False
        return out


def restore_version(job_id: str, vid: str) -> Dict[str, Any]:
    """把某个历史版本设为当前并写回 data/resumes/<job>.md（不新建版本）。"""
    with _LOCK:
        jid = _check_job_id(job_id)
        v = _check_vid(vid)
        meta = ensure_versions(jid)
        rec = _find_version(meta, v)
        if rec is None:
            raise ReviewError("找不到版本 %s" % v)
        unchanged = bool(meta.get("current_vid")) and meta.get("current_vid") == v and _read_current_md(jid) == _version_text(jid, rec)
        if not unchanged:
            _set_current(jid, meta, rec)
        out = _public_version(rec, meta)
        out["reused"] = unchanged
        return out


def record_generation(job_id: str, before: Optional[str] = None, after: str = "", model: str = "") -> Dict[str, Any]:
    """记录一次 AI 定制生成的 before/after 版本关系。

    在 jobkit_ai.apply_ai_result 覆盖 md *之前* 调用时传 ``before=None`` 最稳：
    自动读取当时的 md（无则空），并保存为生成前快照；``after`` 必须给新正文。
    若 after 与现有某版本同文（例如调用发生在覆盖之后并被 ensure 记成 detected），
    会复用并把 detected 版本改标为 ai。返回 before_vid / after_vid / version /
    generation / model / job。
    """
    with _LOCK:
        jid = _check_job_id(job_id)
        after_norm = _normalize(after)
        if not after_norm:
            raise ReviewError("AI 生成结果为空，未记录生成")
        meta = ensure_versions(jid)
        if before is None:
            before_norm = _read_current_md(jid)
        else:
            before_norm = _normalize(before)

        before_vid = ""
        if before_norm:
            old = _find_by_text(jid, meta, before_norm)
            if old is None:
                old = _new_version(
                    jid, meta, before_norm, label="AI 生成前快照", source="generation-before",
                    note="记录 AI 生成关系时补存的生成前正文",
                )
            before_vid = old["id"]

        after_rec = _find_by_text(jid, meta, after_norm)
        if after_rec is None:
            after_rec = _new_version(
                jid, meta, after_norm, label="AI 生成", source="ai",
                note=("模型：%s" % _short(model, 80)) if model else "", model=model,
            )
        else:
            if after_rec.get("source") == "detected":
                after_rec["source"] = "ai"
                after_rec["label"] = "AI 生成"
                if model:
                    after_rec["model"] = _short(model, 80)
            elif model and not after_rec.get("model"):
                after_rec["model"] = _short(model, 80)

        meta.setdefault("generations", []).append(
            {"at": _now(), "model": _short(model, 80), "before_vid": before_vid, "after_vid": after_rec["id"]}
        )
        # 截断过长的历史：只保留最近 200 条关系
        if len(meta["generations"]) > 200:
            meta["generations"] = meta["generations"][-200:]
        _set_current(jid, meta, after_rec)
        return {
            "job": jid,
            "before_vid": before_vid,
            "after_vid": after_rec["id"],
            "version": _public_version(after_rec, meta),
            "generation": meta["generations"][-1],
            "model": _short(model, 80),
        }


# ---------------------------------------------------------------------------
# 逐块 diff 与撤回
# ---------------------------------------------------------------------------

_EDIT_LABELS = {"add": "新增", "del": "删除", "replace": "修改", "same": "未变"}


def _change_id(from_vid: str, to_vid: str, typ: str, i1: int, i2: int, j1: int, j2: int, old: str, new: str) -> str:
    h = hashlib.sha1()
    for part in (from_vid, to_vid, typ, str(i1), str(i2), str(j1), str(j2), old, new):
        h.update(part.encode("utf-8"))
        h.update(b"\0")
    return "c-" + h.hexdigest()[:12]


def _build_diff_changes(
    base_lines: Sequence[str],
    cur_lines: Sequence[str],
    from_vid: str,
    to_vid: str,
    rejectable: bool,
) -> List[Dict[str, Any]]:
    """行级 diff：replace 段内部再比对一次，产出 add / del / replace / same 四类块。"""
    outer = difflib.SequenceMatcher(None, base_lines, cur_lines, autojunk=False)

    def add(typ: str, i1: int, i2: int, j1: int, j2: int, out: List[dict]) -> None:
        out.append({"type": typ, "i1": i1, "i2": i2, "j1": j1, "j2": j2})

    raw: List[dict] = []
    for tag, i1, i2, j1, j2 in outer.get_opcodes():
        if tag == "equal":
            add("same", i1, i2, j1, j2, raw)
        elif tag == "insert":
            add("add", i1, i2, j1, j2, raw)
        elif tag == "delete":
            add("del", i1, i2, j1, j2, raw)
        else:  # replace: 内部再按行对齐，把真正相同的行标成 same，只保留最小改动块
            sub = difflib.SequenceMatcher(None, base_lines[i1:i2], cur_lines[j1:j2], autojunk=False)
            for stag, a1, a2, b1, b2 in sub.get_opcodes():
                if stag == "equal":
                    add("same", i1 + a1, i1 + a2, j1 + b1, j1 + b2, raw)
                elif stag == "insert":
                    add("add", i1 + a1, i1 + a2, j1 + b1, j1 + b2, raw)
                elif stag == "delete":
                    add("del", i1 + a1, i1 + a2, j1 + b1, j1 + b2, raw)
                else:
                    add("replace", i1 + a1, i1 + a2, j1 + b1, j1 + b2, raw)

    # 相邻 same 合并，避免 replace 内部切出来的 same 与外部 same 碎成一堆
    merged: List[dict] = []
    for ch in raw:
        if (
            merged
            and ch["type"] == "same"
            and merged[-1]["type"] == "same"
            and merged[-1]["i2"] == ch["i1"]
            and merged[-1]["j2"] == ch["j1"]
        ):
            merged[-1]["i2"] = ch["i2"]
            merged[-1]["j2"] = ch["j2"]
        else:
            merged.append(dict(ch))

    out: List[Dict[str, Any]] = []
    for ch in merged:
        typ = ch["type"]
        i1, i2, j1, j2 = ch["i1"], ch["i2"], ch["j1"], ch["j2"]
        old_text = "\n".join(base_lines[i1:i2])
        new_text = "\n".join(cur_lines[j1:j2])
        primary = new_text if new_text else old_text
        change = {
            "id": _change_id(from_vid, to_vid, typ, i1, i2, j1, j2, old_text, new_text),
            "type": typ,
            "label": _EDIT_LABELS.get(typ, typ),
            "text": primary,
            "old_text": old_text,
            "new_text": new_text,
            "from": {"start": i1, "end": i2},
            "to": {"start": j1, "end": j2},
            "line_count": max(len(old_text.split("\n")) if old_text else 0, len(new_text.split("\n")) if new_text else 0),
            "rejectable": bool(rejectable and typ != "same"),
        }
        out.append(change)
    return out


def _diff_stats(changes: Sequence[dict]) -> Dict[str, int]:
    add_lines = del_lines = replace_hunks = same_lines = 0
    for ch in changes:
        typ = ch["type"]
        if typ == "add":
            add_lines += len(_lines(ch["new_text"])) if ch["new_text"] else 0
        elif typ == "del":
            del_lines += len(_lines(ch["old_text"])) if ch["old_text"] else 0
        elif typ == "replace":
            replace_hunks += 1
        elif typ == "same":
            same_lines += len(_lines(ch["text"])) if ch["text"] else 0
    return {
        "add": add_lines,
        "del": del_lines,
        "replace": replace_hunks,
        "same": same_lines,
        "changed": add_lines + del_lines + replace_hunks,
    }


def diff_changes(job_id: str, from_vid: Optional[str] = None, to_vid: Optional[str] = None) -> Dict[str, Any]:
    """比较两个版本。默认 from=基准，to=当前交付版（还没有定制版时等于基准）。"""
    with _LOCK:
        jid = _check_job_id(job_id)
        meta = ensure_versions(jid)
        fv = _check_vid(from_vid) if from_vid else (meta.get("base_vid") or "")
        tv = _check_vid(to_vid) if to_vid else (meta.get("current_vid") or meta.get("base_vid") or "")
        if not fv or _find_version(meta, fv) is None:
            raise ReviewError("找不到对比起点版本")
        if not tv or _find_version(meta, tv) is None:
            raise ReviewError("找不到对比终点版本")
        base_text = _version_text(jid, _find_version(meta, fv))
        cur_text = _version_text(jid, _find_version(meta, tv))
        changes = _build_diff_changes(
            _lines(base_text), _lines(cur_text), fv, tv,
            rejectable=(tv == (meta.get("current_vid") or "")),
        )
        f_label = str(_find_version(meta, fv).get("label") or fv)
        t_label = str(_find_version(meta, tv).get("label") or tv)
        return {
            "job": jid,
            "from_vid": fv,
            "to_vid": tv,
            "from_label": f_label,
            "to_label": t_label,
            "current_vid": meta.get("current_vid") or "",
            "base_vid": meta.get("base_vid") or "",
            "changes": changes,
            "stats": _diff_stats(changes),
            "changed": any(c["type"] != "same" for c in changes),
            "has_current": bool(meta.get("current_vid")),
        }


def reject_change(job_id: str, change_id: str, base_vid: Optional[str] = None) -> Dict[str, Any]:
    """把当前版中的这一块改回基准（或指定的 base_vid），保存为新版本并重新 diff。

    每次都在锁内重新计算 diff，用 change_id 找回对应块后再用最新行号替换，
    所以多次撤回 / 前一次撤回导致的行号漂移不会改错位置。change_id 找不到时
    会明确报错并提示刷新，不会做任何猜测。
    """
    with _LOCK:
        jid = _check_job_id(job_id)
        cid = str(change_id or "").strip()
        if not cid:
            raise ReviewError("缺少 change_id（要撤回的改动编号）")
        meta = ensure_versions(jid)
        cur_vid = meta.get("current_vid") or ""
        if not cur_vid:
            raise ReviewError("还没有定制简历，没有可撤回的改动")
        base = _check_vid(base_vid) if base_vid else (meta.get("base_vid") or "")
        diff = diff_changes(jid, base, cur_vid)
        change = next((c for c in diff["changes"] if c["id"] == cid), None)
        if change is None:
            raise ReviewError("这处修改已不存在或已变化，请刷新改动列表后再试")
        if not change.get("rejectable") or change["type"] == "same":
            raise ReviewError("这处内容不需要撤回")
        cur_lines = _lines(_version_text(jid, _find_version(meta, cur_vid)))
        base_lines = _lines(_version_text(jid, _find_version(meta, base)))
        i1, i2 = change["from"]["start"], change["from"]["end"]
        j1, j2 = change["to"]["start"], change["to"]["end"]
        # 用刚算出来的绝对行号替换：删除当前块，插入基准块
        new_lines = list(cur_lines[:j1]) + list(base_lines[i1:i2]) + list(cur_lines[j2:])
        new_text = _join_lines(new_lines)
        if new_text == _join_lines(cur_lines):
            raise ReviewError("这次撤回没有产生文本变化，请刷新后再试")
        label = "撤回：" + _short(change["text"] or change["old_text"] or "一处修改", 26)
        rec = _new_version(
            jid, meta, new_text, label=label, source="reject",
            note="对照 %s 撤回一处%s：%s" % (base, change["label"], _short(change["text"] or change["old_text"], 60)),
        )
        _set_current(jid, meta, rec)
        new_diff = diff_changes(jid)
        return {
            "job": jid,
            "version": _public_version(rec, meta),
            "reverted": {
                "id": cid,
                "type": change["type"],
                "label": change["label"],
                "text": change["text"],
                "from_vid": base,
            },
            "diff": new_diff,
            "current_vid": rec["id"],
            "stats": new_diff["stats"],
        }


# ---------------------------------------------------------------------------
# 版式设置 / 模板 / 预览 HTML
# ---------------------------------------------------------------------------

DEFAULT_OPTIONS: Dict[str, Any] = {
    "accent": "#0f766e",
    "font_size": 10.2,
    "line_height": 1.62,
    "margin": 14,
    "letter_spacing": 0.0,
    "paragraph_gap": 4.0,
    "page_size": "A4",
}
OPTION_LIMITS = {
    "font_size": (9.0, 12.0),
    "line_height": (1.4, 1.9),
    "margin": (10.0, 20.0),
    "letter_spacing": (0.0, 0.08),
    "paragraph_gap": (0.0, 12.0),
}
TEMPLATES: List[Dict[str, str]] = [
    {"id": "classic", "name": "经典青绿", "desc": "居中标题 + 青绿章节线，接近原来的定制简历风格"},
    {"id": "modern", "name": "现代清晰", "desc": "左对齐粗标题 + 色条章节，信息层级更鲜明"},
    {"id": "minimal", "name": "极简留白", "desc": "宋体衬线 + 居中标题，留白多、气质更安静"},
    {"id": "editorial", "name": "纸刊编辑", "desc": "宋体大标题 + 双线页眉 + 编号章节，像一页杂志内页"},
    {"id": "bold", "name": "醒目色带", "desc": "超大粗标题 + 实底色带章节，第一眼更有冲击力"},
    {"id": "ats-clean", "name": "ATS 友好", "desc": "纯黑简洁单栏，无表格，适合机器筛选场景"},
]
_TEMPLATE_IDS = [t["id"] for t in TEMPLATES]


def normalize_options(raw: Any = None) -> Dict[str, Any]:
    """合并默认选项并夹取到合法范围；非法 accent / page_size 回退默认。"""
    out = dict(DEFAULT_OPTIONS)
    if isinstance(raw, dict):
        val = raw.get("accent")
        if isinstance(val, str):
            m = re.fullmatch(r"#?([0-9a-fA-F]{6})", val.strip())
            if m:
                out["accent"] = "#" + m.group(1).lower()
        for key in ("font_size", "line_height", "margin", "letter_spacing", "paragraph_gap"):
            try:
                num = float(raw.get(key))
            except (TypeError, ValueError):
                continue
            if num != num or num in (float("inf"), float("-inf")):
                continue
            lo, hi = OPTION_LIMITS[key]
            num = max(lo, min(hi, num))
            if key == "font_size":
                out[key] = round(num, 1)
            elif key == "line_height":
                out[key] = round(num, 2)
            elif key == "letter_spacing":
                out[key] = round(num, 2)
            elif key == "paragraph_gap":
                out[key] = round(num, 1)
            else:
                out[key] = round(num, 1)
        page = str(raw.get("page_size") or "").strip().lower()
        if page in ("letter", "us-letter"):
            out["page_size"] = "Letter"
        elif page in ("a4",):
            out["page_size"] = "A4"
    return out


def _pick_template(template: Any, job_id: Optional[str] = None) -> str:
    if template is None or template == "":
        if job_id:
            return _effective_settings(job_id)[0]
        return "classic"
    t = str(template).strip().lower()
    if t not in _TEMPLATE_IDS:
        raise ReviewError("未知模板：%s" % str(template))
    return t


def _read_settings() -> dict:
    p = _settings_path()
    if not p.is_file():
        return {"schema": _SCHEMA, "updated_at": "", "global": {}, "jobs": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ReviewError("版式设置 settings.json 读取失败（%s）；未自动覆盖" % exc)
    if not isinstance(data, dict):
        raise ReviewError("版式设置 settings.json 格式异常；未自动覆盖")
    if not isinstance(data.get("global"), dict):
        data["global"] = {}
    if not isinstance(data.get("jobs"), dict):
        data["jobs"] = {}
    return data


def _coerce_keywords(value: Any) -> List[str]:
    """关键词：接受字符串（逗号 / 顿号 / 分号 / 换行分隔）或列表，去重保序。"""
    if value is None:
        return []
    parts: List[str] = []
    if isinstance(value, str):
        parts = re.split(r"[,，、;；\n]+", value)
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            if isinstance(item, str):
                parts.extend(re.split(r"[,，、;；\n]+", item))
            elif item is not None:
                parts.append(str(item))
    else:
        parts = [str(value)]
    out: List[str] = []
    seen = set()
    for p in parts:
        s = re.sub(r"\s+", " ", str(p or "")).strip()
        if not s:
            continue
        if len(s) > 48:
            s = s[:48]
        key = s.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
        if len(out) >= 24:
            break
    return out


def _effective_settings(job_id: Optional[str]) -> Tuple[str, Dict[str, Any], Optional[List[str]], bool]:
    data = _read_settings()
    g = data.get("global") if isinstance(data.get("global"), dict) else {}
    j = {}
    if job_id:
        jobs = data.get("jobs") if isinstance(data.get("jobs"), dict) else {}
        cand = jobs.get(job_id)
        if isinstance(cand, dict):
            j = cand
    t_raw = j.get("template") if isinstance(j.get("template"), str) else g.get("template")
    template = str(t_raw).strip().lower() if isinstance(t_raw, str) else "classic"
    if template not in _TEMPLATE_IDS:
        template = "classic"
    merged: Dict[str, Any] = {}
    if isinstance(g.get("options"), dict):
        merged.update(g["options"])
    if isinstance(j.get("options"), dict):
        merged.update(j["options"])
    options = normalize_options(merged)
    keywords: Optional[List[str]] = None
    explicit = False
    if "keywords" in j and j.get("keywords") is not None:
        keywords = _coerce_keywords(j.get("keywords"))
        explicit = True
    elif "keywords" in g and g.get("keywords") is not None:
        keywords = _coerce_keywords(g.get("keywords"))
        explicit = True
    return template, options, keywords, explicit


def _effective_show_photo(job_id: Optional[str]) -> bool:
    """当前工坊是否显示在线底稿照片：job 覆盖 global，默认显示；非法值按默认处理。"""
    data = _read_settings()
    g = data.get("global") if isinstance(data.get("global"), dict) else {}
    j = {}
    if job_id:
        jobs = data.get("jobs") if isinstance(data.get("jobs"), dict) else {}
        cand = jobs.get(job_id)
        if isinstance(cand, dict):
            j = cand
    for src in (j, g):
        if "show_photo" in src:
            value = src.get("show_photo")
            return value if isinstance(value, bool) else True
    return True


def _parse_show_photo(value: Any) -> Optional[bool]:
    """API 的 show_photo 参数：None 表示沿用已保存值；其它必须是 JSON 布尔。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    raise ReviewError("show_photo 必须是 true 或 false")


def _term_strings(value: Any) -> List[str]:
    out: List[str] = []
    if isinstance(value, str):
        out.extend(re.split(r"[,，、;；\n]+", value))
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            out.extend(_term_strings(item))
    elif isinstance(value, dict):
        for k in ("tag", "name", "term", "keyword", "text", "label", "query", "q", "title"):
            if k in value:
                out.extend(_term_strings(value.get(k)))
    return out


_TITLE_TERMS = [
    "抖音本地生活", "抖音电商", "抖音运营", "抖音", "巨量千川", "千川投手", "千川", "信息流",
    "投放优化", "投放", "投流", "短视频", "直播运营", "直播", "电商运营", "电商", "内容运营",
    "内容", "达人运营", "达人", "本地生活", "TikTok", "用户增长", "增长", "商业化", "广告",
    "素材", "编导", "剪辑", "数据分析", "项目管理", "团队管理", "品牌营销", "营销", "SOP",
    "ROI", "GMV",
]


def _report_terms(job_id: str) -> List[str]:
    """从评估报告的『关键词』行/段里尽量取词（没有就返回空列表）。"""
    p = REPORTS_DIR / (job_id + ".md")
    if not p.is_file():
        return []
    try:
        text = p.read_text(encoding="utf-8")
    except Exception:
        return []
    out: List[str] = []
    lines = text.splitlines()
    grab_next = False
    for ln in lines:
        s = ln.strip()
        if not s:
            # 「## 关键词」后可能隔着空行，空行不终止等待；遇到下一节标题才停止。
            continue
        if re.match(r"^#{1,6}\s*.*关键词", s) and "：" not in s and ":" not in s:
            grab_next = True
            continue
        if re.search(r"(核心|优先|建议|搜索)?关键词", s) and ("：" in s or ":" in s):
            rest = re.split(r"[：:]", s, maxsplit=1)[-1]
            out.extend(_term_strings(rest))
            grab_next = False
            continue
        if grab_next:
            if re.match(r"^#{1,6}\s", s):
                grab_next = False
                continue
            # 关键词段落里的 bullet / 编号去掉前缀再取词
            body = re.sub(r"^\s*(?:[-*+•]|\d+[.、)])\s+", "", s)
            out.extend(_term_strings(body))
            # 段落只取紧跟着的第一条内容；如果后面还有同级 bullet 继续读，遇到别的内容停止。
            grab_next = bool(re.match(r"^\s*(?:[-*+•]|\d+[.、)])\s+", s))
            continue
    return out


def _default_keywords(job_id: str, job: Optional[dict] = None) -> List[str]:
    job = job if isinstance(job, dict) else (_load_job(job_id) or {})
    words: List[str] = []
    for key in ("tags", "keywords", "search_keywords", "search_queries", "search_terms", "role_keywords"):
        if key in job:
            words.extend(_term_strings(job.get(key)))
    if isinstance(job.get("search"), dict):
        for key in ("keywords", "queries", "terms", "q"):
            if key in job["search"]:
                words.extend(_term_strings(job["search"][key]))
    title = str(job.get("title") or "")
    if title:
        low = title.casefold()
        for term in _TITLE_TERMS:
            if term.casefold() in low:
                words.append(term)
    words.extend(_report_terms(job_id))
    out: List[str] = []
    seen = set()
    for w in words:
        s = re.sub(r"\s+", " ", str(w or "")).strip()
        if not s or len(s) > 48:
            continue
        k = s.casefold()
        if k in seen:
            continue
        seen.add(k)
        out.append(s)
        if len(out) >= 16:
            break
    return out


def save_settings(
    job_id: Optional[str] = None,
    template: Optional[str] = None,
    options: Optional[dict] = None,
    keywords: Any = None,
    show_photo: Optional[bool] = None,
) -> Dict[str, Any]:
    """保存版式设置。job_id=None 写全局；None 参数表示该项沿用现状。

    ``keywords`` 传 "" 或 [] 表示显式"不要关键词"（不会回退默认词）。
    ``options`` 可只传部分字段，会与当前生效值合并后再夹取范围。
    ``show_photo`` 传 None 不改开关；传 False 隐藏照片，传 True 显示（无照片时也不报错）。
    """
    with _LOCK:
        jid = _check_job_id(job_id) if job_id else None
        data = _read_settings()
        g = data.setdefault("global", {})
        jobs = data.setdefault("jobs", {})
        if jid:
            entry = jobs.get(jid)
            if not isinstance(entry, dict):
                entry = {}
                jobs[jid] = entry
        else:
            entry = g
        if template is not None:
            t = str(template).strip().lower()
            if t not in _TEMPLATE_IDS:
                raise ReviewError("未知模板：%s" % str(template))
            entry["template"] = t
        if options is not None:
            if not isinstance(options, dict):
                raise ReviewError("options 必须是对象")
            merged: Dict[str, Any] = {}
            if isinstance(g.get("options"), dict):
                merged.update(g["options"])
            if jid:
                cur_entry = jobs.get(jid)
                if isinstance(cur_entry, dict) and isinstance(cur_entry.get("options"), dict):
                    merged.update(cur_entry["options"])
            merged.update(options)
            entry["options"] = normalize_options(merged)
        if keywords is not None:
            entry["keywords"] = _coerce_keywords(keywords)
        if show_photo is not None:
            if not isinstance(show_photo, bool):
                raise ReviewError("show_photo 必须是 true 或 false")
            entry["show_photo"] = show_photo
        data["schema"] = _SCHEMA
        data["updated_at"] = _now()
        _atomic_json(_settings_path(), data)
        return _public_settings(jid)


def _public_settings(job_id: Optional[str]) -> Dict[str, Any]:
    template, options, keywords, explicit = _effective_settings(job_id)
    if keywords is None:
        keywords = _default_keywords(job_id) if job_id else []
        is_default = True
    else:
        is_default = not explicit
    return {
        "template": template,
        "options": options,
        "keywords": keywords,
        "keywords_are_default": is_default,
        "show_photo": _effective_show_photo(job_id),
    }


_PHOTO_MAX_BYTES = 5 * 1024 * 1024
_PHOTO_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_PHOTO_B64_RE = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")
_PHOTO_DATA_URI_RE = re.compile(r"^data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/]+={0,2}$")
# 仅测试环境里 jrv 与 jrl 的路径可能不一致，需要临时重定向 jrl 的路径全局；
# 那时并发快照必须串行，否则一个线程的还原会让另一个线程读到错误的目录。
_PHOTO_PATH_LOCK = threading.RLock()
_UNSET = object()


def _call_active_photo() -> Any:
    """调用 jobkit_resume_lib.active_photo()；测试里 jrv 与 jrl 路径不一致时临时重定向 jrl 的路径全局。

    生产环境 jrl.PROFILE 与 jrv.PROFILE_DIR 指向同一目录，不会改任何全局；
    只有单元测试把 jrv 切到临时目录而 photo-core 的库模块仍默认项目路径时才需要重定向。
    """
    try:
        import jobkit_resume_lib as jrl
    except Exception:
        return None
    fn = getattr(jrl, "active_photo", None)
    if not callable(fn):
        return None
    lib_dir = PROFILE_DIR / "resume_library"
    target = {
        "BASE": BASE_DIR,
        "PROFILE": PROFILE_DIR,
        "LIB": lib_dir,
        "ORIGINALS": lib_dir / "originals",
        "INDEX": lib_dir / "index.json",
        "LEGACY_MAIN": PROFILE_DIR / "主简历.md",
        "PHOTOS": lib_dir / "photos",
    }
    if not any(hasattr(jrl, name) and getattr(jrl, name) != value
               for name, value in target.items()):
        # 生产环境（以及把 jrl 一并重定向的测试）路径一致：绝不改任何全局。
        try:
            return fn()
        except Exception:
            return None
    with _PHOTO_PATH_LOCK:
        return _call_active_photo_redirected(fn, jrl, target)


def _call_active_photo_redirected(fn: Any, jrl: Any, target: Dict[str, Any]) -> Any:
    """测试专用兜底：短暂把 jrl 的路径全局指向 jrv 的临时目录，调用后还原。"""
    saved: Dict[str, Any] = {}
    changed: List[str] = []
    try:
        for name, value in target.items():
            if not hasattr(jrl, name):
                continue
            if getattr(jrl, name) != value:
                saved[name] = getattr(jrl, name)
                setattr(jrl, name, value)
                changed.append(name)
        return fn()
    except Exception:
        return None
    finally:
        for name in changed:
            try:
                setattr(jrl, name, saved[name])
            except Exception:
                pass


def _active_photo_snapshot() -> Optional[Dict[str, Any]]:
    """只读当前在线底稿照片快照；任何异常、过期或不合契约的返回都当作「没有照片」。

    不调用 AI、不写盘；对 photo-core 给的 data URI 再做一次白名单/Base64/SHA256 校验，
    避免把任意字符串拼进 <img src> 或把非图片塞进 PDF。
    """
    try:
        raw = _call_active_photo()
    except Exception:
        raw = None
    if not isinstance(raw, dict):
        return None
    try:
        mime = raw.get("mime")
        if mime not in ("image/jpeg", "image/png", "image/webp"):
            return None
        rid = raw.get("resume_id")
        if not isinstance(rid, str) or not rid.strip() or len(rid) > 120:
            return None
        sha = raw.get("sha256")
        if not isinstance(sha, str) or not _PHOTO_SHA_RE.match(sha.lower()):
            return None
        sha = sha.lower()
        data_uri = raw.get("data_uri")
        prefix = "data:%s;base64," % mime
        if not isinstance(data_uri, str) or not data_uri.startswith(prefix):
            return None
        b64 = data_uri[len(prefix):]
        if (not b64 or len(b64) > 8 * 1024 * 1024 or not _PHOTO_B64_RE.match(b64)):
            return None
        try:
            blob = base64.b64decode(b64.encode("ascii"), validate=True)
        except Exception:
            return None
        if not blob or len(blob) > _PHOTO_MAX_BYTES:
            return None
        if hashlib.sha256(blob).hexdigest() != sha:
            return None
        if mime == "image/jpeg" and not blob.startswith(b"\xff\xd8\xff"):
            return None
        if mime == "image/png" and not blob.startswith(b"\x89PNG\r\n\x1a\n"):
            return None
        if mime == "image/webp" and not (blob.startswith(b"RIFF") and blob[8:12] == b"WEBP"):
            return None
        return {
            "resume_id": rid.strip(),
            "resume_name": str(raw.get("resume_name") or "")[:200],
            "mime": mime,
            "bytes": len(blob),
            "sha256": sha,
            "updated_at": str(raw.get("updated_at") or "")[:64],
            "filename": str(raw.get("filename") or "")[:200],
            "data_uri": prefix + b64,
        }
    except Exception:
        return None


def _public_photo(photo: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """照片元数据（不含 data URI）：给 state / PDF 新鲜度比对用。"""
    if not isinstance(photo, dict) or not photo.get("data_uri"):
        return {
            "available": False, "resume_id": "", "resume_name": "", "mime": "",
            "bytes": 0, "sha256": "", "updated_at": "", "filename": "", "url": "",
        }
    rid = str(photo.get("resume_id") or "")
    return {
        "available": True,
        "resume_id": rid,
        "resume_name": str(photo.get("resume_name") or ""),
        "mime": str(photo.get("mime") or ""),
        "bytes": int(photo.get("bytes") or 0),
        "sha256": str(photo.get("sha256") or ""),
        "updated_at": str(photo.get("updated_at") or ""),
        "filename": str(photo.get("filename") or ""),
        "url": "/api/resumes/photo/" + urllib.parse.quote(rid, safe="") if rid else "",
    }


_RESUME_CSS = r"""
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body { background: transparent; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
.resume {
  width: @@page_w@@mm; min-height: @@page_h@@mm; margin: 18px auto;
  padding: @@margin@@mm; background: #fff; color: #222b25;
  font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", "Source Han Sans SC", sans-serif;
  font-size: @@font_size@@pt; line-height: @@line_height@@; letter-spacing: @@letter_spacing@@em;
  box-shadow: 0 16px 44px -24px rgba(22, 33, 27, .35);
  overflow-wrap: anywhere;
}
.resume h1 { margin: 0 0 .55em; font-size: 2.05em; line-height: 1.28; font-weight: 700; letter-spacing: calc(.01em + @@letter_spacing@@em); }
.resume h2 {
  margin: 1.15em 0 .45em; padding-bottom: .22em; font-size: 1.2em; line-height: 1.35;
  color: var(--accent); font-weight: 700; letter-spacing: calc(.02em + @@letter_spacing@@em);
}
.resume h3 { margin: .78em 0 .22em; font-size: 1.03em; line-height: 1.45; font-weight: 700; color: #1f322a; }
.resume h4 { margin: .6em 0 .2em; font-size: 1em; font-weight: 700; }
.resume p { margin: @@paragraph_gap@@pt 0; }
.resume ul, .resume ol { margin: @@paragraph_gap@@pt 0; padding-left: 1.35em; }
.resume li { margin: .18em 0; }
.resume li > p { margin: .15em 0; }
.resume strong { font-weight: 700; color: #141b17; }
.resume blockquote { margin: .45em 0; padding: .28em .8em; border-left: 3px solid #c8cec8; color: #4b554d; background: #fafaf8; }
.resume table { width: 100%; border-collapse: collapse; font-size: .95em; margin: .5em 0; }
.resume th, .resume td { padding: .3em .45em; text-align: left; vertical-align: top; border: 1px solid #d9ddd8; }
.resume th { background: #f4f6f3; }
.resume code { padding: 0 .2em; border-radius: 3px; background: #f2f4f1; font-family: ui-monospace, Menlo, Consolas, monospace; font-size: .93em; }
.resume pre { margin: .4em 0; padding: .55em .7em; background: #f5f6f4; border-radius: 5px; white-space: pre-wrap; }
.resume pre code { background: transparent; padding: 0; }
.resume hr { margin: .9em 0; border: 0; border-top: 1px solid #d5dad5; }
.resume a { color: var(--accent); text-decoration: none; }
.resume mark.rv-kw-mark {
  background: #ffec99; color: inherit; padding: 0 .08em; border-radius: 2px;
  box-shadow: inset 0 -1px 0 #d9a400;
}
.resume .empty-doc { padding: 2em 0; text-align: center; color: #8a9088; }
@page { size: @@page_size@@; margin: @@margin@@mm; }
@media print {
  body { background: #fff; }
  .resume { width: auto; min-height: 0; margin: 0; padding: 0; box-shadow: none; }
  .resume h1, .resume h2, .resume h3 { break-after: avoid; }
  .resume p, .resume li { orphans: 2; widows: 2; }
}
"""

_TEMPLATE_CSS = {
    "classic": r"""
.tpl-classic .resume { border-top: 5px solid var(--accent); }
.tpl-classic .resume h1 { text-align: center; letter-spacing: calc(.04em + @@letter_spacing@@em); }
.tpl-classic .resume h1 + p { text-align: center; color: #57645b; }
.tpl-classic .resume h2 { border-bottom: 1.5px solid var(--accent); }
""",
    "modern": r"""
.tpl-modern .resume { font-family: "Helvetica Neue", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif; }
.tpl-modern .resume h1 { font-size: 2.3em; font-weight: 800; letter-spacing: calc(-.01em + @@letter_spacing@@em); border-left: 6px solid var(--accent); padding-left: .35em; margin-bottom: .42em; }
.tpl-modern .resume h2 { border: 0; border-left: 4px solid var(--accent); padding-left: .45em; margin-top: 1.25em; font-size: 1.14em; letter-spacing: calc(.03em + @@letter_spacing@@em); }
.tpl-modern .resume h3 { color: var(--accent); }
""",
    "minimal": r"""
.tpl-minimal .resume { font-family: "Songti SC", "STSong", "Noto Serif CJK SC", "Source Han Serif SC", Georgia, serif; color: #232323; }
.tpl-minimal .resume h1 { text-align: center; font-weight: 500; font-size: 2em; letter-spacing: calc(.12em + @@letter_spacing@@em); }
.tpl-minimal .resume h1 + p { text-align: center; color: #555; }
.tpl-minimal .resume h2 { color: #232323; border-bottom: 1px solid var(--accent); font-size: 1.03em; letter-spacing: calc(.12em + @@letter_spacing@@em); font-weight: 600; }
.tpl-minimal .resume h3 { font-weight: 600; }
.tpl-minimal .resume li { margin: .25em 0; }
""",
    "editorial": r"""
.tpl-editorial .resume {
  font-family: "Songti SC", "STSong", "Noto Serif CJK SC", "Source Han Serif SC", Georgia, serif;
  color: #24231f; border-top: 5px solid #24231f; counter-reset: rv-sec;
}
.tpl-editorial .resume h1 { font-size: 2.7em; font-weight: 600; letter-spacing: calc(.08em + @@letter_spacing@@em); margin-bottom: .3em; }
.tpl-editorial .resume h1 + p { padding-bottom: .55em; border-bottom: 3px double #24231f; color: #5a564d; letter-spacing: .03em; }
.tpl-editorial .resume h2 {
  counter-increment: rv-sec; display: flex; align-items: baseline; gap: .7em;
  margin-top: 1.45em; padding: 0 0 .3em; border-bottom: 1px solid #24231f;
  color: #24231f; font-size: 1.04em; letter-spacing: calc(.2em + @@letter_spacing@@em); font-weight: 700;
}
.tpl-editorial .resume h2::before {
  content: counter(rv-sec, decimal-leading-zero); color: var(--accent); font-size: .92em;
  letter-spacing: .06em; font-weight: 600; font-variant-numeric: tabular-nums;
}
.tpl-editorial .resume h3 { color: #24231f; font-weight: 700; font-size: 1.02em; }
.tpl-editorial .resume strong { color: #24231f; }
.tpl-editorial .resume a { color: #24231f; text-decoration: underline; text-decoration-color: var(--accent); text-underline-offset: .15em; }
.tpl-editorial .resume blockquote { border-left: 3px solid var(--accent); background: #f7f5ef; color: #4c483f; }
""",
    "bold": r"""
.tpl-bold .resume { font-family: "Helvetica Neue", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif; color: #17201a; }
.tpl-bold .resume h1 { font-size: 2.85em; font-weight: 900; letter-spacing: calc(-.02em + @@letter_spacing@@em); line-height: 1.1; margin-bottom: .3em; }
.tpl-bold .resume h1 + p { font-size: 1.06em; font-weight: 600; color: #1c2b24; }
.tpl-bold .resume h2 {
  margin: 1.35em -.35em .55em; padding: .26em .55em; border: 0;
  background: var(--accent); color: #fff; font-size: 1.12em; font-weight: 800;
  letter-spacing: calc(.08em + @@letter_spacing@@em);
}
.tpl-bold .resume h3 { color: #111; font-weight: 800; font-size: 1.04em; }
.tpl-bold .resume strong { color: #111; }
.tpl-bold .resume a { color: var(--accent); text-decoration: underline; }
.tpl-bold .resume blockquote { border-left: 4px solid var(--accent); background: #f3f6f4; }
""",
    "ats-clean": r"""
.tpl-ats-clean .resume { font-family: Arial, Helvetica, "PingFang SC", "Microsoft YaHei", sans-serif; color: #111; }
.tpl-ats-clean .resume h1 { text-align: left; font-size: 1.8em; }
.tpl-ats-clean .resume h2 { color: #111; border-bottom: 1px solid var(--accent); font-size: 1.12em; letter-spacing: .02em; }
.tpl-ats-clean .resume h3 { color: #111; }
.tpl-ats-clean .resume a { color: #111; text-decoration: underline; }
""",
}


_PHOTO_CSS = r"""
/* 简历照片：固定相框 + object-fit:contain（不拉伸、不裁切原图）；仅在有照片且开关打开时注入 */
.resume-photo-wrap {
  float: right; margin: 0 0 1.15em 1.5em; padding: 1.6mm;
  background: #faf8f4; border: 1px solid #dcd5c8; border-radius: 4px;
  break-inside: avoid; page-break-inside: avoid;
}
.resume-photo {
  display: block; width: 26mm; height: 34mm;
  object-fit: contain; object-position: center;
  background: #f1ede4; border: 0; border-radius: 2px;
}
/* 照片右浮动时，后续节标题/表格等整块下移，绝不压字或让底色盖住照片 */
.resume h2, .resume h3, .resume h4, .resume blockquote, .resume table, .resume hr, .resume pre { clear: both; }
/* classic / minimal 是居中气质：照片也水平居中，成为页首肖像 */
.tpl-classic .resume-photo-wrap, .tpl-minimal .resume-photo-wrap {
  float: none; width: fit-content; margin: 0 auto 1.15em;
}
.tpl-classic .resume-photo-wrap {
  padding: 2mm; background: #fff; border: 1.5px solid var(--accent); border-radius: 3px;
  box-shadow: 0 0 0 3px #fff, 0 0 0 4px #ece6d9;
}
.tpl-classic .resume-photo { width: 27mm; height: 36mm; background: #f7f4ee; border-radius: 0; }
.tpl-modern .resume-photo-wrap { padding: 1.2mm; background: #fff; border: 2px solid var(--accent); border-radius: 10px; }
.tpl-modern .resume-photo { border-radius: 7px; background: #f1f4f2; }
.tpl-minimal .resume-photo-wrap { padding: 2mm; background: #fff; border: 1px solid #cfc8b8; border-radius: 0; }
.tpl-minimal .resume-photo { width: 25mm; height: 33mm; border-radius: 0; background: #f6f3ec; }
.tpl-editorial .resume-photo-wrap { padding: 2mm; background: #fff; border: 1px solid #24231f; border-radius: 0; }
.tpl-editorial .resume-photo { width: 25mm; height: 33mm; border-radius: 0; background: #f4f1e8; }
/* editorial 抬头有双线：让 h1 后的联系行自成 BFC，双线只画在文字栏下，不被右浮动照片截断 */
.tpl-editorial .resume-photo-wrap + h1 + p { display: flow-root; }
.tpl-bold .resume-photo-wrap { padding: 0; background: transparent; border: 0; border-radius: 14px; }
.tpl-bold .resume-photo { border: 3px solid var(--accent); border-radius: 12px; background: #f1f3f1; }
.tpl-ats-clean .resume-photo-wrap { padding: 1mm; background: #fff; border: 1px solid #b8b8b8; border-radius: 0; }
.tpl-ats-clean .resume-photo { width: 24mm; height: 31mm; border-radius: 0; background: #f4f4f4; }
"""


_RV_MARK_TAG_RE = re.compile(r"(<[^>]+>)")


def _highlight_visible_text(body: str, keywords: List[str]) -> str:
    """给正文文本节点包 <mark>，标签、属性原样保留（正文来自 md_to_html 的转义结果）。

    - 关键词按字面量匹配（re.escape），不区分英文大小写；特殊正则字符不会当语法。
    - 先 html.unescape 再匹配，避免把 &amp; 之类的实体名一截两半；未命中的节点原样返回。
    - 长词优先，避免 "抖音运营" 先被较短的 "抖音" 拆开。
    """
    if not body or not keywords:
        return body
    words = sorted({str(w).strip() for w in keywords if str(w or "").strip()}, key=len, reverse=True)
    if not words:
        return body
    pattern = re.compile("|".join(re.escape(w) for w in words), re.IGNORECASE)
    parts = _RV_MARK_TAG_RE.split(body)
    for i, part in enumerate(parts):
        if not part or part.startswith("<"):
            continue
        text = html.unescape(part)
        if not pattern.search(text):
            continue
        chunks: List[str] = []
        last = 0
        for m in pattern.finditer(text):
            if m.start() == m.end():
                continue
            chunks.append(html.escape(text[last:m.start()], quote=False))
            chunks.append('<mark class="rv-kw-mark">' + html.escape(m.group(0), quote=False) + "</mark>")
            last = m.end()
        chunks.append(html.escape(text[last:], quote=False))
        parts[i] = "".join(chunks)
    return "".join(parts)


def _render_html(text: str, template: str, options: Dict[str, Any], title: str = "简历预览",
                  keywords: Optional[List[str]] = None,
                  photo: Optional[Dict[str, Any]] = None,
                  show_photo: bool = True) -> str:
    """用 md_to_html 的转义结果拼完整可打印 HTML；所有用户文本都在 md_to_html 内被转义。

    keywords 有值时只在可见文本节点加 <mark class="rv-kw-mark"> 高亮，不改动文字、标签或属性。
    不传 / 空列表时不加任何高亮，导出 PDF 不经过这里的关键词高亮。
    photo 为 _active_photo_snapshot() 的快照（含已校验的 data URI）；只有 show_photo 为真且照片
    合约时才会把 <img class="resume-photo"> 放进 article 顶部，且永远不参与关键词高亮文本
    （高亮只作用于 md_to_html 的正文，照片节点在其后拼接）。
    """
    import jobkit as jk  # 惰性导入，避免 jobkit.py 接入本模块时形成循环导入

    opts = normalize_options(options)
    page = opts["page_size"]
    page_w, page_h = (215.9, 279.4) if page == "Letter" else (210.0, 297.0)
    css = _RESUME_CSS + "\n" + _TEMPLATE_CSS.get(template, "")
    photo_uri = ""
    if show_photo and isinstance(photo, dict):
        cand = photo.get("data_uri")
        if isinstance(cand, str) and _PHOTO_DATA_URI_RE.match(cand):
            photo_uri = cand
            css += "\n" + _PHOTO_CSS
    css = css.replace("@@page_w@@", ("%g" % page_w))
    css = css.replace("@@page_h@@", ("%g" % page_h))
    css = css.replace("@@font_size@@", ("%g" % opts["font_size"]))
    css = css.replace("@@line_height@@", ("%g" % opts["line_height"]))
    css = css.replace("@@margin@@", ("%g" % opts["margin"]))
    css = css.replace("@@letter_spacing@@", ("%g" % opts["letter_spacing"]))
    css = css.replace("@@paragraph_gap@@", ("%g" % opts["paragraph_gap"]))
    css = css.replace("@@page_size@@", page)
    css = css.replace("@@page_w@@", ("%g" % page_w))  # 以防某种模板里二次出现（幂等占位）
    css = ":root { --accent: %s; }\n" % opts["accent"] + css
    body = jk.md_to_html(text or "")
    if not str(body or "").strip():
        body = '<p class="empty-doc">还没有可预览的简历正文。</p>'
    elif keywords:
        body = _highlight_visible_text(body, _coerce_keywords(keywords))
    photo_html = ""
    if photo_uri:
        photo_html = ('<figure class="resume-photo-wrap"><img class="resume-photo" src="%s" '
                      'alt="简历照片" decoding="sync"></figure>\n' % html.escape(photo_uri, quote=True))
        body = photo_html + body
    safe_title = html.escape(_short(title, 90))
    return (
        "<!doctype html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "<title>%s</title>\n<style>\n%s\n</style>\n</head>\n"
        "<body class=\"tpl-%s\">\n<article class=\"resume\" aria-label=\"简历预览\">\n%s\n</article>\n</body>\n</html>\n"
        % (safe_title, css, template, body)
    )


def _current_or_base_text(job_id: str, meta: Optional[dict] = None) -> Tuple[str, bool]:
    """返回（当前展示正文, 是否回退在线基准）。"""
    meta = meta if meta is not None else ensure_versions(job_id)
    cur = meta.get("current_vid") or ""
    if cur:
        rec = _find_version(meta, cur)
        if rec is None:
            raise ReviewError("版本索引的 current_vid 指向了不存在的版本")
        return _version_text(job_id, rec), False
    online_text, _info = _load_online_resume()
    return online_text, True


def _job_title(job_id: str) -> str:
    job = _load_job(job_id) or {}
    t = str(job.get("title") or "").strip()
    c = _job_company(job)
    if t and c:
        return "%s · %s" % (t, c)
    return t or "简历"


def preview(job_id: str, template: str = "classic", options: Optional[dict] = None, text: Optional[str] = None,
            keywords: Optional[List[str]] = None, show_photo: Optional[bool] = None,
            _photo: Any = _UNSET) -> str:
    """生成完整 HTML（内联 CSS、无脚本、无外链），可直接塞进 iframe srcdoc。

    text=None：用当前定制版；没有定制版时回退到当前在线简历（即"以基准为起点"）。
    传 text（包括空串）则按传入内容渲染，不落盘。template 传 None 会用已保存设置。
    keywords 传关键词列表 / 分隔字符串时，在预览的可见文本节点里高亮它们（不改正文）；不传不高亮。
    show_photo 传 True/False 可按草稿开关渲染；None 用已保存的当前岗位开关（默认显示）。
    当前底稿没有照片 / 照片失效时不会插入 <img>。_photo 仅供内部一次快照复用（不透传 API）。
    """
    if show_photo is not None and not isinstance(show_photo, bool):
        raise ReviewError("show_photo 必须是 true 或 false")
    with _LOCK:
        jid = _check_job_id(job_id)
        meta = ensure_versions(jid)
        if text is None:
            body_text, _using = _current_or_base_text(jid, meta)
        else:
            body_text = _normalize(text)
        tmpl = _pick_template(template, jid)
        opts = normalize_options(options) if options is not None else normalize_options(None)
        if show_photo is None:
            eff_show_photo = _effective_show_photo(jid)
        else:
            eff_show_photo = bool(show_photo)
        if not eff_show_photo:
            photo_snap = None
        elif _photo is not _UNSET:
            photo_snap = _photo
        else:
            photo_snap = _active_photo_snapshot()
        return _render_html(body_text, tmpl, opts, _job_title(jid) + " · 简历预览", keywords=keywords,
                            photo=photo_snap, show_photo=eff_show_photo)


# ---------------------------------------------------------------------------
# 本地确定性 ATS 预检
# ---------------------------------------------------------------------------

_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_PHONE_SEP_RE = re.compile(r"(?<!\d)1[3-9]\d[\s\-]\d{4}[\s\-]\d{4}(?!\d)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_DATE_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}\s*([.\-/年])\s*(?:0?[1-9]|1[0-2])\s*月?(?!\d)")
_BULLET_RE = re.compile(r"^\s*(?:[-*+•]|\d+[.、)])\s+\S")
# 数字是最稳的量化信号；「万 / 亿 / 元 / 倍」允许中文数字写法。
# 不把单字「千 / 百」当单位，否则「千川」「百度」会被误判成量化。
_QUANT_RE = re.compile(r"[0-9０-９]|[%％¥￥$]|(?:万元|亿元|万|亿|元|倍)")
_OUTCOME_RE = re.compile(
    r"提升|增长|提高|降低|减少|节省|达到|达成|实现|带来|贡献|突破|翻倍|扭亏|超额|转化|复购|留存|拉新|"
    r"成交|消耗|投产|ROI|GMV|营收|利润|曝光|播放|涨粉|粉丝|排名|第一|冠军|爆款|起量|放量|降本|增效",
    re.IGNORECASE,
)
_TABLE_RE = re.compile(r"^\s*\|.*\|\s*$", re.M)
_SECTION_WORDS = {
    "experience": ("工作经历", "工作经验", "实习经历", "工作履历"),
    "education": ("教育背景", "教育经历", "学历"),
    "skills": ("专业技能", "核心技能", "技能"),
    "summary": ("核心优势", "个人优势", "自我评价", "个人简介", "个人总结", "个人概述"),
}
_SECTION_LABELS = {
    "experience": "工作经历",
    "education": "教育背景",
    "skills": "专业技能",
    "summary": "核心优势 / 自我评价",
}


def _plain_text(text: str) -> str:
    t = text or ""
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    out: List[str] = []
    for ln in t.split("\n"):
        s = ln.strip()
        if not s:
            continue
        s = re.sub(r"^#{1,6}\s*", "", s)
        s = re.sub(r"^[-*+•]\s+", "", s)
        s = re.sub(r"^\d+[.、)]\s*", "", s)
        s = re.sub(r"^>\s*", "", s)
        s = s.replace("|", " ")
        s = re.sub(r"\*\*|__|~~|`", "", s)
        s = re.sub(r"(?<!\*)\*(?!\*)", "", s)
        s = re.sub(r"^---+$", "", s)
        s = s.strip()
        if s:
            out.append(s)
    return "\n".join(out)


def _estimate_pages(text: str, options: Optional[dict] = None) -> float:
    """按字号 / 行高 / 页边距 / 纸张做粗略容量估算（仅用于自查提示）。"""
    opts = normalize_options(options)
    page_w, page_h = (215.9, 279.4) if opts["page_size"] == "Letter" else (210.0, 297.0)
    margin_in = float(opts["margin"]) / 25.4
    usable_w = max(1.0, page_w / 25.4 - 2 * margin_in)
    usable_h = max(1.0, page_h / 25.4 - 2 * margin_in)
    font_in = float(opts["font_size"]) / 72.0
    plain = _plain_text(text)
    compact = re.sub(r"\s+", "", plain)
    if not compact:
        return 0.0
    cjk = len(re.findall(r"[\u3400-\u9fff\uf900-\ufaff]", plain))
    other = max(0, len(compact) - cjk)
    units = cjk * 1.0 + other * 0.55
    units_per_line = max(8.0, usable_w / font_in)
    body_lines = units / units_per_line
    # 每个非空行算一点段间距，标题再多一点点
    blocks = [ln for ln in text.split("\n") if ln.strip()]
    block_extra = 0.0
    for ln in blocks:
        s = ln.strip()
        if re.match(r"^#{1,4}\s", s):
            block_extra += 0.75
        elif _BULLET_RE.match(ln):
            block_extra += 0.12
        else:
            block_extra += 0.32
    line_height_in = font_in * float(opts["line_height"])
    lines_per_page = max(8.0, usable_h / max(0.05, line_height_in))
    return round((body_lines + block_extra) / lines_per_page, 2)


def _kw_detail(keywords: Sequence[str], hits: Sequence[str], total: int) -> str:
    hit_list = "、".join(hits[:8]) if hits else "无"
    miss = [k for k in keywords if k not in hits]
    miss_list = "、".join(miss[:8]) if miss else "无"
    return "命中 %d/%d 个关键词（%d%%）。命中：%s%s；未命中：%s%s" % (
        len(hits), total, int(round(len(hits) * 100.0 / max(1, total))), hit_list,
        "…" if len(hits) > 8 else "", miss_list, "…" if len(miss) > 8 else "",
    )


_CHECK_SUGGEST = {
    "layout": "把表格/分栏改用单栏小标题与列表，避免机器解析时拆错行。",
    "ats_template": "如果投递系统会做机器筛选，可换一份 ats-clean 模板再导出 PDF。",
    "contact_phone": "在简历顶部补上可联系的中国大陆手机号。",
    "contact_email": "在简历顶部补上常用邮箱。",
    "section_experience": "补上「工作经历」标题，并按公司 / 职位 / 时间 / 职责排序。",
    "section_education": "补上「教育背景」标题与学历信息；实在没有可写的内容请先核实。",
    "section_skills": "补上「专业技能」标题，列出有证据的工具与方法。",
    "section_summary": "可在开头补 2–3 行「核心优势」，先亮出最强证据。",
    "dates_present": "每段经历写清起止年月，时间线不要断。",
    "dates_format": "日期格式统一成 2024.06 这种 YYYY.MM 形式，避免 . / - / 年混用。",
    "length": "对照目标岗位删减重复职责；一页优先，确有必要再留到第二页。",
    "bullets": "把大段职责改写成 3–5 条短句 bullet，每条只讲一件事。",
    "quantified": "给 bullet 补上可核实的数字，如消耗、GMV、ROI、涨粉、转化率；没有证据的数字不要编。",
    "outcomes": "每条 bullet 尽量写成「做了什么 → 带来什么可验证的结果」。",
    "keyword_coverage": "对照 JD，把真实具备的关键词自然写进经历；没有证据的不要硬塞。",
}

_ATS_DISCLAIMER = (
    "本地确定性预检，不是真实 ATS 打分，也不代表任何招聘平台的筛选结果；"
    "关键词覆盖只做不区分大小写的子串命中。分数只用于投递前自查。"
)


def _empty_check(jid: str, template: str, opts: Dict[str, Any]) -> Dict[str, Any]:
    labels = [
        ("layout", "单栏结构", 10), ("ats_template", "模板风格", 4),
        ("contact_phone", "手机号", 8), ("contact_email", "邮箱", 8),
        ("section_experience", "工作经历章节", 10), ("section_education", "教育背景章节", 6),
        ("section_skills", "专业技能章节", 6), ("section_summary", "优势 / 自我评价", 4),
        ("dates_present", "日期数量", 6), ("dates_format", "日期格式", 4),
        ("length", "篇幅", 6), ("bullets", "要点数量", 6),
        ("quantified", "量化程度", 10), ("outcomes", "成果表述", 6),
        ("keyword_coverage", "关键词覆盖", 6),
    ]
    checks = [
        {"id": cid, "label": lab, "status": "fail", "detail": "还没有可检查的简历正文。", "weight": w}
        for cid, lab, w in labels
    ]
    return {
        "job": jid,
        "template": template,
        "options": dict(opts),
        "score": 0,
        "grade": "没有可检查的正文",
        "checks": checks,
        "suggestions": ["还没有可检查的简历正文：先在上方编辑区写出一版并保存，或到岗位页用 AI 生成。"],
        "summary": {
            "chars": 0, "cjk_chars": 0, "bullets": 0, "quantified_bullets": 0,
            "outcome_bullets": 0, "date_count": 0, "estimated_pages": 0.0,
            "keywords": [], "keyword_hits": 0, "keyword_total": 0,
        },
        "disclaimer": _ATS_DISCLAIMER,
        "method": "local-deterministic",
    }


def check_resume(
    job_id: str,
    text: Optional[str] = None,
    template: str = "classic",
    options: Optional[dict] = None,
    keywords: Any = None,
) -> Dict[str, Any]:
    """本地规则预检：返回 checks[{id,label,status,detail,weight}]、0–100 分与建议。"""
    with _LOCK:
        jid = _check_job_id(job_id)
        meta = ensure_versions(jid)
        if text is None:
            content, _using = _current_or_base_text(jid, meta)
        else:
            content = _normalize(text)
        tmpl = _pick_template(template, jid)
        opts = normalize_options(options) if options is not None else normalize_options(None)
        job = _load_job(jid) or {}
        if keywords is None:
            _et, _eo, setting_words, explicit = _effective_settings(jid)
            if explicit and setting_words is not None:
                kws = list(setting_words)
            else:
                kws = _default_keywords(jid, job)
        else:
            kws = _coerce_keywords(keywords)

        if not content.strip():
            return _empty_check(jid, tmpl, opts)

        plain = _plain_text(content)
        compact = re.sub(r"\s+", "", plain)
        chars = len(compact)
        cjk = len(re.findall(r"[\u3400-\u9fff\uf900-\ufaff]", plain))
        pages = _estimate_pages(content, opts)
        bullets = [ln for ln in content.split("\n") if _BULLET_RE.match(ln)]
        n_bullets = len(bullets)
        q_bullets = sum(1 for ln in bullets if _QUANT_RE.search(ln))
        o_bullets = sum(1 for ln in bullets if _OUTCOME_RE.search(ln))
        dates = list(_DATE_RE.finditer(content))
        date_styles = sorted({m.group(1) for m in dates})
        phone = _PHONE_RE.search(content) or _PHONE_SEP_RE.search(content)
        email = _EMAIL_RE.search(content)
        has_table = bool(_TABLE_RE.search(content)) or bool(re.search(r"<table\b", content, re.I))
        sections = {}
        for key, words in _SECTION_WORDS.items():
            found = next((w for w in words if w in content), "")
            sections[key] = found
        text_cf = content.casefold()
        kw_hits = [k for k in kws if k.casefold() in text_cf]
        kw_total = len(kws)
        kw_ratio = (len(kw_hits) / kw_total) if kw_total else 0.0

        checks: List[Dict[str, Any]] = []

        def add(cid: str, label: str, status: str, detail: str, weight: int) -> None:
            checks.append({"id": cid, "label": label, "status": status, "detail": detail, "weight": weight})

        # 1. 单栏结构
        if has_table:
            add("layout", "单栏结构", "fail", "检测到表格/多栏排版：机器解析时可能拆错行，建议改成单栏列表。", 10)
        else:
            add("layout", "单栏结构", "ok", "未发现表格，正文按单栏顺序排列。", 10)

        # 2. 模板
        if tmpl == "ats-clean":
            add("ats_template", "模板风格", "ok", "使用 ATS 友好模板（ats-clean），样式尽量克制。", 4)
        else:
            add("ats_template", "模板风格", "warn", "当前是「%s」模板：视觉可用，但机器筛选友好度不如 ats-clean。" % tmpl, 4)

        # 3. 联系方式
        if phone:
            digits = re.sub(r"\D", "", phone.group(0))
            masked = digits[:3] + "****" + digits[-4:] if len(digits) >= 7 else digits
            add("contact_phone", "手机号", "ok", "已找到手机号（%s）。" % masked, 8)
        else:
            add("contact_phone", "手机号", "fail", "未找到中国大陆手机号（11 位）。若投递海外岗位可忽略。", 8)
        if email:
            local, _, domain = email.group(0).partition("@")
            masked_mail = (local[:2] + "***@" + domain) if len(local) > 2 else ("***@" + domain)
            add("contact_email", "邮箱", "ok", "已找到邮箱（%s）。" % masked_mail, 8)
        else:
            add("contact_email", "邮箱", "fail", "未找到邮箱地址。", 8)

        # 4. 章节
        for key, cid, weight in (
            ("experience", "section_experience", 10),
            ("education", "section_education", 6),
            ("skills", "section_skills", 6),
            ("summary", "section_summary", 4),
        ):
            label = "%s章节" % _SECTION_LABELS[key].split(" / ")[0]
            if sections[key]:
                add(cid, label, "ok", "已找到「%s」相关内容。" % sections[key], weight)
            elif key == "summary":
                add(cid, label, "warn", "未找到「核心优势 / 自我评价」一类概述章节；开头可补 2–3 行最强证据。", weight)
            else:
                add(cid, label, "fail", "未找到常见标题「%s」；ATS 常按标题分段。" % _SECTION_LABELS[key], weight)

        # 5. 日期
        if len(dates) >= 2:
            add("dates_present", "日期数量", "ok", "共识别到 %d 个年月日期（如 2024.06）。" % len(dates), 6)
        elif len(dates) == 1:
            add("dates_present", "日期数量", "warn", "只识别到 1 个年月日期；每段经历建议写清起止年月。", 6)
        else:
            add("dates_present", "日期数量", "fail", "未识别到 YYYY.MM / YYYY年M月 形式的日期。", 6)
        if not dates:
            add("dates_format", "日期格式", "warn", "没有日期可检查格式。", 4)
        elif len(date_styles) > 1:
            add("dates_format", "日期格式", "warn", "日期分隔符混用（%s）；建议统一为 YYYY.MM。" % " / ".join(date_styles), 4)
        else:
            add("dates_format", "日期格式", "ok", "日期格式统一（样式：%s）。" % date_styles[0], 4)

        # 6. 篇幅
        if pages > 1.6:
            add("length", "篇幅", "warn", "按当前字号/行高/页边距估算约 %.1f 页，偏长；建议压到一页优先。" % pages, 6)
        elif chars < 200:
            add("length", "篇幅", "fail", "有效内容约 %d 字，太少；先补齐经历与成果。" % chars, 6)
        elif chars < 350:
            add("length", "篇幅", "warn", "有效内容约 %d 字，偏短；可补关键成果与技能证据。" % chars, 6)
        else:
            add("length", "篇幅", "ok", "约 %.1f 页（按当前版式估算），有效内容 %d 字。" % (pages, chars), 6)

        # 7. bullets
        if n_bullets >= 6:
            add("bullets", "要点数量", "ok", "识别到 %d 条项目 / 要点。" % n_bullets, 6)
        elif n_bullets >= 1:
            add("bullets", "要点数量", "warn", "只识别到 %d 条项目 / 要点；建议每段经历拆成 3–5 条短句。" % n_bullets, 6)
        else:
            add("bullets", "要点数量", "fail", "没有识别到 bullet；大段职责描述不利于快速扫读。", 6)

        # 8. 量化
        if n_bullets == 0:
            add("quantified", "量化程度", "fail", "没有 bullet，无法评估量化程度。", 10)
        else:
            q_ratio = q_bullets / float(n_bullets)
            q_detail = "含数字 / 百分比 / 金额的要点 %d/%d（%d%%）。" % (q_bullets, n_bullets, int(round(q_ratio * 100)))
            if q_ratio >= 0.35:
                add("quantified", "量化程度", "ok", q_detail + "数字是回忆抓手，请确认每个数字都有依据。", 10)
            elif q_ratio > 0:
                add("quantified", "量化程度", "warn", q_detail + "建议更多要点补上可核实的数字。", 10)
            else:
                add("quantified", "量化程度", "fail", q_detail + "几乎没有量化结果。", 10)

        # 9. 成果表述
        if n_bullets == 0:
            add("outcomes", "成果表述", "warn", "没有 bullet 可评估成果表述。", 6)
        else:
            o_ratio = o_bullets / float(n_bullets)
            o_detail = "含结果措辞的要点 %d/%d（%d%%）。" % (o_bullets, n_bullets, int(round(o_ratio * 100)))
            if o_ratio >= 0.25:
                add("outcomes", "成果表述", "ok", o_detail + "这只说明用了结果措辞，结果仍要能被追问证实。", 6)
            elif o_bullets > 0:
                add("outcomes", "成果表述", "warn", o_detail + "部分要点仍偏职责描述，可补「做了什么 → 带来什么结果」。", 6)
            else:
                add("outcomes", "成果表述", "warn", o_detail + "更像职责罗列，建议补上结果与影响。", 6)

        # 10. 关键词
        if not kws:
            add("keyword_coverage", "关键词覆盖", "warn", "未提供关键词，跳过覆盖检查（可在关键词框填入 JD 高频词）。", 6)
        elif kw_ratio >= 0.6:
            add("keyword_coverage", "关键词覆盖", "ok", _kw_detail(kws, kw_hits, kw_total), 6)
        elif kw_ratio >= 0.3:
            add("keyword_coverage", "关键词覆盖", "warn", _kw_detail(kws, kw_hits, kw_total), 6)
        else:
            add("keyword_coverage", "关键词覆盖", "fail", _kw_detail(kws, kw_hits, kw_total), 6)

        total_weight = sum(c["weight"] for c in checks) or 1
        got = sum(c["weight"] * (1.0 if c["status"] == "ok" else 0.5 if c["status"] == "warn" else 0.0) for c in checks)
        score = int(round(100.0 * got / total_weight))
        if score >= 85:
            grade = "投递准备度较高，仍有可补的细节"
        elif score >= 70:
            grade = "基本可用，还有明显补强点"
        elif score >= 50:
            grade = "需要再打磨"
        else:
            grade = "建议先补齐关键信息"

        suggestions: List[str] = []
        for c in checks:
            if c["status"] != "ok":
                s = _CHECK_SUGGEST.get(c["id"])
                if s and s not in suggestions:
                    suggestions.append(s)
        if kw_total and len(kw_hits) < kw_total:
            missing = [k for k in kws if k not in kw_hits][:5]
            suggestions.append("JD 关键词「%s」尚未出现：仅在真实具备相关经历时自然写入，不要编造。" % "、".join(missing))
        if score >= 85 and not suggestions:
            suggestions.append("规则项都通过了：投前再人工通读一遍，确认数字、时间线可核实。")
        suggestions = suggestions[:8]

        summary = {
            "chars": chars,
            "cjk_chars": cjk,
            "bullets": n_bullets,
            "quantified_bullets": q_bullets,
            "outcome_bullets": o_bullets,
            "date_count": len(dates),
            "estimated_pages": pages,
            "keywords": [{"word": k, "hit": k in kw_hits} for k in kws],
            "keyword_hits": len(kw_hits),
            "keyword_total": kw_total,
        }
        return {
            "job": jid,
            "template": tmpl,
            "options": opts,
            "score": score,
            "grade": grade,
            "checks": checks,
            "suggestions": suggestions,
            "summary": summary,
            "disclaimer": _ATS_DISCLAIMER,
            "method": "local-deterministic",
        }


# ---------------------------------------------------------------------------
# PDF 导出（惰性依赖 jobkit / 本机 Chrome）
# ---------------------------------------------------------------------------


def _chrome_print_pdf(html_path: Path, pdf_path: Path) -> Any:
    """测试可替换的薄封装：真正调用 jobkit.chrome_print_pdf。"""
    import jobkit as jk
    return jk.chrome_print_pdf(html_path, pdf_path)


def _pdf_text_sha(text: str) -> str:
    return hashlib.sha256(_normalize(text).encode("utf-8")).hexdigest()


def _pdf_file_sha256(path: Path) -> str:
    """按字节计算 PDF 文件的 SHA256；读不到时返回空串（调用方按「来源未知」处理）。"""
    try:
        h = hashlib.sha256()
        with Path(path).open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def _now_micro() -> str:
    """微秒级时间戳（回收站/恢复历史比对用，避免同一秒内的回收/恢复被漏判）。"""
    return datetime.now().astimezone().isoformat(timespec="microseconds")


def _export_trash_dir() -> Path:
    """回收站目录：与 jobkit.trash_dir() 同源（<base>/data/trash），但跟随 jrv 自己的 DATA_DIR。"""
    return DATA_DIR / "trash"


def _file_fingerprint(path: Path) -> Optional[str]:
    """导出目标的初始指纹：文件不存在 → None；存在 → 字节 SHA256；读失败 → "unreadable"。"""
    try:
        if not path.exists():
            return None
        return _pdf_file_sha256(path) or "unreadable"
    except OSError:
        return "unreadable"


def _export_target_fingerprint(job_id: str) -> Dict[str, Optional[str]]:
    """当前目标 PDF 与导出记录（sidecar）的指纹快照。

    提交前与准备时对比：只要另一个并发导出 / 旧 CLI / 外部工具在这期间写过其中任一文件，
    本次旧稿就不能再覆盖它（不覆盖较新的 PDF 或用户更改）。
    """
    return {
        "pdf": _file_fingerprint(_pdf_path(job_id)),
        "meta": _file_fingerprint(_pdf_meta_path(job_id)),
    }


def _restore_settings_bytes(settings_path: Path, raw: Optional[bytes]) -> bool:
    """提交阶段在写 PDF 前失败时，把 settings.json 回滚到准备时的快照。

    返回是否确认回滚成功：只有读回内容与快照一致（raw 为 None 时文件确实不存在）
    才返回 True；任何异常或读回不一致都返回 False —— 调用方不得在这种情况下
    声称「设置已保留」，必须明确告知设置回滚失败。
    """
    try:
        if raw is None:
            if settings_path.exists():
                settings_path.unlink()
            return not settings_path.exists()
        _atomic_text(settings_path, raw.decode("utf-8"))
        return settings_path.read_bytes() == raw
    except Exception:
        return False


def _stage_export_pdf(target: Path, pdf_bytes: bytes) -> Path:
    """把本次 PDF 字节写到目标目录内的同卷唯一临时文件并 fsync，返回其路径。

    系统临时目录与 data/resumes 可能不在同一卷，直接 os.replace 会抛 EXDEV；
    而 shutil.move 跨卷时会先删旧文件再拷贝，不是原子替换、中途失败还可能丢旧 PDF。
    因此统一在目标目录内建临时文件（同卷），调用方复核通过后再 os.replace 到位；
    失败由调用方清理，旧 PDF 始终不被触碰。
    """
    target = Path(target)
    fd, tmp = tempfile.mkstemp(prefix="." + target.name + ".export-", suffix=".tmp",
                               dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(pdf_bytes)
            fh.flush()
            os.fsync(fh.fileno())
        return Path(tmp)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _template_name(template_id: str) -> str:
    for t in TEMPLATES:
        if t.get("id") == template_id:
            return str(t.get("name") or template_id)
    return str(template_id or "")


def _pdf_freshness(job_id: str) -> Dict[str, Any]:
    """对照导出记录与当前正文/模板/版式，判断已有 PDF 是否仍代表当前成品。

    旧版导出文件没有记录时无法确认，按「过期（原因：缺少导出记录）」处理，
    宁可提示重新导出，也不把来源不明的 PDF 当成最新版。
    """
    base: Dict[str, Any] = {
        "stale": True,
        "stale_reasons": [],
        "exported_template": "",
        "exported_template_name": "",
        "exported_at": "",
        "source_unknown": True,
    }
    try:
        raw = json.loads(_pdf_meta_path(job_id).read_text(encoding="utf-8"))
    except Exception:
        raw = None
    if not isinstance(raw, dict):
        base["stale_reasons"] = ["缺少导出时的正文/版式记录（旧版导出或被外部替换），无法确认是否仍为最新（来源未知）"]
        return base
    exp_tpl = str(raw.get("template") or "")
    exp_opts = raw.get("options") if isinstance(raw.get("options"), dict) else {}
    base["exported_template"] = exp_tpl
    base["exported_template_name"] = _template_name(exp_tpl)
    base["exported_at"] = str(raw.get("exported_at") or "")
    reasons: List[str] = []
    # 只比对正文/版式还不够：外部工具或旧 CLI 直接覆盖 PDF 字节时内容记录仍然对得上。
    # 因此导出时把 PDF 文件本身的 SHA256 写进 sidecar，并在每次查看时逐字节校验。
    exp_pdf_sha = str(raw.get("pdf_sha256") or "").strip().lower()
    actual_pdf_sha = _pdf_file_sha256(_pdf_path(job_id))
    if not exp_pdf_sha:
        reasons.append("导出记录里没有 PDF 文件指纹（旧版导出或记录不完整），无法确认这份文件是否仍为导出时的原版（来源未知）；请重新导出")
    elif not actual_pdf_sha:
        reasons.append("读取当前 PDF 文件失败，无法确认它是否仍为导出时的原版（来源未知）；请重新导出")
    elif actual_pdf_sha != exp_pdf_sha:
        reasons.append("PDF 文件字节与导出记录不一致（可能被外部工具替换或覆盖），无法确认这份文件来自本次导出（来源未知）；请重新导出")
    else:
        base["source_unknown"] = False
    try:
        cur_sha = _pdf_text_sha(_read_current_md(job_id))
    except Exception:
        cur_sha = ""
    if not cur_sha or raw.get("text_sha256") != cur_sha:
        reasons.append("正文或版本已更新")
    try:
        cur_tpl, cur_opts, _k, _e = _effective_settings(job_id)
    except Exception:
        cur_tpl, cur_opts = "", {}
    if exp_tpl != cur_tpl:
        reasons.append("模板已更换（导出时「%s」→ 当前「%s」）" % (
            _template_name(exp_tpl), _template_name(cur_tpl)))
    exported_norm = normalize_options(exp_opts) if exp_opts else {}
    if exp_opts != cur_opts or exported_norm != cur_opts:
        reasons.append("版式参数已调整（字号 / 行距 / 边距 / 字距 / 段距 / 纸张 / 强调色）")
    # 照片：只有「导出时显示」或「当前显示」任一侧为开时，照片身份才影响成品外观。
    try:
        cur_show = _effective_show_photo(job_id)
    except Exception:
        cur_show = True
    cur_photo = _public_photo(_active_photo_snapshot())
    exp_show_val = raw.get("show_photo") if isinstance(raw.get("show_photo"), bool) else None
    exp_photo_sha = str(raw.get("photo_sha256") or "").strip().lower()
    exp_photo_rid = str(raw.get("photo_resume_id") or "")
    if "show_photo" not in raw or "photo_sha256" not in raw or exp_show_val is None:
        # 照片功能上线前的旧 sidecar：没有记录开关/照片。只有「现在真的会显示照片」才需提示。
        if cur_show and cur_photo["available"]:
            reasons.append("导出记录缺少照片显示状态/照片指纹（旧版导出），当前底稿照片会显示在简历里，需重新导出")
    elif bool(exp_show_val) != bool(cur_show):
        reasons.append("照片显示开关已变更（导出时%s → 当前%s）" % (
            "显示" if exp_show_val else "隐藏", "显示" if cur_show else "隐藏"))
    elif cur_show and exp_show_val:
        if cur_photo["sha256"] != exp_photo_sha:
            if cur_photo["available"] and not exp_photo_sha:
                reasons.append("当前底稿照片已新增/更换（导出时未包含照片）")
            elif not cur_photo["available"] and exp_photo_sha:
                reasons.append("当前底稿照片已移除或无法读取（导出时包含照片）")
            else:
                reasons.append("当前底稿照片已更换")
        elif cur_photo["resume_id"] != exp_photo_rid:
            reasons.append("当前底稿已切换（照片相同但所属底稿不同）")
    base["stale"] = bool(reasons)
    base["stale_reasons"] = reasons
    return base


def pdf_info(job_id: str) -> Dict[str, Any]:
    jid = _check_job_id(job_id)
    p = _pdf_path(jid)
    fresh = _pdf_freshness(jid)
    try:
        st = p.stat()
    except FileNotFoundError:
        out = {"exists": False, "url": "", "name": "", "updated_at": "", "bytes": 0}
        out.update(fresh)
        out["stale"] = False
        out["stale_reasons"] = []
        out["source_unknown"] = False
        return out
    except OSError:
        out = {"exists": False, "url": "", "name": "", "updated_at": "", "bytes": 0}
        out.update(fresh)
        out["stale"] = False
        out["stale_reasons"] = []
        out["source_unknown"] = False
        return out
    url = "/api/file/%s/resume.pdf?t=%d" % (jid, int(st.st_mtime))
    out = {
        "exists": True,
        "url": url,
        "name": "%s.pdf" % jid,
        "updated_at": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds"),
        "bytes": int(st.st_size),
    }
    out.update(fresh)
    return out


def _export_plan_locked(job_id: str, template: Optional[str], options: Optional[dict],
                        show_photo: Optional[bool] = None) -> Dict[str, Any]:
    """导出准备（调用方必须已持 jtrash.LOCK → _LOCK，且内部不得再取 T）。

    先确认岗位未回收，再 ensure_versions（可能补建版本索引，属写操作）并渲染 HTML；
    不写 settings、不写 export.html、不写 PDF。
    冻结本次导出依据的版本/元信息、正文哈希、原设置、开始时间、备份代际与目标文件指纹。
    """
    jid = _check_job_id(job_id)
    started_at = _now_micro()
    epoch = int(jops.restore_epoch(BASE_DIR))
    # 先确认岗位未回收，再做任何可能写盘的准备工作：ensure_versions 在缺少索引/版本时
    # 会补建 versions.json 与工作目录（属于写操作），已回收的岗位不应被导出准备重新建出。
    try:
        if jtrash.is_trashed(_export_trash_dir(), jid):
            raise ReviewError("岗位在回收站里，不能导出 PDF（旧 PDF 保留）；请先从回收站恢复岗位后重新导出。")
    except ReviewError:
        raise
    except Exception as exc:
        raise ReviewError("无法确认岗位是否在回收站，本次导出已取消（旧 PDF 保留）：%s" % exc)
    meta = ensure_versions(jid)
    cur_vid = meta.get("current_vid") or ""
    if not cur_vid:
        raise ReviewError("还没有定制简历，无法导出 PDF。请先保存编辑，或到岗位页用 AI 生成。")
    cur_rec = _find_version(meta, cur_vid)
    cur_text = _version_text(jid, cur_rec)
    et, eo, ek, ex = _effective_settings(jid)
    tmpl = _pick_template(template if template is not None else et)
    merged_opts: Dict[str, Any] = dict(eo)
    if isinstance(options, dict):
        merged_opts.update(options)
    merged_opts = normalize_options(merged_opts)
    saved_show_photo = _effective_show_photo(jid)
    plan_show_photo = saved_show_photo if show_photo is None else bool(show_photo)
    photo_snap = _active_photo_snapshot()
    photo_meta = _public_photo(photo_snap)
    photo_meta.pop("available", None)  # 计划里的照片身份（空字典 = 导出时无照片）
    html_text = _render_html(cur_text, tmpl, merged_opts, _job_title(jid) + " · 简历预览",
                             photo=photo_snap, show_photo=plan_show_photo)
    settings_raw: Optional[bytes] = None
    try:
        sp = _settings_path()
        if sp.exists():
            settings_raw = sp.read_bytes()
    except OSError:
        settings_raw = None
    return {
        "job_id": jid,
        "started_at": started_at,
        "restore_epoch": epoch,
        "meta": json.loads(json.dumps(meta, ensure_ascii=False)),
        "cur_vid": cur_vid,
        "text_sha": _pdf_text_sha(cur_text),
        "orig_settings": {
            "template": et,
            "options": json.loads(json.dumps(eo, ensure_ascii=False)),
            "keywords": list(ek) if ek is not None else None,
            "explicit": bool(ex),
        },
        "orig_show_photo": bool(saved_show_photo),
        "show_photo": bool(plan_show_photo),
        "photo_meta": photo_meta,
        "template": tmpl,
        "options": merged_opts,
        "html": html_text,
        "target_fp": _export_target_fingerprint(jid),
        "settings_raw": settings_raw,
    }


def _export_assert_fresh_locked(plan: Dict[str, Any]) -> None:
    """导出提交前的复核（调用方必须已持 jtrash.LOCK → _LOCK）。

    任何一项不通过都抛 ReviewError，调用方据此在写盘前中止：旧 PDF / sidecar / 设置原样保留，
    不覆盖较新的导出或用户更改。同一次 T 临界区内完成复核与提交。
    """
    jid = plan["job_id"]
    trash = _export_trash_dir()
    try:
        trashed = jtrash.is_trashed(trash, jid)
    except Exception as exc:
        raise ReviewError("无法确认岗位是否在回收站，本次导出已取消（旧 PDF 保留）：%s" % exc)
    if trashed:
        raise ReviewError("导出期间岗位被移入回收站，本次导出已取消，未写回 PDF（旧 PDF 保留）；请恢复岗位后重新导出。")
    try:
        changed = jtrash.job_trashed_since(trash, jid, plan["started_at"])
    except Exception as exc:
        raise ReviewError("无法核对岗位的回收站/恢复历史，本次导出已取消（旧 PDF 保留）：%s" % exc)
    if changed:
        raise ReviewError("导出期间岗位被移入回收站或从回收站恢复，本次导出已取消，未写回 PDF（旧 PDF 保留）；请重新导出。")
    try:
        epoch_now = int(jops.restore_epoch(BASE_DIR))
    except Exception as exc:
        raise ReviewError("无法确认备份恢复状态，本次导出已取消（旧 PDF 保留）：%s" % exc)
    if epoch_now != plan["restore_epoch"]:
        raise ReviewError("导出期间发生了备份恢复，本次导出已取消，未写回 PDF（旧 PDF 保留）；请刷新后重新导出。")
    try:
        meta_now = _read_meta(jid)
    except ReviewError as exc:
        raise ReviewError("导出期间简历版本索引发生变化，本次导出已取消（旧 PDF 保留）：%s" % exc)
    if meta_now != plan["meta"]:
        raise ReviewError("导出期间简历版本或正文已变更，本次导出已取消，未写回 PDF（旧 PDF 保留）；请重新导出。")
    try:
        if _pdf_text_sha(_read_current_md(jid)) != plan["text_sha"]:
            raise ReviewError("导出期间简历正文已变更，本次导出已取消，未写回 PDF（旧 PDF 保留）；请重新导出。")
        rec_now = _find_version(meta_now, plan["cur_vid"]) if meta_now else None
        if rec_now is None:
            raise ReviewError("导出期间简历版本已变更，本次导出已取消，未写回 PDF（旧 PDF 保留）；请重新导出。")
        cur_text_now = _version_text(jid, rec_now)
    except ReviewError:
        raise
    except Exception as exc:
        raise ReviewError("无法复核导出所用的简历版本，本次导出已取消（旧 PDF 保留）：%s" % exc)
    if _pdf_text_sha(cur_text_now) != plan["text_sha"]:
        raise ReviewError("导出期间简历正文已变更，本次导出已取消，未写回 PDF（旧 PDF 保留）；请重新导出。")
    try:
        et, eo, ek, ex = _effective_settings(jid)
    except Exception as exc:
        raise ReviewError("无法复核模板/版式设置，本次导出已取消（旧 PDF 保留）：%s" % exc)
    orig = plan["orig_settings"]
    now_keywords = list(ek) if ek is not None else None
    if (et != orig["template"] or eo != orig["options"] or now_keywords != orig["keywords"]
            or bool(ex) != bool(orig["explicit"])):
        raise ReviewError("导出期间模板或版式设置已变更，本次导出已取消，未写回 PDF（旧 PDF 保留）；请重新导出。")
    try:
        now_saved_show = _effective_show_photo(jid)
    except Exception as exc:
        raise ReviewError("无法复核照片显示开关，本次导出已取消（旧 PDF 保留）：%s" % exc)
    if bool(now_saved_show) != bool(plan.get("orig_show_photo", True)):
        raise ReviewError("导出期间照片显示开关已变更，本次导出已取消，未写回 PDF（旧 PDF 保留）；请重新导出。")
    try:
        photo_now = _active_photo_snapshot()
    except Exception as exc:
        raise ReviewError("无法复核当前底稿照片，本次导出已取消（旧 PDF 保留）：%s" % exc)
    photo_public_now = _public_photo(photo_now)
    meta_plan = plan.get("photo_meta") or {}
    if (photo_public_now["sha256"] != str(meta_plan.get("sha256") or "")
            or photo_public_now["resume_id"] != str(meta_plan.get("resume_id") or "")):
        plan_sha = str(meta_plan.get("sha256") or "")
        if photo_public_now["sha256"] and not plan_sha:
            raise ReviewError("导出期间当前底稿新增/更换了照片，本次导出已取消，未写回 PDF（旧 PDF 保留）；请重新导出。")
        if not photo_public_now["sha256"] and plan_sha:
            raise ReviewError("导出期间当前底稿照片被移除或暂时无法读取，本次导出已取消，未写回 PDF（旧 PDF 保留）；请重新导出。")
        if photo_public_now["resume_id"] != str(meta_plan.get("resume_id") or ""):
            raise ReviewError("导出期间当前底稿已切换，本次导出已取消，未写回 PDF（旧 PDF 保留）；请重新导出。")
        raise ReviewError("导出期间当前底稿照片已更换，本次导出已取消，未写回 PDF（旧 PDF 保留）；请重新导出。")
    if _export_target_fingerprint(jid) != plan["target_fp"]:
        raise ReviewError("导出期间已有更新的 PDF 或导出记录（或 PDF 被外部工具改动），本次未覆盖较新文件；请核对后重新导出。")


def export_pdf(job_id: str, template: Optional[str] = None, options: Optional[dict] = None,
               show_photo: Optional[bool] = None) -> str:
    """把当前定制版按所选模板导出为 data/resumes/<job>.pdf，返回路径字符串。

    导出分三阶段，兼顾「Chrome 很慢」与「不覆盖用户较新的更改」：
      1) 准备（短持 T→R）：冻结当前版本/元信息、正文哈希、原设置、回收站与备份代际、
         开始时间（微秒）与目标 PDF/sidecar 指纹；只读，不写任何文件。
      2) 无锁 Chrome：HTML 与临时 PDF 只写进系统临时目录里本次唯一的一份；不持 T / R，
         不共用 export.html，其他回收站、CRM、审阅写操作照常进行。
      3) 提交（短持 T→R）：复核岗位未回收/恢复、备份代际、版本/正文、设置及目标文件指纹
         均未变，再在目标目录内写同卷临时文件并 fsync（防系统 TMP 跨卷 EXDEV），复核目标
         指纹后，才保存本次模板/版式设置并 os.replace 原子替换 PDF 与写入导出记录。
    任何一步失败都不覆盖旧 PDF / sidecar / 设置（提交阶段写 PDF 失败会回滚设置），
    临时目录自动清理。需要本机已有 Google Chrome（复用 jobkit.chrome_print_pdf）。
    没有定制简历时报错，不会把在线简历自动写成为该岗位的定制简历。
    成功后设置也会记住本次模板/版式。
    """
    jid = _check_job_id(job_id)
    if show_photo is not None and not isinstance(show_photo, bool):
        raise ReviewError("show_photo 必须是 true 或 false")
    # 1) 准备：短 T→R。started_at 在 T 内取，避免等锁期间被回收/恢复却漏判。
    with jtrash.LOCK:
        with _LOCK:
            plan = _export_plan_locked(jid, template, options, show_photo=show_photo)

    target = _pdf_path(jid)
    # 2) 无 T / 无 R：Chrome 最长约 80 秒，不能堵住回收站、CRM 或审阅写操作。
    #    临时文件放系统 TMP（每次唯一），不放 data/resume_workbench，避免备份恢复 replace 到。
    with tempfile.TemporaryDirectory(prefix="jobkit-review-export-") as td:
        tmp_dir = Path(td)
        html_path = tmp_dir / "resume.html"
        tmp_pdf = tmp_dir / "resume.pdf"
        _atomic_text(html_path, plan["html"])
        try:
            _chrome_print_pdf(html_path, tmp_pdf)
        except ReviewError:
            raise
        except Exception as exc:
            raise ReviewError("PDF 导出失败：%s（请确认本机已安装 Google Chrome）" % exc)
        try:
            pdf_bytes = tmp_pdf.read_bytes()
        except OSError:
            pdf_bytes = b""
        if not pdf_bytes:
            raise ReviewError("PDF 导出失败：Chrome 没有写出文件（请确认已安装 Google Chrome）。")
        # 3) 提交：短 T→R。先复核全部不变量（不通过就一个字节都不写），再在目标目录内
        #    写同卷临时文件并 fsync（系统 TMP 与 data/resumes 可能不同卷，不能直接 rename），
        #    再次复核目标指纹后才保存设置、原子替换 PDF。
        with jtrash.LOCK:
            with _LOCK:
                _export_assert_fresh_locked(plan)
                target.parent.mkdir(parents=True, exist_ok=True)
                wrote_settings = False
                replaced = False
                restored = True
                staged: Optional[Path] = None
                try:
                    staged = _stage_export_pdf(target, pdf_bytes)
                    # staging 期间外部工具/旧 CLI 可能改写了目标 PDF 或记录；提交前必须
                    # 再完整复核一遍（含目标 PDF / sidecar 初始指纹），不通过则绝不落盘。
                    _export_assert_fresh_locked(plan)
                    save_settings(jid, template=plan["template"], options=plan["options"],
                                  show_photo=plan["show_photo"])
                    wrote_settings = True
                    os.replace(str(staged), str(target))
                    replaced = True
                    staged = None
                except Exception as exc:
                    if wrote_settings and not replaced:
                        restored = _restore_settings_bytes(_settings_path(), plan["settings_raw"])
                    if isinstance(exc, ReviewError):
                        raise
                    if wrote_settings and not replaced and not restored:
                        raise ReviewError(
                            "PDF 导出失败：写入导出文件时出错（%s）；旧 PDF 已保留，"
                            "但模板/版式设置回滚失败，请检查当前设置后重新导出。" % exc)
                    raise ReviewError(
                        "PDF 导出失败：写入导出文件时出错（%s）；旧 PDF 与设置已保留" % exc)
                finally:
                    if staged is not None:
                        try:
                            os.unlink(str(staged))
                        except OSError:
                            pass
                # 导出记录只描述「这份 PDF 里实际有什么」：照片没进 PDF 时不留照片指纹，
                # 避免把未使用的底稿照片元信息误当成成品内容（也不写 data URI）。
                show_photo = bool(plan["show_photo"])
                used_photo = (plan.get("photo_meta") or {}) if show_photo else {}
                try:
                    _atomic_json(_pdf_meta_path(jid), {
                        "schema": _SCHEMA,
                        # 每次成功导出唯一：即使正文/照片完全相同且在同一秒内连续导出，
                        # 也能让「导出期间已有更新的导出」被提交前指纹复核发现，不互相覆盖。
                        "export_id": uuid.uuid4().hex,
                        "job_id": jid,
                        "exported_at": _now(),
                        "template": plan["template"],
                        "template_name": _template_name(plan["template"]),
                        "options": dict(plan["options"]),
                        "text_sha256": plan["text_sha"],
                        "pdf_bytes": len(pdf_bytes),
                        "pdf_sha256": hashlib.sha256(pdf_bytes).hexdigest(),
                        "show_photo": show_photo,
                        "photo_sha256": str(used_photo.get("sha256") or ""),
                        "photo_resume_id": str(used_photo.get("resume_id") or ""),
                        "photo_resume_name": str(used_photo.get("resume_name") or ""),
                        "photo_mime": str(used_photo.get("mime") or ""),
                        "photo_bytes": int(used_photo.get("bytes") or 0),
                        "photo_updated_at": str(used_photo.get("updated_at") or ""),
                    })
                except OSError:
                    # 记录写失败不推翻已生成的 PDF；之后会被判定为「来源未知，建议重新导出」。
                    pass
    return str(target)


# ---------------------------------------------------------------------------
# 事实依据（只读本地事实账本；不调用模型、不写回简历）
# ---------------------------------------------------------------------------

_FACTS_SCOPE_NOTE = "仅依据「事实底稿」与当前在线简历做本地字面 / 数字比对，不调用 AI，也不改简历。未找到 ≠ 造假，请本人核对。"
_FACTS_SOURCE_KEYS = ("total", "usable", "usable_resume", "confirmed", "confirmed_total",
                      "unconfirmed_usable", "blocked", "not_for_resume")
_FACT_REFERENCE_WARNING = "依据在事实底稿里被标注为「不写进简历」或「业务判断（面试口径）」，请勿直接写进简历。"


def _facts_ledger_brief(state: Dict[str, Any]) -> Dict[str, Any]:
    """把账本状态压缩成审阅台需要的字段（不回传整本 facts / 简历原文）。"""
    stats = state.get("stats") if isinstance(state.get("stats"), dict) else {}
    sources = state.get("sources") if isinstance(state.get("sources"), list) else []
    brief_sources = []
    for src in sources:
        if not isinstance(src, dict):
            continue
        brief_sources.append({
            "document": str(src.get("document") or src.get("title") or ""),
            "kind": str(src.get("kind") or ""),
            "indexed": bool(src.get("indexed")),
            "changed": bool(src.get("changed")),
        })
    initialized = bool(state.get("initialized"))
    needs_sync = bool(state.get("needs_sync"))
    return {
        "initialized": initialized,
        "needs_sync": needs_sync,
        "ready": bool(initialized and not needs_sync),
        "ledger_updated_at": str(state.get("ledger_updated_at") or ""),
        "stats": {k: int(stats.get(k) or 0) for k in _FACTS_SOURCE_KEYS},
        "sources": brief_sources,
    }


def _compact_fact_evidence(item: Any, soft: bool = False) -> Optional[Dict[str, Any]]:
    if not isinstance(item, dict):
        return None
    out: Dict[str, Any] = {
        "text": str(item.get("text") or ""),
        "basis": "resume" if item.get("basis") == "resume" else "base",
        "source_document": str(item.get("source_document") or ""),
        "source_line": int(item.get("source_line") or 0),
        "source_section": str(item.get("source_section") or ""),
        "line_text": str(item.get("line_text") or item.get("original") or item.get("text") or ""),
        "resume_allowed": bool(item.get("resume_allowed", True)),
    }
    if soft:
        out["soft"] = True
        out["blocked"] = bool(item.get("blocked"))
        out["context_mismatch"] = bool(item.get("context_mismatch"))
    return out


def _compact_fact_check(raw: Dict[str, Any]) -> Dict[str, Any]:
    """只保留逐句核对要展示的字段；不外传整段事实底稿原文。"""
    claims: List[Dict[str, Any]] = []
    for c in raw.get("claims") or []:
        if not isinstance(c, dict):
            continue
        evidence = []
        for s in c.get("evidence") or []:
            item = _compact_fact_evidence(s)
            if item:
                evidence.append(item)
        for s in c.get("soft_evidence") or []:
            item = _compact_fact_evidence(s, soft=True)
            if item:
                evidence.append(item)
        warnings: List[str] = []
        for w in c.get("warnings") or []:
            text = str(w or "").strip()
            if text and text not in warnings:
                warnings.append(text)
        # 依据里只要有一条来自「不写进简历 / 业务判断（面试口径）」的事实，
        # 这句就不能再算普通「有据」。上游只在数字/时间/专名路径写了 warnings，
        # 纯措辞近似命中时 warnings 会为空，这里按 evidence 再兜底一次。
        restricted = bool(warnings) or any(
            (not item.get("soft")) and item.get("resume_allowed") is False
            for item in evidence
        )
        raw_status = str(c.get("status") or "unverified")
        status = raw_status
        if restricted and raw_status in ("supported", "partial"):
            status = "reference"
            if not warnings:
                warnings.append(_FACT_REFERENCE_WARNING)
        claims.append({
            "text": str(c.get("text") or ""),
            "status": status,
            "reason": str(c.get("reason") or ""),
            "warnings": warnings,
            "not_for_resume": bool(restricted),
            "line": int(c.get("line") or 0),
            "char_start": int(c.get("char_start") or 0),
            "char_end": int(c.get("char_end") or 0),
            "evidence": evidence[:8],
        })
    # summary 必须跟最终展示的 claims 一致：被降级为参考项的句子不再计入「有据」，
    # 而是单独计入 reference，避免顶部数字与逐句卡片互相矛盾。
    summary: Dict[str, int] = {key: 0 for key in (
        "supported", "partial", "resume_only", "reference", "unverified", "unsupported", "total")}
    for claim in claims:
        st = claim.get("status") or ""
        if st in summary:
            summary[st] += 1
        summary["total"] += 1
    return {
        "engine": str(raw.get("engine") or "local_literal_number_check"),
        "note": str(raw.get("note") or ""),
        "checked_at": str(raw.get("checked_at") or ""),
        "ledger_updated_at": str(raw.get("ledger_updated_at") or ""),
        "claims": claims,
        "summary": summary,
    }


def facts_check(job_id: Optional[str] = None, text: Optional[str] = None, sync: bool = False) -> Dict[str, Any]:
    """只读查看事实账本状态，并按当前正文逐句做本地比对（不写账本、不改简历）。

    sync=True 是用户显式点击“同步事实底稿”时才走的路径：重算 data/fact_ledger.json
    并补齐“当前在线简历”索引（与 /facts 的“一键同步”同一能力），仍然不会改动
    profile/ 或 data/resumes/ 下的任何正文。核对本身永远是 auto_sync=False。
    """
    jid = _check_job_id(job_id) if job_id else None
    if text is not None and not isinstance(text, str):
        raise ReviewError("正文格式不正确")
    # 事实账本模块在缺少事实底稿时状态汇总会抛 UnboundLocalError；这里先给出可读的空状态，
    # 不让审阅台因为“还没写事实底稿”而整块报错。
    try:
        facts_raw = (PROFILE_DIR / "事实底稿.md").read_text(encoding="utf-8")
    except OSError:
        facts_raw = ""
    if not facts_raw.strip():
        return {
            "ok": True,
            "ledger": {
                "initialized": False, "needs_sync": True, "ready": False,
                "ledger_updated_at": "",
                "stats": {k: 0 for k in _FACTS_SOURCE_KEYS},
                "sources": [],
            },
            "check": None,
            "reason": "facts_file_missing" if not (PROFILE_DIR / "事实底稿.md").is_file() else "facts_file_empty",
            "synced": False,
            "scope": "facts_base_and_current_online_resume",
            "note": _FACTS_SCOPE_NOTE,
            "message": "还没有可用的 profile/事实底稿.md，无法建立事实账本；请先补全事实底稿，再到 /facts 同步。",
        }
    with _LOCK:
        saved = (jfacts.BASE_DIR, jfacts.PROFILE_DIR, jfacts.DATA_DIR, jfacts.LEDGER_PATH)
        jfacts.BASE_DIR = BASE_DIR
        jfacts.PROFILE_DIR = PROFILE_DIR
        jfacts.DATA_DIR = DATA_DIR
        jfacts.LEDGER_PATH = DATA_DIR / "fact_ledger.json"
        try:
            state = jfacts.sync_ledger() if sync else jfacts.ledger_state()
            ledger = _facts_ledger_brief(state)
            check = None
            reason = ""
            if not ledger["ready"]:
                reason = "ledger_not_ready"
            elif text is None:
                reason = "no_text"
            else:
                body = _normalize(text)
                if body.strip():
                    raw = jfacts.check_text(body, job_id=jid, record=False, auto_sync=False)
                    check = _compact_fact_check(raw)
                else:
                    reason = "empty_text"
        except jfacts.FactLedgerError as exc:
            raise ReviewError("事实账本：%s" % exc)
        except OSError as exc:
            raise ReviewError("事实账本读写失败：%s" % exc)
        finally:
            jfacts.BASE_DIR, jfacts.PROFILE_DIR, jfacts.DATA_DIR, jfacts.LEDGER_PATH = saved
    return {
        "ok": True,
        "ledger": ledger,
        "check": check,
        "reason": reason,
        "synced": bool(sync),
        "scope": "facts_base_and_current_online_resume",
        "note": _FACTS_SCOPE_NOTE,
    }


# ---------------------------------------------------------------------------
# 状态汇总与 API dispatch
# ---------------------------------------------------------------------------


def _state(job_id: str) -> Dict[str, Any]:
    jid = _check_job_id(job_id)
    meta = ensure_versions(jid)
    job = _load_job(jid)
    cur_vid = meta.get("current_vid") or ""
    text, using_base = _current_or_base_text(jid, meta)
    online_text, online_info = _load_online_resume()
    template, options, kw_setting, kw_explicit = _effective_settings(jid)
    show_photo = _effective_show_photo(jid)
    photo_snap = _active_photo_snapshot()
    photo_public = _public_photo(photo_snap)
    photo_public["enabled"] = bool(show_photo and photo_public["available"])
    default_keywords = _default_keywords(jid, job)
    if kw_setting is None:
        keywords = list(default_keywords)
        keywords_are_default = True
    else:
        keywords = list(kw_setting)
        keywords_are_default = False
    diff = diff_changes(jid)
    check = check_resume(jid, text=text, template=template, options=options, keywords=keywords)
    preview_html = preview(jid, template=template, options=options, text=text, keywords=keywords,
                           show_photo=show_photo, _photo=photo_snap)
    versions = list_versions(jid)
    current_rec = _find_version(meta, cur_vid) if cur_vid else None
    if not online_info.get("available") and not cur_vid and not text:
        notice = "当前没有定制简历，也没有可用的在线简历。请在编辑区写出第一版并保存，或到岗位页用 AI 生成。"
    elif not cur_vid:
        notice = "当前还没有定制简历：预览、检查和编辑区暂时使用当前在线简历作为起点；保存后会建立定制版本。"
    else:
        notice = ""
    gens = meta.get("generations") if isinstance(meta.get("generations"), list) else []
    return {
        "job_id": jid,
        "job": _job_brief(jid, job) if job else None,
        "job_found": bool(job),
        "has_custom_resume": bool(cur_vid),
        "using_online_base": bool(using_base),
        "notice": notice,
        "text": text,
        "current_md": _read_current_md(jid) if cur_vid else "",
        "base_vid": meta.get("base_vid") or "",
        "current_vid": cur_vid,
        "current_version": _public_version(current_rec, meta) if current_rec else None,
        "versions": versions,
        "diff": diff,
        "settings": {
            "template": template,
            "options": options,
            "keywords": keywords,
            "keywords_are_default": keywords_are_default,
            "show_photo": bool(show_photo),
        },
        "photo": photo_public,
        "default_keywords": default_keywords,
        "templates": [dict(t) for t in TEMPLATES],
        "limits": {
            "font_size": {"min": 9, "max": 12, "step": 0.1},
            "line_height": {"min": 1.4, "max": 1.9, "step": 0.01},
            "margin": {"min": 10, "max": 20, "step": 0.5},
            "letter_spacing": {"min": 0, "max": 0.08, "step": 0.01},
            "paragraph_gap": {"min": 0, "max": 12, "step": 0.5},
        },
        "defaults": {"template": "classic", "options": dict(DEFAULT_OPTIONS)},
        "pdf": pdf_info(jid),
        "online": {
            "available": bool(online_info.get("available")),
            "name": online_info.get("name", ""),
            "id": online_info.get("id", ""),
        },
        "check": check,
        "preview_html": preview_html,
        "generations": gens[-20:],
        "updated_at": meta.get("updated_at", ""),
        "disclaimer": _ATS_DISCLAIMER,
    }


def api_payload(job_id: Optional[str] = None) -> Dict[str, Any]:
    """GET /api/review 的返回值：岗位列表 + 选中岗位的完整 state（未选岗位时 state=None）。"""
    with _LOCK:
        jobs = _list_jobs()
        if not job_id:
            return {"ok": True, "jobs": jobs, "state": None, "templates": [dict(t) for t in TEMPLATES]}
        jid = _check_job_id(job_id)
        state = _state(jid)
        # 岗位列表里补上（刚保存但 job json 不存在的极端情况也允许进 state）
        if not any(j["id"] == jid for j in jobs):
            jobs = [{"id": jid, "title": (state.get("job") or {}).get("title", ""),
                     "company": (state.get("job") or {}).get("company", ""), "status": "",
                     "has_resume": state.get("has_custom_resume", False),
                     "has_pdf": state.get("pdf", {}).get("exists", False)}] + jobs
        return {"ok": True, "jobs": jobs, "state": state}


def _q_value(query: Any, key: str) -> str:
    if not isinstance(query, dict):
        return ""
    v = query.get(key)
    if isinstance(v, (list, tuple)):
        v = v[0] if v else ""
    if isinstance(v, bytes):
        try:
            v = v.decode("utf-8")
        except Exception:
            v = ""
    return str(v or "")


def api_dispatch(action: str, body: Optional[dict] = None, query: Optional[dict] = None) -> Dict[str, Any]:
    """把 HTTP 动作翻译成后端调用，返回可直接 json.dumps 的 dict。

    action 与路由：get / save / reject / restore / export / check / preview / settings。
    所有 POST 的鉴权由 jobkit.py 路由层做，本函数不接触 token。

    export 是唯一慢动作（要拉起 Chrome）：它内部按「短 T→R 准备 → 无锁 Chrome → 短 T→R
    复核提交」取锁，因此这里不能把整次 export 包进 _LOCK，否则 Chrome 期间审阅写、回收站、
    设置保存都会被堵住；其余动作仍整段持 _LOCK 执行。
    """
    act = str(action or "").strip().lower()
    body = body if isinstance(body, dict) else {}
    if act == "get":
        with _LOCK:
            return api_payload(_q_value(query, "job") or None)
    jid = _check_job_id(body.get("job") or body.get("job_id"))
    if act == "export":
        draft_show_photo = _parse_show_photo(body.get("show_photo"))
        path = export_pdf(
            jid,
            template=body.get("template") if body.get("template") is not None else None,
            options=body.get("options") if isinstance(body.get("options"), dict) else None,
            show_photo=draft_show_photo,
        )
        # 提交已在 T→R 内完成；取 state 再短暂 T→R，避免读到被回收中途的半成品。
        with jtrash.LOCK:
            with _LOCK:
                st = _state(jid)
        return {
            "ok": True,
            "result": {
                "path": path, "url": st["pdf"]["url"], "name": st["pdf"]["name"],
                "exists": st["pdf"]["exists"], "updated_at": st["pdf"]["updated_at"],
                "stale": st["pdf"].get("stale", False),
                "stale_reasons": st["pdf"].get("stale_reasons", []),
            },
            "state": st,
        }
    with _LOCK:
        if act == "save":
            rec = save_version(
                jid, body.get("text", ""),
                label=body.get("label", ""),
                source=body.get("source") or "manual",
                note=body.get("note", ""),
            )
            return {"ok": True, "result": rec, "state": _state(jid)}
        if act == "reject":
            res = reject_change(jid, body.get("change_id", ""), base_vid=body.get("base_vid") or None)
            return {"ok": True, "result": res, "state": _state(jid)}
        if act == "restore":
            res = restore_version(jid, body.get("vid", ""))
            return {"ok": True, "result": res, "state": _state(jid)}
        if act in ("check", "preview"):
            et, eo, _ek, _ex = _effective_settings(jid)
            tmpl = body.get("template") if body.get("template") else et
            opts = body.get("options") if isinstance(body.get("options"), dict) else eo
            draft = body["text"] if "text" in body else None
            if act == "preview":
                if "keywords" in body and body.get("keywords") is not None:
                    kws = _coerce_keywords(body.get("keywords"))
                else:
                    kws = list(_ek) if (_ex and _ek is not None) else _default_keywords(jid)
                draft_show_photo = _parse_show_photo(body.get("show_photo"))
                page = preview(jid, template=tmpl, options=opts, text=draft, keywords=kws,
                               show_photo=draft_show_photo)
                return {"ok": True, "html": page, "template": _pick_template(tmpl, jid), "options": normalize_options(opts)}
            if "keywords" in body and body.get("keywords") is not None:
                kws: Any = body.get("keywords")
            else:
                _t2, _o2, kwset, explicit2 = _effective_settings(jid)
                kws = list(kwset) if (explicit2 and kwset is not None) else _default_keywords(jid)
            chk = check_resume(jid, text=draft, template=tmpl, options=opts, keywords=kws)
            return {"ok": True, "check": chk}
        if act == "settings":
            # keywords=None 表示不改；显式 "" / [] 才是清空。
            save_settings(
                jid,
                template=body.get("template") if body.get("template") is not None else None,
                options=body.get("options") if isinstance(body.get("options"), dict) else None,
                keywords=body["keywords"] if "keywords" in body else None,
                show_photo=_parse_show_photo(body.get("show_photo")),
            )
            return {"ok": True, "state": _state(jid)}
        if act in ("facts", "facts-sync"):
            draft = body["text"] if "text" in body else None
            return facts_check(jid, text=draft, sync=(act == "facts-sync"))
        raise ReviewError("未知的审阅操作：%s" % str(action))


__all__ = [
    "ReviewError",
    "set_base_dir",
    "ensure_versions",
    "list_versions",
    "save_version",
    "restore_version",
    "record_generation",
    "diff_changes",
    "reject_change",
    "normalize_options",
    "save_settings",
    "preview",
    "check_resume",
    "export_pdf",
    "pdf_info",
    "facts_check",
    "api_payload",
    "api_dispatch",
    "DEFAULT_OPTIONS",
    "TEMPLATES",
]
