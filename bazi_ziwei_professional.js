'use strict';
/*
 * bazi_ziwei_professional.js
 * ---------------------------------------------------------------------------
 * 八字 / 紫微斗数「专业规则层」：由 oracle_bazi_ziwei.js 在完整排盘后调用，
 * 产出 board.professional（统一 schema + 模块专属嵌套字段）。
 *
 * 纯函数、确定性、无 I/O、不联网、不读任何 data/profile。所有内容均为
 * 传统命理规则的「程序化、规则化」整理，用于文化研究与自我参考，不构成
 * 对具体人生的预测或决策建议。
 *
 * 统一 schema（与 task-96 / task-94 / task-95 约定一致）：
 *   {
 *     version: '1.0.0',
 *     title, school,
 *     sections: [{ id, title, items: [string] }],
 *     highlights: [string],
 *     notes: [string],
 *     disclaimer,
 *     // 模块专属嵌套字段（八字：geju / tiaohou；紫微：sanhe / feixing）
 *   }
 *
 * 八字口径：
 *   1) 扶抑：原样沿用旧版 favorableHeuristic 的结果，不改规则、不改字段。
 *   2) 子平格局：以月令藏干取格——本气为比劫者按建禄/阳刃/月劫论；否则
 *      透干优先（本气 > 中气 > 余气），皆不透则取本气。列候选、月令、透干、
 *      成败提醒与不确定项，不强行唯一论定。参考《子平真诠》常见取格原则，
 *      但不逐字引用、不伪造出处。
 *   3) 调候：十干×十二月主用/次用表，据公开流传的《穷通宝鉴》逐月喜用提要
 *      整理（见 TIAOHOU_TABLE）。表列用神是月令调候推荐，不是吉凶保证；
 *      流派、版本存在异说，已注明采用口径。
 *
 * 紫微口径：
 *   1) 排盘沿用 iztro default 通行版（主文件负责），本层不改排盘。
 *   2) 三合/中州通行主线：命宫、身宫、命主/身主、命宫三方四正（命/财/官/迁）、
 *      生年四化落宫、常见格局（只报命中，不硬套）。
 *   3) 飞星四化进阶：宫干十干四化表（与 iztro 生年四化表一致），飞化落宫、
 *      同宫自化、十二宫落宫统计、命/官/财/迁四重点宫位。自化仅判「同宫自化」，
 *      未细分向心/离心、生年与自化叠并、大限流年飞化。
 *   4) 明确声明：iztro default 不等于完整中州派；本实现为公开通行规则整理，
 *      非任何门派师承。
 */

// ===========================================================================
// 公共基础
// ===========================================================================

const STEMS = '甲乙丙丁戊己庚辛壬癸';
const YANG_STEMS = '甲丙戊庚壬';
const STEM_ELEMENT = {
  甲: '木', 乙: '木', 丙: '火', 丁: '火', 戊: '土',
  己: '土', 庚: '金', 辛: '金', 壬: '水', 癸: '水',
};
const GENERATES = { 木: '火', 火: '土', 土: '金', 金: '水', 水: '木' }; // 我生
const GENERATED_BY = { 木: '水', 火: '木', 土: '火', 金: '土', 水: '金' }; // 生我
const CONTROLS = { 木: '土', 火: '金', 土: '水', 金: '木', 水: '火' }; // 我克
const CONTROLLED_BY = { 木: '金', 火: '水', 土: '木', 金: '火', 水: '土' }; // 克我

// 地支藏干（本气、中气、余气）
const BRANCH_HIDDEN = {
  子: ['癸'],
  丑: ['己', '癸', '辛'],
  寅: ['甲', '丙', '戊'],
  卯: ['乙'],
  辰: ['戊', '乙', '癸'],
  巳: ['丙', '庚', '戊'],
  午: ['丁', '己'],
  未: ['己', '丁', '乙'],
  申: ['庚', '壬', '戊'],
  酉: ['辛'],
  戌: ['戊', '辛', '丁'],
  亥: ['壬', '甲'],
};
const BRANCH_CLASH = {
  子: '午', 午: '子', 丑: '未', 未: '丑', 寅: '申', 申: '寅',
  卯: '酉', 酉: '卯', 辰: '戌', 戌: '辰', 巳: '亥', 亥: '巳',
};
const BRANCH_ORDER = '寅卯辰巳午未申酉戌亥子丑';
const SEASON_BY_BRANCH = {
  寅: '春', 卯: '春', 辰: '春', 巳: '夏', 午: '夏', 未: '夏',
  申: '秋', 酉: '秋', 戌: '秋', 亥: '冬', 子: '冬', 丑: '冬',
};
const CLIMATE_BY_BRANCH = {
  寅: '初春，余寒未尽', 卯: '仲春，气温渐升', 辰: '暮春湿土，土旺湿润',
  巳: '初夏，火气渐炎', 午: '仲夏，炎热', 未: '季夏，燥热当令',
  申: '初秋，金气渐凉', 酉: '仲秋，凉燥', 戌: '季秋，燥土',
  亥: '初冬，寒气渐生', 子: '仲冬，严寒', 丑: '季冬，寒湿',
};

/** 把 0–99 的整数转成中文数字，避免说明文本里出现阿拉伯数字年份样式。 */
function cnNum(n) {
  const d = '零一二三四五六七八九';
  if (n < 10) return d[n];
  if (n === 10) return '十';
  if (n < 20) return '十' + (n % 10 ? d[n % 10] : '');
  const t = Math.floor(n / 10);
  const o = n % 10;
  return d[t] + '十' + (o ? d[o] : '');
}

function unique(arr) {
  return Array.from(new Set(arr));
}

/** 把文本中的阿拉伯数字转为中文数字（说明文本统一避免年份样式与裸数字）。 */
function cnDigits(text) {
  return String(text).replace(/\d+/g, (m) => cnNum(parseInt(m, 10)));
}

// ===========================================================================
// 八字
// ===========================================================================

/** 十神：以日干为我，看另一天干。同名同阴阳为比肩，异阴阳为劫财…… */
function tenGod(dayStem, otherStem) {
  const me = STEM_ELEMENT[dayStem];
  const o = STEM_ELEMENT[otherStem];
  const samePolarity = YANG_STEMS.includes(dayStem) === YANG_STEMS.includes(otherStem);
  if (me === o) return samePolarity ? '比肩' : '劫财';
  if (GENERATES[me] === o) return samePolarity ? '食神' : '伤官';
  if (CONTROLS[me] === o) return samePolarity ? '偏财' : '正财';
  if (GENERATED_BY[me] === o) return samePolarity ? '偏印' : '正印';
  if (CONTROLLED_BY[me] === o) return samePolarity ? '七杀' : '正官';
  return '未知';
}

const GEJU_BY_TEN_GOD = {
  正官: '正官格',
  七杀: '七杀格',
  正财: '正财格',
  偏财: '偏财格',
  正印: '正印格',
  偏印: '偏印格',
  食神: '食神格',
  伤官: '伤官格',
};
const GOD_CATEGORY = {
  比肩: '比劫', 劫财: '比劫',
  食神: '食伤', 伤官: '食伤',
  偏财: '财', 正财: '财',
  七杀: '官杀', 正官: '官杀',
  偏印: '印', 正印: '印',
};
const LU_BRANCH = {
  甲: '寅', 乙: '卯', 丙: '巳', 丁: '午', 戊: '巳',
  己: '午', 庚: '申', 辛: '酉', 壬: '亥', 癸: '子',
};
// 阳刃（羊刃）：仅阳干取刃；戊从午（子平通行口径）。
const REN_BRANCH = { 甲: '卯', 丙: '午', 戊: '午', 庚: '酉', 壬: '子' };
const ROLE_ORDER = { 本气: 0, 中气: 1, 余气: 2 };
const PILLAR_ZH = { year: '年', month: '月', day: '日', time: '时' };

const TIAOHOU_SOURCE_NOTE =
  '调候表依据公开流传的《穷通宝鉴》逐月喜用提要整理为十干×十二月主用/次用表（与维基文库《穷通宝鉴》原文及常见公开提要互校）。' +
  '不同版本、不同流派对个别格子表述有差异（如辛金寅月取己或壬、壬水丑月取丙先或丁甲并用等），本实现固定采用所载公开口径，' +
  '不称校勘定本；表列用神是月令调候推荐，不是吉凶保证。';

    // 十干×十二月调候用神表。索引按地支；primary=主用，secondary=次用，note=保留条件/分歧说明。
const TIAOHOU_TABLE = {
  甲: {
    寅: { primary: ['丙'], secondary: ['癸'], note: '丙火为主，癸水为佐' },
    卯: { primary: ['庚'], secondary: ['丙', '丁'], note: '专用庚金，无庚用丙、丁' },
    辰: { primary: ['庚'], secondary: ['丁', '壬'], note: '用庚须有丁；无庚用壬' },
    巳: { primary: ['癸'], secondary: ['丁', '庚'], note: '癸为主，次丁、庚' },
    午: { primary: ['癸'], secondary: ['丁', '庚'], note: '无癸用丁，木多取庚' },
    未: { primary: ['癸'], secondary: ['庚', '丁'], note: '上半月用癸，下半月取庚、丁（月内深浅需结合交节时刻人工判断）' },
    申: { primary: ['庚'], secondary: ['丁', '壬'], note: '先庚后丁、壬' },
    酉: { primary: ['庚'], secondary: ['丙', '丁'], note: '庚为主，丙、丁调候' },
    戌: { primary: ['庚'], secondary: ['甲'], note: '木多用庚，土多用甲（条件取用）' },
    亥: { primary: ['庚', '丁', '丙'], secondary: ['甲'], note: '用庚、丁、丙，木多用甲' },
    子: { primary: ['丁'], secondary: ['庚', '丙'], note: '丁先庚后、丙又次之' },
    丑: { primary: ['丁'], secondary: ['庚', '丙'], note: '丁为必须，次庚、丙；通寅巳佳' },
  },
  乙: {
    寅: { primary: ['丙'], secondary: ['癸'], note: '丙为主，癸略取则足' },
    卯: { primary: ['丙'], secondary: ['癸'], note: '丙为主，癸略取则足；忌强金' },
    辰: { primary: ['癸', '丙'], secondary: ['戊'], note: '癸、丙，水强用戊' },
    巳: { primary: ['癸'], secondary: [], note: '专用癸水调候' },
    午: { primary: ['癸', '丙'], secondary: [], note: '上半月癸，下半月丙癸兼用' },
    未: { primary: ['癸'], secondary: ['丙', '己'], note: '用癸，金水多取丙泄、己土制' },
    申: { primary: ['丙', '癸'], secondary: ['己'], note: '有庚取丙克、癸泄，己土为佐' },
    酉: { primary: ['癸', '丙'], secondary: ['丁'], note: '上半月癸先丙后，下半月丙先癸后；丁为参用' },
    戌: { primary: ['癸'], secondary: ['辛'], note: '先癸后辛' },
    亥: { primary: ['丙'], secondary: ['戊'], note: '专取丙用，水多兼用戊' },
    子: { primary: ['丙'], secondary: [], note: '专用丙火' },
    丑: { primary: ['丙'], secondary: [], note: '寒木专用丙火' },
  },
  丙: {
    寅: { primary: ['壬'], secondary: ['庚'], note: '壬水为主，庚为佐' },
    卯: { primary: ['壬'], secondary: ['己'], note: '先壬后己' },
    辰: { primary: ['壬'], secondary: ['甲'], note: '专用壬水，土厚以甲为佐' },
    巳: { primary: ['壬'], secondary: ['庚', '癸'], note: '先壬，次庚、癸' },
    午: { primary: ['壬', '庚'], secondary: [], note: '用壬、庚，通申者佳' },
    未: { primary: ['壬', '庚'], secondary: [], note: '用壬、庚，通申者佳' },
    申: { primary: ['壬'], secondary: ['戊'], note: '用壬，水多取戊制' },
    酉: { primary: ['壬'], secondary: ['癸'], note: '四柱丙多，壬为奇，无壬用癸' },
    戌: { primary: ['甲', '壬'], secondary: [], note: '忌土厚，甲先壬后' },
    亥: { primary: ['甲', '壬'], secondary: ['庚', '戊'], note: '用甲、壬、庚、戊' },
    子: { primary: ['壬'], secondary: ['戊', '己'], note: '用壬，水多以戊、己制' },
    丑: { primary: ['壬'], secondary: ['甲'], note: '用壬，土多取甲制' },
  },
  丁: {
    寅: { primary: ['甲', '庚'], secondary: [], note: '用甲必须兼用庚金' },
    卯: { primary: ['庚'], secondary: ['乙', '甲'], note: '庚、乙，无乙用甲' },
    辰: { primary: ['甲'], secondary: ['庚', '戊'], note: '用甲，木盛取庚、水众取戊' },
    巳: { primary: ['甲', '庚'], secondary: [], note: '用甲、庚，木多取庚先' },
    午: { primary: ['壬', '庚'], secondary: ['癸'], note: '用壬、庚，癸为参用' },
    未: { primary: ['甲', '庚'], secondary: ['壬'], note: '甲、壬、庚，用甲不可缺庚' },
    申: { primary: ['甲', '庚'], secondary: ['丙'], note: '甲、庚、丙，有巳可直取巳为用' },
    酉: { primary: ['甲', '庚'], secondary: ['丙', '戊'], note: '用甲、庚、丙、戊' },
    戌: { primary: ['甲', '庚'], secondary: ['丙', '戊'], note: '用甲、庚、丙、戊' },
    亥: { primary: ['甲'], secondary: ['庚', '戊', '癸'], note: '甲为主，庚为佐，戊、癸酌取' },
    子: { primary: ['甲'], secondary: ['庚', '戊', '癸'], note: '甲为主，庚为佐，戊、癸酌取' },
    丑: { primary: ['甲'], secondary: ['庚', '戊', '癸'], note: '甲为主，庚为佐，戊、癸酌取' },
  },
  戊: {
    寅: { primary: ['丙'], secondary: ['甲', '癸'], note: '先丙，次甲、癸，三者不可缺一' },
    卯: { primary: ['丙'], secondary: ['甲', '癸'], note: '先丙，次甲、癸，三者不可缺一' },
    辰: { primary: ['甲'], secondary: ['丙', '癸'], note: '土正当令，先甲，次丙、癸' },
    巳: { primary: ['甲'], secondary: ['丙', '癸'], note: '先甲，次丙、癸' },
    午: { primary: ['壬'], secondary: ['甲', '丙'], note: '调候为上，先壬，次甲、丙' },
    未: { primary: ['癸'], secondary: ['丙', '甲'], note: '癸水优先，次丙、甲' },
    申: { primary: ['丙'], secondary: ['癸', '甲'], note: '丙、癸、甲；土多用甲不可无癸' },
    酉: { primary: ['丙'], secondary: ['癸'], note: '丙为主，癸为佐' },
    戌: { primary: ['甲', '丙'], secondary: ['癸'], note: '甲、丙、癸；有金局者癸先' },
    亥: { primary: ['甲', '丙'], secondary: [], note: '甲、丙，二者不可缺一' },
    子: { primary: ['丙'], secondary: ['甲'], note: '丙为主，甲佐之' },
    丑: { primary: ['丙'], secondary: ['甲'], note: '丙为主，甲佐之' },
  },
  己: {
    寅: { primary: ['丙'], secondary: ['庚', '甲', '戊'], note: '丙、庚、甲；若水成局，兼用戊土' },
    卯: { primary: ['甲'], secondary: ['丙', '癸'], note: '甲、丙、癸；忌甲己合土' },
    辰: { primary: ['丙', '癸'], secondary: ['甲'], note: '丙、癸、甲；土多甲优先' },
    巳: { primary: ['癸'], secondary: ['丙'], note: '癸为主，丙佐之' },
    午: { primary: ['癸'], secondary: ['丙'], note: '癸为主，丙佐之' },
    未: { primary: ['癸'], secondary: ['丙'], note: '癸为主，丙佐之' },
    申: { primary: ['丙', '癸'], secondary: [], note: '丙、癸；庚金当令，须丙火制' },
    酉: { primary: ['丙', '癸'], secondary: ['辛'], note: '丙、癸，酌取辛金' },
    戌: { primary: ['甲', '丙'], secondary: ['癸'], note: '甲、丙、癸；甲、丙用以扶抑' },
    亥: { primary: ['丙', '甲'], secondary: ['戊'], note: '丙、甲；水旺兼用戊' },
    子: { primary: ['丙', '甲'], secondary: ['戊'], note: '丙、甲；水旺兼用戊' },
    丑: { primary: ['丙', '甲'], secondary: ['戊'], note: '丙、甲；水旺兼用戊' },
  },
  庚: {
    寅: { primary: ['戊', '甲', '丙'], secondary: ['壬'], note: '戊、甲、丙；火多用壬' },
    卯: { primary: ['丁', '甲'], secondary: ['庚', '丙'], note: '丁、甲、庚；无丁可取丙' },
    辰: { primary: ['甲', '丁'], secondary: ['壬', '癸'], note: '甲、丁；干火旺用壬，支火用癸' },
    巳: { primary: ['壬'], secondary: ['丙', '丁', '戊'], note: '用壬、丙、丁、戊' },
    午: { primary: ['壬', '癸'], secondary: ['戊', '己'], note: '壬、癸；火旺也可用戊、己' },
    未: { primary: ['丁', '甲'], secondary: [], note: '丁、甲；成土局则甲先丁后' },
    申: { primary: ['丁'], secondary: ['甲', '乙'], note: '专用丁火，无甲可用乙' },
    酉: { primary: ['丁', '甲'], secondary: ['丙'], note: '丁、甲；支中略取丙火' },
    戌: { primary: ['甲', '壬'], secondary: [], note: '甲、壬；用壬忌见己土' },
    亥: { primary: ['丁', '丙'], secondary: [], note: '用丁、丙' },
    子: { primary: ['丁', '甲', '丙'], secondary: [], note: '丁、甲、丙；丙不可缺' },
    丑: { primary: ['丁', '甲', '丙'], secondary: [], note: '丁、甲、丙；丙不可缺' },
  },
  辛: {
    寅: { primary: ['己'], secondary: ['壬', '庚'], note: '己优先，次壬、庚' },
    卯: { primary: ['壬', '甲'], secondary: [], note: '用壬、甲；忌丁透干' },
    辰: { primary: ['壬', '甲'], secondary: ['丙'], note: '壬、甲；若丙辛合，兼用丙' },
    巳: { primary: ['壬', '甲'], secondary: ['癸'], note: '壬、甲、癸；无戊为上格' },
    午: { primary: ['壬'], secondary: ['己', '癸'], note: '壬、己、癸；壬不宜旺，忌丁' },
    未: { primary: ['壬'], secondary: ['庚', '甲'], note: '壬、庚、甲；忌土旺' },
    申: { primary: ['壬'], secondary: ['甲', '戊', '癸'], note: '壬为主，次甲、戊，不忌癸水' },
    酉: { primary: ['壬'], secondary: ['甲', '丁'], note: '壬；土盛甲先，金旺兼用丁' },
    戌: { primary: ['壬', '甲'], secondary: [], note: '壬、甲；畏火旺' },
    亥: { primary: ['壬', '丙'], secondary: [], note: '用壬、丙，金清水白之格' },
    子: { primary: ['丙'], secondary: ['戊', '壬', '甲'], note: '用丙，戊、壬、甲酌用' },
    丑: { primary: ['丙'], secondary: ['戊', '壬', '己'], note: '用丙，戊、壬、己酌用' },
  },
  壬: {
    寅: { primary: ['庚', '丙'], secondary: ['戊'], note: '庚、丙；比劫重戊为先' },
    卯: { primary: ['戊'], secondary: ['辛', '庚'], note: '戊为主，次辛、庚' },
    辰: { primary: ['甲', '庚'], secondary: ['丙'], note: '甲、庚；金多兼用丙' },
    巳: { primary: ['壬', '辛'], secondary: ['庚', '癸'], note: '用壬、辛、庚、癸' },
    午: { primary: ['癸', '庚'], secondary: ['辛'], note: '癸、庚、辛；忌丁透干' },
    未: { primary: ['辛', '甲'], secondary: [], note: '辛、甲；土多甲先辛后' },
    申: { primary: ['戊', '丁'], secondary: [], note: '戊、丁，二者必须有根' },
    酉: { primary: ['甲', '癸'], secondary: [], note: '用甲、癸，水只需一位' },
    戌: { primary: ['甲', '丙'], secondary: ['戊'], note: '甲、丙、戊；有合者丙先甲' },
    亥: { primary: ['戊', '丙'], secondary: ['庚'], note: '戊、丙；木成局者庚优先' },
    子: { primary: ['戊', '丙'], secondary: [], note: '戊、丙，二者不可缺一' },
    丑: { primary: ['丙'], secondary: ['丁', '甲'], note: '上半月丙先，下半月丁甲并用' },
  },
  癸: {
    寅: { primary: ['辛', '丙'], secondary: ['庚'], note: '辛、丙；用庚者须丙庚均势' },
    卯: { primary: ['庚', '辛'], secondary: ['乙'], note: '庚、辛、乙；有合庚则庚先' },
    辰: { primary: ['丙'], secondary: ['辛', '甲'], note: '上半月用丙，下半月辛甲并用' },
    巳: { primary: ['辛'], secondary: ['庚'], note: '辛，无辛用庚' },
    午: { primary: ['庚', '辛'], secondary: ['癸'], note: '庚、辛、癸；不可见强力之丁' },
    未: { primary: ['庚', '辛'], secondary: ['癸'], note: '庚、辛、癸；不可见强力之丁' },
    申: { primary: ['丁'], secondary: ['甲'], note: '用丁，成金局者丁须有根' },
    酉: { primary: ['辛', '丙'], secondary: [], note: '辛、丙，二全者水暖金温' },
    戌: { primary: ['辛', '甲'], secondary: ['癸', '壬'], note: '辛、甲、癸、壬；忌土盛' },
    亥: { primary: ['庚', '辛'], secondary: ['戊', '丁'], note: '庚、辛；水多用戊，金多取丁' },
    子: { primary: ['庚', '辛'], secondary: ['戊', '丁'], note: '庚、辛；水多用戊，金多取丁' },
    丑: { primary: ['丙', '丁'], secondary: ['庚', '辛'], note: '丙、丁；火成局须庚辛' },
  },
};

