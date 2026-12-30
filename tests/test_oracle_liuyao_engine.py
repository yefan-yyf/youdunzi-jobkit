#!/usr/bin/env python3
"""oracle_liuyao.js（六爻 · 京房纳甲）引擎测试：金标 / 字背口径 / 历法边界 / 文案红线。

标准库 unittest，经 subprocess 调 Node CLI（`node oracle_liuyao.js liuyao`，stdin UTF-8 JSON）。
全部使用合成输入（研究交付的 6 个黄金向量 + 自造字背/时间边界），不读写真实 data/profile，
不联网、不启 server。

覆盖：
  * vendor/liuyao 自测 487 断言、INTEGRITY 清单；6 个黄金向量经 CLI 的 chart/analysis 与预期逐项一致。
  * 字背 0/1 → 6/7/8/9 四种组合、行内顺序无关、lines/coin_lines 一致性与 tamper、全部非法长度/类型/值。
  * 京房八宫世应、纳甲六亲、六神随日干、旬空、月建日辰、六冲六合、动变、伏神（含官鬼不现）。
  * 2026-12-27 22:59 → 乙亥、23:00/23:59 → 丙子、00:00/03:00 → 丙子（子初换日）；
    立春/惊蛰/大雪的分钟级节令边界（月支按精确节令，不用农历月）。
  * 文案只来自 analysis.signals/summary，无概率/分数/录用预测；seed/question 不参与排盘、不泄漏进 AI 字段。
  * CLI 协议：单行 JSON、stdout 干净、无 NaN/undefined、坏 JSON/空 stdin/未知子命令的可读错误、重复运行逐字节一致。
  * 静态检查：引擎源码不引用网络/随机/子进程模块（仅本地 lunar-javascript + vendor/liuyao）。

Node 定位顺序：JOBKIT_NODE → PATH 的 node → 受信 DSH primary-runtime 绝对路径；找不到则整组 skip。
运行：`python3 -B -m unittest tests.test_oracle_liuyao_engine -q`
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import math
import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "oracle_liuyao.js"
VENDOR_DIR = ROOT / "vendor" / "liuyao"
VECTORS_PATH = VENDOR_DIR / "test-vectors.json"
INTEGRITY_PATH = VENDOR_DIR / "INTEGRITY.json"

# 受信 Node 绝对路径候选（真实 node 在前，wrapper 在后）。测试不依赖 PATH 里恰好有 node。
_TRUSTED_NODE_CANDIDATES = (
    os.path.expanduser("~/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin/node"),
    "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/primary-runtime/dependencies/node/bin/node",
    "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/bin/node",
)


def locate_node(env=None) -> str | None:
    """按 JOBKIT_NODE → PATH → 受信 DSH 绝对路径 顺序返回首个可执行 node。"""
    env = os.environ if env is None else env
    override = str(env.get("JOBKIT_NODE") or "").strip()
    if override:
        cand = override if os.path.isabs(override) else shutil.which(override)
        return os.path.abspath(cand) if cand else None
    candidates = []
    found = shutil.which("node")
    if found:
        candidates.append(found)
    for cand in _TRUSTED_NODE_CANDIDATES:
        if cand and cand not in candidates:
            candidates.append(cand)
    for cand in candidates:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


NODE = locate_node()
_TZ8 = dt.timezone(dt.timedelta(hours=8))

if VECTORS_PATH.is_file():
    _VECTORS_RAW = json.loads(VECTORS_PATH.read_text(encoding="utf-8"))
    VECTOR_LIST = _VECTORS_RAW["vectors"]
    VECTORS_BY_ID = {v["id"]: v for v in VECTOR_LIST}
else:  # pragma: no cover - 仅当 vendor 缺失时让金标组 skip 而不是 import 失败
    _VECTORS_RAW = {"vectors": []}
    VECTOR_LIST = []
    VECTORS_BY_ID = {}

V1 = VECTORS_BY_ID.get("V1", {})
V3 = VECTORS_BY_ID.get("V3", {})
V4 = VECTORS_BY_ID.get("V4", {})
V5 = VECTORS_BY_ID.get("V5", {})
V6 = VECTORS_BY_ID.get("V6", {})

# 契约固定规则标签（至少包含这些；顺序固定便于 UI 展示）。
REQUIRED_RULE_TAGS = [
    "字=阴背=阳",
    "自下而上初→上",
    "京房八宫世应",
    "纳甲六亲六神",
    "用神官鬼=职位/录取/父母=文书/表现/通知",
    "世=自己应=对方",
    "启发式无概率",
]
EXPECTED_RULE_TAGS = REQUIRED_RULE_TAGS + [
    "六亲以本卦宫五行为我；变卦六亲仍按本卦宫",
    "六神按日干起、初爻至上爻",
    "空亡按日柱旬空",
    "月建按精确节令；日柱按子初换日 23:00",
    "动爻：老阴6/老阳9；静爻：少阳7/少阴8",
]

ENGINE_CONTRACT = {"name": "liuyao-rules", "version": "1.0.0", "rule_set": "京房纳甲/用户字背口径"}
ZI_RULE = "子初换日 23:00"
TONES = ("favorable", "caution", "neutral", "info")
BANNED_SCORE_KEYS = {
    "score", "total", "totalScore", "total_score", "probability", "prob", "chance",
    "confidence", "winRate", "win_rate", "rating", "grade", "verdict", "prediction",
}


def skip_without_node(test):
    return unittest.skipUnless(
        NODE is not None and ENGINE.is_file(), "本机无可用 Node 或引擎文件缺失"
    )(test)


def skip_without_vendor(test):
    ok = NODE is not None and ENGINE.is_file() and VECTORS_PATH.is_file() and bool(VECTOR_LIST)
    return unittest.skipUnless(ok, "本机无可用 Node、引擎或 vendor/liuyao 金标向量缺失")(test)


class _Omit:
    pass


OMIT = _Omit()


def T(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> dict:
    """符合契约的公历北京时间 time 对象。"""
    return {"year": year, "month": month, "day": day, "hour": hour, "minute": minute}


def vec_time(v: dict) -> dict:
    y, m, d = (int(x) for x in v["date"].split("-"))
    return T(y, m, d, 12, 0)


def vec_coin_lines(v: dict) -> list[list[int]]:
    """把向量里的 字/背 行转成契约 coin_lines（0=字/阴，1=背/阳），保持顺序。"""
    return [[1 if c == "背" else 0 for c in row] for row in v["coins"]]


def vec_payload(v: dict, mode: str = "coins", with_lines: bool = True) -> dict:
    if mode == "manual":
        return {"mode": "manual", "lines": list(v["values"]), "time": vec_time(v)}
    payload = {"mode": "coins", "coin_lines": vec_coin_lines(v), "time": vec_time(v)}
    if with_lines:
        payload["lines"] = list(v["values"])
    return payload


def _reject_json_constant(token: str):
    raise ValueError(f"非有限 JSON 常量：{token}")


def _run_engine(stdin_text: str, args: list[str] | None = None, timeout: int = 30):
    """直接起子进程：默认 `node oracle_liuyao.js liuyao` + stdin。"""
    argv = [NODE, str(ENGINE)]
    argv.extend(["liuyao"] if args is None else args)
    return subprocess.run(
        argv,
        input=stdin_text,
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=timeout,
    )


def _json_last_line(stdout: str) -> dict:
    lines = stdout.splitlines()
    if not lines:
        raise AssertionError("stdout 为空，未输出协议 JSON")
    try:
        return json.loads(lines[-1], parse_constant=_reject_json_constant)
    except ValueError as exc:  # json.JSONDecodeError 是 ValueError 子类
        raise AssertionError(f"stdout 最后一行不是合法 JSON：{exc}; 原始最后一行={lines[-1][:500]!r}")


# 同一 payload 在同一测试进程里只起一次 Node（金标被多处复用），但仍全部经真实 subprocess。
_CLI_CACHE: dict[str, tuple[int, str, str, dict]] = {}


def cached_call(payload: dict) -> tuple[int, str, str, dict]:
    """返回 (returncode, stdout, stderr, parsed)。仅用于合法 JSON 业务请求。"""
    key = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if key not in _CLI_CACHE:
        proc = _run_engine(key)
        try:
            parsed = _json_last_line(proc.stdout)
        except AssertionError as exc:
            raise AssertionError(f"{exc}\nstderr={proc.stderr!r}\nrc={proc.returncode}") from exc
        _CLI_CACHE[key] = (proc.returncode, proc.stdout, proc.stderr, parsed)
    rc, stdout, stderr, parsed = _CLI_CACHE[key]
    return rc, stdout, stderr, copy.deepcopy(parsed)


def call_engine(payload: dict) -> dict:
    """调用 CLI 并解析最后一行 JSON；非 0 退出视为异常（本引擎业务错误也退出 0）。"""
    rc, stdout, stderr, parsed = cached_call(payload)
    if rc != 0:
        raise AssertionError(f"引擎退出码非 0：rc={rc}, stderr={stderr!r}, stdout={stdout[:500]!r}")
    return parsed


def _iter_keys(obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield key
            yield from _iter_keys(value)
    elif isinstance(obj, list):
        for item in obj:
            yield from _iter_keys(item)


def _iter_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for value in obj.values():
            yield from _iter_strings(value)
    elif isinstance(obj, list):
        for item in obj:
            yield from _iter_strings(item)


def _assert_json_clean(test: unittest.TestCase, value, path: str = "$"):
    """递归确认只有 JSON 安全类型、有限数字、无 undefined/NaN 字符串。"""
    if value is None or isinstance(value, (str, bool)):
        if isinstance(value, str):
            test.assertNotIn(value, ("undefined", "NaN", "Infinity", "-Infinity", "[object Object]"), path)
        return
    if isinstance(value, float):
        test.assertTrue(math.isfinite(value), f"{path} 不是有限数字：{value!r}")
        return
    if isinstance(value, int):
        return
    if isinstance(value, list):
        for i, item in enumerate(value):
            _assert_json_clean(test, item, f"{path}[{i}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            test.assertIsInstance(key, str, path)
            test.assertNotIn(key, ("undefined", "NaN"), f"{path} 键名")
            _assert_json_clean(test, item, f"{path}.{key}")
        return
    test.fail(f"{path} 出现非 JSON 类型 {type(value).__name__}")


class LiuyaoTestCase(unittest.TestCase):
    maxDiff = None

    def assert_success_envelope(self, res: dict):
        for key in ("ok", "module", "engine", "board", "rule_tags", "warnings", "meta"):
            self.assertIn(key, res, f"成功结果缺顶层键 {key}")
        self.assertIs(res["ok"], True)
        self.assertEqual(res["module"], "liuyao")
        self.assertEqual(res["engine"], ENGINE_CONTRACT)
        self.assertIsInstance(res["rule_tags"], list)
        self.assertTrue(all(isinstance(x, str) and x for x in res["rule_tags"]))
        self.assertEqual(len(res["rule_tags"]), len(set(res["rule_tags"])), "rule_tags 不应重复")
        for tag in REQUIRED_RULE_TAGS:
            self.assertIn(tag, res["rule_tags"], f"缺少固定 rule_tag：{tag}")
        self.assertIsInstance(res["warnings"], list)
        self.assertTrue(all(isinstance(w, str) and w for w in res["warnings"]))
        self.assertIsInstance(res["board"], dict)
        for key in ("chart", "analysis", "question", "time", "calendar"):
            self.assertIn(key, res["board"], f"board 缺键 {key}")
        self.assertIsInstance(res["meta"], dict)

    def ok(self, payload: dict) -> dict:
        res = call_engine(payload)
        self.assertIs(
            res.get("ok"), True,
            "期望 ok:true，实际：" + json.dumps(res, ensure_ascii=False)[:1200],
        )
        self.assert_success_envelope(res)
        return res

    def fail(self, payload: dict, code: str | None = None) -> dict:
        res = call_engine(payload)
        self.assertIs(
            res.get("ok"), False,
            "期望 ok:false，实际：" + json.dumps(res, ensure_ascii=False)[:1200],
        )
        self.assertIsInstance(res.get("error"), str, "失败结果必须有可读 error 字符串")
        self.assertTrue(res["error"].strip(), "error 不能为空")
        self.assertIsInstance(res.get("code"), str, "失败结果应有机器可读 code")
        self.assertTrue(res["code"].strip(), "code 不能为空")
        self.assertNotIn("board", res, "失败结果不应返回半成品盘面")
        if code is not None:
            self.assertEqual(res["code"], code)
        return res

    def static(self, year: int, month: int, day: int, hour: int, minute: int = 0) -> dict:
        """以静卦乾为天（六阳爻=7）探测历法：排盘无动爻，只看时间/月建/日辰。"""
        return self.ok({"mode": "manual", "lines": [7] * 6, "time": T(year, month, day, hour, minute)})


# ---------------------------------------------------------------------------
# 1) Vendor：自测 487 断言 + 文件完整性
# ---------------------------------------------------------------------------

@skip_without_vendor
class VendorModuleTests(unittest.TestCase):
    def test_vendor_selftest_487_assertions_pass(self):
        proc = subprocess.run(
            [NODE, str(VENDOR_DIR / "test.mjs")],
            capture_output=True, text=True, cwd=str(ROOT), timeout=60,
        )
        self.assertEqual(proc.returncode, 0, f"vendor 自测失败：{proc.stdout[-800:]}\n{proc.stderr[-800:]}")
        out = proc.stdout + proc.stderr
        self.assertIn("PASS: 487 assertions", out)
        self.assertIn("6 golden vectors", out)
        self.assertIn("64-hexagram table", out)

    def test_vendor_integrity_manifest_matches_files(self):
        import hashlib

        manifest = json.loads(INTEGRITY_PATH.read_text(encoding="utf-8"))
        self.assertEqual(manifest["package"], "vendor/liuyao")
        self.assertEqual(manifest["version"], "1.0.0")
        self.assertTrue(manifest["sourceMatches"])
        self.assertTrue(all(manifest["sourceMatches"].values()), "研究核心文件应标记为逐字节一致")
        files = manifest["files"]
        self.assertIn("liuyao.mjs", files)
        self.assertIn("test-vectors.json", files)
        self.assertIn("hexagram-table.json", files)
        self.assertIn("LICENSE", files)
        for name, expected_sha in files.items():
            path = VENDOR_DIR / name
            self.assertTrue(path.is_file(), f"清单中的 {name} 缺失")
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(actual, expected_sha, f"{name} 的内容与 INTEGRITY.json 不一致（被改动？）")
        # 清单外的规则文件不应被随意塞入（LICENSE/NOTICE/README/INTEGRITY 已在 files 里）。
        expected_names = set(files) | {"INTEGRITY.json"}
        actual_names = {p.name for p in VENDOR_DIR.iterdir() if p.is_file()}
        self.assertEqual(actual_names, expected_names, "vendor/liuyao 出现未登记/缺失文件")


# ---------------------------------------------------------------------------
# 2) 六黄金向量：CLI 输出与预期逐项一致
# ---------------------------------------------------------------------------

@skip_without_vendor
class GoldenVectorTests(LiuyaoTestCase):
    def test_six_vectors_golden_chart_via_cli(self):
        self.assertEqual(len(VECTOR_LIST), 6)
        self.assertEqual([v["id"] for v in VECTOR_LIST], ["V1", "V2", "V3", "V4", "V5", "V6"])
        for v in VECTOR_LIST:
            with self.subTest(vector=v["id"]):
                res = self.ok(vec_payload(v))
                chart = res["board"]["chart"]
                exp = v["expected"]
                # 6 个向量：meta 与 primary 与预期完全一致（coins 顺序也保留）。
                self.assertEqual(chart["meta"], exp["meta"])
                self.assertEqual(chart["primary"], exp["primary"])
                if exp["changed"] is None:
                    self.assertIsNone(chart["changed"])
                else:
                    self.assertIsInstance(chart["changed"], dict)
                    self.assertTrue(chart["changed"].get("note"), "动卦 changed 应带 vendor 的规则说明 note")
                    self.assertNotIn("note", exp["changed"], "预期向量本不含 note（研究模块行为）")
                    actual_changed = {k: val for k, val in chart["changed"].items() if k != "note"}
                    self.assertEqual(actual_changed, exp["changed"])
                # 历法：各向量日期在 12:00 得到的日柱/月支与向量自带一致。
                cal = res["board"]["calendar"]
                self.assertEqual(cal["dayGanzhi"], v["dayGanzhi"])
                self.assertEqual(cal["monthBranch"], v["monthBranch"])
                self.assertEqual(chart["meta"]["dayGanzhi"], v["dayGanzhi"])
                self.assertEqual(chart["meta"]["monthBranch"], v["monthBranch"])
                self.assertEqual(res["meta"]["dayGanzhi"], v["dayGanzhi"])
                self.assertEqual(res["meta"]["monthBranch"], v["monthBranch"])
                # analysis 是独立可序列化对象，不是 chart 的引用/副本。
                self.assertIsInstance(res["board"]["analysis"], dict)
                self.assertNotIn("signals", chart)

    def test_golden_key_fields_shi_ying_liuqin_liushen_void_hidden(self):
        for v in VECTOR_LIST:
            with self.subTest(vector=v["id"]):
                res = self.ok(vec_payload(v))
                chart = res["board"]["chart"]
                primary = chart["primary"]
                exp_primary = v["expected"]["primary"]
                meta = chart["meta"]
                exp_meta = v["expected"]["meta"]

                self.assertEqual(primary["name"], exp_primary["name"])
                self.assertEqual(primary["shi"], exp_primary["shi"])
                self.assertEqual(primary["ying"], exp_primary["ying"])
                self.assertIn(primary["shi"], range(1, 7))
                self.assertIn(primary["ying"], range(1, 7))
                self.assertNotEqual(primary["shi"], primary["ying"])

                self.assertEqual([l["position"] for l in primary["lines"]], [1, 2, 3, 4, 5, 6])
                # 世应标记必须与 primary.shi / primary.ying 对齐。
                for i, line in enumerate(primary["lines"]):
                    expected_mark = "世" if i + 1 == primary["shi"] else ("应" if i + 1 == primary["ying"] else None)
                    self.assertEqual(line["shiYing"], expected_mark, f"{v['id']} 第{i + 1}爻世应标记")
                    exp_line = exp_primary["lines"][i]
                    for key in (
                        "position", "yinYang", "gan", "zhi", "ganzhi", "wuxing", "liuqin", "liushen",
                        "shiYing", "void", "monthState", "monthRelation", "monthRelationLabel",
                        "dayRelation", "dayRelationLabel", "flags", "value", "valueName", "moving",
                        "coins",
                    ):
                        self.assertEqual(line.get(key), exp_line.get(key), f"{v['id']} line{i + 1}.{key}")
                    # 本卦自身信息 + 空亡/月建/日辰 flags 与预期一致（与金色 expected 深比之外再显式点名）
                    self.assertEqual(line["flags"]["void"], line["void"])

                self.assertEqual(meta["xunKong"], exp_meta["xunKong"])
                self.assertEqual(meta["xunName"], exp_meta["xunName"])
                self.assertEqual(meta["movingPositions"], exp_meta["movingPositions"])
                self.assertEqual(meta["dayGanzhi"], v["dayGanzhi"])
                self.assertEqual(meta["monthBranch"], v["monthBranch"])
                self.assertEqual(
                    [i + 1 for i, l in enumerate(primary["lines"]) if l["moving"]],
                    meta["movingPositions"],
                )
                # 空亡地支在爻上的 void 标记一致。
                void_zhi = set(meta["xunKong"])
                for line in primary["lines"]:
                    self.assertEqual(line["void"], line["zhi"] in void_zhi, f"{v['id']} 第{line['position']}爻空亡")
                # 伏神逐项与预期一致。
                self.assertEqual(primary["hidden"], exp_primary["hidden"])

    def test_manual_mode_matches_golden_without_coin_faces(self):
        """manual 只给 lines：世应/六亲/六神/纳甲/空亡/伏神/动变与金标一致；不伪造 coins 字背。"""
        for vid in ("V1", "V5"):
            with self.subTest(vector=vid):
                v = VECTORS_BY_ID[vid]
                res = self.ok({"mode": "manual", "lines": list(v["values"]), "time": vec_time(v)})
                chart = res["board"]["chart"]
                exp = v["expected"]
                self.assertEqual(chart["meta"], exp["meta"])
                actual_primary = copy.deepcopy(chart["primary"])
                expected_primary = copy.deepcopy(exp["primary"])
                for line in actual_primary["lines"]:
                    self.assertNotIn("coins", line, "manual 模式不应伪造字背 coins")
                for line in expected_primary["lines"]:
                    line.pop("coins", None)
                self.assertEqual(actual_primary, expected_primary)
                if exp["changed"] is None:
                    self.assertIsNone(chart["changed"])
                else:
                    actual_changed = {k: val for k, val in chart["changed"].items() if k != "note"}
                    self.assertEqual(actual_changed, exp["changed"])
                    self.assertTrue(chart["changed"]["note"])
                self.assertEqual(res["meta"]["input_mode"], "manual")
                self.assertEqual(res["board"]["calendar"]["dayGanzhi"], v["dayGanzhi"])
                self.assertEqual(res["board"]["calendar"]["monthBranch"], v["monthBranch"])

    def test_vector_dates_reach_expected_day_and_month(self):
        expected_dates = {
            "V1": ("2026-08-15", "辛酉", "申"),
            "V2": ("2026-05-20", "甲午", "巳"),
            "V3": ("2026-02-20", "乙丑", "寅"),
            "V4": ("2026-09-20", "丁酉", "酉"),
            "V5": ("2026-12-16", "甲子", "子"),
            "V6": ("2026-07-15", "庚寅", "未"),
        }
        for v in VECTOR_LIST:
            with self.subTest(vector=v["id"]):
                d, day_gz, month_zhi = expected_dates[v["id"]]
                self.assertEqual(v["date"], d)
                self.assertEqual(v["dayGanzhi"], day_gz)
                self.assertEqual(v["monthBranch"], month_zhi)
                res = self.ok(vec_payload(v))
                cal = res["board"]["calendar"]
                self.assertEqual(cal["calendarInput"], vec_time(v))
                self.assertEqual(cal["datetime"], d + " 12:00")
                self.assertEqual(cal["dayGanzhi"], day_gz)
                self.assertEqual(cal["monthBranch"], month_zhi)
                self.assertEqual(cal["ziRule"], ZI_RULE)
                self.assertTrue(cal["monthGanzhi"].endswith(month_zhi))
                self.assertEqual(res["board"]["chart"]["meta"]["dayGanzhi"], day_gz)
                self.assertEqual(res["board"]["chart"]["meta"]["monthBranch"], month_zhi)


# ---------------------------------------------------------------------------
# 3) 字背口径 / 四种爻值 / lines 与 coin_lines 校验
# ---------------------------------------------------------------------------

@skip_without_vendor
class CoinLineRuleTests(LiuyaoTestCase):
    def test_coin_combinations_map_to_six_seven_eight_nine(self):
        cases = [
            ("三字=老阴6动", [0, 0, 0], 6, "老阴", True, "坤为地", "乾为天", [1, 2, 3, 4, 5, 6]),
            ("一背两字=少阳7静", [1, 0, 0], 7, "少阳", False, "乾为天", None, []),
            ("两背一字=少阴8静", [1, 1, 0], 8, "少阴", False, "坤为地", None, []),
            ("三背=老阳9动", [1, 1, 1], 9, "老阳", True, "乾为天", "坤为地", [1, 2, 3, 4, 5, 6]),
        ]
        for label, pattern, value, value_name, moving, pname, cname, moving_positions in cases:
            with self.subTest(case=label):
                payload = {
                    "mode": "coins",
                    "coin_lines": [list(pattern) for _ in range(6)],
                    "time": vec_time(V1),
                }
                res = self.ok(payload)  # coins 模式只须 coin_lines；不带 lines 也应成功
                chart = res["board"]["chart"]
                primary = chart["primary"]
                self.assertEqual([l["value"] for l in primary["lines"]], [value] * 6)
                self.assertEqual({l["valueName"] for l in primary["lines"]}, {value_name})
                self.assertEqual([l["moving"] for l in primary["lines"]], [moving] * 6)
                self.assertEqual(chart["meta"]["movingPositions"], moving_positions)
                self.assertEqual(primary["movingPositions"], moving_positions)
                self.assertEqual(primary["name"], pname)
                self.assertEqual(primary["shi"], 6)
                self.assertEqual(primary["ying"], 3)
                self.assertEqual(
                    [l["coins"] for l in primary["lines"]],
                    [["背" if c else "字" for c in pattern] for _ in range(6)],
                )
                if cname is None:
                    self.assertIsNone(chart["changed"], "静卦 changed 应为 null")
                else:
                    self.assertIsInstance(chart["changed"], dict)
                    self.assertEqual(chart["changed"]["name"], cname)
                    self.assertEqual(chart["changed"]["shi"], 6)
                    self.assertEqual(chart["changed"]["ying"], 3)
                    self.assertEqual(
                        [l["fromMoving"] for l in chart["changed"]["lines"]], [moving] * 6
                    )
                self.assertEqual(res["meta"]["input_mode"], "coins")

    def test_coin_order_within_row_does_not_change_value(self):
        cases = [
            ([1, 0, 0], 7), ([0, 1, 0], 7), ([0, 0, 1], 7),
            ([1, 1, 0], 8), ([1, 0, 1], 8), ([0, 1, 1], 8),
        ]
        for pattern, expected in cases:
            with self.subTest(pattern=pattern):
                res = self.ok({
                    "mode": "coins",
                    "coin_lines": [list(pattern) for _ in range(6)],
                    "time": vec_time(V1),
                })
                primary = res["board"]["chart"]["primary"]
                self.assertEqual({l["value"] for l in primary["lines"]}, {expected})
                self.assertEqual(
                    primary["lines"][0]["coins"],
                    ["背" if b else "字" for b in pattern],
                    "line.coins 应保留每行三枚的原始顺序，只按背数定爻值",
                )

    def test_manual_lines_moving_chart_and_static(self):
        res = self.ok({"mode": "manual", "lines": [6, 7, 8, 9, 7, 8], "time": vec_time(V1)})
        chart = res["board"]["chart"]
        primary = chart["primary"]
        changed = chart["changed"]
        self.assertEqual(primary["name"], "泽水困")
        self.assertEqual(changed["name"], "水泽节")
        self.assertEqual(primary["shi"], 1)
        self.assertEqual(changed["shi"], 1)
        self.assertEqual(primary["ying"], 4)
        self.assertEqual(changed["ying"], 4)
        self.assertEqual(chart["meta"]["movingPositions"], [1, 4])
        self.assertEqual(primary["movingPositions"], [1, 4])
        self.assertEqual([l["value"] for l in primary["lines"]], [6, 7, 8, 9, 7, 8])
        self.assertEqual([l["valueName"] for l in primary["lines"]], ["老阴", "少阳", "少阴", "老阳", "少阳", "少阴"])
        self.assertEqual([l["moving"] for l in primary["lines"]], [True, False, False, True, False, False])
        self.assertEqual([l["fromMoving"] for l in changed["lines"]], [True, False, False, True, False, False])
        for i in range(6):
            self.assertNotIn("coins", primary["lines"][i])
            if primary["lines"][i]["moving"]:
                self.assertNotEqual(changed["lines"][i]["yinYang"], primary["lines"][i]["yinYang"])
            else:
                self.assertEqual(changed["lines"][i]["yinYang"], primary["lines"][i]["yinYang"])
        self.assertNotEqual(primary["bits"], changed["bits"])
        self.assertTrue(changed["note"])

        static = self.ok({"mode": "manual", "lines": [8] * 6, "time": vec_time(V1)})
        self.assertEqual(static["board"]["chart"]["primary"]["name"], "坤为地")
        self.assertEqual(static["board"]["chart"]["primary"]["shi"], 6)
        self.assertEqual(static["board"]["chart"]["primary"]["ying"], 3)
        self.assertIsNone(static["board"]["chart"]["changed"])
        self.assertEqual(static["board"]["chart"]["meta"]["movingPositions"], [])

    def test_lines_and_coin_lines_consistent_across_modes(self):
        v = V5
        manual_both = self.ok({
            "mode": "manual", "lines": list(v["values"]),
            "coin_lines": vec_coin_lines(v), "time": vec_time(v),
        })
        coins_both = self.ok({
            "mode": "coins", "coin_lines": vec_coin_lines(v),
            "lines": list(v["values"]), "time": vec_time(v),
        })
        self.assertEqual(manual_both["board"]["chart"], coins_both["board"]["chart"])
        self.assertEqual(manual_both["board"]["analysis"], coins_both["board"]["analysis"])
        self.assertEqual(manual_both["board"]["chart"]["primary"], v["expected"]["primary"])
        self.assertEqual(manual_both["meta"]["input_mode"], "manual")
        self.assertEqual(coins_both["meta"]["input_mode"], "coins")

    def test_lines_and_coin_lines_mismatch_rejected(self):
        # mode=coins：lines 全 7，但 coin_lines 全 0（三字→6）→ 第 1 爻即不一致。
        bad1 = {
            "mode": "coins",
            "coin_lines": [[0, 0, 0] for _ in range(6)],
            "lines": [7] * 6,
            "time": vec_time(V1),
        }
        r1 = self.fail(bad1, "INCONSISTENT_INPUT")
        self.assertIn("不一致", r1["error"])
        self.assertIn("第 1 爻", r1["error"])
        self.assertIn("lines=7", r1["error"])
        self.assertIn("coin_lines 推得 6", r1["error"])

        # mode=manual：前 5 行与 lines 一致，只改最后一行为三字（6）→ 第 6 爻不一致。
        coin_lines = vec_coin_lines(V1)
        self.assertIsInstance(coin_lines[-1], list)
        coin_lines[-1] = [0, 0, 0]
        bad2 = {
            "mode": "manual",
            "lines": list(V1["values"]),
            "coin_lines": coin_lines,
            "time": vec_time(V1),
        }
        r2 = self.fail(bad2, "INCONSISTENT_INPUT")
        self.assertIn("第 6 爻", r2["error"])
        self.assertIn("coin_lines 推得 6", r2["error"])

    def test_invalid_lines_rejected(self):
        base = {"mode": "manual", "time": vec_time(V1)}
        cases = [
            ("缺少 lines", OMIT, "必须提供 lines"),
            ("lines=null", None, "必须提供 lines"),
            ("lines 长度 5", [7, 7, 7, 7, 7], "长度必须恰好为 6"),
            ("lines 长度 7", [7, 7, 7, 7, 7, 7, 7], "长度必须恰好为 6"),
            ("lines 非数组", "777777", "必须是数组"),
            ("lines 值为 0", [7, 7, 7, 7, 7, 0], "lines[5]"),
            ("lines 值为 5", [7, 7, 7, 7, 7, 5], "lines[5]"),
            ("lines 值为 10", [7, 7, 7, 7, 7, 10], "lines[5]"),
            ("lines 值为字符串 '7'", [7, 7, 7, 7, 7, "7"], "lines[5]"),
            ("lines 值为小数 7.5", [7, 7, 7, 7, 7, 7.5], "lines[5]"),
            ("lines 值为布尔 true", [7, 7, 7, 7, 7, True], "lines[5]"),
            ("lines 值为 null", [7, 7, 7, 7, 7, None], "lines[5]"),
        ]
        for label, lines, needle in cases:
            with self.subTest(case=label):
                payload = copy.deepcopy(base)
                if lines is not OMIT:
                    payload["lines"] = copy.deepcopy(lines)
                res = self.fail(payload, "INVALID_INPUT")
                self.assertIn(needle, res["error"], f"错误消息应指出 {needle}")
                self.assertIn("lines", res["error"])

    def test_invalid_coin_lines_rejected(self):
        rows = [[1, 0, 0] for _ in range(6)]
        cases = [
            ("缺少 coin_lines", OMIT, "必须提供 coin_lines"),
            ("coin_lines=null", None, "必须提供 coin_lines"),
            ("行数 5", rows[:5], "长度必须恰好为 6"),
            ("行数 7", rows + [rows[0]], "长度必须恰好为 6"),
            ("行不是数组", [1] + rows[1:], "必须是长度 3 的数组"),
            ("行长度 2", [[1, 0]] + rows[1:], "必须恰好有 3 枚"),
            ("行长度 4", [[1, 0, 0, 1]] + rows[1:], "必须恰好有 3 枚"),
            ("值为 -1", [[-1, 0, 0]] + rows[1:], "coin_lines[0][0]"),
            ("值为 2", [[2, 0, 0]] + rows[1:], "coin_lines[0][0]"),
            ("值为 0.5", [[0.5, 0, 0]] + rows[1:], "coin_lines[0][0]"),
            ("值为字符串 '0'", [["0", 0, 0]] + rows[1:], "不接受"),
            ("值为字符串 '背'", [["背", 0, 0]] + rows[1:], "不接受"),
            ("值为字符串 '正'", [["正", 0, 0]] + rows[1:], "不接受"),
            ("值为布尔 true", [[True, 0, 0]] + rows[1:], "coin_lines[0][0]"),
            ("值为 null", [[None, 0, 0]] + rows[1:], "coin_lines[0][0]"),
            ("值为数组", [[[1], 0, 0]] + rows[1:], "coin_lines[0][0]"),
        ]
        for label, coins, needle in cases:
            with self.subTest(case=label):
                payload = {"mode": "coins", "time": vec_time(V1)}
                if coins is not OMIT:
                    payload["coin_lines"] = copy.deepcopy(coins)
                res = self.fail(payload, "INVALID_INPUT")
                self.assertIn(needle, res["error"], f"错误消息应指出 {needle}")
                self.assertIn("coin_lines", res["error"])

    def test_mode_requires_its_own_field(self):
        manual_only_coins = {
            "mode": "manual",
            "coin_lines": vec_coin_lines(V1),
            "time": vec_time(V1),
        }
        r1 = self.fail(manual_only_coins, "INVALID_INPUT")
        self.assertIn("mode=\"manual\"", r1["error"])
        self.assertIn("必须提供 lines", r1["error"])

        coins_only_lines = {"mode": "coins", "lines": [7] * 6, "time": vec_time(V1)}
        r2 = self.fail(coins_only_lines, "INVALID_INPUT")
        self.assertIn("mode=\"coins\"", r2["error"])
        self.assertIn("必须提供 coin_lines", r2["error"])

    def test_invalid_mode_rejected(self):
        base = {
            "lines": [7] * 6,
            "coin_lines": vec_coin_lines(V1),
            "time": vec_time(V1),
        }
        cases = [
            ("缺少 mode", OMIT),
            ("mode='random'", "random"),
            ("mode=null", None),
            ("mode=123", 123),
            ("mode='Manual'（大小写不匹配）", "Manual"),
        ]
        for label, mode in cases:
            with self.subTest(case=label):
                payload = copy.deepcopy(base)
                if mode is not OMIT:
                    payload["mode"] = mode
                res = self.fail(payload, "INVALID_INPUT")
                self.assertIn("mode", res["error"])
                self.assertIn("manual", res["error"])

    def test_coins_alias_and_text_coins_rejected(self):
        alias1 = {
            "mode": "coins",
            "coins": [["背", "字", "字"] for _ in range(6)],
            "time": vec_time(V1),
        }
        r1 = self.fail(alias1, "INVALID_INPUT")
        self.assertIn("不接受 coins 字段", r1["error"])
        self.assertIn("coin_lines", r1["error"])

        alias2 = {
            "mode": "coins",
            "coins": [[1, 0, 0] for _ in range(6)],
            "coin_lines": [[1, 0, 0] for _ in range(6)],
            "time": vec_time(V1),
        }
        r2 = self.fail(alias2, "INVALID_INPUT")
        self.assertIn("不接受 coins 字段", r2["error"])


# ---------------------------------------------------------------------------
# 4) 历法边界：子初换日 23:00、月支按精确节令
# ---------------------------------------------------------------------------

@skip_without_vendor
class CalendarBoundaryTests(LiuyaoTestCase):
    def test_zichu_day_switch_2259_vs_2300(self):
        cases = [
            # (年, 月, 日, 时, 分, 期望日柱, 是否应有 23 点子初换日 warning)
            (2026, 12, 27, 22, 59, "乙亥", False),
            (2026, 12, 27, 23, 0, "丙子", True),
            (2026, 12, 27, 23, 59, "丙子", True),
            (2026, 12, 28, 0, 0, "丙子", False),
            (2026, 12, 28, 3, 0, "丙子", False),
            (2026, 12, 27, 3, 0, "乙亥", False),
        ]
        for (y, mo, d, h, mi, expected_day, expect_warn) in cases:
            with self.subTest(time=f"{y}-{mo:02d}-{d:02d} {h:02d}:{mi:02d}"):
                res = self.static(y, mo, d, h, mi)
                cal = res["board"]["calendar"]
                chart = res["board"]["chart"]
                self.assertEqual(cal["calendarInput"], T(y, mo, d, h, mi))
                self.assertEqual(cal["dayGanzhi"], expected_day)
                self.assertEqual(cal["dayGanzhi"], chart["meta"]["dayGanzhi"])
                self.assertEqual(cal["dayGanzhi"], res["meta"]["dayGanzhi"])
                self.assertEqual(cal["ziRule"], ZI_RULE)
                self.assertEqual(cal["ziSect"], 1)
                self.assertEqual(res["meta"]["ziRule"], ZI_RULE)
                self.assertEqual(res["board"]["time"], T(y, mo, d, h, mi))
                # 2026-12-27/28 在 大雪 之后、小寒 之前：月支应为 子，不受 23:00 换日影响。
                self.assertEqual(cal["monthBranch"], "子")
                self.assertEqual(cal["monthGanzhi"], "庚子")
                self.assertEqual(chart["meta"]["monthBranch"], "子")
                has_zichu_warning = any("子初换日" in w for w in res["warnings"])
                self.assertEqual(has_zichu_warning, expect_warn, f"warnings={res['warnings']}")
                if expect_warn:
                    joined = "\n".join(res["warnings"])
                    self.assertIn("丙子", joined)
                    self.assertIn("23:00–23:59", joined)

        day_2259 = self.static(2026, 12, 27, 22, 59)["board"]["calendar"]["dayGanzhi"]
        day_2300 = self.static(2026, 12, 27, 23, 0)["board"]["calendar"]["dayGanzhi"]
        self.assertNotEqual(day_2259, day_2300, "子初换日必须在 23:00 发生")
        self.assertEqual(day_2259, "乙亥")
        self.assertEqual(day_2300, "丙子")
        self.assertEqual(day_2259, self.static(2026, 12, 27, 3, 0)["board"]["calendar"]["dayGanzhi"])
        self.assertEqual(day_2300, self.static(2026, 12, 28, 0, 0)["board"]["calendar"]["dayGanzhi"])

    def test_zichu_switch_changes_liushen_and_day_flags(self):
        before = self.static(2026, 12, 27, 22, 59)
        after = self.static(2026, 12, 27, 23, 0)
        l1_before = before["board"]["chart"]["primary"]["lines"][0]
        l1_after = after["board"]["chart"]["primary"]["lines"][0]
        # 日干 乙→丙：六神从 青龙 起 → 朱雀 起；这是日柱（子初换日）真正参与排盘的可观察证据。
        self.assertEqual(before["board"]["chart"]["meta"]["dayStem"], "乙")
        self.assertEqual(after["board"]["chart"]["meta"]["dayStem"], "丙")
        self.assertEqual(before["board"]["chart"]["meta"]["dayBranch"], "亥")
        self.assertEqual(after["board"]["chart"]["meta"]["dayBranch"], "子")
        self.assertEqual(l1_before["liushen"], "青龙")
        self.assertEqual(l1_after["liushen"], "朱雀")
        # 日辰 亥 → 子：初爻 甲子 的日辰值标记随之变化。
        self.assertFalse(l1_before["flags"]["dayValue"])
        self.assertTrue(l1_after["flags"]["dayValue"])
        self.assertEqual(before["board"]["chart"]["meta"]["xunKong"], ["申", "酉"])
        self.assertEqual(after["board"]["chart"]["meta"]["xunKong"], ["申", "酉"])
        self.assertEqual(
            [l["liushen"] for l in after["board"]["chart"]["primary"]["lines"]],
            ["朱雀", "勾陈", "腾蛇", "白虎", "玄武", "青龙"],
        )

    def test_lichun_month_boundary_minute_2026_02_04(self):
        # 立春 2026-02-04 04:02:08；输入按 HH:MM:00 处理，所以 04:02 仍在 丑月，04:03 已进 寅月。
        before = self.static(2026, 2, 4, 4, 2)
        after = self.static(2026, 2, 4, 4, 3)
        cb, ca = before["board"]["calendar"], after["board"]["calendar"]
        self.assertEqual(cb["monthGanzhi"], "己丑")
        self.assertEqual(cb["monthBranch"], "丑")
        self.assertEqual(ca["monthGanzhi"], "庚寅")
        self.assertEqual(ca["monthBranch"], "寅")
        self.assertEqual(before["board"]["chart"]["meta"]["monthElement"], "土")
        self.assertEqual(after["board"]["chart"]["meta"]["monthElement"], "木")
        # 年柱也按立春换：04:02 仍乙巳年，04:03 已是丙午年。
        self.assertEqual(cb["yearGanzhi"], "乙巳")
        self.assertEqual(ca["yearGanzhi"], "丙午")
        self.assertEqual(cb["solarTerm"]["name"], "大寒")
        self.assertEqual(cb["nextSolarTerm"]["name"], "立春")
        self.assertEqual(cb["nextSolarTerm"]["time"], "2026-02-04 04:02:08")
        self.assertEqual(ca["solarTerm"]["name"], "立春")
        self.assertEqual(ca["nextSolarTerm"]["name"], "雨水")
        wb, wa = "\n".join(before["warnings"]), "\n".join(after["warnings"])
        self.assertIn("交节边界", wb)
        self.assertIn("立春", wb)
        self.assertIn("尚未交节", wb)
        self.assertIn("丑", wb)
        self.assertIn("交节边界", wa)
        self.assertIn("立春", wa)
        self.assertIn("交节已过", wa)
        self.assertIn("寅", wa)
        self.assertEqual(before["board"]["calendar"]["dayGanzhi"], after["board"]["calendar"]["dayGanzhi"])

    def test_daxue_month_boundary_minute_2026_12_07(self):
        # 大雪 2026-12-07 10:52:32；10:52 → 亥月，10:53 → 子月。
        before = self.static(2026, 12, 7, 10, 52)
        after = self.static(2026, 12, 7, 10, 53)
        cb, ca = before["board"]["calendar"], after["board"]["calendar"]
        self.assertEqual(cb["monthGanzhi"], "己亥")
        self.assertEqual(cb["monthBranch"], "亥")
        self.assertEqual(ca["monthGanzhi"], "庚子")
        self.assertEqual(ca["monthBranch"], "子")
        self.assertEqual(cb["solarTerm"]["name"], "小雪")
        self.assertEqual(cb["nextSolarTerm"]["name"], "大雪")
        self.assertEqual(cb["nextSolarTerm"]["time"], "2026-12-07 10:52:32")
        self.assertEqual(ca["solarTerm"]["name"], "大雪")
        self.assertEqual(ca["nextSolarTerm"]["name"], "冬至")
        self.assertIn("尚未交节", "\n".join(before["warnings"]))
        self.assertIn("大雪", "\n".join(before["warnings"]))
        self.assertIn("交节已过", "\n".join(after["warnings"]))
        self.assertIn("大雪", "\n".join(after["warnings"]))
        self.assertEqual(before["board"]["calendar"]["dayGanzhi"], "乙卯")
        self.assertEqual(after["board"]["calendar"]["dayGanzhi"], "乙卯")
        self.assertNotEqual(cb["monthGanzhi"], ca["monthGanzhi"])

    def test_jingzhe_month_boundary_minute_2026_03_05(self):
        # 惊蛰 2026-03-05 21:59:00；21:58 → 寅月，21:59 → 卯月。
        before = self.static(2026, 3, 5, 21, 58)
        after = self.static(2026, 3, 5, 21, 59)
        cb, ca = before["board"]["calendar"], after["board"]["calendar"]
        self.assertEqual(cb["monthGanzhi"], "庚寅")
        self.assertEqual(cb["monthBranch"], "寅")
        self.assertEqual(ca["monthGanzhi"], "辛卯")
        self.assertEqual(ca["monthBranch"], "卯")
        self.assertEqual(cb["nextSolarTerm"]["name"], "惊蛰")
        self.assertEqual(cb["nextSolarTerm"]["time"], "2026-03-05 21:59:00")
        self.assertEqual(ca["solarTerm"]["name"], "惊蛰")
        self.assertIn("惊蛰", "\n".join(before["warnings"]))
        self.assertIn("惊蛰", "\n".join(after["warnings"]))
        self.assertEqual(cb["dayGanzhi"], "戊寅")
        self.assertEqual(ca["dayGanzhi"], "戊寅")

    def test_supported_year_extremes(self):
        # 支持下限 1900-01-01（含跨日 23:30）与上限 2100-12-31 23:30。
        cases = [
            (1900, 1, 1, 0, 0, "己亥", "丙子", "甲戌", False),
            (1900, 1, 1, 23, 30, "己亥", "丙子", "乙亥", True),
            (2100, 12, 31, 23, 30, "庚申", "戊子", "戊申", True),
        ]
        for (y, mo, d, h, mi, year_gz, month_gz, day_gz, expect_warn) in cases:
            with self.subTest(year=y):
                res = self.static(y, mo, d, h, mi)
                cal = res["board"]["calendar"]
                self.assertEqual(cal["yearGanzhi"], year_gz)
                self.assertEqual(cal["monthGanzhi"], month_gz)
                self.assertEqual(cal["dayGanzhi"], day_gz)
                self.assertEqual(cal["monthBranch"], month_gz[-1])
                self.assertEqual(res["meta"]["supported_years"], [1900, 2100])
                self.assertEqual(cal["calendarInput"]["year"], y)
                self.assertEqual(any("子初换日" in w for w in res["warnings"]), expect_warn)

        # 1899 / 2101 拒绝（只在 1900–2100 受支持）。
        for bad_year in (1899, 2101):
            with self.subTest(bad_year=bad_year):
                res = self.fail(
                    {"mode": "manual", "lines": [7] * 6, "time": T(bad_year, 1, 1, 12, 0)},
                    "OUT_OF_RANGE",
                )
                self.assertIn("1900", res["error"])
                self.assertIn("2100", res["error"])

    def test_default_time_uses_shanghai_now(self):
        before = dt.datetime.now(_TZ8)
        res = self.ok({"mode": "manual", "lines": [7] * 6})
        after = dt.datetime.now(_TZ8)
        t = res["board"]["time"]
        self.assertEqual(set(t.keys()), {"year", "month", "day", "hour", "minute"})
        moment = dt.datetime(t["year"], t["month"], t["day"], t["hour"], t["minute"], tzinfo=_TZ8)
        self.assertGreaterEqual(moment, before.replace(second=0, microsecond=0) - dt.timedelta(minutes=1))
        self.assertLessEqual(moment, after + dt.timedelta(minutes=1))
        self.assertEqual(res["board"]["calendar"]["calendarInput"], t)
        self.assertEqual(res["meta"]["calendarInput"], t)
        self.assertEqual(res["meta"]["time_source"], "server_now_asia_shanghai")
        self.assertIs(res["meta"]["deterministic"], False)
        self.assertEqual(res["board"]["calendar"]["timeSource"], "server_now_asia_shanghai")
        self.assertIn("未提供 time", res["warnings"][0])
        self.assertIn("Asia/Shanghai", res["warnings"][0])
        self.assertEqual(res["board"]["chart"]["meta"]["dayGanzhi"], res["board"]["calendar"]["dayGanzhi"])
        self.assertEqual(res["board"]["chart"]["meta"]["monthBranch"], res["board"]["calendar"]["monthBranch"])
        self.assertIsNone(res["board"]["seed"])
        self.assertEqual(res["board"]["question"], "")

    def test_timezone_field_tolerated_but_non_utc8_rejected(self):
        v = V1
        base = {"mode": "manual", "lines": list(v["values"]), "time": vec_time(v)}
        r0 = self.ok(base)
        r_sh = self.ok({**base, "time": {**vec_time(v), "timezone": "Asia/Shanghai"}})
        r_utc8 = self.ok({**base, "time": {**vec_time(v), "timezone": "UTC+8"}})
        self.assertEqual(r_sh["board"]["chart"], r0["board"]["chart"])
        self.assertEqual(r_utc8["board"]["chart"], r0["board"]["chart"])
        self.assertEqual(r_sh["board"]["calendar"]["timezone"], "Asia/Shanghai")
        self.assertEqual(r_sh["meta"]["timezone"], "Asia/Shanghai")
        bad = {**base, "time": {**vec_time(v), "timezone": "America/New_York"}}
        rbad = self.fail(bad, "UNSUPPORTED_TIMEZONE")
        self.assertIn("timezone", rbad["error"])
        self.assertIn("Asia/Shanghai", rbad["error"])


# ---------------------------------------------------------------------------
# 5) analysis 文案语义与红线：只来自 signals/summary，无概率/分数/录用预测
# ---------------------------------------------------------------------------

@skip_without_vendor
class AnalysisSemanticsTests(LiuyaoTestCase):
    def test_analysis_shape_and_disclaimer_v4(self):
        res = self.ok(vec_payload(V4))
        a = res["board"]["analysis"]
        self.assertEqual(
            set(a.keys()),
            {"engine", "version", "disclaimer", "fixedUseSpirits", "useSpirits", "signals", "summary"},
        )
        self.assertEqual(a["engine"], "liuyao-job-heuristic")
        self.assertIsInstance(a["version"], str)
        self.assertIn("非概率", a["disclaimer"])
        self.assertIn("非录用预测", a["disclaimer"])
        self.assertIn("不构成任何单一吉凶结论", a["disclaimer"])
        self.assertIn("不等于没机会", a["disclaimer"])
        fixed = a["fixedUseSpirits"]
        self.assertEqual(set(fixed.keys()), {"official", "parent", "self", "other"})
        self.assertEqual(fixed["official"], {"liuqin": "官鬼", "meaning": "职位/录取/岗位"})
        self.assertEqual(fixed["parent"], {"liuqin": "父母", "meaning": "文书/表现/通知"})
        self.assertEqual(fixed["self"], {"liuqin": "世爻", "meaning": "自己"})
        self.assertEqual(fixed["other"], {"liuqin": "应爻", "meaning": "对方/招聘方"})
        self.assertEqual(set(a["useSpirits"].keys()), {"official", "parent", "self", "other"})
        self.assertIn("启发式无概率", res["rule_tags"])
        # 这是启发式默认免责声明，不冒充 AI 生成。
        self.assertNotIn("ai", " ".join(a.keys()).lower())
        self.assertEqual(res["meta"]["random_in_engine"], False)

    def test_all_six_vectors_tone_counts_and_spirits_consistent(self):
        for v in VECTOR_LIST:
            with self.subTest(vector=v["id"]):
                res = self.ok(vec_payload(v))
                chart = res["board"]["chart"]
                primary = chart["primary"]
                a = res["board"]["analysis"]
                signals = a["signals"]
                summary = a["summary"]
                use = a["useSpirits"]

                self.assertGreater(len(signals), 0, f"{v['id']} 应有启发式信号")
                ids = [s["id"] for s in signals]
                self.assertEqual(len(ids), len(set(ids)), "signal.id 不应重复")
                for s in signals:
                    self.assertEqual(set(s.keys()), {"id", "domain", "tone", "label", "detail", "positions"})
                    self.assertIn(s["tone"], TONES)
                    self.assertTrue(isinstance(s["label"], str) and s["label"].strip())
                    self.assertTrue(isinstance(s["detail"], str) and s["detail"].strip())
                    self.assertIsInstance(s["positions"], list)
                    self.assertTrue(all(isinstance(p, int) and 1 <= p <= 6 for p in s["positions"]))
                    self.assertEqual(s["positions"], sorted(set(s["positions"])), "positions 应为升序去重")
                    self.assertTrue(s["id"].strip() and s["domain"].strip())

                self.assertEqual(set(summary.keys()), {
                    "toneCounts", "favorableLabels", "cautionLabels", "neutralLabels", "infoLabels", "note",
                })
                self.assertEqual(set(summary["toneCounts"].keys()), set(TONES))
                for tone in TONES:
                    expected_labels = [s["label"] for s in signals if s["tone"] == tone]
                    self.assertEqual(summary[tone + "Labels"], expected_labels, f"{v['id']} {tone}Labels")
                    self.assertEqual(summary["toneCounts"][tone], len(expected_labels), f"{v['id']} {tone}Count")
                self.assertEqual(sum(summary["toneCounts"].values()), len(signals))
                self.assertIn("不是分数", summary["note"])
                self.assertIn("概率", summary["note"])
                self.assertIn("不存在", summary["note"])

                # 用神位置/世应必须从 chart 的机械字段推出，不能手写。
                for kind in ("official", "parent"):
                    spirit = use[kind]
                    self.assertEqual(spirit["liuqin"], "官鬼" if kind == "official" else "父母")
                    self.assertEqual(spirit["meaning"], "职位/录取/岗位" if kind == "official" else "文书/表现/通知")
                    line_positions = [l["position"] for l in primary["lines"] if l["liuqin"] == spirit["liuqin"]]
                    hidden_positions = [h["position"] for h in primary["hidden"] if h["liuqin"] == spirit["liuqin"]]
                    self.assertEqual(spirit["positions"], line_positions, f"{v['id']} {kind}.positions")
                    self.assertEqual(spirit["present"], bool(line_positions))
                    self.assertEqual(spirit["hiddenPositions"], hidden_positions, f"{v['id']} {kind}.hiddenPositions")
                self.assertEqual(use["self"]["position"], primary["shi"])
                self.assertEqual(use["self"]["ganzhi"], primary["lines"][primary["shi"] - 1]["ganzhi"])
                self.assertEqual(use["self"]["liuqin"], primary["lines"][primary["shi"] - 1]["liuqin"])
                self.assertEqual(use["self"]["meaning"], "自己")
                self.assertEqual(use["other"]["position"], primary["ying"])
                self.assertEqual(use["other"]["ganzhi"], primary["lines"][primary["ying"] - 1]["ganzhi"])
                self.assertEqual(use["other"]["liuqin"], primary["lines"][primary["ying"] - 1]["liuqin"])
                self.assertEqual(use["other"]["meaning"], "对方/招聘方")

    def test_v4_official_absent_hidden_qi_signal(self):
        res = self.ok(vec_payload(V4))
        chart = res["board"]["chart"]
        primary = chart["primary"]
        a = res["board"]["analysis"]
        self.assertEqual(primary["name"], "火水未济")
        self.assertEqual([l["liuqin"] for l in primary["lines"]].count("官鬼"), 0, "V4 本卦不应有官鬼明现")
        official_hidden = [h for h in primary["hidden"] if h["liuqin"] == "官鬼"]
        self.assertEqual(len(official_hidden), 1)
        h = official_hidden[0]
        self.assertEqual((h["position"], h["ganzhi"], h["wuxing"]), (3, "己亥", "水"))
        self.assertEqual(h["relationLabel"], "伏克飞")
        self.assertEqual(h["under"]["liuqin"], "兄弟")
        self.assertEqual(h["under"]["ganzhi"], "戊午")
        official = a["useSpirits"]["official"]
        self.assertIs(official["present"], False)
        self.assertEqual(official["positions"], [])
        self.assertEqual(official["hiddenPositions"], [3])
        sig = [s for s in a["signals"] if s["id"] == "official-hidden"]
        self.assertEqual(len(sig), 1)
        self.assertEqual(sig[0]["tone"], "caution")
        self.assertEqual(sig[0]["label"], "官鬼不上卦（伏神）")
        self.assertEqual(sig[0]["positions"], [3])
        self.assertIn("伏藏不等于没机会", sig[0]["detail"])
        self.assertIn("官鬼不上卦（伏神）", a["summary"]["cautionLabels"])
        self.assertEqual(a["summary"]["toneCounts"]["caution"], len(a["summary"]["cautionLabels"]))
        # 静卦无动爻，所有动爻类信号不应出现。
        self.assertEqual(primary["movingPositions"], [])
        self.assertIsNone(chart["changed"])

    def test_hidden_spirits_v3_v5_v6(self):
        expected = {
            "V3": [("妻财", 3, "戊午", "火", "坎为水", "飞来克伏")],
            "V5": [("妻财", 2, "甲寅", "木", "乾为天", "飞来生伏")],
            "V6": [("子孙", 1, "甲子", "水", "乾为天", "飞来克伏")],
        }
        for vid, expected_rows in expected.items():
            with self.subTest(vector=vid):
                v = VECTORS_BY_ID[vid]
                res = self.ok(vec_payload(v))
                primary = res["board"]["chart"]["primary"]
                self.assertEqual(primary["hidden"], v["expected"]["primary"]["hidden"])
                got = [
                    (h["liuqin"], h["position"], h["ganzhi"], h["wuxing"], h["pureHexagram"], h["relationLabel"])
                    for h in primary["hidden"]
                ]
                self.assertEqual(got, expected_rows)
                for h in primary["hidden"]:
                    self.assertIn("under", h)
                    self.assertEqual(h["under"]["position"], h["position"])
                    self.assertNotEqual(h["under"]["liuqin"], h["liuqin"])
                    self.assertEqual(h["ganzhi"], h["gan"] + h["zhi"])
                # 伏神不是明爻：同一六亲不应同时出现在本卦明爻里（本测试的三个伏神都如此）。
                visible_liuqins = {l["liuqin"] for l in primary["lines"]}
                for h in primary["hidden"]:
                    self.assertNotIn(h["liuqin"], visible_liuqins, f"{vid} {h['liuqin']} 伏神不应明现")

    def test_v5_changed_uses_primary_palace_and_huitou_ke(self):
        # 变卦六亲仍按本卦宫（乾金），不是变卦宫（离火）；动爻回头生克另列。
        res = self.ok(vec_payload(V5))
        chart = res["board"]["chart"]
        primary, changed = chart["primary"], chart["changed"]
        self.assertEqual(primary["name"], "天风姤")
        self.assertEqual(changed["name"], "天水讼")
        self.assertEqual(primary["palace"], "乾")
        self.assertEqual(changed["palace"], "离")
        self.assertEqual(changed["stage"], "游魂")
        self.assertEqual(changed["liuqinBasisPalace"], "乾", "变卦六亲以本卦宫五行为我")
        self.assertEqual(primary["shi"], 1)
        self.assertEqual(primary["ying"], 4)
        self.assertEqual(changed["shi"], 4)
        self.assertEqual(changed["ying"], 1)
        self.assertEqual(chart["meta"]["movingPositions"], [3])
        line3 = primary["lines"][2]
        self.assertEqual((line3["value"], line3["moving"], line3["liushen"]), (9, True, "勾陈"))
        self.assertEqual(line3["change"]["liuqin"], "官鬼")
        self.assertEqual(line3["change"]["relationLabel"], "回头克")
        self.assertEqual(changed["lines"][2]["fromMoving"], True)
        self.assertEqual(changed["lines"][2]["liuqin"], "官鬼")
        self.assertEqual(changed["lines"][0]["liuqin"], "妻财")
        self.assertTrue(changed["note"])
        # 本卦/变卦世应位置来自八宫世应表，不随六亲重新算。
        self.assertEqual([l["shiYing"] for l in changed["lines"]], [None, None, None, "世", None, "应"])
        self.assertEqual([l["shiYing"] for l in primary["lines"]], ["世", None, None, "应", None, None])

    def test_change_signal_labels_do_not_duplicate_hua(self):
        # 回归：vendor 的 addChangeSignal 用 `${subject}化${relationLabel}` 拼 label，
        # 而「化泄/化耗/化进神/化退神/化比和」的 relationLabel 自身以「化」开头，
        # 原样拼出会出现「世爻化化泄」「官鬼化化进神」等叠字。引擎只做展示层去重，
        # 不改 vendor 文件/规则/判断；label、summary.*Labels 必须同步为单个「化」。
        # 期望按 vendor 的信号发射顺序：世爻 → 官鬼 → 父母 → 应爻。
        cases = [
            ([6, 7, 8, 9, 7, 8], ["世爻化泄", "应爻化回头生"]),
            ([6, 6, 6, 6, 9, 7], ["世爻化泄", "官鬼化泄"]),
            ([6, 6, 6, 7, 7, 9], ["父母化退神", "应爻化退神"]),
            ([6, 6, 6, 7, 6, 8], ["官鬼化进神"]),
            ([6, 6, 6, 6, 7, 6], ["世爻化耗"]),
            ([7, 6, 6, 6, 7, 6], ["世爻化比和（同支）"]),
            ([6, 6, 6, 6, 6, 7], ["父母化耗"]),
            ([6, 6, 6, 7, 6, 6], ["官鬼化比和（同支）"]),
        ]
        subjects = ("世爻", "官鬼", "父母", "应爻")
        for lines, expected in cases:
            with self.subTest(lines=lines):
                res = self.ok({"mode": "manual", "lines": lines, "time": T(2026, 8, 15, 12, 0)})
                analysis = res["board"]["analysis"]
                signals = analysis["signals"]
                got = [
                    s["label"]
                    for s in signals
                    if s["label"].startswith(subjects) and "化" in s["label"]
                ]
                self.assertEqual(got, expected)
                self.assertNotIn("化化", json.dumps(analysis, ensure_ascii=False))
                for tone in TONES:
                    expected_labels = [s["label"] for s in signals if s["tone"] == tone]
                    self.assertEqual(analysis["summary"][tone + "Labels"], expected_labels)
                    self.assertEqual(analysis["summary"]["toneCounts"][tone], len(expected_labels))

        # 典型样例：世爻动化泄 + 应爻动化回头生；detail 原本就只写一次 relationLabel，保持不变。
        res = self.ok({"mode": "manual", "lines": [6, 7, 8, 9, 7, 8], "time": T(2026, 8, 15, 12, 0)})
        a = res["board"]["analysis"]
        by_id = {s["id"]: s for s in a["signals"]}
        self.assertEqual(by_id["shi-change-1"]["label"], "世爻化泄")
        self.assertEqual(by_id["shi-change-1"]["tone"], "neutral")
        self.assertIn("· 化泄：", by_id["shi-change-1"]["detail"])
        self.assertNotIn("化化", by_id["shi-change-1"]["detail"])
        self.assertEqual(by_id["ying-change-4"]["label"], "应爻化回头生")
        self.assertEqual(by_id["ying-change-4"]["tone"], "favorable")
        self.assertIn("世爻化泄", a["summary"]["neutralLabels"])
        self.assertNotIn("世爻化化泄", a["summary"]["neutralLabels"])

    def test_no_probability_score_or_guarantee_language(self):
        forbidden_phrases = [
            "通过率", "胜率", "成功率", "录用率", "录取率", "稳录", "包过", "百分百", "百分制",
            "必定", "必然", "铁定", "保录", "保过", "一定录用", "一定能", "肯定能", "稳拿",
            "保证录用", "保证通过", "录用概率", "上岸概率", "概率为", "概率是", "概率高", "概率低",
        ]
        disclaimer_only_words = ("概率", "预测", "吉凶", "结论", "分数")
        for v in VECTOR_LIST:
            with self.subTest(vector=v["id"]):
                res = self.ok(vec_payload(v))
                analysis = res["board"]["analysis"]
                analysis_text = json.dumps(analysis, ensure_ascii=False)
                # 正向概率/保证词在 analysis 任何位置（含 disclaimer）都不应出现。
                for phrase in forbidden_phrases:
                    self.assertNotIn(phrase, analysis_text, f"{v['id']} analysis 含禁用词「{phrase}」")
                # 命中权重词/分数词只应存在于 disclaimer 与 summary.note 的否定句里，不应进入任何信号或标签。
                signal_text = json.dumps(analysis["signals"], ensure_ascii=False)
                labels_text = json.dumps(
                    {k: val for k, val in analysis["summary"].items() if k.endswith("Labels")},
                    ensure_ascii=False,
                )
                machine_text = signal_text + "\n" + labels_text
                for word in disclaimer_only_words:
                    self.assertNotIn(word, machine_text, f"{v['id']} 信号/标签不应含「{word}」")
                # 全结果不能有百分号（排除用户 question；这些向量都没有 question）。
                full_text = json.dumps(res, ensure_ascii=False)
                self.assertNotIn("%", full_text)
                self.assertNotIn("％", full_text)
                # 不存在分数/概率/裁决类字段。
                banned_keys = sorted(k for k in set(_iter_keys(res)) if k in BANNED_SCORE_KEYS)
                self.assertEqual(banned_keys, [], f"{v['id']} 出现疑似分数/概率字段：{banned_keys}")
                # 必须有显式否定声明（保留研究模块 disclaimer）。
                self.assertIn("非概率", analysis["disclaimer"])
                self.assertIn("非录用预测", analysis["disclaimer"])
                self.assertIn("不是分数", analysis["summary"]["note"])

    def test_seed_does_not_affect_chart_or_leak(self):
        v = V5
        base = {
            "mode": "manual", "lines": list(v["values"]), "time": vec_time(v),
            "question": "seed 不应影响排盘",
        }
        r_none = self.ok(base)
        seed_a, seed_b = "SEED-AAA-0123456789-不参与排盘", "SEED-BBB-9876543210-不参与排盘"
        r_a = self.ok({**base, "seed": seed_a})
        r_b = self.ok({**base, "seed": seed_b})
        self.assertEqual(r_a["board"]["chart"], r_none["board"]["chart"])
        self.assertEqual(r_a["board"]["analysis"], r_none["board"]["analysis"])
        self.assertEqual(r_b["board"]["chart"], r_none["board"]["chart"])
        self.assertEqual(r_b["board"]["analysis"], r_none["board"]["analysis"])
        self.assertEqual(r_a["rule_tags"], r_none["rule_tags"])
        self.assertEqual(r_a["warnings"], r_none["warnings"])
        self.assertIsNone(r_none["board"]["seed"])
        self.assertEqual(r_a["board"]["seed"], seed_a)
        self.assertEqual(r_b["board"]["seed"], seed_b)
        self.assertIs(r_none["meta"]["seed_provided"], False)
        self.assertIs(r_a["meta"]["seed_provided"], True)
        for seed, res in ((seed_a, r_a), (seed_b, r_b)):
            self.assertNotIn(seed, json.dumps(res["board"]["chart"], ensure_ascii=False), "seed 不应进入 chart")
            self.assertNotIn(seed, json.dumps(res["board"]["analysis"], ensure_ascii=False), "seed 不应进入 analysis")
            self.assertNotIn(seed, json.dumps(res["rule_tags"], ensure_ascii=False))
            self.assertNotIn(seed, json.dumps(res["meta"], ensure_ascii=False), "seed 值不应进入 meta")

    def test_question_echoed_and_never_affects_analysis(self):
        v = V4
        base = {"mode": "manual", "lines": list(v["values"]), "time": vec_time(v)}
        q_text = "这次面试通过率会是 99% 吗？我的概率高不高？"
        r_q = self.ok({**base, "question": q_text})
        r_other = self.ok({**base, "question": "另一个完全不同的提问"})
        r_none = self.ok(base)
        for r in (r_q, r_other, r_none):
            self.assertEqual(r["board"]["chart"], r_none["board"]["chart"])
            self.assertEqual(r["board"]["analysis"], r_none["board"]["analysis"])
            self.assertEqual(r["rule_tags"], r_none["rule_tags"])
            self.assertEqual(r["warnings"], r_none["warnings"])
        self.assertEqual(r_q["board"]["question"], q_text, "question 应原样回显，不裁剪")
        self.assertEqual(r_none["board"]["question"], "")
        self.assertIs(r_q["meta"]["question_provided"], True)
        self.assertIs(r_other["meta"]["question_provided"], True)
        self.assertIs(r_none["meta"]["question_provided"], False)
        # 用户问题里的「通过率/99%」不得进入 analysis / rule_tags（AI 文案仍只来自 signals）。
        analysis_text = json.dumps(r_q["board"]["analysis"], ensure_ascii=False)
        self.assertNotIn(q_text, analysis_text)
        self.assertNotIn("通过率", analysis_text)
        self.assertNotIn("99%", analysis_text)
        self.assertNotIn("概率", "".join(s["label"] + s["detail"] for s in r_q["board"]["analysis"]["signals"]))

    def test_question_and_seed_null_treated_as_absent(self):
        v = V4
        res = self.ok({
            "mode": "manual", "lines": list(v["values"]), "time": vec_time(v),
            "question": None, "seed": None,
        })
        self.assertEqual(res["board"]["question"], "")
        self.assertIsNone(res["board"]["seed"])
        self.assertIs(res["meta"]["question_provided"], False)
        self.assertIs(res["meta"]["seed_provided"], False)


# ---------------------------------------------------------------------------
# 6) CLI 协议 / JSON 清洁 / 重复运行确定性 / 静态依赖检查
# ---------------------------------------------------------------------------

@skip_without_vendor
class CliProtocolTests(LiuyaoTestCase):
    def test_stdout_single_json_line_and_stderr_clean(self):
        payload = {"mode": "manual", "lines": list(V1["values"]), "time": vec_time(V1)}
        proc = _run_engine(json.dumps(payload, ensure_ascii=False))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stderr, "", f"成功调用不应污染 stderr：{proc.stderr!r}")
        self.assertTrue(proc.stdout.endswith("\n"), "stdout 应以换行结束")
        lines = proc.stdout.splitlines()
        self.assertEqual(len(lines), 1, f"stdout 应只有最后一行 JSON，实际 {len(lines)} 行")
        res = json.loads(lines[0], parse_constant=_reject_json_constant)
        self.assertIs(res["ok"], True)
        self.assertEqual(res["module"], "liuyao")

    def test_json_is_clean_no_nan_or_undefined(self):
        payloads = [vec_payload(v) for v in VECTOR_LIST]
        payloads.append({"mode": "manual", "lines": [7] * 6, "time": T(1900, 1, 1, 0, 0)})
        payloads.append({"mode": "manual", "lines": [7] * 6, "time": T(2100, 12, 31, 23, 30)})
        for payload in payloads:
            with self.subTest(time=payload["time"], mode=payload["mode"]):
                rc, raw, err, res = cached_call(payload)
                self.assertEqual(rc, 0)
                self.assertEqual(err, "")
                self.assertTrue(raw.endswith("\n"))
                for token in ("NaN", "Infinity", "undefined", "[object Object]"):
                    self.assertNotIn(token, raw, f"原始 stdout 含 {token}")
                _assert_json_clean(self, res)
                self.assertIs(res["ok"], True)

    def test_empty_and_invalid_json_inputs_return_errors(self):
        cases = [
            ("", "INVALID_INPUT", "stdin 为空"),
            ("   \n\t", "INVALID_INPUT", "stdin 为空"),
            ("{", "INVALID_JSON", "不是合法 JSON"),
            ("{bad}", "INVALID_JSON", "不是合法 JSON"),
            ("[1,2,3]", "INVALID_INPUT", "输入必须是 JSON 对象"),
            ("null", "INVALID_INPUT", "输入必须是 JSON 对象"),
            ('"liuyao"', "INVALID_INPUT", "输入必须是 JSON 对象"),
        ]
        for raw, expected_code, needle in cases:
            with self.subTest(raw=raw):
                proc = _run_engine(raw)
                self.assertEqual(proc.returncode, 0, "业务/输入错误也应退出 0，用 ok:false 表达")
                self.assertEqual(proc.stderr, "")
                lines = proc.stdout.splitlines()
                self.assertEqual(len(lines), 1)
                res = json.loads(lines[0], parse_constant=_reject_json_constant)
                self.assertIs(res["ok"], False)
                self.assertEqual(res["code"], expected_code)
                self.assertIn(needle, res["error"])
                self.assertNotIn("board", res)

    def test_unknown_subcommand_extra_args_and_help(self):
        proc = subprocess.run(
            [NODE, str(ENGINE), "bazi"], input="", capture_output=True, text=True,
            cwd=str(ROOT), timeout=30,
        )
        self.assertEqual(proc.returncode, 0)
        res = _json_last_line(proc.stdout)
        self.assertIs(res["ok"], False)
        self.assertEqual(res["code"], "INVALID_INPUT")
        self.assertIn("未知子命令", res["error"])
        self.assertIn("bazi", res["error"])

        proc2 = subprocess.run(
            [NODE, str(ENGINE), "liuyao", '{"mode":"manual","lines":[7,7,7,7,7,7]}', '{"x":1}'],
            input="", capture_output=True, text=True, cwd=str(ROOT), timeout=30,
        )
        self.assertEqual(proc2.returncode, 0)
        res2 = _json_last_line(proc2.stdout)
        self.assertIs(res2["ok"], False)
        self.assertIn("参数过多", res2["error"])

        for flag in ("--help", "-h", "help"):
            with self.subTest(flag=flag):
                proc3 = subprocess.run(
                    [NODE, str(ENGINE), flag], input="", capture_output=True, text=True,
                    cwd=str(ROOT), timeout=30,
                )
                self.assertEqual(proc3.returncode, 0)
                self.assertIn("用法", proc3.stdout)
                self.assertIn("oracle_liuyao.js", proc3.stdout)
                self.assertIn("coin_lines", proc3.stdout)

    def test_direct_json_argument_matches_stdin(self):
        payload = {"mode": "manual", "lines": list(V1["values"]), "time": vec_time(V1)}
        proc = _run_engine("", args=["liuyao", json.dumps(payload, ensure_ascii=False)])
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stderr, "")
        direct = _json_last_line(proc.stdout)
        piped = self.ok(payload)
        self.assertEqual(direct, piped)

    def test_repeat_runs_byte_identical(self):
        payload = {
            "mode": "coins", "coin_lines": vec_coin_lines(V5), "lines": list(V5["values"]),
            "time": vec_time(V5), "seed": "repeat-seed-001", "question": "重复运行应完全一致",
        }
        text = json.dumps(payload, ensure_ascii=False)
        p1 = _run_engine(text)
        p2 = _run_engine(text)
        self.assertEqual(p1.returncode, 0)
        self.assertEqual(p2.returncode, 0)
        self.assertEqual(p1.stderr, "")
        self.assertEqual(p2.stderr, "")
        self.assertEqual(p1.stdout, p2.stdout, "同一输入同一 time 的 stdout 应逐字节一致")
        res = json.loads(p1.stdout.splitlines()[-1], parse_constant=_reject_json_constant)
        self.assertEqual(res["board"]["chart"]["primary"], V5["expected"]["primary"])
        self.assertEqual(res["board"]["seed"], "repeat-seed-001")
        self.assertEqual(res["board"]["question"], "重复运行应完全一致")

    def test_required_schema_and_rule_tags(self):
        payload = {
            **vec_payload(V5), "question": "schema 检查", "seed": "seed-schema",
        }
        res = self.ok(payload)
        self.assertEqual(set(res.keys()), {"ok", "module", "engine", "board", "rule_tags", "warnings", "meta"})
        self.assertEqual(res["module"], "liuyao")
        self.assertEqual(res["engine"], ENGINE_CONTRACT)
        self.assertEqual(res["rule_tags"], EXPECTED_RULE_TAGS)
        self.assertEqual(res["warnings"], [])
        board = res["board"]
        # task-94：新增 board.professional（其余既有键保持不变）。
        self.assertEqual(set(board.keys()), {"chart", "analysis", "question", "time", "calendar", "seed", "professional"})
        self.assertEqual(set(board["chart"].keys()), {"meta", "primary", "changed"})
        self.assertEqual(board["question"], "schema 检查")
        self.assertEqual(board["seed"], "seed-schema")
        self.assertEqual(board["time"], vec_time(V5))
        cal = board["calendar"]
        meta = res["meta"]
        for key in ("calendarInput", "dayGanzhi", "monthBranch", "ziRule"):
            self.assertIn(key, meta)
        self.assertEqual(cal["calendarInput"], board["time"])
        self.assertEqual(meta["calendarInput"], board["time"])
        self.assertEqual(cal["dayGanzhi"], V5["dayGanzhi"])
        self.assertEqual(cal["monthBranch"], V5["monthBranch"])
        self.assertEqual(cal["monthGanzhi"], "庚子")
        self.assertEqual(cal["timeGanzhi"], "庚午")
        self.assertEqual(cal["ziRule"], ZI_RULE)
        self.assertEqual(meta["ziRule"], ZI_RULE)
        self.assertEqual(cal["timezone"], "Asia/Shanghai")
        self.assertEqual(cal["utcOffset"], "+08:00")
        self.assertEqual(meta["timezone"], "Asia/Shanghai")
        self.assertEqual(meta["utc_offset"], "+08:00")
        self.assertEqual(cal["datetime"], "2026-12-16 12:00")
        self.assertEqual(meta["input_mode"], "coins")
        self.assertIs(meta["deterministic"], True)
        self.assertEqual(meta["time_source"], "input")
        self.assertIs(meta["random_in_engine"], False)
        self.assertEqual(meta["schema_version"], "1.0.0")
        self.assertEqual(cal["ziSect"], 1)
        self.assertIn("setSect(1)", cal["dayRule"])
        self.assertIn("精确节令", cal["monthRule"])
        for key in ("dayGanzhi", "monthBranch", "monthGanzhi", "yearGanzhi", "timeGanzhi"):
            self.assertIsInstance(cal[key], str)

    def test_engine_source_has_no_network_or_random_modules(self):
        src = ENGINE.read_text(encoding="utf-8")
        for token in (
            "Math.random", "crypto.random", "node:http", "node:https", "node:net", "node:dns",
            "fetch(", "XMLHttpRequest", "WebSocket", "child_process", "http://", "https://",
        ):
            self.assertNotIn(token, src, f"引擎源码不应出现网络/随机/子进程依赖：{token}")
        self.assertIn("require('./vendor/lunar-javascript/lunar.js')", src)
        self.assertIn("import('./vendor/liuyao/liuyao.mjs')", src)
        # vendor 六爻规则模块应是纯规则（无网络/文件/随机导入）。
        vendor_src = (VENDOR_DIR / "liuyao.mjs").read_text(encoding="utf-8")
        for token in ("http://", "https://", "fetch(", "XMLHttpRequest", "Math.random", "crypto.random", "node:fs", "child_process"):
            self.assertNotIn(token, vendor_src, f"vendor liuyao.mjs 不应含 {token}")
        self.assertFalse(
            any(line.strip().startswith("import ") for line in vendor_src.splitlines()),
            "vendor liuyao.mjs 应为无外部导入的纯计算模块",
        )


# ---------------------------------------------------------------------------
# 7) 时间字段与可选字段的类型校验
# ---------------------------------------------------------------------------

@skip_without_vendor
class InputValidationTests(LiuyaoTestCase):
    def test_time_validation_errors(self):
        base_lines = [7] * 6
        valid_time = T(2026, 12, 27, 12, 0)
        cases = [
            ("缺 hour", {k: v for k, v in valid_time.items() if k != "hour"}, "INVALID_INPUT", "缺少必填字段"),
            ("缺 year", {k: v for k, v in valid_time.items() if k != "year"}, "INVALID_INPUT", "缺少必填字段"),
            ("time 是字符串", "2026-12-27 12:00", "INVALID_INPUT", "time 必须是对象"),
            ("time 是数组", [2026, 12, 27, 12, 0], "INVALID_INPUT", "time 必须是对象"),
            ("time 是 null 以外的非对象", 20261227, "INVALID_INPUT", "time 必须是对象"),
            ("month=13", {**valid_time, "month": 13}, "OUT_OF_RANGE", "time.month"),
            ("month=0", {**valid_time, "month": 0}, "OUT_OF_RANGE", "time.month"),
            ("hour=24", {**valid_time, "hour": 24}, "OUT_OF_RANGE", "time.hour"),
            ("hour=-1", {**valid_time, "hour": -1}, "OUT_OF_RANGE", "time.hour"),
            ("minute=60", {**valid_time, "minute": 60}, "OUT_OF_RANGE", "time.minute"),
            ("day=32（12 月）", {**valid_time, "day": 32}, "INVALID_DATE", "time.day"),
            ("2026-02-29 非闰年", {**valid_time, "year": 2026, "month": 2, "day": 29}, "INVALID_DATE", "time.day"),
            ("year=1899", {**valid_time, "year": 1899}, "OUT_OF_RANGE", "time.year"),
            ("year=2101", {**valid_time, "year": 2101}, "OUT_OF_RANGE", "time.year"),
            ("year 是字符串 '2026'", {**valid_time, "year": "2026"}, "INVALID_INPUT", "time.year"),
            ("month 是小数 12.5", {**valid_time, "month": 12.5}, "INVALID_INPUT", "time.month"),
        ]
        for label, time_value, expected_code, needle in cases:
            with self.subTest(case=label):
                res = self.fail(
                    {"mode": "manual", "lines": base_lines, "time": time_value},
                    expected_code,
                )
                self.assertIn(needle, res["error"], "错误消息应指向具体字段/原因")
                self.assertIn("time", res["error"])

    def test_omitted_minute_defaults_to_zero(self):
        no_minute = {"mode": "manual", "lines": list(V1["values"]), "time": {
            "year": 2026, "month": 8, "day": 15, "hour": 12,
        }}
        res = self.ok(no_minute)
        self.assertEqual(res["board"]["time"], {"year": 2026, "month": 8, "day": 15, "hour": 12, "minute": 0})
        self.assertEqual(res["board"]["calendar"]["calendarInput"], res["board"]["time"])
        self.assertEqual(res["meta"]["calendarInput"], res["board"]["time"])
        with_zero = self.ok({"mode": "manual", "lines": list(V1["values"]), "time": vec_time(V1)})
        self.assertEqual(res["board"]["chart"], with_zero["board"]["chart"])
        self.assertEqual(res["board"]["analysis"], with_zero["board"]["analysis"])

    def test_question_and_seed_type_errors(self):
        base = {"mode": "manual", "lines": list(V1["values"]), "time": vec_time(V1)}
        cases = [
            ("question 是数字", {"question": 123}, "question"),
            ("question 是数组", {"question": ["x"]}, "question"),
            ("seed 是数字", {"seed": 123}, "seed"),
            ("seed 是布尔", {"seed": True}, "seed"),
            ("seed 是对象", {"seed": {"a": 1}}, "seed"),
        ]
        for label, extra, needle in cases:
            with self.subTest(case=label):
                res = self.fail({**base, **extra}, "INVALID_INPUT")
                self.assertIn(needle, res["error"])
                self.assertIn("必须是字符串", res["error"])

    def test_unknown_extra_fields_are_ignored(self):
        plain = {"mode": "manual", "lines": list(V1["values"]), "time": vec_time(V1)}
        extra = {**plain, "debug": {"x": 1}, "probability": 0.99, "score": 100, "someClientFlag": True}
        res = self.ok(extra)
        plain_res = self.ok(plain)
        self.assertEqual(res["board"]["chart"], plain_res["board"]["chart"])
        self.assertEqual(res["board"]["analysis"], plain_res["board"]["analysis"])
        self.assertEqual(res["rule_tags"], plain_res["rule_tags"])
        text = json.dumps(res, ensure_ascii=False)
        for banned in ('"probability"', '"score"', '"someClientFlag"', '"debug"'):
            self.assertNotIn(banned, text, f"未知输入字段 {banned} 不应被透传到输出")
        self.assertNotIn("%", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
