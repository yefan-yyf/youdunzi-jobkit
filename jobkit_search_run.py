#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""大范围找岗位：在用户已登录的 BOSS 搜索页上下文里串行读 joblist.json，
再用 jobkit_search 的本地规则筛选。只在用户点「开始找岗位」后运行一轮。

边界：
- 只用受控 Chrome 当前已登录的 BOSS 页面上下文，不动 cookies、不自动登录；
- 只读 BOSS 搜索列表接口；不点开职位、不点「立即沟通」、不投递；
- 串行、节流；遇到 code 37（环境异常）只刷新页面重试一次，仍然失败就停；
- 每轮最多 600 条、搜索词最多 3 个、每个词最多 20 页；
- 结果先存 data/search/srch-*.json，是否入库/交给 AI 初筛由用户在页面勾选后确认。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
from pathlib import Path

import jobkit_browser as jb
import jobkit_search as jss
import jobkit_trash as jtrash

MAX_ITEMS = 600
MAX_PAGES = 20
_LOCK = threading.Lock()
_START_LOCK = threading.Lock()
_ACTIVE = {"run_id": ""}
_EX_LOCK = threading.Lock()
_MAX_REASON = 240
_ID_RE = re.compile(r"^srch-[0-9a-z-]{6,40}$")
# BOSS 岗位搜索页的真实 URL 是 /web/geek/job?...（单数），也兼容 /jobs。
# 从主机和路径边界匹配，避免查询串里带这串的岗位详情页被误认成搜索页。
_BOSS_SEARCH_URL_RE = re.compile(
    r"^https?://(?:[^/]+\.)?zhipin\.com/web/geek/jobs?(?:[/?#]|$)", re.IGNORECASE
)

_CITY_FALLBACK = {
    "全国": "100010000", "北京": "101010100", "上海": "101020100",
    "广州": "101280100", "深圳": "101280600", "杭州": "101210100", "成都": "101270100",
}


class SearchError(ValueError):
    pass


# 一轮找岗位运行期间，后台 worker 一直持有它；导入 / 标记不合适 / 撤销不合适
# 也必须先拿到同一把锁再读改写，避免各自拿旧 run 快照互相覆盖。仅进程内有效。
_RUN_GUARDS: dict = {}
_RUN_GUARDS_LOCK = threading.Lock()


def _acquire_run_guard(rid: str) -> bool:
    key = str(rid or "")
    with _RUN_GUARDS_LOCK:
        lock = _RUN_GUARDS.get(key)
        if lock is None:
            lock = threading.Lock()
            _RUN_GUARDS[key] = lock
    return bool(lock.acquire(blocking=False))


def _release_run_guard(rid: str) -> None:
    key = str(rid or "")
    with _RUN_GUARDS_LOCK:
        lock = _RUN_GUARDS.get(key)
    if lock is not None:
        try:
            lock.release()
        except RuntimeError:
            pass


def is_boss_search_url(url: str) -> bool:
    """是否是 BOSS 岗位搜索结果列表页（真实 /job 与旧版 /jobs 都兼容）。"""
    return bool(_BOSS_SEARCH_URL_RE.match(str(url or "").strip()))


def is_boss_job_detail_url(url: str) -> bool:
    """是否是 BOSS 主站 / 子域的岗位详情页 URL（拒绝把任意含该子串的链接交给浏览器）。"""
    try:
        parsed = urllib.parse.urlsplit(str(url or "").strip())
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    return (parsed.scheme.lower() in ("http", "https")
            and (host == "zhipin.com" or host.endswith(".zhipin.com"))
            and "/job_detail/" in parsed.path)


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _jk():
    # 延迟导入，避免 jobkit <-> runner 循环导入。
    import jobkit as jk
    return jk


def _dir() -> Path:
    return _jk().SEARCH_DIR


def _path(rid: str) -> Path:
    if not _ID_RE.match(str(rid or "")):
        raise SearchError("找不到这一轮找岗位记录")
    return _dir() / (str(rid) + ".json")


def _new_id() -> str:
    return "srch-" + dt.datetime.now().strftime("%y%m%d-%H%M%S") + "-" + secrets.token_hex(3)


def _save(run: dict) -> None:
    run["updated_at"] = _now()
    p = _path(run.get("id") or "")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".%d.tmp" % os.getpid())
    tmp.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _load(rid: str) -> dict:
    p = _path(rid)
    try:
        run = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        raise SearchError("找不到这一轮找岗位记录")
    if not isinstance(run, dict) or not isinstance(run.get("items"), list):
        raise SearchError("这一轮找岗位记录已损坏")
    return run


def _recount(run: dict) -> None:
    items = run.get("items") or []
    m = sum(1 for it in items if it.get("match"))
    manual = sum(1 for it in items if it.get("manual_excluded"))
    rejected = sum(1 for it in items if not it.get("match") and not it.get("manual_excluded"))
    run["fetched"] = len(items)
    run["matched"] = m
    run["rejected"] = rejected
    run["manual_excluded_count"] = manual
    run["counts"] = {"fetched": len(items), "matched": m, "rejected": rejected,
                     "manual_excluded": manual}


def _summary(run: dict) -> dict:
    items = run.get("items") or []
    m = sum(1 for it in items if it.get("match"))
    manual = sum(1 for it in items if it.get("manual_excluded"))
    rejected = sum(1 for it in items if not it.get("match") and not it.get("manual_excluded"))
    return {
        "id": run.get("id") or "",
        "created_at": run.get("created_at") or "",
        "updated_at": run.get("updated_at") or "",
        "finished_at": run.get("finished_at") or "",
        "status": run.get("status") or "running",
        "phase": run.get("phase") or "",
        "error": run.get("error") or "",
        "queries": run.get("queries") or [],
        "city": run.get("city") or "",
        "pages_requested": run.get("pages_requested") or 0,
        "pages_done": run.get("pages_done") or 0,
        "fetched": len(items), "matched": m, "rejected": rejected,
        "manual_excluded_count": manual,
        "counts": {"fetched": len(items), "matched": m, "rejected": rejected,
                   "manual_excluded": manual},
        "note": run.get("note") or "",
    }


