#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""新手指引 / 上手进度。

只读检查当前工作台是否已经走过关键一步，不修改用户资料。
前端使用 `/api/onboarding`；路由由 jobkit.py 接入。
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
STATE_FILE = DATA / "onboarding.json"


def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _has_glob(pattern: str) -> bool:
    try:
        return any(DATA.glob(pattern))
    except Exception:
        return False


def _count_glob(pattern: str) -> int:
    try:
        return sum(1 for _ in DATA.glob(pattern))
    except Exception:
        return 0


def _ai_configured() -> bool:
    try:
        import jobkit_ai as ja
        return bool((ja.public_config() or {}).get("configured"))
    except Exception:
        return False


def _active_resume() -> bool:
    try:
        import jobkit_resume_lib as jrl
        return bool(jrl.active_id())
    except Exception:
        return False


def _crm_has_items() -> bool:
    # CRM 模块的数据文件可能叫 store.json / crm.json；宽松探测，之后可随实现调整。
    for p in (DATA / "crm" / "store.json", DATA / "crm" / "crm.json", DATA / "crm.json"):
        obj = _read_json(p, None)
        if isinstance(obj, dict):
            for key in ("contacts", "interviews", "tasks", "companies", "documents", "activities"):
                val = obj.get(key)
                if isinstance(val, list) and val:
                    return True
                if isinstance(val, dict) and val:
                    return True
    return False


def _extension_ok() -> bool:
    # 不检测浏览器里是否真装；用户实际用 /tools 页时由前端自行判断。
    return False


def get_state() -> dict:
    _write_json(STATE_FILE, _read_json(STATE_FILE, {}) or {}) if not STATE_FILE.exists() else None
    meta = _read_json(STATE_FILE, {}) or {}
    configured = _ai_configured()
    resume_ok = _active_resume()
    jobs = _count_glob("jobs/*.json")
    search_runs = _count_glob("search/srch-*.json")
    evidence = _count_glob("assessments/*.json")
    review = _count_glob("resume_workbench/*/versions.json")
    if not review:
        try:
            review = sum(1 for p in (DATA / "resume_workbench").glob("*") if p.is_dir())
        except Exception:
            review = 0
    crm_ok = _crm_has_items()
    steps = [
        {
            "id": "ai", "title": "配置 AI 模型", "done": configured, "href": "/ai",
            "hint": "填 OpenAI 兼容的 Base URL 和模型 ID；本地 Ollama 也可不填 Key。",
        },
        {
            "id": "resume", "title": "上传并设定在线简历", "done": resume_ok, "href": "/resumes",
            "hint": "上传 PDF / DOCX / Markdown 或 TXT，AI 拆成可编辑的模块。",
        },
        {
            "id": "search", "title": "找到第一批岗位", "done": bool(jobs or search_runs), "href": "/search",
            "hint": "在受控 Chrome 登录 BOSS 搜索结果页，点「开始找岗位」；也可以粘贴链接。",
        },
        {
            "id": "evidence", "title": "用需求证据评分评估一个岗位", "done": bool(evidence), "href": "/evidence",
            "hint": "把 JD 拆成必须 / 加分 / 未知，逐条对着事实底稿看证据。",
        },
        {
            "id": "review", "title": "审阅第一份定制简历", "done": bool(review), "href": "/review",
            "hint": "改一句、撤回一处、换个模板，导出前做一次 ATS 预检。",
        },
        {
            "id": "crm", "title": "建立第一条跟进", "done": crm_ok, "href": "/tracker",
            "hint": "添加联系人、面试轮次或一个任务；到 Today 看今天该做什么。",
        },
    ]
    done = sum(1 for s in steps if s["done"])
    return {
        "ok": True,
        "steps": steps,
        "done": done,
        "total": len(steps),
        "percent": round(done * 100 / len(steps)) if steps else 0,
        "complete": done == len(steps),
        "dismissed": bool(meta.get("dismissed")),
        "all_done_dismissed": bool(meta.get("all_done_dismissed")),
        "jobs": jobs,
        "search_runs": search_runs,
        "has_active_resume": resume_ok,
        "ai_configured": configured,
        "at": _now(),
    }


def mark_dismissed(dismissed: bool = True) -> dict:
    meta = _read_json(STATE_FILE, {}) or {}
    meta["dismissed"] = bool(dismissed)
    meta["dismissed_at"] = _now() if dismissed else ""
    _write_json(STATE_FILE, meta)
    return get_state()


def mark_celebrated() -> dict:
    meta = _read_json(STATE_FILE, {}) or {}
    meta["all_done_dismissed"] = True
    meta["all_done_at"] = _now()
    _write_json(STATE_FILE, meta)
    return get_state()