/** 调候单元格的说明文本。 */
function tiaohouCellText(dayStem, monthBranch) {
  const c = TIAOHOU_TABLE[dayStem][monthBranch];
  return c.note || '';
}

/** 子平格局：月令取格 + 透干 + 成败提醒。 */
function buildGeju({ dayStem, monthBranch, pillars, favorable }) {
  const hidden = BRANCH_HIDDEN[monthBranch];
  const roleNames = ['本气', '中气', '余气'];
  const stemsByName = {
    year: pillars.year.stem, month: pillars.month.stem,
    day: pillars.day.stem, time: pillars.time.stem,
  };
  const transparentPillars = (stem) => ['year', 'month', 'time'].filter((k) => stemsByName[k] === stem);
  const hiddenInfo = hidden.map((stem, i) => {
    const tg = tenGod(dayStem, stem);
    const ps = transparentPillars(stem);
    return { stem, role: roleNames[i] || '余气', ten_god: tg, transparent: ps.length > 0, pillars: ps };
  });

  // 候选格：月令藏干中所有非比劫者；比劫本气另按建禄/阳刃/月劫处理。
  const candidates = [];
  for (const h of hiddenInfo) {
    if (h.ten_god === '比肩' || h.ten_god === '劫财') continue;
    candidates.push({
      name: GEJU_BY_TEN_GOD[h.ten_god],
      ten_god: h.ten_god,
      hidden_stem: h.stem,
      hidden_role: h.role,
      transparent: h.transparent,
      transparent_pillars: h.pillars,
      basis: h.transparent
        ? `月令${h.role}${h.stem}透于${h.pillars.map((p) => PILLAR_ZH[p]).join('、')}干`
        : `月令${h.role}${h.stem}未透`,
      is_selected: false,
    });
  }

  const mainQi = hiddenInfo[0];
  const mainIsBiJie = mainQi.ten_god === '比肩' || mainQi.ten_god === '劫财';
  let selected;
  if (mainIsBiJie) {
    let name;
    let basis;
    if (REN_BRANCH[dayStem] === monthBranch) {
      name = '阳刃格';
      basis = `${dayStem}日生于${monthBranch}月，月令为日主之刃（阳刃），本气${mainQi.ten_god}，按阳刃格论`;
    } else if (LU_BRANCH[dayStem] === monthBranch) {
      name = '建禄格';
      basis = `${dayStem}日生于${monthBranch}月，月令为日主之禄（建禄），本气${mainQi.ten_god}，按建禄格论`;
    } else {
      name = '月劫格';
      basis = `${dayStem}日生于${monthBranch}月，月令本气为${mainQi.ten_god}（比劫），不取正格，按月劫格论`;
    }
    selected = {
      name, ten_god: mainQi.ten_god, hidden_stem: mainQi.stem, hidden_role: '本气',
      basis, special: true,
    };
  } else {
    const transparentCands = candidates
      .filter((c) => c.transparent)
      .sort((a, b) => ROLE_ORDER[a.hidden_role] - ROLE_ORDER[b.hidden_role]);
    if (transparentCands.length > 0) {
      const c = transparentCands[0];
      selected = {
        name: c.name, ten_god: c.ten_god, hidden_stem: c.hidden_stem, hidden_role: c.hidden_role,
        basis: `月令${c.hidden_role}${c.hidden_stem}透干，取${c.name}`, special: false,
      };
    } else {
      const tg = mainQi.ten_god;
      selected = {
        name: GEJU_BY_TEN_GOD[tg], ten_god: tg, hidden_stem: mainQi.stem, hidden_role: '本气',
        basis: `月令本气${mainQi.stem}未透，按本气取${GEJU_BY_TEN_GOD[tg]}`, special: false,
      };
    }
  }
  for (const c of candidates) {
    if (c.name === selected.name && c.hidden_stem === selected.hidden_stem) c.is_selected = true;
  }

  // 十神计数：四柱天干（除日主）+ 四支藏干全部计入。
  const counts = {
    比肩: 0, 劫财: 0, 食神: 0, 伤官: 0, 偏财: 0, 正财: 0,
    七杀: 0, 正官: 0, 偏印: 0, 正印: 0,
  };
  for (const k of ['year', 'month', 'time']) counts[tenGod(dayStem, pillars[k].stem)] += 1;
  for (const k of ['year', 'month', 'day', 'time']) {
    for (const hs of BRANCH_HIDDEN[pillars[k].branch]) counts[tenGod(dayStem, hs)] += 1;
  }
  const n = (...gods) => gods.reduce((s, g) => s + counts[g], 0);
  const isWeak = favorable.verdict === '身弱';
  const isStrong = favorable.verdict === '身强';
  const chengBai = [];
  const push = (type, title, detail) => chengBai.push({ type, title, detail });

  // 通用混杂提醒
  if (counts['正官'] > 0 && counts['七杀'] > 0) {
    push('提醒', '官杀混杂', `正官与七杀并见（正官${counts['正官']}、七杀${counts['七杀']}），取格宜分主次，须看合去、制化。`);
  }
  if (counts['正财'] > 0 && counts['偏财'] > 0) {
    push('提醒', '财星混杂', `正财与偏财并见（正财${counts['正财']}、偏财${counts['偏财']}），财星取用宜分清主次。`);
  }
  if (counts['正印'] > 0 && counts['偏印'] > 0) {
    push('提醒', '印星混杂', `正印与偏印并见（正印${counts['正印']}、偏印${counts['偏印']}），印星取用宜分清主次。`);
  }
  if (counts['食神'] > 0 && counts['伤官'] > 0) {
    push('提醒', '食伤混杂', `食神与伤官并见（食神${counts['食神']}、伤官${counts['伤官']}），食伤取用宜分清主次。`);
  }

  const tg = selected.ten_god;
  if (tg === '正官') {
    if (n('正财', '偏财') > 0) push('成', '财生官', `财星${n('正财', '偏财')}见，财能生官，官格有源。`);
    if (n('正印', '偏印') > 0) push('成', '印护官', `印星${n('正印', '偏印')}见，印能护官，官格有护。`);
    if (counts['伤官'] > 0) push('败', '伤官见官', `伤官${counts['伤官']}见，与正官格构成伤官见官；须看有无印星制伤或财星通关，不宜一概断凶。`);
    if (counts['正财'] + counts['偏财'] === 0 && counts['正印'] + counts['偏印'] === 0) {
      push('提醒', '官星少生护', '财印俱不见，官星缺少生护，官格较为孤露，喜行财印之运扶助。');
    }
    if (isWeak) push('提醒', '身弱官旺', '扶抑启发式判为身弱而正官格，官旺需印比帮身，行运宜量力而行。');
  } else if (tg === '七杀') {
    if (counts['食神'] > 0) push('成', '食神制杀', `食神${counts['食神']}见，构成食神制杀；须食神有力、七杀有根方为真制。`);
    if (n('正印', '偏印') > 0) push('成', '印化杀', `印星${n('正印', '偏印')}见，构成印化杀，杀气化为生身之力。`);
    if (n('正财', '偏财') > 0 && counts['食神'] === 0 && n('正印', '偏印') === 0) {
      push('败', '财党杀', `财星${n('正财', '偏财')}见而食制、印化俱无，财反生杀，压力偏重。`);
    }
    if (isWeak && counts['食神'] === 0 && n('正印', '偏印') === 0) {
      push('败', '身弱杀旺无制化', '扶抑启发式判为身弱，七杀格既无食制、又无印化，压力较为集中，宜印比帮身之运。');
    }
    if (counts['食神'] > 0 && n('正印', '偏印') > 0) {
      push('提醒', '制化并见', '食神制杀与印化杀并见，制化两立，取用宜分主次，避免互相牵制。');
    }
  } else if (tg === '正财' || tg === '偏财') {
    if (n('食神', '伤官') > 0) push('成', '食伤生财', `食伤${n('食神', '伤官')}见，食伤生财，财格有源。`);
    if (isStrong) push('成', '身强任财', '扶抑启发式判为身强而财格，身强能任财，财星得以施展。');
    const bijie = n('比肩', '劫财');
    if (bijie >= 2) push('败', '比劫夺财', `比劫${bijie}见，比劫偏重，财星易遭分夺；若有官杀制比劫、食伤通关则转圜。`);
    else if (bijie === 1) push('提醒', '比劫分财', '比劫一见，财格略见分利之象，须看位置与制化。');
    if (isWeak) push('提醒', '财多身弱', '扶抑启发式判为身弱而财格，财旺需身任，宜印比帮身、量力而行。');
  } else if (tg === '正印' || tg === '偏印') {
    if (n('正官', '七杀') > 0) push('成', '官杀生印', `官杀${n('正官', '七杀')}见，官杀生印，印格有源。`);
    if (isWeak) push('成', '身弱得印', `扶抑启发式判为身弱，印星${n('正印', '偏印')}见，印能生身，格局与扶抑同向。`);
    if (n('正财', '偏财') > 0) push('败', '财星坏印', `财星${n('正财', '偏财')}见，印格逢财，防财坏印；若身强财旺，则另当别论。`);
    if (isStrong && n('正印', '偏印') >= 3) {
      push('提醒', '印重身旺', '扶抑启发式判为身强且印星偏重，喜财食泄秀，避免印多为滞。');
    }
  } else if (tg === '食神') {
    if (n('正财', '偏财') > 0) push('成', '食神生财', `财星${n('正财', '偏财')}见，食神生财，食神有出路。`);
    if (counts['偏印'] > 0) push('败', '枭神夺食', `偏印${counts['偏印']}见，食神格逢枭，防枭神夺食；若有财制枭则转圜。`);
    if (counts['食神'] >= 3) push('提醒', '食神偏重', `食神${counts['食神']}见，食神偏旺则转伤官之性，喜财泄、印约。`);
    if (isWeak && n('正印', '偏印') === 0) push('提醒', '身弱食泄', '扶抑启发式判为身弱而食神泄气，印比不见，宜先扶身。');
  } else if (tg === '伤官') {
    if (n('正印', '偏印') > 0) push('成', '伤官佩印', `印星${n('正印', '偏印')}见，构成伤官佩印，才气有所约束。`);
    if (n('正财', '偏财') > 0) push('成', '伤官生财', `财星${n('正财', '偏财')}见，伤官生财，才华转为实利。`);
    if (counts['正官'] > 0) push('败', '伤官见官', `正官${counts['正官']}见，伤官格构成伤官见官；须看印星制伤或财星通关。`);
    if (isWeak && n('正印', '偏印') === 0) push('提醒', '身弱伤官泄气', '扶抑启发式判为身弱而伤官泄气，印星不见，宜先扶身。');
  } else if (['建禄格', '阳刃格', '月劫格'].includes(selected.name)) {
    if (n('正官', '七杀') > 0) {
      push('成', selected.name === '阳刃格' ? '官杀制刃' : '官杀为用',
        `${selected.name}见官杀${n('正官', '七杀')}，${selected.name === '阳刃格' ? '阳刃得官杀制，刚气有所约束' : '官杀为用，禄劫有所制'}。`);
    }
    if (n('正财', '偏财') > 0) push('成', '财星为用', `财星${n('正财', '偏财')}见，${selected.name}以财为用，喜食伤生财。`);
    if (n('食神', '伤官') > 0) push('成', '食伤泄秀', `食伤${n('食神', '伤官')}见，${selected.name}以食伤泄秀，才情有出路。`);
    const bijie = n('比肩', '劫财');
    if (bijie >= 3) push('提醒', '比劫重叠', `比劫${bijie}见，禄刃格比劫偏重，喜官杀制、食伤泄、财星耗。`);
    if (selected.name === '阳刃格' && n('正官', '七杀') === 0) {
      push('提醒', '阳刃无制', '阳刃格不见官杀制刃，刚气较盛；宜行官杀或食伤财之运，不宜再助比劫。');
    }
    if (n('正官', '七杀') === 0 && n('正财', '偏财') === 0 && n('食神', '伤官') === 0) {
      push('提醒', '用神不显', '官杀、财、食伤俱不见，禄刃格用神不显，需行运引出。');
    }
  }

  // 月令逢冲
  const clashPillars = ['year', 'day', 'time'].filter((k) => pillars[k].branch === BRANCH_CLASH[monthBranch]);
  if (clashPillars.length > 0) {
    push('提醒', '月令逢冲',
      `${clashPillars.map((k) => PILLAR_ZH[k] + '支' + pillars[k].branch).join('、')}冲月令${monthBranch}，月令根气受动，格局成败需结合行运与全局调候综合看。`);
  }
  for (const c of chengBai) c.detail = cnDigits(c.detail);

  // 与扶抑的关系
  const gejuCategory = selected.special ? '比劫' : GOD_CATEGORY[selected.ten_god];
  const favGods = Array.isArray(favorable.ten_gods) ? favorable.ten_gods : [];
  const aligns = favGods.includes(gejuCategory);

  const notes = [];
  if (mainIsBiJie) {
    const transpExtras = candidates.filter((c) => c.transparent);
    notes.push(
      `月令本气为${mainQi.ten_god}，按${selected.name}立格；`
      + (transpExtras.length
        ? `月令余藏透出者：${transpExtras.map((c) => `${c.hidden_stem}（${c.ten_god}）`).join('、')}，可作格局用神参考，不另立正格。`
        : '月令余藏未见他干透出。')
    );
  }
  const transpCands = candidates.filter((c) => c.transparent);
  if (transpCands.length > 1 && !mainIsBiJie) {
    notes.push(`月令多透：${transpCands.map((c) => `${c.hidden_role}${c.hidden_stem}（${c.ten_god}）`).join('、')}；本模块按月令本气优先、其次中气/余气取主格，其余列为候选，实际取用可因合化、格局高低而权衡。`);
  }
  if (!mainIsBiJie && selected.hidden_role !== '本气' && mainQi.stem !== selected.hidden_stem) {
    notes.push(`月令本气${mainQi.stem}（${mainQi.ten_god}）未透，而${selected.hidden_role}${selected.hidden_stem}透出，按透干优先取${selected.name}。`);
  }
  notes.push('取格未计合化、从格、专旺、外格、调候取格等特殊情形；候选与成败提醒为规则化提示，不是吉凶定论。');

  return {
    method: '子平格局法·月令取格（规则化简化）',
    basis: '以月令藏干取格：本气为比劫者按建禄/阳刃/月劫论；否则透干优先（本气 > 中气 > 余气），皆不透则取本气。',
    month: {
      branch: monthBranch,
      hidden_stems: hiddenInfo.map((h) => ({
        stem: h.stem, role: h.role, ten_god: h.ten_god, transparent: h.transparent, transparent_pillars: h.pillars,
      })),
    },
    candidates,
    selected,
    cheng_bai: chengBai,
    fuyi: {
      verdict: favorable.verdict,
      elements: favorable.elements,
      ten_gods: favGods,
      geju_category: gejuCategory,
      aligns_with_fuyi: aligns,
      note: aligns
        ? '格局主线落在扶抑喜用类别内，方向较一致。'
        : '格局主线不属扶抑喜用类别；格局法重月令结构、扶抑重日主强弱，二者结论不同时宜并列参考、不可互相替代。',
    },
    notes,
    disclaimer: '格局取法与成败条款是传统子平规则的启发式整理，仅作文化参考，不构成命运、职业或人生结果的判断。',
  };
}