def _exclusions_path() -> Path:
    return _jk().DATA / "search_exclusions.json"


def _url_key(url: str) -> str:
    """用于识别同一条招聘详情链接的稳定 key：忽略 www / 协议 / query / 末尾斜杠。"""
    try:
        u = urllib.parse.urlsplit(str(url or "").strip())
    except Exception:
        return ""
    host = (u.hostname or "").lower()
    if not host:
        return ""
    if host.startswith("www."):
        host = host[4:]
    path = (u.path or "/").rstrip("/") or "/"
    return host + path


def _load_exclusion_doc() -> dict:
    p = _exclusions_path()
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"version": 1, "updated_at": "", "items": []}
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        return {"version": 1, "updated_at": "", "items": []}
    return doc


def _write_exclusion_doc(doc: dict) -> None:
    p = _exclusions_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".%d.tmp" % os.getpid())
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def load_exclusions(limit: int = 100) -> list:
    """最近标成「不合适」的记录，供 UI 显示与下一轮搜索过滤。"""
    doc = _load_exclusion_doc()
    rows = [x for x in doc.get("items") or [] if isinstance(x, dict)]
    rows.sort(key=lambda x: str(x.get("updated_at") or x.get("created_at") or ""), reverse=True)
    if limit is None:
        return rows
    return rows[:max(0, int(limit))]


def _find_exclusion(item: dict, exclusions: list):
    """返回命中 item 的「不合适」记录；同 URL 或 同公司+同岗位名（跨页/跨轮）。"""
    if not isinstance(item, dict):
        return None
    uk = _url_key(item.get("url") or "")
    jk = str(item.get("job_key") or "") or jss.job_key(item)
    for rec in exclusions or []:
        if not isinstance(rec, dict):
            continue
        ruk = str(rec.get("url_key") or _url_key(rec.get("url") or ""))
        if uk and ruk and uk == ruk:
            return rec
    if jk:
        for rec in exclusions or []:
            if isinstance(rec, dict) and str(rec.get("job_key") or "") == jk:
                return rec
    return None


def _apply_exclusion(item: dict, rec: dict) -> None:
    """给 item 套上手动「不合适」：保留原判定，把 match 置 false 供后续流程过滤。"""
    if "auto_match_before_manual" not in item:
        item["auto_match_before_manual"] = bool(item.get("match"))
        item["auto_reasons_before_manual"] = list(item.get("reasons") or [])
        item["auto_warnings_before_manual"] = list(item.get("warnings") or [])
    item["manual_excluded"] = True
    item["manual_exclusion_id"] = str(rec.get("id") or "")
    item["manual_exclude_reason"] = str(rec.get("reason") or "")
    item["manual_excluded_at"] = str(rec.get("updated_at") or rec.get("created_at") or "")
    item["match"] = False


def _restore_excluded_item(item: dict) -> None:
    """撤销后把 item 恢复到标「不合适」之前的自动匹配结果。"""
    if "auto_match_before_manual" in item:
        item["match"] = bool(item.pop("auto_match_before_manual"))
    reasons = item.pop("auto_reasons_before_manual", None)
    if reasons is not None:
        item["reasons"] = reasons
    warnings = item.pop("auto_warnings_before_manual", None)
    if warnings is not None:
        item["warnings"] = warnings
    for k in ("manual_excluded", "manual_exclusion_id", "manual_exclude_reason",
              "manual_excluded_at"):
        item.pop(k, None)


def mark_excluded(run_id: str, item_id: str, reason: str) -> dict:
    """记下「不合适」原因（必填），本轮隐藏该岗位，并让以后搜索也过滤它。"""
    rid = str(run_id or "")
    if not _acquire_run_guard(rid):
        raise SearchError("这一轮还在跑或正在处理，等它完成后再标记不合适（免得后台写回覆盖你的标记）。")
    try:
        return _mark_excluded_locked(run_id, item_id, reason)
    finally:
        _release_run_guard(rid)


def _mark_excluded_locked(run_id: str, item_id: str, reason: str) -> dict:
    run = _load(run_id)
    if run.get("status") == "running":
        raise SearchError("这一轮还在跑，等它完成后再标记不合适（免得后台写回覆盖你的标记）。")
    reason = " ".join(str(reason or "").split())
    if not reason:
        raise SearchError("先写一下为什么不合适，这样以后 AI 才有记录。")
    if len(reason) > _MAX_REASON:
        raise SearchError("不合适的原因最多 %d 字，缩短一点再保存。" % _MAX_REASON)
    items = run.get("items") or []
    item = next((it for it in items if str(it.get("id")) == str(item_id)), None)
    if item is None:
        raise SearchError("找不到这条岗位（记录可能已更新，刷新页面看看）。")
    if item.get("manual_excluded") and item.get("manual_exclusion_id"):
        # 允许改原因，但要更新原记录而不是重复添加。
        pass
    uk = _url_key(item.get("url") or "")
    jk = jss.job_key(item)
    now = _now()
    with _EX_LOCK:
        doc = _load_exclusion_doc()
        rows = [x for x in doc.get("items") or [] if isinstance(x, dict)]
        rec = None
        for r in rows:
            if (uk and str(r.get("url_key") or "") == uk) or (jk and str(r.get("job_key") or "") == jk):
                rec = r
                break
        if rec is None:
            rec = {"id": "ex-" + dt.datetime.now().strftime("%y%m%d-%H%M%S") + "-" + secrets.token_hex(3),
                   "created_at": now}
            rows.append(rec)
        rec["url_key"] = uk
        rec["job_key"] = jk
        rec["url"] = str(item.get("url") or "")
        rec["title"] = str(item.get("title") or "")
        rec["company"] = str(item.get("company") or "")
        rec["location"] = str(item.get("location") or "")
        rec["reason"] = reason
        rec["updated_at"] = now
        rec["run_id"] = str(run_id or "")
        rec["item_id"] = str(item_id or "")
        doc["items"] = rows
        doc["updated_at"] = now
        doc.setdefault("version", 1)
        _write_exclusion_doc(doc)
    _apply_exclusion(item, rec)
    _recount(run)
    _save(run)
    return {"run": run, "exclusion": rec, "exclusions": load_exclusions(100)}


