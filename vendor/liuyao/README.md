# vendor/liuyao · 京房六爻纳甲规则引擎

本目录是 2026-12-27 已核实的六爻研究交付，由独立隔离调研目录原样迁移而来，作为本项目的**纯规则、零依赖**六爻排盘内核与黄金测试向量。
它只负责「确定性排盘事实」和「有明确口径的求职启发式标签」，**不做历法换算、不摇随机数、不输出概率**。

- 许可：原创内容按 **MIT**（见 `LICENSE`）；对拍来源与不复制声明见 `NOTICE.md`、`REPORT.md` §1。
- 运行时依赖：**无**（Node ≥ 18 / 现代浏览器 ESM）。不联网、不读真实数据。
- 历法（公历→日柱/月支）由 `oracle_liuyao.js` 使用 `vendor/lunar-javascript`（1.7.8，MIT）计算后传入。

## 文件

| 文件 | 说明 |
| --- | --- |
| `liuyao.mjs` | 纯 ESM 规则引擎（`LIUYAO_VERSION = '1.0.0'`）；导出 `buildChart`、`explainJobChart`、`coinGroupToYao`、`valuesFromCoins`、`getXunKong`、`getLiushen` 等 |
| `hexagram-table.json` | 64 卦机读表（按 bits/按卦名；八宫、卦型、世应、纳甲等） |
| `test-vectors.json` | 6 个黄金向量（V1–V6；`meta`/`primary`/`changed` 期望值 + 输入 `coins`/`values`/`date`/`dayGanzhi`/`monthBranch`） |
| `test.mjs` | 零依赖自测：487 条断言（硬币规则、64 卦、八宫世应、六亲、六神、旬空、伏神、冲合、动变、启发式口径） |
| `REPORT.md` | 规则/许可/对拍/边界调研报告（含 2026-12-27 证据与来源） |
| `LICENSE` / `NOTICE.md` | MIT 许可与第三方对拍来源声明 |
| `INTEGRITY.json` | 本目录文件 SHA-256 清单与来源记录（新增，用于核对未被改动） |

## 口径（用户指定，不得反推改字）

- **字 = 阴，背 = 阳**。一背两字 = 少阳 7（静）；两背一字 = 少阴 8（静）；
  三背 = 老阳 9（动）；三字 = 老阴 6（动）。
- 输入与输出的六爻顺序一律 **自下而上：初爻 → 上爻**（数组 index 0 = 初爻）。
- 八宫/卦型/世应按 **京房八宫**；六亲以 **本卦宫五行** 为「我」；
  变卦的六亲仍按本卦宫五行，变卦自身的宫/卦型/世应保留在 `changed.palace/stage/shi/ying`。
- 六神由日干起，从初爻排到上爻；用字「腾蛇」。
- 空亡按日柱旬空；月建/日辰的旺相休囚死、月破、日冲、合、值等为规则标签。
- 用神：官鬼 = 职位/录取/岗位；父母 = 文书/表现/通知；世 = 自己；应 = 对方/招聘方。
- `explainJobChart` 的 `signals[].tone` 仅 `favorable / caution / neutral / info`；
  `summary` 只有标签计数与免责声明，**没有概率、总分、吉凶断语或录用预测**。

## 用法

```js
import { buildChart, explainJobChart } from './vendor/liuyao/liuyao.mjs';

// 调用方须先由已核对的历法模块给出 dayGanzhi（日柱）与 monthBranch（月支）
const chart = buildChart({
  values: [9, 7, 7, 7, 7, 7], // 6/7/8/9 ×6，初→上（或 coins: [['背','背','背'], ...]）
  dayGanzhi: '甲子',
  monthBranch: '子',
});
const analysis = explainJobChart(chart);
```

产品 CLI 入口是仓库根的 `oracle_liuyao.js`（`node oracle_liuyao.js liuyao`，stdin JSON）；
它用 `vendor/lunar-javascript` 把北京时间换算成日柱/月支（**子初换日 23:00**；月支按精确节令），
再调用本目录的 `buildChart` + `explainJobChart`。`liuyao.mjs` 本身**不解析日期**。

本目录的 `liuyao.mjs` / `test-vectors.json` 为 ESM/JSON。`oracle_liuyao.js` 是 CJS，通过
`await import('./vendor/liuyao/liuyao.mjs')` 动态加载（Node 24 实测可用）。

## 验证

```bash
node vendor/liuyao/test.mjs
# -> PASS: 487 assertions, 6 golden vectors (V1..V6), 64-hexagram table ... （以实际输出为准）
```

- 64 静态盘跨 3 个独立库 0 差异；6 黄金向量跨 2 个独立库 0 差异；向量日期由
  `lunar_python 1.5.0` + `sxtwl` 双核核对（详见 `REPORT.md` §4）。
- 产品侧另见 `tests/test_oracle_liuyao_engine.py`（Python unittest 经 CLI 验证历法边界、字背映射、
  六向量、静/动卦、伏神、输出安全等）。

## 已知边界（务必保留）

- 本目录**不含历法换算**：`dayGanzhi`/`monthBranch` 必须由调用方给出。研究提供的 6 个日期
  在正午的月支/日柱与向量一致（如 2026-08-15 辛酉/申），产品测试用 `time=12:00` 走完整历法链路。
- `lunar.getMonthZhi()` 是农历月支，不代表精确节令月支；产品实现用
  `EightChar.setSect(1)` 后 `getMonth()` 的末字，并在交节秒边界测试。
- 日柱采用 **子初换日 23:00**（`setSect(1)` 独立对象）；23:00–23:59 用次日日柱。
- 传统术数规则存在流派差异（如六神写法、半合口径、月日「生/克」方向）；本实现口径以
  `REPORT.md` 为准，并经向量锁定，**不要为了「更准」自造规则或改字背约定**。
- `explainJobChart` 是**求职启发式标签**，娱乐/文化参考，不是概率预测或录用承诺；
  其 `disclaimer` 必须原样保留到 `analysis.disclaimer`，不得删除或改写为肯定断语。
- `changed.note` 是说明文字（不参与黄金向量 `changed` 的逐字段比对；向量 `expected.changed` 未含该字段）。
- 研究证据的原始快照（`repos/`、`.venv*`、`evidence/`）未进入本目录；如需核对见 `REPORT.md` §6 来源链接。

## 来源与溯源

- 复制日期：2026-12-27；来源：独立隔离调研目录（已核实研究交付，SHA-256 见 `INTEGRITY.json`）。
- 文件均未改动规则；仅新增 `LICENSE`、`NOTICE.md`、`README.md`、`INTEGRITY.json`。
- 若发现确凿 bug：先在测试/报告中说明并回报 lead，不要静默改 vendor 规则。