/** 调候：按日干×月支查表，检视主/次用在四柱天干与藏干中的见否，并与扶抑对照。 */
function buildTiaohou({ dayStem, monthBranch, pillars, favorable }) {
  const cell = TIAOHOU_TABLE[dayStem][monthBranch];
  const primary = cell.primary.slice();
  const secondary = (cell.secondary || []).slice();

  const visible = {};
  for (const k of ['year', 'month', 'day', 'time']) {
    const s = pillars[k].stem;
    visible[s] = (visible[s] || 0) + 1;
  }
  const hidden = {};
  for (const k of ['year', 'month', 'day', 'time']) {
    for (const s of BRANCH_HIDDEN[pillars[k].branch]) hidden[s] = (hidden[s] || 0) + 1;
  }
  const presence = (stem, role) => {
    const v = visible[stem] || 0;
    const h = hidden[stem] || 0;
    return {
      stem, role, element: STEM_ELEMENT[stem],
      visible: v, hidden: h, present: v > 0 || h > 0,
      level: v > 0 ? '透干' : (h > 0 ? '藏支' : '不见'),
      is_day_master: stem === dayStem,
    };
  };
  const primaryPresence = primary.map((s) => presence(s, '主用'));
  const secondaryPresence = secondary.map((s) => presence(s, '次用'));

  const mainPresent = primaryPresence.filter((p) => p.present).length;
  const mainVisible = primaryPresence.filter((p) => p.visible > 0).length;
  const secondPresent = secondaryPresence.filter((p) => p.present).length;

  let verdict;
  if (mainPresent === primary.length && mainVisible === primary.length) verdict = '主用俱透';
  else if (mainPresent === primary.length) verdict = '主用俱见（部分藏支）';
  else if (mainPresent > 0) verdict = '主用部分得见';
  else verdict = '主用不见';

  const describe = (list) => list.map((p) => (
    p.present
      ? (p.level === '透干'
        ? `${p.stem}透干${p.is_day_master ? '（日主自身）' : ''}`
        : `${p.stem}藏支${p.hidden > 1 ? '（' + p.hidden + '处）' : ''}`)
      : `${p.stem}不见`
  )).join('、');

  // 与扶抑的对照
  const tiaoElements = unique(primary.map((s) => STEM_ELEMENT[s]));
  const fuyiElements = Array.isArray(favorable.elements) ? favorable.elements.slice() : [];
  const overlap = tiaoElements.filter((e) => fuyiElements.includes(e));
  let relationKey;
  let relationText;
  if (overlap.length === 0) {
    relationKey = 'different';
    relationText = `调候主用五行（${tiaoElements.join('、')}）不在扶抑喜用（${fuyiElements.join('、')}）之内：扶抑重日主强弱，调候重月令寒暖燥湿，二者可能冲突，宜并列参考，不可机械叠加为单一用神。`;
  } else if (overlap.length === tiaoElements.length) {
    relationKey = 'same';
    relationText = `调候主用五行（${tiaoElements.join('、')}）均属扶抑喜用（${fuyiElements.join('、')}），两法方向一致，可相互印证。`;
  } else {
    relationKey = 'partial';
    relationText = `调候主用五行（${tiaoElements.join('、')}）与扶抑喜用（${fuyiElements.join('、')}）部分重叠（${overlap.join('、')}），其余需权衡寒暖燥湿与日主强弱。`;
  }

  const cautions = [
    '调候表按日干×月支查表；同一格内不同节气深浅（如某月上半月/下半月）可能另有权衡，表内备注已保留条件分歧，本模块未自动判定月内深浅。',
    '调候只论气候寒暖燥湿，不能替代扶抑与格局；三法结论不一致时并列记录，不强行合一。',
    '表列用神以天干计；本模块未展开以地支调候、合冲调候、行运调候等用法，亦未单列“忌神”字段（“忌”仅以备注文字保留）。',
  ];

  return {
    method: '调候法·《穷通宝鉴》逐月喜用提要（规则化简化）',
    source_note: TIAOHOU_SOURCE_NOTE,
    day_stem: dayStem,
    month_branch: monthBranch,
    season: SEASON_BY_BRANCH[monthBranch] || '',
    climate: CLIMATE_BY_BRANCH[monthBranch] || '',
    primary,
    secondary,
    table_note: cell.note || '',
    stem_presence: [...primaryPresence, ...secondaryPresence],
    main_present: mainPresent,
    main_visible: mainVisible,
    main_total: primary.length,
    secondary_present: secondPresent,
    secondary_total: secondary.length,
    verdict,
    assessment: {
      primary: cnDigits(describe(primaryPresence)),
      secondary: secondaryPresence.length ? cnDigits(describe(secondaryPresence)) : '无',
      conclusion: verdict,
    },
    relation_to_fuyi: {
      fuyi_verdict: favorable.verdict,
      fuyi_elements: fuyiElements,
      tiaohou_elements: tiaoElements,
      overlap,
      relation: relationKey,
      text: relationText,
    },
    cautions,
    notes: cautions.slice(),
    disclaimer: '调候是传统命理关于寒暖燥湿的规则化参考，不构成对健康、职业、婚姻或人生结果的预测或建议。',
  };
}

/** 八字专业层总装。 */
function buildBaziProfessional({ dayStem, monthBranch, pillars, favorable, yun, transit, liuriStart, liuriDays }) {
  const geju = buildGeju({ dayStem, monthBranch, pillars, favorable });
  const tiaohou = buildTiaohou({ dayStem, monthBranch, pillars, favorable });
  const sel = geju.selected;

  const fuyiItems = [
    `日主：${dayStem}（${STEM_ELEMENT[dayStem]}）。`,
    `强弱判定：${favorable.verdict}（${favorable.method}）。`,
    `扶抑喜用五行：${favorable.elements.join('、') || '无'}；喜用十神类别：${favorable.ten_gods.join('、') || '无'}。`,
    `判定依据：${cnDigits(favorable.reason)}`,
    '扶抑规则沿用旧版启发式（support_count、drain_count、月令本气加权），本轮未改动、未重新调参。',
  ];
  // 五行角色（启发式，只到五行层面）：追加在 fuyi items 末尾，不改旧 item。
  const fuyiRoles = favorable && favorable.roles ? favorable.roles : null;
  if (fuyiRoles) {
    const roleText = (k) => (Array.isArray(fuyiRoles[k]) && fuyiRoles[k].length ? fuyiRoles[k].join('、') : '无');
    fuyiItems.push(`五行角色（启发式、非定论、仅五行层面）：用神${roleText('用神')}；喜神${roleText('喜神')}；忌神${roleText('忌神')}；仇神${roleText('仇神')}；闲神${roleText('闲神')}。按扶抑喜用五行与五行生克推得（克用神者为忌神、生忌神者为仇神、其余为闲神），不是格局定论。`);
  }

  const hiddenDesc = geju.month.hidden_stems
    .map((h) => `${h.stem}·${h.ten_god}（${h.role}${h.transparent ? '，透于' + h.transparent_pillars.map((p) => PILLAR_ZH[p]).join('、') + '干' : '，未透'}）`)
    .join('；');
  const candDesc = geju.candidates.length
    ? geju.candidates.map((c) => `${c.name}（${c.hidden_role}${c.hidden_stem}${c.transparent ? '透' : '未透'}${c.is_selected ? '，取为主格' : ''}）`).join('；')
    : '月令藏干皆比劫，无正格候选';
  const gejuItems = [
    `月令：${monthBranch}；藏干十神：${hiddenDesc}。`,
    `取格口径：${geju.basis}`,
    `主格：${sel.name}（${sel.ten_god}）；依据：${sel.basis}。`,
    `候选格：${candDesc}。`,
    `与扶抑对照：${geju.fuyi.note}`,
    ...geju.notes.map((x) => `说明：${x}`),
  ];

  const chengbaiItems = geju.cheng_bai.length
    ? geju.cheng_bai.map((c) => `【${c.type}】${c.title}：${cnDigits(c.detail)}`)
    : ['按本模块规则未触发明显成格/破格提醒；仍需结合行运、调候与全局喜忌综合判断。'];
  chengbaiItems.push('说明：以上成败提醒是启发式规则检视（如伤官见官、枭神夺食、财星坏印、食神制杀等常见原则），不是对吉凶的定论。');

  const tiaoItems = [
    `日干×月令：${dayStem}日生于${monthBranch}月（${tiaohou.season}；${tiaohou.climate}）。`,
    `主用：${tiaohou.primary.join('、')}；次用：${tiaohou.secondary.join('、') || '无'}${tiaohou.table_note ? '；备注：' + tiaohou.table_note : ''}。`,
    `盘中检视：主用 ${tiaohou.assessment.primary}；次用 ${tiaohou.assessment.secondary}。`,
    `调候判断：${tiaohou.verdict}。`,
    `与扶抑关系：${tiaohou.relation_to_fuyi.text}`,
    ...tiaohou.cautions.map((x) => `说明：${x}`),
    `资料口径：${tiaohou.source_note}`,
  ];

  const crossItems = [
    '三法并参：扶抑定日主强弱，格局看月令结构，调候看寒暖燥湿；三者结论一致时仅表示不同视角相互印证，不代表概率叠加或必然应验。',
    `扶抑喜用五行：${favorable.elements.join('、')}；格局主线：${sel.name}（${geju.fuyi.geju_category}，${geju.fuyi.aligns_with_fuyi ? '与扶抑喜用同类' : '与扶抑喜用不同类'}）；调候主用五行：${tiaohou.relation_to_fuyi.tiaohou_elements.join('、')}（${tiaohou.relation_to_fuyi.relation === 'same' ? '与扶抑同向' : tiaohou.relation_to_fuyi.relation === 'partial' ? '与扶抑部分同向' : '与扶抑不同向'}）。`,
    '若三法给出的用神方向不一致，应视为不同层面的权衡，而不是简单多数表决；本模块不输出单一“总分”或吉凶等级。',
    '本模块为传统命理规则的程序化整理，仅供文化研究与自我反思，不构成对事业、财富、健康、婚恋等的预测或决策建议。',
  ];

  const highlights = [
    `扶抑启发式：${favorable.verdict}；喜用五行：${favorable.elements.join('、')}（旧规则保持）。`,
    `子平格局：${sel.name}（${sel.basis}）。`,
    `格局成败提醒：${geju.cheng_bai.length ? geju.cheng_bai.map((c) => `${c.type}·${c.title}`).join('；') : '未触发明显条款'}。`,
    `调候：${dayStem}日${monthBranch}月，主用${tiaohou.primary.join('、')}，${tiaohou.verdict}。`,
    `调候与扶抑：${tiaohou.relation_to_fuyi.relation === 'same' ? '同向' : tiaohou.relation_to_fuyi.relation === 'partial' ? '部分同向' : '不同向'}。`,
  ];

  const notes = [
    '调候表依据公开流传的《穷通宝鉴》逐月喜用提要整理为十干×十二月主用/次用表；不同版本、流派对个别格子表述有差异，本实现固定采用所载公开口径，不称校勘定本。',
    '子平格局取格为规则化简化：仅据月令藏干与四柱天干透出，未计合化、从格、专旺、外格、调候取格等特殊情形；候选与成败提醒供参考，不是吉凶定论。',
    '扶抑法完全沿用旧版 favorableHeuristic，字段与规则未改动；专业层只新增 board.professional，不修改旧 board 字段。',
    '格局成败条款为启发式规则检视，不替代专业命理师的人工判断；三法并参不表示三法互相验证为真，结论冲突时应视为不同视角。',
  ];

  // ---- 干支作用关系 / 神煞 / 岁运（追加模块；旧 sections 原样保留） ----
  const shensha = buildShensha(pillars);
  const shenshaItems = [];
  if (shensha.hits.length) {
    for (const it of shensha.items) {
      if (!it.hit) continue;
      const tg = it.targets.map((t) => `${t.pillar_zh}${t.char}`).join('、');
      shenshaItems.push(`命中：${it.name}（${it.basis}；落点：${tg}）。`);
    }
  } else {
    shenshaItems.push('十四类神煞按本模块查法均未命中（羊刃只取阳干）。');
  }
  shenshaItems.push(`说明：${shensha.school_note}`);

  const dayunLiunian = buildDayunLiunian({ dayStem, monthBranch, pillars, favorable }, { yun, transit, liuriStart, liuriDays });
  const dlItems = [];
  if (dayunLiunian.transit_year) {
    const ty = dayunLiunian.transit_year;
    dlItems.push(`流年：${cnYear(ty.year)}年（${ty.ganzhi}年），规则计分${cnInt(ty.effect.score)}分，分档「${ty.effect.level}」。`);
    dlItems.push('流年计分明细：' + ty.effect.components.map((c) => `${c.source}${c.char}属${c.element}，为${c.role}，计${cnInt(c.delta)}分`).join('；') + '。');
    if (ty.effect.relations.length) {
      dlItems.push('流年地支与原局月/日支关系：' + ty.effect.relations.map((r) => `与${r.pillar === 'month' ? '月支' : '日支'}${r.char}${r.type}`).join('、') + '（冲减一分、合加一分，每类关系至多计一次）。');
    } else {
      dlItems.push('流年地支与原局月/日支未见六冲或六合，无关系加减分。');
    }
    if (ty.relations.length) {
      dlItems.push('流年干支与原局作用关系：' + ty.relations.map((r) => r.label).join('；') + '。');
    } else {
      dlItems.push('流年干支与原局四柱未见本模块所列合冲害刑会合关系。');
    }
  } else {
    dlItems.push('未指定流年（transit_year），本次不计算流年、流月与流日；仅列大运规则计分。');
  }

  if (dayunLiunian.months && dayunLiunian.months.length) {
    const focusMonth = dayunLiunian.transit_year ? dayunLiunian.transit_year.focus_month : null;
    dlItems.push('流月（十二节气月，按五虎遁自寅月起排，以节令换月）：' + dayunLiunian.months.map((m) => {
      const star = focusMonth && focusMonth === m.index ? '【本次指定月】' : '';
      const sd = m.start_date ? `，起于${cnDateStr(m.start_date)}` : '，节气日期未提供';
      return `${star}${m.name}${m.ganzhi}（${m.start_term}${sd}，计${cnInt(m.effect.score)}分，${m.effect.level}）`;
    }).join('；') + '。');
    if (focusMonth) dlItems.push(`本次指定流月为第${cnInt(focusMonth)}个节气月，即${dayunLiunian.months[focusMonth - 1].name}（${dayunLiunian.months[focusMonth - 1].ganzhi}），已在上面标出；结构化 months 仍返回全量十二个月。`);
  } else if (dayunLiunian.transit_year) {
    dlItems.push('流月：流年有效时按规则计算十二节气月；本次未取得有效节气日期。');
  }

  if (dayunLiunian.days && dayunLiunian.days.length) {
    dlItems.push('流日（只取日期日柱）：' + dayunLiunian.days.map((d) => `${cnDateStr(d.date)}${d.ganzhi}日（计${cnInt(d.effect.score)}分，${d.effect.level}）`).join('；') + '。');
  } else if (liuriStart && Number.isInteger(liuriDays)) {
    dlItems.push('流日：输入有效时按日期日柱计算。');
  } else {
    dlItems.push('未同时提供流日起日与天数，本次不计算流日。');
  }

  if (dayunLiunian.dayun.length) {
    dlItems.push('大运（运柱干支按流年同法对原局规则计分）：' + dayunLiunian.dayun.map((d) => `第${cnInt(d.index)}步${d.ganzhi}（${d.start_year ? cnYear(d.start_year) + '年起' : '起年未详'}，${d.start_age !== null && d.start_age !== undefined ? cnInt(d.start_age) + '岁起' : '起龄未详'}，计${cnInt(d.effect.score)}分，${d.effect.level}）`).join('；') + '。');
  } else {
    dlItems.push('大运：本盘未取得可用大运列表。');
  }
  dlItems.push(`口径：${dayunLiunian.notes.join(' ')}`);
  dlItems.push('边界：以上为固定规则下的规则化计分与分档，非吉凶定论，不构成预测，也不构成职业、财富、健康或婚恋建议。');

  return {
    version: '1.0.0',
    title: '八字专业规则分析（扶抑 · 子平格局 · 调候）',
    school: '扶抑法（简化启发式） + 子平格局法（月令取格） + 调候法（《穷通宝鉴》逐月喜用提要）三法并参；规则化文化参考，非师承定本',
    sections: [
      { id: 'fuyi', title: '一、扶抑法（沿用旧规则）', items: fuyiItems },
      { id: 'geju', title: '二、子平格局（月令取格 · 透干 · 候选）', items: gejuItems },
      { id: 'geju-chengbai', title: '三、格局成败提醒', items: chengbaiItems },
      { id: 'tiaohou', title: '四、调候用神（十干 × 十二月）', items: tiaoItems },
      { id: 'cross', title: '五、三法合参与边界', items: crossItems },
      { id: 'shensha', title: '神煞（按常用查法，只报命中）', items: shenshaItems },
      { id: 'dayun-liunian', title: '大运 · 流年 · 流月 · 流日', items: dlItems },
    ],
    highlights,
    notes,
    disclaimer: '本分析为传统命理规则的程序化整理，仅用于文化研究与自我反思，不构成对事业、财富、健康、婚恋等的预测或决策建议；请勿据此作出重大决定。',
    geju,
    tiaohou,
    shensha,
    fuyi_roles: fuyiRoles,
    dayun_liunian: dayunLiunian,
  };
}

