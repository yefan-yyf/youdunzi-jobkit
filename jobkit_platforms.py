#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""jobkit_platforms — 猎聘 / 智联招聘 / 前程无忧 搜索列表的只读采集（Python 3.9+ 标准库）。

设计边界
--------
* 只读取「受控 Chrome」里用户自己打开并登录好的**搜索结果列表页**。
* 只做 DOM 文本读取和少量向下滚动；不点卡片、不点「立即沟通」、不投递、不登录、不碰验证码。
* 抓到的每条记录保留 ``raw_text``（页面原文）和 ``url``（原始链接）供用户复核。
* 预览结果由用户勾选后才通过 ``import_selected()`` 进入 jobkit 的岗位库。
* 抓取记录存到 ``data/platform_runs/pl-*.json``；不保存 cookie / token / 整页 HTML。

独立使用::

    import jobkit_platforms as jpl
    print(jpl.build_search_url("liepin", "抖音运营", "上海"))
    run = jpl.collect_from_tab("liepin", tab_id="<CDP 标签页 id>")

在 jobkit.py 的接入方法与使用说明见 README 的「多平台」章节。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import jobkit_browser as jb
import jobkit_trash as jtrash

BASE = Path(__file__).resolve().parent
DATA_DIR = BASE / "data"
RUNS_DIR_NAME = "platform_runs"
MAX_RECORDS = 80
MAX_SCROLLS = 3
DEFAULT_SCROLLS = 1

NO_CARDS_MESSAGE = "页面没匹配到岗位卡片，先确认在搜索结果列表页并已登录。"
CHALLENGE_MESSAGE = (
    "检测到登录/验证码/安全验证页面：请在受控 Chrome 里自己登录或完成验证码，"
    "回到搜索结果列表页后再点「读取当前页」（本工具不会绕过验证码）。"
    + NO_CARDS_MESSAGE
)

# 只用于「从原文猜地点」和大城市判断；不是隐私，也不代表平台城市编码。
CITY_NAMES: List[str] = [
    "北京", "上海", "广州", "深圳", "杭州", "成都", "重庆", "南京", "武汉", "苏州",
    "西安", "天津", "郑州", "长沙", "青岛", "宁波", "合肥", "福州", "厦门", "济南",
    "大连", "沈阳", "无锡", "东莞", "佛山", "珠海", "昆明", "贵阳", "南宁", "海口",
    "太原", "石家庄", "哈尔滨", "长春", "南昌", "兰州", "乌鲁木齐", "呼和浩特",
    "银川", "西宁", "拉萨", "常州", "嘉兴", "绍兴", "金华", "温州", "泉州", "烟台",
]

_CITY_RE = re.compile(
    "(?:" + "|".join(re.escape(c) for c in sorted(CITY_NAMES, key=len, reverse=True))
    + r")(?:市)?(?:[·•・\-—－]\s*[^\s|,，/]{1,12})?"
)

_SALARY_RE = re.compile(
    r"(?:\d+(?:\.\d+)?\s*[-–—~～至]\s*\d+(?:\.\d+)?\s*(?:[kK千万]|元)"
    r"(?:\s*/\s*(?:天|时|小时|月|年))?(?:\s*[·・]\s*\d+\s*薪)?"
    r"|\d+(?:\.\d+)?\s*(?:[kK千万]|元)(?:\s*/\s*(?:天|时|小时|月|年))?(?:\s*[·・]\s*\d+\s*薪)?"
    r"|面议|薪资面议)",
    re.I,
)
_EXP_RE = re.compile(
    r"(?:\d+\s*[-–—~至]\s*\d+\s*年(?:\s*以上)?|\d+\s*年(?:以内|以上)?"
    r"|应届生|应届毕业生|在校生?|经验不限|无经验|无需经验|实习)"
)
_DEGREE_RE = re.compile(r"(博士|硕士|本科|大专|专科|高中|中专|中技|初中|学历不限|不限学历)")
_COMPANY_RE = re.compile(
    r"([\u4e00-\u9fa5A-Za-z0-9（）()·&]{2,32}"
    r"(?:有限责任公司|股份有限公司|有限公司|公司|集团|事务所|研究院|研究所|工作室|银行|证券|保险|医院|学校|大学|学院))"
)

_TAG_NOISE = {
    "立即沟通", "在线沟通", "投递简历", "收藏", "举报", "展开", "更多", "查看详情",
    "点击查看", "申请", "分享", "聊一聊", "继续聊", "立即投递",
}

# ---------------------------------------------------------------------------
# 平台清单与搜索 URL（纯配置，可测试）
# ---------------------------------------------------------------------------

PLATFORMS: List[Dict[str, Any]] = [
    {
        "key": "liepin",
        "name": "猎聘",
        "source": "猎聘",
        "homepage": "https://www.liepin.com/",
        "domains": ["liepin.com"],
        "note": "中高端招聘 · 只读搜索列表",
        "search_url": "https://www.liepin.com/zhaopin/",
        "keyword_param": "key",
        "city_param": "dqs",
        # 已核验的常见城市 dq 编码；没收录的城市会把城市词追加到关键词里。
        "city_codes": {
            "北京": "010", "上海": "020", "天津": "030", "广州": "050020",
            "深圳": "050090", "南京": "060020", "杭州": "070020", "合肥": "080020",
            "福州": "090020", "成都": "280020",
        },
        "all_city_code": "",
        "link_patterns": [r"/job/\d+\.shtml"],
        "selectors": {
            "title": [".job-title", ".job-title-box .job-title", "[class*='job-title']"],
            "company": [".company-name", "[class*='company-name']", "a[href*='/company/']"],
            "salary": [".job-salary", "[class*='job-salary']"],
            "location": [".job-dq-box", "[class*='job-dq']", "[class*='location']"],
            "experience": [".job-qualifications span", "[class*='job-experience']", "[class*='experience']"],
            "degree": [".job-qualifications span", "[class*='job-degree']", "[class*='education']"],
            "tags": [".job-labels .tag", ".labels-tag", ".job-label-list span"],
        },
    },
    {
        "key": "zhaopin",
        "name": "智联招聘",
        "source": "智联招聘",
        "homepage": "https://www.zhaopin.com/",
        "domains": ["zhaopin.com"],
        "note": "综合招聘 · 只读搜索列表",
        "search_url": "https://sou.zhaopin.com/",
        "keyword_param": "kw",
        "city_param": "jl",
        "city_codes": {
            "北京": "530", "上海": "538", "广州": "763", "深圳": "765", "天津": "531",
            "成都": "801", "杭州": "653", "武汉": "736", "南京": "635", "苏州": "639",
            "西安": "854", "大连": "600",
        },
        "all_city_code": "489",
        "link_patterns": [r"^/jobdetail/", r"^/[A-Za-z0-9_-]{10,}\.htm", r"^/job/"],
        "selectors": {
            "title": [".jobinfo__name", ".jobinfo__jobname", "[class*='job-name']", "[class*='jobinfo__name']"],
            "company": [".companyinfo__name", ".companyinfo__name__text", "[class*='company-name']"],
            "salary": [".jobinfo__salary", "[class*='salary']"],
            "location": [".jobinfo__other-info-item", "[class*='jobinfo__city']", "[class*='location']"],
            "experience": [".jobinfo__other-info-item", "[class*='jobinfo__exp']", "[class*='experience']"],
            "degree": [".jobinfo__other-info-item", "[class*='jobinfo__edu']", "[class*='education']"],
            "tags": [".jobinfo__tag", ".skill__item", "[class*='job-tag']"],
        },
    },
    {
        "key": "51job",
        "name": "前程无忧",
        "source": "前程无忧",
        "homepage": "https://www.51job.com/",
        "domains": ["51job.com"],
        "note": "综合招聘 · 只读搜索列表",
        "search_url": "https://we.51job.com/pc/search",
        "keyword_param": "keyword",
        "city_param": "jobArea",
        "city_codes": {
            "北京": "010000", "上海": "020000", "广州": "030200", "深圳": "040000",
            "杭州": "080200", "武汉": "180200",
        },
        "all_city_code": "000000",
        "link_patterns": [r"^/pc/job-detail", r"^/[a-z0-9_-]+/\d+\.html$"],
        "selectors": {
            "title": [".jname", ".joblist-item-job .jname", "[class*='job-name']", ".jobname"],
            "company": [".cname", ".company-name", ".comp_name", "[class*='company-name']"],
            "salary": [".sal", ".joblist-item-job .sal", "[class*='salary']"],
            "location": [".area", ".joblist-item-job .area", "[class*='job-area']", "[class*='location']"],
            "experience": [".joblist-item-info span", ".joblist-item-job .joblist-item-info span", "[class*='exp']"],
            "degree": [".joblist-item-info span", "[class*='edu']", ".edu"],
            "tags": [".joblist-item-info .tag", ".joblist-item-job .tag", "[class*='job-tag']", ".tag"],
        },
    },
]

