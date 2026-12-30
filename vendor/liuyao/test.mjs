// 自测：node test.mjs（零依赖）。测试黄金向量、64卦表、硬规则、启发式口径。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {
  buildChart, explainJobChart, coinGroupToYao, valuesFromCoins, getXunKong, getLiushen,
  HEXAGRAM_BY_BITS, HEXAGRAM_BY_NAME, STAGE_SHI, STAGES, PALACE_NAMES, LIUSHEN,
  NAJIA, TRIGRAM_BITS, BRANCH_ELEMENT, parseDayGanzhi,
} from './liuyao.mjs';

const data = JSON.parse(fs.readFileSync(new URL('./test-vectors.json', import.meta.url), 'utf8'));
let checks = 0;
const ok = (cond, msg) => { assert.ok(cond, msg); checks++; };
const eq = (a, b, msg) => { assert.deepEqual(a, b, msg); checks++; };

// ── 1. 硬币规则（用户指定）：字=阴、背=阳 ─────────────────────────────────────
eq(coinGroupToYao(['字', '字', '字']), { coins: ['字', '字', '字'], backs: 0, value: 6, name: '老阴', yinYang: '阴', moving: true }, '三字老阴动');
eq(coinGroupToYao(['背', '字', '字']), { coins: ['背', '字', '字'], backs: 1, value: 7, name: '少阳', yinYang: '阳', moving: false }, '一背两字少阳');
eq(coinGroupToYao(['字', '背', '背']), { coins: ['字', '背', '背'], backs: 2, value: 8, name: '少阴', yinYang: '阴', moving: false }, '两背一字少阴');
eq(coinGroupToYao(['背', '背', '背']), { coins: ['背', '背', '背'], backs: 3, value: 9, name: '老阳', yinYang: '阳', moving: true }, '三背老阳动');
assert.throws(() => coinGroupToYao(['正', '背', '字']), /只能/); checks++;
assert.throws(() => coinGroupToYao(['背', '字']), /恰好 3/); checks++;
const allBacks = valuesFromCoins(Array(6).fill(['背', '背', '背']));
eq(allBacks.values, [9, 9, 9, 9, 9, 9], '六组三背 → 全老阳');