/** 八字：大运/流年/流月/流日以外的干支关系与神煞等纯函数统一导出。 */


// ===========================================================================
// 八字进阶：干支作用关系 / 神煞 / 五行角色 / 岁运（全部为规则化固定表）
// ===========================================================================

const CN_NUM_CHARS = ['零', '一', '二', '三', '四', '五', '六', '七', '八', '九'];
const CN_YEAR_CHARS = ['〇', '一', '二', '三', '四', '五', '六', '七', '八', '九'];

/** 任意整数转中文数字（负数加“负”）；用于文案避免阿拉伯数字。 */
function cnInt(n) {
  n = Math.trunc(Number(n) || 0);
  if (n < 0) return '负' + cnInt(-n);
  if (n < 10) return CN_NUM_CHARS[n];
  if (n < 20) return '十' + (n % 10 ? CN_NUM_CHARS[n % 10] : '');
  if (n < 100) return CN_NUM_CHARS[Math.floor(n / 10)] + '十' + (n % 10 ? CN_NUM_CHARS[n % 10] : '');
  if (n < 1000) {
    const h = Math.floor(n / 100);
    const r = n % 100;
    return CN_NUM_CHARS[h] + '百' + (r === 0 ? '' : (r < 10 ? '零' + CN_NUM_CHARS[r] : cnInt(r)));
  }
  return String(n).split('').map((d) => CN_NUM_CHARS[Number(d)] || d).join('');
}
/** 年份按逐位中文数字（二〇二六）。 */
function cnYear(n) {
  return String(Math.abs(Math.trunc(Number(n) || 0))).split('').map((d) => CN_YEAR_CHARS[Number(d)]).join('');
}
/** 'YYYY-MM-DD' → 二〇二六年二月四日（纯字符串拆分，不依赖 Date）。 */
function cnDateStr(str) {
  if (typeof str !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(str)) return '日期未提供';
  const [y, m, d] = str.split('-').map(Number);
  return `${cnYear(y)}年${cnInt(m)}月${cnInt(d)}日`;
}

const PILLAR_ZH_EXT = { year: '年', month: '月', day: '日', time: '时', transit: '流年' };
const FOUR_POSITIONS = ['year', 'month', 'day', 'time'];
const FIVE_ELEMENTS = ['木', '火', '土', '金', '水'];
const BRANCH_ELEMENT_MAP = {
  子: '水', 丑: '土', 寅: '木', 卯: '木', 辰: '土', 巳: '火',
  午: '火', 未: '土', 申: '金', 酉: '金', 戌: '土', 亥: '水',
};

const STEM_WUHE = [
  { chars: ['甲', '己'], result: '土', label: '甲己合土' },
  { chars: ['乙', '庚'], result: '金', label: '乙庚合金' },
  { chars: ['丙', '辛'], result: '水', label: '丙辛合水' },
  { chars: ['丁', '壬'], result: '木', label: '丁壬合木' },
  { chars: ['戊', '癸'], result: '火', label: '戊癸合火' },
];
const STEM_CHONG_PAIRS = [['甲', '庚'], ['乙', '辛'], ['丙', '壬'], ['丁', '癸']];
const BRANCH_LIUHE_PAIRS = [['子', '丑'], ['寅', '亥'], ['卯', '戌'], ['辰', '酉'], ['巳', '申'], ['午', '未']];
const BRANCH_LIUCHONG_PAIRS = [['子', '午'], ['丑', '未'], ['寅', '申'], ['卯', '酉'], ['辰', '戌'], ['巳', '亥']];
const BRANCH_LIUHAI_PAIRS = [['子', '未'], ['丑', '午'], ['寅', '巳'], ['卯', '辰'], ['申', '亥'], ['酉', '戌']];
const SANHE_GROUPS = [
  { chars: ['申', '子', '辰'], element: '水' },
  { chars: ['亥', '卯', '未'], element: '木' },
  { chars: ['寅', '午', '戌'], element: '火' },
  { chars: ['巳', '酉', '丑'], element: '金' },
];
const SANHUI_GROUPS = [
  { chars: ['寅', '卯', '辰'], element: '木' },
  { chars: ['巳', '午', '未'], element: '火' },
  { chars: ['申', '酉', '戌'], element: '金' },
  { chars: ['亥', '子', '丑'], element: '水' },
];
const XING_GROUPS = [
  { chars: ['寅', '巳', '申'], name: '无恩之刑（寅巳申）' },
  { chars: ['丑', '戌', '未'], name: '恃势之刑（丑戌未）' },
  { chars: ['子', '卯'], name: '无礼之刑（子卯）' },
];
const SELF_XING_BRANCHES = ['辰', '午', '酉', '亥'];

function pairMatches(a, b, pair) {
  return (a === pair[0] && b === pair[1]) || (a === pair[1] && b === pair[0]);
}

function buildGanzhiRelationsInternal(pillars, positions, onlyInvolvingTransit) {
  const items = [];
  const pz = (p) => PILLAR_ZH_EXT[p] || p;
  const stemMember = (p) => ({ pillar: p, pillar_zh: pz(p) + '干', char: pillars[p].stem });
  const branchMember = (p) => ({ pillar: p, pillar_zh: pz(p) + '支', char: pillars[p].branch });
  const membersDesc = (members) => members.map((m) => `${m.pillar_zh}${m.char}`).join('、');

  // 天干五合
  for (let i = 0; i < positions.length; i++) {
    for (let j = i + 1; j < positions.length; j++) {
      const a = pillars[positions[i]].stem, b = pillars[positions[j]].stem;
      for (const rule of STEM_WUHE) {
        if (pairMatches(a, b, rule.chars)) {
          items.push({
            type: '天干五合',
            label: `${pz(positions[i])}干${a}与${pz(positions[j])}干${b}合（${rule.label}，只论合不判化）`,
            members: [stemMember(positions[i]), stemMember(positions[j])],
            note: '只论天干五合，不判化气',
          });
        }
      }
    }
  }
  // 天干相冲
  for (let i = 0; i < positions.length; i++) {
    for (let j = i + 1; j < positions.length; j++) {
      const a = pillars[positions[i]].stem, b = pillars[positions[j]].stem;
      if (STEM_CHONG_PAIRS.some((pr) => pairMatches(a, b, pr))) {
        items.push({
          type: '天干相冲',
          label: `${pz(positions[i])}干${a}与${pz(positions[j])}干${b}相冲（${a}${b}相冲）`,
          members: [stemMember(positions[i]), stemMember(positions[j])],
        });
      }
    }
  }
  // 地支六合 / 六冲 / 六害
  const branchPairTypes = [
    ['地支六合', BRANCH_LIUHE_PAIRS, '六合', '合'],
    ['地支六冲', BRANCH_LIUCHONG_PAIRS, '六冲', '冲'],
    ['地支六害', BRANCH_LIUHAI_PAIRS, '六害', '害'],
  ];
  for (const [type, pairs, _pairName, labelWord] of branchPairTypes) {
    for (let i = 0; i < positions.length; i++) {
      for (let j = i + 1; j < positions.length; j++) {
        const a = pillars[positions[i]].branch, b = pillars[positions[j]].branch;
        if (pairs.some((pr) => pairMatches(a, b, pr))) {
          items.push({
            type,
            label: `${pz(positions[i])}支${a}与${pz(positions[j])}支${b}${labelWord === '合' ? '相合' : labelWord === '冲' ? '相冲' : '相害'}（${a}${b}${labelWord}）`,
            members: [branchMember(positions[i]), branchMember(positions[j])],
          });
        }
      }
    }
  }
  // 三合 / 半合、三会 / 半会：三支齐全只报合局/会局，不再报半合/半会。
  const collectGroups = (groups, typeFull, typeHalf, kindWord) => {
    for (const g of groups) {
      const presentPositions = positions.filter((p) => g.chars.includes(pillars[p].branch));
      const presentChars = g.chars.filter((c) => positions.some((p) => pillars[p].branch === c));
      if (presentChars.length === 3) {
        const members = presentPositions.map(branchMember);
        const missing = [];
        items.push({
          type: typeFull,
          label: `地支${typeFull === '三合' ? '三合' : '三会'}${g.element}${typeFull === '三合' ? '局' : '方'}：${g.chars.join('')}全（${membersDesc(members)}）`,
          members,
          note: `${kindWord}${g.element}：${g.chars.join('')}`,
        });
      } else if (presentChars.length === 2) {
        const missingChars = g.chars.filter((c) => !presentChars.includes(c));
        const members = positions.filter((p) => presentChars.includes(pillars[p].branch)).map(branchMember);
        items.push({
          type: typeHalf,
          label: `地支${typeHalf === '半合' ? '半合' : '半会'}${g.element}${typeHalf === '半合' ? '局' : '方'}：${presentChars.join('')}（${g.chars.join('')}缺${missingChars.join('')}；${membersDesc(members)}）`,
          members,
          note: `${typeHalf}${g.element}：${g.chars.join('')}缺${missingChars.join('')}`,
        });
      }
    }
  };
  collectGroups(SANHE_GROUPS, '三合', '半合', '三合');
  collectGroups(SANHUI_GROUPS, '三会', '半会', '三会');

  // 相刑：寅巳申、丑戌未两两相见即报相刑（三支齐聚时为三条两两）；子卯无礼之刑。
  for (const g of XING_GROUPS) {
    for (let a = 0; a < g.chars.length; a++) {
      for (let b = a + 1; b < g.chars.length; b++) {
        const ca = g.chars[a], cb = g.chars[b];
        for (let i = 0; i < positions.length; i++) {
          for (let j = i + 1; j < positions.length; j++) {
            const ba = pillars[positions[i]].branch, bb = pillars[positions[j]].branch;
            if ((ba === ca && bb === cb) || (ba === cb && bb === ca)) {
              items.push({
                type: '相刑',
                label: `${pz(positions[i])}支${ba}与${pz(positions[j])}支${bb}相刑（${ca}${cb}相刑，${g.name}）`,
                members: [branchMember(positions[i]), branchMember(positions[j])],
                note: g.name,
              });
            }
          }
        }
      }
    }
  }
  // 自刑：同一地支在柱中出现两次及以上（只考虑不同柱）。
  for (const c of SELF_XING_BRANCHES) {
    const mpos = positions.filter((p) => pillars[p].branch === c);
    if (mpos.length >= 2) {
      const members = mpos.map(branchMember);
      items.push({
        type: '自刑',
        label: `地支自刑：${membersDesc(members)}同支${c}自刑（${c}${c}自刑）`,
        members,
        note: `${c}${c}自刑`,
      });
    }
  }

  if (onlyInvolvingTransit) {
    return items.filter((it) => it.members.some((m) => m.pillar === 'transit'));
  }
  return items;
}

/** 八字：干支作用关系（只论合冲害刑会合，不判化）。 */
function buildGanzhiRelations(pillars) {
  const items = buildGanzhiRelationsInternal(pillars, FOUR_POSITIONS, false);
  const summary_text = items.length
    ? `共检出${cnInt(items.length)}项干支作用关系（只论合、冲、害、刑、会、合，不判化气，也不据此直接论吉凶）。`
    : '四柱间未见本模块所列干支合冲害刑会合关系（只论关系，不判化）。';
  return { items, summary_text };
}

/** 八字：神煞（十四类，按常用查法固定规则；全部列出并标 hit，只报命中）。 */
function buildShensha(pillars) {
  const TIANYI = { 甲: ['丑', '未'], 戊: ['丑', '未'], 庚: ['丑', '未'], 乙: ['子', '申'], 己: ['子', '申'], 丙: ['亥', '酉'], 丁: ['亥', '酉'], 壬: ['卯', '巳'], 癸: ['卯', '巳'], 辛: ['午', '寅'] };
  const WENCHANG = { 甲: '巳', 乙: '午', 丙: '申', 丁: '酉', 戊: '申', 己: '酉', 庚: '亥', 辛: '子', 壬: '寅', 癸: '卯' };
  const LUSHEN = { 甲: '寅', 乙: '卯', 丙: '巳', 丁: '午', 戊: '巳', 己: '午', 庚: '申', 辛: '酉', 壬: '亥', 癸: '子' };
  const YANGREN = { 甲: '卯', 丙: '午', 戊: '午', 庚: '酉', 壬: '子' };
  const groupOf = (zhi) => Object.keys(TAOHUA_GROUPS).find((g) => g.includes(zhi)) || null;
  const TAOHUA_GROUPS = { 寅午戌: '卯', 申子辰: '酉', 巳酉丑: '午', 亥卯未: '子' };
  const YIMA_GROUPS = { 寅午戌: '申', 申子辰: '寅', 巳酉丑: '亥', 亥卯未: '巳' };
  const HUAGAI_GROUPS = { 寅午戌: '戌', 申子辰: '辰', 巳酉丑: '丑', 亥卯未: '未' };
  const JIANGXING_GROUPS = { 寅午戌: '午', 申子辰: '子', 巳酉丑: '酉', 亥卯未: '卯' };
  const JIESHA_GROUPS = { 寅午戌: '亥', 申子辰: '巳', 巳酉丑: '寅', 亥卯未: '申' };
  const WANGSHEN_GROUPS = { 寅午戌: '巳', 申子辰: '亥', 巳酉丑: '申', 亥卯未: '寅' };
  const TIANDE = { 寅: '丁', 卯: '申', 辰: '壬', 巳: '辛', 午: '亥', 未: '甲', 申: '癸', 酉: '寅', 戌: '丙', 亥: '乙', 子: '巳', 丑: '庚' };
  const YUEDE_GROUPS = { 寅午戌: '丙', 申子辰: '壬', 亥卯未: '甲', 巳酉丑: '庚' };
  const KUIGANG = ['庚辰', '庚戌', '壬辰', '戊戌'];

  const foundBranches = (chars) => {
    const out = [];
    for (const p of FOUR_POSITIONS) {
      const b = pillars[p].branch;
      if (chars.includes(b)) out.push({ pillar: p, pillar_zh: PILLAR_ZH[p] + '支', position: 'branch', char: b });
    }
    return out;
  };
  const foundStems = (chars) => {
    const out = [];
    for (const p of FOUR_POSITIONS) {
      const st = pillars[p].stem;
      if (chars.includes(st)) out.push({ pillar: p, pillar_zh: PILLAR_ZH[p] + '干', position: 'stem', char: st });
    }
    return out;
  };
  const mkStemItem = (id, name, targets, basis) => ({ id, name, hit: targets.length > 0, basis, targets });
  const dayStem = pillars.day.stem;
  const items = [];

  // 1 天乙贵人（日干）
  {
    const targetsChars = TIANYI[dayStem] || [];
    const targets = foundBranches(targetsChars);
    items.push(mkStemItem('tianyi', '天乙贵人', targets,
      `以日干${dayStem}查：甲戊庚见丑未、乙己见子申、丙丁见亥酉、壬癸见卯巳、辛见午寅；${dayStem}日见${targetsChars.join('、')}`));
  }
  // 2 文昌贵人（日干）
  {
    const ch = WENCHANG[dayStem];
    const targets = ch ? foundBranches([ch]) : [];
    items.push(mkStemItem('wenchang', '文昌贵人', targets, `以日干${dayStem}查：甲巳乙午丙申丁酉戊申己酉庚亥辛子壬寅癸卯；${dayStem}日见${ch || '无'}`));
  }
  // 3 禄神（日干）
  {
    const ch = LUSHEN[dayStem];
    const targets = ch ? foundBranches([ch]) : [];
    items.push(mkStemItem('lushen', '禄神', targets, `以日干${dayStem}查：甲禄寅、乙禄卯、丙戊禄巳、丁己禄午、庚禄申、辛禄酉、壬禄亥、癸禄子；${dayStem}日禄在${ch || '无'}`));
  }
  // 4 羊刃（仅阳干）
  {
    const isYang = YANG_STEMS.includes(dayStem);
    if (isYang) {
      const ch = YANGREN[dayStem];
      const targets = ch ? foundBranches([ch]) : [];
      items.push(mkStemItem('yangren', '羊刃', targets, `以日干${dayStem}（阳干）查：甲卯、丙午、戊午、庚酉、壬子；${dayStem}日刃在${ch}`));
    } else {
      items.push(mkStemItem('yangren', '羊刃', [], `日干${dayStem}为阴干；羊刃只取阳干（甲卯、丙午、戊午、庚酉、壬子），阴干不查。`));
    }
  }
  // 5-10 以年支或日支查
  const yb = pillars.year.branch, db = pillars.day.branch;
  const addBranchSha = (id, name, table) => {
    const tg = groupOf(yb), dg = groupOf(db);
    const ty = tg ? table[tg] : null, td = dg ? table[dg] : null;
    const targets = foundBranches(unique([ty, td].filter(Boolean)));
    items.push({
      id, name, hit: targets.length > 0,
      basis: `以年支${yb}、日支${db}查：年支属${tg || '无'}→${ty || '无'}，日支属${dg || '无'}→${td || '无'}；年支或日支任一命中即算`,
      targets,
    });
  };
  addBranchSha('taohua', '桃花', TAOHUA_GROUPS);
  addBranchSha('yima', '驿马', YIMA_GROUPS);
  addBranchSha('huagai', '华盖', HUAGAI_GROUPS);
  addBranchSha('jiangxing', '将星', JIANGXING_GROUPS);
  addBranchSha('jiesha', '劫煞', JIESHA_GROUPS);
  addBranchSha('wangshen', '亡神', WANGSHEN_GROUPS);
  // 11 魁罡（日柱）
  {
    const gz = pillars.day.ganzhi || `${pillars.day.stem}${pillars.day.branch}`;
    const hit = KUIGANG.includes(gz);
    const targets = hit ? [{ pillar: 'day', pillar_zh: '日柱', position: 'pillar', char: gz }] : [];
    items.push(mkStemItem('kuigang', '魁罡', targets, `以日柱查：庚辰、庚戌、壬辰、戊戌为魁罡；本盘日柱${gz}`));
  }
  // 12 天德贵人（月支）
  {
    const mb = pillars.month.branch;
    const ch = TIANDE[mb] || null;
    let targets = [];
    if (ch) targets = STEMS.includes(ch) ? foundStems([ch]) : foundBranches([ch]);
    items.push(mkStemItem('tiande', '天德贵人', targets, `以月支${mb}查：寅丁、卯申、辰壬、巳辛、午亥、未甲、申癸、酉寅、戌丙、亥乙、子巳、丑庚；${mb}月见${ch || '无'}（查四柱天干与地支）`));
  }
  // 13 月德贵人（月支查天干）
  {
    const mb = pillars.month.branch;
    const group = Object.keys(YUEDE_GROUPS).find((g) => g.includes(mb)) || null;
    const ch = group ? YUEDE_GROUPS[group] : null;
    const targets = ch ? foundStems([ch]) : [];
    items.push(mkStemItem('yuede', '月德贵人', targets, `以月支${mb}查：寅午戌见丙、申子辰见壬、亥卯未见甲、巳酉丑见庚；${mb}月属${group || '无'}，见${ch || '无'}（查四柱天干）`));
  }
  // 14 空亡（日柱/年柱旬空）
  {
    const parseXK = (v) => {
      if (Array.isArray(v)) return v.filter((x) => typeof x === 'string' && x.length === 1);
      if (typeof v === 'string') return v.split('').filter((x) => '子丑寅卯辰巳午未申酉戌亥'.includes(x));
      return [];
    };
    const dayXK = parseXK(pillars.day.xun_kong);
    const yearXK = parseXK(pillars.year.xun_kong);
    const empties = unique([...dayXK, ...yearXK]);
    const targets = foundBranches(empties);
    items.push(mkStemItem('kongwang', '空亡', targets,
      `日柱旬空：${dayXK.join('、') || '未知'}；年柱旬空：${yearXK.join('、') || '未知'}；列出日柱与年柱旬空支，并标出其中在四柱地支出现者（空亡支在四柱地支中见${targets.length ? targets.map((t) => t.pillar_zh + t.char).join('、') : '零处'}）`));
  }

  const hits = items.filter((x) => x.hit).map((x) => x.name);
  return {
    school_note: '神煞为传统命理的归纳性标签，查法流派不一；本模块按常用查法固定规则列出十四类，全部神煞同时列出 hit 状态，只报命中项，仅供文化参考，不构成吉凶断语或预测。',
    items,
    hits,
  };
}