_PLATFORM_BY_KEY = {p["key"]: p for p in PLATFORMS}


class PlatformError(ValueError):
    """多平台采集的可读错误（继承 ValueError，jobkit.py 现有 do_POST 会自动回 400）。"""

    def __init__(self, message: str, status: int = 400, diagnostics: Optional[dict] = None):
        super().__init__(str(message))
        self.status = int(status)
        self.diagnostics = diagnostics or {}


def platform_list() -> List[Dict[str, Any]]:
    """对外的平台清单（不含 DOM 选择器 / 链接正则，避免页面无谓膨胀）。"""
    out = []
    for p in PLATFORMS:
        out.append({
            "key": p["key"], "name": p["name"], "source": p["source"],
            "homepage": p["homepage"], "domains": list(p["domains"]),
            "note": p.get("note", ""),
            "supported_cities": [c for c in CITY_NAMES if c in p.get("city_codes", {})],
        })
    return out


def get_platform(platform: str) -> Dict[str, Any]:
    """按 key（也兼容中文名）取完整平台配置。"""
    key = _clean_text(platform).lower()
    if not key:
        raise PlatformError("先选择一个招聘平台。")
    for p in PLATFORMS:
        if key in (p["key"].lower(), p["name"].lower(), p["source"].lower()):
            return p
    raise PlatformError("暂不支持这个平台：%s（目前支持：%s）" % (platform, "、".join(p["name"] for p in PLATFORMS)))


def normalize_city(city: Any) -> str:
    """只把城市名末尾的「市」等去掉；「全国/不限/空」返回空字符串。"""
    s = _clean_text(city)
    if not s or s in ("全国", "不限", "全部", "all", "ALL"):
        return ""
    return re.sub(r"(?:特别行政区|自治州|地区|市)$", "", s) or s


def build_search_url(platform: str, keyword: str, city: str = "") -> str:
    """构造平台搜索列表 URL。

    已知城市使用平台自己的城市编码；未收录的城市不猜编码，而是把城市名追加到
    关键词里（同时尽量显式设为全国），避免把用户带到错误的城市。
    """
    p = get_platform(platform)
    kw = _clean_text(keyword)
    if not kw:
        raise PlatformError("先填写搜索关键词，再打开搜索结果页。")
    city_name = normalize_city(city)
    params: List[Tuple[str, str]] = [(p["keyword_param"], kw)]
    code = p.get("city_codes", {}).get(city_name, "")
    if city_name and not code:
        params[0] = (p["keyword_param"], kw + " " + city_name)
        code = p.get("all_city_code") or ""
    elif not city_name:
        code = p.get("all_city_code") or ""
    if code:
        params.append((p["city_param"], code))
    query = urllib.parse.urlencode(params, quote_via=urllib.parse.quote, safe="")
    return p["search_url"] + "?" + query


def is_platform_url(url: str, platform: str) -> bool:
    try:
        p = get_platform(platform)
    except PlatformError:
        return False
    return _host_matches(url, p)


def _host_matches(url: str, p: Dict[str, Any]) -> bool:
    try:
        host = (urllib.parse.urlsplit(str(url or "")).hostname or "").lower()
    except Exception:
        return False
    if not host:
        return False
    return any(host == d.lower() or host.endswith("." + d.lower()) for d in p["domains"])


# ---------------------------------------------------------------------------
# 文本 / URL 归一化（纯函数）
# ---------------------------------------------------------------------------

def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    s = str(value).replace("\xa0", " ").replace("\u200b", "").replace("\ufeff", "")
    return re.sub(r"\s+", " ", s).strip()


def _clean_block(value: Any) -> str:
    s = str(value or "").replace("\xa0", " ").replace("\u200b", "").replace("\ufeff", "")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _clip(s: Any, n: int) -> str:
    return str(s or "")[:max(0, int(n))]


def _lines(text: str) -> List[str]:
    return [_clean_text(x) for x in str(text or "").split("\n") if _clean_text(x)]


def _first_match(rx: "re.Pattern[str]", text: str) -> str:
    m = rx.search(str(text or ""))
    return _clean_text(m.group(0)) if m else ""


_TRACKING_KEYS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "spm",
    "from", "source", "ref", "refer", "referer", "referrer", "clickid", "click_id",
    "track_id", "trackid", "share_id", "shareid", "f_id", "d_sfrom", "d_cur_tpl",
    "d_scene", "isfromsearch", "searchid", "search_id", "sid", "log_source",
    "origin", "rec_source", "recommendid", "recommend_id",
}