// ── 2. 八宫 / 世应 / 纳甲表骨架 ───────────────────────────────────────────────
eq(Object.keys(HEXAGRAM_BY_BITS).length, 64, '64 卦唯一');
eq(Object.keys(HEXAGRAM_BY_NAME).length, 64, '64 卦名唯一');
eq(STAGE_SHI, [6, 1, 2, 3, 4, 5, 4, 3], '八宫世爻：本宫6 一世1…游魂4 归魂3');
for (const [palace, names] of Object.entries(PALACE_NAMES)) {
  eq(names.length, 8, `${palace} 宫 8 卦`);
  names.forEach((name, s) => {
    const h = HEXAGRAM_BY_NAME[name];
    eq(h.palace, palace, `${name} 宫`);
    eq(h.stage, STAGES[s], `${name} 卦型`);
    eq(h.shi, STAGE_SHI[s], `${name} 世位`);
    const expYing = h.shi <= 3 ? h.shi + 3 : h.shi - 3;
    eq(h.ying, expYing, `${name} 应位（与世隔三位）`);
  });
}
// 8 个本宫纯卦：bits 为单卦重复；纳甲/世应标准
for (const [palace, bits] of Object.entries(TRIGRAM_BITS)) {
  const h = HEXAGRAM_BY_BITS[bits + bits];
  eq(h.name, `${palace}为${palace === '乾' ? '天' : palace === '坤' ? '地' : palace === '震' ? '雷' : palace === '巽' ? '风' : palace === '坎' ? '水' : palace === '离' ? '火' : palace === '艮' ? '山' : '泽'}`, `${palace} 纯卦名`);
  eq(h.palace, palace, '纯卦本宫');
  eq([h.shi, h.ying], [6, 3], '本宫世6应3');
}
// 关键卦 bits / 宫 / 卦型 / 世应 / 纳甲
const K = {
  '乾为天': ['111111', '乾', '本宫', 6, 3],
  '坤为地': ['000000', '坤', '本宫', 6, 3],
  '水火既济': ['101010', '坎', '三世', 3, 6],
  '火水未济': ['010101', '离', '三世', 3, 6],
  '天风姤': ['011111', '乾', '一世', 1, 4],
  '天水讼': ['010111', '离', '游魂', 4, 1],
  '天地否': ['000111', '乾', '三世', 3, 6],
  '地天泰': ['111000', '坤', '三世', 3, 6],
};
for (const [name, [bits, palace, stage, shi, ying]] of Object.entries(K)) {
  const h = HEXAGRAM_BY_BITS[bits];
  eq([h.name, h.palace, h.stage, h.shi, h.ying], [name, palace, stage, shi, ying], `关键卦 ${name}`);
}
// 纳甲：乾内甲子寅辰 / 外壬午申戌；坤内乙未巳卯 / 外癸丑亥酉；坎内戊寅辰午 / 外戊申戌子
eq(NAJIA.乾.inner.map((x) => x.gan + x.zhi), ['甲子', '甲寅', '甲辰'], '乾内卦纳甲');
eq(NAJIA.乾.outer.map((x) => x.gan + x.zhi), ['壬午', '壬申', '壬戌'], '乾外卦纳甲');
eq(NAJIA.坤.inner.map((x) => x.gan + x.zhi), ['乙未', '乙巳', '乙卯'], '坤内卦纳甲');
eq(NAJIA.坤.outer.map((x) => x.gan + x.zhi), ['癸丑', '癸亥', '癸酉'], '坤外卦纳甲');
eq(NAJIA.坎.inner.map((x) => x.gan + x.zhi), ['戊寅', '戊辰', '戊午'], '坎内卦纳甲');
eq(NAJIA.坎.outer.map((x) => x.gan + x.zhi), ['戊申', '戊戌', '戊子'], '坎外卦纳甲');

// 六冲 10 卦 / 六合 8 卦（与外部库实测一致）
const all = Object.values(HEXAGRAM_BY_BITS);
eq(all.filter((h) => h.relations.liuChong).map((h) => h.name).sort(), ['乾为天', '兑为泽', '坎为水', '坤为地', '天雷无妄', '巽为风', '离为火', '艮为山', '雷天大壮', '震为雷'].sort(), '六冲卦集合');
eq(all.filter((h) => h.relations.liuHe).map((h) => h.name).sort(), ['地天泰', '地雷复', '天地否', '山火贲', '水泽节', '泽水困', '火山旅', '雷地豫'].sort(), '六合卦集合');

// ── 3. 旬空 / 六神 ───────────────────────────────────────────────────────────
for (const [day, kong, xun] of [['甲子', '戌亥', '甲子旬'], ['甲戌', '申酉', '甲戌旬'], ['甲申', '午未', '甲申旬'], ['甲午', '辰巳', '甲午旬'], ['甲辰', '寅卯', '甲辰旬'], ['甲寅', '子丑', '甲寅旬']]) {
  const x = getXunKong(day);
  eq([x.kong.join(''), x.xunName], [kong, xun], `${day} 旬空`);
}
eq(getXunKong('辛酉').kong, ['子', '丑'], '辛酉 空子丑');
assert.throws(() => parseDayGanzhi('甲丑'), /六十甲子/); checks++;
eq(getLiushen('甲').join(''), '青龙朱雀勾陈腾蛇白虎玄武', '甲日六神');
eq(getLiushen('乙').join(''), '青龙朱雀勾陈腾蛇白虎玄武', '乙日六神');
eq(getLiushen('丙').join(''), '朱雀勾陈腾蛇白虎玄武青龙', '丙日六神');
eq(getLiushen('丁').join(''), '朱雀勾陈腾蛇白虎玄武青龙', '丁日六神');
eq(getLiushen('戊').join(''), '勾陈腾蛇白虎玄武青龙朱雀', '戊日六神');
eq(getLiushen('己').join(''), '腾蛇白虎玄武青龙朱雀勾陈', '己日六神');
eq(getLiushen('庚').join(''), '白虎玄武青龙朱雀勾陈腾蛇', '庚日六神');
eq(getLiushen('辛').join(''), '白虎玄武青龙朱雀勾陈腾蛇', '辛日六神');
eq(getLiushen('壬').join(''), '玄武青龙朱雀勾陈腾蛇白虎', '壬日六神');
eq(getLiushen('癸').join(''), '玄武青龙朱雀勾陈腾蛇白虎', '癸日六神');
for (let i = 0; i < 10; i++) eq(LIUSHEN.length, 6, '六神六个');

