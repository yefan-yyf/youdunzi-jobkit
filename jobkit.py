#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""求职工作台 JobKit — 本地 JD 采集 / 岗位库 / 投递追踪。

只依赖 Python 3.9+ 标准库。数据全部留在 ./data/ 内，不上传。
主要命令：
    python3 jobkit.py serve [--open]     启动本地工作台（默认 127.0.0.1:8765）
    python3 jobkit.py add --url URL      抓一个岗位链接 / 官网 JD 进库
    python3 jobkit.py scan [--add]       扫描 profile/sources.json 里的招聘列表页
    python3 jobkit.py list               列出岗位
    python3 jobkit.py show <id>          看岗位详情
    python3 jobkit.py update <id> ...    更新状态 / 评分 / 结论
    python3 jobkit.py import-resume FILE 导入主简历（.docx/.pdf/.md/.txt）
    python3 jobkit.py render <id> [--pdf] 把定制简历 md 渲染成 HTML / PDF
"""
from __future__ import annotations

import argparse
import base64
import csv
import datetime as dt
import functools
import html as html_lib
import io
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from collections import defaultdict
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import jobkit_browser as jb
import jobkit_ai as ja
import jobkit_screen as jscr
import jobkit_resume_io as jrio
import jobkit_search as jss
import jobkit_search_run as jsr
import jobkit_search_nl as jsnl
import jobkit_fulljd as jfd
import jobkit_resume_lib as jrl
import jobkit_onboarding as jonb
import jobkit_evidence as jev
import jobkit_resume_review as jrv
import jobkit_ops as jops
import jobkit_crm as jcrm
import jobkit_platforms as jpl
import jobkit_fact_ledger as jfacts
import jobkit_trash as jtrash
import jobkit_almanac as jal
import jobkit_oracle as jor
import jobkit_update as jup

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
JOBS = DATA / "jobs"
REPORTS = DATA / "reports"
RESUMES = DATA / "resumes"
GREETINGS = DATA / "greetings"
INTERVIEW = DATA / "interview"
SEARCH_DIR = DATA / "search"
UI = BASE / "ui"
PROFILE = BASE / "profile"
TOKEN_FILE = DATA / ".capture_token"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
STORY_FILE = PROFILE / "stories.json"

STATUSES = ["待评估", "已评估", "已投递", "已回复", "面试中", "已拒", "Offer", "不投"]
VERDICTS = ["强烈推荐", "推荐", "可尝试", "机会小", "不建议"]
DEFAULT_CONFIG = {
    # 这些都是“用户画像”，不是产品默认值：具体城市 / 薪资 / 关键词只放在
    # profile/config.json（属于个人数据，开源时不会带上）。其它人首次使用
    # 时从空规则开始，按自己的方向填写。
    "app_name": "油墩子求职工作台",
    "city_include": [],
    "district_include": [],
    "district_exclude": [],
    "salary_floor_k": 0,
    "exclude_title_keywords": [],
    "company_blacklist": [],
    "exclude_keywords": [],
    "must_include_keywords": [],
    "max_post_age_days": 0,
    "bonus_keywords": [],
    "scan_keywords": [],
    # 大范围找岗（/search）：这些只是用户偏好，首次使用从空值开始。
    "search_queries": [],
    "experience_include": [],
    "degree_include": [],
    "industry_include": [],
    "scale_include": [],
    "stage_include": [],
    "welfare_include": [],
    "welfare_exclude": [],
    "search_pages": 3,
    "skip_seen": True,
    "browser_port": 9223,
}
KIND_DIR = {"report": REPORTS, "resume": RESUMES, "greeting": GREETINGS, "interview": INTERVIEW}
ARTIFACT_KINDS = tuple(KIND_DIR)
STATUS_LEVEL = {"已评估": 1, "已投递": 2, "已回复": 3, "面试中": 4, "Offer": 5}

# SEC-01：回环访问准入。浏览器访问 127.0.0.1:非 80 端口时 Host 必带端口，
# 因此除默认 80 外，Host 的端口必须与实际监听端口一致（防 DNS rebinding）。
LOCAL_ACCESS_HOSTNAMES = ("127.0.0.1", "localhost", "::1")

# SEC-09：读取请求体 / 整个请求的时限与并发上限。只影响本机服务，不改变协议。
REQUEST_READ_TIMEOUT = 30.0
MAX_CONCURRENT_REQUESTS = 32
_REQUEST_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_REQUESTS)


class RequestBodyError(ValueError):
    """请求体边界错误（统一 400）；子类 PayloadTooLarge 由路由返回 413。"""


class PayloadTooLarge(RequestBodyError):
    def __init__(self, message="请求太大", length=None):
        super().__init__(message)
        self.length = length


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def ensure_dirs() -> None:
    for d in (DATA, JOBS, REPORTS, RESUMES, GREETINGS, INTERVIEW, SEARCH_DIR, UI, PROFILE):
        d.mkdir(parents=True, exist_ok=True)


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def get_token() -> str:
    ensure_dirs()
    t = ""
    if TOKEN_FILE.exists():
        try:
            t = TOKEN_FILE.read_text(encoding="utf-8").strip()
        except Exception:
            t = ""
    if len(t) < 16:
        t = secrets.token_urlsafe(24)
        TOKEN_FILE.write_text(t, encoding="utf-8")
        try:
            os.chmod(TOKEN_FILE, 0o600)
        except Exception:
            pass
    return t


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    got = read_json(PROFILE / "config.json", {})
    if isinstance(got, dict):
        for k, v in got.items():
            if k not in ("_comment",):
                cfg[k] = v
    return cfg


def normalize_url(url: str) -> str:
    # 与回收站 URL 冲突检测共用同一口径（jobkit_trash.normalize_url）。
    return jtrash.normalize_url(url)


def clean_text(s: str) -> str:
    s = (s or "").replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def safe_id(jid: str) -> bool:
    return jtrash.safe_job_id(jid)


def trash_dir() -> Path:
    """回收站根目录（跟随 DATA，测试 patch DATA 时自动隔离）。"""
    return DATA / "trash"


def _jobs_locked(fn):
    """岗位主文件 / 回收站状态的读改写统一走同一把 RLock（可重入）。

    只包本地文件临界区：网络抓取、AI 流、浏览器操作都在锁外；锁内不抛出去
    做 I/O 等待。依赖旧对象的长任务在落库时 save_job 会二次校验回收状态。
    """
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with jtrash.LOCK:
            return fn(*args, **kwargs)
    return wrapper


def new_id() -> str:
    return dt.datetime.now().strftime("%y%m%d-%H%M%S") + "-" + secrets.token_hex(2)


def job_path(jid: str) -> Path:
    return JOBS / f"{jid}.json"


@_jobs_locked
def load_job(jid: str) -> dict:
    if not safe_id(jid):
        raise KeyError("bad job id")
    try:
        p = jtrash._safe_file(JOBS, jid, "岗位")
    except jtrash.TrashError as exc:
        raise KeyError(str(exc))
    if not p.exists():
        if jtrash.is_trashed(trash_dir(), jid):
            raise jtrash.JobTrashedError(f"岗位 {jid} 在回收站里，不能读取或修改；请先恢复")
        raise KeyError(f"找不到岗位 {jid}")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        raise KeyError(f"岗位文件损坏，无法读取 {jid}")


@_jobs_locked
def save_job(job: dict) -> None:
    jid = str(job.get("id") or "")
    if not safe_id(jid):
        raise ValueError("岗位 id 不合法")
    # 二次校验：只有回收站里有而正常列表里没有时，才禁止写入。
    # 正在跑的 AI / 采集 / 普通更新拿着过期对象回来，也不能把岗位重建回 data/jobs。
    if not job_path(jid).exists() and jtrash.is_trashed(trash_dir(), jid):
        raise jtrash.JobTrashedError(
            f"岗位 {jid} 在回收站里；不会用过期对象重建，请先恢复后再操作")
    write_json(job_path(jid), job)


@_jobs_locked
def list_jobs() -> list:
    ensure_dirs()
    out = []
    for p in sorted(JOBS.glob("*.json")):
        if p.is_symlink():
            continue
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            continue
    out.sort(key=lambda j: j.get("updated_at") or j.get("created_at") or "", reverse=True)
    return out


def add_event(job: dict, text: str) -> None:
    job.setdefault("events", []).append({"at": now_iso(), "text": text})
    job["updated_at"] = now_iso()


def read_artifact(jid: str, kind: str) -> str:
    p = KIND_DIR[kind] / f"{jid}.md"
    try:
        return p.read_text(encoding="utf-8") if p.exists() else ""
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Markdown → HTML（够用就好，避免引入第三方依赖）
# ---------------------------------------------------------------------------

def md_inline(s: str) -> str:
    s = html_lib.escape(s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<em>\1</em>", s)

    def _link(m):
        label, url = m.group(1), m.group(2)
        if not url.startswith(("http://", "https://")):
            return label
        return f'<a href="{html_lib.escape(url, quote=True)}" target="_blank" rel="noopener">{label}</a>'

    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", _link, s)


def md_to_html(md: str) -> str:
    md = md or ""
    lines = md.splitlines()
    out = []
    para = []

    def flush_para():
        if para:
            out.append("<p>" + "<br>".join(md_inline(x) for x in para) + "</p>")
            para.clear()

    i, n = 0, len(lines)
    while i < n:
        s = lines[i].strip()
        if not s:
            flush_para()
            i += 1
            continue
        if s.startswith("```"):
            flush_para()
            i += 1
            buf = []
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1
            out.append("<pre><code>" + html_lib.escape("\n".join(buf)) + "</code></pre>")
            continue
        if s.startswith("|") and i + 1 < n and re.match(r"^\|?[\s:|\-]+\|?$", lines[i + 1].strip()):
            flush_para()
            rows = []
            while i < n and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                rows.append(cells)
                i += 1
            out.append('<div class="table-wrap"><table>')
            for ri, cells in enumerate(rows):
                if all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells):
                    continue
                tag = "th" if ri == 0 else "td"
                out.append("<tr>" + "".join(f"<{tag}>{md_inline(c)}</{tag}>" for c in cells) + "</tr>")
            out.append("</table></div>")
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", s)
        if m:
            flush_para()
            lvl = len(m.group(1))
            out.append(f"<h{lvl}>{md_inline(m.group(2))}</h{lvl}>")
            i += 1
            continue
        if s in ("---", "***", "___"):
            flush_para()
            out.append("<hr>")
            i += 1
            continue
        if s.startswith(">"):
            flush_para()
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append("<blockquote><p>" + "<br>".join(md_inline(b) for b in buf) + "</p></blockquote>")
            continue
        mb = re.match(r"^[-*•]\s+(.*)$", s)
        mn = re.match(r"^\d+[.)、]\s+(.*)$", s)
        if mb or mn:
            flush_para()
            kind = "ul" if mb else "ol"
            pat = r"^[-*•]\s+(.*)$" if mb else r"^\d+[.)、]\s+(.*)$"
            items = []
            while i < n:
                t = lines[i].strip()
                mm = re.match(pat, t)
                if not mm:
                    break
                items.append(mm.group(1))
                i += 1
            out.append(f"<{kind}>" + "".join(f"<li>{md_inline(x)}</li>" for x in items) + f"</{kind}>")
            continue
        para.append(s)
        i += 1
    flush_para()
    return "\n".join(out)


# ---------------------------------------------------------------------------
# 网页抓取（urllib + 本机 Chrome 无头渲染）
# ---------------------------------------------------------------------------

class _TextParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "head", "iframe"}
    BLOCK = {"p", "div", "section", "article", "main", "header", "footer", "li", "tr", "table",
             "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "br", "hr", "title"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag in ("br", "hr"):
            self.parts.append("\n")
        elif tag in self.BLOCK and not self.skip:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        if tag in ("br", "hr"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip > 0:
            self.skip -= 1
        if tag in self.BLOCK and not self.skip:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.skip == 0:
            self.parts.append(data)

    def text(self) -> str:
        raw = "".join(self.parts)
        lines = []
        for ln in raw.split("\n"):
            ln = re.sub(r"[ \t\u00a0]+", " ", ln).strip()
            if ln:
                lines.append(ln)
        return clean_text("\n".join(lines))


def html_to_text(doc: str) -> str:
    p = _TextParser()
    try:
        p.feed(doc or "")
        return p.text()
    except Exception:
        return clean_text(re.sub(r"<[^>]+>", " ", doc or ""))


class _LinkParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors = []
        self._cur = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._cur = [dict(attrs).get("href") or "", []]

    def handle_data(self, data):
        if self._cur is not None:
            self._cur[1].append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._cur is not None:
            href, buf = self._cur
            self._cur = None
            if href:
                self.anchors.append((" ".join("".join(buf).split()), href))


def extract_links(doc: str, base_url: str) -> list:
    p = _LinkParser()
    try:
        p.feed(doc or "")
    except Exception:
        pass
    out, seen = [], set()
    for text, href in p.anchors:
        href = href.strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "javascript:void")):
            continue
        full = urllib.parse.urljoin(base_url, href)
        if not full.startswith(("http://", "https://")):
            continue
        full = full.split("#", 1)[0]
        key = normalize_url(full)
        if key in seen:
            continue
        seen.add(key)
        out.append((text, full))
    return out


def _decode_body(raw: bytes, content_type: str) -> str:
    enc = "utf-8"
    m = re.search(r"charset=([\w\-]+)", content_type or "", re.I)
    if m:
        enc = m.group(1)
    else:
        m2 = re.search(rb"charset=[\"']?([\w\-]+)", raw[:3000], re.I)
        if m2:
            enc = m2.group(1).decode("ascii", "ignore")
    try:
        return raw.decode(enc, "replace")
    except Exception:
        return raw.decode("utf-8", "replace")


def http_get(url: str, timeout: int = 20):
    """返回 (html, content_type, final_url)"""
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Encoding": "identity",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(6_000_000)
        ct = r.headers.get("Content-Type", "")
        final = r.geturl()
    return _decode_body(raw, ct), ct, final


def chrome_dump(url: str, timeout: int = 50) -> str:
    if not Path(CHROME).exists():
        raise RuntimeError("没有找到 Google Chrome")
    prof = tempfile.mkdtemp(prefix="jobkit-chrome-")
    try:
        cmd = [CHROME, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run",
               "--disable-crash-reporter", "--disable-extensions", "--hide-scrollbars",
               f"--user-data-dir={prof}", "--virtual-time-budget=7000", "--dump-dom", url]
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return r.stdout.decode("utf-8", "replace")
    finally:
        shutil.rmtree(prof, ignore_errors=True)


def _title_from_html(doc: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", doc or "", re.I | re.S)
    if not m:
        return ""
    return " ".join(html_lib.unescape(m.group(1)).split())


def clean_doc_title(t: str) -> str:
    t = (t or "").strip()
    t = re.sub(r"\s*[-–—|｜·]\s*(BOSS直聘|猎聘|智联招聘|智联|前程无忧|51job|拉勾|LinkedIn|猎聘网).*$", "", t, flags=re.I)
    t = re.sub(r"[「」『』]", "", t)
    t = re.sub(r"招聘$", "", t).strip()
    return t or "未命名岗位"


JOBISH = ("岗位职责", "任职要求", "职位描述", "工作职责", "岗位要求", "招聘", "职位要求", "任职资格")


def fetch_page(url: str) -> dict:
    """抓取一个公开网页，返回 {html,text,title,url}。优先 urllib，内容不像正文时用 Chrome 渲染。"""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("链接必须以 http:// 或 https:// 开头")
    errs = []
    html_doc, text, title = "", "", ""
    try:
        html_doc, ct, final = http_get(url)
        text = html_to_text(html_doc)
        title = _title_from_html(html_doc)
        url = final
    except Exception as e:  # noqa: BLE001
        errs.append(str(e))
    looks_thin = len(text) < 600 or not any(k in text for k in JOBISH)
    if looks_thin and Path(CHROME).exists():
        try:
            dom = chrome_dump(url)
            t2 = html_to_text(dom)
            if len(t2) > len(text) * 0.9 or (not text):
                html_doc, text = dom, t2
                title = title or _title_from_html(dom)
                # Chrome 的 DOM 里通常也有 title；优先用它只为兜底
        except Exception as e:  # noqa: BLE001
            errs.append(str(e))
    if not text.strip():
        raise RuntimeError("抓不到正文（可能需要登录或被网站拦截）：" + "; ".join(errs)[:200])
    return {"html": html_doc, "text": text, "title": title, "url": url}


# ---------------------------------------------------------------------------
# 岗位库
# ---------------------------------------------------------------------------

def derive_source(url: str) -> str:
    host = urllib.parse.urlparse(url or "").netloc.lower()
    rules = [("zhipin.com", "BOSS直聘"), ("liepin.com", "猎聘"), ("zhaopin.com", "智联招聘"),
             ("51job.com", "前程无忧"), ("lagou.com", "拉勾"), ("linkedin.com", "LinkedIn")]
    for dom, name in rules:
        if dom in host:
            return name
    return host or "手动录入"


def _cfg_list(v) -> list:
    """把配置里的关键词统一成去空白的字符串列表。"""
    if isinstance(v, str):
        return [x.strip() for x in re.split(r"[\n,，、]+", v) if x.strip()]
    return [str(x).strip() for x in (v or []) if str(x).strip()]


SEARCH_PREF_KEYS = [
    "search_queries", "city_include", "district_include", "district_exclude",
    "salary_floor_k", "experience_include", "degree_include", "industry_include",
    "scale_include", "stage_include", "welfare_include", "welfare_exclude",
    "exclude_title_keywords", "company_blacklist", "exclude_keywords",
    "max_post_age_days", "search_pages", "skip_seen",
]


def search_prefs() -> dict:
    """读取 /search 页面要用的条件（同时兼容 config.json 里旧的粗筛键）。"""
    cfg = load_config()
    out = {k: _cfg_list(cfg.get(k)) for k in SEARCH_PREF_KEYS
           if k not in ("salary_floor_k", "max_post_age_days", "search_pages", "skip_seen")}
    try:
        out["salary_floor_k"] = max(0, int(cfg.get("salary_floor_k") or 0))
    except Exception:
        out["salary_floor_k"] = 0
    try:
        out["max_post_age_days"] = max(0, int(cfg.get("max_post_age_days") or 0))
    except Exception:
        out["max_post_age_days"] = 0
    try:
        out["search_pages"] = max(1, min(20, int(cfg.get("search_pages") or 3)))
    except Exception:
        out["search_pages"] = 3
    v = cfg.get("skip_seen", True)
    out["skip_seen"] = v if isinstance(v, bool) else str(v).lower() not in ("0", "false", "no", "off")
    out["search_queries"] = out["search_queries"][:3] if len(out["search_queries"]) > 3 else out["search_queries"]
    return out


def save_search_prefs(patch: dict) -> dict:
    """保存 /search 的条件到 profile/config.json，只改白名单键。"""
    if not isinstance(patch, dict):
        raise ValueError("条件格式不对")
    cur = read_json(PROFILE / "config.json", {})
    if not isinstance(cur, dict):
        cur = {}
    for k in SEARCH_PREF_KEYS:
        if k not in patch:
            continue
        v = patch[k]
        if k in ("salary_floor_k", "max_post_age_days"):
            try:
                cur[k] = max(0, int(float(v or 0)))
            except Exception:
                raise ValueError("薪资 / 时间条件必须是数字")
        elif k == "search_pages":
            try:
                cur[k] = max(1, min(20, int(float(v or 3))))
            except Exception:
                raise ValueError("抓取页数必须是 1–20 的整数")
        elif k == "skip_seen":
            cur[k] = bool(v)
        else:
            vals = _cfg_list(v)
            if k == "search_queries":
                vals = vals[:3]
            cur[k] = vals[:80]
    write_json(PROFILE / "config.json", cur)
    return search_prefs()


def parse_date(s: str) -> str:
    """宽松识别 2026-12-22 / 2026/12/22 / 2026年12月22日 → ISO 日期；失败返回空。"""
    m = re.search(r"(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})", str(s or ""))
    if not m:
        return ""
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return ""


def guess_posted_at(text: str) -> str:
    """只认招聘页上明确写出来的发布/更新日期；认不到就留空，不猜。"""
    t = text or ""
    m = re.search(
        r"(?:发布时间|发布于|发布日期|更新于|更新时间)\s*[：:]?\s*"
        r"(20\d{2}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}日?)", t)
    if not m:
        m = re.search(
            r"(20\d{2}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}日?)\s*(?:发布|更新)", t)
    return parse_date(m.group(1)) if m else ""


def city_from_location(loc: str) -> str:
    s = (loc or "").strip()
    if not s:
        return ""
    m = re.match(r"^([\u4e00-\u9fff]{2,3}?)市", s)
    if m:
        return m.group(1)
    return re.split(r"[·•・，,/|｜\-\s]+", s)[0].replace("市", "").strip()


def screen_job(job: dict, cfg: dict = None, today: dt.date = None) -> dict:
    """按 profile/config.json 的规则做粗筛。

    返回 decision：
      exclude = 规则排除（可在详情页手动放行 rule_override）
      review  = 信息不全，值得看一眼但不替你下结论
      pass    = 粗筛通过
    所有规则都只是“粗筛”，最终值不值得投仍看评估报告。
    """
    cfg = cfg if isinstance(cfg, dict) else load_config()
    reasons, warnings, hits = [], [], []
    title = job.get("title") or ""
    company = job.get("company") or ""
    loc = job.get("location") or ""
    salary = job.get("salary") or ""
    jd = job.get("jd") or ""
    title_l = title.lower()
    hay = (title + "\n" + jd).lower()

    cities = _cfg_list(cfg.get("city_include"))
    if cities:
        if any(c in loc for c in cities):
            pass
        elif loc:
            reasons.append(f"城市：地点「{loc}」不在目标城市（{' / '.join(cities)}）")
        else:
            mentioned = [c for c in cities if c in (title + "\n" + jd[:3000])]
            if mentioned:
                warnings.append(f"城市：地点没填，正文提到「{'、'.join(mentioned)}」，请确认")
            else:
                warnings.append(f"城市：没识别到目标城市（{' / '.join(cities)}），请确认")

    dinc = _cfg_list(cfg.get("district_include"))
    if dinc and not any(d in loc for d in dinc):
        if loc and any(c in loc for c in cities):
            warnings.append(f"区县：地点「{loc}」没确认在目标区（{' / '.join(dinc)}）里")
        elif not loc:
            warnings.append(f"区县：地点没填，无法确认是否在目标区（{' / '.join(dinc)}）")
    for d in _cfg_list(cfg.get("district_exclude")):
        if d and d in loc:
            reasons.append(f"区县：地点含排除区「{d}」")

    hit_ex = [w for w in _cfg_list(cfg.get("exclude_title_keywords")) if w.lower() in title_l]
    if hit_ex:
        reasons.append("标题含排除词：" + "、".join(hit_ex))
    for w in _cfg_list(cfg.get("company_blacklist")):
        if w.lower() in company.lower():
            reasons.append(f"公司在黑名单：「{w}」")
    hit_kw = [w for w in _cfg_list(cfg.get("exclude_keywords")) if w.lower() in hay]
    if hit_kw:
        reasons.append("JD / 标题含排除词：" + "、".join(hit_kw))
    miss = [w for w in _cfg_list(cfg.get("must_include_keywords")) if w.lower() not in hay]
    if miss:
        reasons.append("未包含必须关键词：" + "、".join(miss))

    rng = parse_salary(salary)
    try:
        floor = float(cfg.get("salary_floor_k") or 0)
    except (TypeError, ValueError):
        floor = 0.0
    if floor:
        if rng and rng[1] < floor:
            reasons.append(f"薪资：{salary} 的上限低于你设的底线 {floor:g}K")
        elif rng and rng[0] < floor:
            warnings.append(f"薪资：{salary} 的下限低于底线 {floor:g}K，上限达到，建议看构成")
        elif not rng:
            warnings.append("薪资：没填或识别不到范围，无法核对底线")

    max_age = 0
    try:
        max_age = int(cfg.get("max_post_age_days") or 0)
    except (TypeError, ValueError):
        max_age = 0
    if max_age:
        posted = parse_date(job.get("posted_at"))
        if posted:
            today = today or dt.date.today()
            age = (today - dt.date.fromisoformat(posted)).days
            if age > max_age:
                reasons.append(f"时间：发布 {posted} 距今 {age} 天，超过设定 {max_age} 天")
        else:
            warnings.append("时间：发布时间未知，未按时间规则粗筛")

    bonus = _cfg_list(cfg.get("bonus_keywords"))
    for k in bonus:
        if k.lower() in hay:
            hits.append(k)
    if len(jd) < 200:
        warnings.append("JD 正文很短，可能没抓全 — 建议编辑补充")
    elif bonus and not hits:
        warnings.append("JD 里没命中你设置的加分关键词，可能不是目标岗位或正文抓取不完整")

    override = bool(job.get("rule_override"))
    if reasons and not override:
        decision = "exclude"
    elif warnings:
        decision = "review"
    else:
        decision = "pass"
    return {
        "decision": decision,
        "reasons": reasons,
        "warnings": warnings,
        "hits": hits[:12],
        "override": override,
        "overridden": bool(override and reasons),
    }


def prefilter(job: dict) -> dict:
    s = screen_job(job)
    return {"warnings": s["reasons"] + s["warnings"], "hits": s["hits"],
            "decision": s["decision"], "overridden": s["overridden"]}


def parse_salary(s: str):
    t = (s or "").replace("K", "k").replace("千", "k").replace("万", "w").replace("W", "w")
    if not t:
        return None
    # 「1.5-2万」「15-25k」「15000-25000元」
    m = re.search(r"(\d+(?:\.\d+)?)\s*[-–—~至到]\s*(\d+(?:\.\d+)?)\s*(k|w)?", t)
    if not m:
        return None
    lo, hi = float(m.group(1)), float(m.group(2))
    unit = m.group(3)
    if unit == "w":
        lo, hi = lo * 10, hi * 10
    elif unit is None and hi > 200:  # 单位是元/月
        lo, hi = lo / 1000, hi / 1000
    elif unit is None and hi <= 100:
        pass  # 通常就是 k
    return (lo, hi)


def _norm_compact(s: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (s or "").lower())


def _shingles(text: str, k: int = 3) -> set:
    t = re.sub(r"[^\w\u4e00-\u9fff]+", "", (text or "").lower())
    if not t:
        return set()
    if len(t) <= k:
        return {t}
    return {t[i:i + k] for i in range(len(t) - k + 1)}


def jd_similarity(a: str, b: str) -> float:
    """中文字符 3-gram 的 Jaccard 相似度；只用来提示“疑似重复”，不删数据。"""
    A, B = _shingles((a or "")[:8000]), _shingles((b or "")[:8000])
    if not A or not B:
        return 0.0
    return len(A & B) / len(A | B)


def dedupe_map(jobs: list = None) -> dict:
    """返回 {id: [疑似重复的其它 id]}。

    判重条件：公司 + 标题 + 城市 相同，且 JD 的 3-gram Jaccard ≥ 0.55；
    另外规范化 URL 完全相同的也归为一组。只做提示，不自动合并或删除。
    """
    jobs = list(jobs) if jobs is not None else list_jobs()
    parent = {j["id"]: j["id"] for j in jobs}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    buckets = defaultdict(list)
    for j in jobs:
        comp = _norm_compact(j.get("company"))
        title = _norm_compact(j.get("title"))
        city = city_from_location(j.get("location"))
        if comp and title and city:
            buckets[(comp, title, city)].append(j)
    for items in buckets.values():
        if len(items) < 2:
            continue
        for i in range(len(items)):
            for k in range(i + 1, len(items)):
                if jd_similarity(items[i].get("jd") or "", items[k].get("jd") or "") >= 0.55:
                    union(items[i]["id"], items[k]["id"])
    url_buckets = defaultdict(list)
    for j in jobs:
        u = normalize_url(j.get("url") or "")
        if u:
            url_buckets[u].append(j)
    for items in url_buckets.values():
        for i in range(1, len(items)):
            union(items[0]["id"], items[i]["id"])

    groups = defaultdict(list)
    for j in jobs:
        groups[find(j["id"])].append(j["id"])
    out = {}
    for ids in groups.values():
        if len(ids) > 1:
            for jid in ids:
                out[jid] = [x for x in ids if x != jid]
    return out


def jd_quality(job: dict) -> dict:
    """给 JD 可靠度一个只基于文本的保守提示：缺正文 / 像只有标题 / 看起来有正文。

    不调用模型，不改变用户数据；只用于避免把只有标题的 JD 当成完整依据。
    """
    raw = re.sub(r"\s+", " ", str(job.get("jd") or "")).strip()
    url = str(job.get("url") or "")
    title = str(job.get("title") or "")
    if (jsr.is_boss_search_url(url) or title in ("职位搜索", "查看全部职位")
            or "人才招聘信息" in title):
        return {"level": "not_job", "chars": len(raw), "residual_chars": 0,
                "label": "这看起来是招聘首页 / 搜索页，不是岗位详情页"}
    if not raw:
        return {"level": "empty", "chars": 0, "residual_chars": 0, "label": "还没有 JD 正文"}
    residue = raw
    for value in sorted({str(job.get(k) or "").strip() for k in ("title", "company", "location", "salary")},
                        key=len, reverse=True):
        if value:
            residue = residue.replace(value, " ")
    residue = re.sub(r"[\s\W_]+", "", residue, flags=re.UNICODE)
    # 极短（如 63 字）或去掉标题/公司/地点/薪资后不到 30 个字，基本是卡片文字而非正文。
    if len(raw) < 120 or len(residue) < 30:
        return {"level": "thin", "chars": len(raw), "residual_chars": len(residue),
                "label": "JD 可能只有标题，先补全完整 JD 再判断"}
    return {"level": "ok", "chars": len(raw), "residual_chars": len(residue), "label": ""}


@_jobs_locked
def job_summary(job: dict, cfg: dict = None, dups: list = None) -> dict:
    jid = job.get("id", "")
    d = {k: v for k, v in job.items() if k not in ("jd", "events")}
    jd = job.get("jd") or ""
    d["jd_len"] = len(jd)
    d["jd_preview"] = re.sub(r"\s+", " ", jd)[:180]
    d["first_seen_at"] = job.get("first_seen_at") or job.get("created_at") or ""
    d["last_seen_at"] = job.get("last_seen_at") or job.get("updated_at") or ""
    d["posted_at"] = parse_date(job.get("posted_at"))
    d["screen"] = screen_job(job, cfg=cfg)
    d["jd_quality"] = jd_quality(job)
    d["dups"] = list(dups) if dups is not None else dedupe_map().get(jid, [])
    for kind in ARTIFACT_KINDS:
        d["has_" + kind] = bool(read_artifact(jid, kind))
    d["has_resume_pdf"] = (RESUMES / f"{jid}.pdf").exists()
    return d


@_jobs_locked
def job_summaries() -> list:
    """列表用的批量摘要：配置和疑似重复只计算一次。"""
    jobs = list_jobs()
    cfg = load_config()
    dmap = dedupe_map(jobs)
    return [job_summary(j, cfg=cfg, dups=dmap.get(j.get("id", ""), [])) for j in jobs]


def _artifact_flags(jid: str) -> dict:
    """移入回收站前记录四类关联产物是否已存在；只读取存在性，不移动/不删除任何产物。"""
    out = {}
    for kind in ARTIFACT_KINDS:
        try:
            out[kind] = bool((Path(KIND_DIR[kind]) / f"{jid}.md").exists())
        except Exception:
            out[kind] = False
    return out


def trash_job(jid: str) -> dict:
    """用户明确发起的「移入回收站」。关联产物保持原路径，岗位文件原子移到 data/trash。"""
    with jtrash.LOCK:
        flags = _artifact_flags(jid) if safe_id(jid) else {}
        result = jtrash.trash_job(jid, jobs_dir=JOBS, trash_dir=trash_dir(),
                                  artifacts=flags)
        try:
            result["entry"] = jtrash.get_trash_entry(jid, trash_dir(), JOBS)["entry"]
        except Exception:
            result["entry"] = None
        return result


def restore_job(jid: str, on_conflict: str = "abort") -> dict:
    """用户明确发起的「从回收站恢复」。默认遇同链接/同 id 冲突不覆盖；可显式 keep_both。"""
    with jtrash.LOCK:
        result = jtrash.restore_job(jid, jobs_dir=JOBS, trash_dir=trash_dir(),
                                    on_conflict=on_conflict)
        result["job"] = job_summary(load_job(jid))
        return result


def _trash_error_payload(exc) -> dict:
    """TrashError → 稳定的扁平 JSON 错误体（与前端契约一致）。"""
    payload = {"ok": False, "error": str(exc)}
    code = getattr(exc, "code", "")
    if code:
        payload["code"] = code
    extra = getattr(exc, "extra", None) or {}
    for k, v in extra.items():
        if k not in ("ok", "error", "code"):
            payload[k] = v
    return payload


def job_detail(job: dict) -> dict:
    jid = job.get("id", "")
    d = dict(job)
    for kind in ARTIFACT_KINDS:
        md = read_artifact(jid, kind)
        d[kind + "_md"] = md
        d[kind + "_html"] = md_to_html(md)
        d["has_" + kind] = bool(md)
    d["first_seen_at"] = job.get("first_seen_at") or job.get("created_at") or ""
    d["last_seen_at"] = job.get("last_seen_at") or job.get("updated_at") or ""
    d["posted_at"] = parse_date(job.get("posted_at"))
    d["jd_quality"] = jd_quality(job)
    d["screen"] = screen_job(job)
    d["prefilter"] = prefilter(job)
    d["dups"] = dedupe_map().get(jid, [])
    d["has_resume_pdf"] = (RESUMES / f"{jid}.pdf").exists()
    return d


def _story_tags(value) -> list:
    if isinstance(value, str):
        return [t.strip() for t in re.split(r"[,，、\n]", value) if t.strip()][:12]
    if isinstance(value, list):
        return [str(t).strip() for t in value if str(t).strip()][:12]
    return []


def load_stories() -> list:
    """面试故事库，放在 profile/stories.json（个人数据，不属于代码）。"""
    data = read_json(STORY_FILE, [])
    if not isinstance(data, list):
        return []
    return [s for s in data if isinstance(s, dict) and s.get("id") and s.get("title")]


def save_story(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("故事格式不对")
    title = str(payload.get("title") or "").strip()[:120]
    if not title:
        raise ValueError("先给这个故事起个标题")
    fields = ("situation", "task", "action", "result", "reflection", "evidence")
    entry = {"title": title, "tags": _story_tags(payload.get("tags"))}
    for k in fields:
        entry[k] = str(payload.get(k) or "").strip()[:8000]
    if not any(entry[k] for k in ("situation", "task", "action", "result")):
        raise ValueError("至少写一点情景 / 任务 / 行动 / 结果，不能只留标题")
    stories = load_stories()
    now = now_iso()
    sid = str(payload.get("id") or "").strip()
    if sid:
        idx = next((i for i, s in enumerate(stories) if s.get("id") == sid), None)
        if idx is None:
            raise KeyError("这个面试故事不存在，可能已经被删了")
        entry["id"] = sid
        entry["created_at"] = stories[idx].get("created_at") or now
        entry["updated_at"] = now
        stories[idx] = entry
    else:
        entry["id"] = "story-" + secrets.token_hex(4)
        entry["created_at"] = now
        entry["updated_at"] = now
        stories.append(entry)
    write_json(STORY_FILE, stories)
    return entry


def delete_story(sid: str) -> None:
    stories = load_stories()
    left = [s for s in stories if s.get("id") != sid]
    if len(left) == len(stories):
        raise KeyError("这个面试故事不存在，可能已经被删了")
    write_json(STORY_FILE, left)


def _status_levels(job: dict) -> set:
    """从当前状态和状态时间线里，找出这个岗位曾到过的层级（不包含 已拒/不投）。"""
    levels = set()
    cur = job.get("status") or ""
    if cur in STATUS_LEVEL:
        levels.add(STATUS_LEVEL[cur])
    for ev in job.get("events") or []:
        m = re.search(r"状态：.*?→\s*(.+?)\s*$", str(ev.get("text") or ""))
        if m and m.group(1) in STATUS_LEVEL:
            levels.add(STATUS_LEVEL[m.group(1)])
    return levels


def _funnel_counts(jobs: list) -> dict:
    counts = {"total": len(jobs), "evaluated": 0, "applied": 0, "replied": 0,
              "interview": 0, "offer": 0, "rejected": 0, "skipped": 0}
    for j in jobs:
        levels = _status_levels(j)
        for key, floor in (("evaluated", 1), ("applied", 2), ("replied", 3),
                           ("interview", 4), ("offer", 5)):
            if any(level >= floor for level in levels):
                counts[key] += 1
        if (j.get("status") or "") == "已拒":
            counts["rejected"] += 1
        if (j.get("status") or "") == "不投":
            counts["skipped"] += 1
    return counts


def _funnel_row(name: str, jobs: list) -> dict:
    c = _funnel_counts(jobs)
    c["name"] = name
    c["reply_rate"] = round(c["replied"] * 100.0 / c["applied"], 1) if c["applied"] else None
    c["interview_rate"] = round(c["interview"] * 100.0 / c["applied"], 1) if c["applied"] else None
    return c


def funnel_stats() -> dict:
    """投递漏斗：只使用用户自己记录的岗位状态与状态时间线，不推断没有发生过的阶段。"""
    jobs = list_jobs()
    counts = _funnel_counts(jobs)
    prev = counts["total"]
    steps = []
    for key, label in (("total", "入库岗位"), ("evaluated", "已评估"), ("applied", "已投递"),
                       ("replied", "已回复"), ("interview", "曾进面试"), ("offer", "Offer")):
        c = counts[key]
        rate = round(c * 100.0 / prev, 1) if prev else 0.0
        steps.append({"key": key, "label": label, "count": c, "rate_from_prev": rate})
        prev = c

    by_source_groups = defaultdict(list)
    by_tag_groups = defaultdict(list)
    for j in jobs:
        by_source_groups[(j.get("source") or "").strip() or "未填来源"].append(j)
        tags = [str(t).strip() for t in (j.get("tags") or []) if str(t).strip()]
        for t in (tags or ["未打标签"]):
            by_tag_groups[t].append(j)
    by_source = sorted((_funnel_row(k, v) for k, v in by_source_groups.items()),
                       key=lambda x: (-x["applied"], -x["total"], x["name"]))
    by_tag = sorted((_funnel_row(k, v) for k, v in by_tag_groups.items()),
                    key=lambda x: (-x["applied"], -x["total"], x["name"]))
    return {"ok": True, "generated_at": now_iso(), "total": counts["total"], "steps": steps,
            "counts": counts, "by_source": by_source, "by_tag": by_tag}


def capture(payload: dict):
    """新增或更新一条岗位。返回 (job, existed)。"""
    ensure_dirs()
    text = clean_text(payload.get("text") or payload.get("jd") or "")
    url = (payload.get("url") or "").strip()
    title = (payload.get("title") or "").strip()
    company = (payload.get("company") or "").strip()
    location = (payload.get("location") or "").strip()
    salary = (payload.get("salary") or "").strip()
    source = (payload.get("source") or "").strip()
    posted_at = parse_date(payload.get("posted_at") or "")
    fetched = False
    if not text:
        if not url:
            raise ValueError("至少填 JD 正文，或填一个可抓取的链接")
        fp = fetch_page(url)
        text = fp["text"]
        if not title:
            title = clean_doc_title(fp.get("title") or "")
        fetched = True
        url = fp.get("url") or url
    else:
        if not title:
            title = "未命名岗位"
    text = text[:80000]
    if not source:
        source = derive_source(url)
    if not posted_at:
        posted_at = guess_posted_at(text)

    # 抓取正文等慢操作都在锁外；只有下面的本地去重/落库走岗位锁。
    with jtrash.LOCK:
        return _capture_store_locked(
            text=text, url=url, title=title, company=company, location=location,
            salary=salary, source=source, posted_at=posted_at, fetched=fetched)


def _capture_store_locked(*, text, url, title, company, location, salary, source,
                          posted_at, fetched):
    """capture 的本地临界区（调用方已持 jtrash.LOCK）；现有 URL 去重逻辑保持原样。"""
    norm = normalize_url(url)
    if norm:
        now = now_iso()
        for existing in list_jobs():
            if normalize_url(existing.get("url") or "") == norm:
                changed, seen_changed = False, False
                if len(text) > len(existing.get("jd") or "") + 200:
                    existing["jd"] = text
                    changed = True
                    add_event(existing, f"重复采集，JD 已更新（{len(text)} 字）")
                for k, v in (("title", title if title != "未命名岗位" else ""), ("company", company),
                             ("location", location), ("salary", salary), ("source", source)):
                    if v and not existing.get(k):
                        existing[k] = v
                        changed = True
                if posted_at and not existing.get("posted_at"):
                    existing["posted_at"] = posted_at
                    changed = True
                if existing.get("last_seen_at") != now:
                    existing["last_seen_at"] = now
                    seen_changed = True
                if changed:
                    existing["updated_at"] = now
                if changed or seen_changed:
                    save_job(existing)
                return existing, True
        # 正常列表没找到同链接；再看回收站。回收站不参与普通去重（列表不可见），
        # 所以这里明确阻止「回收站里已有同链接岗位时又静默新建一份」。
        trashed_matches = [t for t in jtrash.trash_url_index(trash_dir())
                           if t.get("url_key") == norm]
        if trashed_matches:
            first = trashed_matches[0]
            label = "｜".join(x for x in (first.get("title"), first.get("company")) if x)
            raise jtrash.TrashError(
                "这个链接已在回收站：岗位 %s%s。请到「回收站」恢复该岗位；未新建岗位，"
                "原数据仍在回收站。" % (first["id"], ("（" + label + "）") if label else ""),
                409, "trashed_url_conflict", {"trashed": trashed_matches})

    jid = ""
    for _attempt in range(20):
        candidate = new_id()
        if not job_path(candidate).exists() and not jtrash.is_trashed(trash_dir(), candidate):
            jid = candidate
            break
    if not jid:
        raise RuntimeError("无法生成不冲突的岗位 id，请稍后重试")
    now = now_iso()
    events = [{"at": now, "text": f"采集自 {source}" + ("（自动抓取正文）" if fetched else "")}]
    if posted_at:
        events.append({"at": now, "text": f"发布时间：{posted_at}"})
    job = {
        "id": jid,
        "title": title,
        "company": company,
        "location": location,
        "salary": salary,
        "source": source,
        "url": url,
        "jd": text,
        "status": "待评估",
        "score": None,
        "verdict": "",
        "tags": [],
        "notes": "",
        "posted_at": posted_at,
        "first_seen_at": now,
        "last_seen_at": now,
        "rule_override": False,
        "created_at": now,
        "updated_at": now,
        "events": events,
    }
    save_job(job)
    dups = dedupe_map(list_jobs()).get(jid, [])
    # 回收站不可见，不参与普通 dups；但新岗位若疑似与回收站里的岗位重复，给出提示（不自动合并）。
    trash_jobs = []
    for raw in jtrash.load_trash_jobs(trash_dir()):
        if raw.get("id") != jid:
            trash_jobs.append(raw)
    trash_dups = dedupe_map([job] + trash_jobs).get(jid, []) if trash_jobs else []
    if dups:
        add_event(job, "疑似重复：" + "、".join(dups))
    if trash_dups:
        add_event(job, "回收站里疑似同岗位（未自动恢复/合并，请到「回收站」核对）："
                      + "、".join(trash_dups))
    if dups or trash_dups:
        save_job(job)
    return job, False


@_jobs_locked
def update_job(jid: str, patch: dict) -> dict:
    job = load_job(jid)
    allowed = {"title", "company", "location", "salary", "source", "url", "status", "score",
               "verdict", "tags", "notes", "posted_at", "rule_override"}
    if "status" in patch:
        if patch["status"] not in STATUSES:
            raise ValueError("状态不在允许列表里")
    if "verdict" in patch and patch["verdict"] not in VERDICTS and patch["verdict"] != "":
        raise ValueError("结论不在允许列表里")
    if "score" in patch:
        sc = patch["score"]
        if sc in ("", None):
            patch["score"] = None
        else:
            try:
                sc = int(round(float(sc)))
            except Exception:
                raise ValueError("评分必须是 0-100 的数字")
            if sc < 0 or sc > 100:
                raise ValueError("评分必须在 0-100 之间")
            patch["score"] = sc
    if "tags" in patch and isinstance(patch["tags"], str):
        patch["tags"] = [t.strip() for t in re.split(r"[,，、\n]", patch["tags"]) if t.strip()]
    if "posted_at" in patch:
        raw = str(patch.get("posted_at") or "").strip()
        if raw:
            pd = parse_date(raw)
            if not pd:
                raise ValueError("发布时间要写成 2026-12-22 这样的日期（或留空）")
            patch["posted_at"] = pd
        else:
            patch["posted_at"] = ""
    if "rule_override" in patch and not isinstance(patch["rule_override"], bool):
        raise ValueError("rule_override 必须是 true / false")
    changed_status = None
    changed_override = None
    for k in allowed:
        if k not in patch:
            continue
        v = patch[k]
        if isinstance(v, str) and k != "notes":
            v = v.strip()
        if k == "tags" and not isinstance(v, list):
            v = []
        if job.get(k) != v:
            if k == "status":
                changed_status = (job.get("status"), v)
            if k == "rule_override":
                changed_override = (bool(job.get(k)), v)
            job[k] = v
    if changed_status:
        add_event(job, f"状态：{changed_status[0]} → {changed_status[1]}")
    if changed_override:
        add_event(job, "已忽略粗筛规则（人工放行）" if changed_override[1] else "已恢复按粗筛规则判断")
    job["updated_at"] = now_iso()
    save_job(job)
    return job


# ---------------------------------------------------------------------------
# AI 生成结果写回（内容先由 jobkit_ai.run_ai 生成，这里只做落盘与元数据）
# ---------------------------------------------------------------------------

@_jobs_locked
def apply_ai_result(jid: str, kind: str, result: dict, *, ai_started_at: str = "") -> dict:
    """把 AI 生成的正文写入 data/<kind>/，并按类型更新岗位元数据。

    - report：写报告；解析评分/结论，回写 score/verdict；状态「待评估」→「已评估」。
    - resume：写 md、重渲染 HTML、删除过期 PDF（不自动导出新 PDF）。
    - greeting / interview：只写文件、记时间线，不改状态。

    ``ai_started_at`` 是发起 AI 任务时的时间戳。除回收态本身外，若岗位在
    AI 生成期间被移入过回收站（即使之后已恢复），也拒绝迟到结果，避免在
    写版本、报告、简历或删除旧 PDF 之后才发现岗位不可写。
    """
    if kind not in KIND_DIR:
        raise ValueError("不认识的 AI 产物类型")
    text = str(result.get("text") or "").strip()
    if not text:
        raise ValueError("AI 返回了空内容，没有写回")
    model = str(result.get("model") or "")
    job = load_job(jid)
    if ai_started_at and jtrash.job_trashed_since(trash_dir(), jid, ai_started_at):
        raise jtrash.JobTrashedError(
            "岗位在 AI 生成期间被移入过回收站；晚到的 AI 结果没有写回，请恢复岗位后重新生成")
    extra_warnings = []
    meta = None
    if kind == "report":
        meta = ja.extract_report_meta(text)
        # AI_META 是给程序读的隐藏注释，不留在用户看到的报告里。
        text = ja.strip_report_meta(text) or text
    if kind == "resume":
        try:
            # 在覆盖 data/resumes/<id>.md 之前记下「AI 生成前快照 → 新正文」关系。
            jrv.record_generation(jid, None, text, model)
        except Exception as exc:  # 审阅历史失败不挡住 AI 结果落盘
            extra_warnings.append("简历审阅历史没有记上：" + str(exc)[:160])
    d = KIND_DIR[kind]
    d.mkdir(parents=True, exist_ok=True)
    atomic_write(d / f"{jid}.md", text + "\n")
    if kind == "report":
        patch = {}
        if meta.get("score") is not None:
            patch["score"] = meta["score"]
            patch["verdict"] = meta.get("verdict") or ""
        if (job.get("status") or "待评估") == "待评估":
            patch["status"] = "已评估"
        if patch:
            update_job(jid, patch)
        if meta.get("score") is None:
            extra_warnings.append("没能从报告里读出品分：报告已保存，请在右侧表单手动填分数 / 结论。")
        job = load_job(jid)
        add_event(job, f"AI 评估：{meta.get('score') if meta.get('score') is not None else '未解析'} 分"
                       + (f" / {meta.get('verdict')}" if meta.get("verdict") else "")
                       + (f"（{model}）" if model else ""))
        save_job(job)
    elif kind == "resume":
        old_pdf = RESUMES / f"{jid}.pdf"
        if old_pdf.exists():
            old_pdf.unlink()
        render_resume(jid, pdf=False)
        add_event(job, f"AI 定制简历：已生成 Markdown + HTML，旧 PDF 已清掉（{model}）" if model
                  else "AI 定制简历：已生成 Markdown + HTML，旧 PDF 已清掉")
        save_job(job)
    else:
        label = ja.KIND_LABEL.get(kind, kind)
        add_event(job, f"AI {label}：已生成（{model}）" if model else f"AI {label}：已生成")
        save_job(job)
    return {"job": job_detail(load_job(jid)), "meta": meta, "warnings": extra_warnings}


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------

def read_ui(name: str) -> str:
    return (UI / name).read_text(encoding="utf-8")


RESUME_CSS = """
@page { size: A4; margin: 14mm 14mm 13mm 14mm; }
* { box-sizing: border-box; }
body { font-family: "PingFang SC", "Hiragino Sans GB", "Heiti SC", sans-serif;
       font-size: 10.2pt; line-height: 1.62; color: #1f242b; margin: 0; }
h1 { font-size: 22pt; text-align: center; margin: 0 0 3mm; letter-spacing: .5px; }
h2 { font-size: 13pt; color: #0f766e; border-bottom: 1.2px solid #cfe3df;
     padding-bottom: 1.4mm; margin: 5.5mm 0 2.4mm; page-break-after: avoid; }
h3 { font-size: 11pt; margin: 3.6mm 0 1.6mm; page-break-after: avoid; }
h4 { font-size: 10.4pt; margin: 3mm 0 1.4mm; }
p { margin: 0 0 2mm; }
blockquote { margin: 2mm 0; padding: 2mm 3.5mm; background: #f4f8f7;
             border-left: 3px solid #0f766e; color: #4b5563; }
ul, ol { margin: 1mm 0 2.4mm; padding-left: 5mm; }
li { margin: .55mm 0; }
hr { border: none; border-top: 1px solid #e5e7eb; margin: 4mm 0; }
strong { color: #111827; font-weight: 600; }
code { background: #f1f5f3; padding: 0 1mm; border-radius: 2px; font-size: 9.2pt; }
table { width: 100%; border-collapse: collapse; font-size: 9pt; margin: 1.6mm 0 3mm; }
th { background: #eaf3f1; text-align: left; }
th, td { border: 1px solid #cfd8d6; padding: 1.2mm 1.8mm; vertical-align: top; }
a { color: inherit; }
@media print { a { text-decoration: none; } }
"""


def resume_html(md: str, title: str = "定制简历") -> str:
    return ("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            f"<title>{html_lib.escape(title)}</title><style>{RESUME_CSS}</style></head>"
            f"<body>{md_to_html(md)}</body></html>")


def chrome_print_pdf(html_path: Path, pdf_path: Path, timeout: int = 80) -> None:
    if not Path(CHROME).exists():
        raise RuntimeError("没有找到 Google Chrome，无法导出 PDF")
    prof = tempfile.mkdtemp(prefix="jobkit-pdf-")
    try:
        cmd = [CHROME, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run",
               "--disable-crash-reporter", f"--user-data-dir={prof}",
               "--no-pdf-header-footer", f"--print-to-pdf={pdf_path}",
               "--virtual-time-budget=2000", html_path.as_uri()]
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        if not pdf_path.exists():
            raise RuntimeError("PDF 导出失败：" + r.stderr.decode("utf-8", "replace")[-300:])
    finally:
        shutil.rmtree(prof, ignore_errors=True)


def render_resume(jid: str, pdf: bool = False) -> dict:
    md = read_artifact(jid, "resume")
    if not md.strip():
        raise ValueError(f"还没有定制简历：data/resumes/{jid}.md 不存在")
    out_html = RESUMES / f"{jid}.html"
    atomic_write(out_html, resume_html(md, title=f"定制简历-{jid}"))
    out = {"html": str(out_html)}
    if pdf:
        out_pdf = RESUMES / f"{jid}.pdf"
        chrome_print_pdf(out_html, out_pdf)
        out["pdf"] = str(out_pdf)
    return out


def export_csv() -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ID", "状态", "评分", "结论", "岗位", "公司", "地点", "薪资", "来源", "链接",
                "发布时间", "首次采集", "最近采集", "粗筛结论", "粗筛原因", "疑似重复",
                "创建时间", "更新时间", "备注"])
    for j in job_summaries():
        scr = j.get("screen") or {}
        w.writerow([j.get("id", ""), j.get("status", ""), j.get("score", ""), j.get("verdict", ""),
                    j.get("title", ""), j.get("company", ""), j.get("location", ""), j.get("salary", ""),
                    j.get("source", ""), j.get("url", ""), j.get("posted_at", ""),
                    j.get("first_seen_at", ""), j.get("last_seen_at", ""),
                    scr.get("decision", ""),
                    "；".join((scr.get("reasons") or []) + (scr.get("warnings") or [])).replace("\n", " "),
                    " ".join(j.get("dups") or []), j.get("created_at", ""), j.get("updated_at", ""),
                    (j.get("notes") or "").replace("\n", " ")])
    return "\ufeff" + buf.getvalue()


# ---------------------------------------------------------------------------
# 受控浏览器（jobkit_browser.py）：读当前页 + 半自动预填
# ---------------------------------------------------------------------------

def browser_preferred_port() -> int:
    try:
        return int(load_config().get("browser_port") or jb.DEFAULT_BROWSER_PORT)
    except Exception:
        return jb.DEFAULT_BROWSER_PORT


def load_application() -> dict:
    """profile/application.json 的预填资料；"_" 开头的说明键不算数据。"""
    got = read_json(PROFILE / "application.json", {})
    if not isinstance(got, dict):
        return {}
    return {k: v for k, v in got.items() if not str(k).startswith("_")}


def browser_sites() -> list:
    """受控 Chrome 的平台登录入口；可在 profile/browser_sites.json 自定义。"""
    got = read_json(PROFILE / "browser_sites.json", None)
    if got is None:
        got = read_json(PROFILE / "browser_sites.example.json", [])
    if isinstance(got, dict):
        got = got.get("sites", [])
    out = []
    if isinstance(got, list):
        for item in got:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()[:40]
            url = str(item.get("url") or "").strip()
            if not name or not url.startswith(("http://", "https://")):
                continue
            out.append({"name": name, "url": url,
                        "note": str(item.get("note") or "").strip()[:120]})
    return out[:12]


def browser_status_payload() -> dict:
    sites = browser_sites()
    sess = jb.get_session(DATA)
    if not sess:
        return {"ok": True, "running": False, "port": None, "tabs": [], "sites": sites,
                "launch_mode": None, "sandbox_disabled": False}
    try:
        tabs = jb.list_tabs(int(sess["port"]))
        mode = sess.get("launch_mode") or "unknown"
        return {"ok": True, "running": True, "port": int(sess["port"]), "tabs": tabs, "sites": sites,
                "launch_mode": mode, "sandbox_disabled": mode == "no-sandbox"}
    except jb.BrowserError as e:
        return {"ok": True, "running": False, "port": None, "tabs": [], "sites": sites,
                "note": str(e)[:200], "launch_mode": None, "sandbox_disabled": False}


def browser_capture_job(tab_id: str):
    """把受控 Chrome 当前标签页的岗位文字读进岗位库。返回 (job, existed)。"""
    sess = jb.get_session(DATA)
    if not sess:
        raise ValueError("受控浏览器还没启动。先点「启动受控浏览器」。")
    if not tab_id:
        raise ValueError("没有指定要读的标签页")
    info = jb.snapshot(int(sess["port"]), tab_id) or {}
    text = clean_text(info.get("text") or "")
    if len(text) < 40:
        raise ValueError("这个标签页里没读到岗位文字（还在加载，或是空白页/登录页？）")
    heading = (info.get("heading") or "").strip()
    generic = ("职位详情", "职位描述", "岗位详情", "登录", "注册", "首页", "搜索", "招聘")
    title = heading if 2 <= len(heading) <= 30 and heading not in generic else ""
    if not title:
        title = clean_doc_title(info.get("title") or "")
    job, existed = capture({"url": info.get("url") or "", "title": title or "未命名岗位",
                            "text": text, "source": ""})
    return job, existed


def browser_fill_job(jid: str, tab_id: str) -> dict:
    """把 application.json + 当前岗位的开场白/定制简历 PDF 预填到当前标签页。不提交。"""
    job = load_job(jid)
    sess = jb.get_session(DATA)
    if not sess:
        raise ValueError("受控浏览器还没启动。先点「启动受控浏览器」，在那个窗口里登录并打开申请页。")
    if not tab_id:
        raise ValueError("请先在「招聘平台登录」里选一个申请页标签")
    pdf = RESUMES / f"{jid}.pdf"
    report = jb.fill_page(int(sess["port"]), tab_id, load_application(),
                          greeting=read_artifact(jid, "greeting").strip(),
                          job_title=job.get("title") or "",
                          resume_pdf=str(pdf) if pdf.exists() else "")
    filled_n = len(report.get("filled") or [])
    file_ok = (report.get("files") or {}).get("status") == "uploaded"
    if filled_n or file_ok:
        bits = []
        if filled_n:
            bits.append("填入 %d 项" % filled_n)
        if file_ok:
            bits.append("挂上简历 PDF")
        add_event(job, "半自动预填：" + "，".join(bits) + "（未提交）")
        save_job(job)
    return report


# ---------------------------------------------------------------------------
# AI 批量初筛（结果页 / 后台线程）
# ---------------------------------------------------------------------------

_SCREEN_LOCK = threading.Lock()
_SCREEN_ACTIVE = {"run_id": ""}


def screening_status_payload() -> dict:
    cfg = ja.public_config()
    with _SCREEN_LOCK:
        active = _SCREEN_ACTIVE.get("run_id") or ""
    return {
        "ok": True,
        "configured": bool(cfg.get("configured")),
        "model": cfg.get("model") or "",
        "active": active,
        "max_loads": jscr.MAX_LOADS,
        "max_items": jscr.MAX_ITEMS,
        "batch_size": jscr.BATCH_SIZE,
        "runs": jscr.summaries(30),
    }


def _screening_worker(run_id: str, port: int, tab_id: str) -> None:
    try:
        jscr.run_screening(run_id, port, tab_id)
    except Exception as e:  # noqa: BLE001
        jscr.mark_error(run_id, str(e))
    finally:
        with _SCREEN_LOCK:
            if _SCREEN_ACTIVE.get("run_id") == run_id:
                _SCREEN_ACTIVE["run_id"] = ""


def screening_start(tab_id: str, loads=3) -> dict:
    tab_id = str(tab_id or "").strip()
    if not tab_id:
        raise ValueError("先在受控 Chrome 里打开招聘网站的搜索结果列表页，点「刷新标签页」后再选一个标签。")
    try:
        loads = int(loads)
    except (TypeError, ValueError):
        raise ValueError("自动加载批数必须是 0–%d 的整数。" % jscr.MAX_LOADS)
    if loads < 0 or loads > jscr.MAX_LOADS:
        raise ValueError("自动加载批数必须是 0–%d 的整数。" % jscr.MAX_LOADS)
    cfg = ja.public_config()
    if not cfg.get("configured"):
        raise ValueError("还没配置 AI。先到「AI 设置」填 Base URL 和模型 ID，并测试连接。")
    sess = jb.get_session(DATA)
    if not sess:
        raise ValueError("受控浏览器还没启动。先到「招聘平台登录」启动浏览器并登录。")
    port = int(sess["port"])
    tab = next((t for t in jb.list_tabs(port) if t.get("id") == tab_id), None)
    if not tab:
        raise ValueError("找不到这个标签页（也许已经关了）。回「招聘平台登录」刷新标签页后再选。")
    with _SCREEN_LOCK:
        if _SCREEN_ACTIVE.get("run_id"):
            raise ValueError("已有一轮 AI 初筛在跑，等它结束或刷新进度。")
        run = jscr.create_run(tab, loads)
        _SCREEN_ACTIVE["run_id"] = run["id"]
    try:
        th = threading.Thread(target=_screening_worker, args=(run["id"], port, tab_id), daemon=True)
        th.start()
    except Exception:
        with _SCREEN_LOCK:
            _SCREEN_ACTIVE["run_id"] = ""
        jscr.mark_error(run["id"], "后台线程没有启动成功")
        raise
    return run


def screening_import(run_id: str, item_id: str):
    """把初筛候选条入库为岗位（仍为待评估，不写分数/状态），返回 (job, existed, run)。"""
    rid = str(run_id or "")
    if not jscr.acquire_run_guard(rid):
        raise ValueError("这一轮初筛/完整 JD 复评还在运行，等它结束再导入（免得后台写回覆盖）。")
    try:
        return _screening_import_locked(run_id, item_id)
    finally:
        jscr.release_run_guard(rid)


def _screening_import_locked(run_id: str, item_id: str):
    run = jscr.load_run(run_id)
    if run.get("status") == "running":
        raise ValueError("这一轮 AI 初筛还在跑，等它完成后再导入。")
    if run.get("deep_status") == "running":
        raise ValueError("这一轮完整 JD 复评还在跑，等它完成后再导入。")
    item = next((it for it in run.get("items") or [] if it.get("id") == item_id), None)
    if not item:
        raise ValueError("找不到这条初筛结果（也许记录已刷新）")
    old_id = str(item.get("job_id") or "")
    # 预检、读旧岗位、capture 与 run 写回共用回收站锁：预检通过后同进程的
    # 移入回收站操作必须等本项导入结束；也保证旧关联已回收时不会先清空
    # job_id、按空 URL 新建重复岗位、最后写回 run 才发现状态不对。
    with jtrash.LOCK:
        if old_id:
            # 与搜索/多平台导入同一契约：只要该 ID 仍在回收站（包括备份合并留下的
            # active+回收站同 ID 冲突副本），就先阻断导入、保留旧关联；恢复会清掉
            # 同内容冗余副本，用户核对冲突后再导入。is_trashed 对损坏的回收站目录
            # 抛 TrashError（fail-closed），不能吞。
            if jtrash.is_trashed(trash_dir(), old_id):
                raise ValueError(
                    "选中的岗位已移入回收站（%s）。本次没有导入任何岗位，旧关联保持不变；"
                    "请先到「回收站」恢复该岗位后再导入。" % old_id)
            try:
                return load_job(old_id), True, run
            except jtrash.JobTrashedError:
                # 预检后仍可能被不遵守本进程锁的外部写者移走；不吞错、不清空旧关联。
                raise ValueError(
                    "岗位 %s 在回收站里，不能重新导入；旧关联没有清空。"
                    "请先到「回收站」恢复后再试。" % old_id)
            except jtrash.TrashError:
                raise
            except Exception:
                # 旧关联确实不存在（不是回收站）才允许按新岗位导入。
                item["job_id"] = ""
        meta = " ".join(x for x in [item.get("title"), item.get("company"), item.get("location"),
                                    item.get("salary")] if x)
        snippet = str(item.get("snippet") or "").strip()
        text = (meta + "\n" + snippet).strip() if snippet else meta
        # 与 capture/clean_text 的判空保持一致：只有空白或 NUL 时 capture 会退化成
        # 按 URL 打开详情页（锁内触网）；这里直接报「没有文字」。
        if not text.replace("\x00", "").strip():
            raise ValueError("这条初筛结果没有可入库的岗位文字")
        job, existed = capture({
            "url": item.get("url") or "", "title": item.get("title") or "未命名岗位",
            "company": item.get("company") or "", "location": item.get("location") or "",
            "salary": item.get("salary") or "", "text": text, "source": "",
        })
        grade = str(item.get("grade") or "")
        fit = item.get("fit")
        reason = str(item.get("reason") or "")
        label = "AI 初筛：" + (grade or "未判断")
        if fit is not None:
            label += " · 匹配 " + str(fit)
        if reason:
            label += " · " + reason
        add_event(job, label[:240])
        if grade and not (job.get("notes") or "").strip():
            job["notes"] = ("[AI 初筛 %s%s] %s" % (
                grade, (" %s" % fit) if fit is not None else "", reason or "")).strip()
        save_job(job)
        item["job_id"] = job["id"]
        jscr._save(run)
        return job, existed, run


# ---------------------------------------------------------------------------
# HTTP 服务
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "JobKit/1.0"

    def setup(self):
        super().setup()
        # SEC-09：即使客户端只发请求头不发请求体，也有读取截止时间。
        try:
            self.connection.settimeout(REQUEST_READ_TIMEOUT)
        except OSError:
            pass

    # ---- SEC-01：Host 准入 + 写请求 Origin 校验 -------------------------
    def _local_host_ok(self):
        host = (self.headers.get("Host") or "").strip()
        if not host:
            return False
        try:
            parsed = urllib.parse.urlsplit("//" + host)
            if parsed.scheme or parsed.username is not None or parsed.password is not None:
                return False
            if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
                return False
            if parsed.hostname not in LOCAL_ACCESS_HOSTNAMES:
                return False
            port = parsed.port
            actual_port = int(self.server.server_address[1])
        except (ValueError, OSError, TypeError):
            return False
        if port is None:
            return actual_port == 80
        return port == actual_port

    def _guard_host(self):
        if self._local_host_ok():
            return True
        self._json({"ok": False, "code": "forbidden_host",
                    "error": "只接受本机地址访问工作台，请使用 127.0.0.1 或 localhost 的实际端口。"}, 403)
        return False

    def _guard_write_origin(self):
        """有 Origin 的写请求只接受工作台同源页面或采集扩展的 /api/capture；无 Origin 的本机脚本（curl/测试）仍走令牌。"""
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        if self._cors_origin() == origin:
            return True
        self._json({"ok": False, "code": "forbidden_origin",
                    "error": "写操作只接受工作台同源页面或本采集扩展发起。"}, 403)
        return False

    def parse_request(self):
        """SEC-09：请求头解析完成后、进入业务/读取大请求体前占用一个总并发槽。"""
        if not super().parse_request():
            return False
        if getattr(self, "_request_slot_held", False):
            return True
        if not _REQUEST_SLOTS.acquire(blocking=False):
            self.close_connection = True
            try:
                self._json({"ok": False, "code": "server_busy",
                            "error": "当前请求过多，请稍后重试。"}, 503,
                           {**self._cors(), "Retry-After": "1", "Connection": "close"})
            except OSError:
                pass
            return False
        self._request_slot_held = True
        return True

    def handle_one_request(self):
        try:
            super().handle_one_request()
        finally:
            if getattr(self, "_request_slot_held", False):
                self._request_slot_held = False
                _REQUEST_SLOTS.release()

    def log_message(self, fmt, *args):  # 安静一点
        try:
            msg = fmt % args
        except Exception:
            msg = str(fmt)
        # 图片/备份等 GET 接口的令牌在查询串里：不把 ?t=... 原样写进日志。
        msg = re.sub(r"([?&](?:t|token)=)[^&\s]+", r"\1***", msg)
        sys.stderr.write("[jobkit] " + msg + "\n")

    # ---- helpers ---------------------------------------------------------
    def _send(self, code: int, body, content_type="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200, extra=None):
        self._send(code, obj, extra=extra)

    def _sse_event(self, event):
        """发送一条 SSE 事件；连接断开时静默停止。"""
        try:
            payload = "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
            self.wfile.write(payload.encode("utf-8"))
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _ai_stream_response(self, data):
        """流式执行一次岗位 AI 任务（SSE：start → delta* → done/error）。"""
        jid = str(data.get("id") or "")
        kind = str(data.get("kind") or "")
        job_model = ja.public_config().get("model") or ""
        started = time.monotonic()
        ai_started_at = dt.datetime.now().astimezone().isoformat(timespec="microseconds")
        try:
            job_for_ai = job_detail(load_job(jid))
        except Exception as exc:  # noqa: BLE001
            self._json({"ok": False, "error": str(exc)}, 404, self._cors())
            return
        if kind not in ja.KIND_LABEL:
            self._json({"ok": False, "error": "不认识的 AI 任务：" + kind}, 400, self._cors())
            return
        if kind == "resume" and not ja.master_resume_ready():
            self._json({"ok": False, "error": "还没有当前在线简历。请到「简历库」上传一份简历，把它设为当前后，再生成定制简历。"},
                       400, self._cors())
            return

        # 从这里开始响应已经是 200 + event-stream，后面所有错误都走 SSE error 事件。
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        for k, v in self._cors().items():
            self.send_header(k, v)
        self.end_headers()
        self.close_connection = True
        self._sse_event({"type": "start", "kind": kind, "label": ja.KIND_LABEL[kind]})

        def _on_delta(piece):
            self._sse_event({"type": "delta", "text": piece})

        try:
            res = ja.run_ai(kind, job_for_ai, on_delta=_on_delta)
            applied = apply_ai_result(jid, kind, res, ai_started_at=ai_started_at)
            usage = res.get("usage") or {}
            ja.log_call({"kind": kind, "job_id": jid, "model": res.get("model") or job_model,
                         "ok": True, "latency_ms": res.get("latency_ms", 0),
                         "prompt_tokens": usage.get("prompt_tokens"),
                         "completion_tokens": usage.get("completion_tokens")})
            warnings = list(res.get("warnings") or []) + list(applied.get("warnings") or [])
            self._sse_event({
                "type": "done", "ok": True, "kind": kind, "label": res.get("label", kind),
                "model": res.get("model", ""), "job": applied["job"],
                "meta": applied.get("meta"), "warnings": warnings,
                "usage": usage, "latency_ms": res.get("latency_ms", 0),
            })
        except Exception as exc:  # noqa: BLE001
            ja.log_call({"kind": kind, "job_id": jid, "model": job_model, "ok": False,
                         "latency_ms": int((time.monotonic() - started) * 1000),
                         "error": str(exc)[:300]})
            self._sse_event({"type": "error", "error": str(exc),
                             "status": getattr(exc, "status", 400)})

    def _cors_origin(self):
        """只允许本机同源页面，以及采集扩展对 /api/capture 的 chrome-extension:// Origin。

        工作台绑定 127.0.0.1，页面自身同源不需要 CORS；Chrome 扩展通过
        host_permissions 读取 /api/config，不依赖 CORS 反射。扩展 ID 随加载
        路径变化、manifest 未固定 key，不能按固定 ID 限制；因此只对扩展真正
        写入的 /api/capture 反射合法 32 位扩展 Origin，且仍要求 capture token。
        其它路径/Origin 一律不反射，避免任意已安装扩展经 CORS 读取工作台数据。
        回环主机校验用于避免 DNS rebinding 把 Host 伪造成任意域名。
        """
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return None
        try:
            parsed = urllib.parse.urlsplit(origin)
            if parsed.scheme == "chrome-extension" and not parsed.path \
                    and not parsed.query and not parsed.fragment:
                ext_id = parsed.hostname or ""
                if parsed.netloc == ext_id and re.fullmatch(r"[a-p]{32}", ext_id):
                    request_path = urllib.parse.urlsplit(self.path).path
                    if request_path == "/api/capture":
                        return origin
                return None
            host = (self.headers.get("Host") or "").strip().lower()
            if parsed.scheme != "http" or parsed.path or parsed.query or parsed.fragment:
                return None
            if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
                return None
            if not host or parsed.netloc.lower() != host:
                return None
            return origin
        except Exception:
            return None

    def _cors(self):
        origin = self._cors_origin()
        if origin:
            return {"Access-Control-Allow-Origin": origin, "Vary": "Origin",
                    "Access-Control-Allow-Private-Network": "true"}
        return {}

    def _content_length(self, max_bytes):
        """SEC-09：严格 Content-Length 解析：拒绝负号、非数字、多值/逗号与分块传输。"""
        if self.headers.get("Transfer-Encoding"):
            raise RequestBodyError("不支持分块传输，请提供明确的 Content-Length")
        values = self.headers.get_all("Content-Length") or []
        if len(values) > 1:
            raise RequestBodyError("Content-Length 不唯一，请求已拒绝")
        if not values:
            return 0
        raw = str(values[0]).strip()
        if not re.fullmatch(r"[0-9]+", raw):
            raise RequestBodyError("Content-Length 不合法")
        n = int(raw)
        if n > max_bytes:
            raise PayloadTooLarge("请求太大", n)
        return n

    def _read_exact(self, n):
        """按给定字节数读取请求体，使用单调截止时间防御慢速持续发送。"""
        if n <= 0:
            return b""
        chunks = []
        left = int(n)
        deadline = time.monotonic() + REQUEST_READ_TIMEOUT
        try:
            while left > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RequestBodyError("读取请求体超时")
                try:
                    self.connection.settimeout(max(0.05, remaining))
                    chunk = self.rfile.read(min(65536, left))
                except (socket.timeout, TimeoutError, OSError):
                    raise RequestBodyError("读取请求体超时或连接中断")
                if not chunk:
                    raise RequestBodyError("请求体不完整")
                chunks.append(chunk)
                left -= len(chunk)
            return b"".join(chunks)
        finally:
            try:
                self.connection.settimeout(REQUEST_READ_TIMEOUT)
            except OSError:
                pass

    def _read_body(self, max_bytes=5_000_000):
        n = self._content_length(max_bytes)
        return self._read_exact(n) if n else b""

    def _read_json(self, max_bytes=5_000_000):
        raw = self._read_body(max_bytes)
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            raise RequestBodyError("请求不是合法 JSON")
        if not isinstance(data, dict):
            raise RequestBodyError("请求格式不对")
        return data

    # ---- routing ---------------------------------------------------------
    def do_OPTIONS(self):
        if not self._guard_host():
            return
        self.send_response(204)
        origin = self._cors_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Jobkit-Token")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def do_GET(self):
        try:
            if not self._guard_host():
                return
            u = urllib.parse.urlsplit(self.path)
            path = u.path
            if path.startswith("/api/oracle/"):
                query = urllib.parse.parse_qs(u.query, keep_blank_values=True)
                code, payload = jor.handle_api("GET", path, query, None, True)
                self._json(payload, code, self._cors())
                return
            # 定焦首页（用户确认的定稿）：默认首页 `/` 与 `/focus` 别名都读 focus.html。
            # 2026-12-28 单岗位库统一：`/` 是唯一岗位库；旧 `/library` 只做 302 -> `/`
            # （保留查询串），不再返回旧 index.html。旧岗位详情 `/job/<id>` 保持原样。
            if path in ("/", "/focus", "/focus/") or path.startswith("/focus/job/"):
                self._send(200, read_ui("focus.html"), "text/html; charset=utf-8")
                return
            if path in ("/library", "/library/"):
                target = "/" + ("?" + u.query if u.query else "")
                self._send(302, "", "text/plain; charset=utf-8", {"Location": target})
                return
            if path.startswith("/job/"):
                self._send(200, read_ui("job.html"), "text/html; charset=utf-8")
                return
            if path == "/browser":
                self._send(200, read_ui("browser.html"), "text/html; charset=utf-8")
                return
            if path == "/interview":
                self._send(200, read_ui("interview.html"), "text/html; charset=utf-8")
                return
            if path == "/funnel":
                self._send(200, read_ui("funnel.html"), "text/html; charset=utf-8")
                return
            if path == "/ai":
                self._send(200, read_ui("ai.html"), "text/html; charset=utf-8")
                return
            if path == "/resumes":
                self._send(200, read_ui("resumes.html"), "text/html; charset=utf-8")
                return
            if path == "/screening":
                self._send(200, read_ui("screening.html"), "text/html; charset=utf-8")
                return
            if path == "/search":
                self._send(200, read_ui("search.html"), "text/html; charset=utf-8")
                return
            if path == "/onboarding":
                self._send(200, read_ui("onboarding.html"), "text/html; charset=utf-8")
                return
            if path == "/evidence":
                self._send(200, read_ui("evidence.html"), "text/html; charset=utf-8")
                return
            if path == "/review":
                self._send(200, read_ui("review.html"), "text/html; charset=utf-8")
                return
            if path == "/tools":
                self._send(200, read_ui("tools.html"), "text/html; charset=utf-8")
                return
            if path == "/tracker":
                self._send(200, read_ui("tracker.html"), "text/html; charset=utf-8")
                return
            if path == "/platforms":
                self._send(200, read_ui("platforms.html"), "text/html; charset=utf-8")
                return
            if path == "/facts":
                self._send(200, read_ui("facts.html"), "text/html; charset=utf-8")
                return
            if path == "/trash":
                try:
                    page = read_ui("trash.html")
                except FileNotFoundError:
                    self._json({"ok": False, "error": "not found"}, 404)
                    return
                self._send(200, page, "text/html; charset=utf-8")
                return
            if path.startswith("/static/"):
                name = path[len("/static/"):]
                if "/" in name or "\\" in name or name.startswith("."):
                    self._json({"ok": False, "error": "not found"}, 404)
                    return
                # 2026-12-28 单岗位库统一：旧 index.html 仅保留为迁移参考，
                # 不能再从静态目录直接打开成旧岗位库页面（macOS 文件名大小写不敏感）。
                if name.lower() == "index.html":
                    target = "/" + ("?" + u.query if u.query else "")
                    self._send(302, "", "text/plain; charset=utf-8", {"Location": target})
                    return
                f = UI / name
                if not f.exists() or f.is_dir():
                    self._json({"ok": False, "error": "not found"}, 404)
                    return
                ct = {"css": "text/css; charset=utf-8", "js": "application/javascript; charset=utf-8",
                      "html": "text/html; charset=utf-8", "svg": "image/svg+xml",
                      "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
                      "webp": "image/webp"}.get(f.suffix.lstrip(".").lower(), "text/plain; charset=utf-8")
                self._send(200, f.read_bytes(), ct)
                return
            if path == "/api/config":
                cfg = load_config()
                self._json({"capture_token": get_token(), "statuses": STATUSES, "verdicts": VERDICTS,
                            "app_name": cfg.get("app_name") or "油墩子求职工作台",
                            "city_include": _cfg_list(cfg.get("city_include")),
                            "district_include": _cfg_list(cfg.get("district_include")),
                            "salary_floor_k": cfg.get("salary_floor_k") or 0})
                return
            if path == "/api/health":
                self._json({"ok": True, "at": now_iso()})
                return
            if path == "/api/almanac/today":
                code, payload = jal.api_today()
                self._json(payload, code)
                return
            if path == "/api/browser":
                self._json(browser_status_payload())
                return
            if path == "/api/stories":
                self._json({"ok": True, "stories": load_stories()})
                return
            if path == "/api/funnel":
                self._json(funnel_stats())
                return
            if path == "/api/ai/config":
                self._json({"ok": True, "config": ja.public_config(), "log": ja.read_log(8)})
                return
            if path == "/api/ai/log":
                self._json({"ok": True, "log": ja.read_log(30)})
                return
            if path == "/api/resumes":
                self._json({"ok": True, **jrl.list_resumes()})
                return
            if path == "/api/onboarding":
                self._json(jonb.get_state())
                return
            if path == "/api/platforms":
                self._json(jpl.api_payload())
                return
            if path == "/api/platforms/run":
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                self._json({"ok": True, "run": jpl.get_run(str((q.get("id") or [""])[0]))})
                return
            if path == "/api/facts":
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                job_id = str((qs.get("job") or [""])[0]).strip() or None
                try:
                    self._json(jfacts.ledger_state(job_id))
                except jfacts.FactLedgerError as exc:
                    self._json({"ok": False, "error": str(exc)}, getattr(exc, "status", 400))
                return
            if path == "/api/evidence":
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                self._json(jev.api_payload((q.get("job") or [""])[0]))
                return
            if path == "/api/review":
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                self._json(jrv.api_dispatch("get", query=q))
                return
            if path == "/api/tools/state":
                self._json(jops.tools_state())
                return
            if path == "/api/crm":
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                payload = jcrm.api_get(q)
                self._json(payload, jcrm.api_http_status(payload))
                return
            if path.startswith("/api/crm/file/"):
                doc_id = urllib.parse.unquote(path[len("/api/crm/file/"):].strip("/"))
                try:
                    content, filename, mime = jcrm.read_document(doc_id)
                except jcrm.CrmError as exc:
                    self._json({"ok": False, "error": str(exc)}, getattr(exc, "http_status", 404))
                    return
                ascii_name = re.sub(r"[^A-Za-z0-9._-]+", "_", filename).strip("_") or "document"
                self._send(200, content, mime or "application/octet-stream", {
                    "Content-Disposition": "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (
                        ascii_name, urllib.parse.quote(filename))})
                return
            if path in ("/api/backup/download", "/api/extension.zip"):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                tok = (q.get("t") or [None])[0] or self.headers.get("X-Jobkit-Token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403)
                    return
                try:
                    if path == "/api/backup/download":
                        # 与回收站移入/恢复共用岗位锁，避免备份快照落在移动一半的状态。
                        with jtrash.LOCK:
                            data = jops.export_backup_zip()
                        name = "jobkit-backup-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S") + ".zip"
                    else:
                        data = jops.extension_zip()
                        name = "jobkit-extension.zip"
                except jops.BackupError as exc:
                    self._json({"ok": False, "error": str(exc)}, 400)
                    return
                self._send(200, data, "application/zip", {
                    "Content-Disposition": 'attachment; filename="%s"' % name})
                return
            if path.startswith("/api/resumes/photo/"):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                tok = (q.get("t") or [None])[0] or self.headers.get("X-Jobkit-Token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403)
                    return
                rid = urllib.parse.unquote(path[len("/api/resumes/photo/"):].strip("/"))
                try:
                    got = jrl.read_photo(rid)
                except ValueError as exc:
                    self._json({"ok": False, "error": str(exc)}, 404)
                    return
                if got is None:
                    self._json({"ok": False, "error": "这张照片不存在，请刷新页面后再试"}, 404)
                    return
                raw, mime = got
                self._send(200, raw, mime, {
                    "X-Content-Type-Options": "nosniff",
                    "Referrer-Policy": "no-referrer",
                })
                return
            if path.startswith("/api/resumes/"):
                rid = urllib.parse.unquote(path[len("/api/resumes/"):].strip("/"))
                try:
                    resume = jrl.get_resume(rid)
                except ValueError as exc:
                    self._json({"ok": False, "error": str(exc)}, 404)
                    return
                self._json({"ok": True, "resume": resume})
                return
            if path == "/api/screening":
                self._json(screening_status_payload())
                return
            if path.startswith("/api/screening/"):
                rid = path[len("/api/screening/"):].strip("/")
                self._json({"ok": True, "run": jscr.load_run(rid)})
                return
            if path == "/api/search":
                self._json(jsr.api_payload())
                return
            if path == "/api/jobs/update":
                self._json(jup.api_payload())
                return
            if path.startswith("/api/search/"):
                rid = path[len("/api/search/"):].strip("/")
                self._json({"ok": True, "run": jsr.get_run(rid)})
                return
            if path == "/api/trash":
                result = jtrash.list_trash(trash_dir(), JOBS)
                self._json({"ok": True, "jobs": result["entries"],
                            "count": len(result["entries"]),
                            "warnings": result["warnings"]})
                return
            if path.startswith("/api/trash/"):
                jid = urllib.parse.unquote(path[len("/api/trash/"):]).strip("/")
                result = jtrash.get_trash_entry(jid, trash_dir(), JOBS)
                self._json({"ok": True, "entry": result["entry"], "job": result["job"]})
                return
            if path == "/api/jobs":
                self._json({"ok": True, "jobs": job_summaries()})
                return
            if path.startswith("/api/jobs/"):
                jid = path[len("/api/jobs/"):].strip("/")
                job = load_job(jid)
                self._json({"ok": True, "job": job_detail(job)})
                return
            if path == "/api/export.csv":
                data = export_csv().encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", "attachment; filename=\"jobs.csv\"")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if path.startswith("/api/file/"):
                parts = path[len("/api/file/"):].split("/")
                if len(parts) != 2 or "." not in parts[1]:
                    self._json({"ok": False, "error": "not found"}, 404)
                    return
                jid, fn = parts
                if not safe_id(jid):
                    self._json({"ok": False, "error": "not found"}, 404)
                    return
                kind, ext = fn.rsplit(".", 1)
                if kind not in KIND_DIR or ext not in ("md", "html", "pdf"):
                    self._json({"ok": False, "error": "not found"}, 404)
                    return
                f = KIND_DIR[kind] / f"{jid}.{ext}"
                if not f.exists():
                    self._json({"ok": False, "error": "not found"}, 404)
                    return
                ct = {"md": "text/plain; charset=utf-8", "html": "text/html; charset=utf-8",
                      "pdf": "application/pdf"}[ext]
                extra = {"X-Content-Type-Options": "nosniff"}
                if ext == "html":
                    # SEC-07：恢复的 HTML 不可作为同源页面执行脚本；禁脚本 + 独立不透明来源。
                    extra["Content-Security-Policy"] = (
                        "sandbox; default-src 'none'; img-src data: blob:; "
                        "style-src 'unsafe-inline'; font-src data:"
                    )
                self._send(200, f.read_bytes(), ct, extra=extra)
                return
            self._json({"ok": False, "error": "not found"}, 404)
        except KeyError as e:
            self._json({"ok": False, "error": str(e)}, 404)
        except jpl.PlatformError as e:
            err_payload = {"ok": False, "error": str(e)}
            diag = getattr(e, "diagnostics", None)
            if diag:
                err_payload["diagnostics"] = diag
            self._json(err_payload, getattr(e, "status", 400))
        except jtrash.TrashError as e:
            self._json(_trash_error_payload(e), e.status)
        except Exception as e:  # noqa: BLE001
            self._json({"ok": False, "error": str(e)}, 500)

    def do_POST(self):
        try:
            if not self._guard_host():
                return
            if not self._guard_write_origin():
                return
            u = urllib.parse.urlsplit(self.path)
            path = u.path
            if path.startswith("/api/oracle/"):
                try:
                    data = self._read_json(max_bytes=1_000_000)
                except ValueError as exc:
                    self._json({"ok": False, "code": "bad_json", "error": str(exc)},
                               400, self._cors())
                    return
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                token_ok = bool(tok and secrets.compare_digest(str(tok), get_token()))
                query = urllib.parse.parse_qs(u.query, keep_blank_values=True)
                code, payload = jor.handle_api("POST", path, query, data, token_ok)
                self._json(payload, code, self._cors())
                return
            if path == "/api/almanac/interpret":
                try:
                    data = self._read_json(max_bytes=2048)
                except ValueError:
                    self._json({"ok": False, "error": '请求只接受 {"date":"YYYY-MM-DD"} 一个字段'},
                               400, self._cors())
                    return
                code, payload = jal.api_interpret(data)
                self._json(payload, code, self._cors())
                return
            if path in ("/api/jobs/trash", "/api/jobs/restore"):
                try:
                    data = self._read_json()
                except ValueError as exc:
                    self._json({"ok": False, "error": str(exc), "code": "bad_json"},
                               413, self._cors())
                    return
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "code": "forbidden",
                                "error": "操作令牌不对，请刷新工作台页面后再试"},
                               403, self._cors())
                    return
                try:
                    jid = str(data.get("id") or "")
                    if path == "/api/jobs/trash":
                        result = trash_job(jid)
                        self._json({
                            "ok": True, "id": result["id"], "trashed": True,
                            "trashed_at": result["trashed_at"],
                            "meta_written": bool(result.get("meta_written", True)),
                            "entry": result.get("entry"),
                            "warnings": list(result.get("warnings") or []),
                        }, 200, self._cors())
                    else:
                        result = restore_job(jid, on_conflict=str(data.get("on_conflict") or "abort"))
                        self._json({
                            "ok": True, "id": result["id"], "restored": True,
                            "already_active": bool(result.get("already_active")),
                            "on_conflict": result.get("on_conflict", "abort"),
                            "job": result.get("job"),
                            "url_conflicts": list(result.get("url_conflicts") or []),
                            "warnings": list(result.get("warnings") or []),
                        }, 200, self._cors())
                except jtrash.TrashError as exc:
                    self._json(_trash_error_payload(exc), exc.status, self._cors())
                    return
                return
            if path.startswith("/api/facts/"):
                try:
                    data = self._read_json()
                except PayloadTooLarge as exc:
                    self._json({"ok": False, "error": str(exc)}, 413, self._cors())
                    return
                except ValueError as exc:
                    self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                    return
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                try:
                    if path == "/api/facts/sync":
                        self._json(jfacts.sync_ledger(), 200, self._cors())
                        return
                    if path == "/api/facts/confirm":
                        fid = str(data.get("id") or "").strip()
                        if not fid:
                            raise jfacts.FactLedgerError("缺少事实 id。", 400)
                        confirmed = data.get("confirmed") if "confirmed" in data else None
                        if confirmed is not None and not isinstance(confirmed, bool):
                            raise jfacts.FactLedgerError("confirmed 必须是 true 或 false。", 400)
                        note = data.get("note") if "note" in data else None
                        self._json(jfacts.confirm_fact(fid, confirmed, note), 200, self._cors())
                        return
                    if path == "/api/facts/check":
                        jid = str(data.get("job_id") or "").strip() or None
                        record = bool(data.get("record"))
                        text = data.get("text")
                        if text is not None and not isinstance(text, str):
                            raise jfacts.FactLedgerError("text 必须是文字。", 400)
                        if text is not None and text.strip():
                            result = jfacts.check_text(text, job_id=jid, record=record)
                        else:
                            result = jfacts.check_resume(job_id=jid, record=record)
                        self._json(result, 200, self._cors())
                        return
                    self._json({"ok": False, "error": "not found"}, 404, self._cors())
                    return
                except jfacts.FactLedgerError as exc:
                    self._json({"ok": False, "error": str(exc)}, getattr(exc, "status", 400), self._cors())
                    return
            if path == "/api/backup/restore":
                try:
                    data = self._read_json(72_000_000)
                except PayloadTooLarge as exc:
                    self._json({"ok": False, "error": str(exc)}, 413, self._cors())
                    return
                except ValueError as exc:
                    self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                    return
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                try:
                    raw = base64.b64decode(str(data.get("data") or ""), validate=True)
                except Exception:
                    self._json({"ok": False, "error": "备份数据不是合法的 base64"}, 400, self._cors())
                    return
                try:
                    # 恢复备份会同时改写 data/jobs 与 data/trash：与岗位读改写串行化。
                    with jtrash.LOCK:
                        result = jops.restore_backup_zip(
                            raw, mode=str(data.get("mode") or "merge"),
                            dry_run=bool(data.get("dry_run")))
                except jops.BackupConflictError as exc:
                    self._json({"ok": False, "error": str(exc),
                                "code": "backup_active_trash_conflict",
                                "conflicts": list(exc.conflicts)},
                               409, self._cors())
                    return
                except jops.BackupError as exc:
                    self._json({"ok": False, "error": str(exc)},
                               getattr(exc, "status", 400), self._cors())
                    return
                self._json(result, 200, self._cors())
                return
            if path.startswith("/api/crm"):
                try:
                    data = self._read_json(12_000_000)
                except PayloadTooLarge as exc:
                    self._json({"ok": False, "error": str(exc)}, 413, self._cors())
                    return
                except ValueError as exc:
                    self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                    return
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                payload = jcrm.api_post(path[len("/api/crm"):], data)
                self._json(payload, jcrm.api_http_status(payload), self._cors())
                return
            if path.startswith("/api/onboarding/"):
                data = self._read_json()
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                if path == "/api/onboarding/dismiss":
                    self._json(jonb.mark_dismissed(bool(data.get("dismissed", True))), 200, self._cors())
                    return
                if path == "/api/onboarding/celebrated":
                    self._json(jonb.mark_celebrated(), 200, self._cors())
                    return
                self._json({"ok": False, "error": "not found"}, 404, self._cors())
                return
            if path in ("/api/evidence/run", "/api/evidence/delete", "/api/evidence/retry"):
                data = self._read_json()
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                try:
                    jid = str(data.get("job") or data.get("job_id") or "")
                    if path == "/api/evidence/run":
                        result = jev.run_assessment(jid)
                    elif path == "/api/evidence/retry":
                        result = jev.retry_requirement(jid, data.get("requirement_id") or data.get("rid") or "")
                    else:
                        result = jev.delete_assessment(jid)
                except jev.EvidenceError as exc:
                    self._json({"ok": False, "error": str(exc)}, getattr(exc, "status", 400), self._cors())
                    return
                self._json(result, 200, self._cors())
                return
            if path.startswith("/api/review/"):
                data = self._read_json()
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                action = path.rsplit("/", 1)[-1]
                # 审阅写操作不得改回收站岗位的定制简历 / 版式设置 / 导出 PDF。
                # 这些接口由 jrv 自己的锁保护，不走岗位锁：本地快动作（save/reject/
                # restore/settings 等）在岗位锁内二次确认；export 要拉起 Chrome（最长约
                # 80 秒），不能把慢任务包进岗位锁或 jrv 锁：export_pdf 内部按「短 T→R 准备
                # → 无锁 Chrome → 短 T→R 复核提交」执行，这里只做入口快拒。入口与提交之间
                # 若岗位被回收/恢复，或版本/设置/备份代际/目标 PDF 发生变化，提交前复核会
                # 取消导出并保留旧文件，不会写回旧稿。
                review_write = action not in ("get", "check", "preview", "facts")
                guard_jid = str(data.get("job") or data.get("job_id") or "").strip()
                if review_write and guard_jid and jtrash.is_trashed(trash_dir(), guard_jid):
                    self._json({"ok": False, "code": "job_trashed",
                                "error": "岗位 %s 在回收站里，不能写入审阅版本、设置或导出；请先从回收站恢复岗位。" % guard_jid},
                               409, self._cors())
                    return
                try:
                    if review_write and action != "export":
                        with jtrash.LOCK:
                            if guard_jid and jtrash.is_trashed(trash_dir(), guard_jid):
                                self._json({"ok": False, "code": "job_trashed",
                                            "error": "岗位 %s 在回收站里，不能写入审阅版本、设置或导出；请先从回收站恢复岗位。" % guard_jid},
                                           409, self._cors())
                                return
                            result = jrv.api_dispatch(action, body=data)
                    else:
                        result = jrv.api_dispatch(action, body=data)
                except jrv.ReviewError as exc:
                    self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                    return
                self._json(result, 200, self._cors())
                return
            if path == "/api/import-resume":
                q = urllib.parse.parse_qs(u.query)
                tok = (q.get("t") or [None])[0] or self.headers.get("X-Jobkit-Token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                try:
                    n = self._content_length(jrio.MAX_FILE_BYTES)
                except PayloadTooLarge:
                    self._json({"ok": False, "error": "文件太大，最多 20MB"}, 413, self._cors())
                    return
                except ValueError as exc:
                    self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                    return
                if n <= 0:
                    self._json({"ok": False, "error": "没有收到文件"}, 400, self._cors())
                    return
                try:
                    raw = self._read_exact(n)
                except ValueError as exc:
                    self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                    return
                name = (q.get("name") or ["简历.docx"])[0]
                try:
                    info = import_resume_bytes(name, raw)
                except (jrio.ResumeExtractError, ValueError) as exc:
                    self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                    return
                self._json({"ok": True, **info, "master_resume_ready": ja.master_resume_ready()},
                           200, self._cors())
                return
            if path == "/api/resumes/photo":
                q = urllib.parse.parse_qs(u.query)
                tok = (q.get("t") or [None])[0] or self.headers.get("X-Jobkit-Token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                rid = str((q.get("id") or [""])[0]).strip()
                if not rid:
                    self._json({"ok": False, "error": "缺少简历编号"}, 400, self._cors())
                    return
                try:
                    n = self._content_length(jrl.MAX_PHOTO_BYTES)
                except PayloadTooLarge as exc:
                    n = exc.length if exc.length is not None else jrl.MAX_PHOTO_BYTES + 1
                    # 先把不太离谱的超限请求体读掉再回 413：否则浏览器/测试客户端还在
                    # 上传时就被断开连接，只会看到 BrokenPipe 而不是 413 提示。
                    # 至多读 3 倍上限；0.3s 收不到新数据就停（只发了头、没发体也能立刻拿到 413）。
                    old_timeout = None
                    try:
                        old_timeout = self.connection.gettimeout()
                        self.connection.settimeout(0.3)
                        left = min(n, jrl.MAX_PHOTO_BYTES * 3)
                        while left > 0:
                            try:
                                chunk = self.rfile.read1(min(left, 65536))
                            except OSError:
                                break
                            if not chunk:
                                break
                            left -= len(chunk)
                    except Exception:
                        pass
                    finally:
                        if old_timeout is not None:
                            try:
                                self.connection.settimeout(old_timeout)
                            except Exception:
                                pass
                    self._json({"ok": False, "error": "照片太大，最多 5MB"}, 413, self._cors())
                    return
                except ValueError as exc:
                    self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                    return
                if n <= 0:
                    self._json({"ok": False, "error": "没有收到照片"}, 400, self._cors())
                    return
                try:
                    raw = self._read_exact(n)
                except ValueError as exc:
                    self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                    return
                fname = str((q.get("filename") or [""])[0] or "")
                try:
                    resume = jrl.set_photo(rid, raw, fname)
                except ValueError as exc:
                    self._json({"ok": False, "error": str(exc)}, getattr(exc, "status", 400), self._cors())
                    return
                self._json({"ok": True, "resume": resume, "library": jrl.list_resumes()},
                           200, self._cors())
                return
            if path == "/api/resumes/photo-remove":
                try:
                    data = self._read_json()
                except ValueError as exc:
                    self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                    return
                q = urllib.parse.parse_qs(u.query)
                tok = (q.get("t") or [None])[0] or self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                rid = str(data.get("id") or "").strip()
                try:
                    resume = jrl.remove_photo(rid)
                except ValueError as exc:
                    self._json({"ok": False, "error": str(exc)}, getattr(exc, "status", 400), self._cors())
                    return
                self._json({"ok": True, "resume": resume, "library": jrl.list_resumes()},
                           200, self._cors())
                return
            if path.startswith("/api/resumes/"):
                if path == "/api/resumes/import":
                    q = urllib.parse.parse_qs(u.query)
                    tok = (q.get("t") or [None])[0] or self.headers.get("X-Jobkit-Token")
                    if not tok or not secrets.compare_digest(str(tok), get_token()):
                        self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                        return
                    try:
                        n = self._content_length(jrio.MAX_FILE_BYTES)
                    except PayloadTooLarge:
                        self._json({"ok": False, "error": "文件太大，最多 20MB"}, 413, self._cors())
                        return
                    except ValueError as exc:
                        self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                        return
                    if n <= 0:
                        self._json({"ok": False, "error": "没有收到文件"}, 400, self._cors())
                        return
                    # 页面会同时传 filename（原文件名）和 name（用户起的简历名称）；
                    # 兼容旧调用只传 name 当文件名。
                    fname = (q.get("filename") or [""])[0]
                    display = (q.get("name") or [""])[0]
                    if not fname:
                        fname = display or "简历.docx"
                        display = ""
                    try:
                        raw = self._read_exact(n)
                    except ValueError as exc:
                        self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                        return
                    try:
                        resume = jrl.import_bytes(fname, raw, display)
                    except ValueError as exc:
                        self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                        return
                    self._json({"ok": True, "resume": resume, "library": jrl.list_resumes(),
                                "ai_configured": bool(ja.public_config().get("configured"))},
                               200, self._cors())
                    return
                data = self._read_json()
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                rid = str(data.get("id") or "")
                if path == "/api/resumes/parse":
                    started = time.monotonic()
                    model = ja.public_config().get("model") or ""
                    try:
                        resume, info = jrl.parse_resume(rid)
                    except Exception as exc:
                        ja.log_call({"kind": "resume_parse", "model": model, "ok": False,
                                     "latency_ms": int((time.monotonic() - started) * 1000),
                                     "error": str(exc)[:300]})
                        raise
                    usage = info.get("usage") or {}
                    ja.log_call({"kind": "resume_parse", "model": info.get("model") or model, "ok": True,
                                 "latency_ms": info.get("latency_ms", 0),
                                 "prompt_tokens": usage.get("prompt_tokens"),
                                 "completion_tokens": usage.get("completion_tokens")})
                    self._json({"ok": True, "resume": resume, "library": jrl.list_resumes(),
                                "warnings": info.get("warnings") or [], "model": info.get("model", ""),
                                "usage": usage, "latency_ms": info.get("latency_ms", 0)},
                               200, self._cors())
                    return
                if path == "/api/resumes/save":
                    if data.get("structured") is not None:
                        resume = jrl.save_resume(rid, str(data.get("name") or ""),
                                                 structured=data.get("structured"))
                    else:
                        # 兼容旧版整篇 Markdown 的调用
                        resume = jrl.save_resume(rid, str(data.get("name") or ""),
                                                 online_md=str(data.get("online_md") or ""))
                    self._json({"ok": True, "resume": resume, "library": jrl.list_resumes()}, 200, self._cors())
                    return
                if path == "/api/resumes/activate":
                    resume = jrl.set_active(rid)
                    self._json({"ok": True, "resume": resume, "library": jrl.list_resumes()}, 200, self._cors())
                    return
                if path == "/api/resumes/delete":
                    lib = jrl.delete_resume(rid)
                    self._json({"ok": True, "library": lib}, 200, self._cors())
                    return
                self._json({"ok": False, "error": "not found"}, 404, self._cors())
                return
            if path == "/api/capture":
                data = self._read_json()
                tok = (urllib.parse.parse_qs(u.query).get("t") or [None])[0] \
                    or self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "采集令牌不对，请从工作台页面重新获取书签"}, 403, self._cors())
                    return
                payload = {k: data.get(k, "") for k in ("url", "title", "company", "location", "salary",
                                                         "text", "source", "posted_at")}
                job, existed = capture(payload)
                self._json({"ok": True, "existed": existed, "job": job_summary(job)}, 200, self._cors())
                return
            if path == "/api/stories":
                data = self._read_json()
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                action = str(data.get("action") or "save")
                if action == "save":
                    story = save_story(data.get("story") or {})
                    self._json({"ok": True, "story": story, "stories": load_stories()}, 200, self._cors())
                    return
                if action == "delete":
                    delete_story(str(data.get("id") or ""))
                    self._json({"ok": True, "stories": load_stories()}, 200, self._cors())
                    return
                raise ValueError("未知的故事库操作")
            if path.startswith("/api/screening/"):
                data = self._read_json()
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                if path == "/api/screening/start":
                    loads = data.get("loads")
                    if loads is None:
                        loads = 3
                    run = screening_start(str(data.get("tab_id") or ""), loads)
                    self._json({"ok": True, "run": run}, 200, self._cors())
                    return
                if path == "/api/screening/import":
                    job, existed, run = screening_import(str(data.get("run_id") or ""),
                                                           str(data.get("item_id") or ""))
                    self._json({"ok": True, "existed": existed, "job": job_summary(job), "run": run},
                               200, self._cors())
                    return
                if path == "/api/screening/deepen":
                    try:
                        run = jfd.start(str(data.get("run_id") or ""), data.get("ids") or None)
                    except jfd.DeepError as exc:
                        self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                        return
                    except KeyError:
                        self._json({"ok": False, "error": "找不到这条初筛记录"}, 404, self._cors())
                        return
                    self._json({"ok": True, "run": run}, 200, self._cors())
                    return
                self._json({"ok": False, "error": "not found"}, 404, self._cors())
                return
            if path.startswith("/api/jobs/update/"):
                data = self._read_json()
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                site = urllib.parse.unquote(path[len("/api/jobs/update/"):]).strip("/")
                try:
                    result = jup.update_site(site)
                except jup.UpdateError as exc:
                    self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                    return
                except Exception as exc:  # noqa: BLE001
                    self._json({"ok": False, "error": "更新失败：" + str(exc)}, 400, self._cors())
                    return
                self._json(result, 200, self._cors())
                return
            if path.startswith("/api/search/"):
                data = self._read_json()
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                if path == "/api/search/prefs":
                    prefs = save_search_prefs(data)
                    self._json({"ok": True, "prefs": prefs}, 200, self._cors())
                    return
                if path == "/api/search/nl":
                    current = data.get("current") if isinstance(data.get("current"), dict) else None
                    res = jsnl.parse_request(str(data.get("text") or ""), current)
                    self._json({"ok": True, **res}, 200, self._cors())
                    return
                if path == "/api/search/run":
                    prefs = data.get("prefs") if isinstance(data.get("prefs"), dict) else None
                    run = jsr.start(prefs)
                    self._json({"ok": True, "run": run}, 200, self._cors())
                    return
                if path == "/api/search/import":
                    added, existed, run = jsr.import_selected(str(data.get("run_id") or ""),
                                                              data.get("ids") or [])
                    self._json({"ok": True, "imported": added, "existed": existed, "run": run},
                               200, self._cors())
                    return
                if path == "/api/search/screen":
                    srun = jsr.screen_selected(str(data.get("run_id") or ""), data.get("ids") or [])
                    self._json({"ok": True, "run": jscr.summary(srun)}, 200, self._cors())
                    return
                if path == "/api/search/exclude":
                    res = jsr.mark_excluded(str(data.get("run_id") or ""),
                                            str(data.get("item_id") or ""),
                                            str(data.get("reason") or ""))
                    self._json({"ok": True, **res}, 200, self._cors())
                    return
                if path == "/api/search/exclude/remove":
                    res = jsr.remove_exclusion(str(data.get("exclusion_id") or ""),
                                               str(data.get("run_id") or ""))
                    self._json({"ok": True, **res}, 200, self._cors())
                    return
                self._json({"ok": False, "error": "not found"}, 404, self._cors())
                return
            m = re.match(r"^/api/jobs/([^/]+)/fetch-jd$", path)
            if m:
                data = self._read_json()
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                jid = urllib.parse.unquote(m.group(1))
                try:
                    detail = jsr.fetch_job_jd(jid)
                except Exception as exc:  # noqa: BLE001
                    self._json({"ok": False, "error": str(exc)}, 400, self._cors())
                    return
                self._json({"ok": True, "job": detail}, 200, self._cors())
                return
            if path.startswith("/api/ai/"):
                data = self._read_json()
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                if path == "/api/ai/config":
                    if data.get("action") == "clear":
                        cfg = ja.clear_config()
                    elif data.get("action") == "clear_key":
                        cfg = ja.save_config({"clear_key": True})
                    else:
                        cfg = ja.save_config(data)
                    self._json({"ok": True, "config": cfg, "log": ja.read_log(8)}, 200, self._cors())
                    return
                if path == "/api/ai/test":
                    overrides = {k: data.get(k) for k in ("base_url", "model", "api_key") if data.get(k)}
                    r = ja.test_connection(overrides)
                    self._json({"ok": True, **r}, 200, self._cors())
                    return
                if path == "/api/ai/stream":
                    self._ai_stream_response(data)
                    return
                if path == "/api/ai/run":
                    jid = str(data.get("id") or "")
                    kind = str(data.get("kind") or "")
                    job_model = ja.public_config().get("model") or ""
                    started = time.monotonic()
                    ai_started_at = dt.datetime.now().astimezone().isoformat(timespec="microseconds")
                    try:
                        job_for_ai = job_detail(load_job(jid))
                        res = ja.run_ai(kind, job_for_ai)
                        applied = apply_ai_result(jid, kind, res, ai_started_at=ai_started_at)
                    except Exception as exc:
                        ja.log_call({"kind": kind, "job_id": jid, "model": job_model, "ok": False,
                                     "latency_ms": int((time.monotonic() - started) * 1000),
                                     "error": str(exc)[:300]})
                        raise
                    usage = res.get("usage") or {}
                    ja.log_call({"kind": kind, "job_id": jid, "model": res.get("model") or job_model,
                                 "ok": True, "latency_ms": res.get("latency_ms", 0),
                                 "prompt_tokens": usage.get("prompt_tokens"),
                                 "completion_tokens": usage.get("completion_tokens")})
                    warnings = list(res.get("warnings") or []) + list(applied.get("warnings") or [])
                    self._json({"ok": True, "kind": kind, "label": res.get("label", kind),
                                "model": res.get("model", ""), "job": applied["job"],
                                "meta": applied.get("meta"), "warnings": warnings,
                                "usage": usage, "latency_ms": res.get("latency_ms", 0)},
                               200, self._cors())
                    return
                self._json({"ok": False, "error": "not found"}, 404, self._cors())
                return
            if path.startswith("/api/browser/"):
                data = self._read_json()
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"}, 403, self._cors())
                    return
                if path == "/api/browser/start":
                    allow = data.get("allow_no_sandbox") is True
                    try:
                        jb.ensure_browser(DATA, browser_preferred_port(), allow_no_sandbox=allow)
                    except jb.BrowserError as exc:
                        payload = {"ok": False, "error": str(exc),
                                   "code": getattr(exc, "code", "") or "browser_start_failed"}
                        if getattr(exc, "can_retry_compat", False):
                            payload["can_retry_compat"] = True
                        self._json(payload, 400, self._cors())
                        return
                    self._json(browser_status_payload(), 200, self._cors())
                    return
                if path == "/api/browser/open":
                    jid = str(data.get("id") or "")
                    if jid:
                        job = load_job(jid)
                        url = (job.get("url") or "").strip()
                        if not url.startswith(("http://", "https://")):
                            raise ValueError("这个岗位没有可打开的 http(s) 原链接，请先在右侧补上原链接")
                    else:
                        url = str(data.get("url") or "").strip()
                        if not url.startswith(("http://", "https://")):
                            raise ValueError("只能打开 http:// 或 https:// 开头的链接")
                    sess = jb.get_session(DATA) or jb.ensure_browser(DATA, browser_preferred_port())
                    tab = jb.new_tab(int(sess["port"]), url)
                    self._json({"ok": True, "tab": tab}, 200, self._cors())
                    return
                if path == "/api/browser/capture":
                    job, existed = browser_capture_job(str(data.get("tab_id") or ""))
                    self._json({"ok": True, "existed": existed, "job": job_summary(job)}, 200, self._cors())
                    return
                if path == "/api/browser/fill":
                    jid = str(data.get("id") or "")
                    report = browser_fill_job(jid, str(data.get("tab_id") or ""))
                    self._json({"ok": True, "report": report, "job": job_detail(load_job(jid))},
                               200, self._cors())
                    return
                self._json({"ok": False, "error": "not found"}, 404, self._cors())
                return
            if path.startswith("/api/platforms/"):
                data = self._read_json()
                tok = self.headers.get("X-Jobkit-Token") or data.get("token")
                if not tok or not secrets.compare_digest(str(tok), get_token()):
                    self._json({"ok": False, "error": "操作令牌不对，请刷新工作台页面后再试"},
                               403, self._cors())
                    return
                if path == "/api/platforms/open":
                    self._json(jpl.open_search(
                        str(data.get("platform") or ""),
                        str(data.get("keyword") or ""),
                        str(data.get("city") or ""),
                        preferred_port=browser_preferred_port(),
                    ), 200, self._cors())
                    return
                if path == "/api/platforms/collect":
                    run = jpl.collect_from_tab(
                        str(data.get("platform") or ""),
                        tab_id=str(data.get("tab_id") or ""),
                        keyword=str(data.get("keyword") or ""),
                        city=str(data.get("city") or ""),
                        scrolls=data.get("scrolls", jpl.DEFAULT_SCROLLS),
                    )
                    self._json({"ok": True, "run": run}, 200, self._cors())
                    return
                if path == "/api/platforms/import":
                    ids = data.get("ids")
                    if not isinstance(ids, list):
                        raise jpl.PlatformError("ids 必须是记录 id 的数组。")
                    result = jpl.import_selected(str(data.get("run_id") or ""), ids)
                    self._json({"ok": True, **result}, 200, self._cors())
                    return
                if path == "/api/platforms/delete":
                    deleted = jpl.delete_run(str(data.get("run_id") or ""))
                    self._json({"ok": True, "deleted": deleted}, 200, self._cors())
                    return
                self._json({"ok": False, "error": "not found"}, 404, self._cors())
                return
            self._json({"ok": False, "error": "not found"}, 404)
        except jtrash.JobTrashedError as e:
            # 必须先于 KeyError（它是 KeyError 子类），否则 409 永远到不了。
            self._json({"ok": False, "code": "job_trashed", "error": str(e)},
                       409, self._cors())
        except KeyError as e:
            self._json({"ok": False, "error": str(e)}, 404, self._cors())
        except ja.AIError as e:
            self._json({"ok": False, "error": str(e)}, getattr(e, "status", 400), self._cors())
        except jb.BrowserError as e:
            self._json({"ok": False, "error": str(e)}, 400, self._cors())
        except jpl.PlatformError as e:
            err_payload = {"ok": False, "error": str(e)}
            diag = getattr(e, "diagnostics", None)
            if diag:
                err_payload["diagnostics"] = diag
            self._json(err_payload, getattr(e, "status", 400), self._cors())
        except jtrash.TrashError as e:
            self._json(_trash_error_payload(e), e.status, self._cors())
        except ValueError as e:
            self._json({"ok": False, "error": str(e)}, 400, self._cors())
        except Exception as e:  # noqa: BLE001
            self._json({"ok": False, "error": str(e)}, 500, self._cors())

    def do_DELETE(self):
        try:
            if not self._guard_host():
                return
            if not self._guard_write_origin():
                return
            u = urllib.parse.urlsplit(self.path)
            path = u.path
            if not path.startswith("/api/oracle/"):
                # 回收站等其它 API 从未提供 DELETE；保持原 501 契约，绝不清空。
                self.send_error(501, "Unsupported method ('DELETE')")
                return
            tok = self.headers.get("X-Jobkit-Token")
            token_ok = bool(tok and secrets.compare_digest(str(tok), get_token()))
            query = urllib.parse.parse_qs(u.query, keep_blank_values=True)
            code, payload = jor.handle_api("DELETE", path, query, {}, token_ok)
            self._json(payload, code, self._cors())
        except Exception as e:  # noqa: BLE001
            self._json({"ok": False, "error": str(e)}, 500, self._cors())

    def do_PUT(self):
        try:
            if not self._guard_host():
                return
            if not self._guard_write_origin():
                return
            path = urllib.parse.urlsplit(self.path).path
            if not path.startswith("/api/jobs/"):
                self._json({"ok": False, "error": "not found"}, 404)
                return
            jid = path[len("/api/jobs/"):].strip("/")
            data = self._read_json()
            job = update_job(jid, data)
            self._json({"ok": True, "job": job_detail(job)})
        except KeyError as e:
            self._json({"ok": False, "error": str(e)}, 404)
        except jtrash.TrashError as e:
            self._json(_trash_error_payload(e), e.status)
        except ValueError as e:
            self._json({"ok": False, "error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001
            self._json({"ok": False, "error": str(e)}, 500)


def _can_bind(port: int) -> bool:
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def serve(port: int = 8765, open_browser: bool = False):
    ensure_dirs()
    get_token()
    if not _can_bind(port):
        print(f"端口 {port} 已被占用。先关掉占用它的程序（可能是另一个求职工作台），或换端口：python3 jobkit.py serve --port 8766", flush=True)
        sys.exit(1)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}"
    print("=" * 56, flush=True)
    print("  求职工作台已启动", flush=True)
    print(f"  打开：{url}", flush=True)
    print("  按 Ctrl+C 停止。所有数据只保存在 ./data/ 里。", flush=True)
    print("=" * 56, flush=True)
    if open_browser:
        threading.Timer(0.7, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。", flush=True)
    finally:
        httpd.server_close()


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------

def cmd_add(args):
    text = ""
    if args.text:
        text = args.text
    elif args.text_file:
        text = Path(args.text_file).read_text(encoding="utf-8")
    payload = {"url": args.url or "", "text": text, "title": args.title or "",
               "company": args.company or "", "location": args.location or "",
               "salary": args.salary or "", "source": args.source or "",
               "posted_at": getattr(args, "posted_at", "") or ""}
    job, existed = capture(payload)
    print(f"{'已存在' if existed else '已新增'} {job['id']}  {job['title']}  ({job.get('source', '')})")
    print(f"JD {len(job.get('jd') or '')} 字 · 状态 {job.get('status')}")


def cmd_list(args):
    jobs = job_summaries()
    if args.status:
        jobs = [j for j in jobs if j.get("status") == args.status]
    if getattr(args, "rule", "") == "view":
        jobs = [j for j in jobs if (j.get("screen") or {}).get("decision") != "exclude"]
    elif getattr(args, "rule", "") in ("review", "exclude", "pass"):
        jobs = [j for j in jobs if (j.get("screen") or {}).get("decision") == args.rule]
    if not jobs:
        print("（空）")
        return
    print(f"{'ID':<21} {'状态':<6} {'粗筛':<6} {'分':>3}  {'岗位':<26} {'公司':<20} 更新时间")
    for j in jobs:
        scr = j.get("screen") or {}
        label = {"exclude": "排除", "review": "待确认", "pass": "通过"}.get(scr.get("decision"), "—")
        if scr.get("overridden"):
            label = "放行"
        print(f"{j['id']:<21} {j.get('status', ''):<6} {label:<6} {str(j.get('score') or ''):>3}  "
              f"{(j.get('title') or '')[:24]:<26} {(j.get('company') or '')[:18]:<20} {(j.get('updated_at') or '')[:16]}")


def cmd_show(args):
    job = load_job(args.id)
    if args.json:
        print(json.dumps(job_detail(job), ensure_ascii=False, indent=2))
        return
    print(f"# {job.get('title', '')}  [{job.get('status')}] 评分 {job.get('score', '-')} · {job.get('verdict', '-')}")
    print(f"{job.get('company', '')} · {job.get('location', '')} · {job.get('salary', '')} · {job.get('source', '')}")
    print(f"链接: {job.get('url', '')}")
    print(f"ID: {job.get('id')}")
    print(f"发布时间: {job.get('posted_at') or '未知'} · 首次采集: {job.get('first_seen_at') or job.get('created_at', '')}")
    scr = screen_job(job)
    print("粗筛: " + {"exclude": "排除", "review": "待确认", "pass": "通过"}.get(scr["decision"], scr["decision"])
          + ("（已手动放行）" if scr.get("overridden") else ""))
    for r in scr.get("reasons") or []:
        print("  [排除] " + r)
    for r in scr.get("warnings") or []:
        print("  [待确认] " + r)
    dup = dedupe_map().get(job["id"]) or []
    if dup:
        print("疑似重复: " + " ".join(dup))
    print("\n## JD\n" + (job.get("jd") or ""))
    for kind in ARTIFACT_KINDS:
        md = read_artifact(job["id"], kind)
        if md:
            print(f"\n## {kind}\n" + md)


def cmd_update(args):
    patch = {}
    for k in ("title", "company", "location", "salary", "status", "verdict", "notes", "posted_at"):
        v = getattr(args, k, None)
        if v is not None:
            patch[k] = v
    if args.score is not None:
        patch["score"] = args.score
    if args.tags is not None:
        patch["tags"] = args.tags
    if args.note:
        job = load_job(args.id)
        add_event(job, args.note)
        save_job(job)
    if getattr(args, "rule_override", None) is not None:
        patch["rule_override"] = args.rule_override == "1"
    job = update_job(args.id, patch)
    print(f"已更新 {job['id']}：状态={job.get('status')} 评分={job.get('score')} 结论={job.get('verdict') or '-'}")


def import_resume_bytes(filename: str, raw: bytes) -> dict:
    """上传一份简历到在线简历库；当前在线简历同步到 profile/主简历.md。"""
    info = jrl.import_bytes(filename, raw)
    return {"chars": info["chars"], "filename": info["source_filename"],
            "stored": "profile/resume_library", "resume_id": info["id"]}


def cmd_import_resume(args):
    src = Path(args.file).expanduser()
    if not src.exists():
        print("找不到文件：" + str(src))
        sys.exit(1)
    try:
        info = import_resume_bytes(src.name, src.read_bytes())
    except Exception as e:  # noqa: BLE001
        print("导入失败：" + str(e))
        sys.exit(1)
    print(f"已加入简历库：{info['chars']} 字，编号 {info['resume_id']}（当前在线简历已设为这一份）")
    print("提醒：这份简历可能还有时间线/数字需要本人确认；可用 /resumes 页面让 AI 拆成在线简历并手动微调。")


def cmd_render(args):
    out = render_resume(args.id, pdf=args.pdf)
    for k, v in out.items():
        print(k, v)
    print("文件已写入；可在工作台岗位详情页下载。")


def _load_sources():
    p = PROFILE / "sources.json"
    data = read_json(p, None)
    if not data:
        ex = PROFILE / "sources.example.json"
        if ex.is_file():
            print(f"还没有 {p}。复制一份示例再填：cp {ex} {p}")
        else:
            print(f"还没有 {p}。请手动创建，最小示例：")
            print('  {"sources": [{"name": "公司招聘页", "url": "https://example.com/careers"}]}')
        return []
    items = data.get("sources") if isinstance(data, dict) else data
    return items or []


def cmd_scan(args):
    cfg = load_config()
    kws = [k.lower() for k in cfg.get("scan_keywords") or []]
    sources = _load_sources()
    if not sources:
        return
    known = {normalize_url(j.get("url") or "") for j in list_jobs()}
    for s in sources:
        name = s.get("name") or s.get("url", "")
        url = s.get("url", "")
        print(f"\n## {name}  {url}")
        try:
            fp = fetch_page(url)
        except Exception as e:  # noqa: BLE001
            print("  抓取失败：" + str(e)[:200])
            continue
        links = extract_links(fp["html"], fp["url"])
        cands = []
        for text, href in links:
            if any(k in (text + " " + href).lower() for k in kws):
                if normalize_url(href) not in known:
                    cands.append((text, href))
        print(f"  页面 {len(fp['html'])} 字节 · 候选新链接 {len(cands)} 个")
        for text, href in cands[:30]:
            print("   -", (text or "(无标题)")[:50], href)
        if args.add:
            n = 0
            for text, href in cands:
                if n >= args.limit:
                    break
                try:
                    res = fetch_page(href)
                    if len(res["text"]) < 200:
                        continue
                    job, existed = capture({"url": href, "text": res["text"],
                                            "title": text or clean_doc_title(res.get("title") or ""),
                                            "source": derive_source(href)})
                    if not existed:
                        n += 1
                        print(f"  + {job['id']} {job['title']} ({len(job['jd'])} 字)")
                except Exception as e:  # noqa: BLE001
                    print("  跳过", href, str(e)[:80])
            print(f"  新增 {n} 个（每个岗位仍需要评估）")


def cmd_funnel(args):
    f = funnel_stats()
    print("投递漏斗（按你记录的状态时间线；到过后面阶段也算前面已达成）")
    for step in f["steps"]:
        tail = "" if step["key"] == "total" else f"  ← 较上一步 {step['rate_from_prev']}%"
        print(f"  {step['label']:<6} {step['count']:>3}{tail}")
    if f["by_source"]:
        print("\n按来源：")
        for row in f["by_source"]:
            rate = "—" if row["reply_rate"] is None else f"{row['reply_rate']}%"
            print(f"  {row['name']:<12} 入库 {row['total']:>2} · 投递 {row['applied']:>2} · 回复 {row['replied']:>2} · 面试 {row['interview']:>2} · Offer {row['offer']} · 回复率 {rate}")


def cmd_browser(args):
    """启动（或复用）受控 Chrome。登录状态存在 data/browser-profile 中。"""
    sess = jb.ensure_browser(DATA, browser_preferred_port(), start_url=args.url or "",
                             allow_no_sandbox=bool(getattr(args, "allow_no_sandbox", False)))
    print("受控浏览器已启动（调试端口 %s）。" % sess["port"])
    if sess.get("launch_mode") == "no-sandbox":
        print("警告：当前为兼容模式，Chrome 沙箱已禁用。仅在标准模式持续失败时临时使用；"
              "下次若不再明确允许兼容模式，会先尝试标准模式。")
    print("专用资料目录：%s" % sess.get("profile", ""))
    print("登录状态会保留；下次可以从工作台直接继续。")
    print("招聘平台登录页面：http://127.0.0.1:%s/browser" % args.port)
    if args.url:
        print("已新开标签页：%s" % args.url)


def build_parser():
    p = argparse.ArgumentParser(description="求职工作台 JobKit — 本地 JD 采集 / 投递追踪")
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("serve", help="启动本地工作台")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    sp.set_defaults(func=lambda a: serve(a.port, a.open))

    sp = sub.add_parser("add", help="添加一个岗位（链接或文本）")
    sp.add_argument("--url", default="")
    sp.add_argument("--text", default="")
    sp.add_argument("--text-file", default="")
    sp.add_argument("--title", default="")
    sp.add_argument("--company", default="")
    sp.add_argument("--location", default="")
    sp.add_argument("--salary", default="")
    sp.add_argument("--source", default="")
    sp.add_argument("--posted-at", default="", help="招聘页上的发布/更新日期，YYYY-MM-DD")
    sp.set_defaults(func=cmd_add, _needs_args=False)

    sp = sub.add_parser("list", help="列出岗位")
    sp.add_argument("--status", default="")
    sp.add_argument("--rule", default="all", choices=["all", "view", "pass", "review", "exclude"],
                    help="view=排除硬筛掉的；pass/review/exclude 按粗筛结论过滤")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("show", help="看岗位详情")
    sp.add_argument("id")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_show)

    sp = sub.add_parser("update", help="更新岗位字段")
    sp.add_argument("id")
    sp.add_argument("--title", default=None)
    sp.add_argument("--company", default=None)
    sp.add_argument("--location", default=None)
    sp.add_argument("--salary", default=None)
    sp.add_argument("--status", default=None)
    sp.add_argument("--score", type=int, default=None)
    sp.add_argument("--verdict", default=None)
    sp.add_argument("--tags", default=None, help="逗号分隔")
    sp.add_argument("--notes", default=None)
    sp.add_argument("--note", default=None, help="追加一条事件记录")
    sp.add_argument("--posted-at", default=None, help="发布/更新日期，YYYY-MM-DD；空字符串清除")
    sp.add_argument("--rule-override", choices=["0", "1"], default=None,
                    help="1=忽略粗筛规则放行；0=恢复按规则判断")
    sp.set_defaults(func=cmd_update)

    sp = sub.add_parser("import-resume", help="导入主简历")
    sp.add_argument("file")
    sp.set_defaults(func=cmd_import_resume)

    sp = sub.add_parser("render", help="渲染定制简历 HTML / PDF")
    sp.add_argument("id")
    sp.add_argument("--pdf", action="store_true")
    sp.set_defaults(func=cmd_render)

    sp = sub.add_parser("scan", help="扫描 profile/sources.json 中的招聘列表页")
    sp.add_argument("--add", action="store_true")
    sp.add_argument("--limit", type=int, default=10)
    sp.set_defaults(func=cmd_scan)

    sp = sub.add_parser("browser", help="启动受控 Chrome（登录状态存在本机）")
    sp.add_argument("--url", default="", help="同时新开这个网址")
    sp.add_argument("--port", type=int, default=8765, help="工作台端口（只用于提示访问地址）")
    sp.add_argument("--allow-no-sandbox", action="store_true",
                    help="本次明确允许兼容模式（禁用 Chrome 沙箱）；默认失败即停止，不自动降级")
    sp.set_defaults(func=cmd_browser)

    sp = sub.add_parser("funnel", help="看投递漏斗与按来源的回复率")
    sp.set_defaults(func=cmd_funnel)
    return p


def main():
    parser = build_parser()
    if len(sys.argv) < 2:
        parser.print_help()
        return
    args = parser.parse_args()
    if not getattr(args, "func", None):
        parser.print_help()
        return
    ensure_dirs()
    try:
        args.func(args)
    except KeyboardInterrupt:
        print("\n已中断。")
    except jb.BrowserError as e:
        print("错误：" + str(e))
        sys.exit(1)
    except (KeyError, ValueError) as e:
        print("错误：" + str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