def normalize_url(url: Any, platform: str = "") -> str:
    """规范化招聘链接：https、无 fragment、去跟踪参数、稳定查询参数顺序。"""
    raw = _clean_text(url)
    if not raw:
        return ""
    try:
        parts = urllib.parse.urlsplit(raw)
    except Exception:
        return ""
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        return ""
    host = (parts.hostname or "").lower()
    if not host:
        return ""
    if platform:
        p = get_platform(platform)
        if not any(host == d or host.endswith("." + d) for d in p["domains"]):
            return ""
        if scheme == "http":
            scheme = "https"
    try:
        port = parts.port
    except ValueError:
        return ""
    netloc = host
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc += ":" + str(port)
    path = parts.path or "/"
    if path != "/":
        path = path.rstrip("/") or "/"
    pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    kept = [(k, v) for (k, v) in pairs if k and k.lower() not in _TRACKING_KEYS]
    if platform == "51job" and path == "/pc/job-detail":
        kept = [(k, v) for (k, v) in kept if k.lower() in ("jobid", "job_id")]
    kept.sort(key=lambda kv: (kv[0].lower(), kv[1]))
    query = urllib.parse.urlencode(kept)
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def canonical_url_key(url: Any, platform: str = "") -> str:
    """用于去重的 URL key（www 对等、去 fragment/跟踪参数）。"""
    norm = normalize_url(url, platform)
    if not norm:
        return ""
    parts = urllib.parse.urlsplit(norm)
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/") or "/"
    return host + path + (("?" + parts.query) if parts.query else "")


def _compact(value: Any) -> str:
    return re.sub(r"[\s·•・|,，/]+", "", _clean_text(value).lower())


def _record_id(platform: str, url: str, title: str, company: str, location: str) -> str:
    basis = (url or ("tc:" + "|".join(_compact(x) for x in (title, company, location))))
    digest = hashlib.sha1((platform + "|" + basis).encode("utf-8")).hexdigest()[:12]
    return "p-" + digest


def _normalize_tags(value: Any, limit: int = 12) -> List[str]:
    raw_parts: List[str] = []
    if isinstance(value, str):
        raw_parts = re.split(r"[、,，;；|·•・\n]+", value)
    elif isinstance(value, (list, tuple)):
        for x in value:
            raw_parts.extend(re.split(r"[、,，;；|·•・\n]+", str(x)))
    out: List[str] = []
    for part in raw_parts:
        t = _clean_text(part)
        if not t or t in _TAG_NOISE or len(t) > 24:
            continue
        if t not in out:
            out.append(t)
        if len(out) >= limit:
            break
    return out


def _guess_company(text: str) -> str:
    for line in _lines(text):
        s = _clean_text(line)
        if len(s) > 80:
            continue
        m = _COMPANY_RE.search(s)
        if m:
            return _clean_text(m.group(1))[:80]
    return ""


def _guess_title(text: str) -> str:
    for line in _lines(text):
        s = _clean_text(line)
        if not (2 <= len(s) <= 60):
            continue
        if _SALARY_RE.fullmatch(s) or _EXP_RE.fullmatch(s) or _DEGREE_RE.fullmatch(s):
            continue
        if _CITY_RE.fullmatch(s):
            continue
        return s
    return ""


def normalize_card(raw: Any, platform: str) -> Optional[Dict[str, Any]]:
    """把 JS 采到的卡片（或已归一化的记录）整理成统一岗位记录。

    统一字段：title / company / location / salary / experience / degree / tags /
    summary / url / source / platform / raw_text / id。缺字段用原文兜底；
    原文和原始链接另存，方便用户对照复核。
    """
    if not isinstance(raw, dict):
        return None
    p = get_platform(platform)
    raw_url = _clean_text(raw.get("url"))
    url = normalize_url(raw_url, p["key"])
    text_full = _clean_block(
        raw.get("raw_text") or raw.get("text") or raw.get("snippet") or raw.get("summary") or ""
    )
    title = _clean_text(raw.get("title")) or _clean_text(raw.get("link_text")) or ""
    if not title:
        title = _guess_title(text_full)
    if not title:
        title = "未命名岗位"
    company = _clean_text(raw.get("company")) or _guess_company(text_full)
    location = (_clean_text(raw.get("location")) or _first_match(_CITY_RE, text_full)
                or _clean_text(raw.get("city")))
    salary = _clean_text(raw.get("salary")) or _first_match(_SALARY_RE, text_full)
    experience = _clean_text(raw.get("experience")) or _first_match(_EXP_RE, text_full)
    degree = _clean_text(raw.get("degree")) or _first_match(_DEGREE_RE, text_full)
    if not (raw_url or url or title != "未命名岗位" or text_full or company):
        return None

    rid = _record_id(p["key"], url, title, company, location)
    out: Dict[str, Any] = {
        "id": rid,
        "title": _clip(title, 120),
        "company": _clip(company, 120),
        "location": _clip(location, 80),
        "salary": _clip(salary, 60),
        "experience": _clip(experience, 40),
        "degree": _clip(degree, 30),
        "tags": _normalize_tags(raw.get("tags")),
        "summary": _clip(_clean_text(raw.get("summary")) or _clean_text(text_full), 600),
        "url": url,
        "source": p["source"],
        "platform": p["key"],
        "raw_text": _clip(text_full, 2000),
    }
    if raw_url and raw_url != url:
        out["raw_url"] = _clip(raw_url, 1000)
    elif raw.get("raw_url"):
        out["raw_url"] = _clean_text(raw.get("raw_url"))[:1000]
    also = raw.get("also_urls")
    if isinstance(also, (list, tuple)):
        cleaned = [normalize_url(x, p["key"]) for x in also]
        cleaned = [x for x in cleaned if x and x != url]
        if cleaned:
            out["also_urls"] = list(dict.fromkeys(cleaned))[:8]
    for k in ("job_id", "imported_at"):
        if raw.get(k):
            out[k] = raw.get(k)
    return out