// ── 4. 六黄金向量逐字段快照 ─────────────────────────────────────────────────
const projLine = (l) => {
  const o = {
    position: l.position, yinYang: l.yinYang, gan: l.gan, zhi: l.zhi, ganzhi: l.ganzhi,
    wuxing: l.wuxing, liuqin: l.liuqin, liushen: l.liushen, shiYing: l.shiYing,
    void: l.void, monthState: l.monthState,
    monthRelation: l.monthRelation, monthRelationLabel: l.monthRelationLabel,
    dayRelation: l.dayRelation, dayRelationLabel: l.dayRelationLabel, flags: l.flags,
  };
  if (l.value != null) Object.assign(o, { value: l.value, valueName: l.valueName, moving: l.moving });
  if (l.fromMoving != null) o.fromMoving = l.fromMoving;
  if (l.coins != null) o.coins = l.coins;
  if (l.change != null) o.change = l.change;
  return o;
};
const projHidden = (h) => ({
  liuqin: h.liuqin, position: h.position, gan: h.gan, zhi: h.zhi, ganzhi: h.ganzhi,
  wuxing: h.wuxing, pureHexagram: h.pureHexagram, under: h.under, relation: h.relation, relationLabel: h.relationLabel,
});
const projHex = (h, isChanged) => {
  const o = {
    name: h.name, bits: h.bits, lowerTrigram: h.lowerTrigram, upperTrigram: h.upperTrigram,
    palace: h.palace, palaceElement: h.palaceElement, stage: h.stage, shi: h.shi, ying: h.ying,
    liuqinBasisPalace: h.liuqinBasisPalace, liuqinBasisPalaceElement: h.liuqinBasisPalaceElement,
    movingPositions: h.movingPositions, relations: h.relations, lines: h.lines.map(projLine),
  };
  if (!isChanged) o.hidden = h.hidden.map(projHidden);
  return o;
};
assert.equal(data.vectors.length, 6, '六向量');
const built = {};
for (const v of data.vectors) {
  assert.equal(v.coins.length, 6);
  v.coins.forEach((g, i) => { assert.equal(coinGroupToYao(g).value, v.values[i], `${v.id} 硬币与值`); });
  const chart = buildChart({ coins: v.coins, values: v.values, dayGanzhi: v.dayGanzhi, monthBranch: v.monthBranch });
  built[v.id] = chart;
  const e = v.expected;
  // meta：除生成器以外字段也逐项比对
  eq(chart.meta.dayGanzhi, v.dayGanzhi, `${v.id} 日柱`);
  eq(chart.meta.monthBranch, v.monthBranch, `${v.id} 月支`);
  eq(chart.meta.xunKong, e.meta.xunKong, `${v.id} 月空`);
  eq(chart.meta.xunName, e.meta.xunName, `${v.id} 旬`);
  eq(chart.meta.movingPositions, e.meta.movingPositions, `${v.id} 动爻`);
  eq(projHex(chart.primary, false), e.primary, `${v.id} 本卦全字段`);
  if (e.changed == null) { eq(chart.changed, null, `${v.id} 无变卦`); }
  else {
    eq(projHex(chart.changed, true), e.changed, `${v.id} 变卦全字段`);
    eq(chart.changed.liuqinBasisPalace, chart.primary.palace, `${v.id} 变卦六亲按本卦宫`);
  }
  checks++;
}