/** 八字：流年干支（纯算术）。流年以立春为界，本函数给该公历年立春后的流年干支。 */
function yearGanzhi(year) {
  if (!Number.isInteger(year)) throw new Error('year 必须是整数');
  const gan = STEMS[((year - 4) % 10 + 10) % 10];
  const zhi = '子丑寅卯辰巳午未申酉戌亥'[((year - 4) % 12 + 12) % 12];
  return { year, gan, zhi, ganzhi: gan + zhi };
}

function rolesForChart(chart) {
  if (chart && chart.roles && Array.isArray(chart.roles.用神)) return chart.roles;
  if (chart && chart.favorable && chart.favorable.roles && Array.isArray(chart.favorable.roles.用神)) return chart.favorable.roles;
  const els = (chart && chart.favorable && Array.isArray(chart.favorable.elements)) ? chart.favorable.elements : [];
  const use = els[0];
  if (!use) return { rule: '扶抑五行角色启发式（非格局定论）', 用神: [], 喜神: [], 忌神: [], 仇神: [], 闲神: FIVE_ELEMENTS.slice() };
  const ji = [CONTROLLED_BY[use]];
  const chou = [GENERATED_BY[ji[0]]];
  const used = new Set([use, ...els.slice(1), ...ji, ...chou]);
  return {
    rule: '扶抑五行角色启发式（非格局定论）',
    用神: [use],
    喜神: els.slice(1),
    忌神: ji,
    仇神: chou,
    闲神: FIVE_ELEMENTS.filter((e) => !used.has(e)),
  };
}

function roleOfElement(el, roles) {
  for (const r of ['用神', '喜神', '忌神', '仇神', '闲神']) {
    if (Array.isArray(roles[r]) && roles[r].includes(el)) return r;
  }
  return null;
}

const TRANSIT_WEIGHTS = { 用神: 2, 喜神: 1, 忌神: -2, 仇神: -1, 闲神: 0 };

/** 八字：流年/大运/流月/流日规则化计分（偏吉/偏凶仅为规则分档，不是吉凶定论）。 */
function transitEffect(gan, zhi, chart, strength) {
  const roles = rolesForChart(chart || {});
  const weights = { ...TRANSIT_WEIGHTS };
  if (strength && typeof strength === 'object') {
    for (const k of Object.keys(weights)) {
      if (typeof strength[k] === 'number') weights[k] = strength[k];
    }
  }
  const components = [];
  const addComponent = (source, char, element) => {
    const role = roleOfElement(element, roles);
    const delta = role ? weights[role] : 0;
    components.push({ source, char, element, role: role || '无', delta });
    return delta;
  };
  let score = 0;
  score += addComponent('流年天干', gan, STEM_ELEMENT[gan] || null);
  score += addComponent('流年地支', zhi, BRANCH_ELEMENT_MAP[zhi] || null);

  const pillars = (chart && chart.pillars) || {};
  const monthBranch = (chart && chart.monthBranch) || (pillars.month && pillars.month.branch) || null;
  const dayBranch = (pillars.day && pillars.day.branch) || null;
  const relations = [];
  let hasChong = false;
  let hasHe = false;
  for (const [pillar, pb] of [['month', monthBranch], ['day', dayBranch]]) {
    if (!pb) continue;
    if (BRANCH_LIUCHONG_PAIRS.some((pr) => pairMatches(zhi, pb, pr))) {
      hasChong = true;
      relations.push({ type: '冲', pillar, char: pb });
    }
    if (BRANCH_LIUHE_PAIRS.some((pr) => pairMatches(zhi, pb, pr))) {
      hasHe = true;
      relations.push({ type: '合', pillar, char: pb });
    }
  }
  if (hasChong) score -= 1; // 每类关系至多一次：冲任一原局月/日支 −1
  if (hasHe) score += 1; // 每类关系至多一次：合任一原局月/日支 +1

  let level;
  if (score >= 3) level = '吉';
  else if (score >= 1) level = '偏吉';
  else if (score <= -3) level = '凶';
  else if (score <= -1) level = '偏凶';
  else level = '平';

  return {
    gan, zhi, score, level, components, relations,
    rule_note: '按固定规则计分：流年（运柱）天干、地支五行各按角色计分，用神加二、喜神加一、忌神减二、仇神减一、闲神零；运支与原局月支或日支六冲任一减一、六合任一加一（冲、合每类关系至多计一次）。偏吉/偏凶仅为规则分档，不是吉凶定论，不构成预测。',
  };
}

/** 八字：流年干支对原局四柱的作用关系（把流年视作额外一柱 transit）。 */
function transitRelations(gan, zhi, pillars) {
  const ext = { ...pillars, transit: { stem: gan, branch: zhi, ganzhi: `${gan}${zhi}` } };
  return buildGanzhiRelationsInternal(ext, [...FOUR_POSITIONS, 'transit'], true);
}

function normalizeGanzhiInput(input) {
  if (typeof input === 'number') {
    const g = yearGanzhi(input);
    return { year: g.year, gan: g.gan, zhi: g.zhi, ganzhi: g.ganzhi };
  }
  if (input && typeof input === 'object') {
    if (typeof input.ganzhi === 'string' && input.ganzhi.length >= 2) {
      const gz = input.ganzhi;
      return { year: input.year !== undefined ? input.year : null, gan: input.gan || gz[0], zhi: input.zhi || gz[1], ganzhi: gz };
    }
    if (input.gan && input.zhi) {
      return { year: input.year !== undefined ? input.year : null, gan: input.gan, zhi: input.zhi, ganzhi: `${input.gan}${input.zhi}` };
    }
    if (typeof input.year === 'number') {
      const g = yearGanzhi(input.year);
      return { year: g.year, gan: g.gan, zhi: g.zhi, ganzhi: g.ganzhi };
    }
  }
  throw new Error('无效的干支输入：应为公历年份数字或 {gan,zhi,ganzhi}');
}

/** 八字：流年（单年）规则化计分与关系。 */
function buildLiunian(ganZhiInput, chart) {
  const g = normalizeGanzhiInput(ganZhiInput);
  const aus = transitEffect(g.gan, g.zhi, chart);
  return {
    year: g.year,
    ganzhi: g.ganzhi,
    gan: g.gan,
    zhi: g.zhi,
    effect: { gan: aus.gan, zhi: aus.zhi, score: aus.score, level: aus.level, components: aus.components, relations: aus.relations, rule_note: aus.rule_note },
    relations: transitRelations(g.gan, g.zhi, chart.pillars || {}),
  };
}

/** 八字：流月十二节气月（五虎遁起月干，月支固定寅…丑）。 */
function buildLiuyue(ganZhiInput, chart, monthStarts) {
  const g = normalizeGanzhiInput(ganZhiInput);
  const START_STEM = { 甲: 2, 己: 2, 乙: 4, 庚: 4, 丙: 6, 辛: 6, 丁: 8, 壬: 8, 戊: 0, 癸: 0 };
  const startIdx = START_STEM[g.gan];
  const branches = ['寅', '卯', '辰', '巳', '午', '未', '申', '酉', '戌', '亥', '子', '丑'];
  const terms = ['立春', '惊蛰', '清明', '立夏', '芒种', '小暑', '立秋', '白露', '寒露', '立冬', '大雪', '小寒'];
  const starts = Array.isArray(monthStarts) ? monthStarts : [];
  const out = [];
  for (let i = 0; i < 12; i++) {
    const zhi = branches[i];
    const gan = STEMS[(startIdx + i) % 10];
    const entry = starts[i];
    let startDate = null;
    if (typeof entry === 'string') startDate = entry;
    else if (entry && typeof entry === 'object') startDate = entry.date || entry.start_date || null;
    const aus = transitEffect(gan, zhi, chart);
    out.push({
      index: i + 1,
      name: `${zhi}月`,
      start_term: terms[i],
      start_date: startDate,
      note: startDate ? null : '未提供节气日期，start_date 留空；start_term 仍按十二节令名次列出。',
      gan, zhi, ganzhi: gan + zhi,
      effect: { gan: aus.gan, zhi: aus.zhi, score: aus.score, level: aus.level, components: aus.components, relations: aus.relations, rule_note: aus.rule_note },
      relations: transitRelations(gan, zhi, chart.pillars || {}),
    });
  }
  return out;
}

/** 八字：流日（接受已排好的 [{date,ganzhi,gan,zhi}]，最多取前 31 天）。 */
function buildLiuri(days, chart) {
  const list = Array.isArray(days) ? days.slice(0, 31) : [];
  return list.map((d) => {
    const gz = d.ganzhi || `${d.gan || ''}${d.zhi || ''}`;
    const gan = d.gan || gz[0];
    const zhi = d.zhi || gz[1];
    const aus = transitEffect(gan, zhi, chart);
    return {
      date: d.date,
      ganzhi: gz, gan, zhi,
      effect: { gan: aus.gan, zhi: aus.zhi, score: aus.score, level: aus.level, components: aus.components, relations: aus.relations, rule_note: aus.rule_note },
      relations: transitRelations(gan, zhi, chart.pillars || {}),
    };
  });
}

/** 八字：大运、流年、流月、流日总装数据（结构化）。 */
function buildDayunLiunian(chart, { yun, transit, liuriStart, liuriDays } = {}) {
  const chartForScore = { ...chart, roles: rolesForChart(chart) };
  const notes = [
    '规则化计分：大运、流年、流月、流日的天干、地支五行各按角色计分（用神加二、喜神加一、忌神减二、仇神减一、闲神零），运支与原局月支或日支六冲任一减一、六合任一加一（每类关系至多一次）。',
    '分档：总分三以上为吉，一以上为偏吉，负三以下为凶，负一以下为偏凶，其余为平；偏吉、偏凶仅为规则分档，不是吉凶定论，不构成预测。',
    '流年以立春为界，本模块按公历年给出立春后的流年干支；流月按五虎遁自寅月起排，以十二节令换月；流日只取日期日柱，不涉子初换日。',
    '大运的计分与关系以运柱干支按流年同法对原局计算，仅作规则化演示。',
  ];
  const yunList = Array.isArray(yun) ? yun : (yun && Array.isArray(yun.list) ? yun.list : []);
  const dayun = yunList.map((d) => {
    const gz = d.ganzhi || `${d.gan || ''}${d.zhi || ''}`;
    const gan = gz[0], zhi = gz[1];
    const aus = transitEffect(gan, zhi, chartForScore);
    return {
      index: d.index,
      ganzhi: gz,
      start_year: d.start_year,
      end_year: d.end_year,
      start_age: d.start_age,
      end_age: d.end_age,
      effect: { gan, zhi, score: aus.score, level: aus.level, components: aus.components, relations: aus.relations, rule_note: aus.rule_note },
      relations: transitRelations(gan, zhi, chart.pillars || {}),
    };
  });

  let transitYear = null;
  let months = null;
  if (transit && Number.isInteger(transit.year)) {
    const g = yearGanzhi(transit.year);
    const aus = transitEffect(g.gan, g.zhi, chartForScore);
    transitYear = {
      year: g.year, ganzhi: g.ganzhi, gan: g.gan, zhi: g.zhi,
      effect: { gan: g.gan, zhi: g.zhi, score: aus.score, level: aus.level, components: aus.components, relations: aus.relations, rule_note: aus.rule_note },
      relations: transitRelations(g.gan, g.zhi, chart.pillars || {}),
    };
    months = buildLiuyue(g.year, chartForScore, transit.months);
    if (transit.month !== null && transit.month !== undefined) {
      // 仅用于 items 高亮，不影响结构化 months 全量。
      transitYear.focus_month = transit.month;
    }
  }
  let days = null;
  if (liuriStart && Number.isInteger(liuriDays) && transit && Array.isArray(transit.days)) {
    days = buildLiuri(transit.days, chartForScore);
  }
  if (!transitYear) {
    notes.push('未指定流年（transit_year），本次不计算流年与流月。');
  } else if (!months || !months.length) {
    notes.push('流月未计算。');
  }
  if (!days) notes.push('未同时提供 liuri_start 与 liuri_days，本次不计算流日。');
  return { dayun, transit_year: transitYear, months, days, notes };
}

// ===========================================================================
// 紫微斗数
// ===========================================================================

const MAJOR_STAR_NAMES = ['紫微', '天机', '太阳', '武曲', '天同', '廉贞', '天府', '太阴', '贪狼', '巨门', '天相', '天梁', '七杀', '破军'];
const AUSPICIOUS_STARS = ['左辅', '右弼', '文昌', '文曲', '天魁', '天钺'];
const MALEFIC_STARS = ['擎羊', '陀罗', '火星', '铃星', '地空', '地劫'];
const LUMA_STARS = ['禄存', '天马'];

const OPPOSITE_BRANCH = {
  子: '午', 午: '子', 丑: '未', 未: '丑', 寅: '申', 申: '寅',
  卯: '酉', 酉: '卯', 辰: '戌', 戌: '辰', 巳: '亥', 亥: '巳',
};
const TRINE4_NAMES = ['命宫', '财帛', '官禄', '迁移'];
const SIHUA_ORDER = ['禄', '权', '科', '忌'];