def _richness(rec: Dict[str, Any]) -> int:
    score = 0
    for k in ("title", "company", "location", "salary", "experience", "degree", "summary", "url"):
        if _clean_text(rec.get(k)):
            score += 1
    score += min(len(rec.get("tags") or []), 5)
    score += min(len(rec.get("raw_text") or "") // 200, 5)
    return score


def _secondary_key(rec: Dict[str, Any]) -> str:
    title = _compact(rec.get("title"))
    company = _compact(rec.get("company"))
    location = _compact(rec.get("location"))
    if not title or title == _compact("未命名岗位") or not company:
        return ""
    return title + "|" + company + "|" + location


def _merge_record(dst: Dict[str, Any], src: Dict[str, Any]) -> None:
    """把重复的 src 合并进 dst：保留更丰富的一份，补齐缺字段，标签/原文取并集。"""
    keep = src if _richness(src) > _richness(dst) else dst
    other = dst if keep is src else src
    for k in ("title", "company", "location", "salary", "experience", "degree", "summary", "url"):
        if not _clean_text(keep.get(k)) and _clean_text(other.get(k)):
            keep[k] = other.get(k)
    if keep.get("title") == "未命名岗位" and other.get("title") and other.get("title") != "未命名岗位":
        keep["title"] = other["title"]
    if len(other.get("raw_text") or "") > len(keep.get("raw_text") or ""):
        keep["raw_text"] = other["raw_text"]
    tags: List[str] = []
    for x in list(keep.get("tags") or []) + list(other.get("tags") or []):
        if x not in tags:
            tags.append(x)
    keep["tags"] = tags[:12]
    for k in ("raw_url", "job_id", "imported_at"):
        if not keep.get(k) and other.get(k):
            keep[k] = other[k]
    urls: List[str] = []
    for x in list(keep.get("also_urls") or []) + list(other.get("also_urls") or []):
        if x and x != keep.get("url") and x not in urls:
            urls.append(x)
    if other.get("url") and other.get("url") != keep.get("url") and other.get("url") not in urls:
        urls.append(other.get("url"))
    if urls:
        keep["also_urls"] = urls[:8]
    if keep is not dst:
        dst.clear()
        dst.update(keep)


def dedupe_records(records: Iterable[Any]) -> List[Dict[str, Any]]:
    """同一规范化 URL（或同标题+公司+地点）只留一条，保留更完整的信息。"""
    out: List[Dict[str, Any]] = []
    by_url: Dict[str, Dict[str, Any]] = {}
    by_tc: Dict[str, Dict[str, Any]] = {}
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        r = dict(rec)
        ukey = canonical_url_key(r.get("url"), r.get("platform") or "")
        skey = _secondary_key(r)
        dup = by_url.get(ukey) if ukey else None
        if dup is None and skey:
            dup = by_tc.get(skey)
        if dup is not None:
            _merge_record(dup, r)
        else:
            out.append(r)
            dup = r
        if ukey:
            by_url.setdefault(ukey, dup)
        if skey:
            by_tc.setdefault(skey, dup)
    # URL 规范化后可能出现相同 id；再做一次稳定去重，保证选择用的 id 唯一。
    result: List[Dict[str, Any]] = []
    used_ids = set()
    for r in out:
        platform = str(r.get("platform") or "")
        base = _record_id(platform, str(r.get("url") or ""), str(r.get("title") or ""),
                          str(r.get("company") or ""), str(r.get("location") or ""))
        rid = base
        n = 1
        while rid in used_ids:
            n += 1
            rid = base + "-" + str(n)
        used_ids.add(rid)
        r["id"] = rid
        result.append(r)
    return result


# ---------------------------------------------------------------------------
# 在受控 Chrome 的标签页里读当前列表（DOM only）
# ---------------------------------------------------------------------------

_COLLECT_JS_TEMPLATE = r"""
(function () {
  'use strict';
  var CFG = __CONFIG__;

  function clean(s) {
    return String(s == null ? '' : s)
      .replace(/\u00a0/g, ' ')
      .replace(/[\u200b-\u200d\uFEFF]/g, '')
      .replace(/\s+/g, ' ')
      .trim();
  }
  function cleanBlock(s) {
    return String(s == null ? '' : s)
      .replace(/\u00a0/g, ' ')
      .replace(/[\u200b-\u200d\uFEFF]/g, '')
      .replace(/\r\n?/g, '\n')
      .replace(/[ \t]+\n/g, '\n')
      .replace(/\n{3,}/g, '\n\n')
      .trim();
  }
  function clip(s, n) { return String(s == null ? '' : s).slice(0, n); }
  function linesOf(text) {
    return String(text || '').split(/\n+/).map(clean).filter(Boolean);
  }

  var PAGE = {
    url: String(location.href),
    title: String(document.title || ''),
    host: String(location.hostname || '')
  };
  var hostOk = CFG.domains.some(function (d) {
    return PAGE.host === d || PAGE.host.slice(-1 - d.length) === '.' + d;
  });
  if (!hostOk) {
    return { ok: false, error: '当前标签页不是' + CFG.name + '的页面（' + PAGE.host + '），请切到该平台的搜索结果标签页。', page: PAGE };
  }

  var linkRxs = (CFG.linkPatterns || []).map(function (src) {
    try { return new RegExp(src, 'i'); } catch (e) { return null; }
  }).filter(Boolean);

  function absUrl(href) {
    if (!href) return null;
    try {
      var u = new URL(href, document.baseURI);
      if (u.protocol !== 'http:' && u.protocol !== 'https:') return null;
      return u;
    } catch (e) { return null; }
  }
  function isJobUrl(u) {
    if (!u) return false;
    var okHost = CFG.domains.some(function (d) {
      return u.hostname === d || u.hostname.slice(-1 - d.length) === '.' + d;
    });
    if (!okHost) return false;
    var hay = u.pathname + u.search;
    return linkRxs.some(function (rx) { return rx.test(hay); });
  }
  function jobKey(u) {
    var host = u.hostname.replace(/^www\./, '');
    var path = u.pathname.replace(/\/+$/, '');
    var jid = '';
    try { jid = u.searchParams.get('jobId') || u.searchParams.get('jobid') || u.searchParams.get('job_id') || ''; } catch (e) {}
    if (!jid) {
      var m = u.search.match(/[?&](?:jobId|jobid|job_id)=([^&#]+)/i);
      if (m) jid = decodeURIComponent(m[1].replace(/\+/g, ' '));
    }
    return host + path + (jid ? '?jobId=' + jid : '');
  }

  var anchors = Array.prototype.slice.call(document.querySelectorAll('a[href]'));
  var groups = new Map();
  anchors.forEach(function (a) {
    var u = absUrl(a.getAttribute('href'));
    if (!isJobUrl(u)) return;
    var key = jobKey(u);
    if (!groups.has(key)) groups.set(key, { url: u.href, anchors: [] });
    groups.get(key).anchors.push(a);
  });
  var groupList = Array.from(groups.values()).slice(0, 160);

  function distinctJobKeys(node) {
    var set = new Set();
    var as = node && node.querySelectorAll ? node.querySelectorAll('a[href]') : [];
    for (var i = 0; i < as.length; i++) {
      var u = absUrl(as[i].getAttribute('href'));
      if (isJobUrl(u)) set.add(jobKey(u));
    }
    return set;
  }
  function bestCard(a) {
    var node = a, best = a, depth = 0;
    while (node && node.parentElement && depth < 12) {
      var parent = node.parentElement;
      if (parent === document.body || parent === document.documentElement) break;
      var keys = distinctJobKeys(parent);
      if (keys.size > 1) break;
      var txt = cleanBlock(parent.innerText || parent.textContent || '');
      if (txt.length > 2400) break;
      node = parent; best = parent; depth++;
    }
    return best;
  }
  function primaryAnchor(anchorsIn) {
    var best = anchorsIn[0], bestLen = -1;
    anchorsIn.forEach(function (a) {
      var t = clean(a.innerText || a.textContent || a.getAttribute('title') || '');
      if (t.length > bestLen) { best = a; bestLen = t.length; }
    });
    return best;
  }
  function query(root, sel) {
    try { return Array.prototype.slice.call(root.querySelectorAll(sel)); } catch (e) { return []; }
  }
  function pick(root, selectors, rx, maxLen) {
    selectors = selectors || [];
    maxLen = maxLen || 80;
    for (var i = 0; i < selectors.length; i++) {
      var els = query(root, selectors[i]);
      for (var j = 0; j < els.length; j++) {
        var t = clean(els[j].innerText || els[j].textContent || '');
        if (!t) continue;
        if (rx) {
          var m = t.match(rx);
          if (m) {
            var out = clean(m[0]);
            if (out && out.length <= maxLen) return out;
          }
        } else if (t.length <= maxLen) {
          return t;
        }
      }
    }
    return '';
  }

  var SALARY_RX = /(?:\d+(?:\.\d+)?\s*[-–—~～至]\s*\d+(?:\.\d+)?\s*(?:[kK千万]|元)(?:\s*\/\s*(?:天|时|小时|月|年))?(?:\s*[·・]\s*\d+\s*薪)?|\d+(?:\.\d+)?\s*(?:[kK千万]|元)(?:\s*\/\s*(?:天|时|小时|月|年))?(?:\s*[·・]\s*\d+\s*薪)?|面议|薪资面议)/i;
  var EXP_RX = /(?:\d+\s*[-–—~至]\s*\d+\s*年(?:\s*以上)?|\d+\s*年(?:以内|以上)?|应届毕业生|应届生|在校生?|经验不限|无经验|无需经验|实习)/;
  var DEGREE_RX = /(博士|硕士|本科|大专|专科|高中|中专|中技|初中|学历不限|不限学历)/;
  var CITY_RX = new RegExp('(?:' + (CFG.cities || []).join('|') + ')(?:市)?(?:[·•・\\-—－]\\s*[^\\s|,，/]{1,12})?');
  var COMPANY_RX = /(?:公司|集团|科技|网络|信息|咨询|贸易|实业|企业|中心|工作室|医院|诊所|学校|大学|学院|研究院|研究所|事务所|银行|证券|保险|基金|传媒|文化|广告|教育|培训|物流|劳务|人力资源|电子商务|软件|数据|智能|控股|投资|管理|连锁|酒店|旅游|汽车|医药|生物|制造|机械|电气|自动化|装饰|设计|地产|置业|物业|会计|法律|检测|认证|环保|能源|半导体|通信|影视|娱乐|游戏|服饰|食品|农业|商贸|国际|有限|合伙)/;

  function guessCompany(text, exclude) {
    var ls = linesOf(text);
    for (var i = 0; i < ls.length; i++) {
      var s = ls[i];
      if (s.length < 2 || s.length > 60) continue;
      if (exclude.indexOf(s) >= 0) continue;
      if (/招聘|职位|岗位|月薪|薪资|年终|五险|双休|学历|经验|应届|在校/.test(s)) continue;
      if (COMPANY_RX.test(s) && /公司|集团|事务所|研究院|研究所|工作室|医院|学校|大学|学院|银行|证券|保险|科技|网络|信息|咨询|贸易|实业|教育|传媒|文化|广告/.test(s)) {
        var m = s.match(/^(.{2,40}?(?:有限责任公司|股份有限公司|有限公司|公司|集团|事务所|研究院|研究所|工作室|医院|学校|大学|学院|银行|证券|保险))/);
        return clean(m ? m[1] : s).slice(0, 80);
      }
    }
    return '';
  }
  function guessLocation(text, exclude) {
    var ls = linesOf(text);
    for (var i = 0; i < ls.length; i++) {
      var s = ls[i];
      if (exclude.indexOf(s) >= 0) continue;
      var m = s.match(CITY_RX);
      if (m) return clean(m[0]).slice(0, 80);
    }
    // 兜底：整段里也找一次城市名（例如卡片文本没有换行）
    var m2 = clean(text).match(CITY_RX);
    return m2 ? clean(m2[0]).slice(0, 80) : '';
  }

  function splitTagText(t) {
    var out = [];
    cleanBlock(t).split(/\n+/).forEach(function (line) {
      var s = clean(line);
      if (!s) return;
      s.split(/[、,，;；|·•・]+/).forEach(function (x) {
        x = clean(x);
        if (x && x.length <= 24) out.push(x);
      });
    });
    return out;
  }
  function collectTags(root, exclude) {
    var out = [];
    var sels = CFG.selectors.tags || [];
    for (var i = 0; i < sels.length && out.length < 12; i++) {
      var els = query(root, sels[i]).slice(0, 30);
      for (var j = 0; j < els.length && out.length < 12; j++) {
        var parts = splitTagText(els[j].innerText || els[j].textContent || '');
        parts.forEach(function (t) {
          if (out.length >= 12) return;
          if (t.length > 24 || exclude.indexOf(t) >= 0) return;
          if (out.indexOf(t) < 0) out.push(t);
        });
      }
    }
    return out;
  }

  var records = [];
  groupList.forEach(function (g) {
    var a = primaryAnchor(g.anchors);
    var root = bestCard(a);
    var text = cleanBlock(root.innerText || root.textContent || '');
    if (!text) text = clean(a.innerText || a.getAttribute('title') || '');
    if (!text && !g.url) return;

    var title = pick(root, CFG.selectors.title, null, 80);
    if (!title) title = clean(a.innerText || a.textContent || a.getAttribute('title') || '');
    if (title.length > 120) title = title.slice(0, 120);

    var salary = pick(root, CFG.selectors.salary, SALARY_RX, 60) || (text.match(SALARY_RX) || [''])[0];
    var experience = pick(root, CFG.selectors.experience, EXP_RX, 40) || (text.match(EXP_RX) || [''])[0];
    var degree = pick(root, CFG.selectors.degree, DEGREE_RX, 30) || (text.match(DEGREE_RX) || [''])[0];
    var location = pick(root, CFG.selectors.location, CITY_RX, 80);

    var basic = [title, clean(a.innerText || ''), clean(salary), clean(experience), clean(degree), clean(location)];
    var company = pick(root, CFG.selectors.company, null, 80);
    if (!company) company = guessCompany(text, basic);
    if (!location) location = guessLocation(text, basic);
    if (!title) title = linesOf(text)[0] || '未命名岗位';

    records.push({
      url: String(g.url),
      title: clean(title).slice(0, 120),
      company: clean(company),
      location: clean(location),
      salary: clean(salary),
      experience: clean(experience),
      degree: clean(degree),
      tags: collectTags(root, basic),
      raw_text: text.slice(0, 2000),
      summary: clean(text).slice(0, 600)
    });
  });

  var bodyText = cleanBlock(document.body ? (document.body.innerText || document.body.textContent || '') : '').slice(0, 4000);
  // 没匹配到卡片时，错误里只保留一段正文和当前地址，方便用户确认：
  // 自己是不是停在登录页 / 验证页 / 首页，而不是搜索结果列表。
  PAGE.text = bodyText.slice(0, 1600);
  var challenge = false;
  if (!records.length) {
    if (/(?:验证码|安全验证|人机验证|滑块验证|滑动验证|请完成验证|请先登录|扫码登录|账号登录|登录后查看|拖动滑块)/.test(bodyText)) challenge = true;
    try {
      if (document.querySelector("[class*='captcha'], [id*='captcha'], .geetest_panel, #nc_1_wrapper, [class*='verify-wrap']")) challenge = true;
    } catch (e) {}
    if (/\/(?:login|signin|passport|verify|captcha|security)[\/._-]?/i.test(location.pathname + location.search)) challenge = true;
  }

  return {
    ok: true,
    platform: CFG.key,
    page: PAGE,
    records: records,
    challenge: challenge,
    stats: {
      anchors: anchors.length,
      job_links: anchors.length,
      groups: groups.size,
      records: records.length
    }
  };
})()
"""


def collect_script(platform: str) -> str:
    """返回可在受控 Chrome 标签页里执行的只读采集脚本（DOM → 原始卡片）。"""
    p = get_platform(platform)
    cfg = {
        "key": p["key"], "name": p["name"], "domains": list(p["domains"]),
        "linkPatterns": list(p["link_patterns"]),
        "selectors": {k: list(v) for k, v in p["selectors"].items()},
        "cities": CITY_NAMES,
    }
    config_json = json.dumps(cfg, ensure_ascii=False).replace("</", "<\\/")
    return _COLLECT_JS_TEMPLATE.replace("__CONFIG__", config_json)


# ---------------------------------------------------------------------------
# 受控 Chrome 连接（复用 jobkit_browser 的 TabSession / 会话）
# ---------------------------------------------------------------------------

_COLLECT_LOCK = threading.Lock()
_LAST_COLLECT = {"at": 0.0}


def _runs_dir(data_dir: Any = None) -> Path:
    return (Path(data_dir) if data_dir else DATA_DIR) / RUNS_DIR_NAME


def _tabs(port: int) -> List[Dict[str, str]]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % int(port), timeout=2.0) as r:
            arr = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001
        raise PlatformError("连不上受控 Chrome 的调试端口（%s）：%s。请点「打开搜索结果页」重新启动受控浏览器。" % (port, exc))
    out: List[Dict[str, str]] = []
    for t in arr or []:
        if not isinstance(t, dict) or t.get("type") != "page":
            continue
        url = str(t.get("url") or "")
        if not url.startswith(("http://", "https://")):
            continue
        out.append({"id": str(t.get("id") or ""), "title": str(t.get("title") or ""),
                    "url": url, "ws": str(t.get("webSocketDebuggerUrl") or "")})
    return out