// V5 动变/回头克/伏神/变卦世应
{
  const c = built.V5;
  eq([c.primary.name, c.primary.palace, c.primary.stage, c.primary.shi, c.primary.ying], ['天风姤', '乾', '一世', 1, 4], 'V5 本卦');
  eq([c.changed.name, c.changed.palace, c.changed.stage, c.changed.shi, c.changed.ying], ['天水讼', '离', '游魂', 4, 1], 'V5 变卦自身宫/世应');
  eq(c.primary.lines[2].change, {
    position: 3, yinYang: '阴', gan: '戊', zhi: '午', ganzhi: '戊午', wuxing: '火', liuqin: '官鬼', void: false,
    relation: 'huitouKe', relationLabel: '回头克',
  }, 'V5 三爻老阳动化戊午火官鬼·回头克');
  eq([c.primary.lines[1].zhi, c.primary.lines[1].void, c.primary.lines[5].void], ['亥', true, true], 'V5 空戌亥（亥、戌两爻）');
  eq(c.primary.hidden.length, 1, 'V5 伏神 1 个');
  eq([c.primary.hidden[0].liuqin, c.primary.hidden[0].position, c.primary.hidden[0].ganzhi, c.primary.hidden[0].relationLabel], ['妻财', 2, '甲寅', '飞来生伏'], 'V5 伏神 甲寅木妻财');
  // 变卦六亲按乾金：三爻午火=官鬼、初爻寅木=妻财、二爻辰土=父母
  eq(c.changed.lines.map((l) => l.liuqin), ['妻财', '父母', '官鬼', '官鬼', '兄弟', '父母'], 'V5 变卦六亲（本宫乾金）');
}
// V6 六合
{
  const c = built.V6;
  eq([c.primary.name, c.primary.palace, c.primary.stage, c.primary.shi, c.primary.ying], ['天地否', '乾', '三世', 3, 6], 'V6 本卦');
  eq([c.primary.relations.liuHe, c.primary.relations.liuChong], [true, false], 'V6 六合非六冲');
  eq(c.meta.xunKong, ['午', '未'], 'V6 空午未');
  eq(c.primary.lines.map((l) => l.liuqin), ['父母', '官鬼', '妻财', '官鬼', '兄弟', '父母'], 'V6 六亲');
  eq(c.primary.lines.map((l) => l.liushen), ['白虎', '玄武', '青龙', '朱雀', '勾陈', '腾蛇'], 'V6 庚日六神');
}
// V1/V2 六冲
eq(built.V1.primary.relations.liuChong, true, 'V1 六冲');
eq(built.V2.primary.relations.liuChong, true, 'V2 六冲');
// V3/V4 伏神/空
eq(built.V3.primary.hidden.map((h) => h.liuqin + h.ganzhi + h.relationLabel), ['妻财戊午飞来克伏'], 'V3 伏神');
eq(built.V3.meta.xunKong, ['戌', '亥'], 'V3 空');
eq(built.V4.primary.hidden.map((h) => h.liuqin + h.ganzhi + h.relationLabel), ['官鬼己亥伏克飞'], 'V4 伏神');
eq(built.V4.meta.xunKong, ['辰', '巳'], 'V4 空');

