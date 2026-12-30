'use strict';
/*
 * 八字 / 紫微斗数 本地排盘引擎 · oracle-bazi-ziwei v1.0.0
 * ---------------------------------------------------------------------------
 * 唯一职责：读取 vendor 里锁版的 lunar-javascript@1.7.8 与 iztro@2.7.1，对合成
 * 输入做严格校验后纯计算排盘，输出结构化 JSON。完全纯函数：不读写 data/、不联网、
 * 不打印密钥、不使用当前时间（除输入本身）。越界 / 非法输入一律返回可读中文错误，
 * 绝不依赖库的静默纠正（例如 Solar.fromYmd 对 2 月 30 日不会报错，本层自行校验）。
 *
 * 模块导出：{ bazi(input), ziwei(input) }，二者都返回
 *   { ok:true, module, engine:{name,version}, board, rule_tags, warnings, meta }
 * 或 { ok:false, error:"用户可读中文", code:"..." }（不 throw）。
 *
 * 也可命令行运行：`node oracle_bazi_ziwei.js bazi|ziwei`，从 stdin 读一行 JSON，
 * 向 stdout 输出一行 JSON（退出码为 0，错误同样以 JSON 返回）。
 *
 * 口径（写死并记录进 rule_tags / meta，便于追溯）：
 *   八字  - 子初换日 23:00（zi_mode="zichu"，setSect(1)）；晚子时 24:00
 *           （zi_mode="wanzi"，setSect(2)）；年柱以立春为界、月柱按节令；
 *           大运顺逆按性别 + 交立春后年干阴阳，起运 sect 与 setSect 一致显式传。
 *   紫微  - iztro 主流通行版 algorithm="default"；yearDivide/horoscopeDivide
 *           固定 "normal"（正月初一年界）；dayDivide="forward"（23:00 起归次日）；
 *           fixLeap=true（闰月 >15 起按下月）。
 *   真太阳时 - 仅八字且 true_solar_time=true 时启用；公式 = 经度时差 4min/度
 *           （相对东经 120° 标准子午线）+ 均时差近似式，四舍五入到分钟，再排盘。
 */
const { Solar, Lunar } = require('./vendor/lunar-javascript/lunar.js');
const {
  buildBaziProfessional, buildZiweiProfessional, yearGanzhi,
  transitEffect, transitRelations, buildLiunian, buildLiuyue, buildLiuri,
  buildGanzhiRelations, buildShensha,
  ziweiYearGanzhi, ziweiPalaceAt, ziweiOverlay, buildZiweiYunxian,
} = require('./bazi_ziwei_professional');

const MODULE_VERSION = '1.0.0';
const LUNAR_VERSION = '1.7.8';
const IZTRO_VERSION = '2.7.1';
const ENGINE_BAZI = 'lunar-javascript';
const ENGINE_ZIWEI = 'iztro';

const MIN_YEAR = 1900;
const MAX_YEAR = 2100;

const STEMS = '甲乙丙丁戊己庚辛壬癸';
const BRANCHES = '子丑寅卯辰巳午未申酉戌亥';
const YANG_STEMS = '甲丙戊庚壬';

const STEM_ELEMENT = {
  甲: '木', 乙: '木', 丙: '火', 丁: '火', 戊: '土',
  己: '土', 庚: '金', 辛: '金', 壬: '水', 癸: '水',
};
const BRANCH_ELEMENT = {
  子: '水', 丑: '土', 寅: '木', 卯: '木', 辰: '土', 巳: '火',
  午: '火', 未: '土', 申: '金', 酉: '金', 戌: '土', 亥: '水',
};
// 生克关系（我 → 目标）
const GENERATES = { 木: '火', 火: '土', 土: '金', 金: '水', 水: '木' }; // 我生
const GENERATED_BY = { 木: '水', 火: '木', 土: '火', 金: '土', 水: '金' }; // 生我
const CONTROLS = { 木: '土', 火: '金', 土: '水', 金: '木', 水: '火' }; // 我克
const CONTROLLED_BY = { 木: '金', 火: '水', 土: '木', 金: '火', 水: '土' }; // 克我

const DAYS_IN_MONTH = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];

// ---------------------------------------------------------------------------
// 基础工具
// ---------------------------------------------------------------------------

