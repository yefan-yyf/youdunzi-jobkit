#!/usr/bin/env python3
"""今日求职黄历：建议库 / 确定性抽样 的隔离测试（标准库 unittest，无真实网络）。

被测实现：
  - almanac_advice.js : 120 条建议库 + FNV-1a32 + mulberry32 + Fisher–Yates
  - almanac_engine.js : sampleAdvice 经 CLI + 整库自检
  - jobkit_almanac.py : FNV 金标种子 0x6d619732（via fixture-A / 2025-07-25）

全部测试只读本地文件；不启动 HTTP 服务（HTTP 见 test_almanac_engine / test_almanac_interpret）。
若本机确实没有可用 Node（非预期环境），相关用例 skip 并在结果里说明。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jobkit_almanac as jal  # noqa: E402

ADVICE_JS = ROOT / "almanac_advice.js"
ENGINE_JS = ROOT / "almanac_engine.js"
JIANCHU_ORDER = list("建除满平定执破危成收开闭")
KEYWORDS = {
    "建": "开局定锚", "除": "清障复位", "满": "盘点蓄能", "平": "稳住节奏",
    "定": "定稿定心", "执": "专注交付", "破": "换个角度", "危": "先备预案",
    "成": "收口交付", "收": "复盘收纳", "开": "开放连接", "闭": "收束充电",
}

# fixture-A 的种子金标：FNV-1a32(UTF-8("fixture-A2025-07-25almanac")) == 0x6d619732
FIXTURE_A_SEED = 0x6D619732
FIXTURE_A_EXPECT = {
    "do": ["do-建-06", "do-建-09", "do-建-03"],
    "dont": ["dont-建-09", "dont-建-01", "dont-建-06"],
    "tip": ["tip-建-07", "tip-建-09", "tip-建-06"],
}
LOCAL_1227_SEED = 0x68B0FAFD
LOCAL_1227_EXPECT = {
    "do": ["do-闭-05", "do-闭-03", "do-闭-08"],
    "dont": ["dont-闭-08", "dont-闭-01", "dont-闭-06"],
    "tip": ["tip-闭-05", "tip-闭-06", "tip-闭-04"],
}

node = jal.locate_node()


# ---------------------------------------------------------------------------
# 独立 Python 参考实现（不 import 任何 JS；用来证明抽样/种子算法可复算）
# ---------------------------------------------------------------------------
def ref_fnv1a32(text: str) -> int:
    h = 0x811C9DC5
    for byte in text.encode("utf-8"):
        h ^= byte
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def ref_mulberry32(seed: int):
    """标准 mulberry32 的独立 Python 参考实现（与 JS 的 t ^= t + imul(...) 逐位一致）。

    注意：这是 32 位无符号运算，不能用加号代替 XOR；两种实现会给出不同序列。
    """
    a = seed & 0xFFFFFFFF

    def nxt() -> float:
        nonlocal a
        a = (a + 0x6D2B79F5) & 0xFFFFFFFF
        t = a
        t = ((t ^ (t >> 15)) * (t | 1)) & 0xFFFFFFFF
        t = (t ^ ((t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF)) & 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296.0

    return nxt


def ref_shuffle(pool: list, rand) -> list:
    arr = list(pool)
    for i in range(len(arr) - 1, 0, -1):
        j = int(rand() * (i + 1))
        arr[i], arr[j] = arr[j], arr[i]
    return arr


def ref_sample(groups: dict, user: str, date: str, jianchu: str) -> dict:
    """独立复算：先宜池、再忌池、再 tip 池；每池从 i=n-1..1 洗牌后取前 3。"""
    seed = ref_fnv1a32(user + date + "almanac")
    rand = ref_mulberry32(seed)
    cards = groups[jianchu]
    do_pool = [{"id": "do-%s-%02d" % (jianchu, i + 1), "text": c[0]} for i, c in enumerate(cards)]
    dont_pool = [{"id": "dont-%s-%02d" % (jianchu, i + 1), "text": c[1]} for i, c in enumerate(cards)]
    tip_pool = [{"id": "tip-%s-%02d" % (jianchu, i + 1), "text": c[2]} for i, c in enumerate(cards)]
    do = ref_shuffle(do_pool, rand)[:3]
    dont = ref_shuffle(dont_pool, rand)[:3]
    tip = ref_shuffle(tip_pool, rand)[:3]
    return {
        "seed": seed,
        "seedHex": "0x%08x" % seed,
        "ids": {
            "do": [x["id"] for x in do],
            "dont": [x["id"] for x in dont],
            "tip": [x["id"] for x in tip],
        },
        "jobDo": [x["text"] for x in do],
        "jobDont": [x["text"] for x in dont],
        "actionTip": [x["text"] for x in tip],
    }


def run_node(script: str, payload=None, timeout: int = 30) -> dict:
    """在仓库根目录运行一段 Node 脚本；payload 从 stdin 以 JSON 传入，stdout 须为 JSON。"""
    if not node:
        raise unittest.SkipTest("本机找不到可用的 Node 运行时（locate_node() is None）")
    env = dict(os.environ)
    env.pop("JOBKIT_NODE", None)
    proc = subprocess.run(
        [node, "-e", script],
        cwd=str(ROOT),
        input=json.dumps(payload or {}, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        env=env,
    )
    if proc.returncode != 0:
        raise AssertionError("node 脚本失败 rc=%s stderr=%s" % (proc.returncode, proc.stderr[-1500:]))
    return json.loads(proc.stdout)


def run_engine(*args: str, timeout: int = 30) -> dict:
    if not node:
        raise unittest.SkipTest("本机找不到可用的 Node 运行时")
    proc = subprocess.run(
        [node, str(ENGINE_JS), *args],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", timeout=timeout,
    )
    if proc.returncode != 0:
        raise AssertionError("engine %s 失败 rc=%s stderr=%s" % (args, proc.returncode, proc.stderr[-800:]))
    return json.loads(proc.stdout)


_LIB_SCRIPT = r"""
const fs = require('fs');
const A = require('./almanac_advice.js');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const out = {version: A.ADVICE_VERSION, pickCount: A.PICK_COUNT,
             order: A.JIANCHU_ORDER, keywords: A.KEYWORDS, groups: A.GROUPS,
             validate: A.validateLibrary()};
