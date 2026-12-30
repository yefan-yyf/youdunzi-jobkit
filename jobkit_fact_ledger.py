# -*- coding: utf-8 -*-
"""求职工作台 · 独立事实账本（纯标准库，不调用模型）。

从「profile/事实底稿.md」和当前在线简历确定性地拆出可核对的小条目，存到
「data/fact_ledger.json」。账本只记录来源、原文定位和本人确认状态；它不改
任何用户资料，也不替用户判断真假。

核对（check_text）只做本地字面/数字比对：
  * supported    事实底稿里能找到对应的数字/时间/专名（附原文）
  * resume_only  事实底稿没找到，只在当前在线简历里找到
  * partial      数字/专名对上了，但其余职责措辞和底稿原文不够接近
  * unverified   没有可核对项，或同值数字出现在别的语境里，本地无法判断
  * unsupported  账本里完全找不到补中的数字/专名
「未找到」只代表本地账本没有依据，不等于造假。
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import tempfile
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


LEDGER_VERSION = 1
MAX_TEXT_CHARS = 60000
MAX_NOTE_CHARS = 500

BASE_DIR = Path(__file__).resolve().parent
PROFILE_DIR = BASE_DIR / "profile"
DATA_DIR = BASE_DIR / "data"
LEDGER_PATH = DATA_DIR / "fact_ledger.json"

FACTS_FILENAME = "事实底稿.md"
MAIN_RESUME_FILENAME = "主简历.md"

FACTS_DOCUMENT = "事实底稿.md"
RESUME_DOCUMENT = "当前在线简历"


class FactLedgerError(ValueError):
    """事实账本的可直接显示给用户的错误。"""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _nfkc(text: Any) -> str:
    return unicodedata.normalize("NFKC", str(text or ""))


def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(BASE_DIR.resolve()).as_posix()
    except Exception:
        return str(path)


def _read_text(path: Path) -> Optional[str]:
    try:
        if not path.is_file():
            return None
        return path.read_text(encoding="utf-8").lstrip("\ufeff")
    except OSError:
        return None


def _write_json_atomic(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = None
    tmp_name = ""
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=".fact_ledger.", suffix=".tmp", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = None
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        try:
            os.chmod(tmp_name, 0o600)
        except OSError:
            pass
        os.replace(tmp_name, path)
        tmp_name = ""
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _read_ledger() -> Optional[Dict[str, Any]]:
    """读账本；文件不存在返回 None，坏文件明确报错（不静默覆盖确认状态）。"""
    if not LEDGER_PATH.exists():
        return None
    try:
        raw = LEDGER_PATH.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise FactLedgerError(
            "data/fact_ledger.json 不是合法 JSON，未做任何覆盖。请先备份并检查该文件，再点同步。"
        ) from exc
    if not isinstance(data, dict):
        raise FactLedgerError("data/fact_ledger.json 格式不对，未做任何覆盖。")
    try:
        version = int(data.get("version") or 0)
    except (TypeError, ValueError):
        version = 0
    if version > LEDGER_VERSION:
        raise FactLedgerError("事实账本由更新版本的程序生成，当前程序无法安全读写。")
    return data


# ---------------------------------------------------------------------------
# 来源文档（只读）
# ---------------------------------------------------------------------------


def _active_resume_readonly() -> Optional[Dict[str, Any]]:
    """只读解析当前在线简历，绝不调用 jobkit_resume_lib 里会写盘的迁移函数。"""
    lib = PROFILE_DIR / "resume_library"
    idx_path = lib / "index.json"
    if idx_path.is_file():
        try:
            idx = json.loads(idx_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            idx = {}
        rid = str(idx.get("active_id") or "").strip() if isinstance(idx, dict) else ""
        if rid and "/" not in rid and "\\" not in rid and rid not in (".", ".."):
            st_path = lib / (rid + ".json")
            if st_path.is_file():
                try:
                    st = json.loads(st_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    st = {}
                if isinstance(st, dict):
                    text = st.get("online_md") or st.get("source_text") or ""
                    if isinstance(text, str) and text.strip() and "PLACEHOLDER" not in text:
                        name = str(st.get("name") or "").strip() or "在线简历"
                        return {
                            "text": text.lstrip("\ufeff"),
                            "name": name,
                            "title": "当前在线简历 · " + name,
                            "resume_id": rid,
                            "path": _rel(st_path) + "#online_md",
                            "from": "library",
                        }
    main = PROFILE_DIR / MAIN_RESUME_FILENAME
    text = _read_text(main)
    if text and text.strip() and "PLACEHOLDER" not in text:
        return {
            "text": text,
            "name": "主简历镜像",
            "title": "当前在线简历（主简历镜像）",
            "resume_id": "",
            "path": _rel(main),
            "from": "main",
        }
    return None


def _source_snapshots() -> Tuple[List[Dict[str, Any]], Dict[str, str], Dict[str, Any]]:
    """返回 (sources, texts by key, current_resume 信息)。"""
    facts_path = PROFILE_DIR / FACTS_FILENAME
    facts_text = _read_text(facts_path)
    if facts_text is None:
        raise FactLedgerError(
            "找不到事实底稿：profile/事实底稿.md。事实账本只从事实底稿和当前在线简历派生，请先检查文件。"
        )
    if not facts_text.strip():
        raise FactLedgerError("profile/事实底稿.md 是空文件，暂无可索引事实。")

    sources: List[Dict[str, Any]] = []
    texts: Dict[str, str] = {"facts": facts_text}
    sources.append(
        _make_source("facts", FACTS_DOCUMENT, "事实底稿.md", _rel(facts_path), "facts", facts_text)
    )

    resume = _active_resume_readonly()
    if resume:
        texts["resume"] = resume["text"]
        src = _make_source(
            "resume",
            RESUME_DOCUMENT,
            resume["title"],
            resume["path"],
            "resume",
            resume["text"],
        )
        src["resume_id"] = resume.get("resume_id") or ""
        sources.append(src)
        resume_info = {
            "available": True,
            "title": resume["title"],
            "name": resume["name"],
            "resume_id": resume.get("resume_id") or "",
            "path": resume["path"],
            "from": resume["from"],
            "chars": len(resume["text"]),
            "sha256": src["sha256"],
        }
    else:
        resume_info = {
            "available": False,
            "title": "",
            "name": "",
            "resume_id": "",
            "path": "",
            "from": "",
            "chars": 0,
            "sha256": "",
        }
    return sources, texts, resume_info


def _make_source(key: str, document: str, title: str, path: str, kind: str, text: str) -> Dict[str, Any]:
    sha = _sha256(text)
    return {
        "key": key,
        "document": document,
        "title": title,
        "path": path,
        "kind": kind,
        "sha256": sha,
        "fingerprint": sha[:16],
        "chars": len(text),
        "lines": len(text.splitlines()),
    }


def current_resume_text() -> str:
    """当前在线简历正文（只读）；没有则返回空字符串。"""
    info = _active_resume_readonly()
    return info["text"] if info else ""


# ---------------------------------------------------------------------------
# Markdown 解析
# ---------------------------------------------------------------------------


_CATEGORY_ORDER = [
    "基本信息",
    "求职意向",
    "核心优势",
    "工作经历",
    "项目经历",
    "教育背景",
    "技能",
    "能力标签",
    "业务判断（面试口径）",
    "未确认清单",
    "旧经历（未确认）",
    "其他",
]


def _classify_section(title: str, doc_key: str) -> Dict[str, Any]:
    t = str(title or "").strip()
    if doc_key == "facts":
        if "没有确认的数字" in t:
            return {"category": "未确认清单", "usable": False, "resume_allowed": False, "skip": False}
        if "写作时的红线" in t:
            return {"category": "写作红线", "usable": False, "resume_allowed": False, "skip": True}
        if "业务判断" in t or "口头可用" in t:
            return {"category": "业务判断（面试口径）", "usable": True, "resume_allowed": False, "skip": False}
        if "工作经历" in t or "更早的经历" in t:
            return {"category": "工作经历", "usable": True, "resume_allowed": True, "skip": False}
        if "能力标签" in t:
            return {"category": "能力标签", "usable": True, "resume_allowed": True, "skip": False}
        if "基本信息" in t:
            return {"category": "基本信息", "usable": True, "resume_allowed": True, "skip": False}
        if "项目经历" in t or "项目经验" in t:
            return {"category": "项目经历", "usable": True, "resume_allowed": True, "skip": False}
        if "教育" in t:
            return {"category": "教育背景", "usable": True, "resume_allowed": True, "skip": False}
        if "技能" in t:
            return {"category": "技能", "usable": True, "resume_allowed": True, "skip": False}
        return {"category": "其他", "usable": True, "resume_allowed": True, "skip": False}

    # 当前在线简历
    if "求职意向" in t or "求职期望" in t:
        return {"category": "求职意向", "usable": True, "resume_allowed": True, "skip": False}
    if "核心优势" in t or "个人优势" in t or "核心竞争力" in t:
        return {"category": "核心优势", "usable": True, "resume_allowed": True, "skip": False}
    if "工作经历" in t or "工作经验" in t or "实习经历" in t:
        return {"category": "工作经历", "usable": True, "resume_allowed": True, "skip": False}
    if "项目经历" in t or "项目经验" in t:
        return {"category": "项目经历", "usable": True, "resume_allowed": True, "skip": False}
    if "教育背景" in t or "教育经历" in t:
        return {"category": "教育背景", "usable": True, "resume_allowed": True, "skip": False}
    if "专业技能" in t or "技能" in t:
        return {"category": "技能", "usable": True, "resume_allowed": True, "skip": False}
    if "基本信息" in t or "个人信息" in t:
        return {"category": "基本信息", "usable": True, "resume_allowed": True, "skip": False}
    return {"category": "其他", "usable": True, "resume_allowed": True, "skip": False}


def _clean_inline(text: str) -> str:
    s = str(text or "")
    s = s.replace("**", "").replace("__", "").replace("`", "")
    s = re.sub(r"[ \t\u3000]+", " ", s).strip()
    s = s.strip("*_ ")
    return s


def _dedupe_key(text: str) -> str:
    s = _nfkc(text).lower()
    s = re.sub(r"\s+", "", s)
    trans = str.maketrans(
        {"，": ",", "。": ".", "；": ";", "：": ":", "（": "(", "）": ")", "！": "!", "？": "?", "–": "-", "—": "-", "－": "-", "｜": "|"}
    )
    s = s.translate(trans)
    s = re.sub(r"[.,;:!?、]+$", "", s)
    return s


def _fact_id(key: str) -> str:
    return "f-" + hashlib.sha256(("jobkit-fact-ledger-v1\n" + key).encode("utf-8")).hexdigest()[:12]


_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_LIST_PREFIX_RE = re.compile(r"^[ \t]*(?:[-*+]|\d+[.)、])[ \t]+")
_INSTRUCTION_HINT_RE = re.compile(r"(不要编|不要生成|不要补写|不要写进|不写进简历|原文照抄|先问本人)")
_SECTION_LABELS = {
    "基本信息", "个人信息", "求职意向", "求职期望", "核心优势", "个人优势",
    "工作经历", "项目经历", "项目经验", "教育背景", "教育经历", "专业技能",
    "技能", "自我评价", "其他",
}
_SENTENCE_ENDS = "。；;！!？?"
_SECONDARY_ENDS = "，,"
_OPEN_BRACKETS = "（(【[「『《<"
_CLOSE_BRACKETS = "）)】]」』》>"


def _split_claims(content: str) -> List[Tuple[int, int]]:
    """按句号/分号/逗号（括号内不拆、数字千分位不拆）切小句，返回去空白后的偏移。"""
    parts: List[Tuple[int, int]] = []
    depth = 0
    start = 0
    n = len(content)
    for i, ch in enumerate(content):
        if ch in _OPEN_BRACKETS:
            depth += 1
        elif ch in _CLOSE_BRACKETS:
            depth = max(0, depth - 1)
        elif depth == 0 and (ch in _SENTENCE_ENDS or ch in _SECONDARY_ENDS):
            if ch in _SECONDARY_ENDS and 0 < i < n - 1 and content[i - 1].isdigit() and content[i + 1].isdigit():
                continue  # 1,000 的千分位
            parts.append((start, i))
            start = i + 1
    if start < n:
        parts.append((start, n))

    cleaned: List[Tuple[int, int]] = []
    for a, b in parts:
        while a < b and content[a].isspace():
            a += 1
        while b > a and content[b - 1].isspace():
            b -= 1
        if b - a >= 2:
            cleaned.append((a, b))
    return cleaned


def _parse_heading_meta(title: str) -> Dict[str, str]:
    parts = [p.strip() for p in re.split(r"[｜|]", title) if p.strip()]
    meta: Dict[str, str] = {}
    if len(parts) >= 2:
        meta["company"] = parts[0]
        if len(parts) >= 3:
            meta["role"] = parts[1]
            meta["period"] = parts[-1]
        else:
            meta["period"] = parts[-1]
    return meta


def _parse_document(
    text: str, doc_key: str, source: Dict[str, Any], document: str
) -> List[Dict[str, Any]]:
    """把一个 Markdown 文档拆成带定位的小条目（未合并）。"""
    entries: List[Dict[str, Any]] = []
    lines = text.splitlines()

    def make_entry(title: str, raw: str, lineno: int, char_start: int, char_end: int,
                   section_path: List[str], state: Dict[str, Any], kind: str,
                   line_text: str = "") -> Dict[str, Any]:
        clean = _clean_inline(title)
        # 条目标题行（如 `### 公司｜岗位`）的原始片段不带 Markdown 前缀，
        # 这样 original 与 line_text[char_start:char_end] 的定位始终一致。
        original = raw.strip()
        if kind == "heading":
            original = raw[char_start:char_end].strip()
        sec = " › ".join([x for x in section_path if x])
        return {
            "text": clean,
            "original": original,
            "line_text": line_text.strip(),
            "line": lineno,
            "char_start": char_start,
            "char_end": char_end,
            "section": sec,
            "category": state["category"],
            "usable": bool(state["usable"]),
            "resume_allowed": bool(state["resume_allowed"]),
            "kind": kind,
            "meta": _parse_heading_meta(clean) if kind == "heading" else {},
            "doc_key": doc_key,
            "document": document,
            "source_path": source["path"],
            "fingerprint": source["fingerprint"],
            "sha256": source["sha256"],
        }

    state: Dict[str, Any] = {"category": "其他", "usable": True, "resume_allowed": True, "skip": False}
    h2 = ""
    h3 = ""
    section_path: List[str] = []

    for lineno, raw in enumerate(lines, 1):
        stripped = raw.strip()
        if not stripped:
            continue
        m = _HEADING_RE.match(raw.strip())
        if m:
            level = len(m.group(1))
            title = m.group(2).strip()
            if level == 1:
                # H1 是姓名（简历）或文档标题（事实底稿），作为一条基本信息保留。
                if doc_key == "resume":
                    cs = raw.find(title)
                    state1 = {"category": "基本信息", "usable": True, "resume_allowed": True, "skip": False}
                    ent = make_entry(
                        title, raw, lineno, max(0, cs), max(0, cs) + len(title), [], state1, "heading", raw
                    )
                    if ent["text"]:
                        entries.append(ent)
                section_path = []
                continue
            if level == 2:
                h2 = title
                h3 = ""
                cls = _classify_section(title, doc_key)
                state = {
                    "category": cls["category"],
                    "usable": cls["usable"],
                    "resume_allowed": cls["resume_allowed"],
                    "skip": cls["skip"],
                }
                section_path = [title]
                continue
            if level == 3:
                h3 = title
                section_path = [x for x in [h2, h3] if x]
                if doc_key == "facts" and (
                    "未经本人确认" in title or "禁止写进简历" in title or "更早的经历" in title
                ):
                    state = {"category": "旧经历（未确认）", "usable": False, "resume_allowed": False, "skip": False}
                    # 这是小标题，不是一条事实
                    continue
                if doc_key == "resume" or (doc_key == "facts" and ("｜" in title or "|" in title)):
                    cs = raw.find(title)
                    ent = make_entry(
                        title, raw, lineno, max(0, cs), max(0, cs) + len(title), section_path, state,
                        "heading", raw
                    )
                    if ent["text"]:
                        entries.append(ent)
                continue
            # H4 及以下：继续当正文处理（当前资料里没有）。
            continue
        if state.get("skip"):
            continue
        if stripped.startswith(">") or stripped.startswith("<!--") or stripped.startswith("```") or stripped.startswith("|"):
            continue
        if re.fullmatch(r"[-*_=]{3,}", stripped):
            continue

        lm = _LIST_PREFIX_RE.match(raw)
        if lm:
            content = raw[lm.end():]
            base_offset = lm.end()
        else:
            content = raw.strip()
            base_offset = raw.find(content)
            if base_offset < 0:
                base_offset = 0
        if not content.strip():
            continue
        # 事实底稿里的写作提示（「不要编」「不要生成 PDF」等）不是候选人的事实。
        if _INSTRUCTION_HINT_RE.search(content) and not re.search(r"\d", content):
            continue
        # 行内 Markdown 强调不会影响偏移；每句用原始片段做原文。
        for a, b in _split_claims(content):
            raw_seg = content[a:b].strip()
            if not raw_seg:
                continue
            clean_seg = _clean_inline(raw_seg)
            if len(clean_seg) < 2:
                continue
            if clean_seg.endswith("：") or clean_seg.endswith(":"):
                continue  # 单独的标签行，不是事实
            if not re.search(r"[0-9A-Za-z\u4e00-\u9fff]", clean_seg):
                continue
            # 去掉首尾的额外空白后重新找偏移
            a2 = a
            while a2 < b and content[a2].isspace():
                a2 += 1
            b2 = b
            while b2 > a2 and content[b2 - 1].isspace():
                b2 -= 1
            ent = make_entry(
                clean_seg,
                raw_seg,
                lineno,
                base_offset + a2,
                base_offset + b2,
                section_path,
                state,
                "item",
                raw,
            )
            if not ent["text"]:
                continue
            # 行内明确写了「不写进简历」的，不能当简历依据。
            if "不写进简历" in clean_seg or "不能写进简历" in clean_seg or "禁止写进简历" in clean_seg:
                ent["resume_allowed"] = False
            entries.append(ent)
    return entries


_SOURCE_ENTRY_KEYS = (
    "doc_key",
    "document",
    "source_path",
    "line",
    "char_start",
    "char_end",
    "section",
    "original",
    "line_text",
    "fingerprint",
    "sha256",
    "kind",
    "usable",
    "resume_allowed",
)


def _merge_entries(doc_entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """同文去重；保留全部来源定位。原文不同但只差 Markdown 标记的会合并。"""
    merged: Dict[str, Dict[str, Any]] = {}
    for entries in doc_entries:
        for e in entries:
            key = _dedupe_key(e["text"])
            if not key:
                continue
            fid = _fact_id(key)
            src = {k: e[k] for k in _SOURCE_ENTRY_KEYS}
            src["fingerprint"] = e["fingerprint"]
            src["sha256"] = e["sha256"]
            rec = merged.get(fid)
            if rec is None:
                rec = {
                    "id": fid,
                    "text": e["text"],
                    "category": e["category"],
                    "source_document": e["document"],
                    "source_doc_key": e["doc_key"],
                    "source_line": e["line"],
                    "source_section": e["section"],
            "original": e["original"],
            "line_text": e.get("line_text") or e["original"],
                    "locator": f'{e["document"]}:{e["line"]}',
                    "char_start": e["char_start"],
                    "char_end": e["char_end"],
                    "source_fingerprint": e["fingerprint"],
                    "source_sha256": e["sha256"],
                    "source_path": e["source_path"],
                    "usable": False,
                    "resume_allowed": False,
                    "kind": e["kind"],
                    "meta": e.get("meta") or {},
                    "sources": [],
                }
                merged[fid] = rec
            rec["sources"].append(src)
            rec["usable"] = bool(rec["usable"] or e["usable"])
            rec["resume_allowed"] = bool(rec["resume_allowed"] or e["resume_allowed"])
            # 同一行的同一段只记一次
    out: List[Dict[str, Any]] = []
    for rec in merged.values():
        dedup_src: List[Dict[str, Any]] = []
        seen = set()
        for src in rec["sources"]:
            sig = (src["doc_key"], src["line"], src["char_start"], src["char_end"])
            if sig in seen:
                continue
            seen.add(sig)
            dedup_src.append(src)
        rec["sources"] = dedup_src
        out.append(rec)
    return out


# ---------------------------------------------------------------------------
# 账本构建、同步与状态
# ---------------------------------------------------------------------------


_FACT_CONTENT_KEYS = (
    "id",
    "text",
    "category",
    "source_document",
    "source_doc_key",
    "source_line",
    "source_section",
    "original",
    "line_text",
    "locator",
    "char_start",
    "char_end",
    "source_fingerprint",
    "source_sha256",
    "source_path",
    "usable",
    "resume_allowed",
    "kind",
    "meta",
    "sources",
)


def _content_signature(ledger: Dict[str, Any]) -> str:
    srcs = [
        {k: s.get(k) for k in ("key", "document", "title", "path", "kind", "sha256", "chars", "lines", "resume_id")}
        for s in (ledger.get("sources") or [])
    ]
    facts = [
        {k: f.get(k, None) for k in _FACT_CONTENT_KEYS}
        for f in (ledger.get("facts") or [])
    ]
    blob = json.dumps({"sources": srcs, "facts": facts}, ensure_ascii=False, sort_keys=True, default=str)
    return _sha256(blob)


def _old_confirmation_maps(old: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """兼容两种旧格式：confirmations 映射，或仅事实上的 status/note。"""
    conf: Dict[str, Any] = {}
    notes: Dict[str, str] = {}
    if not old:
        return conf, notes
    raw_conf = old.get("confirmations")
    if isinstance(raw_conf, dict):
        for fid, value in raw_conf.items():
            if isinstance(value, dict):
                conf[str(fid)] = dict(value)
            elif isinstance(value, bool):
                conf[str(fid)] = {"confirmed": value}
    raw_notes = old.get("notes")
    if isinstance(raw_notes, dict):
        for fid, value in raw_notes.items():
            if isinstance(value, str):
                notes[str(fid)] = value
    for f in old.get("facts") or []:
        if not isinstance(f, dict):
            continue
        fid = str(f.get("id") or "")
        if not fid:
            continue
        if f.get("status") == "confirmed" or f.get("confirmed") is True:
            prev = conf.get(fid)
            if not isinstance(prev, dict) or not prev.get("confirmed"):
                conf.setdefault(
                    fid,
                    {"confirmed": True, "at": f.get("confirmed_at") or "", "note": f.get("note") or ""},
                )
        if f.get("note") and fid not in notes:
            notes[fid] = str(f.get("note"))
        if isinstance(conf.get(fid), dict) and conf[fid].get("note") and fid not in notes:
            notes[fid] = str(conf[fid]["note"])
    return conf, notes


def _build_ledger(old: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    sources, texts, _resume = _source_snapshots()
    by_key = {s["key"]: s for s in sources}

    entries_by_doc: List[List[Dict[str, Any]]] = []
    for key in ("facts", "resume"):
        if key not in texts:
            continue
        src = by_key[key]
        doc = FACTS_DOCUMENT if key == "facts" else RESUME_DOCUMENT
        entries_by_doc.append(_parse_document(texts[key], key, src, doc))
    facts = _merge_entries(entries_by_doc)

    conf_map, notes_map = _old_confirmation_maps(old)
    for f in facts:
        fid = f["id"]
        c = conf_map.get(fid)
        confirmed = False
        at = ""
        note = notes_map.get(fid, "")
        if isinstance(c, dict):
            confirmed = bool(c.get("confirmed"))
            at = str(c.get("at") or "")
            if not note:
                note = str(c.get("note") or "")
        elif isinstance(c, bool):
            confirmed = c
        if not isinstance(note, str):
            note = str(note or "")
        f["confirmed"] = confirmed
        f["status"] = "confirmed" if confirmed else "source"
        f["confirmed_at"] = at if confirmed else ""
        f["note"] = note[:MAX_NOTE_CHARS]

    ledger: Dict[str, Any] = {
        "version": LEDGER_VERSION,
        "kind": "jobkit-fact-ledger",
        "updated_at": _now(),
        "sources": sources,
        "facts": facts,
        "confirmations": conf_map,
        "notes": notes_map,
        "checks": dict(old.get("checks") or {}) if isinstance(old, dict) and isinstance(old.get("checks"), dict) else {},
    }
    return ledger


def sync_ledger() -> Dict[str, Any]:
    """从事实底稿 + 当前在线简历重新索引；保留本人确认/备注，内容没变不重写。"""
    old = _read_ledger()
    fresh = _build_ledger(old)
    changed = True
    if old is not None and _content_signature(old) == _content_signature(fresh):
        changed = False
        ledger = old
    else:
        _write_json_atomic(LEDGER_PATH, fresh)
        ledger = fresh
    state = _state_payload(ledger)
    state["changed"] = changed
    return state


def _category_counts(facts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    counts: Dict[str, int] = {}
    for f in facts:
        cat = str(f.get("category") or "其他")
        counts[cat] = counts.get(cat, 0) + 1
    order = {name: i for i, name in enumerate(_CATEGORY_ORDER)}
    cats = sorted(counts.items(), key=lambda kv: (order.get(kv[0], 999), kv[0]))
    return [{"key": k, "label": k, "count": n} for k, n in cats]


def _state_payload(ledger: Dict[str, Any], job_id: Optional[str] = None) -> Dict[str, Any]:
    facts = ledger.get("facts") if isinstance(ledger.get("facts"), list) else []
    sources = ledger.get("sources") if isinstance(ledger.get("sources"), list) else []
    try:
        current_sources, current_texts, resume_info = _source_snapshots()
    except FactLedgerError:
        current_sources = []
        resume_info = {"available": False, "title": "", "name": "", "resume_id": "", "path": "",
                       "from": "", "text": "", "chars": 0, "sha256": ""}

    indexed = {s.get("key"): s.get("sha256") for s in sources if isinstance(s, dict)}
    current_by_key = {s["key"]: s for s in current_sources}
    shown_sources: List[Dict[str, Any]] = []
    for src in current_sources:
        item = dict(src)
        old_sha = indexed.get(src["key"]) or ""
        item["indexed"] = bool(old_sha) and old_sha == src["sha256"]
        item["changed"] = not item["indexed"]
        item["indexed_sha256"] = old_sha
        item["indexed_fingerprint"] = old_sha[:16] if old_sha else ""
        shown_sources.append(item)
    removed = [
        s for s in sources
        if isinstance(s, dict) and s.get("key") not in current_by_key
    ]
    needs_sync = (
        not bool(indexed)
        or any(s["changed"] for s in shown_sources)
        or bool(removed)
        or bool(set(indexed) - set(current_by_key))
    )

    # 展示层派生字段：本人确认可以让「未确认清单 / 旧经历（未确认）」里的条目成为可用依据，
    # 与 _build_check_units() 的判定保持一致；源条目的 usable / resume_allowed 原值不改。
    shown_facts: List[Dict[str, Any]] = []
    for f in facts:
        if not isinstance(f, dict):
            continue
        item = dict(f)
        confirmed = f.get("status") == "confirmed"
        item["effective_usable"] = bool(f.get("usable")) or confirmed
        item["effective_resume_allowed"] = bool(f.get("resume_allowed")) or (
            confirmed and f.get("category") in ("旧经历（未确认）", "未确认清单")
        )
        shown_facts.append(item)

    usable = [f for f in shown_facts if f.get("effective_usable")]
    usable_resume = [f for f in shown_facts if f.get("effective_usable") and f.get("effective_resume_allowed")]
    confirmed_usable = [f for f in usable if f.get("status") == "confirmed"]
    confirmed_all = [f for f in shown_facts if f.get("status") == "confirmed"]
    stats = {
        "total": len(shown_facts),
        "usable": len(usable),
        "usable_resume": len(usable_resume),
        "confirmed": len(confirmed_usable),
        "confirmed_total": len(confirmed_all),
        "unconfirmed_usable": len(usable) - len(confirmed_usable),
        "blocked": len(shown_facts) - len(usable),
        "not_for_resume": len([f for f in usable if not f.get("effective_resume_allowed")]),
        "progress_pct": round((len(confirmed_usable) * 100.0 / len(usable)), 1) if usable else 0.0,
    }
    payload: Dict[str, Any] = {
        "ok": True,
        "initialized": bool(indexed),
        "needs_sync": needs_sync,
        "ledger_path": _rel(LEDGER_PATH),
        "ledger_updated_at": ledger.get("updated_at") or "",
        "version": ledger.get("version") or LEDGER_VERSION,
        "sources": shown_sources,
        "removed_sources": [
            {"key": s.get("key"), "document": s.get("document")} for s in removed
        ],
        "facts": shown_facts,
        "stats": stats,
        "categories": _category_counts(shown_facts),
        "current_resume": resume_info,
        "resume_text": current_texts.get("resume") or "",
        "latest_check": None,
    }
    if job_id:
        checks = ledger.get("checks")
        if isinstance(checks, dict):
            payload["latest_check"] = checks.get(str(job_id))
        payload["job_id"] = str(job_id)
    return payload


def ledger_state(job_id: Optional[str] = None) -> Dict[str, Any]:
    """账本状态（只读）。文件不存在时返回 initialized=False + needs_sync=True。"""
    ledger = _read_ledger()
    if ledger is None:
        ledger = {
            "version": LEDGER_VERSION,
            "updated_at": "",
            "sources": [],
            "facts": [],
            "confirmations": {},
            "notes": {},
            "checks": {},
        }
    return _state_payload(ledger, job_id=job_id)


def confirm_fact(
    fact_id: str, confirmed: Optional[bool] = None, note: Optional[str] = None
) -> Dict[str, Any]:
    """本人确认 / 取消确认 / 改备注；只写账本，不改源文档。"""
    ledger = _read_ledger()
    if ledger is None:
        raise FactLedgerError("事实账本还没有同步过，请先点「一键同步」。")
    facts = ledger.get("facts") if isinstance(ledger.get("facts"), list) else []
    target = None
    for f in facts:
        if isinstance(f, dict) and f.get("id") == fact_id:
            target = f
            break
    if target is None:
        raise FactLedgerError("账本里没有这条事实（可能源文档已变更，请重新同步后再试）。", 404)
    now = _now()
    conf = ledger.get("confirmations")
    if not isinstance(conf, dict):
        conf = {}
    notes = ledger.get("notes")
    if not isinstance(notes, dict):
        notes = {}
    current = bool(target.get("status") == "confirmed")
    if confirmed is not None:
        current = bool(confirmed)
        target["confirmed"] = current
        target["status"] = "confirmed" if current else "source"
        target["confirmed_at"] = now if current else ""
        rec = conf.get(fact_id) if isinstance(conf.get(fact_id), dict) else {}
        rec = dict(rec)
        rec["confirmed"] = current
        rec["at"] = now
        conf[fact_id] = rec
    if note is not None:
        if not isinstance(note, str):
            raise FactLedgerError("备注必须是文字。")
        note = note.strip()
        if len(note) > MAX_NOTE_CHARS:
            raise FactLedgerError("备注最多 %d 字。" % MAX_NOTE_CHARS)
        target["note"] = note
        notes[fact_id] = note
        rec = dict(conf.get(fact_id) or {})
        rec["confirmed"] = current
        rec["note"] = note
        conf[fact_id] = rec
    if confirmed is None and note is None:
        raise FactLedgerError("没有要保存的确认状态或备注。")
    ledger["confirmations"] = conf
    ledger["notes"] = notes
    ledger["updated_at"] = now
    _write_json_atomic(LEDGER_PATH, ledger)
    state = _state_payload(ledger)
    state["changed"] = True
    state["fact"] = next(
        (item for item in state.get("facts") or [] if item.get("id") == fact_id), target
    )
    return state


# ---------------------------------------------------------------------------
# 核对：数字 / 年份 / 公司 / 时间 / 专名 / 职责措辞
# ---------------------------------------------------------------------------


_DATE_RE = re.compile(
    r"(?<!\d)((?:19|20)\d{2})\s*(?:年|[./\-])\s*(0?[1-9]|1[0-2])(?!\d)(?:\s*月)?"
)
_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?:\s*年)?(?!\d)")
_NUM_RE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)\s*"
    r"(个月|万|亿|千|元|块|人|年|月|周|天|条|场|次|家|个|倍|岁|%|[wWkK])?\s*(\+)?"
)
_LATIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.#&-]*")
_ORG_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9·&（）()]{2,30}?"
    r"(?:股份有限公司|有限责任公司|有限公司|集团|公司|职业学院|学院|大学|学校))"
)

_UNIT_KIND = {
    "%": "percent",
    "w": "scaled", "万": "scaled", "k": "scaled", "千": "scaled", "亿": "scaled",
    "元": "money", "块": "money",
    "人": "people",
    "年": "years",
    "个月": "months_span",
    "月": "monthnum",
    "周": "weeks", "天": "days", "条": "items",
    "场": "sessions", "次": "count", "家": "count", "个": "count",
    "倍": "multiple", "岁": "age",
}
_UNIT_FACTOR = {"w": Decimal(10000), "万": Decimal(10000), "k": Decimal(1000), "千": Decimal(1000), "亿": Decimal(100000000)}


def _dec_str(d: Decimal) -> str:
    d = d.normalize()
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def _explain_token(tok: Dict[str, Any]) -> str:
    raw = tok.get("raw") or ""
    kind = tok.get("kind")
    label = {"date": "时间", "year": "年份", "monthnum": "月份"}.get(kind)
    if kind == "date":
        return "时间 " + raw.replace(" ", "")
    if kind == "year":
        return "年份 " + str(tok.get("value"))
    if kind == "monthnum":
        return "月份 " + str(tok.get("value")) + " 月"
    return "数字 " + raw.replace(" ", "")


_NUM_KIND_LABEL = {
    "scaled": "数字", "percent": "百分比", "money": "金额", "people": "人数", "years": "年限",
    "months_span": "月数", "weeks": "周数", "days": "天数", "items": "条数", "sessions": "场次",
    "count": "数量", "multiple": "倍数", "age": "年龄", "bare": "数字",
}


def _extract_tokens(text: str) -> List[Dict[str, Any]]:
    """返回带 start/end 偏移的硬 token（时间/年份/月份/带单位数字/裸数字）。"""
    s = _nfkc(text)
    tokens: List[Dict[str, Any]] = []
    used: List[Tuple[int, int]] = []

    def overlaps(a: int, b: int) -> bool:
        return any(not (b <= x or a >= y) for x, y in used)

    for m in _DATE_RE.finditer(s):
        if overlaps(m.start(), m.end()):
            continue
        try:
            year = int(m.group(1))
            month = int(m.group(2))
        except ValueError:
            continue
        used.append((m.start(), m.end()))
        tokens.append({
            "kind": "date", "value": "%04d-%02d" % (year, month), "year": year, "month": month,
            "plus": False, "raw": m.group(0).strip(), "start": m.start(), "end": m.end(),
        })
    for m in _YEAR_RE.finditer(s):
        if overlaps(m.start(), m.end()):
            continue
        used.append((m.start(), m.end()))
        tokens.append({
            "kind": "year", "value": m.group(1), "plus": False,
            "raw": m.group(0).strip(), "start": m.start(), "end": m.end(),
        })
    for m in _NUM_RE.finditer(s):
        if overlaps(m.start(), m.end()):
            continue
        raw = m.group(0).strip()
        if not raw:
            continue
        try:
            num = Decimal(m.group(1))
        except InvalidOperation:
            continue
        unit_raw = m.group(2) or ""
        unit = unit_raw.lower() if unit_raw in ("w", "W", "k", "K") else unit_raw
        factor = _UNIT_FACTOR.get(unit)
        if factor is not None:
            num = num * factor
        if unit in ("w", "W", "k", "K"):
            unit = unit.lower()
        kind = _UNIT_KIND.get(unit, "bare")
        if kind == "monthnum" and not (Decimal(1) <= num <= Decimal(12)):
            kind = "count"
        plus = bool(m.group(3))
        if kind == "monthnum":
            try:
                value = str(int(num))
            except Exception:
                value = _dec_str(num)
        else:
            value = _dec_str(num)
        used.append((m.start(), m.end()))
        tokens.append({
            "kind": kind, "value": value, "plus": plus, "raw": raw,
            "start": m.start(), "end": m.end(),
        })
    tokens.sort(key=lambda t: t["start"])
    return tokens


def _extract_latin(text: str, tokens: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    s = _nfkc(text)
    if tokens is None:
        tokens = _extract_tokens(s)
    numeric_spans = [(t["start"], t["end"]) for t in tokens]
    out: List[Dict[str, Any]] = []
    seen = set()
    skip = {"http", "https", "www", "com", "cn"}
    for m in _LATIN_RE.finditer(s):
        raw = m.group(0).strip(".-")
        if not raw:
            continue
        a, b = m.start(), m.start() + len(raw)
        if any(not (b <= x or a >= y) for x, y in numeric_spans):
            continue  # 50W / 1K 之类的单位或数字片段
        low = raw.lower()
        if len(low) < 2 or low in skip:
            continue
        if low in seen:
            continue
        seen.add(low)
        out.append({"raw": raw, "key": low, "start": a, "end": b})
    return out


_ORG_LEAD = [
    "我在", "我曾在", "本人曾在", "本人", "我们", "我", "其", "曾在", "曾任", "任职于", "任职",
    "就职于", "就职", "加入", "进入", "入职", "担任", "负责", "操盘", "曾在", "在", "于", "到", "为", "是", "曾",
]
_ORG_TRAIL_GENERIC = [
    "网络科技", "信息科技", "电子商务", "文化传媒", "医疗器械", "绿化工程", "网络", "科技", "商贸", "实业",
    "传媒", "电商", "信息", "文化", "医疗", "器械", "绿化", "工程", "管理", "发展", "贸易",
]
_ORG_GENERIC_STEMS = {
    "本", "该", "公", "分", "总", "子", "母", "这", "那", "我", "贵", "一家", "这家", "那家", "某",
    "其他", "合作", "供应", "用人", "招聘", "互联", "电商", "运营", "直播", "传媒", "网络", "科技",
    "文化", "商贸", "实业", "集团", "有限", "股份", "我们", "公司",
}


def _company_key(stem: str) -> str:
    s = _nfkc(stem).strip().lower()
    s = s.strip(" ·&（）()[]【】「」『』《》\"'“”‘’")
    changed = True
    while changed:
        changed = False
        for word in _ORG_LEAD:
            if s.startswith(word) and len(s) > len(word) + 1:
                s = s[len(word):]
                changed = True
                break
    s = s.strip(" ·&（）()[]【】「」『』《》\"'“”‘’")
    for word in _ORG_TRAIL_GENERIC:
        if s.endswith(word) and len(s) > len(word) + 1:
            s = s[:-len(word)]
            break
    s = s.strip(" ·&（）()[]【】「」『』《》\"'“”‘’")
    return s


def _extract_orgs(text: str) -> List[Dict[str, Any]]:
    s = _nfkc(text)
    out: List[Dict[str, Any]] = []
    seen = set()
    for m in _ORG_RE.finditer(s):
        raw = m.group(0).strip()
        # 后缀前的主体
        suffix = ""
        for suf in ("股份有限公司", "有限责任公司", "有限公司", "集团", "公司", "职业学院", "学院", "大学", "学校"):
            if raw.endswith(suf):
                suffix = suf
                break
        stem = raw[:-len(suffix)] if suffix else raw
        key = _company_key(stem)
        if len(key) < 2:
            continue
        if key in _ORG_GENERIC_STEMS:
            continue
        if "某" in key or "这" in key or "那" in key:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append({"raw": raw, "key": key, "suffix": suffix})
    return out


_STOP_PHRASES = [
    "负责", "工作", "经验", "能力", "相关", "进行", "以及", "我们", "本人", "拥有", "具备",
    "能够", "可以", "使用", "通过", "完成", "包括", "任职于", "任职", "曾任职", "曾在",
    "就职于", "就职", "担任", "善于", "熟悉", "掌握", "了解", "入职", "加入", "进入",
]
_STOP_CHARS_RE = re.compile(r"[的了吗呢吧啊]" + "|地(?![区方址])" + "|得(?=不|很|到)")


def _phrase_terms(text: str, tokens: Optional[List[Dict[str, Any]]] = None,
                  latin: Optional[List[Dict[str, Any]]] = None) -> Dict[str, set]:
    """去掉硬 token / 拉丁专名 / 常规虚词后，取中文连续片段的 bigram / trigram。"""
    s = _nfkc(text).lower()
    if tokens is None:
        tokens = _extract_tokens(text)
    if latin is None:
        latin = _extract_latin(text, tokens)
    spans = [(t["start"], t["end"]) for t in tokens] + [(x["start"], x["end"]) for x in latin]
    spans.sort()
    chars = list(s)
    for a, b in spans:
        for i in range(a, min(b, len(chars))):
            chars[i] = " "
    s = "".join(chars)
    for word in _STOP_PHRASES:
        s = s.replace(word, " ")
    s = _STOP_CHARS_RE.sub(" ", s)
    s = re.sub(r"[^\u4e00-\u9fff]+", " ", s)
    bg = set()
    tg = set()
    for run in s.split():
        if len(run) >= 2:
            for i in range(len(run) - 1):
                bg.add(run[i:i + 2])
        if len(run) >= 3:
            for i in range(len(run) - 2):
                tg.add(run[i:i + 3])
    return {"bg": bg, "tg": tg}


def _terms_close(a: Dict[str, set], b: Dict[str, set]) -> bool:
    """上下文近似：claim 的 bigram 与候选原文的 bigram/trigram 有足够重叠。"""
    ab = a.get("bg") or set()
    bb = b.get("bg") or set()
    if not ab:
        return True
    shared = ab & bb
    if not shared:
        return False
    # 中文同义改写很常见（「首月」→「首月销售额」）。只要有一个实词 bigram
    # 对上，就认为语境相关；完全对不上才判成「同值不同语境」。
    return bool(shared) or bool((a.get("tg") or set()) & (b.get("tg") or set()))


def _token_compatible(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """a 是待核对 token，b 是账本 token。b 的范围可以比 a 更宽松（有 +）。"""
    if a.get("plus") and not b.get("plus"):
        return False
    ak = a.get("kind")
    bk = b.get("kind")
    av = str(a.get("value"))
    bv = str(b.get("value"))
    if ak == "date":
        return bk == "date" and av == bv
    if ak == "year":
        if bk == "year":
            return av == bv
        if bk == "date":
            return str(b.get("year")) == av
        return False
    if ak == "monthnum":
        if bk == "monthnum":
            return av == bv
        if bk == "date":
            return str(b.get("month")) == av
        return False
    if bk == "date":
        return False
    if ak in ("date", "year", "monthnum"):
        return False
    return ak == bk and av == bv


_EVIDENCE_LIMIT = 5


def _unit_record(unit: Dict[str, Any]) -> Dict[str, Any]:
    f = unit["fact"]
    return {
        "fact_id": f.get("id") or "",
        "text": f.get("text") or "",
        "source_document": unit.get("document") or f.get("source_document") or "",
        "source_line": unit.get("line") if unit.get("line") is not None else f.get("source_line"),
        "source_section": unit.get("section") or f.get("source_section") or "",
        "original": unit.get("original") or f.get("original") or "",
        "line_text": unit.get("line_text") or "",
        "basis": unit.get("basis") or "",
        "resume_allowed": bool(unit.get("resume_allowed", True)),
    }


def _dedupe_evidence(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    for it in items:
        sig = (it.get("fact_id"), it.get("basis"), it.get("source_document"), it.get("source_line"))
        if sig in seen:
            continue
        seen.add(sig)
        out.append(it)
    return out


def _build_check_units(facts: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """把账本事实的来源行拆成证据单元（base=可用的底稿行、resume=在线简历行、blocked=底稿未确认）。"""
    valid: List[Dict[str, Any]] = []
    blocked: List[Dict[str, Any]] = []
    for f in facts:
        for src in f.get("sources") or []:
            doc_key = src.get("doc_key") or ""
            if doc_key not in ("facts", "resume"):
                continue
            confirmed = f.get("status") == "confirmed"
            source_usable = bool(src.get("usable", True))
            usable = source_usable or confirmed
            resume_allowed = bool(src.get("resume_allowed", True))
            if confirmed and not source_usable and f.get("category") in ("旧经历（未确认）", "未确认清单"):
                # 本人确认只写账本；旧经历区里的条目被确认后，可作为可写简历的依据。
                resume_allowed = True
            basis = "base" if doc_key == "facts" else "resume"
            unit = {
                "fact": f,
                "fact_id": f.get("id") or "",
                "text": f.get("text") or "",
                "document": src.get("document") or "",
                "line": src.get("line"),
                "section": src.get("section") or f.get("source_section") or "",
                "original": src.get("original") or f.get("original") or "",
                "basis": basis,
                "usable": usable,
                "resume_allowed": resume_allowed,
            }
            tokens = _extract_tokens(unit["text"])
            latin = _extract_latin(unit["text"], tokens)
            unit["tokens"] = tokens
            unit["latin_keys"] = {x["key"] for x in latin}
            unit["org_keys"] = {o["key"] for o in _extract_orgs(unit["text"])}
            unit["phrase_terms"] = _phrase_terms(unit["text"], tokens, latin)
            context_text = (unit["text"] + "\n" + (unit.get("section") or ""))
            ctx_tokens = _extract_tokens(context_text)
            ctx_latin = _extract_latin(context_text, ctx_tokens)
            unit["context_terms"] = _phrase_terms(context_text, ctx_tokens, ctx_latin)
            if basis == "base" and not usable:
                blocked.append(unit)
            else:
                valid.append(unit)
    return valid, blocked


def _match_token(token: Dict[str, Any], units: List[Dict[str, Any]], claim_terms: Dict[str, set]
                 ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """返回 (上下文对得上的证据单元, 同值但上下文对不上的单元)。"""
    matched: List[Dict[str, Any]] = []
    value_hits: List[Dict[str, Any]] = []
    for u in units:
        for ct in u.get("tokens") or []:
            if not _token_compatible(token, ct):
                continue
            if _terms_close(claim_terms, u.get("context_terms") or {"bg": set(), "tg": set()}):
                matched.append(u)
            else:
                value_hits.append(u)
            break
    return matched, value_hits


def _match_units_for_text(units: List[Dict[str, Any]], claim_norm: str, key: str, kind: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for u in units:
        if kind == "latin":
            if key in (u.get("latin_keys") or set()):
                out.append(u)
        else:
            if key in (u.get("org_keys") or set()):
                out.append(u)
                continue
            # 底稿可能只写公司简称 / 全称的一部分；按公司主体 key 做子串核对
            if key and key in _nfkc(u.get("text") or "").lower():
                out.append(u)
    return out


def _phrase_best(claim_terms: Dict[str, set], units: List[Dict[str, Any]]) -> Tuple[float, List[Dict[str, Any]]]:
    cbg = claim_terms.get("bg") or set()
    if not cbg:
        return 1.0, list(units[:2])
    best = 0.0
    hits: List[Dict[str, Any]] = []
    for u in units:
        ubg = (u.get("phrase_terms") or {}).get("bg") or set()
        cov = len(cbg & ubg) / float(len(cbg))
        if cov > best + 1e-9:
            best = cov
            hits = [u]
        elif abs(cov - best) < 1e-9 and cov > 0:
            hits.append(u)
    return best, hits


def _split_check_claims(text: str) -> List[Dict[str, Any]]:
    """将一段任意文本拆成待核对小句（保留输入行号和字符偏移）。"""
    out: List[Dict[str, Any]] = []
    offset = 0
    for line_no, raw in enumerate(text.splitlines(True), 1):
        line = raw.rstrip("\r\n")
        stripped = line.strip()
        content = stripped
        base = offset + line.find(content) if content else offset
        # 去掉 Markdown 标题 / 列表前缀，让核对对象是文字本身
        hm = _HEADING_RE.match(stripped)
        if hm:
            content = hm.group(2).strip()
            base = offset + line.find(content)
            if re.sub(r"[\s:：]+", "", content) in _SECTION_LABELS:
                offset += len(raw)
                continue
        else:
            lm = _LIST_PREFIX_RE.match(line)
            if lm:
                content = line[lm.end():]
                base = offset + lm.end()
        if not content:
            offset += len(raw)
            continue
        if not re.search(r"[0-9A-Za-z\u4e00-\u9fff]", content):
            offset += len(raw)
            continue
        for a, b in _split_claims(content):
            seg = content[a:b].strip()
            if not seg:
                continue
            out.append({
                "text": seg,
                "line": line_no,
                "char_start": base + a,
                "char_end": base + a + len(seg),
            })
        offset += len(raw)
    return out


def _evaluate_claim(claim_text: str, valid: List[Dict[str, Any]], blocked: List[Dict[str, Any]]) -> Dict[str, Any]:
    tokens = _extract_tokens(claim_text)
    latin = _extract_latin(claim_text, tokens)
    orgs = _extract_orgs(claim_text)
    terms = _phrase_terms(claim_text, tokens, latin)
    base_units = [u for u in valid if u["basis"] == "base"]
    resume_units = [u for u in valid if u["basis"] == "resume"]
    blocked_units = [u for u in blocked if u["basis"] == "base"]

    hard_items: List[Dict[str, Any]] = []
    evidence: List[Dict[str, Any]] = []
    soft_evidence: List[Dict[str, Any]] = []
    missing_labels: List[str] = []
    ambiguous_items: List[Dict[str, Any]] = []
    resume_only_labels: List[str] = []
    base_labels: List[str] = []
    warning_resume_not_allowed = False

    def add_hard(item: Dict[str, Any], base_m: List[Dict[str, Any]], base_hits: List[Dict[str, Any]],
                 resume_m: List[Dict[str, Any]], blocked_m: List[Dict[str, Any]]) -> None:
        nonlocal warning_resume_not_allowed
        label = item["label"]
        if base_m:
            level = "base"
            level_label = "事实底稿"
            for u in base_m:
                rec = _unit_record(u)
                rec["match"] = label
                evidence.append(rec)
                if not rec.get("resume_allowed"):
                    warning_resume_not_allowed = True
            base_labels.append(label)
        elif resume_m:
            level = "resume"
            level_label = "仅当前在线简历"
            resume_only_labels.append(label)
            for u in resume_m:
                rec = _unit_record(u)
                rec["match"] = label
                evidence.append(rec)
        elif blocked_m:
            level = "ambiguous"
            level_label = "只在底稿未确认/禁写区出现"
            ambiguous_items.append({"label": label, "reason": "只在事实底稿被标为未确认/禁写的区域出现，不能当依据。"})
            for u in blocked_m[:2]:
                rec = _unit_record(u)
                rec["match"] = label
                rec["blocked"] = True
                soft_evidence.append(rec)
        else:
            level = "missing"
            level_label = "账本未找到"
            missing_labels.append(label)
        if level == "ambiguous" and (base_hits or resume_m):
            # 有同值但上下文不符的证据也要给用户看，但不计为支持。
            for u in (base_hits or resume_m)[:2]:
                rec = _unit_record(u)
                rec["match"] = label
                rec["context_mismatch"] = True
                soft_evidence.append(rec)
        hard_items.append({
            "label": label,
            "level": level,
            "level_label": level_label,
        })

    for tok in tokens:
        label = _explain_token(tok)
        bm, bh = _match_token(tok, base_units, terms)
        rm, rh = _match_token(tok, resume_units, terms)
        bkm, _ = _match_token(tok, blocked_units, terms)
        if not bm and not rm and (bh or rh or bkm):
            # 上下文不符：显式标成待核对，不说「没找到」
            if bkm:
                add_hard({"label": label}, [], [], [], bkm)
            elif bh or rh:
                ambiguous_items.append({
                    "label": label,
                    "reason": "账本里有同值数字，但上下文对不上；可能不是同一个口径。",
                })
                hard_items.append({"label": label, "level": "ambiguous", "level_label": "同值但上下文不符"})
                for u in (bh or rh)[:2]:
                    rec = _unit_record(u)
                    rec["match"] = label
                    rec["context_mismatch"] = True
                    soft_evidence.append(rec)
            else:
                add_hard({"label": label}, bm, bh, rm, bkm)
        else:
            add_hard({"label": label}, bm, bh, rm, bkm)

    for lt in latin:
        label = "专名 " + lt["raw"]
        bm = _match_units_for_text(base_units, "", lt["key"], "latin")
        rm = _match_units_for_text(resume_units, "", lt["key"], "latin")
        bkm = _match_units_for_text(blocked_units, "", lt["key"], "latin")
        add_hard({"label": label}, bm, [], rm, bkm)

    for org in orgs:
        label = "公司/学校 " + org["raw"]
        bm = _match_units_for_text(base_units, "", org["key"], "org")
        rm = _match_units_for_text(resume_units, "", org["key"], "org")
        bkm = _match_units_for_text(blocked_units, "", org["key"], "org")
        add_hard({"label": label}, bm, [], rm, bkm)

    evidence = _dedupe_evidence(evidence)
    soft_evidence = _dedupe_evidence(soft_evidence)
    cov_base, hit_base = _phrase_best(terms, base_units)
    cov_resume, hit_resume = _phrase_best(terms, resume_units)
    has_phrase = bool(terms.get("bg"))
    phrase_ok_base = (not has_phrase) or cov_base >= 0.6
    phrase_ok_resume = (not has_phrase) or cov_resume >= 0.6

    if missing_labels:
        status = "unsupported"
        reason = "事实底稿和当前在线简历里都没找到：%s。这不代表造假，只是本地账本没有依据；请本人补充或改掉。" % "、".join(missing_labels[:6])
        if len(missing_labels) > 6:
            reason += " 等 %d 项。" % len(missing_labels)
    elif ambiguous_items:
        status = "unverified"
        reason = "无法判断：" + "；".join(x["reason"] for x in ambiguous_items[:3])
        if len(ambiguous_items) > 3:
            reason += " 另有 %d 项同值但上下文不符。" % (len(ambiguous_items) - 3)
    elif resume_only_labels:
        status = "resume_only"
        reason = "事实底稿未找到依据；只在当前在线简历里找到：%s。请本人确认后补进事实底稿。" % "、".join(resume_only_labels[:6])
        if len(resume_only_labels) > 6:
            reason += " 等 %d 项。" % len(resume_only_labels)
        if not phrase_ok_resume:
            reason += " 其余措辞也未在当前简历找到近似原文。"
    elif hard_items:
        if phrase_ok_base:
            status = "supported"
            reason = "在事实底稿找到依据（数字/时间/专名与原文上下文一致）。"
        else:
            status = "partial"
            reason = "数字/时间/专名在事实底稿有依据，但其余职责措辞没有找到近似原文，请本人再核对措辞。"
    else:
        if phrase_ok_base and has_phrase:
            status = "supported"
            reason = "这句没有数字，按字面关键词在事实底稿找到近似原文（%d%% 片段相符）。" % round(cov_base * 100)
        elif phrase_ok_resume and has_phrase:
            status = "resume_only"
            reason = "事实底稿没找到近似原文；只在当前在线简历找到（%d%% 片段相符）。" % round(cov_resume * 100)
        else:
            status = "unverified"
            reason = "没有可核对的数字/时间/专名，本地关键词也无法判断这句是否有依据；请本人核对。"

    if status == "supported" and not hard_items and has_phrase:
        # 关键词支持的证据
        for u in hit_base[:3]:
            if cov_base >= 0.6:
                rec = _unit_record(u)
                rec["match"] = "措辞近似（%d%%）" % round(cov_base * 100)
                evidence.append(rec)
    if status == "resume_only" and not hard_items and has_phrase:
        for u in hit_resume[:3]:
            if cov_resume >= 0.6:
                rec = _unit_record(u)
                rec["match"] = "措辞近似（%d%%）" % round(cov_resume * 100)
                evidence.append(rec)
    evidence = _dedupe_evidence(evidence)[:_EVIDENCE_LIMIT]
    soft_evidence = _dedupe_evidence(soft_evidence)[:3]

    warnings: List[str] = []
    if warning_resume_not_allowed:
        warnings.append("依据在事实底稿里被标注为「不写进简历」或「业务判断（面试口径）」，请勿直接写进简历。")
    return {
        "text": claim_text,
        "status": status,
        "reason": reason,
        "evidence": evidence,
        "soft_evidence": soft_evidence,
        "hard_items": hard_items,
        "warnings": warnings,
        "phrase_coverage_base": round(cov_base, 2),
        "phrase_coverage_resume": round(cov_resume, 2),
        "has_phrase": has_phrase,
    }


def _store_check(ledger: Dict[str, Any], job_id: str, result: Dict[str, Any]) -> None:
    checks = ledger.get("checks")
    if not isinstance(checks, dict):
        checks = {}
    compact = {
        "job_id": str(job_id),
        "checked_at": result.get("checked_at") or "",
        "counts": result.get("summary") or {},
        "status": "attention" if (result.get("unsupported") or result.get("unverified") or result.get("resume_only")) else "clear",
        "unsupported": [c.get("text") for c in result.get("unsupported") or []][:20],
        "unverified": [c.get("text") for c in result.get("unverified") or []][:20],
        "resume_only": [c.get("text") for c in result.get("resume_only") or []][:20],
        "partial": [c.get("text") for c in result.get("partial") or []][:20],
    }
    checks[str(job_id)] = compact
    ledger["checks"] = checks
    ledger["updated_at"] = _now()
    _write_json_atomic(LEDGER_PATH, ledger)


def check_text(
    text: Optional[str] = None,
    job_id: Optional[str] = None,
    record: bool = False,
    auto_sync: bool = True,
) -> Dict[str, Any]:
    """检查一段文本对账本依据。

    text 为空时用当前在线简历正文；auto_sync 会在账本不存在或源文档变化时
    先做一次幂等同步（保留本人确认和备注）。record + job_id 可把核对摘要
    写回账本的 checks（只写账本，不改岗位库/简历）。
    """
    if text is None:
        text = current_resume_text()
    if not isinstance(text, str):
        raise FactLedgerError("要核对的文本必须是文字。")
    if not text.strip():
        raise FactLedgerError("没有可核对的文本：当前还没有设置在线简历，或输入为空。")
    if len(text) > MAX_TEXT_CHARS:
        raise FactLedgerError("要核对的文本太长（最多 %d 字）。" % MAX_TEXT_CHARS)

    if auto_sync:
        sync_ledger()
    ledger = _read_ledger()
    if ledger is None:
        raise FactLedgerError("事实账本还没有同步过，请先点「一键同步」。")
    facts = ledger.get("facts") if isinstance(ledger.get("facts"), list) else []
    valid, blocked = _build_check_units(facts)
    claims = []
    for i, c in enumerate(_split_check_claims(text), 1):
        ev = _evaluate_claim(c["text"], valid, blocked)
        ev["index"] = i
        ev["line"] = c["line"]
        ev["char_start"] = c["char_start"]
        ev["char_end"] = c["char_end"]
        claims.append(ev)
    buckets: Dict[str, List[Dict[str, Any]]] = {
        "supported": [], "partial": [], "resume_only": [], "unverified": [], "unsupported": [],
    }
    for c in claims:
        buckets.setdefault(c["status"], []).append(c)
    summary = {k: len(v) for k, v in buckets.items()}
    summary["total"] = len(claims)
    result: Dict[str, Any] = {
        "ok": True,
        "engine": "local_literal_number_check",
        "note": "本地字面/数字比对，不是语义证明。未找到 ≠ 造假；请本人核对。",
        "checked_at": _now(),
        "text_chars": len(text),
        "text_sha256": _sha256(text),
        "source_fingerprints": {s.get("key"): s.get("sha256") for s in ledger.get("sources") or [] if isinstance(s, dict)},
        "ledger_updated_at": ledger.get("updated_at") or "",
        "claims": claims,
        "summary": summary,
        "supported": buckets["supported"],
        "partial": buckets["partial"],
        "resume_only": buckets["resume_only"],
        "unverified": buckets["unverified"],
        "unsupported": buckets["unsupported"],
    }
    if job_id and record:
        _store_check(ledger, str(job_id), result)
        result["recorded_job_id"] = str(job_id)
    return result


def check_resume(job_id: Optional[str] = None, record: bool = False) -> Dict[str, Any]:
    """用当前在线简历对账。"""
    text = current_resume_text()
    if not text.strip():
        raise FactLedgerError("还没有当前在线简历，先到「简历库」上传并设为当前。")
    result = check_text(text, job_id=job_id, record=record, auto_sync=True)
    result["resume_sha256"] = _sha256(text)
    return result


__all__ = [
    "FactLedgerError",
    "LEDGER_PATH",
    "sync_ledger",
    "ledger_state",
    "confirm_fact",
    "check_text",
    "check_resume",
    "current_resume_text",
]
