"""大范围找岗 · 本地筛选纯逻辑（Python 3.9+，仅标准库）。

本模块不联网、不读写文件、不依赖 UI，也不 import jobkit / jobkit_ai。
取数层（受控 Chrome 调 BOSS 搜索接口，拿 zpData.jobList 的 job 对象）不在
这里；本模块只负责：① 把筛选条件归一化；② 对 BOSS job 对象做本地筛选。

公开接口
========
- ``normalize_criteria(raw=None) -> dict``
  容错归一化：None / 空串 / 字符串或 list / 数字字符串 / 非法值都接住。
  返回固定字段的全新 dict（列表也都是新 list，不会改传入的 raw）。
- ``criteria_from_config(cfg=None) -> dict``
  从 profile/config.json 形状的 dict 映射条件，兼容旧键；新键原样保留并
  交给 normalize_criteria。不读文件，cfg 由调用方传入。
- ``match_job(job, criteria=None, today=None) -> {"match", "reasons", "warnings"}``
  单个 BOSS job 的筛选结果。reasons = 未通过原因（阻断，中文短句，可直接展示）；
  warnings = 不阻断的提醒。
- ``filter_jobs(jobs, criteria=None, today=None) -> dict``
  批量筛选，返回结构见下。不修改入参 job，列表元素仍是原 dict（引用）。
- ``job_key(job) -> str``
  「公司|岗位」归一化去重键（NFKC + casefold + 去空白/标点）；公司或岗位
  缺失时返回 ""，避免把信息不全的岗位误判为重复。
- ``parse_salary(value) -> (lo_k, hi_k) | None``
  月薪文本 → K 范围，辅助函数（如 "15-25K·13薪" → (15.0, 25.0)）。

criteria 字段
=============
keywords(str，仅展示，不参与本地标题匹配) / city(str) /
district_include、district_exclude / salary_floor_k(int|float，K，0=不限) /
experience_include、degree_include / industry_include、scale_include、
stage_include / welfare_include、welfare_exclude /
exclude_title_keywords、company_blacklist、exclude_keywords /
max_post_age_days(int，0=不限) / seen_keys / strict_unknown(bool，默认 True)。
为兼容 config.json 另外保留：must_include_keywords（可选，旧粗筛键）、
skip_seen(bool，默认 True；False 时即使给了 seen_keys 也不比对)。

criteria_from_config 的映射
==========================
- city_include → city（只取第一个非空项；新键 city 优先）。
- search_queries → keywords（拼成 str，仅展示）。已有 keywords 优先；
  两者都没有时可用旧键 scan_keywords 兜底。keywords 不参与筛选。
- experience_include / degree_include / industry_include / scale_include /
  stage_include / welfare_include / welfare_exclude / exclude_title_keywords /
  company_blacklist / exclude_keywords / must_include_keywords /
  salary_floor_k / max_post_age_days / seen_keys / strict_unknown /
  skip_seen 同名映射。
- bonus_keywords、scan_keywords（当已有 search_queries）、search_pages 等
  与本地筛选无关的键忽略。

匹配语义
========
* 全部按“包含”匹配，大小写不敏感（NFKC + casefold，并忽略空白、统一连字符）。
* district_include：areaDistrict 或 businessDistrict 任一命中一个即可；
  district_exclude：任一命中即淘汰。
* experience_include / degree_include / industry_include / scale_include /
  stage_include：job 字段包含列表里任意一个词即通过（“不限”不做特殊放行，
  要放行请把“不限”放进列表）。
* welfare_include：welfareList + daysPerWeekDesc + leastMonthDesc 拼成文本，
  列表里**全部**都要出现；welfare_exclude：任一出现即淘汰。
* exclude_title_keywords 只看岗位名称（jobName）；company_blacklist 只看公司名
  （brandName）；exclude_keywords 看 title/company/skills/jobLabels/welfare 等
  可搜索文本（另含经验、学历、地点、行业、规模、阶段、薪资、boss 姓名/头衔）。
* salary_floor_k：薪资上限 < 底线 → 淘汰；下限 < 底线但上限达到 → 只 warning；
  缺薪资/“面议”/日薪时薪年薪等非月薪 → 视为未知（strict 下淘汰）。
* max_post_age_days：认 posted_at / publishTime / publish_time / publishedAt /
  lastModifyTime / updateTime 等发布或更新时间字段（ISO 日期、毫秒/秒时间戳、
  “3天前”“昨天”之类）。**发布时间未知或认不出来一律只给 warning，绝不淘汰**
  （这是 strict_unknown 的明确例外）。字段存在且距今超过 N 天才淘汰。
* seen_keys：job_key(job) 命中（或 job 的公司/岗位缺失无法算 key）时按下述
  strict_unknown 处理；命中理由固定为“库里已有同公司同岗位”。
* strict_unknown（默认 True）：填了某个条件，但 job 对应字段缺失/为空 →
  不自动通过，reasons 里给“××未知，无法按××筛”；False 时同样情况只 warning。
  未填的条件永远不参与判定；无条件的合法 job dict 全部通过。
* unknown：未填条件不会因字段缺失淘汰；空 job dict + 空条件也是通过。

filter_jobs 返回
================
::

    {
      "matched": [job, ...],                 # 通过的原 job（顺序同输入）
      "rejected": [{"job": job,
                    "reasons": [...],
                    "warnings": [...]}, ...],
      "warnings": [{"job": job, "warnings": [...]}, ...],  # 所有带非阻断提醒的岗位
      "results": [{"job": job, "match": bool, "reasons": [...], "warnings": [...]},
                  ...],                       # 与输入一一对应，便于逐岗显示
      "total": int, "matched_count": int, "rejected_count": int,
      "summary": "共 N 个岗位：通过 M，未通过 K",
    }

非 dict 的 job 元素不会让整个调用失败：它进入 rejected，理由为
“岗位数据格式异常（不是 dict 对象）”。jobs 传 None 返回空结果；传单个 dict
会当作只含一个岗位的列表。today 只用于 max_post_age_days（默认 date.today()）。
"""