// 十干四化表：与 iztro 内置生年四化表一致（即通行「甲廉破武阳、乙机梁紫阴……」版本）。
const SIHUA_TABLE = {
  甲: { 禄: '廉贞', 权: '破军', 科: '武曲', 忌: '太阳' },
  乙: { 禄: '天机', 权: '天梁', 科: '紫微', 忌: '太阴' },
  丙: { 禄: '天同', 权: '天机', 科: '文昌', 忌: '廉贞' },
  丁: { 禄: '太阴', 权: '天同', 科: '天机', 忌: '巨门' },
  戊: { 禄: '贪狼', 权: '太阴', 科: '右弼', 忌: '天机' },
  己: { 禄: '武曲', 权: '贪狼', 科: '天梁', 忌: '文曲' },
  庚: { 禄: '太阳', 权: '武曲', 科: '太阴', 忌: '天同' },
  辛: { 禄: '巨门', 权: '太阳', 科: '文曲', 忌: '文昌' },
  壬: { 禄: '天梁', 权: '紫微', 科: '左辅', 忌: '武曲' },
  癸: { 禄: '破军', 权: '巨门', 科: '太阴', 忌: '贪狼' },
};
const SIHUA_TABLE_NOTE =
  '宫干四化采用通行十干四化表（甲廉破武阳、乙机梁紫阴、丙同机昌廉、丁阴同机巨、戊贪阴右机、己武贪梁曲、庚阳武阴同、辛巨阳曲昌、壬梁紫左武、癸破巨阴贪），与 iztro 生年四化表一致。';
// 流派四化表：heluo 为现通行表（与 iztro 生年四化表一致）；zhongzhou 取中州派异说（戊科太阳、庚科天府、壬科天府）。
const SIHUA_SCHOOL_TABLE = {
  heluo: SIHUA_TABLE,
  zhongzhou: {
    甲: { 禄: '廉贞', 权: '破军', 科: '武曲', 忌: '太阳' },
    乙: { 禄: '天机', 权: '天梁', 科: '紫微', 忌: '太阴' },
    丙: { 禄: '天同', 权: '天机', 科: '文昌', 忌: '廉贞' },
    丁: { 禄: '太阴', 权: '天同', 科: '天机', 忌: '巨门' },
    戊: { 禄: '贪狼', 权: '太阴', 科: '太阳', 忌: '天机' },
    己: { 禄: '武曲', 权: '贪狼', 科: '天梁', 忌: '文曲' },
    庚: { 禄: '太阳', 权: '武曲', 科: '天府', 忌: '天同' },
    辛: { 禄: '巨门', 权: '太阳', 科: '文曲', 忌: '文昌' },
    壬: { 禄: '天梁', 权: '紫微', 科: '天府', 忌: '武曲' },
    癸: { 禄: '破军', 权: '巨门', 科: '太阴', 忌: '贪狼' },
  },
};
const SIHUA_SCHOOL_NOTE =
  '流派差异提示：本模块并列两套十干四化表——heluo 为现通行表（戊干右弼化科、庚干太阴化科、壬干左辅化科，与 iztro 生年四化表一致）；zhongzhou 取中州派异说（戊干太阳化科、庚干天府化科、壬干天府化科，其余同通行表）；不称中州派师承定本。' +
  '自化分两类：「离心自化」为本宫宫干化星落回本宫（同宫自化）；「向心自化」为本宫宫干化星飞入对宫（相差六位）。' +
  '未处理生年四化与自化叠并，未展开大限、流年、流月飞化。';

const STAR_KEYWORDS = {
  紫微: '统筹、主导、重格局与尊严',
  天机: '思考、策划、善变通',
  太阳: '外显、付出、重名声',
  武曲: '执行、务实、重财务与结果',
  天同: '亲和、享受、重协调',
  廉贞: '原则与交际并重、胜负心',
  天府: '稳重、守成、重资源',
  太阴: '细腻、内敛、重积累与照护',
  贪狼: '多才多艺、重交际与欲望',
  巨门: '口才、思辨、重表达',
  天相: '辅佐、协调、重流程与印信',
  天梁: '原则、护佑、重专业与资历',
  七杀: '果决、独立、重开创',
  破军: '变革、破旧立新、重行动',
};
const BODY_PALACE_THEME = {
  命宫: '主观意愿与行动同频',
  兄弟: '同辈、合作伙伴与人际互动',
  夫妻: '伴侣关系与合作',
  子女: '子女、创造与表达',
  财帛: '理财与价值感',
  疾厄: '身体与日常节律',
  迁移: '外出、环境转换与外部机会',
  仆役: '交际、团队与协作者',
  官禄: '事业、职责与社会角色',
  田宅: '家庭、资产与安定感',
  福德: '精神状态、兴趣与享受',
  父母: '长辈、文书与制度资源',
};

function palaceStarNames(p) {
  return [...p.major_stars, ...p.minor_stars].map((s) => s.name);
}
function palaceHasStar(p, name) {
  return palaceStarNames(p).includes(name);
}
function palaceByName(palaces, name) {
  return palaces.find((p) => p.name === name) || null;
}
function palaceByBranch(palaces, branch) {
  return palaces.find((p) => p.earthly_branch === branch) || null;
}
function starKeyword(name) {
  return STAR_KEYWORDS[name] ? `${name}（${STAR_KEYWORDS[name]}）` : name;
}
function summarizePalace(p) {
  const majorNames = p.major_stars.map((s) => s.name);
  const minorNames = p.minor_stars.map((s) => s.name);
  const all = [...majorNames, ...minorNames];
  const detailMutagens = [...p.major_stars, ...p.minor_stars]
    .filter((s) => s.mutagen)
    .map((s) => ({ star: s.name, mutagen: s.mutagen }));
  return {
    name: p.name,
    branch: p.earthly_branch,
    stem: p.heavenly_stem,
    major_stars: p.major_stars.map((s) => ({
      name: s.name,
      brightness: s.brightness || null,
      mutagen: s.mutagen || null,
    })),
    auspicious: all.filter((s) => AUSPICIOUS_STARS.includes(s)),
    malefic: all.filter((s) => MALEFIC_STARS.includes(s)),
    lu_ma: all.filter((s) => LUMA_STARS.includes(s)),
    other_minor: minorNames.filter((s) => !AUSPICIOUS_STARS.includes(s) && !MALEFIC_STARS.includes(s) && !LUMA_STARS.includes(s)),
    natal_mutagens: detailMutagens,
    is_body_palace: !!p.is_body_palace,
    is_soul_palace: !!p.is_soul_palace,
  };
}

function palaceSummaryLine(s) {
  const major = s.major_stars.length
    ? s.major_stars.map((st) => `${st.name}${st.mutagen ? '化' + st.mutagen : ''}${st.brightness ? '（' + st.brightness + '）' : ''}`).join('、')
    : '无主星';
  const parts = [`${s.name}（${s.branch}，宫干${s.stem}）：主星 ${major}`];
  if (s.auspicious.length) parts.push(`吉曜 ${s.auspicious.join('、')}`);
  if (s.malefic.length) parts.push(`煞曜 ${s.malefic.join('、')}`);
  if (s.lu_ma.length) parts.push(`禄马 ${s.lu_ma.join('、')}`);
  if (s.natal_mutagens.length) parts.push(`生年四化 ${s.natal_mutagens.map((m) => m.star + '化' + m.mutagen).join('、')}`);
  return parts.join('；') + '。';
}

/** 三合/中州通行主线：命身、三方四正、生年四化、常见格局。 */
function buildSanhe(board, opts = {}) {
  const school = opts.school === 'zhongzhou' ? 'zhongzhou' : 'heluo';
  const palaces = board.palaces;
  const soulPalace = palaceByName(palaces, '命宫');
  const bodyPalace = palaces.find((p) => p.is_body_palace) || soulPalace;
  const oppositeOfSoul = palaceByBranch(palaces, OPPOSITE_BRANCH[soulPalace.earthly_branch]);
  const soulMajor = soulPalace.major_stars.map((s) => s.name);
  const borrowed = soulMajor.length === 0;
  const effectiveStars = borrowed ? (oppositeOfSoul ? oppositeOfSoul.major_stars.map((s) => s.name) : []) : soulMajor;

  const soulSummary = summarizePalace(soulPalace);
  const bodySummary = summarizePalace(bodyPalace);

  const trine4Raw = TRINE4_NAMES.map((name) => palaceByName(palaces, name)).filter(Boolean);
  const trine4 = trine4Raw.map((p) => {
    const s = summarizePalace(p);
    s.role = p.name === '命宫' ? '本宫' : (p.earthly_branch === OPPOSITE_BRANCH[soulPalace.earthly_branch] ? '对宫' : '三合');
    return s;
  });

  // 生年四化落宫（以星找宫）。heluo 沿用 board.mutagens；zhongzhou 用年干查中州派异说表重算。
  let natalMutagens;
  if (school === 'zhongzhou') {
    const yearly = board.raw_dates && board.raw_dates.chineseDate && board.raw_dates.chineseDate.yearly;
    const yearGan = Array.isArray(yearly) ? yearly[0] : (typeof yearly === 'string' ? yearly[0] : null);
    const table = yearGan ? SIHUA_SCHOOL_TABLE.zhongzhou[yearGan] : null;
    natalMutagens = table ? SIHUA_ORDER.map((mu) => {
      const star = table[mu];
      const p = palaces.find((x) => palaceHasStar(x, star));
      return { star, mutagen: mu, palace: p ? p.name : null, branch: p ? p.earthly_branch : null };
    }) : [];
  } else {
    natalMutagens = (board.mutagens || []).map((m) => {
      const p = palaces.find((x) => palaceHasStar(x, m.star));
      return {
        star: m.star, mutagen: m.mutagen,
        palace: p ? p.name : null, branch: p ? p.earthly_branch : null,
      };
    });
  }
  const natalText = natalMutagens.map((m) => `${m.star}化${m.mutagen}在${m.palace || '未定位'}`).join('、');
  // 来因宫：生年天干落宫（is_original_palace）；中州派口径不取。
  const laiyinRaw = palaces.find((p) => p.is_original_palace) || null;
  const laiyinPalace = school === 'zhongzhou'
    ? null
    : (laiyinRaw ? { name: laiyinRaw.name, branch: laiyinRaw.earthly_branch, stem: laiyinRaw.heavenly_stem } : null);

  const trineNames = trine4.map((s) => s.name);
  const inTrinePalace = (star) => trine4.find((s) => s.major_stars.some((st) => st.name === star)) || null;
  const inTrineAny = (star) => trine4.find((s) => s.major_stars.some((st) => st.name === star) || s.auspicious.includes(star) || s.malefic.includes(star) || s.lu_ma.includes(star) || s.other_minor.includes(star)) || null;
  const where = (star) => {
    const p = inTrinePalace(star) || inTrineAny(star);
    return p ? `${star}在${p.name}` : `${star}未会入三方四正`;
  };

  // 格局判定：只报命中；全部基于命宫三方四正。
  const patterns = [];
  const addPattern = (id, name, hit, basis, meaning) => patterns.push({ id, name, hit, basis, meaning: hit ? meaning : null });
  const allInTrine = (stars) => stars.every((s) => !!inTrinePalace(s) || !!inTrineAny(s));

  // 紫府同宫格
  {
    const p = trine4.find((s) => s.major_stars.some((st) => st.name === '紫微') && s.major_stars.some((st) => st.name === '天府'));
    addPattern('zi-fu-tong-gong', '紫府同宫格', !!p,
      p ? `紫微、天府同宫于${p.name}（${p.branch}），在命宫三方四正内` : `${where('紫微')}、${where('天府')}，未同宫`,
      '紫微、天府同宫会于命宫三方四正，主线偏统筹、稳重与守成气质（文化参考）。');
  }
  // 杀破狼
  {
    const stars = ['七杀', '破军', '贪狼'];
    const missing = stars.filter((s) => !inTrinePalace(s) && !inTrineAny(s));
    addPattern('sha-po-lang', '杀破狼格', missing.length === 0,
      `${where('七杀')}、${where('破军')}、${where('贪狼')}${missing.length ? '；缺：' + missing.join('、') : '；三曜会于命宫三方四正'}`,
      '七杀、破军、贪狼会于命宫三方四正，主线偏开创、变动与执行，节奏起伏较大（文化参考）。');
  }
  // 机月同梁
  {
    const stars = ['天机', '太阴', '天同', '天梁'];
    const missing = stars.filter((s) => !inTrinePalace(s) && !inTrineAny(s));
    addPattern('ji-yue-tong-liang', '机月同梁格', missing.length === 0,
      `${stars.map(where).join('、')}${missing.length ? '；缺：' + missing.join('、') : '；四曜会于命宫三方四正'}`,
      '天机、太阴、天同、天梁会于命宫三方四正，主线偏策划、幕僚、协调与稳定体系（文化参考）。');
  }
  // 阳梁昌禄
  {
    const stars = ['太阳', '天梁', '文昌', '禄存'];
    const missing = stars.filter((s) => !inTrinePalace(s) && !inTrineAny(s));
    addPattern('yang-liang-chang-lu', '阳梁昌禄格', missing.length === 0,
      `${stars.map(where).join('、')}${missing.length ? '；缺：' + missing.join('、') : '；四曜会于命宫三方四正'}`,
      '太阳、天梁、文昌、禄存会于命宫三方四正，主线偏文书、专业、声誉与体制内发展（文化参考）。');
  }
  // 火贪
  {
    const p = trine4.find((s) => s.major_stars.some((st) => st.name === '贪狼') && (s.malefic.includes('火星') || s.major_stars.some((st) => st.name === '火星')));
    addPattern('huo-tan', '火贪格', !!p,
      p ? `火星与贪狼同宫于${p.name}（${p.branch}），在命宫三方四正内` : `${where('火星')}、${where('贪狼')}，未同宫`,
      '火星与贪狼同宫于命宫三方四正，传统视为突发机遇与爆发力组合，也提醒防骤起骤落（文化参考）。');
  }
  // 铃贪
  {
    const p = trine4.find((s) => s.major_stars.some((st) => st.name === '贪狼') && (s.malefic.includes('铃星') || s.major_stars.some((st) => st.name === '铃星')));
    addPattern('ling-tan', '铃贪格', !!p,
      p ? `铃星与贪狼同宫于${p.name}（${p.branch}），在命宫三方四正内` : `${where('铃星')}、${where('贪狼')}，未同宫`,
      '铃星与贪狼同宫于命宫三方四正，传统视为稳步积累后厚积薄发的组合，也提醒防暗中消耗（文化参考）。');
  }
  // 府相朝垣
  {
    const stars = ['天府', '天相'];
    const missing = stars.filter((s) => !inTrinePalace(s) && !inTrineAny(s));
    addPattern('fu-xiang-chao-yuan', '府相朝垣格', missing.length === 0,
      `${where('天府')}、${where('天相')}${missing.length ? '；缺：' + missing.join('、') : '；二曜会于命宫三方四正'}`,
      '天府、天相会于命宫三方四正，主线偏稳健、辅佐、资源整合与平台依托（文化参考）。');
  }
  // 三奇嘉会：生年化禄、化权、化科会于命宫三方四正
  {
    const sanqi = ['禄', '权', '科'].map((mu) => natalMutagens.find((m) => m.mutagen === mu)).filter(Boolean);
    const missing = ['禄', '权', '科'].filter((mu) => !sanqi.some((m) => m.mutagen === mu && trineNames.includes(m.palace)));
    addPattern('san-qi-jia-hui', '三奇嘉会格', missing.length === 0 && sanqi.length === 3,
      `${sanqi.map((m) => `${m.star}化${m.mutagen}在${m.palace || '未定位'}`).join('、') || '生年四化缺失'}${missing.length ? '；未会入命宫三方四正：化' + missing.join('、化') : '；禄权科会于命宫三方四正'}`,
      '生年化禄、化权、化科会于命宫三方四正，传统称三奇嘉会，主机遇与助力较多；仍需看化忌与煞星位置（文化参考）。');
  }

  const hits = patterns.filter((p) => p.hit).map((p) => ({ id: p.id, name: p.name, basis: p.basis, meaning: p.meaning }));
  const checked = patterns.map((p) => ({ id: p.id, name: p.name, hit: p.hit, basis: p.basis }));

  const alerts = [];
  if (borrowed) {
    alerts.push({
      type: '提示', title: '命无正曜',
      detail: `命宫无主星，按三合通行法借对宫迁移宫主星（${effectiveStars.join('、') || '亦无主星'}）参看；借星只作补充，不等于命宫原有主星。`,
    });
  }
  if (bodySummary.major_stars.length === 0) {
    alerts.push({ type: '提示', title: '身宫无正曜', detail: `身宫落${bodySummary.name}，本宫无主星，身宫主题需借对宫与整体三方参看。` });
  }

  // 事业/工作方式提示（文化参考）
  const workStyle = [];
  if (borrowed) {
    workStyle.push(`命宫无正曜，借对宫迁移宫主星参看：${effectiveStars.length ? effectiveStars.map(starKeyword).join('；') : '对宫亦无主星，以三方整体为主'}。`);
  } else {
    workStyle.push(`命宫主星：${soulMajor.map(starKeyword).join('；')}。`);
  }
  workStyle.push(`身宫落${bodySummary.name}（${bodySummary.branch}）：后天着力点在${BODY_PALACE_THEME[bodySummary.name] || bodySummary.name}${bodySummary.name === '命宫' ? '；命身同宫，主观意愿与行动较一致' : ''}。`);
  const careerPalace = palaceByName(palaces, '官禄');
  if (careerPalace) {
    const cms = careerPalace.major_stars.map((s) => s.name);
    workStyle.push(cms.length
      ? `官禄宫主星：${cms.map(starKeyword).join('；')}。`
      : '官禄宫无正曜，按三合通行法借对宫夫妻宫主星参看，并结合命宫三方整体判断。');
  }
  const auspiciousAll = unique(trine4.flatMap((s) => s.auspicious));
  const maleficAll = unique(trine4.flatMap((s) => s.malefic));
  workStyle.push(`命宫三方四正所会吉曜：${auspiciousAll.join('、') || '未见六吉'}；所会煞曜：${maleficAll.join('、') || '未见六煞'}。吉曜主助力与资源，煞曜主竞争、压力与磨砺；均需结合本宫与对宫综合看。`);
  const natalInTrine = natalMutagens.filter((m) => m.palace && trineNames.includes(m.palace));
  workStyle.push(natalInTrine.length
    ? `生年四化落于命宫三方四正：${natalInTrine.map((m) => `${m.star}化${m.mutagen}在${m.palace}`).join('、')}。`
    : '生年四化未落于命宫三方四正，需从全盘宫位与飞化关系补充参看。');
  workStyle.push(hits.length
    ? `格局命中：${hits.map((h) => h.name).join('、')}（详见格局条目）。`
    : '命宫三方四正未见本模块所列常见格局的完整条件，不强行套格，以命身主星与三方四正组合为主要参考。');
  workStyle.push('以上为传统三合派星曜象义的文化参考，不构成职业、收入或人生结果承诺。');

  const lineageNote = school === 'zhongzhou'
    ? '排盘采用 iztro zhongzhou 算法口径；解读层取三合派/中州通行要点（命身、三方四正、中州派四化异说表生年四化、常见格局），中州派口径不取来因宫；不是完整中州派，也非任何门派师承。'
    : '排盘沿用 iztro default 通行版，解读层仅取公开通行的三合派要点（命身、三方四正、生年四化、常见格局）；不是完整中州派，也非任何门派师承。';

  return {
    method: '三合派/中州通行主线·规则化要点（命身、三方四正、生年四化、常见格局）',
    lineage_note: lineageNote,
    school,
    laiyin_palace: laiyinPalace,
    soul: {
      name: soulSummary.name,
      branch: soulSummary.branch,
      stem: soulSummary.stem,
      major_stars: soulMajor,
      borrowed,
      borrowed_from: borrowed && oppositeOfSoul ? {
        name: oppositeOfSoul.name, branch: oppositeOfSoul.earthly_branch,
        major_stars: oppositeOfSoul.major_stars.map((s) => s.name),
      } : null,
      effective_major_stars: effectiveStars,
      auspicious: soulSummary.auspicious,
      malefic: soulSummary.malefic,
      lu_ma: soulSummary.lu_ma,
      natal_mutagens: soulSummary.natal_mutagens,
    },
    body: {
      name: bodySummary.name,
      branch: bodySummary.branch,
      stem: bodySummary.stem,
      major_stars: bodySummary.major_stars.map((s) => s.name),
      same_as_soul: bodySummary.name === '命宫',
      auspicious: bodySummary.auspicious,
      malefic: bodySummary.malefic,
      lu_ma: bodySummary.lu_ma,
      natal_mutagens: bodySummary.natal_mutagens,
    },
    soul_master: board.soul,
    body_master: board.body,
    five_elements_class: board.five_elements_class,
    year_yin_yang: board.year_yin_yang,
    trine4,
    trine_summary: {
      palaces: trineNames,
      auspicious: auspiciousAll,
      malefic: maleficAll,
      lu_ma: unique(trine4.flatMap((s) => s.lu_ma)),
      natal_mutagens: trine4.flatMap((s) => s.natal_mutagens),
    },
    natal_mutagens: natalMutagens,
    patterns: { hits, checked },
    alerts,
    work_style: workStyle,
  };
}