def open_search(platform: str, keyword: str, city: str = "", data_dir: Any = None,
                preferred_port: Optional[int] = None) -> Dict[str, Any]:
    """在受控 Chrome 里打开该平台搜索结果页（不登录、不提交、不投递）。"""
    p = get_platform(platform)
    url = build_search_url(p["key"], keyword, city)
    dd = Path(data_dir) if data_dir else DATA_DIR
    sess = jb.get_session(dd)
    if not sess:
        if preferred_port is None:
            preferred_port = int(getattr(jb, "DEFAULT_BROWSER_PORT", 9223) or 9223)
        sess = jb.ensure_browser(dd, preferred_port)
    port = int((sess or {}).get("port") or 0)
    if not port:
        raise PlatformError("受控 Chrome 没有可用的调试端口，请刷新后重试。")
    tab = jb.new_tab(port, url)
    return {
        "ok": True, "platform": p["key"], "platform_name": p["name"],
        "keyword": _clean_text(keyword), "city": normalize_city(city),
        "search_url": url, "url": url,
        "tab": {"id": str(tab.get("id") or ""), "url": str(tab.get("url") or url),
                "title": str(tab.get("title") or "")},
    }


def collect_from_tab(platform: str, tab_id: str = "", keyword: str = "", city: str = "",
                     scrolls: Any = DEFAULT_SCROLLS, port: Optional[int] = None,
                     data_dir: Any = None) -> Dict[str, Any]:
    """从指定（或第一个匹配平台的）标签页读取当前搜索列表并保存一次采集记录。

    只做 DOM 读取 + 少量 ``window.scrollBy``；不点击任何元素、不执行页面请求、
    不触碰验证码。同一时刻只允许一次读取（单进程内的非阻塞锁）。
    """
    p = get_platform(platform)
    dd = Path(data_dir) if data_dir else DATA_DIR
    sess = jb.get_session(dd)
    if not sess:
        raise PlatformError("受控浏览器还没启动。请先点「打开搜索结果页」，在受控 Chrome 里登录并打开搜索结果页。")
    port = int(port or (sess or {}).get("port") or 0)
    if not port:
        raise PlatformError("受控 Chrome 没有可用的调试端口，请刷新后重试。")
    tabs = _tabs(port)

    tab: Optional[Dict[str, str]] = None
    if tab_id:
        for t in tabs:
            if t["id"] == tab_id:
                tab = t
                break
        if tab is None:
            raise PlatformError("找不到这个标签页（可能已经关闭）。请刷新标签页列表后再试。")
        if not _host_matches(tab["url"], p):
            raise PlatformError("当前标签页不是%s的页面，请选择该平台的搜索列表标签页。" % p["name"])
    else:
        matches = [t for t in tabs if _host_matches(t["url"], p)]
        if not matches:
            raise PlatformError("受控 Chrome 里没有发现%s的标签页。请先点「打开搜索结果页」，或在该窗口里打开已登录的搜索列表页。" % p["name"])
        tab = matches[0]
    if not tab.get("ws"):
        raise PlatformError("这个标签页没有可用的调试连接（也许窗口刚关闭）。请刷新后再试。")

    try:
        scroll_count = int(scrolls)
    except Exception:
        scroll_count = 0
    scroll_count = max(0, min(MAX_SCROLLS, scroll_count))

    if not _COLLECT_LOCK.acquire(blocking=False):
        raise PlatformError("上一页还在读取中，请等它结束再点（不会同时抓多个页面）。")
    ts = None
    try:
        # 两次读取之间至少隔 1.2 秒；同进程内串行。
        gap = 1.2 - (time.monotonic() - float(_LAST_COLLECT.get("at") or 0.0))
        if gap > 0:
            time.sleep(min(gap, 1.2))
        _LAST_COLLECT["at"] = time.monotonic()

        ts = jb.TabSession(tab["ws"])
        script = collect_script(p["key"])
        collected: List[Dict[str, Any]] = []
        page: Dict[str, Any] = {}
        challenge = False
        last_stats: Dict[str, Any] = {}

        for i in range(scroll_count + 1):
            got = ts.ev(script)
            if not isinstance(got, dict):
                raise PlatformError("页面脚本没有返回结果（可能标签页正在跳转）。请稍等页面加载完成后重试。")
            if got.get("ok") is False:
                bad_page = got.get("page") if isinstance(got.get("page"), dict) else {}
                raise PlatformError(str(got.get("error") or "无法读取这个页面。"),
                                    diagnostics={"page": bad_page, "stats": {}})
            page = got.get("page") or page
            last_stats = got.get("stats") or last_stats
            if got.get("challenge"):
                challenge = True
            raw_records = got.get("records") or []
            for raw in raw_records if isinstance(raw_records, list) else []:
                rec = normalize_card(raw, p["key"])
                if rec:
                    collected.append(rec)
            if i < scroll_count:
                if got.get("challenge") and not raw_records:
                    break
                ts.ev("(window.scrollBy(0, Math.max(700, Math.floor(window.innerHeight * 0.9))), true)")
                time.sleep(1.0 + (secrets.randbelow(400) / 1000.0))

        if not collected:
            msg = CHALLENGE_MESSAGE if challenge else NO_CARDS_MESSAGE
            raise PlatformError(msg, diagnostics={"page": page, "stats": last_stats})

        records = dedupe_records(collected)
        note = ""
        if len(records) > MAX_RECORDS:
            note = "本轮最多保留 %d 条，后面的先没读；要更多可以稍后重新读取。" % MAX_RECORDS
            records = records[:MAX_RECORDS]
        run = save_run(
            records, platform=p["key"], keyword=keyword, city=city,
            page_url=str(page.get("url") or tab.get("url") or ""),
            page_title=str(page.get("title") or tab.get("title") or ""),
            tab={"id": tab["id"], "url": tab["url"], "title": tab.get("title") or ""},
            scrolls=scroll_count, data_dir=dd, note=note,
        )
        return run
    finally:
        if ts is not None:
            try:
                ts.close()
            except Exception:
                pass
        _COLLECT_LOCK.release()