if (input.fnv) out.fnv = input.fnv.map((s) => A.fnv1a32(s));
if (input.mulberry) {
  out.mulberry = {};
  for (const [seed, n] of input.mulberry) {
    const r = A.mulberry32(Number(seed));
    out.mulberry[String(seed)] = Array.from({length: n}, () => r());
  }
}
if (input.samples) out.samples = input.samples.map(([u, d, j]) => A.sampleAdvice(u, d, j));
if (input.probe) out.probe = input.probe.map((j) => A.poolsFor(j));
console.log(JSON.stringify(out));
"""


def lib_snapshot(**kwargs) -> dict:
    return run_node(_LIB_SCRIPT, kwargs)


# ---------------------------------------------------------------------------
# 1. 建议库结构 / 内容
# ---------------------------------------------------------------------------
class AdviceLibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = lib_snapshot()
        cls.groups = cls.lib["groups"]

    def test_version_and_shape_12_groups_x_10_cards(self):
        self.assertEqual(self.lib["version"], "job-advice-v1")
        self.assertEqual(self.lib["pickCount"], 3)
        self.assertEqual(self.lib["order"], JIANCHU_ORDER)
        self.assertEqual(self.lib["validate"], [])
        self.assertEqual(sorted(self.groups.keys()), sorted(JIANCHU_ORDER))
        counts = {}
        for jc in JIANCHU_ORDER:
            cards = self.groups[jc]
            self.assertEqual(len(cards), 10, jc)
            for i, card in enumerate(cards):
                self.assertIsInstance(card, list)
                self.assertEqual(len(card), 3, (jc, i))
                for k, text in enumerate(card):
                    self.assertIsInstance(text, str)
                    self.assertTrue(text.strip(), (jc, i, k))
                    # 卡片应是单句，不含换行/控制字符
                    self.assertNotRegex(text, r"[\x00-\x1f\x7f]")
                    self.assertNotIn("\n", text)
            counts[jc] = len(cards)
        self.assertEqual(sum(counts.values()), 120)

    def test_keywords_12_present_and_unique(self):
        self.assertEqual(set(self.lib["keywords"].keys()), set(JIANCHU_ORDER))
        values = list(self.lib["keywords"].values())
        self.assertEqual(len(set(values)), 12)
        self.assertEqual(self.lib["keywords"], KEYWORDS)
        for v in values:
            self.assertTrue(re.fullmatch(r"[\u4e00-\u9fff]{4}", v), v)

    def test_all_360_texts_unique_and_no_do_dont_overlap(self):
        texts = []
        by_kind = {"do": [], "dont": [], "tip": []}
        for jc in JIANCHU_ORDER:
            for card in self.groups[jc]:
                for kind, text in zip(("do", "dont", "tip"), card):
                    texts.append(text)
                    by_kind[kind].append(text)
        self.assertEqual(len(texts), 360)
        self.assertEqual(len(set(texts)), 360, "建议文本必须 360 条全部唯一")
        # 同一池内也不能重复（跨类型已由 360 唯一覆盖）
        for kind, items in by_kind.items():
            self.assertEqual(len(set(items)), len(items), kind)
        # 每组的同类池 10 条也应互异
        for jc in JIANCHU_ORDER:
            cards = self.groups[jc]
            for k, kind in enumerate(("do", "dont", "tip")):
                self.assertEqual(len({c[k] for c in cards}), 10, (jc, kind))

    def test_ids_are_stable_and_align_with_groups(self):
        probe = lib_snapshot(probe=JIANCHU_ORDER)["probe"]
        for jc, pools in zip(JIANCHU_ORDER, probe):
            self.assertEqual(set(pools.keys()), {"doPool", "dontPool", "tipPool"})
            for kind, pool_key in (("do", "doPool"), ("dont", "dontPool"), ("tip", "tipPool")):
                pool = pools[pool_key]
                self.assertEqual(len(pool), 10)
                for i, item in enumerate(pool):
                    self.assertEqual(item["id"], "%s-%s-%02d" % (kind, jc, i + 1))
                    k = {"do": 0, "dont": 1, "tip": 2}[kind]
                    self.assertEqual(item["text"], self.groups[jc][i][k])
        with self.assertRaises(Exception):
            run_node("const A=require('./almanac_advice.js'); A.poolsFor('未知');")

    def test_validate_library_flags_a_broken_library(self):
        script = r"""