/** 飞星四化：宫干飞化落宫、同宫自化（离心）/入对宫（向心）、落宫统计、重点宫位。 */
function buildFeixing(palaces, opts = {}) {
  const school = opts.school === 'zhongzhou' ? 'zhongzhou' : 'heluo';
  if (school === 'zhongzhou') {
    return { disabled: true, school: 'zhongzhou', reason: '中州派口径：本模块不输出宫干飞化与来因宫' };
  }
  const tableRoot = SIHUA_SCHOOL_TABLE[school];
  const flyings = [];
  const selfMutations = [];
  const directionalSelfMutations = [];
  const landing = {};
  for (const p of palaces) landing[p.name] = { 禄: 0, 权: 0, 科: 0, 忌: 0 };

  for (const p of palaces) {
    const table = tableRoot[p.heavenly_stem];
    if (!table) continue;
    for (const mutagen of SIHUA_ORDER) {
      const star = table[mutagen];
      const target = palaces.find((t) => palaceHasStar(t, star)) || null;
      const isSelf = !!target && target.index === p.index;
      const isXiangxin = !!target && target.index === (p.index + 6) % 12;
      const kind = !target ? null : (isSelf ? '离心' : (isXiangxin ? '向心' : null));
      const row = {
        from_palace: p.name,
        from_branch: p.earthly_branch,
        from_stem: p.heavenly_stem,
        mutagen,
        star,
        to_palace: target ? target.name : null,
        to_branch: target ? target.earthly_branch : null,
        self: isSelf,
        kind,
      };
      flyings.push(row);
      if (target) landing[target.name][mutagen] += 1;
      if (isSelf) selfMutations.push({ palace: p.name, branch: p.earthly_branch, mutagen, star });
      if (kind) {
        directionalSelfMutations.push({
          from_palace: p.name, from_branch: p.earthly_branch, from_stem: p.heavenly_stem,
          mutagen, star,
          to_palace: target.name, to_branch: target.earthly_branch,
          kind,
        });
      }
    }
  }

  const landingCounts = palaces.map((p) => ({
    palace: p.name,
    branch: p.earthly_branch,
    禄: landing[p.name].禄,
    权: landing[p.name].权,
    科: landing[p.name].科,
    忌: landing[p.name].忌,
    total: landing[p.name].禄 + landing[p.name].权 + landing[p.name].科 + landing[p.name].忌,
  }));

  const keyPalaces = TRINE4_NAMES.map((name) => {
    const p = palaceByName(palaces, name);
    if (!p) return null;
    const rows = flyings.filter((f) => f.from_palace === name).map((f) => ({
      mutagen: f.mutagen, star: f.star, to_palace: f.to_palace, to_branch: f.to_branch, self: f.self, kind: f.kind,
    }));
    const selfs = rows.filter((f) => f.self).map((f) => ({ mutagen: f.mutagen, star: f.star }));
    const jis = rows.find((f) => f.mutagen === '忌');
    const jiInOpposite = !!(jis && jis.to_branch && jis.to_branch === OPPOSITE_BRANCH[p.earthly_branch]);
    const natal = [...p.major_stars, ...p.minor_stars].filter((s) => s.mutagen).map((s) => ({ star: s.name, mutagen: s.mutagen }));
    const lines = rows.map((f) => `${f.mutagen}：${f.star}入${f.to_palace || '未定位'}${f.kind === '离心' ? '（离心自化：同宫自化）' : f.kind === '向心' ? '（向心自化：入对宫）' : ''}`);
    const notes = [];
    if (selfs.length) {
      notes.push(`离心自化（同宫自化）：${selfs.map((s) => `自化${s.mutagen}（${s.star}）`).join('、')}。本宫宫干化星落回本宫为离心自化；入对宫者另见向心自化。`);
    } else {
      notes.push('本宫宫干四化未落回本宫，无离心自化（同宫自化）；宫干化星入对宫者为向心自化，见 directional_self_mutations。');
    }
    if (jiInOpposite) notes.push(`化忌入对宫${jis.to_palace}，传统飞星称「忌入对宫冲本宫」，该宫位主题需防外来压力或变动。`);
    return {
      name, branch: p.earthly_branch, stem: p.heavenly_stem,
      flyings: rows,
      self_mutations: selfs,
      natal_mutagens: natal,
      landing: landingCounts.find((x) => x.palace === name),
      ji_in_opposite: jiInOpposite,
      summary: `宫干${p.heavenly_stem}：${lines.join('；')}。`,
      notes,
    };
  }).filter(Boolean);

  return {
    method: '飞星四化·宫干飞化（规则化简化）',
    school,
    table: tableRoot,
    table_note: SIHUA_TABLE_NOTE,
    school_note: SIHUA_SCHOOL_NOTE,
    key_palaces: keyPalaces,
    all_flyings: flyings,
    self_mutations: selfMutations,
    directional_self_mutations: directionalSelfMutations,
    landing_counts: landingCounts,
    notes: [
      SIHUA_TABLE_NOTE,
      SIHUA_SCHOOL_NOTE,
      '宫干四化一律以各宫天干查表，不因生年干、来因宫而改表；四化星落宫按盘中主星与辅曜（含左辅、右弼、文昌、文曲等）定位。',
      '落宫统计为十二宫宫干四化各自飞入各宫的次数汇总，仅描述宫位间的四化关系密度，不代表吉凶强弱，也不可脱离星曜与生年四化单看。',
    ],
    disclaimer: '飞星四化为传统紫微斗数进阶技法之一，流派分歧较多；本模块为固定表的规则化演示，仅供文化参考，不构成对具体事件的预测。',
  };
}

// ===========================================================================
// 紫微斗数：运限叠宫（大限 · 流年）与来因宫相关纯函数
// ===========================================================================
const ZIWEI_PALACE_ORDER = ['命宫', '兄弟', '夫妻', '子女', '财帛', '疾厄', '迁移', '交友', '官禄', '田宅', '福德', '父母'];
const ZIWEI_PALACE_ALIASES = { 命宫: ['命宫'], 兄弟: ['兄弟'], 夫妻: ['夫妻'], 子女: ['子女'], 财帛: ['财帛'], 疾厄: ['疾厄'], 迁移: ['迁移'], 交友: ['交友', '仆役'], 官禄: ['官禄'], 田宅: ['田宅'], 福德: ['福德'], 父母: ['父母'] };

/** 紫微流年干支（纯算术，不依赖当前时间）；2026 → 丙午。 */
function ziweiYearGanzhi(year) {
  if (!Number.isInteger(year)) throw new Error('year 必须是整数');
  const gan = STEMS[((year - 4) % 10 + 10) % 10];
  const zhi = '子丑寅卯辰巳午未申酉戌亥'[((year - 4) % 12 + 12) % 12];
  return { year, gan, zhi, ganzhi: gan + zhi };
}

/** 按 layer 的宫位数与本命宫索引求叠宫映射；每项含 layer/natal 宫位与地支。 */
function ziweiOverlay(board, layer) {
  const palaces = Array.isArray(board && board.palaces) ? board.palaces : [];
  const byIndex = {};
  for (const p of palaces) byIndex[p.index] = p;
  const natalIndexOfName = (name) => {
    const aliases = ZIWEI_PALACE_ALIASES[name] || [name];
    for (const a of aliases) {
      const p = palaces.find((x) => x.name === a);
      if (p) return p.index;
    }
    return -1;
  };
  const soulIndex = natalIndexOfName('命宫');
  const X = layer && Number.isInteger(layer.ming_palace_index) ? layer.ming_palace_index : null;
  const out = [];
  if (X === null || soulIndex < 0) return out;
  for (let k = 0; k < ZIWEI_PALACE_ORDER.length; k++) {
    const layerPalace = ZIWEI_PALACE_ORDER[k];
    const li = natalIndexOfName(layerPalace);
    let natalIndex = null;
    if (li >= 0) natalIndex = ((X + li - soulIndex) % 12 + 12) % 12;
    // 若本命盘缺该宫名，按十二宫序列同向平移回退。
    if (natalIndex === null || !byIndex[natalIndex]) natalIndex = ((X + k) % 12 + 12) % 12;
    const np = byIndex[natalIndex] || null;
    out.push({
      layer_palace: layerPalace,
      layer_branch: np ? np.earthly_branch : null,
      layer_index: natalIndex,
      natal_palace: np ? np.name : null,
      natal_branch: np ? np.earthly_branch : null,
      natal_index: np ? np.index : natalIndex,
      is_ming_overlap: layerPalace === '命宫',
    });
  }
  return out;
}

function ziweiFindStarPalace(palaces, star) {
  for (const p of palaces) {
    const stars = [...(p.major_stars || []), ...(p.minor_stars || []), ...(p.adjective_stars || [])];
    if (stars.some((s) => s.name === star)) return p;
  }
  return null;
}

function ziweiSihuaForStem(stem, school, palaces) {
  const tableRoot = SIHUA_SCHOOL_TABLE[school] || SIHUA_TABLE;
  const table = tableRoot[stem];
  if (!table) return null;
  const out = {};
  for (const mu of SIHUA_ORDER) {
    const star = table[mu];
    const p = ziweiFindStarPalace(palaces, star);
    out[mu] = { star, palace: p ? p.name : null, branch: p ? p.earthly_branch : null };
  }
  return out;
}

function ziweiBirthYear(board) {
  const sd = board && board.solar_date;
  if (typeof sd === 'string') {
    const y = parseInt(sd.split('-')[0], 10);
    if (Number.isInteger(y)) return y;
  }
  if (board && board.raw_dates && board.raw_dates.lunarDate && Number.isInteger(board.raw_dates.lunarDate.lunarYear)) {
    return board.raw_dates.lunarDate.lunarYear;
  }
  return null;
}

/**
 * 紫微运限叠宫（大限 · 流年）：
 * - 虚岁 = 目标公历年 − 出公历年 + 1；未指定目标年份时默认出生公历年（虚岁一岁）。
 * - 大限：命盘 p.decadal.range 含此虚岁的宫为本步大限命宫，十二宫按本命宫序列叠到本命盘。
 * - 流年：本命盘地支等于流年地支的宫为流年命宫，十二宫同法叠宫。
 * - 大限四化用大限命宫宫干、流年四化用流年天干，按所选流派表查星并找本命落宫。
 */
function buildZiweiYunxian(board, opts = {}) {
  const palaces = Array.isArray(board && board.palaces) ? board.palaces : [];
  const school = opts.school === 'zhongzhou' ? 'zhongzhou' : 'heluo';
  const targetSpecified = opts.target_year !== undefined && opts.target_year !== null;
  const birthYear = ziweiBirthYear(board);
  let targetYear = targetSpecified ? opts.target_year : birthYear;
  const notes = [];
  if (targetSpecified && (!Number.isInteger(targetYear) || targetYear < 1900 || targetYear > 2200)) {
    notes.push('目标年份无效（须为一九〇〇至二二〇〇之间的整数），按虚岁一岁展示。');
    targetYear = birthYear;
  }
  if (!targetYear || !birthYear) {
    return {
      target_year: targetYear || null, target_year_cn: targetYear ? cnYear(targetYear) : null,
      year_ganzhi: null, year_gan: null, year_zhi: null, nominal_age: null, birth_year: birthYear,
      age_basis: '虚岁按年序差加一计算（非实足年龄）',
      daxian: null, liunian: null, notes: ['未能取得有效目标年份，运限无法计算。'],
    };
  }
  const gz = ziweiYearGanzhi(targetYear);
  if (!targetSpecified) notes.push('未指定目标年份，按出生公历年（虚岁一岁）展示。');
  notes.push('虚岁按年序差加一计算（非实足年龄，也不以立春或农历新年为界）。');

  let nominalAge = targetYear - birthYear + 1;
  if (nominalAge < 1 || nominalAge > 120) {
    notes.push(`目标年份对应虚岁${cnInt(nominalAge)}岁，不在本模块校验范围一至一百二十岁内，本步大限为空，仅展示流年。`);
    nominalAge = null;
  }

  // 大限
  let daxian = null;
  if (nominalAge !== null) {
    const daxianPalace = palaces.find((p) => p.decadal && Array.isArray(p.decadal.range)
      && nominalAge >= p.decadal.range[0] && nominalAge <= p.decadal.range[1]) || null;
    if (daxianPalace) {
      const dl = (board.decadal_list || []).find((d) => d.index === daxianPalace.index
        && Array.isArray(d.age_range) && d.age_range[0] === daxianPalace.decadal.range[0]) || null;
      const dOverlay = ziweiOverlay(board, { id: 'daxian', ming_palace_index: daxianPalace.index });
      const dSihua = ziweiSihuaForStem(daxianPalace.heavenly_stem, school, palaces);
      daxian = {
        index: daxianPalace.index,
        palace_name: daxianPalace.name,
        branch: daxianPalace.earthly_branch,
        stem: daxianPalace.heavenly_stem,
        heavenly_stem: daxianPalace.heavenly_stem,
        age_range: daxianPalace.decadal.range.slice(),
        year_range: dl && Array.isArray(dl.year_range) ? dl.year_range.slice() : null,
        mutagen: dl && Array.isArray(dl.mutagen) ? dl.mutagen.slice() : null,
        overlay: dOverlay,
        sihua: dSihua,
      };
    } else {
      notes.push(`虚岁${cnInt(nominalAge)}岁未落入盘上任何大限年龄区间，本步大限为空，仅展示流年。`);
    }
  }

  // 流年：本命盘地支 === 流年地支 的宫位为流年命宫
  const mingPalace = palaces.find((p) => p.earthly_branch === gz.zhi) || null;
  let liunian = null;
  if (mingPalace) {
    liunian = {
      ming_palace: { name: mingPalace.name, branch: mingPalace.earthly_branch, index: mingPalace.index },
      overlay: ziweiOverlay(board, { id: 'liunian', ming_palace_index: mingPalace.index }),
      sihua: ziweiSihuaForStem(gz.gan, school, palaces),
    };
  } else {
    notes.push('本命盘未找到与流年地支对应的宫位，流年为空。');
  }

  return {
    target_year: targetYear,
    target_year_cn: cnYear(targetYear),
    year_ganzhi: gz.ganzhi,
    year_gan: gz.gan,
    year_zhi: gz.zhi,
    nominal_age: nominalAge,
    birth_year: birthYear,
    age_basis: '虚岁按年序差加一计算（非实足年龄）',
    school,
    daxian,
    liunian,
    notes,
  };
}

/** 流年命宫定位（含该年大限与流年叠宫信息）。 */
function ziweiPalaceAt(board, targetYear, opts = {}) {
  const school = opts.school
    || (board && board.professional && (board.professional.school_id || (board.professional.sanhe && board.professional.sanhe.school)))
    || 'heluo';
  const yx = buildZiweiYunxian(board, { ...opts, school, target_year: targetYear });
  return {
    target_year: yx.target_year,
    year_ganzhi: yx.year_ganzhi,
    year_gan: yx.year_gan,
    year_zhi: yx.year_zhi,
    nominal_age: yx.nominal_age,
    ming_palace: yx.liunian ? yx.liunian.ming_palace : null,
    daxian: yx.daxian,
    liunian: yx.liunian,
    notes: yx.notes,
  };
}