# ---------------------------------------------------------------------------
# data/platform_runs/ JSON 存储
# ---------------------------------------------------------------------------

_RUN_ID_RE = re.compile(r"^pl-\d{6}-\d{6}-[0-9a-f]{4,8}$")


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _new_run_id() -> str:
    return "pl-" + dt.datetime.now().strftime("%y%m%d-%H%M%S") + "-" + secrets.token_hex(2)


def _run_path(data_dir: Any, run_id: str) -> Path:
    rid = str(run_id or "").strip()
    if not _RUN_ID_RE.match(rid):
        raise PlatformError("采集记录 id 格式不对。", status=404)
    runs_dir = _runs_dir(data_dir)
    path = (runs_dir / (rid + ".json"))
    # 双重确认目标在 platform_runs 目录内（防止路径穿越）。
    try:
        if path.resolve().parent != runs_dir.resolve():
            raise PlatformError("采集记录 id 格式不对。", status=400)
    except OSError:
        pass
    return path


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _run_summary(run: Dict[str, Any]) -> Dict[str, Any]:
    records = run.get("records") if isinstance(run.get("records"), list) else []
    imported = 0
    for r in records:
        if isinstance(r, dict) and r.get("job_id"):
            imported += 1
    return {
        "id": run.get("id") or "", "created_at": run.get("created_at") or "",
        "updated_at": run.get("updated_at") or "",
        "platform": run.get("platform") or "", "platform_name": run.get("platform_name") or "",
        "keyword": run.get("keyword") or "", "city": run.get("city") or "",
        "count": len(records), "imported_count": imported,
        "page_url": run.get("page_url") or "", "page_title": run.get("page_title") or "",
        "note": run.get("note") or "",
    }