def remove_exclusion(exclusion_id: str, run_id: str = "") -> dict:
    """撤销一条「不合适」。如果在某轮搜索里撤销，同时恢复那一轮的显示。"""
    rid = str(run_id or "").strip()
    if rid:
        if not _acquire_run_guard(rid):
            raise SearchError("这一轮还在跑或正在处理，等它完成后再撤销不合适记录（免得后台写回覆盖）。")
        try:
            return _remove_exclusion_locked(exclusion_id, rid)
        finally:
            _release_run_guard(rid)
    return _remove_exclusion_locked(exclusion_id, "")


def _remove_exclusion_locked(exclusion_id: str, rid: str) -> dict:
    eid = str(exclusion_id or "").strip()
    if not eid:
        raise SearchError("缺少不合适记录的 id。")
    with _EX_LOCK:
        doc = _load_exclusion_doc()
        rows = [x for x in doc.get("items") or [] if isinstance(x, dict)]
        kept = [r for r in rows if str(r.get("id") or "") != eid]
        if len(kept) == len(rows):
            raise SearchError("找不到这条不合适记录（可能已经撤销过）。")
        doc["items"] = kept
        doc["updated_at"] = _now()
        _write_exclusion_doc(doc)
    run = None
    if rid:
        try:
            run = _load(rid)
        except SearchError:
            run = None
        if run is not None:
            changed = False
            for it in run.get("items") or []:
                if str(it.get("manual_exclusion_id") or "") == eid:
                    _restore_excluded_item(it)
                    changed = True
            if changed:
                _recount(run)
                _save(run)
    return {"run": run, "exclusions": load_exclusions(100)}


