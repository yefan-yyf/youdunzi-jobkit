# -*- coding: utf-8 -*-
"""四站岗位更新：复用受控 Chrome 的已登录搜索列表，自动去重写入岗位库。

只读各站搜索列表，不登录、不点沟通、不投递、不发送；BOSS 仍走现有受控搜索 API，
猎聘 / 智联 / 前程无忧仍走现有只读卡片采集。每站按钮由用户手动点击，后台串行执行。
"""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import jobkit_browser as jb
import jobkit_platforms as jpl
import jobkit_search_run as jsr


class UpdateError(ValueError):
    """可读的岗位更新错误（jobkit.py 统一转成 400 JSON）。"""


SITES: List[Dict[str, str]] = [
    {"key": "boss", "name": "BOSS直聘", "kind": "boss", "source": "BOSS直聘"},
    {"key": "liepin", "name": "猎聘", "kind": "platform", "source": "猎聘"},
    {"key": "zhaopin", "name": "智联招聘", "kind": "platform", "source": "智联招聘"},
    {"key": "51job", "name": "前程无忧", "kind": "platform", "source": "前程无忧"},
]
SITE_BY_KEY = {s["key"]: s for s in SITES}
_UPDATE_LOCK = threading.Lock()
_BOSS_SEARCH_URL = "https://www.zhipin.com/web/geek/job"
_MAX_BOSS_QUERIES = 3
_BOSS_WAIT_SECONDS = 240


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _jk():
    import jobkit as jk  # 延迟导入，避免 jobkit.py 启动时循环依赖
    return jk


def _state_path(data_dir: Any = None) -> Path:
    dd = Path(data_dir) if data_dir else Path(_jk().DATA)
    return dd / "job_updates.json"


def _read_state(data_dir: Any = None) -> Dict[str, Any]:
    path = _state_path(data_dir)
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _write_state(state: Dict[str, Any], data_dir: Any = None) -> None:
    path = _state_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _record(site_key: str, info: Dict[str, Any], data_dir: Any = None) -> None:
    state = _read_state(data_dir)
    state[site_key] = info
    try:
        _write_state(state, data_dir)
    except Exception:
        # 展示用的最近结果写不了，不影响已完成的入库结果；下一次仍会重试。
        pass


def _query_plan(prefs: Dict[str, Any]) -> tuple:
    queries = [str(q).strip() for q in (prefs.get("search_queries") or []) if str(q).strip()]
    if not queries:
        raise UpdateError("还没保存搜索词：先到「搜岗位」填搜索词和城市并保存，再回来点更新。")
    city = ""
    values = prefs.get("city_include") or []
    if isinstance(values, str):
        values = [values]
    for value in values:
        if str(value).strip():
            city = str(value).strip()
            break
    return queries[:_MAX_BOSS_QUERIES], city


def api_payload() -> Dict[str, Any]:
    """GET /api/jobs/update：四站按钮文案、沿用的搜索条件与上次结果。"""
    try:
        jk = _jk()
        prefs = jk.search_prefs()
        queries = [str(q).strip() for q in (prefs.get("search_queries") or []) if str(q).strip()]
        cities = prefs.get("city_include") or []
        city = next((str(c).strip() for c in cities if str(c).strip()), "")
        last = _read_state()
        return {
            "ok": True,
            "sites": [dict(s) for s in SITES],
            "queries": queries,
            "city": city,
            "last": {k: v for k, v in last.items() if k in SITE_BY_KEY and isinstance(v, dict)},
            "limits": {"boss_queries": _MAX_BOSS_QUERIES, "boss_pages": prefs.get("search_pages", 3),
                       "platform_scrolls": jpl.MAX_SCROLLS, "platform_records": jpl.MAX_RECORDS},
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "读取更新状态失败：" + str(exc)}