def save_run(records: Iterable[Any], platform: str, keyword: str = "", city: str = "",
             page_url: str = "", page_title: str = "", tab: Optional[dict] = None,
             scrolls: int = 0, run_id: str = "", data_dir: Any = None,
             note: str = "") -> Dict[str, Any]:
    """归一化 / 去重并保存一次采集；返回完整 run。"""
    p = get_platform(platform)
    norm: List[Dict[str, Any]] = []
    for r in records or []:
        if not isinstance(r, dict):
            continue
        n = normalize_card(r, p["key"])
        if n:
            norm.append(n)
    norm = dedupe_records(norm)
    if not norm:
        raise PlatformError("没有可保存的岗位记录。")
    norm = norm[:MAX_RECORDS]
    now = _now()
    rid = str(run_id or "").strip() or _new_run_id()
    _run_path(data_dir, rid)  # 校验 id
    for r in norm:
        if not r.get("collected_at"):
            r["collected_at"] = now
    run: Dict[str, Any] = {
        "id": rid,
        "created_at": now,
        "updated_at": now,
        "platform": p["key"],
        "platform_name": p["name"],
        "source": p["source"],
        "keyword": _clean_text(keyword),
        "city": normalize_city(city),
        "page_url": _clean_text(page_url)[:1000],
        "page_title": _clean_text(page_title)[:200],
        "tab": {
            "id": str((tab or {}).get("id") or ""),
            "url": str((tab or {}).get("url") or "")[:1000],
            "title": str((tab or {}).get("title") or "")[:200],
        } if tab else {},
        "scrolls": max(0, min(MAX_SCROLLS, int(scrolls or 0))),
        "records": norm,
        "count": len(norm),
        "imported_count": 0,
        "note": _clean_text(note)[:300],
    }
    _write_json(_run_path(data_dir, rid), run)
    return run


def get_run(run_id: str, data_dir: Any = None) -> Dict[str, Any]:
    path = _run_path(data_dir, run_id)
    if not path.exists():
        raise PlatformError("找不到这次采集记录（可能已经删除）。", status=404)
    try:
        run = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise PlatformError("采集记录读不出来（JSON 损坏）：%s" % exc, status=500)
    if not isinstance(run, dict):
        raise PlatformError("采集记录格式不对。", status=500)
    return run


def list_runs(limit: int = 30, data_dir: Any = None) -> List[Dict[str, Any]]:
    runs_dir = _runs_dir(data_dir)
    out: List[Dict[str, Any]] = []
    try:
        files = sorted(runs_dir.glob("pl-*.json"), key=lambda x: x.name, reverse=True)
    except Exception:
        files = []
    for f in files:
        if not _RUN_ID_RE.match(f.name[:-5]):
            continue
        try:
            run = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(run, dict):
            out.append(_run_summary(run))
    out.sort(key=lambda r: (r.get("created_at") or "", r.get("id") or ""), reverse=True)
    try:
        n = max(1, min(200, int(limit)))
    except Exception:
        n = 30
    return out[:n]


def delete_run(run_id: str, data_dir: Any = None) -> bool:
    path = _run_path(data_dir, run_id)
    if not path.exists():
        return False
    path.unlink()
    return True


def api_payload(data_dir: Any = None) -> Dict[str, Any]:
    """GET /api/platforms 的 JSON（未接路由前页面会捕获 404 并显示接入提示）。"""
    return {
        "ok": True,
        "platforms": platform_list(),
        "cities": CITY_NAMES,
        "runs": list_runs(data_dir=data_dir),
        "limits": {"max_records": MAX_RECORDS, "max_scrolls": MAX_SCROLLS,
                   "default_scrolls": DEFAULT_SCROLLS},
    }


# ---------------------------------------------------------------------------
# 勾选后导入岗位库（只有用户点「保存选中的到岗位库」才调用）
# ---------------------------------------------------------------------------

def to_job_payload(record: Dict[str, Any]) -> Dict[str, Any]:
    """把多平台记录转成 jobkit.capture() 认识的 payload（纯函数）。"""
    title = _clean_text(record.get("title")) or "未命名岗位"
    company = _clean_text(record.get("company"))
    location = _clean_text(record.get("location"))
    salary = _clean_text(record.get("salary"))
    text = _clean_block(record.get("raw_text") or record.get("summary") or "")
    if not text:
        text = " ".join(x for x in (title, company, location, salary) if x)
    return {
        "url": _clean_text(record.get("url")),
        "title": title[:120],
        "company": company[:120],
        "location": location[:80],
        "salary": salary[:60],
        "text": text[:80000],
        "source": _clean_text(record.get("source")) or _clean_text(record.get("platform_name")),
    }