from __future__ import annotations

import datetime
import math
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

__all__ = [
    "normalize_criteria",
    "criteria_from_config",
    "match_job",
    "filter_jobs",
    "job_key",
    "parse_salary",
]

# ---------------------------------------------------------------------------
# 字段别名（BOSS zpgeek jobList 的名字在前，兼容旧 jobkit 字段名在后）
# ---------------------------------------------------------------------------

_TITLE_KEYS = ("jobName", "jobTitle", "title")
_COMPANY_KEYS = ("brandName", "companyName", "company", "brandShortName")
_SALARY_KEYS = ("salaryDesc", "salary")
_EXPERIENCE_KEYS = ("jobExperience", "experience")
_DEGREE_KEYS = ("jobDegree", "degree")
_CITY_KEYS = ("cityName", "city", "location")
_INDUSTRY_KEYS = ("brandIndustry", "industry")
_SCALE_KEYS = ("brandScaleName", "scale")
_STAGE_KEYS = ("brandStageName", "stage")

# exclude_keywords / must_include_keywords 的“可搜索文本”。不把 id、gps、
# securityId、encryptJobId、encryptBossId、lid 等机器字段算进去。
_SEARCH_KEYS = (
    "jobName", "jobTitle", "title",
    "brandName", "brandShortName", "companyName", "company",
    "salaryDesc", "salary",
    "jobExperience", "experience", "jobDegree", "degree",
    "cityName", "city", "areaDistrict", "businessDistrict",
    "brandIndustry", "industry", "brandScaleName", "scale",
    "brandStageName", "stage",
    "skills", "jobLabels", "welfareList", "welfare",
    "daysPerWeekDesc", "leastMonthDesc", "bossName", "bossTitle",
)

# 可识别的发布时间字段（按优先级）。不把库里的 created_at / first_seen_at
# 当发布时间，也不把 lid 等无关字段当时间。
_POSTED_KEYS = (
    "posted_at", "postedAt", "jobPostedAt",
    "publishTime", "publish_time", "publishedAt", "published_at",
    "publishDate", "publish_date", "postTime", "post_time",
    "jobPublishTime", "jobPublishDate",
    "lastModifyTime", "last_modify_time", "modifyTime",
    "updateTime", "update_time", "updateDate",
)

_LIST_FIELDS = (
    "district_include", "district_exclude",
    "experience_include", "degree_include",
    "industry_include", "scale_include", "stage_include",
    "welfare_include", "welfare_exclude",
    "exclude_title_keywords", "company_blacklist", "exclude_keywords",
    "must_include_keywords",
)

_MAX_SALARY_FLOOR_K = 1000.0
_MAX_POST_AGE_DAYS = 3650