function isLeapYear(y) {
  return (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
}

function daysInMonth(y, m) {
  if (m === 2) return isLeapYear(y) ? 29 : 28;
  return DAYS_IN_MONTH[m - 1];
}

function dayOfYear(y, m, d) {
  let n = d;
  for (let i = 1; i < m; i++) n += daysInMonth(y, i);
  return n;
}

function isInt(v) {
  return typeof v === 'number' && Number.isFinite(v) && Number.isInteger(v);
}

function pad2(n) {
  return String(n).padStart(2, '0');
}

function fmtDatetime(y, mo, d, h, mi) {
  return `${y}-${pad2(mo)}-${pad2(d)} ${pad2(h)}:${pad2(mi)}`;
}

/** 自定义可读错误：带稳定 code。 */
class OracleError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

function fail(code, message) {
  return { ok: false, error: message, code };
}

function wrapError(e) {
  if (e instanceof OracleError) return fail(e.code, e.message);
  return fail('internal-error', '排盘内部错误');
}

// ---------------------------------------------------------------------------
// 输入校验
// ---------------------------------------------------------------------------

function requireInt(v, name, code) {
  if (!isInt(v)) throw new OracleError(code, `${name} 必须是整数`);
  return v;
}

function requireBool(v, name, code) {
  if (typeof v !== 'boolean') throw new OracleError(code, `${name} 必须是布尔值`);
  return v;
}

/** 校验并规范化公共日期/性别字段；返回规范化对象。 */
function commonDateFields(input, opts = {}) {
  if (input === null || typeof input !== 'object' || Array.isArray(input)) {
    throw new OracleError('bad-input', '输入必须是 JSON 对象');
  }
  const calendar = input.calendar;
  if (calendar !== 'solar' && calendar !== 'lunar') {
    throw new OracleError('invalid-calendar', 'calendar 必须是 "solar" 或 "lunar"');
  }
  const year = requireInt(input.year, 'year', 'invalid-year');
  const month = requireInt(input.month, 'month', 'invalid-month');
  const day = requireInt(input.day, 'day', 'invalid-day');
  const hour = requireInt(input.hour, 'hour', 'invalid-hour');
  const minute = requireInt(input.minute, 'minute', 'invalid-minute');
  if (year < MIN_YEAR || year > MAX_YEAR) {
    throw new OracleError('year-out-of-range', `year 必须在 ${MIN_YEAR}–${MAX_YEAR} 之间`);
  }
  if (hour < 0 || hour > 23) throw new OracleError('invalid-hour', 'hour 必须在 0–23 之间');
  if (minute < 0 || minute > 59) throw new OracleError('invalid-minute', 'minute 必须在 0–59 之间');

  const gender = input.gender;
  if (gender !== 'male' && gender !== 'female') {
    throw new OracleError('invalid-gender', 'gender 必须是 "male" 或 "female"（大运顺逆必需）');
  }

  let isLeap = false;
  if (input.is_leap_month !== undefined && input.is_leap_month !== null) {
    isLeap = requireBool(input.is_leap_month, 'is_leap_month', 'invalid-is-leap-month');
  }
  if (month < 0) isLeap = true; // 农历负月份 = 闰月（库约定）

  const absMonth = Math.abs(month);

  // 公历/农历日期合法性：本层自行校验，不依赖库静默纠正。
  if (calendar === 'solar') {
    if (isLeap) throw new OracleError('invalid-leap-month', '公历输入不接受闰月标记');
    if (absMonth < 1 || absMonth > 12) throw new OracleError('invalid-month', '公历 month 必须在 1–12 之间');
    if (day < 1 || day > daysInMonth(year, absMonth)) {
      throw new OracleError('invalid-date', `公历日期非法：${year}-${absMonth}-${day}`);
    }
  } else {
    if (absMonth < 1 || absMonth > 12) throw new OracleError('invalid-month', '农历 month 必须在 1–12 之间');
    const libMonth = isLeap ? -absMonth : absMonth;
    try {
      const l = Lunar.fromYmd(year, libMonth, day);
      if (!l) throw new Error('lunar null');
    } catch (e) {
      throw new OracleError('invalid-date', `农历日期非法：${year}年${isLeap ? '闰' : ''}${absMonth}月${day}日（${e.message}）`);
    }
  }

  return { calendar, year, month, absMonth, isLeap, day, hour, minute, gender };
}

// ---------------------------------------------------------------------------
// 真太阳时（固定近似公式）
// ---------------------------------------------------------------------------

/** 均时差（分钟），标准近似式。N=年积日，B=(2π/365)(N-81)。 */
function equationOfTimeMinutes(y, m, d) {
  const N = dayOfYear(y, m, d);
  const B = (2 * Math.PI / 365) * (N - 81);
  return 9.87 * Math.sin(2 * B) - 7.53 * Math.cos(B) - 1.5 * Math.sin(B);
}

/**
 * 把民用钟表时间换算为真太阳时（分钟四舍五入）。
 * 返回 {y, m, d, hour, minute, offsetMinutes, formula, eotMinutes, lonMinutes}。
 */
function trueSolarAdjust(y, m, d, hour, minute, longitude) {
  const eot = equationOfTimeMinutes(y, m, d);
  const lonMinutes = 4 * (longitude - 120);
  const offset = lonMinutes + eot;
  const totalMinutes = Math.round(hour * 60 + minute + offset);
  const dayOffset = Math.floor(totalMinutes / 1440);
  let minutes = totalMinutes - dayOffset * 1440;
  if (minutes < 0) minutes += 1440; // 保险（floor 已保证 0..1439，此处不触发）
  const adjSolar = Solar.fromYmd(y, m, d).next(dayOffset);
  const [ay, am, ad] = adjSolar.toYmd().split('-').map(Number);
  const ah = Math.floor(minutes / 60);
  const amin = minutes % 60;
  const formula = `真太阳时 = 民用时 + 4min/度×(经度-120°) + 均时差；经度${longitude}°（东经为正）→ 经度时差 ${lonMinutes.toFixed(2)} 分，均时差 ${eot.toFixed(2)} 分，合计 ${offset.toFixed(2)} 分（四舍五入到分）`;
  return {
    y: ay, m: am, d: ad, hour: ah, minute: amin,
    offsetMinutes: Math.round(offset),
    eotMinutes: eot, lonMinutes,
    formula,
  };
}

// ---------------------------------------------------------------------------
// 八字
// ---------------------------------------------------------------------------

/** 校验并规范化 bazi 输入。 */
function normalizeBaziInput(input) {
  const c = commonDateFields(input);
  const ziMode = input.zi_mode === undefined || input.zi_mode === null ? 'zichu' : input.zi_mode;
  if (ziMode !== 'zichu' && ziMode !== 'wanzi') {
    throw new OracleError('invalid-zi-mode', 'zi_mode 必须是 "zichu" 或 "wanzi"');
  }
  const trueSolar = input.true_solar_time === undefined || input.true_solar_time === null
    ? false : requireBool(input.true_solar_time, 'true_solar_time', 'invalid-true-solar-time');
  let longitude = null;
  if (input.longitude !== undefined && input.longitude !== null && input.longitude !== '') {
    if (typeof input.longitude !== 'number' || !Number.isFinite(input.longitude)) {
      throw new OracleError('invalid-longitude', 'longitude 必须是数字（东经为正）');
    }
    longitude = input.longitude;
  }
  if (trueSolar && longitude === null) {
    throw new OracleError('true-solar-time-requires-longitude', '启用真太阳时（true_solar_time=true）必须提供 longitude');
  }
  if (longitude !== null && (longitude < -180 || longitude > 180)) {
    throw new OracleError('invalid-longitude', 'longitude 需在 -180–180 之间（东经为正）');
  }
  // 岁运可选输入：transit_year / transit_month / liuri_start / liuri_days。
  const out = {
    ...c,
    ziMode,
    trueSolar,
    longitude,
    genderNum: c.gender === 'male' ? 1 : 0,
  };
  const rawTransitYear = input.transit_year !== undefined ? input.transit_year : input.transitYear;
  if (rawTransitYear !== undefined && rawTransitYear !== null) {
    if (!isInt(rawTransitYear) || rawTransitYear < 1900 || rawTransitYear > 2100) {
      throw new OracleError('invalid-transit-year', 'transit_year 必须是 1900–2100 之间的整数');
    }
    out.transitYear = rawTransitYear;
  } else if (rawTransitYear === null) {
    throw new OracleError('invalid-transit-year', 'transit_year 必须是 1900–2100 之间的整数');
  }
  const rawTransitMonth = input.transit_month !== undefined ? input.transit_month : input.transitMonth;
  if (rawTransitMonth !== undefined && rawTransitMonth !== null) {
    if (!isInt(rawTransitMonth) || rawTransitMonth < 1 || rawTransitMonth > 12) {
      throw new OracleError('invalid-transit-month', 'transit_month 必须是 1–12 之间的整数');
    }
    out.transitMonth = rawTransitMonth;
  } else if (rawTransitMonth === null) {
    throw new OracleError('invalid-transit-month', 'transit_month 必须是 1–12 之间的整数');
  }
  const rawLiuriStart = input.liuri_start !== undefined ? input.liuri_start : input.liuriStart;
  if (rawLiuriStart !== undefined && rawLiuriStart !== null) {
    if (typeof rawLiuriStart !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(rawLiuriStart)) {
      throw new OracleError('invalid-liuri-start', 'liuri_start 必须是 YYYY-MM-DD 格式的真实日期');
    }
    const [ly, lm, ld] = rawLiuriStart.split('-').map(Number);
    if (ly < 1900 || ly > 2100 || lm < 1 || lm > 12 || ld < 1 || ld > daysInMonth(ly, lm)) {
      throw new OracleError('invalid-liuri-start', 'liuri_start 必须是 YYYY-MM-DD 格式的真实日期');
    }
    out.liuriStart = rawLiuriStart;
  } else if (rawLiuriStart === null) {
    throw new OracleError('invalid-liuri-start', 'liuri_start 必须是 YYYY-MM-DD 格式的真实日期');
  }
  const rawLiuriDays = input.liuri_days !== undefined ? input.liuri_days : input.liuriDays;
  if (rawLiuriDays !== undefined && rawLiuriDays !== null) {
    if (!isInt(rawLiuriDays) || rawLiuriDays < 1 || rawLiuriDays > 31) {
      throw new OracleError('invalid-liuri-days', 'liuri_days 必须是 1–31 之间的整数');
    }
    out.liuriDays = rawLiuriDays;
  } else if (rawLiuriDays === null) {
    throw new OracleError('invalid-liuri-days', 'liuri_days 必须是 1–31 之间的整数');
  }
  return out;
}

/** 把规范化输入换算成「排盘用公历时刻」，并返回中间记录。 */
function resolveBaziSolar(inp) {
  let sy, sm, sd, sh, smin;
  if (inp.calendar === 'solar') {
    sy = inp.year; sm = inp.absMonth; sd = inp.day; sh = inp.hour; smin = inp.minute;
  } else {
    const libMonth = inp.isLeap ? -inp.absMonth : inp.absMonth;
    const l = Lunar.fromYmd(inp.year, libMonth, inp.day);
    const s = l.getSolar();
    [sy, sm, sd] = s.toYmd().split('-').map(Number);
    sh = inp.hour; smin = inp.minute;
  }
  const civil = { y: sy, m: sm, d: sd, hour: sh, minute: smin };
  let adjusted = null;
  if (inp.trueSolar && inp.longitude !== null) {
    adjusted = trueSolarAdjust(sy, sm, sd, sh, smin, inp.longitude);
  }
  const use = adjusted ? adjusted : civil;
  return { civil, adjusted, use };
}

function shiShenCountFromPillars(pillars) {
  const count = {};
  const add = (k) => { count[k] = (count[k] || 0) + 1; };
  for (const p of ['year', 'month', 'time']) {
    const g = pillars[p].stem_shi_shen;
    if (g) add(g);
    for (const z of pillars[p].zhi_shi_shen) add(z);
  }
  add('日主'); // day stem itself
  for (const z of pillars.day.zhi_shi_shen) add(z);
  return count;
}

/**
 * 固定扶抑启发式（简化，非师承）：按四柱天干 + 地支本气 + 月令加权，判断身强身弱，
 * 给出喜用五行与对应十神类别。规则确定、可解释，标签化为“简化启发式”。
 */
function favorableHeuristic(dayStem, pillars) {
  const D = STEM_ELEMENT[dayStem];
  const support = [GENERATED_BY[D], D]; // 印、比劫
  const elements = [];
  for (const p of ['year', 'month', 'day', 'time']) elements.push(STEM_ELEMENT[pillars[p].stem]);
  for (const p of ['year', 'month', 'day', 'time']) {
    const hg = pillars[p].hide_gan;
    if (hg && hg.length) elements.push(STEM_ELEMENT[hg[0]]); // 本气
  }
  let supportCount = 0;
  let drainCount = 0;
  for (const e of elements) {
    if (support.includes(e)) supportCount++; else drainCount++;
  }
  const monthMain = pillars.month.hide_gan && pillars.month.hide_gan.length
    ? STEM_ELEMENT[pillars.month.hide_gan[0]] : null;
  const deLing = monthMain !== null && support.includes(monthMain);
  const score = supportCount - drainCount + (deLing ? 2 : -2);
  const strong = score >= 0;

  let elementsFav, godsFav, verdict;
  if (strong) {
    elementsFav = [CONTROLLED_BY[D], CONTROLS[D], GENERATES[D]]; // 官杀、财、食伤
    godsFav = ['官杀', '财', '食伤'];
    verdict = '身强';
  } else {
    elementsFav = [GENERATED_BY[D], D]; // 印、比劫
    godsFav = ['印', '比劫'];
    verdict = '身弱';
  }
  const reason =
    `扶抑法简化启发式：日主${dayStem}（${D}），月令${monthMain || '?'}（${deLing ? '当令' : '不当令'}），` +
    `四柱天干+地支本气同类（${support.join('、')}）${supportCount}处、异类${drainCount}处，` +
    `综合判${verdict}，故取${godsFav.join('、')}（对应五行 ${elementsFav.join('、')}）为喜用方向。`;
  // 五行角色（固定启发式，只到五行层面；非格局定论）。按任务约定：
  // 用神 = elements[0]，喜神 = elements.slice(1)，忌神 = 克用神，仇神 = 生忌神，闲神 = 其余。
  const useEl = elementsFav[0];
  const jiEl = CONTROLLED_BY[useEl];
  const chouEl = GENERATED_BY[jiEl];
  const allFive = ['木', '火', '土', '金', '水'];
  const usedByRole = new Set([useEl, ...elementsFav.slice(1), jiEl, chouEl]);
  const roles = {
    rule: '扶抑五行角色启发式（非格局定论）',
    用神: [useEl],
    喜神: elementsFav.slice(1),
    忌神: [jiEl],
    仇神: [chouEl],
    闲神: allFive.filter((e) => !usedByRole.has(e)),
  };
  return {
    method: '扶抑法-简化启发式（非师承，仅供参考）',
    verdict,
    day_master_element: D,
    elements: elementsFav,
    ten_gods: godsFav,
    support_count: supportCount,
    drain_count: drainCount,
    de_ling: deLing,
    month_main_element: monthMain,
    reason,
    note: '固定规则标签，非专业命理保证；仅供文化娱乐参考。',
    roles,
  };
}

/** 流月节气日期（12 个节）：返回 [{name:'立春', start_term:'立春', start_date:'YYYY-MM-DD'}]。 */
function jieqiMonthsOfYear(year) {
  const solar = Solar.fromYmdHms(year, 6, 1, 12, 0, 0);
  const table = solar.getLunar().getJieQiTable();
  const terms = ['立春', '惊蛰', '清明', '立夏', '芒种', '小暑', '立秋', '白露', '寒露', '立冬', '大雪'];
  const names = ['寅月', '卯月', '辰月', '巳月', '午月', '未月', '申月', '酉月', '戌月', '亥月', '子月', '丑月'];
  const out = [];
  for (let i = 0; i < 12; i++) {
    const term = i < 11 ? terms[i] : '小寒';
    let s = null;
    if (i < 11) s = table[term] || null;
    else s = table['XIAO_HAN'] || table[term] || null;
    if (!s) {
      try {
        const t2 = Solar.fromYmdHms(year + 1, 6, 1, 12, 0, 0).getLunar().getJieQiTable();
        s = t2['小寒'] || null;
      } catch (e) { s = null; }
    }
    out.push({ name: names[i], start_term: term, start_date: s ? s.toYmd() : null });
  }
  return out;
}

/** 日期加天数（纯整数运算，不依赖 Date）。 */
function addDaysCivil(y, m, d, add) {
  let yy = y, mm = m, dd = d + add;
  while (dd > daysInMonth(yy, mm)) { dd -= daysInMonth(yy, mm); mm += 1; if (mm > 12) { mm = 1; yy += 1; } }
  return { y: yy, m: mm, d: dd };
}

/** 流日列表：仅取日期日柱（getDayInGanZhi，与 23 点换日无关）。 */
function liuriDaysOf(start, days) {
  const [sy, sm, sd] = start.split('-').map(Number);
  const out = [];
  for (let i = 0; i < days; i++) {
    const c = addDaysCivil(sy, sm, sd, i);
    const l = Solar.fromYmd(c.y, c.m, c.d).getLunar();
    out.push({
      date: `${c.y}-${pad2(c.m)}-${pad2(c.d)}`,
      ganzhi: l.getDayInGanZhi(),
      gan: l.getDayGan(),
      zhi: l.getDayZhi(),
    });
  }
  return out;
}

function pillarToObject(ec, p) {
  return {
    ganzhi: ec['get' + p](),
    stem: ec['get' + p + 'Gan'](),
    branch: ec['get' + p + 'Zhi'](),
    stem_element: STEM_ELEMENT[ec['get' + p + 'Gan']()],
    branch_element: BRANCH_ELEMENT[ec['get' + p + 'Zhi']()],
    stem_shi_shen: ec['get' + p + 'ShiShenGan'](),
    hide_gan: ec['get' + p + 'HideGan'](),
    zhi_shi_shen: ec['get' + p + 'ShiShenZhi'](),
    wuxing: ec['get' + p + 'WuXing'](),
    nayin: ec['get' + p + 'NaYin'](),
    dishi: ec['get' + p + 'DiShi'](),
    xun: ec['get' + p + 'Xun'](),
    xun_kong: ec['get' + p + 'XunKong'](),
  };
}

function computeBaziBoard(inp) {
  const { civil, adjusted, use } = resolveBaziSolar(inp);
  const solar = Solar.fromYmdHms(use.y, use.m, use.d, use.hour, use.minute, 0);
  const lunar = solar.getLunar();
  const ec = lunar.getEightChar();
  ec.setSect(inp.ziMode === 'zichu' ? 1 : 2);
  const yunSect = inp.ziMode === 'zichu' ? 1 : 2;
  const yun = ec.getYun(inp.genderNum, yunSect);

  const pillars = {
    year: pillarToObject(ec, 'Year'),
    month: pillarToObject(ec, 'Month'),
    day: pillarToObject(ec, 'Day'),
    time: pillarToObject(ec, 'Time'),
  };

  const daYun = yun.getDaYun(9).slice(1).map((d) => ({
    index: d.getIndex(),
    ganzhi: d.getGanZhi(),
    start_year: d.getStartYear(),
    end_year: d.getEndYear(),
    start_age: d.getStartAge(),
    end_age: d.getEndAge(),
  }));

  const dayStem = pillars.day.stem;
  const favorable = favorableHeuristic(dayStem, pillars);
  // 岁运（可选）：流年、流月节气、流日；未指定时不计算。
  let transit = null;
  let transitDays = null;
  if (inp.transitYear !== undefined) {
    transit = {
      year: inp.transitYear,
      month: inp.transitMonth !== undefined ? inp.transitMonth : null,
      months: jieqiMonthsOfYear(inp.transitYear),
    };
  }
  if (inp.liuriStart !== undefined && inp.liuriDays !== undefined) {
    transitDays = liuriDaysOf(inp.liuriStart, inp.liuriDays);
  }
  if (transit || transitDays) {
    transit = {
      year: transit ? transit.year : null,
      month: transit ? transit.month : null,
      months: transit ? transit.months : null,
      days: transitDays,
    };
  }
  // 专业规则层：保留旧 favorable / 旧字段不变，仅新增 board.professional。
  const professional = buildBaziProfessional({
    dayStem,
    monthBranch: pillars.month.branch,
    pillars,
    favorable,
    yun: daYun,
    transit,
    liuriStart: inp.liuriStart,
    liuriDays: inp.liuriDays,
  });

  const warnings = [];
  if (inp.trueSolar && adjusted) {
    if (adjusted.d !== civil.d || adjusted.hour !== civil.hour) {
      warnings.push(
        `真太阳时跨${adjusted.d !== civil.d ? '日' : ''}${adjusted.d !== civil.d && adjusted.hour !== civil.hour ? '并' : ''}${adjusted.hour !== civil.hour ? '时' : ''}界：民用 ${fmtDatetime(civil.y, civil.m, civil.d, civil.hour, civil.minute)} → 真太阳时 ${fmtDatetime(adjusted.y, adjusted.m, adjusted.d, adjusted.hour, adjusted.minute)}`
      );
    }
  }
  if (inp.ziMode === 'wanzi') {
    warnings.push('晚子时口径（24:00 换日）：23:00–23:59 日柱不换日、时柱按次日日干起五鼠遁（库 sect=2 行为）。');
  }
  if (inp.calendar === 'lunar' && inp.isLeap) {
    warnings.push(`农历闰月输入：${inp.year}年闰${inp.absMonth}月${inp.day}日。`);
  }

  return {
    calendar: inp.calendar,
    input_gender: inp.gender,
    gender: inp.gender === 'male' ? '男' : '女',
    zi_mode: inp.ziMode,
    civil_datetime: fmtDatetime(civil.y, civil.m, civil.d, civil.hour, civil.minute),
    adjusted_datetime: adjusted
      ? fmtDatetime(adjusted.y, adjusted.m, adjusted.d, adjusted.hour, adjusted.minute) : null,
    true_solar_time: inp.trueSolar,
    longitude: inp.longitude,
    formula: adjusted ? adjusted.formula : null,
    solar: solar.toYmdHms(),
    lunar: lunar.toString(),
    lunar_year: lunar.getYear(),
    lunar_month: lunar.getMonth(),
    lunar_day: lunar.getDay(),
    ganzhi: {
      year: pillars.year.ganzhi,
      month: pillars.month.ganzhi,
      day: pillars.day.ganzhi,
      time: pillars.time.ganzhi,
    },
    pillars,
    tai_yuan: ec.getTaiYuan(),
    tai_yuan_nayin: ec.getTaiYuanNaYin(),
    tai_xi: ec.getTaiXi(),
    ming_gong: ec.getMingGong(),
    shen_gong: ec.getShenGong(),
    yun: {
      forward: yun.isForward(),
      start_text: `${yun.getStartYear()}年${yun.getStartMonth()}月${yun.getStartDay()}日${yun.getStartHour()}时`,
      start_solar: yun.getStartSolar().toYmdHms(),
      list: daYun,
    },
    day_master: dayStem,
    day_master_element: STEM_ELEMENT[dayStem],
    shi_shen_count: shiShenCountFromPillars(pillars),
    five_elements_summary: favorable.reason,
    favorable,
    professional,
    warnings,
  };
}

function bazi(input) {
  try {
    const inp = normalizeBaziInput(input);
    const board = computeBaziBoard(inp);
    const ruleTags = [
      inp.ziMode === 'zichu' ? '子初换日·23:00' : '晚子时·24:00',
      '年柱立春',
      '月柱节令',
    ];
    if (inp.trueSolar) ruleTags.push('真太阳时');
    const warnings = board.warnings || [];
    const meta = {
      module_version: MODULE_VERSION,
      lunar_version: LUNAR_VERSION,
      zi_mode: inp.ziMode,
      sect: inp.ziMode === 'zichu' ? 1 : 2,
      gender_rule: '大运顺逆按性别与交立春后年干阴阳；男=1 女=0 显式传入',
      true_solar_formula: board.formula,
      professional: {
        version: '1.0.0',
        rule: '扶抑（沿用旧启发式）+ 子平格局（月令取格）+ 调候（《穷通宝鉴》逐月喜用提要）三法并参',
      },
    };
    delete board.warnings;
    return {
      ok: true,
      module: 'bazi',
      engine: { name: ENGINE_BAZI, version: LUNAR_VERSION },
      board,
      rule_tags: ruleTags,
      warnings,
      meta,
    };
  } catch (e) {
    return wrapError(e);
  }
}

// ---------------------------------------------------------------------------
// 紫微
// ---------------------------------------------------------------------------

let _iztro = null;
function loadIztro() {
  if (!_iztro) {
    if (typeof globalThis.self === 'undefined') globalThis.self = globalThis;
    _iztro = require('./vendor/iztro/iztro.min.js');
  }
  return _iztro;
}

/** iztro 时辰索引：hour 0→0(早子)、1-2→1(丑)、…、21-22→11(亥)、23→12(晚子)。 */
function timeIndexFromHour(hour) {
  return Math.floor((hour + 1) / 2);
}

function normalizeZiweiInput(input) {
  const c = commonDateFields(input);
  let fixLeap = true;
  if (input.fix_leap !== undefined && input.fix_leap !== null) {
    fixLeap = requireBool(input.fix_leap, 'fix_leap', 'invalid-fix-leap');
  }
  // 流派：heluo（默认，通行表）/ zhongzhou（中州派算法与四化异说表）。
  let school = 'heluo';
  if (input.school !== undefined && input.school !== null) {
    if (input.school !== 'heluo' && input.school !== 'zhongzhou') {
      throw new OracleError('invalid-school', 'school 必须是 "heluo" 或 "zhongzhou"');
    }
    school = input.school;
  } else if (input.school === null) {
    throw new OracleError('invalid-school', 'school 必须是 "heluo" 或 "zhongzhou"');
  }
  // 目标年份：target_year，兼容别名 transit_year；同时给出且不一致报错。
  const hasTY = input.target_year !== undefined && input.target_year !== null;
  const hasTrY = input.transit_year !== undefined && input.transit_year !== null;
  let targetYear;
  if ((input.target_year !== undefined && input.target_year !== null) || (input.transit_year !== undefined && input.transit_year !== null)) {
    if (hasTY && hasTrY && input.target_year !== input.transit_year) {
      throw new OracleError('invalid-target-year', 'target_year 与 transit_year 同时给出且不一致');
    }
    const raw = hasTY ? input.target_year : input.transit_year;
    if (!isInt(raw) || raw < 1900 || raw > 2200) {
      throw new OracleError('invalid-target-year', 'target_year 必须是 1900–2200 之间的整数');
    }
    targetYear = raw;
  }
  const out = { ...c, fixLeap, school };
  if (targetYear !== undefined) { out.targetYear = targetYear; out.target_year = targetYear; }
  if ((input.target_year !== undefined && input.target_year === null) || (input.transit_year !== undefined && input.transit_year === null)) {
    throw new OracleError('invalid-target-year', 'target_year 必须是 1900–2200 之间的整数');
  }
  return out;
}

function normStar(s) {
  const o = { name: s.name };
  if (s.brightness) o.brightness = s.brightness;
  if (s.mutagen) o.mutagen = s.mutagen;
  return o;
}

function normStarCat(s) {
  const o = { name: s.name, category: s.type };
  if (s.brightness) o.brightness = s.brightness;
  if (s.mutagen) o.mutagen = s.mutagen;
  return o;
}

function computeZiweiBoard(inp) {
  const iztro = loadIztro();
  const { astro } = iztro;
  const timeIndex = timeIndexFromHour(inp.hour);
  const genderZh = inp.gender === 'male' ? '男' : '女';

  const requestedSchool = inp.school === 'zhongzhou' ? 'zhongzhou' : 'heluo';
  let a;
  let actualAlgorithm = 'default';
  let algorithmFallbackNote = null;
  if (requestedSchool === 'zhongzhou') {
    // 实测 iztro 2.7.1 的 withOptions 支持 algorithm:'zhongzhou'，且不会污染全局配置。
    try {
      if (typeof astro.withOptions !== 'function') throw new Error('iztro withOptions 不可用');
      a = astro.withOptions({
        type: inp.calendar === 'solar' ? 'solar' : 'lunar',
        dateStr: `${inp.year}-${inp.absMonth}-${inp.day}`,
        timeIndex,
        gender: genderZh,
        isLeapMonth: inp.calendar === 'lunar' ? !!inp.isLeap : false,
        fixLeap: inp.fixLeap,
        language: 'zh-CN',
        config: { algorithm: 'zhongzhou' },
      });
      if (!a || !Array.isArray(a.palaces)) throw new Error('iztro zhongzhou 返回为空');
      actualAlgorithm = 'zhongzhou';
    } catch (e) {
      // 如实退回 default 排盘，不伪装切换。
      algorithmFallbackNote = `请求 school=zhongzhou，但 iztro zhongzhou 算法实测不可用（${e.message}），已退回 iztro default 通行版排盘（实际 algorithm=default），四化与飞星口径亦按 default 通行表处理。`;
      a = null;
    }
  }
  if (!a) {
    if (inp.calendar === 'solar') {
      a = astro.bySolar(`${inp.year}-${inp.absMonth}-${inp.day}`, timeIndex, genderZh, inp.fixLeap, 'zh-CN');
    } else {
      a = astro.byLunar(
        `${inp.year}-${inp.absMonth}-${inp.day}`,
        timeIndex,
        genderZh,
        inp.isLeap,
        inp.fixLeap,
        'zh-CN'
      );
    }
  }

  // 生年四化（禄权科忌顺序）
  const MUTAGEN_ORDER = { 禄: 0, 权: 1, 科: 2, 忌: 3 };
  const mutagens = [];
  for (const p of a.palaces) {
    for (const s of [...p.majorStars, ...p.minorStars, ...p.adjectiveStars]) {
      if (s.mutagen) mutagens.push({ star: s.name, mutagen: s.mutagen });
    }
  }
  mutagens.sort((x, y) => MUTAGEN_ORDER[x.mutagen] - MUTAGEN_ORDER[y.mutagen]);

  const yearStem = (a.rawDates && a.rawDates.chineseDate && a.rawDates.chineseDate.yearly)
    ? a.rawDates.chineseDate.yearly[0] : null;
  const yearYinYang = yearStem ? (YANG_STEMS.includes(yearStem) ? '阳年' : '阴年') : null;

  const palaces = a.palaces.map((p) => ({
    index: p.index,
    name: p.name,
    earthly_branch: p.earthlyBranch,
    heavenly_stem: p.heavenlyStem,
    is_soul_palace: p.name === '命宫',
    is_body_palace: !!p.isBodyPalace,
    is_original_palace: !!p.isOriginalPalace,
    major_stars: p.majorStars.map(normStar),
    minor_stars: p.minorStars.map(normStarCat),
    adjective_stars: p.adjectiveStars.map((s) => ({ name: s.name, category: s.type })),
    decadal: {
      range: p.decadal.range,
      heavenly_stem: p.decadal.heavenlyStem,
      earthly_branch: p.decadal.earthlyBranch,
    },
    ages: p.ages,
    changsheng12: p.changsheng12,
    boshi12: p.boshi12,
    jiangqian12: p.jiangqian12,
    suiqian12: p.suiqian12,
  }));

  const decadalList = a.decadalList().map((d) => ({
    index: d.index,
    name: d.name,
    palace_name: d.palaceName,
    heavenly_stem: d.heavenlyStem,
    earthly_branch: d.earthlyBranch,
    age_range: d.ageRange,
    year_range: d.yearRange,
    mutagen: d.mutagen,
  }));

  const board = {
    algorithm: actualAlgorithm,
    fix_leap: inp.fixLeap,
    day_divide: 'forward',
    year_divide: 'normal',
    horoscope_divide: 'normal',
    input_gender: inp.gender,
    gender: genderZh,
    calendar: inp.calendar,
    time_index: timeIndex,
    hour: inp.hour,
    minute: inp.minute,
    solar_date: a.solarDate,
    lunar_date: a.lunarDate,
    chinese_date: a.chineseDate,
    raw_dates: a.rawDates,
    time: a.time,
    time_range: a.timeRange,
    sign: a.sign,
    zodiac: a.zodiac,
    year_yin_yang: yearYinYang,
    soul_palace_branch: a.earthlyBranchOfSoulPalace,
    body_palace_branch: a.earthlyBranchOfBodyPalace,
    soul: a.soul,
    body: a.body,
    five_elements_class: a.fiveElementsClass,
    mutagens,
    palaces,
    decadal_list: decadalList,
  };
  // 专业规则层：三合主线 + 飞星四化；不改旧字段，只新增 board.professional。
  // 若中州派算法不可用已退回 default，则专业层口径也按 default（heluo）处理，避免假装切换。
  const effectiveSchool = requestedSchool === 'zhongzhou' && actualAlgorithm === 'zhongzhou' ? 'zhongzhou' : 'heluo';
  board.professional = buildZiweiProfessional(board, {
    school: effectiveSchool,
    target_year: inp.targetYear,
  });
  if (algorithmFallbackNote) board.professional.notes.push(algorithmFallbackNote);
  return board;
}

function ziwei(input) {
  try {
    const inp = normalizeZiweiInput(input);
    const board = computeZiweiBoard(inp);
    const explicitSchool = input && input.school !== undefined && input.school !== null;
    const explicitTarget = input && ((input.target_year !== undefined && input.target_year !== null)
      || (input.transit_year !== undefined && input.transit_year !== null));
    const actualZhongzhou = inp.school === 'zhongzhou' && board.algorithm === 'zhongzhou';
    const ruleTags = actualZhongzhou
      ? [
        'iztro zhongzhou 算法口径',
        `fixLeap=${inp.fixLeap}`,
        'dayDivide=forward（23:00 起归次日）',
        'yearDivide=normal（正月初一年界）',
        'horoscopeDivide=normal',
        'school=zhongzhou（中州派算法与四化异说表）',
      ]
      : [
        'iztro default 通行版',
        `fixLeap=${inp.fixLeap}`,
        'dayDivide=forward（23:00 起归次日）',
        'yearDivide=normal（正月初一年界）',
        'horoscopeDivide=normal',
      ];
    if (explicitSchool && !actualZhongzhou) ruleTags.push(`school=${inp.school}${inp.school === 'zhongzhou' ? '（请求中州派，实际退回 default）' : ''}`);
    if (explicitTarget) ruleTags.push(`targetYear=${inp.targetYear}`);
    const warnings = [];
    if (inp.school === 'zhongzhou' && board.algorithm !== 'zhongzhou') {
      warnings.push('请求 school=zhongzhou，但 iztro zhongzhou 算法不可用，实际按 iztro default 通行版排盘，口径见 board.professional.notes。');
    }
    if (inp.calendar === 'lunar' && inp.isLeap) {
      warnings.push(inp.fixLeap
        ? `农历闰月输入：${inp.year}年闰${inp.absMonth}月${inp.day}日；fixLeap=true（16 日起按下月，前 15 日按同月）。`
        : `农历闰月输入：${inp.year}年闰${inp.absMonth}月${inp.day}日；fixLeap=false（整月按闰月，不调整）。`);
    }
    if (inp.hour === 23) {
      warnings.push('23:00–23:59 属晚子时（timeIndex=12），dayDivide=forward 使整盘按次日早子时排定，solar_date 仍保留原始公历日。');
    }
    return {
      ok: true,
      module: 'ziwei',
      engine: { name: ENGINE_ZIWEI, version: IZTRO_VERSION },
      board,
      rule_tags: ruleTags,
      warnings,
      meta: {
        module_version: MODULE_VERSION,
        iztro_version: IZTRO_VERSION,
        algorithm: actualZhongzhou ? 'zhongzhou（中州派算法口径，非中州派师承定本）' : 'default（通行版，非中州派）',
        time_index_mapping: 'timeIndex = floor((hour+1)/2)：0=早子(00)、1=丑(01-02)、…、11=亥(21-22)、12=晚子(23)',
        professional: actualZhongzhou
          ? {
            version: '1.0.0',
            rule: '三合/中州通行主线（命身、三方四正、生年四化、常见格局）+ 中州派四化异说表；排盘采用 iztro zhongzhou 算法；中州派口径不取来因宫、不输出宫干飞化；非中州派师承',
          }
          : {
            version: '1.0.0',
            rule: '三合/中州通行主线（命身、三方四正、生年四化、常见格局）+ 宫干飞星四化（通行十干四化表）；排盘沿用 iztro default，非中州派师承',
          },
      },
    };
  } catch (e) {
    return wrapError(e);
  }
}

// ---------------------------------------------------------------------------
// CLI
// ---------------------------------------------------------------------------

function runCli() {
  const sub = process.argv[2];
  if (sub !== 'bazi' && sub !== 'ziwei') {
    console.log(JSON.stringify(fail('bad-command', '未知子命令，应为 bazi 或 ziwei')));
    process.exit(0);
  }
  let raw = '';
  try {
    raw = require('fs').readFileSync(0, 'utf8');
  } catch (e) {
    raw = '';
  }
  let input;
  try {
    input = JSON.parse(raw);
  } catch (e) {
    console.log(JSON.stringify(fail('bad-json', '输入不是合法 JSON')));
    process.exit(0);
  }
  const result = sub === 'bazi' ? bazi(input) : ziwei(input);
  // 写大 JSON（例如流日三十一天）时先等 stdout 真正刷完再退出，否则管道会被 process.exit 截断。
  process.stdout.write(JSON.stringify(result) + '\n', () => process.exit(0));
}

if (require.main === module) {
  runCli();
}

module.exports = {
  bazi, ziwei,
  // 岁运 / 运限纯函数导出，便于独立测试。
  yearGanzhi,
  transitEffect, transitRelations, buildLiunian, buildLiuyue, buildLiuri,
  buildGanzhiRelations, buildShensha,
  ziweiYearGanzhi, ziweiPalaceAt, ziweiOverlay, buildZiweiYunxian,
};
