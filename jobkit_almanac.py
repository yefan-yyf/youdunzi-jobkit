# -*- coding: utf-8 -*-
"""今日求职黄历 · 后端（almanac-v1）。

职责边界
========
* 历法由本地锁版 `vendor/lunar-javascript`（1.7.8）经 Node runner 计算；Python 侧再用
  独立闭式复核日柱/建除/时柱（五鼠遁）与十二时辰（子初换日 23:00），不把库的
  dayYi/dayJi 当求职宜忌。
* 日级主签/宜忌/关键词按 userId+date 固定，不随时辰变化；日柱与时柱按子初换日
  23:00，年柱以立春为界、月柱按节令日界（沿用日级口径），建除按日固定。
* 传统字段、求职签均为只读计算；不写 data/、不读个人资料、不打印密钥。
* 可选 AI 白话只做「本地签 → 保守模板白话化」的一次性改写：独立 prompt 里给出四段
  本地原文模板（summary 的建除/关键词由占位符代入），仅送白名单字段。输出依次过
  结构/长度/重复、既有禁词、干支/节气、区域、新话题/承诺（source-aware）、
  来源漂移与长度门禁；任一可疑即静默降级为本地模板，未配置时绝不外发。
  这些门禁只是工程护栏（CJK bigram 覆盖率 + 长度比 + 模式匹配），不是语义等价保证；
  宁可少用 AI 白话，也不把模型自由发挥的内容展示给用户。
* 缺 Node/引擎/库完整性失败 → `AlmanacUnavailable` → API 503，页面其它功能不受影响。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections import OrderedDict
from pathlib import Path
from zoneinfo import ZoneInfo

import jobkit_ai as ja

# ---------------------------------------------------------------------------
# 常量 / 身份
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
ENGINE_PATH = BASE_DIR / "almanac_engine.js"
VENDOR_LUNAR_JS = BASE_DIR / "vendor" / "lunar-javascript" / "lunar.js"
VENDOR_LUNAR_PACKAGE = BASE_DIR / "vendor" / "lunar-javascript" / "package.json"
VENDOR_LUNAR_SHA256 = "84f0105dd1c0be1c39990a0f38084f857901b1368c787c70b5687c8afd02298a"

ENGINE = "almanac-v1"
SCHEMA = "almanac-v1"
LUNAR_VERSION = "1.7.8"
LUNAR_SOURCE = "lunar-javascript@1.7.8"
ADVICE_VERSION = "job-advice-v1"
TIMEZONE_NAME = "Asia/Shanghai"
DEFAULT_USER_ID = "local"  # 本地匿名常量：不取姓名 / 邮箱 / 简历 ID

MONTH_BOUNDARY = "节气交节日界（北京时间）"
HOUR_RULE = (
    "日柱与时柱按子初换日（23:00）：23:00–23:59 属次日子时，日柱取次日；"
    "00:00–00:59 属当日子初。年柱以立春为界、月柱按节令日界（沿用日级口径）；"
    "建除与主签按日固定，不随时辰变化。"
)
ADVICE_NOTE = "自建求职行动提醒，非传统宜忌；不预测录用"
DISCLAIMER = (
    "历法信息由 lunar-javascript 依传统历法规则计算，年柱以立春换年，月柱按节令换月，"
    "日柱与时柱按子初换日（23:00）；宜忌为求职场景趣味改编，非传统黄历原义。"
    "本模块仅供内部娱乐参考，不构成职业决策依据。"
)
UNAVAILABLE_PAYLOAD = {"ok": False, "unavailable": True, "error": "历法暂不可用"}
AI_FALLBACK_NOTICE = "AI 暂不可用，已保留本地提醒"

try:  # 系统 tzdata 缺失时退回固定 UTC+8（上海无夏令时）
    SHANGHAI_TZ = ZoneInfo(TIMEZONE_NAME)
except Exception:  # pragma: no cover - 仅在极简系统触发
    SHANGHAI_TZ = dt.timezone(dt.timedelta(hours=8), TIMEZONE_NAME)

# 受信 DSH runtime 绝对路径候选（顺序：真实 node 在前，wrapper 在后）。
TRUSTED_NODE_CANDIDATES = (
    "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/primary-runtime/dependencies/node/bin/node",
    "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/bin/node",
)
NODE_TIMEOUT_SECONDS = 8.0
MIN_YEAR = 1900
MAX_YEAR = 2100

STEMS = "甲乙丙丁戊己庚辛壬癸"
BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
JIANCHU = "建除满平定执破危成收开闭"


class AlmanacUnavailable(RuntimeError):
    """历法引擎/库/校验不可用；对外只映射为 503 固定文案。"""


# ---------------------------------------------------------------------------
# 时间入口：只取上海业务日期的 y/m/d；与宿主 TZ 无关
# ---------------------------------------------------------------------------


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def shanghai_now(now: dt.datetime | None = None) -> dt.datetime:
    """把给定时刻转成上海时区；naive 视为 UTC；不读系统本地时区。"""
    if now is None:
        now = _utc_now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    return now.astimezone(SHANGHAI_TZ)


def today_ymd(now: dt.datetime | None = None) -> str:
    return shanghai_now(now).date().isoformat()


def _real_date(text: str) -> bool:
    if not isinstance(text, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        return False
    try:
        dt.date(int(text[0:4]), int(text[5:7]), int(text[8:10]))
    except ValueError:
        return False
    return True


def _parse_ymd_range(text: str) -> tuple[int, int, int]:
    if not _real_date(text):
        raise ValueError("date must be YYYY-MM-DD")
    y, m, d = int(text[0:4]), int(text[5:7]), int(text[8:10])
    if y < MIN_YEAR or y > MAX_YEAR:
        raise ValueError("date out of supported range")
    return y, m, d


# ---------------------------------------------------------------------------
# 独立闭式（Python 侧复核）：日柱 + 建除。不调用 lunar-javascript。
# ---------------------------------------------------------------------------


def _jdn(y: int, m: int, d: int) -> int:
    a = (14 - m) // 12
    yy = y + 4800 - a
    mm = m + 12 * a - 3
    return d + (153 * mm + 2) // 5 + 365 * yy + yy // 4 - yy // 100 + yy // 400 - 32045


def py_day_ganzhi(y: int, m: int, d: int) -> str:
    n = (_jdn(y, m, d) + 49) % 60
    return STEMS[n % 10] + BRANCHES[n % 12]


def py_jianchu(day_ganzhi: str, month_ganzhi: str) -> str:
    if not (isinstance(day_ganzhi, str) and len(day_ganzhi) == 2 and day_ganzhi[1] in BRANCHES
            and isinstance(month_ganzhi, str) and len(month_ganzhi) == 2 and month_ganzhi[1] in BRANCHES):
        raise ValueError("py_jianchu requires two 2-character ganzhi strings")
    day_branch = BRANCHES.index(day_ganzhi[1])
    month_branch = BRANCHES.index(month_ganzhi[1])
    return JIANCHU[(day_branch - month_branch) % 12]


_GANZHI_60 = tuple(STEMS[i % 10] + BRANCHES[i % 12] for i in range(60))

# ---------------------------------------------------------------------------
# 独立闭式（Python 侧复核）：时柱五鼠遁 + 十二时辰（子初换日 23:00）
# 不调用 lunar-javascript；与引擎的 JS 独立实现互为对拍。
# ---------------------------------------------------------------------------

_HHMM_RE = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def _shift_ymd(y: int, m: int, d: int, delta: int) -> tuple[int, int, int]:
    day = dt.date(y, m, d) + dt.timedelta(days=delta)
    return day.year, day.month, day.day


def _fmt_ymd(y: int, m: int, d: int) -> str:
    return "%04d-%02d-%02d" % (y, m, d)


def py_hour_index(hour: int) -> int:
    """时支索引：子=0…亥=11。子 23:00–00:59，丑 01:00–02:59，…，亥 21:00–22:59。"""
    if type(hour) is not int or not 0 <= hour <= 23:
        raise ValueError("hour must be int 0..23")
    return ((hour + 1) // 2) % 12


def py_hour_label(index: int) -> str:
    if type(index) is not int or not 0 <= index <= 11:
        raise ValueError("hour index must be int 0..11")
    rng = "23:00–00:59" if index == 0 else "%02d:00–%02d:59" % (2 * index - 1, 2 * index)
    return BRANCHES[index] + "时 · " + rng


def py_hour_ganzhi(day_ganzhi: str, index: int) -> str:
    """五鼠遁：ziStart=2*(日干%5)；时干=(ziStart+时支索引)%10；时支=index。"""
    if not (isinstance(day_ganzhi, str) and len(day_ganzhi) == 2 and day_ganzhi in _GANZHI_60):
        raise ValueError("py_hour_ganzhi requires a valid day ganzhi")
    if type(index) is not int or not 0 <= index <= 11:
        raise ValueError("hour index must be int 0..11")
    day_stem = STEMS.index(day_ganzhi[0])
    zi_start = 2 * (day_stem % 5)
    return STEMS[(zi_start + index) % 10] + BRANCHES[index]


def py_hour_ganzhi_for(day_ganzhi: str, hour: int) -> str:
    """按小时取时柱（日干为该小时所属传统日的日干）。"""
    return py_hour_ganzhi(day_ganzhi, py_hour_index(hour))


def py_hour_block(y: int, m: int, d: int, hour: int) -> dict:
    """独立闭式生成当前时柱块 + 当前传统日的十二时辰（子时 23:00 起顺排）。

    * h==23：已入次日子时 → 起点 start=(y,m,d)，传统日 target=(y,m,d)+1，日柱取次日。
    * 其余：子时起于前一日 23:00 → start=前一日，target=(y,m,d)，日柱取当日。
    * 十二时辰的 dayGanzhi 均为当前传统日柱；timeGanzhi=五鼠遁(target 日干, index)。
    """
    if type(hour) is not int or not 0 <= hour <= 23:
        raise ValueError("hour must be int 0..23")
    if hour == 23:
        start = (y, m, d)
        target = _shift_ymd(y, m, d, 1)
    else:
        start = _shift_ymd(y, m, d, -1)
        target = (y, m, d)
    start_text = _fmt_ymd(*start)
    target_text = _fmt_ymd(*target)
    day_ganzhi = py_day_ganzhi(*target)
    active = py_hour_index(hour)
    hours = []
    for i in range(12):
        if i == 0:
            start_at, end_at = start_text + " 23:00", target_text + " 00:59"
        else:
            start_at = target_text + " %02d:00" % (2 * i - 1)
            end_at = target_text + " %02d:59" % (2 * i)
        hours.append({
            "index": i,
            "branch": BRANCHES[i],
            "label": py_hour_label(i),
            "timeGanzhi": py_hour_ganzhi(day_ganzhi, i),
            "dayGanzhi": day_ganzhi,
            "start": start_at,
            "end": end_at,
            "active": i == active,
        })
    return {
        "dayGanzhi": day_ganzhi,
        "hourGanzhi": py_hour_ganzhi(day_ganzhi, active),
        "hourBranch": BRANCHES[active],
        "hourLabel": py_hour_label(active),
        "hourIndex": active,
        "dayStart": start_text + " 23:00",
        "hours": hours,
    }


# ---------------------------------------------------------------------------
# Node runtime locator / 启动探测（一次，缓存）
# ---------------------------------------------------------------------------

_probe_lock = threading.Lock()
_probe_state: dict | None = None


def _node_env() -> dict:
    """给子进程的最小环境：不带用户资料/令牌；仅保留 wrapper 需要的变量。"""
    env = {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }
    for key in ("DSH_DESKTOP_NODE_EXECUTABLE",):
        value = os.environ.get(key)
        if value:
            env[key] = value
    return env


def _candidate_nodes(env=None) -> list[str]:
    env = os.environ if env is None else env
    override = str(env.get("JOBKIT_NODE") or "").strip()
    if override:
        # 显式配置优先且独占：指向坏路径时直接视为无引擎，不回退到其它候选。
        path = override
        if not os.path.isabs(path):
            found = shutil.which(path, path=str(env.get("PATH") or ""))
            path = found or os.path.abspath(path)
        return [os.path.abspath(path)]
    candidates: list[str] = []
    which_path = str(env.get("PATH") or "")
    found = shutil.which("node", path=which_path) if which_path else None
    if found:
        candidates.append(found)
    for cand in TRUSTED_NODE_CANDIDATES:
        if cand not in candidates:
            candidates.append(cand)
    return candidates


def locate_node(env=None) -> str | None:
    """按 JOBKIT_NODE → PATH → 受信 DSH 绝对路径 顺序返回首个可执行文件。"""
    for cand in _candidate_nodes(env):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def _integrity_ok() -> tuple[bool, str]:
    try:
        if not ENGINE_PATH.is_file():
            return False, "runner-missing"
        if not VENDOR_LUNAR_JS.is_file():
            return False, "vendor-missing"
        digest = hashlib.sha256(VENDOR_LUNAR_JS.read_bytes()).hexdigest()
        if digest != VENDOR_LUNAR_SHA256:
            return False, "vendor-sha-mismatch"
        try:
            pkg = json.loads(VENDOR_LUNAR_PACKAGE.read_text(encoding="utf-8"))
            if str(pkg.get("version") or "") != LUNAR_VERSION:
                return False, "vendor-version-mismatch"
        except Exception:
            return False, "vendor-package-unreadable"
        return True, ""
    except OSError:
        return False, "vendor-unreadable"


def _run_probe() -> dict:
    ok, why = _integrity_ok()
    if not ok:
        return {"ok": False, "error": why, "node": None, "version": ""}
    env = os.environ
    tried: list[dict] = []
    for node in _candidate_nodes(env):
        if not (os.path.isfile(node) and os.access(node, os.X_OK)):
            tried.append({"node": "not-executable"})
            continue
        try:
            cp = subprocess.run(
                [node, str(ENGINE_PATH), "version"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=NODE_TIMEOUT_SECONDS, shell=False, cwd=str(BASE_DIR),
                env=_node_env(), check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            tried.append({"node": "probe-failed", "reason": type(exc).__name__})
            continue
        if cp.returncode != 0:
            tried.append({"node": "probe-exit", "returncode": cp.returncode})
            continue
        try:
            obj = json.loads((cp.stdout or "").strip())
        except Exception:
            tried.append({"node": "probe-bad-json"})
            continue
        if not isinstance(obj, dict) or obj.get("ok") is not True:
            tried.append({"node": "probe-bad-payload"})
            continue
        if obj.get("engine") != ENGINE or str(obj.get("lunarVersion") or "") != LUNAR_VERSION:
            tried.append({"node": "probe-version-mismatch"})
            continue
        return {
            "ok": True, "error": "", "node": node, "tried": tried,
            "nodeVersion": str(obj.get("node") or ""),
            "adviceVersion": str(obj.get("adviceVersion") or ""),
        }
    return {"ok": False, "error": "no-usable-node", "node": None, "tried": tried}


def probe(force: bool = False) -> dict:
    """启动探测一次并缓存；force=True 重新探测（测试用）。"""
    global _probe_state
    with _probe_lock:
        if _probe_state is None or force:
            _probe_state = _run_probe()
        return dict(_probe_state)


def reset_runtime_cache() -> None:
    """清掉启动探测缓存（测试/运行环境切换用；不会写任何文件）。"""
    global _probe_state
    with _probe_lock:
        _probe_state = None


def _run_engine(cmd: str, args: list[str], timeout: float | None = None) -> dict:
    state = probe()
    if not state.get("ok"):
        raise AlmanacUnavailable("engine unavailable")
    node = str(state.get("node") or "")
    if not node:
        raise AlmanacUnavailable("engine unavailable")
    argv = [node, str(ENGINE_PATH), cmd] + [str(a) for a in args]
    try:
        cp = subprocess.run(
            argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=NODE_TIMEOUT_SECONDS if timeout is None else timeout,
            shell=False, cwd=str(BASE_DIR), env=_node_env(), check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise AlmanacUnavailable("engine failed") from exc
    if cp.returncode != 0:
        raise AlmanacUnavailable("engine exited nonzero")
    try:
        obj = json.loads((cp.stdout or "").strip())
    except Exception as exc:
        raise AlmanacUnavailable("engine output unreadable") from exc
    if not isinstance(obj, dict) or obj.get("ok") is not True:
        raise AlmanacUnavailable("engine output invalid")
    return obj


# ---------------------------------------------------------------------------
# 历法日计算（经 runner + Python 独立复核）
# ---------------------------------------------------------------------------

_mismatch_log: list[dict] = []
_mismatch_lock = threading.Lock()


def mismatch_log() -> list[dict]:
    """记录库值与独立公式不一致的日子（预期为空；以独立公式为准）。"""
    with _mismatch_lock:
        return list(_mismatch_log)


def _validate_hour_block(raw: dict, y: int, m: int, d: int, hhmm: str) -> None:
    """用 Python 独立闭式严格核对 runner 的 hour 块；不一致 → AlmanacUnavailable。"""
    hour = raw.get("hour")
    if not isinstance(hour, dict):
        raise AlmanacUnavailable("hour block missing")
    expected = py_hour_block(y, m, d, int(hhmm[0:2]))
    if hour.get("asOf") != hhmm:
        raise AlmanacUnavailable("hour asOf mismatch")
    for key in ("hourIndex", "hourBranch", "hourLabel", "hourGanzhi", "dayGanzhi", "dayStart"):
        if hour.get(key) != expected[key] or type(hour.get(key)) is not type(expected[key]):
            raise AlmanacUnavailable("hour field mismatch: " + key)
    items = hour.get("hours")
    if not isinstance(items, list) or len(items) != 12:
        raise AlmanacUnavailable("hours list malformed")
    for i, exp in enumerate(expected["hours"]):
        got = items[i]
        if not isinstance(got, dict):
            raise AlmanacUnavailable("hour item malformed")
        for key, val in exp.items():
            if got.get(key) != val or type(got.get(key)) is not type(val):
                raise AlmanacUnavailable("hour item mismatch: " + key)
    checks = hour.get("checks") if isinstance(hour.get("checks"), dict) else {}
    if (checks.get("dayExactAgrees") is False or checks.get("hourAgrees") is False
            or checks.get("branchAgrees") is False or checks.get("yearMonthAgrees") is False):
        with _mismatch_lock:
            if len(_mismatch_log) < 200:
                _mismatch_log.append({
                    "date": raw.get("date"),
                    "kind": "hour",
                    "asOf": hhmm,
                    "libraryDayExact": str(checks.get("libraryDayExact") or ""),
                    "formulaDay": expected["dayGanzhi"],
                    "libraryTime": str(checks.get("libraryTimeGanzhi") or ""),
                    "formulaTime": expected["hourGanzhi"],
                })


def compute_day(date_text: str, user_id: str = DEFAULT_USER_ID, hhmm: str | None = None) -> dict:
    """返回 runner 原始日数据（含 checks），并对独立公式/字段做严格校验。

    hhmm 为可选的上海本地 HH:MM；缺省时输出与旧日级结果逐字段一致；
    给出时额外校验子初换日（23:00）的日柱/时柱/十二时辰块。主签/建除始终按日。
    """
    y, m, d = _parse_ymd_range(date_text)
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", str(user_id)):
        raise ValueError("bad userId")
    if hhmm is not None and (not isinstance(hhmm, str) or not _HHMM_RE.fullmatch(hhmm)):
        raise ValueError("hhmm must be HH:MM")
    args = [date_text, user_id] + ([hhmm] if hhmm is not None else [])
    raw = _run_engine("day", args)
    if raw.get("engine") != ENGINE or str(raw.get("lunarVersion") or "") != LUNAR_VERSION:
        raise AlmanacUnavailable("runner version mismatch")
    if raw.get("date") != date_text:
        raise AlmanacUnavailable("runner date mismatch")
    cal = raw.get("calendar")
    adv = raw.get("advice")
    if not isinstance(cal, dict) or not isinstance(adv, dict):
        raise AlmanacUnavailable("runner payload malformed")
    if cal.get("date") != date_text:
        raise AlmanacUnavailable("calendar date mismatch")

    gz = cal.get("ganzhi")
    if not isinstance(gz, dict):
        raise AlmanacUnavailable("ganzhi missing")
    for key in ("year", "month", "day"):
        val = gz.get(key)
        if not isinstance(val, str) or val not in _GANZHI_60:
            raise AlmanacUnavailable("ganzhi malformed")
    py_day = py_day_ganzhi(y, m, d)
    try:
        py_jc = py_jianchu(py_day, gz["month"])
    except ValueError as exc:
        raise AlmanacUnavailable("month ganzhi malformed") from exc
    if gz["day"] != py_day or cal.get("jianchu") != py_jc:
        raise AlmanacUnavailable("independent formula mismatch")
    if py_jc not in JIANCHU:
        raise AlmanacUnavailable("jianchu malformed")

    if not isinstance(cal.get("lunarDate"), str) or not cal["lunarDate"]:
        raise AlmanacUnavailable("lunarDate malformed")
    if not isinstance(cal.get("isLeapMonth"), bool):
        raise AlmanacUnavailable("isLeapMonth malformed")
    if cal.get("solarTerm") is not None and not isinstance(cal.get("solarTerm"), str):
        raise AlmanacUnavailable("solarTerm malformed")
    if not isinstance(cal.get("chongSha"), str) or not cal["chongSha"]:
        raise AlmanacUnavailable("chongSha malformed")

    if adv.get("version") != ADVICE_VERSION:
        raise AlmanacUnavailable("advice version mismatch")
    if not isinstance(adv.get("keyword"), str) or not adv["keyword"]:
        raise AlmanacUnavailable("advice keyword malformed")
    for key in ("jobDo", "jobDont", "actionTip"):
        items = adv.get(key)
        if not isinstance(items, list) or not items or len(items) > 3:
            raise AlmanacUnavailable("advice list malformed")
        if any(not isinstance(x, str) or not x.strip() for x in items):
            raise AlmanacUnavailable("advice item malformed")

    if hhmm is not None:
        _validate_hour_block(raw, y, m, d, hhmm)

    checks = cal.get("checks") if isinstance(cal.get("checks"), dict) else {}
    if checks.get("dayGanzhiAgrees") is False or checks.get("jianchuAgrees") is False:
        with _mismatch_lock:
            if len(_mismatch_log) < 200:
                _mismatch_log.append({
                    "date": date_text,
                    "libraryDay": str(checks.get("libraryDayGanzhi") or ""),
                    "formulaDay": gz["day"],
                    "libraryJianchu": str(checks.get("libraryJianchu") or ""),
                    "formulaJianchu": py_jc,
                })
    return raw


def _public_today(raw: dict) -> dict:
    """公开 GET 载荷。

    旧日级字段保持兼容：date/timezone/traditional{...}/jobAdvice/disclaimer 全在。
    raw 无 hour 块时输出与旧版逐字段一致（POST interpret 内部即走此路径，白名单只含
    日级口径）。raw 有 hour 时：
      * traditional.ganzhi.day 改为当前时刻传统日柱（子初换日：23:xx 为次日）；
      * traditional.dailyGanzhi 保留日级（主签/宜忌口径）年月日，供白名单与 UI 核对；
      * 追加 hourGanzhi/hourBranch/hourLabel/hourIndex/hourRule/hours（十二时辰）；
      * 根级追加 asOf（上海本地 HH:MM）。
    主签 jobAdvice、建除、农历月日、冲煞等始终按日，不随时辰变化。
    """
    cal = raw["calendar"]
    adv = raw["advice"]
    hourly = raw.get("hour") if isinstance(raw.get("hour"), dict) else None
    if hourly is not None and not isinstance(hourly.get("hours"), list):
        hourly = None
    daily_ganzhi = {
        "year": cal["ganzhi"]["year"],
        "month": cal["ganzhi"]["month"],
        "day": cal["ganzhi"]["day"],
    }
    ganzhi = dict(daily_ganzhi)
    if hourly is not None:
        # 当前时刻的传统日柱（子初换日 23:00）；年/月不因换日而改。
        ganzhi["day"] = hourly["dayGanzhi"]
    traditional = {
        "lunarDate": cal["lunarDate"],
        "ganzhi": ganzhi,
        "solarTerm": cal["solarTerm"],
        "jianchu": cal["jianchu"],
        "chongSha": cal["chongSha"],
        "monthBoundary": MONTH_BOUNDARY,
        "source": LUNAR_SOURCE,
        "engine": ENGINE,
    }
    payload = {
        "ok": True,
        "schema": SCHEMA,
        "date": raw["date"],
        "timezone": TIMEZONE_NAME,
        "traditional": traditional,
        "jobAdvice": {
            "version": adv["version"],
            "keyword": adv["keyword"],
            "jobDo": list(adv["jobDo"]),
            "jobDont": list(adv["jobDont"]),
            "actionTip": list(adv["actionTip"]),
            "note": ADVICE_NOTE,
        },
        "disclaimer": DISCLAIMER,
    }
    if hourly is not None:
        traditional["dailyGanzhi"] = daily_ganzhi
        traditional["hourGanzhi"] = hourly["hourGanzhi"]
        traditional["hourBranch"] = hourly["hourBranch"]
        traditional["hourLabel"] = hourly["hourLabel"]
        traditional["hourIndex"] = hourly["hourIndex"]
        traditional["hourRule"] = HOUR_RULE
        traditional["hours"] = [{
            "index": it["index"],
            "branch": it["branch"],
            "label": it["label"],
            "timeGanzhi": it["timeGanzhi"],
            "dayGanzhi": it["dayGanzhi"],
            "start": it["start"],
            "end": it["end"],
            "active": it["active"],
        } for it in hourly["hours"]]
        payload["asOf"] = hourly["asOf"]
    return payload


def _whitelist_from_public(public: dict) -> dict:
    """AI 唯一可见字段（严格白名单；不含日期（含农历月日）/时区/seed/userId/冲煞/版本/免责声明）。

    注意：lunarDate 只在 GET /api/almanac/today 供本地页面展示，不进入 AI 消息。
    """
    trad = public["traditional"]
    adv = public["jobAdvice"]
    # 白名单只取日级（主签口径）年月日：23:xx 时 public.traditional.ganzhi.day 已是
    # 次日子时柱的日柱，若直接取用会让 AI 输入随 23:00 变化，违反“主签按日固定”。
    # dailyGanzhi 始终是日历日的日级干支；旧载荷/旧 fixture 无此键时回退 ganzhi。
    scope = trad.get("dailyGanzhi")
    if not (isinstance(scope, dict) and all(isinstance(scope.get(k), str) for k in ("year", "month", "day"))):
        scope = trad["ganzhi"]
    return {
        "ganzhi": {
            "year": scope["year"],
            "month": scope["month"],
            "day": scope["day"],
        },
        "solarTerm": trad["solarTerm"],
        "jianchu": trad["jianchu"],
        "keyword": adv["keyword"],
        "jobDo": list(adv["jobDo"]),
        "jobDont": list(adv["jobDont"]),
        "actionTip": list(adv["actionTip"]),
    }


# ---------------------------------------------------------------------------
# 可选 AI 白话：独立 prompt / 白名单 / 校验 / 超时 / 缓存 / 本地回退
# ---------------------------------------------------------------------------

AI_TEXT_KEYS = ("summary", "doText", "dontText", "tipText")
AI_MAX_FIELD_CHARS = 220
AI_MAX_TOTAL_CHARS = 800
AI_TIMEOUT_SECONDS = 12.0
AI_CACHE_TTL_SECONDS = 24 * 3600.0
AI_CACHE_MAX = 8
PROMPT_VERSION = "almanac-copy-v3"  # v3：保守的模板白话化（summary 也给出固定本地原文），不外送任何日期
VALIDATOR_VERSION = "almanac-guard-v2"  # v2：来源漂移门禁 + 新增风险模式（节日/结果承诺/联系方式/医疗/收益）

# 本地总结的固定尾句：build_local_text 与 AI prompt 共用，保证 summary 的“本地 source”与提示一致。
LOCAL_SUMMARY_TAIL = "不急着一次做完，先挑一件今天做得完的小事开始，按自己的节奏来。"

# 仅测试注入：callable(messages) -> str | {"content": str, ...}。生产为 None。
AI_CALLER = None
AI_STUB_MODEL = "stub"

_AI_PROMPT_SYSTEM = """你只负责把一张「今日求职签」的本地文案做保守的白话改写。你是文字润色者，不是占卜师，不做预测，也不重新计算任何历法。