/** 紫微专业层总装。 */
function buildZiweiProfessional(board, opts = {}) {
  const school = opts.school === 'zhongzhou' ? 'zhongzhou' : 'heluo';
  const sanhe = buildSanhe(board, { school });
  const feixing = buildFeixing(board.palaces, { school });
  const yunxian = buildZiweiYunxian(board, { school, target_year: opts.target_year });
  const soulS = sanhe.soul;
  const body = sanhe.body;
  const palaceZh = (n) => (!n ? '未定位' : (n.endsWith('宫') ? n : n + '宫'));

  // 一、命身
  const soulLine = [
    `命宫：${soulS.name}（${soulS.branch}，宫干${soulS.stem}），${soulS.borrowed ? '命无正曜' : '命宫主星 ' + soulS.major_stars.join('、')}。`,
    soulS.borrowed
      ? `借星：按三合通行法借对宫迁移宫主星 ${soulS.effective_major_stars.join('、') || '（对宫亦无主星）'} 参看；借星只作补充。`
      : null,
    soulS.auspicious.length || soulS.malefic.length
      ? `命宫辅煞：吉曜 ${soulS.auspicious.join('、') || '无'}；煞曜 ${soulS.malefic.join('、') || '无'}${soulS.lu_ma.length ? '；禄马 ' + soulS.lu_ma.join('、') : ''}。`
      : null,
    `身宫：${body.name}（${body.branch}，宫干${body.stem}）${body.same_as_soul ? '，命身同宫' : ''}；身宫主星 ${body.major_stars.join('、') || '无正曜'}；后天着力点偏${BODY_PALACE_THEME[body.name] || body.name}。`,
    `命主：${sanhe.soul_master || '未知'}；身主：${sanhe.body_master || '未知'}；五行局：${sanhe.five_elements_class || '未知'}；年干阴阳：${sanhe.year_yin_yang || '未知'}。`,
    ...sanhe.alerts.map((a) => `${a.type}·${a.title}：${a.detail}`),
    '说明：命主/身主是 iztro 排盘给出的命主星与身主星，不等同于命宫/身宫的主星；本模块另有命宫/身宫主星字段，请勿混用。',
  ].filter(Boolean);
  if (sanhe.laiyin_palace) {
    const lp = sanhe.laiyin_palace;
    soulLine.push(`来因宫：${palaceZh(lp.name)}（${lp.branch}，宫干${lp.stem}）——生年天干落宫，主一生因缘所系（文化参考）。`);
  } else if (school === 'zhongzhou') {
    soulLine.push('来因宫：中州派口径不取来因宫。');
  } else {
    soulLine.push('来因宫：未定位。');
  }

  // 二、三方四正
  const trineItems = sanhe.trine4.map((s) => `${s.role}·${palaceSummaryLine(s)}`);
  trineItems.push(`三方四正合计：吉曜 ${sanhe.trine_summary.auspicious.join('、') || '未见'}；煞曜 ${sanhe.trine_summary.malefic.join('、') || '未见'}；禄马 ${sanhe.trine_summary.lu_ma.join('、') || '未见'}。`);
  trineItems.push(`生年四化落宫：${sanhe.natal_mutagens.map((m) => `${m.star}化${m.mutagen}在${m.palace || '未定位'}`).join('、') || '未见'}。`);
  trineItems.push('说明：命宫三方四正指命宫（本宫）、财帛宫、官禄宫（三合）与迁移宫（对宫）；三方四正会照只表示星曜同会，不等于吉凶必然。');
  if (school === 'zhongzhou') trineItems.push('口径：生年四化按中州派异说表（戊干化科太阳、庚干化科天府、壬干化科天府）以年干重算落宫。');

  // 三、格局
  const patternItems = [];
  if (sanhe.patterns.hits.length) {
    for (const h of sanhe.patterns.hits) patternItems.push(`【命中】${h.name}：${h.basis}。${h.meaning}`);
  } else {
    patternItems.push('命宫三方四正未见本模块所列常见格局的完整条件；不强行套格，以命身主星与三方四正组合综合参考。');
  }
  patternItems.push(`本模块检视的常见格局：${sanhe.patterns.checked.map((p) => p.name).join('、')}。`);
  patternItems.push('判定范围统一限定在命宫三方四正；同宫类（紫府同宫、火贪、铃贪）要求二星同宫，会照类要求所列星曜均会入三方四正；三奇嘉会要求生年化禄、生年化权、生年化科均会入三方四正。未命中项不对外报为格局。');
  patternItems.push('格局是传统三合派的象义归纳，仅作文化参考，不构成对成就、财富或职业的保证。');

  // 四、事业与工作方式提示
  const workItems = sanhe.work_style.slice();
  if (school === 'zhongzhou') workItems.push('口径：中州派异说表下，生年化科与三奇嘉会判断随之调整；排盘采用 iztro zhongzhou 算法。');

  // 五、飞星重点宫位（命/官/财/迁）——中州派不输出
  let keyItems = [];
  let selfItems = [];
  if (!feixing.disabled) {
    keyItems = feixing.key_palaces.map((k) => {
      const natal = k.natal_mutagens.length ? `生年四化在本宫：${k.natal_mutagens.map((m) => `${m.star}化${m.mutagen}`).join('、')}。` : '本宫无生年四化。';
      return `${k.name}（${k.branch}，宫干${k.stem}）—— ${k.summary}${natal}${k.notes.join('')}`;
    });
    keyItems.push('说明：宫干飞化属飞星四化进阶用法；本模块只演示「本宫宫干飞四化到盘中星曜所在宫位」及自化（离心自化=同宫落回本宫、向心自化=落入对宫），未展开大限/流年/流月飞化与生年四化叠并。');

    if (feixing.self_mutations.length) {
      const byPalace = {};
      for (const sm of feixing.self_mutations) {
        if (!byPalace[sm.palace]) byPalace[sm.palace] = [];
        byPalace[sm.palace].push(`自化${sm.mutagen}（${sm.star}）`);
      }
      selfItems.push(`离心自化（同宫自化）：${Object.keys(byPalace).map((pn) => `${pn}${byPalace[pn].join('、')}`).join('；')}。`);
    } else {
      selfItems.push('十二宫未见离心自化（同宫自化）。');
    }
    const dir = feixing.directional_self_mutations || [];
    const xiangxin = dir.filter((d) => d.kind === '向心');
    const lixin = dir.filter((d) => d.kind === '离心');
    selfItems.push(`向心自化（本宫宫干化星入对宫）：${xiangxin.length ? xiangxin.map((d) => `${d.from_palace}${d.from_stem}干化${d.mutagen}${d.star}入对宫${d.to_palace}`).join('；') : '十二宫未见向心自化'}。`);
    selfItems.push(`离心自化列表：${lixin.length ? lixin.map((d) => `${d.from_palace}${d.from_stem}干化${d.mutagen}${d.star}落回本宫`).join('；') : '十二宫未见离心自化'}。`);
    const landingWithTotal = feixing.landing_counts.filter((l) => l.total > 0);
    selfItems.push(`十二宫宫干四化落宫分布（各宫被飞入次数）：${landingWithTotal.map((l) => `${l.palace}（禄${cnNum(l.禄)}、权${cnNum(l.权)}、科${cnNum(l.科)}、忌${cnNum(l.忌)}）`).join('；')}。`);
    selfItems.push('说明：落宫次数仅为宫位间四化关系密度的描述，不代表吉凶；自化分清两类——离心自化（本宫宫干化星落回本宫，即同宫自化）与向心自化（本宫宫干化星入对宫，相差六位），未与生年四化叠并。');
    selfItems.push(feixing.table_note);
    selfItems.push(feixing.school_note);
  }

  // 运限叠宫 items（全部中文数字，不含阿拉伯数字）
  const sihuaText = (sihua) => {
    if (!sihua) return '未取得可用宫干，四化未计算';
    return SIHUA_ORDER.map((mu) => {
      const x = sihua[mu];
      return x ? `化${mu} ${x.star} 落${x.palace ? palaceZh(x.palace) : '未定位宫位'}` : `化${mu} 未定`;
    }).join('；');
  };
  const overlayText = (prefix, overlay) => overlay.map((o) => `${prefix}${palaceZh(o.layer_palace)}叠本命${palaceZh(o.natal_palace)}`).join('、');
  const yunxianItems = [];
  if (yunxian.year_ganzhi) {
    // 未指定目标年份时 target_year 即出生公历年；按口径只写“出生公历年”，
    // 不在人读文案里重复出生年份（避免把出生年带进送往 AI 的盘面文本）。
    const targetLabel = yunxian.target_year === yunxian.birth_year
      ? '出生公历年'
      : `${cnYear(yunxian.target_year)}年`;
    yunxianItems.push(`运限叠宫：以本命十二宫为底，流年取${targetLabel}（${yunxian.year_ganzhi}年）。`);
  } else {
    yunxianItems.push('运限叠宫：未能取得有效目标年份，本次不展示流年。');
  }
  if (yunxian.nominal_age === null) {
    yunxianItems.push('虚岁：不在有效范围（一至一百二十岁）内，本次不计算大限，流年仍按流年地支定位。');
  } else {
    yunxianItems.push(`虚岁：${cnInt(yunxian.nominal_age)}岁（按年序差加一计算，非实足年龄）。`);
  }
  for (const n of yunxian.notes) yunxianItems.push(`口径：${n}`);
  if (yunxian.daxian) {
    const d = yunxian.daxian;
    const yr = Array.isArray(d.year_range) && d.year_range.length >= 2
      ? `（${cnYear(d.year_range[0])}年至${cnYear(d.year_range[1])}年）`
      : '';
    yunxianItems.push(`当前大限：大限命宫叠本命${palaceZh(d.palace_name)}（${d.branch}宫，宫干${d.heavenly_stem}），管${cnInt(d.age_range[0])}至${cnInt(d.age_range[1])}岁${yr}。`);
    yunxianItems.push(`大限十二宫叠宫：${overlayText('大限', d.overlay)}。`);
    yunxianItems.push(`大限四化（大限命宫宫干${d.heavenly_stem}，按${school === 'zhongzhou' ? '中州派异说表' : '河洛通行表'}）：${sihuaText(d.sihua)}。`);
  } else {
    yunxianItems.push('大限：本次虚岁未落入盘中任何大限年龄区间，本步大限为空，仅展示流年。');
  }
  if (yunxian.liunian) {
    const ln = yunxian.liunian;
    yunxianItems.push(`流年命宫：${yunxian.year_ganzhi}年流年命宫落本命${palaceZh(ln.ming_palace.name)}（${ln.ming_palace.branch}宫）。`);
    yunxianItems.push(`流年十二宫叠宫：${overlayText('流年', ln.overlay)}。`);
    yunxianItems.push(`流年四化（流年天干${yunxian.year_gan}，按${school === 'zhongzhou' ? '中州派异说表' : '河洛通行表'}）：${sihuaText(ln.sihua)}。`);
  } else {
    yunxianItems.push('流年：未找到与流年地支对应的本命宫位，流年为空。');
  }
  yunxianItems.push(`说明：叠宫仅列宫位对应关系，不改星曜；大限四化按大限命宫宫干、流年四化按流年天干，查${school === 'zhongzhou' ? '中州派异说表（戊干化科太阳、庚干化科天府、壬干化科天府）' : '河洛通行十干四化表'}；不含流月、流日、小限；不构成预测。`);

  // highlights（全部为短句，避免年份/日期/阿拉伯数字）
  const hitsNames = sanhe.patterns.hits.map((h) => h.name);
  const selfText = !feixing.disabled && feixing.self_mutations.length
    ? unique(feixing.self_mutations.map((s) => `${s.palace}自化${s.mutagen}`)).join('、')
    : '无同宫自化';
  const highlights = [
    `命宫：${soulS.branch}宫，${soulS.borrowed ? '命无正曜，借对宫' + (soulS.borrowed_from ? soulS.borrowed_from.name + '主星' + soulS.effective_major_stars.join('、') : '参看') : '主星 ' + soulS.major_stars.join('、')}。`,
    `身宫：${body.name}（${body.branch}）${body.same_as_soul ? '，命身同宫' : ''}。`,
    `命宫三方四正：${sanhe.trine_summary.palaces.join('、')}。`,
    `格局命中：${hitsNames.length ? hitsNames.join('、') : '未见本模块所列常见格局完整条件'}。`,
    `生年四化落宫：${sanhe.natal_mutagens.map((m) => `${m.star}化${m.mutagen}在${m.palace || '未定位'}`).join('、')}。`,
    `同宫自化：${selfText}。`,
  ];
  if (school === 'zhongzhou') {
    highlights.push('口径：中州派（zhongzhou）算法与四化异说表；不取来因宫、不输出宫干飞化。');
  } else {
    highlights.push('口径：河洛（heluo）现通行十干四化表；排盘沿用 iztro default；含来因宫与宫干飞化（分向心自化、离心自化）。');
  }
  highlights.push(`运限：${yunxian.year_ganzhi}年，虚岁${yunxian.nominal_age === null ? '超出范围' : cnInt(yunxian.nominal_age) + '岁'}；大限${yunxian.daxian ? '叠本命' + palaceZh(yunxian.daxian.palace_name) : '未定'}。`);

  const notes = [];
  if (school === 'zhongzhou') {
    notes.push('排盘采用 iztro zhongzhou 算法口径（中州派异说表；非中州派师承定本）；本专业层只新增 board.professional，不修改旧 board 字段。');
  } else {
    notes.push('排盘沿用 iztro default 通行版（非中州派完整排盘）；本专业层只新增 board.professional，不修改旧 board 字段与旧测试口径。');
  }
  notes.push('三合派部分取公开通行的命身、三方四正、生年四化、常见格局要点，规则化判定；格局只报命中，不硬套。');
  notes.push(SIHUA_TABLE_NOTE);
  notes.push(SIHUA_SCHOOL_NOTE);
  notes.push('飞星落宫统计仅描述宫位间四化关系密度，不是吉凶评分；自化分「向心自化/离心自化」两类（向心自化=宫干化星入对宫，离心自化=同宫落回本宫），未处理生年四化与自化叠并。');
  notes.push('本模块不提供具体事件应期、吉凶等级或职业/收入承诺。');
  if (school === 'zhongzhou') {
    notes.push('中州派口径：排盘采用 iztro zhongzhou 算法、生年四化取中州派异说表；中州派口径不取来因宫，且本模块不输出宫干飞化与来因宫（feixing.disabled=true）。');
  } else {
    notes.push('河洛通行口径（heluo）：生年四化与宫干飞化取现通行十干四化表（与 iztro 生年四化表一致）；来因宫取生年天干落宫（is_original_palace）；宫干自化分清向心自化（入对宫）与离心自化（同宫落回本宫）。');
  }
  notes.push('运限叠宫只列大限/流年十二宫与本命宫位的对应关系和四化落宫，不改星曜、不重排星曜；四化按所选流派表；不含流月、流日、小限，不构成预测。');

  const sections = [
    { id: 'sanhe-ming-shen', title: '一、命宫 · 身宫 · 命主身主', items: soulLine },
    { id: 'sanhe-trine', title: '二、三方四正与生年四化', items: trineItems },
    { id: 'sanhe-patterns', title: '三、常见格局命中（只报命中）', items: patternItems },
    { id: 'sanhe-work', title: '四、事业与工作方式提示（文化参考）', items: workItems },
  ];
  if (!feixing.disabled) {
    sections.push({ id: 'feixing-key', title: '五、飞星四化 · 重点宫位（命 · 官 · 财 · 迁）', items: keyItems });
    sections.push({ id: 'feixing-self', title: '六、自化与飞化落宫分布', items: selfItems });
  }
  sections.push({ id: 'notes', title: '七、口径与边界说明', items: notes });
  sections.push({ id: 'yunxian', title: '运限叠宫（大限 · 流年）', items: yunxianItems });

  return {
    version: '1.0.0',
    title: school === 'zhongzhou'
      ? '紫微斗数专业规则分析（三合主线 · 中州派四化异说）'
      : '紫微斗数专业规则分析（三合主线 · 飞星四化）',
    school: school === 'zhongzhou'
      ? '三合派/中州通行主线 + 中州派四化异说表（规则化要点）；排盘采用 iztro zhongzhou 算法口径，非中州派师承定本'
      : '三合派/中州通行主线 + 宫干飞星四化（规则化要点）；排盘沿用 iztro default 通行版，非中州派师承',
    school_id: school,
    sections,
    highlights,
    notes,
    disclaimer: '本分析为传统紫微斗数星曜象义与宫干飞化的程序化整理，仅用于文化研究与自我参考，不构成对职业、收入、健康、婚恋或人生结果的预测与承诺；请勿据此作出重大决定。',
    sanhe,
    feixing,
    yunxian,
    laiyin_palace: sanhe.laiyin_palace,
  };
}

module.exports = {
  buildBaziProfessional,
  buildZiweiProfessional,
  // 供测试/审计读取的规则表与工具
  TIAOHOU_TABLE,
  TIAOHOU_SOURCE_NOTE,
  SIHUA_TABLE,
  SIHUA_TABLE_NOTE,
  SIHUA_SCHOOL_NOTE,
  SIHUA_SCHOOL_TABLE,
  ziweiYearGanzhi,
  ziweiPalaceAt,
  ziweiOverlay,
  buildZiweiYunxian,
  BRANCH_HIDDEN,
  tenGod,
  buildGeju,
  buildTiaohou,
  buildSanhe,
  buildFeixing,
  buildGanzhiRelations,
  buildShensha,
  yearGanzhi,
  transitEffect,
  transitRelations,
  buildLiunian,
  buildLiuyue,
  buildLiuri,
};