def _wait_platform_tab(port: int, tab_id: str, platform: str, timeout: float = 22.0) -> Dict[str, Any]:
    """等新开的搜索结果页进入可读状态；不点击页面、不登录。"""
    deadline = time.monotonic() + timeout
    last: Dict[str, Any] = {}
    while time.monotonic() < deadline:
        try:
            ts = jb._tab_session(port, tab_id)
            try:
                got = ts.ev(
                    "(() => ({ready: document.readyState || '', "
                    "href: location.href || '', title: document.title || '', "
                    "text: ((document.body && document.body.innerText) || '').length}))()"
                )
            finally:
                ts.close()
            if isinstance(got, dict):
                last = got
                if got.get("ready") == "complete" and int(got.get("text") or 0) >= 40:
                    return got
        except Exception:
            pass
        time.sleep(0.6)
    return last


def _update_boss(prefs: Dict[str, Any], queries: List[str], city: str) -> Dict[str, Any]:
    jk = _jk()
    try:
        sess = jb.get_session(jk.DATA)
        if not sess:
            raise UpdateError("受控 Chrome 还没启动。请先到「平台登录」启动并登录 BOSS，再回来点更新。")
        port = int((sess or {}).get("port") or 0)
        if not port:
            raise UpdateError("受控 Chrome 没有可用的调试端口，请到「平台登录」重新启动。")
        tabs = jb.list_tabs(port)
        has_search_tab = any(jsr.is_boss_search_url(str(t.get("url") or "")) for t in tabs)
        if not has_search_tab:
            jb.new_tab(port, _BOSS_SEARCH_URL + "?query=" + urllib.parse.quote(queries[0]))
            deadline = time.monotonic() + 12.0
            while time.monotonic() < deadline:
                tabs = jb.list_tabs(port)
                if any(jsr.is_boss_search_url(str(t.get("url") or "")) for t in tabs):
                    has_search_tab = True
                    break
                time.sleep(0.4)
            if not has_search_tab:
                raise UpdateError("受控 Chrome 没能打开 BOSS 搜索页。请到「平台登录」确认 BOSS 登录态后重试。")

        # 只用已保存的搜索条件，不再由「更新」回写用户条件。
        run = jsr.start()
        rid = str(run.get("id") or "")
        pages = max(1, int(prefs.get("search_pages") or 3))
        timeout = min(_BOSS_WAIT_SECONDS, 30 + pages * max(1, len(queries)) * 10)
        deadline = time.monotonic() + timeout
        latest: Dict[str, Any] = {}
        while time.monotonic() < deadline:
            latest = jsr.get_run(rid) or {}
            if latest.get("status") != "running":
                break
            time.sleep(0.45)
        else:
            raise UpdateError("BOSS 更新还在后台运行；请打开「搜岗位」看进度，等它完成后再试。")

        if latest.get("status") != "done":
            reason = str(latest.get("error") or "后台没有完成").strip()
            raise UpdateError("BOSS 更新失败：" + reason + "。如果一直失败，请到「平台登录」确认 BOSS 登录态是否有效。")

        items = latest.get("items") or []
        eligible = [it for it in items if isinstance(it, dict) and not it.get("manual_excluded")]
        skipped = len(items) - len(eligible)
        ids = [str(it.get("id") or "") for it in eligible if str(it.get("id") or "")]
        added = existed = 0
        if ids:
            added, existed, latest = jsr.import_selected(rid, ids)
        return {
            "scanned": int(latest.get("fetched") or len(items)),
            "matched": int(latest.get("matched") or 0),
            "added": added,
            "existed": existed,
            "skipped": skipped,
            "run_id": rid,
        }
    finally:
        # 不关闭浏览器，避免把其它页面的登录态一并关掉。
        pass