用户消息是一个 JSON 对象，只含这些字段：ganzhi（含 year、month、day）、solarTerm、jianchu、keyword、jobDo、jobDont、actionTip。除此之外没有别的信息；silent 的空字段表示今天没有该项。今天的具体日期、时间并不提供，也不需要你推断。

四段输出各自对应的本地原文如下：
- summary 对应：「今日建除为『建除』，求职关键词是『关键词』。{{TAIL}}」（把『建除』『关键词』换成用户消息里的 jianchu、keyword）。
- doText 对应 jobDo 的三条；dontText 对应 jobDont 的三条；tipText 对应 actionTip 的三条。

你只做同义、同范围、同主体的白话化：换一种更顺口的说法，不换话题，不增加原文没有的信息，不删掉原文的主要意思。

必须遵守：
1. 只输出一个 JSON 对象，不要 markdown 代码块，不要解释。键只能是 summary、doText、dontText、tipText，四个值都是非空中文字符串（可用中文标点）。
2. 保守改写，不自由发挥：summary 用两三句转述上面那段本地原文；doText 用一段顺口的话复述 jobDo 三条；dontText 用提醒的口吻复述 jobDont 三条；tipText 用小提示的口吻复述 actionTip 三条。保持各自区域，不要互换，不要遗漏或改变原意；不要新增本地原文没有的事实、事件、理由、建议或具体做法。
3. 只能使用上面给出的信息。不要输出任何具体日期、月份、钟点、时区、星期、数字、百分比、年龄、金额、时长；需要表达时用“今天”“一小段时间”“几件小事”这类本地已有的模糊说法（“今天”“今晚”可以使用，但不得新增具体日期或时段）。
4. 不要重新计算或补充干支、建除、节气、生肖、冲煞、吉凶、五行、风水、运势。不要输出本次字段以外的干支，也不要写“某日”“某时”。提到干支只能原样来自 ganzhi，能不提就不提。
5. 不做录用预测，不承诺结果：不预测能否录用、录取、入职、通过面试、拿到 offer 或成功，不写“注定”“必然”“一定”“保证”等词。不新增节日、纪念日、节假日、医疗健康或收益/投资方面的内容；不出现“概率”“通过率”“稳拿”“保证”等词。不给会耽误求职的建议：不鼓励推迟或取消面试、不鼓励延迟回复、不鼓励已读不回。
6. 不输出 HTML、Markdown、链接、代码、表情、电话号码、邮箱、网址、微信/QQ 等任何联系方式，不写姓名、公司名或任何个人信息。
7. 每个字段不超过 200 个字符，总计不超过 700 个字符。语言自然、具体、正向、可执行；与本地原文相比只做小幅改写，不扩写成新文章。
"""
_AI_PROMPT_SYSTEM = _AI_PROMPT_SYSTEM.replace("{{TAIL}}", LOCAL_SUMMARY_TAIL)


def build_ai_messages(whitelist: dict) -> list[dict]:
    """独立 prompt：system 固定，user 只放白名单 JSON（无任何动态私人信息）。"""
    user_payload = {
        "ganzhi": {
            "year": whitelist["ganzhi"]["year"],
            "month": whitelist["ganzhi"]["month"],
            "day": whitelist["ganzhi"]["day"],
        },
        "solarTerm": whitelist["solarTerm"],
        "jianchu": whitelist["jianchu"],
        "keyword": whitelist["keyword"],
        "jobDo": list(whitelist["jobDo"]),
        "jobDont": list(whitelist["jobDont"]),
        "actionTip": list(whitelist["actionTip"]),
    }
    return [
        {"role": "system", "content": _AI_PROMPT_SYSTEM},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]


_NUM_CHARS = "零〇一二两三四五六七八九十百千万亿"

# S4：来源漂移门禁（保守模板白话化）。只用 CJK 字符与 bigram 做“是否仍在说同一件事”的粗略护栏，
# 不声称语义等价；可疑输出宁可回退本地模板。
AI_DRIFT_MIN_FIELD_CONTAINMENT = 0.20
AI_DRIFT_MIN_TOTAL_CONTAINMENT = 0.35
AI_DRIFT_MIN_FIELD_LEN_RATIO = 0.35
AI_DRIFT_MAX_FIELD_LEN_RATIO = 1.90
AI_DRIFT_MIN_TOTAL_LEN_RATIO = 0.45
AI_DRIFT_MAX_TOTAL_LEN_RATIO = 1.60

_FORBIDDEN_OUTPUT_PATTERNS = (
    ("digit", re.compile(r"[0-9０-９]")),
    ("html", re.compile(r"[<>]|&lt;|&gt;|&#")),
    ("link", re.compile(r"(?:https?://|www\.|javascript:|data:)", re.I)),
    ("markdown", re.compile(r"```|`|\[[^\]]*\]\([^)]*\)")),
    ("calendar_date", re.compile(
        r"(?:[" + _NUM_CHARS + r"]{1,4}(?:年|个月|月|周|天|日|号|小时|分钟|秒钟?|岁|元|块|成|折)"
        r"|(?:星期|礼拜|周)[一二三四五六日天])"
    )),
    ("clock_time", re.compile(
        r"(?:[" + _NUM_CHARS + r"]{1,3}点(?:钟|半|整|[" + _NUM_CHARS + r"]{1,3}分)"
        r"|(?:上午|下午|早上|晚上|中午|凌晨|傍晚)[" + _NUM_CHARS + r"]{1,3}点)"
    )),
    ("stem_day", re.compile(r"[甲乙丙丁戊己庚辛壬癸]日")),
    ("branch_hour", re.compile(r"[子丑寅卯辰巳午未申酉戌亥]时(?!间|候|长|段|期|分|代|光|效|尚|髦|机|钟)")),
    ("probability", re.compile(
        r"概率|几率|机率|通过率|录取率|成功率|命中率|百分[之百]?|％|%|有把握|没把握|十拿九稳|稳操胜券|"
        r"稳过|稳拿|包过|包录|必过|必录|必然|必定|一定(?:会|能|可以)|肯定会?能?|保证|担保|包你"
    )),
    ("fortune", re.compile(
        r"大吉|吉凶|吉日|良辰|黄道|运势|财运|桃花运|幸运色|幸运数字|转运|化解|风水|五行|八字|星座|生肖|"
        r"冲煞|冲[鼠牛虎兔龙蛇马羊猴鸡狗猪]|煞[东南西北]|宜忌"
    )),
    ("delay_or_harm", re.compile(
        r"推迟|延迟|延误|拖到|拖几天|改天再|过几[天周]再|下周再|晚点再|稍后再|先不回|暂不回复|暂时不回|"
        r"别回复|不用回复|不必回复|无需回复|已读不回|不回消息|放弃面试|不参加面试|缺席面试|爽约|失联|冷处理|取消"
    )),
)

# S4：本地模板绝不会出现的“新话题/新承诺”。命中 token 若原样存在于本地模板全文（source-aware），
# 则允许（例如某些日子的建议本身含“邮箱”“电话”“焦虑”“收到新邀请”）；其余一律回退。
_NEW_RISK_PATTERNS = (
    ("holiday", re.compile(
        r"春节|除夕|元宵节?|情人节|妇女节|植树节|愚人节|劳动节|青年节|护士节|母亲节|父亲节|儿童节|"
        r"端午(?:节)?|七夕|中元节?|教师节|中秋(?:节)?|国庆(?:节)?|重阳(?:节)?|腊八(?:节)?|小年|"
        r"龙抬头|寒食节?|圣诞(?:节)?|平安夜|元旦|万圣(?:节|夜)?|感恩节|新年|跨年|节日快乐|"
        r"建军节|建党节|记者节|消费者权益日|(?:传统|法定)?节假日?|假期|放假"
    )),
    ("outcome", re.compile(
        r"录用|录取|offer|入职|面试通过|通过面试|上岸|注定|必成|稳了|稳进|铁定|板上钉钉|有戏|有希望|有望|"
        r"(?:一定|必然|肯定|保证|担保|准(?:能|会|拿|过)|稳(?:能|会|拿|过)).{0,4}(?:成功|上岸|拿到|通过|录用|录取|入职)|"
        r"(?:会|将|能|可以|就能|必能|肯定能|一定能).{0,6}(?:收到|拿到).{0,8}(?:通知|邀请|offer|录用|录取|入职|工作|岗位|好消息)|"
        r"(?:会|将|能|可以|一定|肯定).{0,3}(?:成功|成事|上岸|通过|录用|录取|入职|拿到)",
        re.I,
    )),
    ("contact", re.compile(
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|微信|wechat|vx|加v|加微|v信|qq号?|加我|加好友|私信我|私聊|联系我|扫码|二维码|"
        r"手机号|手机联系|打我手机|联系电话|电话号码|联系方式|邮箱地址|电子邮箱|e-mail|email|发邮件|打电话|致电|邮箱|电话|"
        r"公众号|视频号|小红书|抖音号|"
        r"(?<![A-Za-z0-9-])[a-z0-9-]+\.(?:com|cn|org|net|io|cc|me)(?![A-Za-z0-9-])",
        re.I,
    )),
    ("medical", re.compile(
        r"保证治愈|包治|药到病除|根治|治愈|治好|痊愈|偏方|秘方|不用吃药|停掉?药|停药|替代治疗|治疗|诊断|处方|"
        r"医疗建议|医疗|抑郁|焦虑|失眠|心理咨询|心理医生|看医生|医生|去医院|医院|就医|体检|吃药|服药|用药|药|"
        r"褪黑素|养生|保健|排毒|增强免疫|提高免疫|对身体好"
    )),
    ("income", re.compile(
        r"稳赚|包赚|保本|保证收益|收益保证|稳收益|高收益|收益|翻倍|躺赚|一夜暴富|暴富|发财|致富|搞钱|"
        r"日入|月入过万|赚钱|多赚|赚一笔|赚点|赚到|收入|外快|零花钱|副业|兼职|"
        r"理财|投资|股票|基金|彩票|借贷|贷款|刷单|返利|红包|佣金|提成|返现|回本|盈利|暴利|回报|涨薪|加薪|高薪"
    )),
)

_SOLAR_TERMS = (
    "立春", "雨水", "惊蛰", "春分", "清明", "谷雨", "立夏", "小满", "芒种", "夏至", "小暑", "大暑",
    "立秋", "处暑", "白露", "秋分", "寒露", "霜降", "立冬", "小雪", "大雪", "冬至", "小寒", "大寒",
)


def _cjk_bigrams(text: str) -> set[str]:
    out: set[str] = set()
    for run in re.findall(r"[\u4e00-\u9fff]+", text):
        for i in range(len(run) - 1):
            out.add(run[i:i + 2])
    return out


def _region_ok(out: dict, whitelist: dict) -> tuple[bool, str]:
    sources = {
        "doText": _cjk_bigrams("".join(whitelist["jobDo"])),
        "dontText": _cjk_bigrams("".join(whitelist["jobDont"])),
        "tipText": _cjk_bigrams("".join(whitelist["actionTip"])),
    }
    for key in ("doText", "dontText", "tipText"):
        grams = _cjk_bigrams(out[key])
        own = len(grams & sources[key])
        if own == 0:
            return False, "region-" + key
        for other_key in ("doText", "dontText", "tipText"):
            if other_key == key:
                continue
            if own < len(grams & sources[other_key]):
                return False, "region-swapped-" + key
    return True, ""


def _new_risk_reason(text: str, source: str) -> str:
    folded = text.casefold()
    source_folded = source.casefold()
    for reason, pattern in _NEW_RISK_PATTERNS:
        for match in pattern.finditer(folded):
            token = match.group(0)
            if token and token in source_folded:
                continue
            return reason
    return ""


def _drift_metrics(out: dict, whitelist: dict) -> dict:
    """CJK bigram 覆盖率与长度比：只作粗略漂移门禁，不等价于语义判定。"""
    source = build_local_text(whitelist)
    field_containment: dict[str, float] = {}
    field_len_ratio: dict[str, float] = {}
    out_all: set[str] = set()
    src_all: set[str] = set()
    out_len = 0
    src_len = 0
    for key in AI_TEXT_KEYS:
        o = re.sub(r"[^\u4e00-\u9fff]", "", out[key])
        s = re.sub(r"[^\u4e00-\u9fff]", "", source[key])
        og, sg = _cjk_bigrams(o), _cjk_bigrams(s)
        field_containment[key] = (len(og & sg) / len(og)) if og else 0.0
        field_len_ratio[key] = (len(o) / len(s)) if s else 0.0
        out_all |= og
        src_all |= sg
        out_len += len(o)
        src_len += len(s)
    return {
        "field_containment": field_containment,
        "field_len_ratio": field_len_ratio,
        "total_containment": (len(out_all & src_all) / len(out_all)) if out_all else 0.0,
        "total_len_ratio": (out_len / src_len) if src_len else 0.0,
    }


def _template_drift_reason(out: dict, whitelist: dict) -> str:
    m = _drift_metrics(out, whitelist)
    for key in AI_TEXT_KEYS:
        if m["field_containment"][key] < AI_DRIFT_MIN_FIELD_CONTAINMENT:
            return "drift-" + key
    for key in AI_TEXT_KEYS:
        ratio = m["field_len_ratio"][key]
        if not (AI_DRIFT_MIN_FIELD_LEN_RATIO <= ratio <= AI_DRIFT_MAX_FIELD_LEN_RATIO):
            return "length-" + key
    if m["total_containment"] < AI_DRIFT_MIN_TOTAL_CONTAINMENT:
        return "drift-total"
    ratio = m["total_len_ratio"]
    if not (AI_DRIFT_MIN_TOTAL_LEN_RATIO <= ratio <= AI_DRIFT_MAX_TOTAL_LEN_RATIO):
        return "length-total"
    return ""


def validate_ai_output(content, whitelist: dict) -> tuple[dict | None, str]:
    """严格校验模型输出；任何疑问都返回 (None, reason) 让调用方回退本地模板。

    顺序：形状/单字段与总长度/重复 → 既有禁词（含日期、干支日、X时、概率承诺、延误等）
    → 盘外干支 → 盘外节气 → 区域归属 → 新话题/承诺（source-aware）→ 模板漂移/长度。
    漂移门禁基于 CJK bigram 覆盖率与长度比，是保守启发式，不声称语义等价。
    """
    if not isinstance(content, str):
        return None, "not-string"
    raw = content.strip()
    if not raw:
        return None, "empty"
    if len(raw) > 4000:
        return None, "too-long-raw"
    try:
        obj = json.loads(raw)
    except Exception:
        return None, "bad-json"
    if not isinstance(obj, dict):
        return None, "not-object"
    if set(obj.keys()) != set(AI_TEXT_KEYS):
        return None, "keys"
    out: dict[str, str] = {}
    total = 0
    for key in AI_TEXT_KEYS:
        val = obj.get(key)
        if not isinstance(val, str):
            return None, "type:" + key
        val = val.strip()
        if not val:
            return None, "empty:" + key
        if len(val) > AI_MAX_FIELD_CHARS:
            return None, "too-long:" + key
        if re.search(r"[\x00-\x1f\x7f]", val):
            return None, "control:" + key
        total += len(val)
        out[key] = val
    if total > AI_MAX_TOTAL_CHARS:
        return None, "too-long-total"
    if len(set(out.values())) != len(AI_TEXT_KEYS):
        return None, "duplicate-fields"

    all_text = "\n".join(out[k] for k in AI_TEXT_KEYS)
    for reason, pattern in _FORBIDDEN_OUTPUT_PATTERNS:
        if pattern.search(all_text):
            return None, reason

    allowed_ganzhi = {
        whitelist["ganzhi"]["year"], whitelist["ganzhi"]["month"], whitelist["ganzhi"]["day"],
    }
    for gz in _GANZHI_60:
        if gz in all_text and gz not in allowed_ganzhi:
            return None, "ganzhi:" + gz

    allowed_term = whitelist.get("solarTerm") or ""
    for term in _SOLAR_TERMS:
        if term in all_text and term != allowed_term:
            return None, "solar-term:" + term

    ok, why = _region_ok(out, whitelist)
    if not ok:
        return None, why

    # S4：先拦本地模板之外的新话题/承诺（source-aware），再做保守模板漂移门禁。
    source_all = "\n".join(build_local_text(whitelist)[k] for k in AI_TEXT_KEYS)
    new_risk = _new_risk_reason(all_text, source_all)
    if new_risk:
        return None, new_risk
    drift = _template_drift_reason(out, whitelist)
    if drift:
        return None, drift
    return out, "ok"


def build_local_text(whitelist: dict) -> dict:
    """本地模板（默认展示；也用于所有 AI 失败降级）。"""
    summary = (
        "今日建除为「" + whitelist["jianchu"] + "」，求职关键词是「" + whitelist["keyword"]
        + "」。" + LOCAL_SUMMARY_TAIL
    )
    return {
        "summary": summary,
        "doText": "；".join(whitelist["jobDo"]) + "。",
        "dontText": "；".join(whitelist["jobDont"]) + "。",
        "tipText": "；".join(whitelist["actionTip"]) + "。",
    }


def _resolve_ai() -> dict | None:
    """返回 {model, caller, cfg}；未配置/测试 stub 均在此决定。绝不打印配置。"""
    if AI_CALLER is not None:
        return {"model": str(AI_STUB_MODEL or "stub"), "caller": AI_CALLER, "cfg": None}
    try:
        cfg = ja._effective()  # 未配置时抛 AIError；只读合成副本 data/ai_config.json
    except Exception:
        return None
    try:
        model = str(cfg.get("model") or "")
    except Exception:
        model = ""
    return {"model": model, "caller": None, "cfg": cfg}


def _validate_ai_result(res, whitelist: dict) -> tuple[dict | None, str]:
    if isinstance(res, dict):
        finish = res.get("finish_reason")
        if finish not in (None, "", "stop"):
            return None, "finish"
        content = res.get("content")
    elif isinstance(res, str):
        content = res
    else:
        return None, "ai-shape"
    return validate_ai_output(content, whitelist)


def _ask_ai(ai: dict, whitelist: dict) -> tuple[dict | None, str]:
    messages = build_ai_messages(whitelist)
    box: dict = {}
    done = threading.Event()

    def work():  # 后台线程：超时后迟到结果一律丢弃，不写缓存、不写状态
        try:
            if ai.get("caller") is not None:
                res = ai["caller"](messages)
            else:
                res = ja.chat_completion(ai["cfg"], messages)
            box["res"] = res
        except BaseException as exc:  # noqa: BLE001 - 失败只降级，不外抛
            box["err"] = exc
        finally:
            done.set()

    worker = threading.Thread(target=work, name="almanac-ai", daemon=True)
    worker.start()
    if not done.wait(AI_TIMEOUT_SECONDS):
        return None, "timeout"
    if "err" in box:
        return None, "ai-error"
    return _validate_ai_result(box.get("res"), whitelist)


_ai_cache: "OrderedDict[str, dict]" = OrderedDict()
_ai_key_locks: dict[str, threading.Lock] = {}
_ai_cache_lock = threading.Lock()


def clear_ai_cache() -> None:
    with _ai_cache_lock:
        _ai_cache.clear()
        _ai_key_locks.clear()


def _cache_get(key: str, mono: float | None = None) -> dict | None:
    now = time.monotonic() if mono is None else mono
    with _ai_cache_lock:
        entry = _ai_cache.get(key)
        if not entry:
            return None
        if entry["expires"] <= now:
            _ai_cache.pop(key, None)
            return None
        _ai_cache.move_to_end(key)
        return dict(entry["text"])


def _cache_put(key: str, text: dict) -> None:
    entry = {"expires": time.monotonic() + AI_CACHE_TTL_SECONDS, "text": dict(text)}
    with _ai_cache_lock:
        _ai_cache[key] = entry
        _ai_cache.move_to_end(key)
        while len(_ai_cache) > AI_CACHE_MAX:
            _ai_cache.popitem(last=False)


def _ai_cache_key(whitelist: dict, date_text: str, model: str) -> str:
    material = {
        "date": date_text,
        "user": DEFAULT_USER_ID,
        "model": model,
        "prompt": PROMPT_VERSION,
        "validator": VALIDATOR_VERSION,
        "input": whitelist,
    }
    blob = json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _interpret_payload(public: dict, ai: dict | None) -> dict:
    date_text = public["date"]
    whitelist = _whitelist_from_public(public)
    local_text = build_local_text(whitelist)

    if ai is None:
        return {
            "ok": True, "date": date_text, "usedAi": False, "fallback": True,
            "text": local_text, "notice": AI_FALLBACK_NOTICE,
        }

    model = str(ai.get("model") or "")
    key = _ai_cache_key(whitelist, date_text, model)
    cached = _cache_get(key)
    if cached is not None:
        return {"ok": True, "date": date_text, "usedAi": True, "fallback": False, "text": cached}

    with _ai_cache_lock:
        key_lock = _ai_key_locks.setdefault(key, threading.Lock())
    with key_lock:
        # 并发相同输入：第一个请求填缓存，后来的直接在锁内命中，不再外调。
        cached = _cache_get(key)
        if cached is not None:
            return {"ok": True, "date": date_text, "usedAi": True, "fallback": False, "text": cached}
        try:
            text, _reason = _ask_ai(ai, whitelist)
        except Exception:
            text = None
        if text is not None:
            _cache_put(key, text)
            return {"ok": True, "date": date_text, "usedAi": True, "fallback": False, "text": text}

    return {
        "ok": True, "date": date_text, "usedAi": False, "fallback": True,
        "text": local_text, "notice": AI_FALLBACK_NOTICE,
    }


# ---------------------------------------------------------------------------
# API 入口（jobkit.Handler 只做薄路由；所有异常在这里收口，不泄露内部信息）
# ---------------------------------------------------------------------------


def api_today(now: dt.datetime | None = None) -> tuple[int, dict]:
    """GET /api/almanac/today：只读、无 AI、无写入。

    日期与 HH:MM 均由服务端上海时区（Asia/Shanghai）决定；now 可注入用于测试。
    主签/宜忌/关键词仍按 date 固定；时辰只影响 traditional 的当前时柱与日柱（子初换日）。
    """
    try:
        moment = shanghai_now(now)
        date_text = moment.date().isoformat()
        hhmm = moment.strftime("%H:%M")
        raw = compute_day(date_text, DEFAULT_USER_ID, hhmm)
        return 200, _public_today(raw)
    except Exception:
        return 503, dict(UNAVAILABLE_PAYLOAD)


def api_interpret(data, now: dt.datetime | None = None) -> tuple[int, dict]:
    """POST /api/almanac/interpret：体仅 {"date": "YYYY-MM-DD"}。"""
    bad = (400, {"ok": False, "error": '请求只接受 {"date":"YYYY-MM-DD"} 一个字段'})
    if not isinstance(data, dict) or set(data.keys()) != {"date"}:
        return bad
    date_text = data.get("date")
    if not isinstance(date_text, str) or not _real_date(date_text):
        return bad
    if date_text != today_ymd(now):
        return 409, {"ok": False, "stale": True, "error": "日期已变，请刷新今日求职签"}
    try:
        raw = compute_day(date_text, DEFAULT_USER_ID)
        public = _public_today(raw)
    except Exception:
        return 503, dict(UNAVAILABLE_PAYLOAD)
    try:
        ai = _resolve_ai()
        payload = _interpret_payload(public, ai)
        return 200, payload
    except Exception:
        # 任何 AI/缓存层意外都只降级本地模板；历法与宜忌原样保留。
        whitelist = _whitelist_from_public(public)
        return 200, {
            "ok": True, "date": date_text, "usedAi": False, "fallback": True,
            "text": build_local_text(whitelist), "notice": AI_FALLBACK_NOTICE,
        }