_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")
_LIST_SPLIT_RE = re.compile(r"[\n\r,，、;；]+")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200d\ufeff]")
_DASH_RE = re.compile(r"[\u2010-\u2015\u2212\ufe58\ufe63\uff0d~～]+")
_WS_RE = re.compile(r"\s+")
_SALARY_RANGE_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*([kKwW千万万元])?\s*(?:-|~|～|至|到|—|–|−)\s*"
    r"(\d+(?:\.\d+)?)\s*([kKwW千万万元])?",
    re.IGNORECASE,
)
# 日薪 / 时薪 / 年薪不是月薪 K，一律当作“无法识别为月薪”。
_NON_MONTHLY_RE = re.compile(
    r"(?:/|每)\s*(?:天|日|小时|时|h|day|hour)|年薪|每年|/年|\byearly\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# 基础文本工具
# ---------------------------------------------------------------------------


def _text(value) -> str:
    """任意值 → 可搜索/可展示字符串（列表、dict 递归拼接）。不抛异常。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        try:
            if isinstance(value, float) and not math.isfinite(value):
                return ""
        except Exception:
            pass
        return str(value)
    if isinstance(value, dict):
        parts = [_text(v) for v in value.values()]
        return " ".join(p for p in parts if p)
    if isinstance(value, (list, tuple, set, frozenset)):
        parts = [_text(v) for v in value]
        return " ".join(p for p in parts if p)
    return ""


def _norm_text(value) -> str:
    """匹配用归一化：NFKC + casefold + 去空白/零宽 + 统一连字符。

    注意：不删连字符之后的其他标点（否则 "3-5年" 会变样），但空白全部去掉，
    所以 "AI 行业" 与 "AI行业"、"3 - 5年" 与 "3-5年" 都能互相包含。
    """
    s = _text(value)
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s).casefold()
    s = _ZERO_WIDTH_RE.sub("", s)
    s = _DASH_RE.sub("-", s)
    s = _WS_RE.sub("", s)
    return s


def _compact_key(value) -> str:
    """去重键的一部分：只在字母/数字/汉字等 alnum 上保留。"""
    s = _norm_text(value)
    if not s:
        return ""
    return "".join(ch for ch in s if ch.isalnum())


def _first_text(job: Dict[str, Any], keys: Tuple[str, ...]) -> str:
    for key in keys:
        txt = _text(job.get(key))
        if _norm_text(txt):
            return txt
    return ""


def _searchable_text(job: Dict[str, Any]) -> str:
    parts = []
    for key in _SEARCH_KEYS:
        if key in job:
            txt = _text(job.get(key))
            if txt:
                parts.append(txt)
    return " ".join(parts)


def _welfare_text(job: Dict[str, Any]) -> str:
    """welfareList + daysPerWeekDesc + leastMonthDesc 拼成的福利文本。"""
    parts = []
    for key in ("welfareList", "daysPerWeekDesc", "leastMonthDesc", "welfare"):
        if key in job:
            txt = _text(job.get(key))
            if txt:
                parts.append(txt)
    return " ".join(parts)


# ---------------------------------------------------------------------------
# 归一化
# ---------------------------------------------------------------------------


def _term_sources(value) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [_text(value)]
    if isinstance(value, (list, tuple, set, frozenset)):
        out = []
        for item in value:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, (dict, list, tuple, set, frozenset)):
                txt = _text(item)
                if txt:
                    out.append(txt)
            elif isinstance(item, bool):
                continue
            elif isinstance(item, (int, float)):
                out.append(str(item))
            else:
                txt = _text(item)
                if txt:
                    out.append(txt)
        return out
    return [_text(value)]


def _normalize_terms(value) -> List[str]:
    """None/空串/str/list → 去空、按常见分隔符拆项、大小写不敏感去重后的 list。"""
    out: List[str] = []
    seen = set()
    for chunk in _term_sources(value):
        for part in _LIST_SPLIT_RE.split(chunk):
            term = part.strip()
            if not term:
                continue
            norm = _norm_text(term)
            if not norm or norm in seen:
                continue
            seen.add(norm)
            out.append(term)
    return out


def _keywords_text(value) -> str:
    """keywords 只做展示：list 用空格拼起来，空白折叠为单个空格。"""
    if value is None:
        return ""
    if isinstance(value, str):
        s = value
    elif isinstance(value, (list, tuple, set, frozenset)):
        s = " ".join(_text(item) for item in value if _text(item))
    else:
        s = _text(value)
    return " ".join(s.split())


def _to_bool(value, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().casefold()
        if not s:
            return default
        if s in ("1", "true", "yes", "y", "on", "是", "要", "真", "开"):
            return True
        if s in ("0", "false", "no", "n", "off", "否", "不要", "假", "关"):
            return False
    return default


def _number_from_value(value) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    if isinstance(value, str):
        s = unicodedata.normalize("NFKC", value).strip().replace(",", "").replace("，", "")
        m = _NUM_RE.search(s)
        if not m:
            return None
        try:
            return float(m.group(0))
        except (TypeError, ValueError):
            return None
    return None


def _salary_floor_number(value) -> float:
    """K 为单位的数字；容忍 "15K" / "15k" / "1.5万" / "15000元"。"""
    if isinstance(value, bool) or value is None:
        return 0.0
    if isinstance(value, (int, float)):
        v = _number_from_value(value)
    elif isinstance(value, str):
        s = unicodedata.normalize("NFKC", value).strip().replace(",", "").replace("，", "")
        m = _NUM_RE.search(s)
        if not m:
            return 0.0
        try:
            v = float(m.group(0))
        except (TypeError, ValueError):
            return 0.0
        tail = s[m.end():].strip()
        if "万" in tail or tail.startswith("w"):
            v *= 10.0
        elif "元" in tail and not tail.startswith("k"):
            v /= 1000.0
    else:
        v = _number_from_value(value)
    if v is None or not math.isfinite(v) or v <= 0:
        return 0.0
    return float(min(v, _MAX_SALARY_FLOOR_K))


def _post_age_number(value) -> int:
    v = _number_from_value(value)
    if v is None or not math.isfinite(v) or v <= 0:
        return 0
    return int(min(v, _MAX_POST_AGE_DAYS))


def _normalize_seen_key(value) -> str:
    s = _text(value)
    if "|" not in s:
        return ""
    left, right = s.split("|", 1)
    a, b = _compact_key(left), _compact_key(right)
    if not a or not b:
        return ""
    return a + "|" + b


def _normalize_seen_keys(value) -> List[str]:
    sources: List[Any]
    if value is None:
        return []
    if isinstance(value, str):
        sources = [value]
    elif isinstance(value, (list, tuple, set, frozenset)):
        sources = list(value)
    else:
        sources = [value]
    out: List[str] = []
    seen = set()
    for item in sources:
        key = _normalize_seen_key(item)
        if key and key not in seen:
            seen.add(key)
            out.append(key)
    return out


def normalize_criteria(raw: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """把任意用户输入归一化成固定形状的 criteria（每次都返回全新 dict/list）。

    容错点：raw 不是 dict → 全默认；数字/布尔给了列表字段 → 转成单项；
    字符串列表可按 , ， 、 ; ； 换行拆分并大小写不敏感去重；负数或超界的
    salary_floor_k / max_post_age_days 夹到合法范围；非法数字按 0（不限）处理。
    也兼容 config 形状的 city_include（→ city 取第一个）与 search_queries
    （→ keywords 字符串，仅展示）；keywords 不影响本地匹配。
    """
    raw = raw if isinstance(raw, dict) else {}

    keywords = _keywords_text(raw.get("keywords"))
    if not keywords:
        for alt in ("search_queries", "scan_keywords"):
            keywords = _keywords_text(raw.get(alt))
            if keywords:
                break

    # city 也只取第一个非空项（city_include 是旧 config 的 list；字符串同样
    # 按 , ， 、 ; ； 换行拆，只取第一个，符合“city_include 只取第一个”）。
    city_terms = _normalize_terms(raw.get("city"))
    if not city_terms:
        city_terms = _normalize_terms(raw.get("city_include"))
    city = city_terms[0] if city_terms else ""

    out: Dict[str, Any] = {
        "keywords": keywords,
        "city": city,
    }
    for field in _LIST_FIELDS[:2]:  # district_include, district_exclude
        out[field] = _normalize_terms(raw.get(field))
    out["salary_floor_k"] = _salary_floor_number(raw.get("salary_floor_k"))
    for field in _LIST_FIELDS[2:]:
        out[field] = _normalize_terms(raw.get(field))
    out["max_post_age_days"] = _post_age_number(raw.get("max_post_age_days"))
    out["seen_keys"] = _normalize_seen_keys(raw.get("seen_keys"))
    out["strict_unknown"] = _to_bool(raw.get("strict_unknown"), True)
    out["skip_seen"] = _to_bool(raw.get("skip_seen"), True)
    return out


def criteria_from_config(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """从求职工作台 profile/config.json 形状的 dict 映射出 criteria。

    只读传入的 cfg（不读文件、不改 cfg）。旧键 city_include 取第一个非空项作
    city；新搜索配置 search_queries 拼成 keywords（仅展示）；新键
    experience_include / degree_include / industry_include / scale_include /
    stage_include / welfare_include / welfare_exclude / seen_keys /
    strict_unknown / skip_seen 等直接保留并归一化。bonus_keywords、
    search_pages、browser_port 等与本地筛选无关的键被忽略。
    """
    if not isinstance(cfg, dict):
        return normalize_criteria({})
    return normalize_criteria(cfg)


# ---------------------------------------------------------------------------
# 薪资 / 时间解析
# ---------------------------------------------------------------------------


def parse_salary(value) -> Optional[Tuple[float, float]]:
    """把 BOSS 的 salaryDesc 解析成月薪 K 范围 (lo, hi)；认不出返回 None。

    支持 "15-25K·13薪"、"1.5-2万"、"15000-25000元/月"、"15000-25000" 等。
    "面议"、单值（"15K"）、"150-200元/天"、"20-30元/小时"、"15-25万/年"
    等非月薪范围一律返回 None（由调用方按未知处理）。
    """
    text = _text(value)
    if not text:
        return None
    t = unicodedata.normalize("NFKC", text).replace(",", "").replace("，", "")
    t = t.replace("K", "k").replace("W", "w")
    if _NON_MONTHLY_RE.search(t):
        return None
    m = _SALARY_RANGE_RE.search(t)
    if not m:
        return None
    try:
        lo = float(m.group(1))
        hi = float(m.group(3))
    except (TypeError, ValueError, IndexError):
        return None
    u1 = (m.group(2) or "").casefold() or None
    u2 = (m.group(4) or "").casefold() or None

    def to_k(n: float, unit: Optional[str]) -> Optional[float]:
        if unit in ("k", "千"):
            return n
        if unit in ("w", "万"):
            return n * 10.0
        if unit == "元":
            return n / 1000.0
        return None

    if u1 is None and u2 is None:
        unit = None
        # 无单位：上限 > 200 的判断沿用现有语义，视作“元/月”；否则视作 K。
        if hi > 200:
            lo, hi = lo / 1000.0, hi / 1000.0
    else:
        unit = u2 or u1
        lo_k = to_k(lo, u1 or unit)
        hi_k = to_k(hi, u2 or unit)
        if lo_k is None or hi_k is None:
            return None
        lo, hi = lo_k, hi_k

    if lo > hi:
        lo, hi = hi, lo
    if hi <= 0 or not math.isfinite(lo) or not math.isfinite(hi):
        return None
    # 月薪 K 超过 1000 基本是文本里的年薪/年终奖等数字混进来了，按认不出处理。
    if hi > 1000:
        return None
    return (lo, hi)


def _date_from_timestamp(ts: float) -> Optional[datetime.date]:
    try:
        if ts > 10 ** 11:  # 毫秒时间戳
            ts = ts / 1000.0
        if ts <= 0:
            return None
        d = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).date()
        if d.year < 2000 or d.year > 2100:
            return None
        return d
    except (OverflowError, OSError, ValueError):
        return None


def _parse_posted_date(value, today: datetime.date) -> Optional[datetime.date]:
    """只解析明确可识别的发布时间值；认不出返回 None（不猜）。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            return None
        return _date_from_timestamp(float(value))
    if not isinstance(value, str):
        return None
    s = unicodedata.normalize("NFKC", value).strip()
    if not s:
        return None
    if re.fullmatch(r"\d{10,13}", s):
        return _date_from_timestamp(float(s))
    m = re.search(r"(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})", s)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    if re.search(r"刚刚|今天|今日", s):
        return today
    if "前天" in s:
        return today - datetime.timedelta(days=2)
    if "昨天" in s:
        return today - datetime.timedelta(days=1)
    m = re.search(r"(\d+)\s*(分钟|小时|天|日|周|星期|个月|月|年)前", s)
    if m:
        n = int(m.group(1))
        unit = m.group(2)
        if unit in ("分钟", "小时"):
            days = 0
        elif unit in ("天", "日"):
            days = n
        elif unit in ("周", "星期"):
            days = n * 7
        elif unit in ("个月", "月"):
            days = n * 30
        else:
            days = n * 365
        return today - datetime.timedelta(days=days)
    return None


def _resolve_today(today=None) -> datetime.date:
    if today is None:
        return datetime.date.today()
    if isinstance(today, datetime.datetime):
        return today.date()
    if isinstance(today, datetime.date):
        return today
    if isinstance(today, str):
        try:
            d = _parse_posted_date(today, datetime.date.today())
            if d is not None:
                return d
        except Exception:
            pass
    return datetime.date.today()


def _posted_age_days(job: Dict[str, Any], today: datetime.date):
    """返回 (age_days|None, 展示文本, 是否有过非空值)。认不出只影响 warning。"""
    saw_text = ""
    for key in _POSTED_KEYS:
        if key not in job:
            continue
        raw = job.get(key)
        txt = _text(raw)
        if not txt:
            continue
        d = _parse_posted_date(raw, today)
        if d is not None:
            return (today - d).days, d.isoformat(), True
        if not saw_text:
            saw_text = txt
    return None, saw_text, bool(saw_text)


def _fmt_k(value: float) -> str:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    if f.is_integer():
        return str(int(f))
    return ("%.2f" % f).rstrip("0").rstrip(".")


# ---------------------------------------------------------------------------
# 去重键
# ---------------------------------------------------------------------------


def job_key(job: Dict[str, Any]) -> str:
    """归一化的「公司|岗位」键；任一侧缺失返回 ""（不参与 seen 去重）。"""
    if not isinstance(job, dict):
        return ""
    company = _compact_key(_first_text(job, _COMPANY_KEYS))
    title = _compact_key(_first_text(job, _TITLE_KEYS))
    if not company or not title:
        return ""
    return company + "|" + title


# ---------------------------------------------------------------------------
# 单个岗位匹配
# ---------------------------------------------------------------------------


def _match_core(job, c: Dict[str, Any], today: datetime.date, seen: set) -> Dict[str, Any]:
    if not isinstance(job, dict):
        return {
            "match": False,
            "reasons": ["岗位数据格式异常（不是 dict 对象）"],
            "warnings": [],
        }

    reasons: List[str] = []
    warnings: List[str] = []
    strict = bool(c.get("strict_unknown", True))
    noted = set()

    def unknown(note_key: str, what: str, criterion: str) -> None:
        if note_key in noted:
            return
        noted.add(note_key)
        if strict:
            reasons.append("%s未知，无法按%s筛" % (what, criterion))
        else:
            warnings.append("%s未知，未按%s筛" % (what, criterion))

    # [1] 城市
    city = c["city"]
    if city:
        job_city = _first_text(job, _CITY_KEYS)
        norm_city = _norm_text(job_city)
        if not norm_city:
            unknown("city", "城市", "城市")
        elif _norm_text(city) not in norm_city:
            reasons.append("城市「%s」不在目标城市「%s」" % (job_city, city))

    # [2] 区县 / 商圈：areaDistrict 或 businessDistrict 命中的文本
    d_inc = c["district_include"]
    d_exc = c["district_exclude"]
    if d_inc or d_exc:
        area = _text(job.get("areaDistrict"))
        business = _text(job.get("businessDistrict"))
        district_text = " ".join(x for x in (area, business) if x)
        norm_district = _norm_text(district_text)
        if not norm_district:
            # 两个条件共用一个 unknown 提示，避免重复。
            unknown("district", "区县/商圈", "区县")
        else:
            if d_inc:
                hits = [t for t in d_inc if _norm_text(t) in norm_district]
                if not hits:
                    reasons.append("区县/商圈未命中：" + "、".join(d_inc))
            if d_exc:
                hits = [t for t in d_exc if _norm_text(t) in norm_district]
                if hits:
                    reasons.append("区县/商圈命中排除项：" + "、".join(hits))

    # [3] 薪资下限：上限不够才淘汰，下限不够但上限达到只提醒
    floor = c["salary_floor_k"]
    if floor > 0:
        salary_text = _first_text(job, _SALARY_KEYS)
        rng = parse_salary(salary_text)
        if rng is None:
            if not _norm_text(salary_text):
                unknown("salary", "薪资", "薪资下限")
            elif "salary" not in noted:
                noted.add("salary")
                if strict:
                    reasons.append(
                        "薪资「%s」无法识别为月薪范围，无法核对下限 %sK"
                        % (salary_text, _fmt_k(floor))
                    )
                else:
                    warnings.append(
                        "薪资「%s」无法识别为月薪范围，未按薪资下限筛" % salary_text
                    )
        else:
            lo, hi = rng
            if hi < floor:
                reasons.append(
                    "薪资上限 %sK 低于薪资下限 %sK（%s）"
                    % (_fmt_k(hi), _fmt_k(floor), salary_text)
                )
            elif lo < floor:
                warnings.append(
                    "薪资下限 %sK 低于底线 %sK，但上限 %sK 达到，建议看薪资构成"
                    % (_fmt_k(lo), _fmt_k(floor), _fmt_k(hi))
                )

    # [4] 经验 / 学历 / 行业 / 规模 / 阶段
    for field, keys, what, criterion in (
        ("experience_include", _EXPERIENCE_KEYS, "经验要求", "经验"),
        ("degree_include", _DEGREE_KEYS, "学历要求", "学历"),
        ("industry_include", _INDUSTRY_KEYS, "公司行业", "行业"),
        ("scale_include", _SCALE_KEYS, "公司规模", "规模"),
        ("stage_include", _STAGE_KEYS, "公司融资阶段", "融资阶段"),
    ):
        wanted = c[field]
        if not wanted:
            continue
        actual = _first_text(job, keys)
        norm_actual = _norm_text(actual)
        if not norm_actual:
            unknown(field, what, criterion)
            continue
        if not any(_norm_text(t) in norm_actual for t in wanted):
            reasons.append(
                "%s「%s」不在目标范围：%s" % (what, actual, "、".join(wanted))
            )

    # [5] 福利：include 要全部出现；exclude 任一出现就淘汰
    w_inc = c["welfare_include"]
    w_exc = c["welfare_exclude"]
    if w_inc or w_exc:
        welfare = _welfare_text(job)
        norm_welfare = _norm_text(welfare)
        if not norm_welfare:
            unknown("welfare", "福利信息", "福利")
        else:
            if w_inc:
                missing = [t for t in w_inc if _norm_text(t) not in norm_welfare]
                if missing:
                    reasons.append("福利未全部满足，缺少：" + "、".join(missing))
            if w_exc:
                hits = [t for t in w_exc if _norm_text(t) in norm_welfare]
                if hits:
                    reasons.append("福利命中排除项：" + "、".join(hits))

    # [6] 标题排除词
    if c["exclude_title_keywords"]:
        title = _first_text(job, _TITLE_KEYS)
        norm_title = _norm_text(title)
        if not norm_title:
            unknown("title", "岗位名称", "排除标题词")
        else:
            hits = [t for t in c["exclude_title_keywords"] if _norm_text(t) in norm_title]
            if hits:
                reasons.append("标题含排除词：" + "、".join(hits))

    # [7] 公司黑名单
    if c["company_blacklist"]:
        company = _first_text(job, _COMPANY_KEYS)
        norm_company = _norm_text(company)
        if not norm_company:
            unknown("company", "公司名称", "公司黑名单")
        else:
            hits = [t for t in c["company_blacklist"] if _norm_text(t) in norm_company]
            if hits:
                reasons.append("公司命中黑名单：" + "、".join(hits))

    # [8] 排除关键词 / 必须关键词：可搜索文本（title/company/skills/labels/welfare 等）
    if c["exclude_keywords"] or c["must_include_keywords"]:
        haystack = _searchable_text(job)
        norm_hay = _norm_text(haystack)
        if not norm_hay:
            if c["exclude_keywords"]:
                unknown("searchable", "可搜索文本", "排除关键词")
            if c["must_include_keywords"]:
                unknown("searchable", "可搜索文本", "必须关键词")
        else:
            if c["exclude_keywords"]:
                hits = [t for t in c["exclude_keywords"] if _norm_text(t) in norm_hay]
                if hits:
                    reasons.append("命中排除关键词：" + "、".join(hits))
            if c["must_include_keywords"]:
                missing = [
                    t for t in c["must_include_keywords"] if _norm_text(t) not in norm_hay
                ]
                if missing:
                    reasons.append("未包含必须关键词：" + "、".join(missing))

    # [9] 已见岗位（库里已有同公司同岗位）
    if seen and c.get("skip_seen", True):
        key = job_key(job)
        if not key:
            if strict:
                reasons.append("公司或岗位名称未知，无法比对库里已有岗位")
            else:
                warnings.append("公司或岗位名称未知，未比对库里已有岗位")
        elif key in seen:
            reasons.append("库里已有同公司同岗位")

    # [10] 发布时间超过 N 天：未知 / 认不出只 warning，绝不淘汰（strict 亦如此）
    max_age = c["max_post_age_days"]
    if max_age > 0:
        age, posted_text, had_value = _posted_age_days(job, today)
        if age is None:
            if had_value:
                warnings.append(
                    "发布时间无法识别（%s），未按发布时间筛" % posted_text[:40]
                )
            else:
                warnings.append("发布时间未知，未按发布时间筛")
        elif age < 0:
            warnings.append("发布时间 %s 晚于今天，未按发布时间筛" % posted_text)
        elif age > max_age:
            reasons.append(
                "发布时间 %s 距今 %d 天，超过设定 %d 天"
                % (posted_text, age, max_age)
            )

    return {"match": len(reasons) == 0, "reasons": reasons, "warnings": warnings}


def match_job(
    job: Dict[str, Any],
    criteria: Optional[Dict[str, Any]] = None,
    today=None,
) -> Dict[str, Any]:
    """筛选单个 BOSS job。

    参数
    ----
    job : BOSS job dict（zpData.jobList 元素）
    criteria : 可以是已经 normalize 过的 criteria，也可以直接给 raw dict
        （内部会再 normalize 一次，合法且幂等；None = 全默认、全部通过）。
    today : 只影响 max_post_age_days；date/datetime/ISO 字符串，默认今天。

    返回
    ----
    {"match": bool, "reasons": [阻断原因...], "warnings": [不阻断提示...]}
    """
    c = normalize_criteria(criteria)
    return _match_core(job, c, _resolve_today(today), set(c["seen_keys"]))


# ---------------------------------------------------------------------------
# 批量筛选
# ---------------------------------------------------------------------------


def filter_jobs(
    jobs: Optional[Any] = None,
    criteria: Optional[Dict[str, Any]] = None,
    today=None,
) -> Dict[str, Any]:
    """批量筛选 BOSS job 列表。

    返回 dict（完整结构见模块顶部文档）：
      matched / rejected / warnings / results / total / matched_count /
      rejected_count / summary。
    不修改传入的 jobs 或其中任何 job；matched 与 rejected[*].job 是原 job 引用，
    results 与输入一一对应，顺序不变。jobs=None → 空结果；单个 dict → 一个岗位。
    """
    c = normalize_criteria(criteria)
    if jobs is None:
        seq: List[Any] = []
    elif isinstance(jobs, dict):
        seq = [jobs]
    elif isinstance(jobs, str):
        seq = [jobs]
    else:
        try:
            seq = list(jobs)
        except TypeError:
            seq = [jobs]

    today_date = _resolve_today(today)
    seen = set(c["seen_keys"])

    matched: List[Any] = []
    rejected: List[Dict[str, Any]] = []
    results: List[Dict[str, Any]] = []
    warning_items: List[Dict[str, Any]] = []

    for job in seq:
        result = _match_core(job, c, today_date, seen)
        results.append(
            {
                "job": job,
                "match": result["match"],
                "reasons": result["reasons"],
                "warnings": result["warnings"],
            }
        )
        if result["match"]:
            matched.append(job)
        else:
            rejected.append(
                {
                    "job": job,
                    "reasons": result["reasons"],
                    "warnings": result["warnings"],
                }
            )
        if result["warnings"]:
            warning_items.append({"job": job, "warnings": result["warnings"]})

    total = len(seq)
    summary = "共 %d 个岗位：通过 %d，未通过 %d" % (total, len(matched), len(rejected))
    return {
        "matched": matched,
        "rejected": rejected,
        "warnings": warning_items,
        "results": results,
        "total": total,
        "matched_count": len(matched),
        "rejected_count": len(rejected),
        "summary": summary,
    }


if __name__ == "__main__":  # 手工冒烟：不联网、不读写任何文件
    _demo = {
        "jobName": "抖音电商运营主管",
        "salaryDesc": "15-25K·13薪",
        "jobExperience": "3-5年",
        "jobDegree": "本科",
        "cityName": "上海",
        "areaDistrict": "浦东新区",
        "businessDistrict": "陆家嘴",
        "brandName": "示例科技有限公司",
        "brandStageName": "A轮",
        "brandIndustry": "电子商务",
        "brandScaleName": "100-499人",
        "jobLabels": ["抖音", "电商运营"],
        "skills": ["千川投放", "直播运营"],
        "welfareList": ["五险一金", "带薪年假"],
        "daysPerWeekDesc": "双休",
        "leastMonthDesc": "13薪",
    }
    _criteria = criteria_from_config(
        {
            "city_include": ["上海"],
            "salary_floor_k": 15,
            "experience_include": ["3-5年"],
            "degree_include": ["本科"],
            "industry_include": ["电子商务"],
            "welfare_include": ["双休", "五险一金"],
            "exclude_title_keywords": ["实习", "销售"],
            "max_post_age_days": 30,
        }
    )
    _result = filter_jobs([_demo], _criteria, today="2026-12-24")
    print(_result["summary"])
    for _why in _result["results"][0]["reasons"]:
        print("  -", _why)
    for _warn in _result["results"][0]["warnings"]:
        print("  ~", _warn)