// ── 5. 求职启发式标签：关键标签/免责声明/无概率 ─────────────────────────────
for (const v of data.vectors) {
  const a = explainJobChart(built[v.id]);
  const labels = a.signals.map((s) => s.label);
  ok(a.signals.length > 0, `${v.id} 有信号`);
  ok(a.disclaimer.includes('非概率') && a.disclaimer.includes('不等于没机会'), `${v.id} 免责声明`);
  ok(['favorable', 'caution', 'neutral', 'info'].includes(a.signals[0].tone), 'tone 合法');
  ok(!/录用概率|成功率|必成|必败|一定没戏/.test(JSON.stringify(a)), `${v.id} 不输出概率/绝对结论`);
  eq(a.useSpirits.self.position, built[v.id].primary.shi, `${v.id} 世位`);
  eq(a.useSpirits.other.position, built[v.id].primary.ying, `${v.id} 应位`);
  eq(a.useSpirits.official.liuqin, '官鬼', '用神官鬼');
  eq(a.useSpirits.parent.liuqin, '父母', '用神父母');
  if (v.id === 'V1') {
    for (const want of ['世应六冲', '本卦六冲', '官鬼失月令', '官鬼生世', '父母持世', '三合局']) ok(labels.includes(want), `V1 标签 ${want}`);
  }
  if (v.id === 'V5') for (const want of ['应生世', '官鬼临应', '官鬼月破', '官鬼日冲', '官鬼生世', '父母持世']) ok(labels.includes(want), `V5 标签 ${want}`);
  if (v.id === 'V6') for (const want of ['世应六合', '本卦六合', '官鬼旬空', '父母旬空']) ok(labels.includes(want), `V6 标签 ${want}`);
  if (v.id === 'V6') ok(a.signals.some((s) => s.id === 'shiying-liuhe' && s.tone === 'favorable'), 'V6 世应六合 favorable');
}
// 无官鬼的 V4 应提示伏神官鬼，不判死
ok(explainJobChart(built.V4).signals.some((s) => s.label === '官鬼不上卦（伏神）' && s.detail.includes('不等于没机会')), 'V4 伏神官鬼提示');

// ── 6. 输入防御与别名 ────────────────────────────────────────────────────────
assert.throws(() => buildChart({ values: [7, 7, 7], dayGanzhi: '甲子', monthBranch: '子' }), /6 个/); checks++;
assert.throws(() => buildChart({ values: [7, 7, 7, 7, 7, 5], dayGanzhi: '甲子', monthBranch: '子' }), /6\/7\/8\/9/); checks++;
assert.throws(() => buildChart({ coins: Array(6).fill(['背', '字', '字']), values: [7, 7, 7, 7, 7, 8], dayGanzhi: '甲子', monthBranch: '子' }), /不一致/); checks++;
assert.throws(() => buildChart({ values: [7, 7, 7, 7, 7, 7], dayGanzhi: '甲丑', monthBranch: '子' }), /六十甲子/); checks++;
assert.throws(() => buildChart({ values: [7, 7, 7, 7, 7, 7], dayGanzhi: '甲子', monthBranch: 'X' }), /十二地支/); checks++;
{
  const a = buildChart({ values: [7, 7, 7, 7, 7, 7], dayGanzhi: '辛酉', monthBranch: '申月' });
  eq(a.meta.monthBranch, '申', 'monthBranch 支持「申月」');
  const b = buildChart({ values: [7, 7, 7, 7, 7, 7], dayGanzhi: '辛酉', monthGanzhi: '丙申' });
  eq(b.meta.monthBranch, '申', '支持 monthGanzhi 取末字');
  eq(a.primary.bits, '111111', '全少阳 = 乾');
  eq(a.meta.dayElement, BRANCH_ELEMENT['酉'], '日辰五行取日支（酉金）');
}
// 变爻六亲按本宫：乾二爻动→同人，变卦自身宫离火，但六亲按乾金（二爻变丑土=父母，非遗子孙）
{
  const v = buildChart({ values: [7, 9, 7, 7, 7, 7], dayGanzhi: '甲子', monthBranch: '寅' });
  eq([v.primary.name, v.changed.name, v.changed.palace, v.changed.liuqinBasisPalace], ['乾为天', '天火同人', '离', '乾'], '乾二爻动→同人；变卦自宫离、六亲基准乾');
  eq(v.primary.lines[1].change.liuqin, '父母', '二爻变丑土：按乾金为父母（按离火会误为子孙）');
  eq(v.changed.lines[1].liuqin, '父母', '变卦二爻六亲按本宫');
}

console.log(`PASS: ${checks} assertions, ${data.vectors.length} golden vectors (${data.vectors.map((v) => v.id).join(', ')}), 64-hexagram table, coin/xun/liushen/shi-ying/changed-liuqin invariants, job-heuristic labels.`);