def _summaries(limit: int = 20) -> list:
    try:
        files = sorted(_dir().glob("srch-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except Exception:
        return []
    out = []
    for p in files[:limit]:
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("items"), list):
                out.append(_summary(raw))
        except Exception:
            continue
    return out


def _reap_stale() -> None:
    """服务重启后，把没有线程在跑但状态还叫 running 的旧记录改成出错。

    每条记录都先拿该 run 的 write guard，再在 guard 内重新读取 active 和磁盘状态；
    拿不到 guard 说明后台 worker 或导入/标记正在处理它，直接跳过。
    锁顺序：先拿每 run 的 guard，再短暂进入 _LOCK 读 _ACTIVE（与 worker 收尾时
    guard → _LOCK 的顺序一致）；start() 在 _LOCK 内对 guard 只做非阻塞获取，不等待，
    因此不会形成等待环。
    """
    try:
        files = list(_dir().glob("srch-*.json"))
    except Exception:
        return
    for p in files:
        rid = p.stem
        if not _acquire_run_guard(rid):
            # worker 正在跑，或导入/标记不合适正在读写这一轮：不能用旧快照覆盖它。
            continue
        try:
            with _LOCK:
                active = _ACTIVE.get("run_id") or ""
            if rid == active:
                continue
            raw = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                continue
            if raw.get("id") != rid or raw.get("status") != "running":
                continue
            # 拿到 guard 后再确认 active：防止 start() 恰好在这期间把同一 id 发布为 active。
            with _LOCK:
                if _ACTIVE.get("run_id") == rid:
                    continue
            raw["status"] = "error"
            raw["phase"] = "上次找岗位被中断"
            raw["error"] = (raw.get("error") or "") or "上次找岗位没有正常结束（服务可能重启过）。重新点「开始找岗位」即可。"
            raw["finished_at"] = raw.get("finished_at") or _now()
            _save(raw)
        except Exception:
            continue
        finally:
            _release_run_guard(rid)


def api_payload() -> dict:
    """GET /api/search 的 payload（不含 items；latest 详情由 /api/search/<id> 取）。"""
    jk = _jk()
    import jobkit_ai as ja
    _reap_stale()
    try:
        cfg = jk.load_config()
        ai = ja.public_config()
        sess = jb.get_session(jk.DATA)
        runs = _summaries(20)
        return {
            "ok": True,
            "configured": bool(ai.get("configured")),
            "ai_configured": bool(ai.get("configured")),
            "model": ai.get("model") or "",
            "browser_running": bool(sess),
            "prefs": jk.search_prefs(),
            "latest": runs[0] if runs else None,
            "runs": runs,
            "exclusions": load_exclusions(100),
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "读取找岗位状态失败：" + str(e)}


def get_run(rid: str) -> dict:
    _reap_stale()
    return _load(rid)


def _pick_boss_tab(port: int) -> dict:
    tabs = jb.list_tabs(port)
    search = [t for t in tabs if is_boss_search_url(t.get("url") or "")]
    if not search:
        search = [t for t in tabs if "zhipin.com" in (t.get("url") or "") and "/job_detail/" not in (t.get("url") or "")]
    if not search:
        raise SearchError("受控 Chrome 里没有发现 BOSS 的岗位搜索页。请先去「招聘平台登录」启动受控浏览器并登录 BOSS，打开搜索结果页，然后回来点「开始找岗位」。")
    return search[0]


_CITY_JS = r"""
(async () => {
  try {
    const target = String(%s || '').trim().replace(/市$/, '');
    const r = await fetch('/wapi/zpCommon/data/city.json', {credentials:'include'});
    const j = await r.json();
    const z = (j && j.zpData) || {};
    let hit = '';
    const walk = (v) => {
      if (Array.isArray(v)) { for (const x of v) walk(x); return; }
      if (!v || typeof v !== 'object') return;
      if (v.name && v.code && String(v.name).trim().replace(/市$/, '') === target) hit = String(v.code);
      if (Array.isArray(v.subLevelModelList)) walk(v.subLevelModelList);
    };
    walk(z.hotCityList || []);
    walk(z.cityList || []);
    return hit || '';
  } catch (e) { return ''; }
})()
"""


def _boss_city_code(ts, city: str) -> str:
    name = str(city or "").strip().replace("市", "")
    if not name or name in ("全国", "不限"):
        return "100010000"
    try:
        got = ts.ev(_CITY_JS % json.dumps(name, ensure_ascii=False))
        if got:
            return str(got)
    except Exception:
        pass
    code = _CITY_FALLBACK.get(name)
    if code:
        return code
    raise SearchError("没在 BOSS 城市列表里找到「%s」。城市只取第一个，请填城市名（例如 上海），留空则全国。" % name)


_BOSS_JS = r"""
(async () => {
  try {
    const rand = (n) => {
      const c = 'abcdefghijklmnopqrstuvwxyz0123456789';
      let s = '';
      for (let i = 0; i < n; i++) s += c[Math.floor(Math.random() * c.length)];
      return s;
    };
    const ck = document.cookie || '';
    const m = ck.match(/(?:^|;\s*)bst=([^;]+)/);
    const h = {
      'Content-Type': 'application/x-www-form-urlencoded',
      'Accept': 'application/json, text/plain, */*',
      'X-Requested-With': 'XMLHttpRequest',
      'token': rand(16),
      'traceId': rand(26)
    };
    if (m) h['zp_token'] = decodeURIComponent(m[1]);
    const r = await fetch('/wapi/zpgeek/search/joblist.json?_=' + Date.now(), {
      method: 'POST', credentials: 'include', headers: h, body: BODY
    });
    const t = await r.text();
    let j = null;
    try { j = JSON.parse(t); } catch (e) {}
    return {http: r.status, json: j, text: j ? '' : String(t || '').slice(0, 300)};
  } catch (e) {
    return {http: 0, error: String(e), text: ''};
  }
})()
"""


class _RateLimited(Exception):
    pass


def _boss_page(ts, query: str, city_code: str, page: int) -> dict:
    params = {
        "page": str(page), "pageSize": "30", "query": query, "city": city_code,
        "expectInfo": "", "multiSubway": "", "multiBusinessDistrict": "", "position": "",
        "jobType": "", "salary": "", "experience": "", "degree": "", "industry": "",
        "scale": "", "stage": "", "scene": "1", "encryptExpectId": "",
    }
    body = urllib.parse.urlencode(params)
    js = _BOSS_JS.replace("BODY", json.dumps(body, ensure_ascii=False))
    got = ts.ev(js)
    if not isinstance(got, dict):
        raise SearchError("BOSS 页面没有返回数据（可能在登录页，或页面已被关闭）。请先在受控 Chrome 里打开并登录 BOSS 搜索结果页。")
    if int(got.get("http") or 0) == 0:
        raise SearchError("读 BOSS 搜索接口失败：" + str(got.get("error") or got.get("text") or "网络错误"))
    j = got.get("json")
    if not isinstance(j, dict):
        raise SearchError("BOSS 搜索接口返回的不是 JSON（HTTP %s）：%s" % (got.get("http"), (got.get("text") or "")[:120]))
    code = j.get("code")
    if code == 37:
        raise _RateLimited(str(j.get("message") or "您的环境存在异常"))
    if code not in (0, None):
        raise SearchError("BOSS 搜索接口返回错误（code %s）：%s" % (code, j.get("message") or "未知错误"))
    if not isinstance(j.get("zpData"), dict):
        raise SearchError("BOSS 搜索接口没有返回 zpData（可能未登录或页面已失效）。")
    return j


def _item_from_raw(raw: dict, idx: int, crit: dict) -> dict:
    """BOSS 的 jobList 单项 → 搜索页面用的 item。"""
    if not isinstance(raw, dict):
        raw = {}
    title = str(raw.get("jobName") or raw.get("jobTitle") or raw.get("title") or "").strip()
    company = str(raw.get("brandName") or raw.get("companyName") or raw.get("company") or "").strip()
    salary = str(raw.get("salaryDesc") or raw.get("salary") or "").strip()
    city_name = str(raw.get("cityName") or "").strip()
    area = str(raw.get("areaDistrict") or "").strip()
    biz = str(raw.get("businessDistrict") or "").strip()
    exp = str(raw.get("jobExperience") or raw.get("experience") or "").strip()
    deg = str(raw.get("jobDegree") or raw.get("degree") or "").strip()
    eid = str(raw.get("encryptJobId") or raw.get("encryptJobID") or "").strip()
    url = ("https://www.zhipin.com/job_detail/%s.html" % eid) if eid else ""
    tags = []
    for key in ("jobLabels", "skills"):
        v = raw.get(key)
        if isinstance(v, list):
            for x in v:
                s = str(x or "").strip()
                if s and s not in tags:
                    tags.append(s)
    welfare = raw.get("welfareList") if isinstance(raw.get("welfareList"), list) else []
    welfare = [str(x).strip() for x in welfare if str(x).strip()]
    extra = {
        "area_district": area, "business_district": biz,
        "industry": str(raw.get("brandIndustry") or "").strip(),
        "scale": str(raw.get("brandScaleName") or "").strip(),
        "stage": str(raw.get("brandStageName") or "").strip(),
        "welfare": welfare[:20],
        "skills": [str(x).strip() for x in (raw.get("skills") or []) if str(x).strip()][:20],
        "boss_name": str(raw.get("bossName") or "").strip(),
        "boss_title": str(raw.get("bossTitle") or "").strip(),
    }
    snip_bits = []
    if exp or deg:
        snip_bits.append(" ".join(x for x in (exp, deg) if x))
    if tags:
        snip_bits.append(" · ".join(tags[:10]))
    if extra["industry"] or extra["scale"] or extra["stage"]:
        snip_bits.append(" · ".join(x for x in (extra["industry"], extra["scale"], extra["stage"]) if x))
    if welfare:
        snip_bits.append("福利：" + "、".join(welfare[:12]))
    if extra["boss_name"] or extra["boss_title"]:
        snip_bits.append("招聘者：" + " ".join(x for x in (extra["boss_name"], extra["boss_title"]) if x))
    snippet = "\n".join(snip_bits)[:700]
    res = jss.match_job(raw, crit)
    job_key = jss.job_key({"title": title, "company": company})
    return {
        "id": "s-%04d" % idx,
        "url": url, "title": title or "未命名岗位", "company": company,
        "job_key": job_key,
        "location": city_name, "salary": salary,
        "experience": exp, "degree": deg, "tags": tags[:10], "snippet": snippet,
        "match": bool(res.get("match")), "reasons": list(res.get("reasons") or []),
        "warnings": list(res.get("warnings") or []), "job_id": "",
        "extra": extra,
    }


def _finish(run: dict, status: str, phase: str, error: str = "") -> None:
    _recount(run)
    run["status"] = status
    run["phase"] = phase
    if error:
        run["error"] = str(error)[:900]
    run["finished_at"] = _now()
    _save(run)


def _worker(rid: str) -> None:
    try:
        _worker_locked(rid)
    finally:
        _release_run_guard(rid)


def _worker_locked(rid: str) -> None:
    jk = _jk()
    try:
        run = _load(rid)
        port = int(run.get("port") or 0)
        tab_id = str((run.get("tab") or {}).get("id") or "")
        if not port or not tab_id:
            raise SearchError("这一轮找岗位没有记录到受控浏览器标签页")
        ts = jb._tab_session(port, tab_id)
        try:
            city = str(run.get("city") or "").strip()
            code = _boss_city_code(ts, city)
            crit = run.get("criteria") or {}
            items = run["items"]
            seen_jobids = set()
            queries = run.get("queries") or []
            pages = int(run.get("pages_requested") or 1)

            stop_all = False
            for qi, query in enumerate(queries):
                for page in range(1, pages + 1):
                    if len(items) >= MAX_ITEMS:
                        run["note"] = "已到本轮最多 %d 条上限，后面的先没读。" % MAX_ITEMS
                        stop_all = True
                        break
                    run["phase"] = "正在读取第 %d/%d 个搜索词 · 第 %d 页" % (qi + 1, len(queries), page)
                    _save(run)
                    try:
                        data = _boss_page(ts, query, code, page)
                    except _RateLimited:
                        run["phase"] = "BOSS 提示访问异常（code 37），刷新页面后再试一次…"
                        _save(run)
                        ts.cmd("Page.reload", {"ignoreCache": False})
                        time.sleep(6.0)
                        try:
                            data = _boss_page(ts, query, code, page)
                        except _RateLimited:
                            raise SearchError("BOSS 风控提示「您的环境存在异常」（code 37）。我刷新页面重试了一次还是被拦。请等几分钟，在受控 Chrome 里确认 BOSS 搜索页能正常打开，减少抓取页数（如 1–2 页）再试。")
                    z = data.get("zpData") or {}
                    jobs = z.get("jobList") or []
                    if not isinstance(jobs, list):
                        jobs = []
                    exclusions = load_exclusions(None)
                    for raw in jobs:
                        if len(items) >= MAX_ITEMS:
                            run["note"] = "已到本轮最多 %d 条上限，后面的先没读。" % MAX_ITEMS
                            stop_all = True
                            break
                        jid = str((raw or {}).get("encryptJobId") or (raw or {}).get("encryptJobID") or "").strip()
                        if jid:
                            if jid in seen_jobids:
                                continue
                            seen_jobids.add(jid)
                        new_item = _item_from_raw(raw if isinstance(raw, dict) else {}, len(items) + 1, crit)
                        hit = _find_exclusion(new_item, exclusions)
                        if hit:
                            _apply_exclusion(new_item, hit)
                        items.append(new_item)
                    run["pages_done"] = page
                    _recount(run)
                    _save(run)
                    if stop_all or not z.get("hasMore"):
                        stop_all = True
                        break
                    time.sleep(1.1 + secrets.randbelow(700) / 1000.0)
                if stop_all:
                    break

            _recount(run)
            run["pages_done"] = run.get("pages_done") or 0
            _finish(run, "done", "完成：抓取 %d 条，命中 %d 条" % (run["fetched"], run["matched"]))
        finally:
            ts.close()
    except Exception as exc:  # noqa: BLE001
        try:
            run = _load(rid)
            _finish(run, "error", "中断", str(exc))
        except Exception:
            pass
    finally:
        with _LOCK:
            if _ACTIVE.get("run_id") == rid:
                _ACTIVE["run_id"] = ""


def start(prefs: dict = None) -> dict:
    """保存条件并创建一轮找岗位，后台线程跑完后写回同一记录。

    启动请求用 _START_LOCK 串行，避免两个并发 start 同时读到"没有活动 run"。
    _LOCK 只包住两小段：先判活动 run 再保存/读回条件；以及占写锁并发布新 run。
    重复或并发失败的那次请求不能改写正在跑那一轮的条件；浏览器/tab 探测放在
    _LOCK 之外，避免拖住 reaper 和进度读取。
    """
    jk = _jk()
    with _START_LOCK:
        with _LOCK:
            # 先判断有没有活动 run，再保存条件：运行中重复启动失败时不能写配置。
            if _ACTIVE.get("run_id"):
                raise SearchError("已有一轮找岗位在跑，等它结束或刷新页面看进度。")
            if prefs is not None:
                jk.save_search_prefs(prefs)
            saved = jk.search_prefs()
        queries = [str(q).strip() for q in (saved.get("search_queries") or []) if str(q).strip()][:3]
        if not queries:
            raise SearchError("先填至少 1 个搜索词，再开始找岗位。")
        pages = int(saved.get("search_pages") or 3)
        pages = max(1, min(MAX_PAGES, pages))
        sess = jb.get_session(jk.DATA)
        if not sess:
            raise SearchError("受控浏览器还没启动。请先点顶部「招聘平台登录」启动受控浏览器，在里面登录 BOSS 并打开岗位搜索结果页，再回来点「开始找岗位」。")
        port = int(sess.get("port") or 0)
        tab = _pick_boss_tab(port)

        # 构造 criteria：把库里已有岗位的 job_key 作为 seen_keys。
        crit = jss.normalize_criteria(saved)
        if crit.get("skip_seen", True):
            keys = []
            try:
                for j in jk.list_jobs():
                    k = jss.job_key(j)
                    if k:
                        keys.append(k)
            except Exception:
                keys = []
            crit["seen_keys"] = keys
            crit["skip_seen"] = True

        with _LOCK:
            # 正常不会有第二个 start 绕过 _START_LOCK；仍再检查一次，守住发布这一刻。
            if _ACTIVE.get("run_id"):
                raise SearchError("已有一轮找岗位在跑，等它结束或刷新页面看进度。")
            rid = _new_id()
            run = {
                "id": rid, "created_at": _now(), "updated_at": _now(), "finished_at": "",
                "status": "running", "phase": "准备读取 BOSS 搜索列表", "error": "", "note": "",
                "queries": queries, "city": crit.get("city") or "", "pages_requested": pages,
                "pages_done": 0, "port": port,
                "tab": {"id": tab.get("id") or "", "title": tab.get("title") or "", "url": tab.get("url") or ""},
                "criteria": crit, "items": [], "fetched": 0, "matched": 0, "rejected": 0,
                "counts": {"fetched": 0, "matched": 0, "rejected": 0},
            }
            # 先占住这一轮的写锁，再让 run 对 UI/导入可见；锁由后台 worker 一直持有到结束。
            if not _acquire_run_guard(rid):
                raise SearchError("已有一轮找岗位在跑或正在收尾，等它结束后再试。")
            try:
                _ACTIVE["run_id"] = rid
                _save(run)
            except Exception:
                if _ACTIVE.get("run_id") == rid:
                    _ACTIVE["run_id"] = ""
                _release_run_guard(rid)
                raise
        try:
            th = threading.Thread(target=_worker, args=(rid,), daemon=True, name="jobkit-search")
            th.start()
        except Exception:
            with _LOCK:
                _ACTIVE["run_id"] = ""
            try:
                _finish(run, "error", "中断", "后台线程没有启动成功")
            finally:
                _release_run_guard(rid)
            raise
        return run


def _id_set(ids) -> set:
    if isinstance(ids, str):
        ids = [ids]
    if not isinstance(ids, (list, tuple, set)):
        raise SearchError("要操作的岗位列表格式不对")
    return {str(x) for x in ids if str(x).strip()}


def import_selected(run_id: str, ids) -> tuple:
    """勾选的岗位入岗位库，返回 (新增数, 已存在数, run)。

    默认导入本轮的命中岗位；用户明确勾选并被本地条件淘汰的岗位也允许导入
    （原未通过原因会记在岗位备注里）。「不合适记录」里的岗位需先撤销。
    """
    rid = str(run_id or "")
    if not _acquire_run_guard(rid):
        raise SearchError("这一轮找岗位还在跑或正在处理，等它完成后再导入（免得后台写回覆盖）。")
    try:
        return _import_selected_locked(run_id, ids)
    finally:
        _release_run_guard(rid)


def _trashed_old_ids(jk, ids) -> list:
    """返回仍在回收站里的旧 job_id（调用方必须持有 jtrash.LOCK）。

    只用于可选的兼容层：老测试替身没有 ``trash_dir``，真实 jobkit 一定有。
    回收站目录损坏时不吞异常，让调用方 fail-closed，不能当成「没有回收站」。
    """
    trash_dir_fn = getattr(jk, "trash_dir", None)
    if not callable(trash_dir_fn):
        return []
    trash_dir = trash_dir_fn()
    out = []
    for raw in ids:
        jid = str(raw or "")
        if jid and jid not in out and jtrash.is_trashed(trash_dir, jid):
            out.append(jid)
    return out


def _trashed_url_conflicts(jk, entries) -> list:
    """返回选中条目里「规范 URL 命中回收站」的回收站 job_id（调用方必须持有 jtrash.LOCK）。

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
    url_index = {}
    for entry in jtrash.trash_url_index(trash_dir) or []:
        key = str(entry.get("url_key") or "")
        tid = str(entry.get("id") or "")
        if key and tid and tid not in url_index.setdefault(key, []):
            url_index[key].append(tid)
    out = []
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


def _excluded_selected_items(selected: list) -> list:
    """Return selected items blocked by 「不合适记录」.

    Check both the per-run manual_excluded marker and the current global
    exclusion list (same URL or company+title).  The latter covers an older
    run whose saved items predate a later 「不合适」 decision: that item must
    not become importable/screenable through manual pick without revoking the
    exclusion first.
    """
    exclusions = load_exclusions(None)
    return [it for it in selected
            if it.get("manual_excluded") or _find_exclusion(it, exclusions)]


def _import_selected_locked(run_id: str, ids) -> tuple:
    jk = _jk()
    run = _load(run_id)
    if run.get("status") == "running":
        raise SearchError("这一轮找岗位还在跑，等它完成后再导入。")
    wanted = _id_set(ids)
    if not wanted:
        raise SearchError("先勾选要导入的岗位。")
    all_items = run.get("items") or []
    selected = [it for it in all_items if str(it.get("id")) in wanted]
    if not selected:
        raise SearchError("没有可导入的岗位；请确认选中的条目仍在当前这一轮结果中。")
    manual = _excluded_selected_items(selected)
    if manual:
        raise SearchError(
            "选中的岗位里有已标为「不合适」的记录（%s）。本次没有导入任何岗位；"
            "请先在「不合适记录」里撤销后再导入。" % "、".join(
                str(it.get("title") or it.get("id") or "") for it in manual))
    added = existed = 0
    old_ids = [str(it.get("job_id") or "") for it in selected]
    # 整批预检、循环和写回共用回收站锁。这样「预检通过后、循环读旧岗位前」
    # 同进程的移入回收站操作必须等本批结束，不会半途把旧岗位截走造成部分导入。
    # 锁内只做本地读写：text 非空时 jk.capture 不会打开页面补 JD（不会触网）。
    with jtrash.LOCK:
        trashed = _trashed_old_ids(jk, old_ids)
        if trashed:
            raise SearchError(
                "选中的岗位里有已移入回收站的岗位（%s）。本次没有导入任何岗位，旧关联保持不变；"
                "请先到「回收站」恢复这些岗位后再导入。" % "、".join(trashed))
        url_trashed = _trashed_url_conflicts(
            jk, [(it.get("job_id"), it.get("url")) for it in selected])
        if url_trashed:
            raise SearchError(
                "选中的岗位里有 URL 命中回收站的岗位（回收站岗位 %s）。本次未导入任何岗位，"
                "旧关联保持不变；请先到「回收站」恢复这些岗位后再导入。" % "、".join(url_trashed))
        for it in selected:
            old = str(it.get("job_id") or "")
            if old:
                try:
                    jk.load_job(old)
                    existed += 1
                    continue
                except jtrash.JobTrashedError:
                    # 预检后仍可能被不遵守本进程锁的外部写者移走：绝不吞掉后清空旧关联。
                    raise SearchError(
                        "岗位 %s 在回收站里，不能重新导入；旧关联没有清空。"
                        "请先到「回收站」恢复后再试。" % old)
                except jtrash.TrashError:
                    # 回收站目录读不了时也不能猜成「岗位不存在」而清空旧关联。
                    raise
                except Exception:
                    it["job_id"] = ""
            meta_bits = [it.get("title"), it.get("company"), it.get("location"), it.get("salary")]
            meta = " ".join(str(x) for x in meta_bits if x)
            snip = str(it.get("snippet") or "").strip()
            text = (meta + "\n" + snip).strip() if snip else meta
            # 只有真正的空文本才跳过；\x00 / 纯空白若送进 capture 会退化成按 URL
            # 打开详情，在锁内触网。这里与 jobkit.clean_text 的判空保持一致。
            if not text.replace("\x00", "").strip():
                continue
            job, ex = jk.capture({
                "url": it.get("url") or "", "title": it.get("title") or "未命名岗位",
                "company": it.get("company") or "", "location": it.get("location") or "",
                "salary": it.get("salary") or "", "text": text, "source": "BOSS直聘",
            })
            it["job_id"] = job["id"]
            if ex:
                existed += 1
            else:
                added += 1
                if it.get("match"):
                    note = "[找岗位] 从搜索列表导入，当前只有列表卡片摘要，JD 尚未打开详情页采集。"
                else:
                    reasons = [str(r).strip() for r in (it.get("reasons") or [])
                               if str(r).strip()]
                    note = ("[找岗位] 手动选择未通过岗位导入（原筛选未通过：%s）。"
                            "当前只有列表卡片摘要，JD 尚未打开详情页采集。"
                            % ("；".join(reasons) or "后台未给出原因"))
                if not (job.get("notes") or "").strip():
                    job["notes"] = note
                jk.add_event(job, "从「找岗位」导入（待补完整 JD）")
                jk.save_job(job)
        _save(run)
    return added, existed, run


def _screen_worker(rid: str) -> None:
    jk = _jk()
    import jobkit_screen as jscr
    try:
        jscr.grade_run(rid)
    finally:
        with jk._SCREEN_LOCK:
            if jk._SCREEN_ACTIVE.get("run_id") == rid:
                jk._SCREEN_ACTIVE["run_id"] = ""


def screen_selected(run_id: str, ids) -> dict:
    """把勾选的岗位交给 AI 初筛（走 jobkit_screen 的卡片分级）。

    允许用户手动勾选被本地条件淘汰的岗位；「不合适记录」里的岗位需先撤销。
    """
    jk = _jk()
    import jobkit_screen as jscr
    import jobkit_ai as ja
    if not ja.public_config().get("configured"):
        raise SearchError("还没有配置 AI。请先去「AI 设置」填 OpenAI 兼容接口、模型和 Key。")
    run = _load(run_id)
    wanted = _id_set(ids)
    if not wanted:
        raise SearchError("先勾选要交给 AI 初筛的岗位。")
    all_items = run.get("items") or []
    selected = [it for it in all_items if str(it.get("id")) in wanted]
    if not selected:
        raise SearchError("没有可交给 AI 初筛的岗位；请确认选中的条目仍在当前这一轮结果中。")
    manual = _excluded_selected_items(selected)
    if manual:
        raise SearchError(
            "选中的岗位里有已标为「不合适」的记录（%s）。本次没有交给 AI 初筛；"
            "请先在「不合适记录」里撤销后再试。" % "、".join(
                str(it.get("title") or it.get("id") or "") for it in manual))
    cards = []
    for it in selected:
        ex = it.get("extra") if isinstance(it.get("extra"), dict) else {}
        cards.append({
            "url": it.get("url") or "", "title": it.get("title") or "", "company": it.get("company") or "",
            "location": it.get("location") or "", "salary": it.get("salary") or "",
            "tags": it.get("tags") or [], "experience": it.get("experience") or "",
            "degree": it.get("degree") or "", "site": "BOSS", "extra": ex,
            "snippet": it.get("snippet") or "",
        })
    with jk._SCREEN_LOCK:
        if jk._SCREEN_ACTIVE.get("run_id"):
            raise SearchError("已有一轮 AI 初筛在跑，等它结束或刷新「AI 初筛」看进度。")
        overridden = sum(1 for it in selected if not it.get("match"))
        note = "来自找岗位 %s，共 %d 条" % (run_id, len(cards))
        if overridden:
            note += "（含手动选中的未通过 %d 条）" % overridden
        srun = jscr.create_run_from_cards(run.get("tab") or {}, cards, source="search",
                                          note=note)
        jk._SCREEN_ACTIVE["run_id"] = srun["id"]
    try:
        th = threading.Thread(target=_screen_worker, args=(srun["id"],), daemon=True, name="jobkit-screen-from-search")
        th.start()
    except Exception:
        with jk._SCREEN_LOCK:
            jk._SCREEN_ACTIVE["run_id"] = ""
        jscr.mark_error(srun["id"], "后台线程没有启动成功")
        raise
    return srun


_DETAIL_JS = r"""
(() => {
  const d = document.querySelector('.job-detail') || document.body;
  const t = (d.innerText || '').replace(/\u00a0/g, ' ').replace(/\r/g, '');
  let start = t.indexOf('职位描述');
  if (start < 0) {
    const m = /岗位职责\s*[:：]/.exec(t);
    if (m) start = m.index;
  }
  if (start < 0) return null;
  let end = t.indexOf('更多职位');
  if (end < 0) end = t.indexOf('看过该职位的人还看了');
  if (end < 0) end = t.length;
  const text = t.slice(start, end).replace(/\n{3,}/g, '\n\n').trim();
  return {text: text.slice(0, 12000), title: document.title || '', href: location.href || '', chars: text.length};
})()
"""


def fetch_detail_text(port: int, url: str, timeout: float = 20.0) -> dict:
    """打开一个 BOSS 职位详情页，只读取正文并返回 {text,title,href,chars}。

    只读用户已选择岗位的公开详情页；不点沟通、不投递。失败时抛 SearchError。
    """
    url = str(url or "").strip()
    if not is_boss_job_detail_url(url):
        raise SearchError("只能自动补全 BOSS 职位详情页（https://www.zhipin.com/job_detail/…）。其他来源请用招聘页上的采集书签。")
    tab = jb.new_tab(port, url)
    tid = str(tab.get("id") or "")
    if not tid:
        raise SearchError("没能打开岗位详情页标签。")
    deadline = time.time() + timeout
    got = None
    ts = jb._tab_session(port, tid)
    try:
        while time.time() < deadline:
            time.sleep(1.0)
            try:
                r = ts.ev(_DETAIL_JS)
            except Exception:
                r = None
            if isinstance(r, dict) and len(str(r.get("text") or "")) >= 200:
                got = r
                break
    finally:
        try:
            ts.close()
        except Exception:
            pass
        try:
            jb.close_tab(port, tid)
        except Exception:
            pass
    if not got:
        raise SearchError("打开岗位详情页后没读到完整的「职位描述」。可能是登录失效、验证页或页面改版；请在受控 Chrome 里打开这个岗位确认后重试。")
    text = str(got.get("text") or "").strip()
    # .job-detail 的正文后面还接着招聘者、竞争力分析、公司介绍、工商信息、地址等；
    # 只保留岗位描述本身，避免把整段公司页面内容当成 JD 送给 AI。
    for marker in ("\n竞争力分析", "\nBOSS 安全提示", "\n公司介绍", "\n工商信息",
                   "\n工作地址", "\n更多职位", "\n看过该职位的人还看了"):
        pos = text.find(marker)
        if pos > 50:
            text = text[:pos].rstrip()
            break
    href = str(got.get("href") or "")
    return {"text": text, "title": str(got.get("title") or ""), "href": href, "chars": len(text)}


def fetch_job_jd(job_id: str, timeout: float = 20.0) -> dict:
    """在受控 Chrome 里打开一个 BOSS 岗位详情页，只读取正文并回写该岗位的 jd。

    只用于 search 导入的 BOSS 详情链接；不点沟通、不投递、不改状态。
    返回 job_detail。失败时抛 SearchError。

    浏览器读取在岗位锁外进行；补全期间用户可能同时改备注、改链接、改 JD 或移入
    回收站。落库前在共享岗位锁内重新读取最新岗位，只合并 JD 所需字段；若 JD /
    链接已被并发修改，或岗位被移入 / 恢复过，则拒绝这次晚到的结果，避免用旧
    快照整份覆盖用户修改。
    """
    jk = _jk()
    started_at = dt.datetime.now().astimezone().isoformat(timespec="microseconds")
    job = jk.load_job(job_id)
    url = str(job.get("url") or "").strip()
    if not is_boss_job_detail_url(url):
        raise SearchError("只能自动补全 BOSS 职位详情页（https://www.zhipin.com/job_detail/…）。其他来源请用招聘页上的采集书签。")
    old_jd = str(job.get("jd") or "")
    sess = jb.get_session(jk.DATA)
    if not sess:
        raise SearchError("受控浏览器还没启动。请先到「招聘平台登录」启动它，并确认 BOSS 已登录。")
    port = int(sess.get("port") or 0)
    got = fetch_detail_text(port, url, timeout)
    text = got["text"]
    href = str(got.get("href") or "")
    return _commit_fetched_jd(
        jk, job_id, started_at=started_at, expected_url=url,
        expected_jd=old_jd, text=text, href=href)


def _commit_fetched_jd(jk, job_id: str, *, started_at: str, expected_url: str,
                       expected_jd: str, text: str, href: str) -> dict:
    """把抓到的 JD 合并进最新岗位；只包本地读改写，网络 I/O 已在调用方锁外完成。

    以开始抓取时的 JD / 链接作为比较基准：并发人工修改、回收或恢复（即使之后
    又恢复原状）都会让这次结果过期并拒绝写回。备注只替换旧的「列表卡片摘要」
    占位句，其余最新字段原样保留。
    """
    with jtrash.LOCK:
        trash_dir = jk.trash_dir()
        if jtrash.job_trashed_since(trash_dir, job_id, started_at):
            raise jtrash.JobTrashedError(
                "岗位在补全 JD 期间被移入过回收站；晚到的完整 JD 没有写回，"
                "请确认岗位状态后重新补全")
        latest = jk.load_job(job_id)
        if str(latest.get("id") or "") != str(job_id):
            raise SearchError("岗位数据不一致，没有写回补全 JD")
        if str(latest.get("url") or "").strip() != expected_url:
            raise SearchError(
                "岗位链接在补全 JD 期间被修改；旧链接的完整 JD 没有写回，"
                "请用当前链接重新补全")
        if str(latest.get("jd") or "") != expected_jd:
            raise SearchError(
                "岗位 JD 在补全 JD 期间被修改；晚到的完整 JD 没有写回，"
                "请确认当前 JD 后重新补全")
        notes = str(latest.get("notes") or "")
        placeholder = "当前只有列表卡片摘要，JD 尚未打开详情页采集。"
        if placeholder in notes:
            latest["notes"] = notes.replace(placeholder, "已从 BOSS 岗位详情页补全 JD。")
        latest["jd"] = text
        if is_boss_job_detail_url(href):
            latest["url"] = href.split("#")[0]
        jk.add_event(latest, "补全 BOSS 完整 JD（%d 字）" % len(text))
        latest["updated_at"] = jk.now_iso()
        jk.save_job(latest)
        return jk.job_detail(jk.load_job(job_id))