const fs = require('fs');
const A = require('./almanac_advice.js');
A.GROUPS['建'].pop();
A.GROUPS['除'][0][0] = A.GROUPS['除'][1][0];
console.log(JSON.stringify({problems: A.validateLibrary()}));
"""
        res = run_node(script)
        self.assertTrue(res["problems"])
        joined = "\n".join(res["problems"])
        self.assertIn("must have 10 cards", joined)

    def test_no_encouragement_to_delay_or_ghost(self):
        """健康正向：不出现直接鼓励延误面试/回复、已读不回、爽约的表达。"""
        bad_phrases = [
            "已读不回", "不回消息", "放弃面试", "不参加面试", "缺席面试", "爽约", "失联",
            "推迟面试", "延迟面试", "取消面试", "取消安排", "拖到面试", "先不给答复",
            "等几天再说", "过几天再回复", "下周再回复", "明天再回复", "不用回复", "别回复",
        ]
        texts = []
        for jc in JIANCHU_ORDER:
            for card in self.groups[jc]:
                texts += list(card)
        for phrase in bad_phrases:
            hits = [t for t in texts if phrase in t]
            self.assertEqual(hits, [], "建议库不应出现鼓励拖延/失联的短语 %r: %r" % (phrase, hits))
        # 否定式正向表达允许：提醒不要拖、规律作息不是拖延等。
        self.assertTrue(any("拖延" in t for t in texts))
        # 任何“建议/可以/不妨 + 推迟/取消/不回”的鼓励句式也不允许
        encourage = re.compile(r"(?:建议|可以|不妨|干脆|直接|先)[^。；]{0,15}(?:推迟|延迟|取消|不回|别回)")
        for t in texts:
            self.assertIsNone(encourage.search(t), t)

    def test_job_search_vocabulary_coverage(self):
        """整体与每组都应实际谈求职（简历/面试/招聘/投递/岗位/求职/作品/沟通…），不是空泛鸡汤。"""
        core = re.compile(
            r"简历|面试|招聘|投递|岗位|求职|offer|作品|文案|沟通|回复|反馈|复盘|计划|待办|"
            r"薪资|公司|行业|机会|进展|同事|同行|面试官|招聘方|招聘软件|平台|求职群|"
            r"求职季|求职期望|求职计划|求职节奏|求职信|在线简历|定制简历|岗位描述|投递记录|"
            r"面试题|面试材料|面试安排|面试邀请|面试反馈|面试复盘|面试状态|面试问题|"
            r"模拟面试|面试官|招聘方|招聘软件|招聘平台|就业|职业|职场|工作|项目|技能|"
            r"简历|面试|招聘|投递|岗位|求职|offer|作品|文案|沟通|回复|反馈|复盘|计划"
        )
        total_hits = 0
        for jc in JIANCHU_ORDER:
            group_hits = 0
            for card in self.groups[jc]:
                for text in card:
                    group_hits += len(core.findall(text))
            total_hits += group_hits
            self.assertGreaterEqual(group_hits, 6, "%s 组谈求职的内容偏少" % jc)
        self.assertGreaterEqual(total_hits, 150, "整体求职相关词覆盖偏少: %d" % total_hits)

    def test_no_duplicate_conflict_within_a_card(self):
        """同一张卡片的 jobDo 与 jobDont/tip 不能互相矛盾或逐字相同。"""
        for jc in JIANCHU_ORDER:
            for i, (do, dont, tip) in enumerate(self.groups[jc]):
                self.assertNotEqual(do, dont, (jc, i))
                self.assertNotEqual(do, tip, (jc, i))
                self.assertNotEqual(dont, tip, (jc, i))
                # 同卡 do 与 dont 不应共享整句（共享个别词如“面试”正常）
                self.assertFalse(do == dont, (jc, i))

    def test_library_js_is_static_and_offline(self):
        src = ADVICE_JS.read_text(encoding="utf-8")
        code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
        code = re.sub(r"(?m)//.*$", "", code)
        for needle in ("Math.random(", "Date.now(", "new Date(", "performance.now(",
                       "fetch(", "require('http", 'require("http', "require('https",
                       'require("https', "child_process", "XMLHttpRequest"):
            self.assertNotIn(needle, code, "建议库不得含时钟/随机/网络调用: %r" % needle)


# ---------------------------------------------------------------------------
# 2. FNV-1a32 / mulberry32 / Fisher–Yates 算法金标
# ---------------------------------------------------------------------------
class DeterministicAlgorithmTests(unittest.TestCase):
    def test_fnv_known_vectors_and_unicode(self):
        payload = {"fnv": ["", "a", "foobar", "fixture-A2025-07-25almanac",
                           "local2026-12-27almanac", "中文种子", "🙂emoji"]}
        got = lib_snapshot(**payload)["fnv"]
        expected = [
            0x811C9DC5, 0xE40C292C, 0xBF9CF968,
            FIXTURE_A_SEED, LOCAL_1227_SEED,
            ref_fnv1a32("中文种子"), ref_fnv1a32("🙂emoji"),
        ]
        self.assertEqual(got, expected)
        # 补一条“金标”断言：fixture-A 的种子必须恰好是 0x6d619732。
        self.assertEqual(ref_fnv1a32("fixture-A2025-07-25almanac"), 0x6D619732)
        self.assertEqual(ref_fnv1a32("local2026-12-27almanac"), 0x68B0FAFD)

    def test_mulberry32_matches_reference_sequence(self):
        seeds = [0, 1, 0x6D619732, 0x68B0FAFD, 0xFFFFFFFF, 0x12345678]
        got = lib_snapshot(mulberry=[[s, 8] for s in seeds])["mulberry"]
        for seed in seeds:
            r = ref_mulberry32(seed)
            ref = [r() for _ in range(8)]
            self.assertEqual(got[str(seed)], ref, "seed=%d" % seed)
        # 数值范围 [0,1)
        for seq in got.values():
            self.assertTrue(all(0.0 <= x < 1.0 for x in seq))

    def test_mulberry32_standard_reference_vectors(self):
        """标准 mulberry32 的显式参考向量（与独立 Python 实现、GPT 复核向量一致）。

        旧错误实现（`t = t + imul(...)`）给出的首值分别是 0.66235… / 0.98981…，不是下面这些值；
        因此本测试能直接区分“标准 mulberry32”与本次修复前的错误公式。
        """
        vectors = {
            0x6D619732: [0.6264931322075427, 0.06927600037306547, 0.827475392492488],
            0x68B0FAFD: [0.9883464775048196, 0.6902052788063884, 0.6452675140462816],
        }
        for seed, expected in vectors.items():
            r = ref_mulberry32(seed)
            self.assertEqual([r(), r(), r()], expected, "seed=%s" % hex(seed))
        # JS 侧与 Python 参考实现逐值一致（跨语言 32 位无符号运算）。
        got = lib_snapshot(mulberry=[[s, 3] for s in vectors])["mulberry"]
        for seed, expected in vectors.items():
            self.assertEqual(got[str(seed)], expected, "JS seed=%s" % hex(seed))

    def test_old_buggy_add_formula_is_not_accepted_as_golden(self):
        """留档反证：旧公式（+ 而非 ^）确实能复现旧金标，但与标准算法不同，已废弃。"""
        def buggy(seed):
            a = seed & 0xFFFFFFFF

            def nxt():
                nonlocal a
                a = (a + 0x6D2B79F5) & 0xFFFFFFFF
                t = a
                t = ((t ^ (t >> 15)) * (t | 1)) & 0xFFFFFFFF
                t = (t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF
                return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296.0

            return nxt

        r = buggy(FIXTURE_A_SEED)
        self.assertNotEqual(r(), 0.6264931322075427)
        rb = buggy(FIXTURE_A_SEED)
        pools = {"do": ["do-建-%02d" % i for i in range(1, 11)],
                 "dont": ["dont-建-%02d" % i for i in range(1, 11)],
                 "tip": ["tip-建-%02d" % i for i in range(1, 11)]}
        old = {k: ref_shuffle(pools[k], rb)[:3] for k in ("do", "dont", "tip")}
        self.assertEqual(old, {
            "do": ["do-建-08", "do-建-02", "do-建-06"],
            "dont": ["dont-建-04", "dont-建-03", "dont-建-09"],
            "tip": ["tip-建-02", "tip-建-01", "tip-建-08"],
        })
        self.assertNotEqual(old, FIXTURE_A_EXPECT)

    def test_fisher_yates_order_is_do_then_dont_then_tip(self):
        """独立复算必须与 JS 完全一致；若顺序写错（如先 tip）则应当不同。"""
        samples = [["fixture-A", "2025-07-25", "建"], ["local", "2026-12-27", "闭"],
                   ["local", "2000-01-07", "闭"]]
        lib = lib_snapshot(samples=samples)
        groups = lib["groups"]
        for (user, date, jc), got in zip(samples, lib["samples"]):
            ref = ref_sample(groups, user, date, jc)
            self.assertEqual(got["seed"], ref["seed"])
            self.assertEqual(got["seedHex"], ref["seedHex"])
            self.assertEqual(got["ids"], ref["ids"], (user, date, jc))
            self.assertEqual(got["jobDo"], ref["jobDo"])
            self.assertEqual(got["jobDont"], ref["jobDont"])
            self.assertEqual(got["actionTip"], ref["actionTip"])
        # 反证：本测试能分辨消费顺序——若错误地先洗 tip 池，fixture-A 的 tip 选择会不同。
        r = ref_mulberry32(FIXTURE_A_SEED)
        tip_pool = ["tip-建-%02d" % i for i in range(1, 11)]
        wrong_tip = ref_shuffle(tip_pool, r)[:3]
        self.assertNotEqual(wrong_tip, FIXTURE_A_EXPECT["tip"])

    def test_full_cross_product_matches_independent_reference(self):
        """4 用户 × 5 日期 × 12 建除 = 240 组独立复算，全部与 JS 一致。"""
        users = ["local", "fixture-A", "fixture-B", "用户-123"]
        dates = ["2025-07-25", "2026-12-27", "2000-01-07", "2025-02-03", "2024-02-29"]
        combos = [[u, d, jc] for u in users for d in dates for jc in JIANCHU_ORDER]
        lib = lib_snapshot(samples=combos)
        groups = lib["groups"]
        for (user, date, jc), got in zip(combos, lib["samples"]):
            ref = ref_sample(groups, user, date, jc)
            self.assertEqual(got["ids"], ref["ids"], (user, date, jc))
            self.assertEqual(got["seed"], ref["seed"])
            # 结构约束：每种各 3 条、取自本组池、恰为 3 个不同条目
            for kind in ("do", "dont", "tip"):
                self.assertEqual(len(got["ids"][kind]), 3)
                self.assertEqual(len(set(got["ids"][kind])), 3)
                self.assertTrue(all(x.startswith(kind + "-" + jc + "-") for x in got["ids"][kind]))
            self.assertEqual(got["pickCount"], 3)
            self.assertEqual(got["version"], "job-advice-v1")
            self.assertEqual(got["keyword"], KEYWORDS[jc])

    def test_same_input_is_deterministic_across_processes(self):
        a = run_engine("advice", "local", "2026-12-27")
        b = run_engine("advice", "local", "2026-12-27")
        self.assertEqual(a, b)
        self.assertEqual(a["seedHex"], "0x68b0fafd")

    def test_seed_varies_with_user_and_date(self):
        base = lib_snapshot(samples=[["local", "2026-12-27", "闭"],
                                     ["local", "2026-12-28", "闭"],
                                     ["fixture-B", "2026-12-27", "闭"]])["samples"]
        self.assertNotEqual(base[0]["seed"], base[1]["seed"])
        self.assertNotEqual(base[0]["seed"], base[2]["seed"])
        self.assertEqual(base[0]["seed"], LOCAL_1227_SEED)
        self.assertEqual(base[0]["seedHex"], "0x68b0fafd")


# ---------------------------------------------------------------------------
# 3. 金标输出 & engine CLI 集成
# ---------------------------------------------------------------------------
class GoldenSelectionTests(unittest.TestCase):
    def test_fixture_a_golden_0x6d619732(self):
        got = run_engine("advice", "fixture-A", "2025-07-25")
        self.assertTrue(got["ok"])
        self.assertEqual(got["engine"], "almanac-v1")
        self.assertEqual(got["lunarVersion"], "1.7.8")
        self.assertEqual(got["date"], "2025-07-25")
        self.assertEqual(got["version"], "job-advice-v1")
        self.assertEqual(got["jianchu"], "建")
        self.assertEqual(got["keyword"], "开局定锚")
        self.assertEqual(got["seed"], FIXTURE_A_SEED)
        self.assertEqual(got["seedHex"], "0x6d619732")
        self.assertEqual(got["ids"], FIXTURE_A_EXPECT)
        self.assertEqual(got["pickCount"], 3)
        # 文本与 ids 对齐（建组：06→卡6 do[0] / 09→卡9 do[0] / 03→卡3 do[0]）
        self.assertEqual(got["jobDo"], [
            "花十分钟更新招聘平台的求职期望，让推荐更贴近目标",
            "主动向一位同行请教近期招聘市场的变化",
            "把简历里最近一段经历补上一句可核对的结果",
        ])

    def test_local_2026_12_27_golden(self):
        got = run_engine("advice", "local", "2026-12-27")
        self.assertEqual(got["seed"], LOCAL_1227_SEED)
        self.assertEqual(got["seedHex"], "0x68b0fafd")
        self.assertEqual(got["jianchu"], "闭")
        self.assertEqual(got["keyword"], "收束充电")
        self.assertEqual(got["ids"], LOCAL_1227_EXPECT)

    def test_day_cli_embeds_same_advice_as_advice_cli(self):
        """day 输出的 advice 字段须与 advice 子命令逐字段一致；seed/IDs 在两处一致。"""
        day = run_engine("day", "2026-12-27")
        adv = run_engine("advice", "local", "2026-12-27")
        self.assertEqual(day["advice"], {k: adv[k] for k in day["advice"]})
        self.assertEqual(day["advice"]["seedHex"], "0x68b0fafd")
        self.assertEqual(day["advice"]["ids"], LOCAL_1227_EXPECT)
        # 2025-07-25 的 day 用本地匿名常量 user=local，不是 fixture-A：seed 应不同。
        day2 = run_engine("day", "2025-07-25")
        self.assertEqual(day2["advice"]["seedHex"], "0x1ecf5dbe")
        self.assertNotEqual(day2["advice"]["seed"], FIXTURE_A_SEED)

    def test_jianchu_from_calendar_selects_that_groups_pool(self):
        cases = {"2026-12-27": "闭", "2025-07-25": "建", "2025-02-03": "除",
                 "2000-01-07": "闭", "2026-02-03": "危"}
        for date, jc in cases.items():
            day = run_engine("day", date)
            self.assertEqual(day["calendar"]["jianchu"], jc, date)
            adv = day["advice"]
            self.assertEqual(adv["jianchu"], jc)
            self.assertEqual(adv["keyword"], KEYWORDS[jc])
            for kind in ("do", "dont", "tip"):
                for item_id in adv["ids"][kind]:
                    self.assertTrue(item_id.startswith(kind + "-" + jc + "-"), item_id)
            # 选出的文本确实来自对应列表
            self.assertEqual(len(adv["jobDo"]), 3)
            self.assertEqual(len(adv["jobDont"]), 3)
            self.assertEqual(len(adv["actionTip"]), 3)

    def test_selected_items_are_unique_within_each_response(self):
        for date in ("2026-12-27", "2025-07-25", "2025-02-03", "2025-08-22", "2026-02-04"):
            day = run_engine("day", date)
            adv = day["advice"]
            self.assertEqual(len(set(adv["jobDo"])), 3)
            self.assertEqual(len(set(adv["jobDont"])), 3)
            self.assertEqual(len(set(adv["actionTip"])), 3)
            all_text = adv["jobDo"] + adv["jobDont"] + adv["actionTip"]
            self.assertEqual(len(set(all_text)), 9, date)


if __name__ == "__main__":
    unittest.main(verbosity=2)