def _trashed_old_ids(jk, ids) -> List[str]:
    """返回仍在回收站里的旧 job_id（调用方必须持有 jtrash.LOCK）。

    老测试替身没有 ``trash_dir``；真实 jobkit 一定有。回收站目录损坏时不吞异常，
    让调用方 fail-closed，不能当成「没有回收站」。
    """
    trash_dir_fn = getattr(jk, "trash_dir", None)
    if not callable(trash_dir_fn):
        return []
    trash_dir = trash_dir_fn()
    out: List[str] = []
    for raw in ids:
        jid = str(raw or "")
        if jid and jid not in out and jtrash.is_trashed(trash_dir, jid):
            out.append(jid)
    return out


def _trashed_url_conflicts(jk, entries) -> List[str]:
    """返回选中记录里「规范 URL 命中回收站」的回收站 job_id（调用方必须持有 jtrash.LOCK）。

    与 jobkit.capture 的本地落库顺序一致：先看正常岗位的 URL。已有 active 同链接时
    capture 会去重到 active，不会碰回收站，因此不阻断；旧 job_id 已 active 时不走
    capture，旧 job_id 在回收站时由旧 id 预检/循环保护负责，也不在这里抢先报错。
    空 URL 没有稳定身份，无法与回收站条目匹配。
    entries: [(old_job_id, url), ...]
    """
    trash_dir_fn = getattr(jk, "trash_dir", None)
    list_jobs_fn = getattr(jk, "list_jobs", None)
    if not callable(trash_dir_fn) or not callable(list_jobs_fn):
        return []
    trash_dir = trash_dir_fn()
    active_ids = set()
    active_urls = set()
    for job in list_jobs_fn() or []:
        if not isinstance(job, dict):
            continue
        jid = str(job.get("id") or "")
        if jid:
            active_ids.add(jid)
        key = jtrash.normalize_url(str(job.get("url") or ""))
        if key:
            active_urls.add(key)
    url_index: Dict[str, List[str]] = {}
    for entry in jtrash.trash_url_index(trash_dir) or []:
        key = str(entry.get("url_key") or "")
        tid = str(entry.get("id") or "")
        if key and tid and tid not in url_index.setdefault(key, []):
            url_index[key].append(tid)
    out: List[str] = []
    for raw_old, raw_url in entries:
        old = str(raw_old or "")
        if old and (old in active_ids or jtrash.is_trashed(trash_dir, old)):
            continue
        key = jtrash.normalize_url(str(raw_url or ""))
        if not key or key in active_urls:
            continue
        for tid in url_index.get(key, []):
            if tid not in out:
                out.append(tid)
    return out


def import_selected(run_id: str, ids: Iterable[Any], data_dir: Any = None) -> Dict[str, Any]:
    """把预览里勾选的记录写入岗位库；返回 {added, existed, run}。"""
    # 延迟导入，避免 jobkit.py 反过来 import 本模块时产生循环。
    # 在拿回收站锁之前完成导入，避免持锁时再去等 Python 的模块导入锁。
    import jobkit as jk  # noqa: PLC0415

    # 读 run、预检、导入和写回都在回收站锁内：既避免与同进程的移入回收站
    # 操作交错，也避免两次并发保存同一 run 时用旧快照互相覆盖 job_id。
    with jtrash.LOCK:
        run = get_run(run_id, data_dir)
        wanted = {str(x) for x in (ids or []) if str(x).strip()}
        if not wanted:
            raise PlatformError("先在预览里勾选要保存的岗位。")
        selected = [r for r in (run.get("records") or [])
                    if isinstance(r, dict) and str(r.get("id")) in wanted]
        if not selected:
            raise PlatformError("没有找到勾选的岗位记录，请重新读取当前页后再试。")

        trashed = _trashed_old_ids(jk, [str(r.get("job_id") or "") for r in selected])
        if trashed:
            raise PlatformError(
                "选中的记录里有已移入回收站的岗位（%s）。本次没有保存任何岗位，旧关联保持不变；"
                "请先到「回收站」恢复这些岗位后再导入。" % "、".join(trashed))
        url_trashed = _trashed_url_conflicts(
            jk, [(rec.get("job_id"), _clean_text(rec.get("url"))) for rec in selected])
        if url_trashed:
            raise PlatformError(
                "选中的记录里有 URL 命中回收站的岗位（回收站岗位 %s）。本次未导入任何岗位、"
                "未保存任何记录，旧关联保持不变；请先到「回收站」恢复这些岗位后再导入。"
                % "、".join(url_trashed))

        added = existed = 0
        for rec in selected:
            old = str(rec.get("job_id") or "")
            if old:
                try:
                    jk.load_job(old)
                    existed += 1
                    continue
                except jtrash.JobTrashedError:
                    # 预检后仍可能被不遵守本进程锁的外部写者移走：不吞错、不清空旧关联。
                    raise PlatformError(
                        "岗位 %s 在回收站里，不能重新导入；旧关联没有清空。"
                        "请先到「回收站」恢复后再试。" % old)
                except jtrash.TrashError:
                    # 回收站目录读不了时也不能猜成「岗位不存在」而清空旧关联。
                    raise
                except Exception:
                    rec["job_id"] = ""
            payload = to_job_payload(rec)
            text = str(payload.get("text") or "")
            # 只处理本地 capture：文本为空时 capture 会按 URL 打开页面补 JD（触网），
            # 不能持回收站锁做；这里与 jobkit.clean_text 的判空一致，空/纯空白直接跳过。
            if not text.replace("\x00", "").strip():
                continue
            job, was_existing = jk.capture(payload)
            rec["job_id"] = job["id"]
            rec["imported_at"] = _now()
            if was_existing:
                existed += 1
            else:
                added += 1
                note = ("[多平台采集] 从 %s 搜索列表导入，当前只有列表卡片摘要，"
                        "JD 尚未打开详情页采集。" % (rec.get("source") or run.get("platform_name") or "招聘平台"))
                if not _clean_text(job.get("notes")):
                    job["notes"] = note
                try:
                    jk.add_event(job, "从「多平台采集」导入（待补完整 JD）")
                    jk.save_job(job)
                except Exception:
                    pass
        run["updated_at"] = _now()
        run["imported_count"] = sum(1 for r in (run.get("records") or [])
                                    if isinstance(r, dict) and r.get("job_id"))
        _write_json(_run_path(data_dir, str(run.get("id") or run_id)), run)
    return {"added": added, "existed": existed, "run": run}


__all__ = [
    "BASE", "DATA_DIR", "PLATFORMS", "CITY_NAMES", "MAX_RECORDS", "MAX_SCROLLS",
    "NO_CARDS_MESSAGE", "CHALLENGE_MESSAGE", "PlatformError", "platform_list",
    "get_platform", "normalize_city", "build_search_url", "is_platform_url",
    "normalize_url", "canonical_url_key", "normalize_card", "dedupe_records",
    "collect_script", "open_search", "collect_from_tab", "save_run", "get_run",
    "list_runs", "delete_run", "api_payload", "to_job_payload", "import_selected",
]