def _update_platform(key: str, query: str, city: str) -> Dict[str, Any]:
    jk = _jk()
    try:
        opened = jpl.open_search(key, query, city, data_dir=jk.DATA,
                                 preferred_port=jk.browser_preferred_port())
    except jpl.PlatformError:
        raise
    except jb.BrowserError as exc:
        raise UpdateError("受控 Chrome 启动失败：" + str(exc))
    tab = (opened or {}).get("tab") or {}
    tab_id = str(tab.get("id") or "")
    if not tab_id:
        raise UpdateError("受控 Chrome 没有返回搜索结果标签页，请重试。")
    sess = jb.get_session(jk.DATA) or {}
    port = int(sess.get("port") or 0)
    if not port:
        raise UpdateError("受控 Chrome 没有可用的调试端口，请刷新后重试。")
    _wait_platform_tab(port, tab_id, key)
    run = jpl.collect_from_tab(
        key, tab_id=tab_id, keyword=query, city=city,
        scrolls=jpl.MAX_SCROLLS, port=port, data_dir=jk.DATA,
    )
    records = run.get("records") or []
    ids = [str(r.get("id") or "") for r in records if isinstance(r, dict) and str(r.get("id") or "")]
    added = existed = 0
    if ids:
        imported = jpl.import_selected(str(run.get("id") or ""), ids, data_dir=jk.DATA)
        added = int(imported.get("added") or 0)
        existed = int(imported.get("existed") or 0)
    return {
        "scanned": len(records),
        "matched": len(records),
        "added": added,
        "existed": existed,
        "skipped": 0,
        "run_id": str(run.get("id") or ""),
    }


def _message(site: Dict[str, str], result: Dict[str, Any]) -> str:
    if not result.get("scanned") and not result.get("added"):
        return "没有发现新岗位（已入库岗位会按条件自动跳过）"
    bits = ["抓取 %d 条" % int(result.get("scanned") or 0)]
    if site.get("kind") == "boss":
        bits.append("初筛命中 %d 条" % int(result.get("matched") or 0))
    bits.append("新增入库 %d 个" % int(result.get("added") or 0))
    if result.get("existed"):
        bits.append("已有 %d 个" % int(result["existed"]))
    if result.get("skipped"):
        bits.append("跳过「不合适」%d 个" % int(result["skipped"]))
    return " · ".join(bits)


def update_site(site_key: str) -> Dict[str, Any]:
    """同步执行一个网站的更新；返回 {ok, site, message, ...}；不自动投递。"""
    key = str(site_key or "").strip().lower()
    # 常用别名（页面只传标准 key，这里兼容直接调用 API 的情况）。
    aliases = {"boss直聘": "boss", "zhipin": "boss", "猎聘": "liepin",
               "智联": "zhaopin", "zhilian": "zhaopin", "前程无忧": "51job",
               "qiancheng": "51job", "51job": "51job"}
    key = aliases.get(key, key)
    site = SITE_BY_KEY.get(key)
    if not site:
        raise UpdateError("未知网站；可更新：BOSS直聘、猎聘、智联招聘、前程无忧。")
    if not _UPDATE_LOCK.acquire(blocking=False):
        raise UpdateError("已有另一个网站在更新，等它完成后再点。")
    started = _now()
    try:
        jk = _jk()
        prefs = jk.search_prefs()
        queries, city = _query_plan(prefs)
        if site["kind"] == "boss":
            result = _update_boss(prefs, queries, city)
        else:
            result = _update_platform(key, queries[0], city)
        result.update({"ok": True, "site": key, "name": site["name"], "query": queries[0],
                       "queries": queries if site["kind"] == "boss" else [queries[0]],
                       "city": city, "updated_at": _now()})
        result["message"] = site["name"] + "：" + _message(site, result)
        _record(key, {**result, "status": "ok", "started_at": started}, jk.DATA)
        return result
    except Exception as exc:  # noqa: BLE001
        msg = str(exc) or "更新失败"
        if isinstance(exc, (UpdateError, jpl.PlatformError, jsr.SearchError, jb.BrowserError)):
            failed = UpdateError(msg)
        else:
            failed = UpdateError("更新失败：" + msg)
        try:
            _record(key, {"ok": False, "status": "error", "site": key, "name": site["name"],
                          "message": site["name"] + "：" + msg, "error": msg,
                          "started_at": started, "updated_at": _now()}, _jk().DATA)
        except Exception:
            pass
        raise failed from exc
    finally:
        _UPDATE_LOCK.release()


__all__ = ["UpdateError", "SITES", "api_payload", "update_site"]
