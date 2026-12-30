'use strict';
/*
 * 今日求职黄历 · 本地历法 runner（almanac-v1）
 * ---------------------------------------------------------------------------
 * 唯一职责：读取 vendor 里锁版的 lunar-javascript@1.7.8，调用固定 API 计算
 * 年柱（立春日界 getYearInGanZhiByLiChun）、月柱（节令日界 getMonthInGanZhi）、
 * 日柱/时柱（子初换日 23:00 的传统日界：日柱用独立 JDN 闭式 + fromYmdHms 对拍，
 * 时柱用五鼠遁独立公式 + getTimeInGanZhi 对拍）、农历月日（含闰月）、节气、冲煞、
 * 建除（库值 + 独立公式对拍）；并用自建 120 条建议库做确定性抽样。
 * 日级主签/建除仍按日历日（date）固定，不随 23:00 换日或时辰改变。
 *
 * 参数只接受命令行固定位置的已验证字符串/整数（由 jobkit_almanac.py 用
 * shell=False 的固定参数数组传入）；本文件不读时钟、不联网、不读环境变量、
 * 不读用户资料；输出仅 JSON（stdout）。
 *
 * 子命令：
 *   day <YYYY-MM-DD> [userId] [HH:MM]   日历 + 求职签 +（可选）当前时柱（API 使用）
 *   advice <userId> <YYYY-MM-DD>        只做 FNV/mulberry32 抽样（金标/测试使用）
 *   range <start> <end>                 逐日对拍数据（测试使用，NDJSON 行）
 *   shichen <YYYY-MM-DD> [HH:MM]        24 小时逐时对拍 +（可选）当前时柱块
 *   version                             运行环境与版本信息
 */
const fs = require('fs');
const path = require('path');

const VENDOR_LUNAR = path.join(__dirname, 'vendor', 'lunar-javascript', 'lunar.js');
const { Solar } = require(VENDOR_LUNAR);
const adviceLib = require('./almanac_advice.js');

const ENGINE = 'almanac-v1';
const LUNAR_VERSION = '1.7.8';
const STEMS = '甲乙丙丁戊己庚辛壬癸';
const BRANCHES = '子丑寅卯辰巳午未申酉戌亥';
const JIANCHU = '建除满平定执破危成收开闭';
const MIN_DATE = '1900-01-01';
const MAX_DATE = '2100-12-31';
const MIN_YEAR = 1900;
const MAX_YEAR = 2100;

// ---------------------------------------------------------------------------
// 独立公式（不导入/不调用被测库的日柱、建除、时柱结果）
// ---------------------------------------------------------------------------

function floorDiv(a, b) {
  return Math.floor(a / b);
}

/** Civil-date Julian Day Number at noon (integer); no UTC timestamp math. */
function jdn(y, m, d) {
  const a = floorDiv(14 - m, 12);
  const yy = y + 4800 - a;
  const mm = m + 12 * a - 3;
  return d + floorDiv(153 * mm + 2, 5) + 365 * yy + floorDiv(yy, 4)
    - floorDiv(yy, 100) + floorDiv(yy, 400) - 32045;
}

/** 甲子=0：n = mod(JDN + 49, 60)。 */
function dayGanzhiByFormula(y, m, d) {
  const n = ((jdn(y, m, d) + 49) % 60 + 60) % 60;
  return { index: n, ganzhi: STEMS[n % 10] + BRANCHES[n % 12] };
}

/** 建除：固定子…亥=0…11，取月支；建除满平定执破危成收开闭[(日支-月建支) mod 12]。 */
function jianchuByFormula(dayGanzhi, monthGanzhi) {
  const dayZhi = BRANCHES.indexOf(dayGanzhi.charAt(1));
  const monthZhi = BRANCHES.indexOf(monthGanzhi.charAt(1));
  if (dayZhi < 0 || monthZhi < 0) throw new Error('bad ganzhi for jianchu');
  return JIANCHU.charAt(((dayZhi - monthZhi) % 12 + 12) % 12);
}

/** 时支索引：子=0…亥=11；子时 23:00–00:59，丑时 01:00–02:59，依此类推。 */
function hourBranchIndex(hour) {
  if (!Number.isInteger(hour) || hour < 0 || hour > 23) throw new Error('hour out of range');
  return floorDiv(hour + 1, 2) % 12;
}

/**
 * 五鼠遁（独立闭式）：日干索引甲=0…癸=9，子时起干=2*(日干%5)，
 * 第 b 个时支的干=(子时起干+b)%10。
 */
function hourGanzhiByFormula(dayGanIndex, branchIndex) {
  if (!Number.isInteger(dayGanIndex) || dayGanIndex < 0 || dayGanIndex > 9) throw new Error('bad day stem');
  if (!Number.isInteger(branchIndex) || branchIndex < 0 || branchIndex > 11) throw new Error('bad hour branch');
  const ziStart = 2 * (dayGanIndex % 5);
  return STEMS.charAt((ziStart + branchIndex) % 10) + BRANCHES.charAt(branchIndex);
}

/** 时辰标签，如「子时 · 23:00–00:59」（en dash U+2013）。 */
function hourLabel(index) {
  if (!Number.isInteger(index) || index < 0 || index > 11) throw new Error('bad hour branch');
  const range = index === 0 ? '23:00–00:59' : pad2(2 * index - 1) + ':00–' + pad2(2 * index) + ':59';
  return BRANCHES.charAt(index) + '时 · ' + range;
}

/**
 * 兼容旧调用：按小时取时柱。23 点晚子时由调用方传入“次日”日干；
 * 新代码请用 hourBranchIndex + hourGanzhiByFormula。
 */
function shichenByFormula(dayGanIndex, hour) {
  return hourGanzhiByFormula(dayGanIndex, hourBranchIndex(hour));
}

// ---------------------------------------------------------------------------
// 输入校验（纯公历整数；唯一公历入口 Solar.fromYmd(y,m,d)）
// ---------------------------------------------------------------------------

function daysInMonth(y, m) {
  const t = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1];
  const leap = (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
  return m === 2 && leap ? 29 : t;
}

function parseYmd(text) {
  if (typeof text !== 'string' || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(text)) {
    throw new Error('date must be YYYY-MM-DD');
  }
  const y = parseInt(text.slice(0, 4), 10);
  const m = parseInt(text.slice(5, 7), 10);
  const d = parseInt(text.slice(8, 10), 10);
  if (y < MIN_YEAR || y > MAX_YEAR || m < 1 || m > 12 || d < 1 || d > daysInMonth(y, m)) {
    throw new Error('date out of supported range or invalid: ' + text);
  }
  return { y, m, d };
}

function parseHhmm(text) {
  if (typeof text !== 'string' || !/^([01][0-9]|2[0-3]):[0-5][0-9]$/.test(text)) {
    throw new Error('time must be HH:MM');
  }
  return { h: parseInt(text.slice(0, 2), 10), mi: parseInt(text.slice(3, 5), 10) };
}

function pad2(n) { return String(n).padStart(2, '0'); }
function fmtYmd(y, m, d) { return String(y) + '-' + pad2(m) + '-' + pad2(d); }

function nextCivilDate(y, m, d) {
  if (d < daysInMonth(y, m)) return { y, m, d: d + 1 };
  if (m < 12) return { y, m: m + 1, d: 1 };
  return { y: y + 1, m: 1, d: 1 };
}

function prevCivilDate(y, m, d) {
  if (d > 1) return { y, m, d: d - 1 };
  if (m > 1) return { y, m: m - 1, d: daysInMonth(y, m - 1) };
  return { y: y - 1, m: 12, d: 31 };
}

// ---------------------------------------------------------------------------
// 一次库计算
// ---------------------------------------------------------------------------

function libraryDay(y, m, d) {
  const solar = Solar.fromYmd(y, m, d); // 唯一公历入口；参数均为 number
  const lunar = solar.getLunar();
  const yearGanzhi = lunar.getYearInGanZhiByLiChun();
  const monthGanzhi = lunar.getMonthInGanZhi();
  const libDayGanzhi = lunar.getDayInGanZhi();
  const libJianchu = lunar.getZhiXing();
  const monthNum = lunar.getMonth(); // 闰月为负
  const lunarMonth = Math.abs(monthNum);
  const lunarDay = lunar.getDay();
  const monthChinese = lunar.getMonthInChinese();
  const dayChinese = lunar.getDayInChinese();
  const jieQi = lunar.getJieQi() || '';
  const chongShengXiao = lunar.getDayChongShengXiao();
  const sha = lunar.getDaySha();
  return {
    yearGanzhi,
    monthGanzhi,
    libDayGanzhi,
    libJianchu,
    lunarDate: monthChinese + '月' + dayChinese,
    isLeapMonth: monthNum < 0,
    lunarMonth,
    lunarDay,
    solarTerm: jieQi || null,
    chongSha: '冲' + chongShengXiao + ' 煞' + sha,
  };
}

function buildCalendar(y, m, d) {
  const lib = libraryDay(y, m, d);
  const formula = dayGanzhiByFormula(y, m, d);
  const formulaJianchu = jianchuByFormula(formula.ganzhi, lib.monthGanzhi);
  return {
    date: fmtYmd(y, m, d),
    // 独立公式为日柱/建除的最终口径；库值只做逐日对拍。
    ganzhi: {
      year: lib.yearGanzhi,
      month: lib.monthGanzhi,
      day: formula.ganzhi,
    },
    lunarDate: lib.lunarDate,
    isLeapMonth: lib.isLeapMonth,
    lunarMonth: lib.lunarMonth,
    lunarDay: lib.lunarDay,
    solarTerm: lib.solarTerm,
    jianchu: formulaJianchu,
    chongSha: lib.chongSha,
    // 对拍诊断（不会原样进 API；Python 会再次独立计算核对）。
    checks: {
      libraryDayGanzhi: lib.libDayGanzhi,
      libraryJianchu: lib.libJianchu,
      dayGanzhiAgrees: lib.libDayGanzhi === formula.ganzhi,
      jianchuAgrees: lib.libJianchu === formulaJianchu,
    },
  };
}

/**
 * 时辰级历法块（子初换日 23:00）。
 * - 传统日 = 从 23:00 子时开始到当日 22:59 结束；23:xx 已属次日子时，日柱取次日。
 * - 年柱/月柱保持日级口径（立春/节令日界，按当前日历日），不因 23:00 日柱换日而改。
 * - 时柱 = 五鼠遁(传统日干, 时支)；时支索引 = floor((h+1)/2)%12。
 * - hours 为当前传统日的十二时辰（子时 23:00 起顺排），每项带所属日柱。
 * - 建除不在此处重算：仍用日级 calendar.jianchu（主签按日固定）。
 */
function buildHour(y, m, d, hhmm, cal) {
  const { h, mi } = parseHhmm(hhmm);
  const base = cal || buildCalendar(y, m, d);
  const start = h === 23 ? { y, m, d } : prevCivilDate(y, m, d);
  const target = h === 23 ? nextCivilDate(y, m, d) : { y, m, d };
  const targetText = fmtYmd(target.y, target.m, target.d);
  const startText = fmtYmd(start.y, start.m, start.d);
  const dayGanzhi = dayGanzhiByFormula(target.y, target.m, target.d).ganzhi;
  const dayStem = STEMS.indexOf(dayGanzhi.charAt(0));
  const active = hourBranchIndex(h);
  const timeGanzhi = hourGanzhiByFormula(dayStem, active);

  const hours = [];
  for (let b = 0; b < 12; b++) {
    hours.push({
      index: b,
      branch: BRANCHES.charAt(b),
      label: hourLabel(b),
      timeGanzhi: hourGanzhiByFormula(dayStem, b),
      dayGanzhi,
      start: b === 0 ? startText + ' 23:00' : targetText + ' ' + pad2(2 * b - 1) + ':00',
      end: b === 0 ? targetText + ' 00:59' : targetText + ' ' + pad2(2 * b) + ':59',
      active: b === active,
    });
  }

  // 库对拍：仅此处用带小时的 fromYmdHms 取 getTimeInGanZhi / getDayInGanZhiExact；
  // 年/月仍与日级口径比较（getYearInGanZhiByLiChun / getMonthInGanZhi），不参与换日。
  const lunarExact = Solar.fromYmdHms(y, m, d, h, mi, 0).getLunar();
  const libDayExact = lunarExact.getDayInGanZhiExact();
  const libTime = lunarExact.getTimeInGanZhi();
  return {
    asOf: hhmm,
    dayGanzhi,
    hourGanzhi: timeGanzhi,
    hourBranch: BRANCHES.charAt(active),
    hourLabel: hourLabel(active),
    hourIndex: active,
    dayStart: startText + ' 23:00',
    hours,
    checks: {
      libraryDayGanzhi: base.ganzhi.day,
      libraryDayExact: libDayExact,
      libraryTimeGanzhi: libTime,
      dayExactAgrees: libDayExact === dayGanzhi,
      hourAgrees: libTime === timeGanzhi,
      branchAgrees: lunarExact.getTimeZhi() === BRANCHES.charAt(active),
      yearMonthAgrees: lunarExact.getYearInGanZhiByLiChun() === base.ganzhi.year
        && lunarExact.getMonthInGanZhi() === base.ganzhi.month,
    },
  };
}

// ---------------------------------------------------------------------------
// 子命令
// ---------------------------------------------------------------------------

function cmdDay(args) {
  const dateText = args[0];
  const userId = args.length > 1 && args[1] ? String(args[1]) : 'local';
  if (!/^[A-Za-z0-9_.-]{1,64}$/.test(userId)) throw new Error('bad userId');
  const { y, m, d } = parseYmd(dateText);
  const calendar = buildCalendar(y, m, d);
  const advice = adviceLib.sampleAdvice(userId, dateText, calendar.jianchu);
  const out = {
    ok: true,
    engine: ENGINE,
    lunarVersion: LUNAR_VERSION,
    date: dateText,
    calendar,
    advice,
  };
  // 可选第三参 HH:MM（上海本地时间）；缺省时输出与旧日级结果逐字段一致。
  if (args.length > 2) out.hour = buildHour(y, m, d, String(args[2]), calendar);
  return out;
}

function cmdAdvice(args) {
  const userId = String(args[0] || '');
  const dateText = String(args[1] || '');
  if (!/^[A-Za-z0-9_.-]{1,64}$/.test(userId)) throw new Error('bad userId');
  const { y, m, d } = parseYmd(dateText);
  const lib = libraryDay(y, m, d);
  const formula = dayGanzhiByFormula(y, m, d);
  const jianchu = jianchuByFormula(formula.ganzhi, lib.monthGanzhi);
  const selected = adviceLib.sampleAdvice(userId, dateText, jianchu);
  return { ok: true, engine: ENGINE, lunarVersion: LUNAR_VERSION, date: dateText, ...selected };
}

function cmdRange(args) {
  let cur = parseYmd(String(args[0] || ''));
  const end = parseYmd(String(args[1] || ''));
  const startKey = cur.y * 10000 + cur.m * 100 + cur.d;
  const endKey = end.y * 10000 + end.m * 100 + end.d;
  if (startKey > endKey) throw new Error('range start after end');
  const lines = [];
  let count = 0;
  while (true) {
    const key = cur.y * 10000 + cur.m * 100 + cur.d;
    if (key > endKey) break;
    count += 1;
    if (count > 80000) throw new Error('range too large');
    const cal = buildCalendar(cur.y, cur.m, cur.d);
    lines.push([
      cal.date,
      cal.ganzhi.year,
      cal.ganzhi.month,
      cal.checks.libraryDayGanzhi,
      cal.ganzhi.day,
      cal.checks.libraryJianchu,
      cal.jianchu,
      cal.solarTerm || '',
    ].join('|'));
    if (key === endKey) break;
    cur = nextCivilDate(cur.y, cur.m, cur.d);
  }
  return { ok: true, count, lines };
}

function cmdShichen(args) {
  const dateText = String(args[0] || '');
  const { y, m, d } = parseYmd(dateText);
  const cal = buildCalendar(y, m, d);
  const next = nextCivilDate(y, m, d);

  // 逐时对拍（整点后 30 分）：日柱与时柱均按子初换日 23:00。
  // 23 点用次日日柱起子时干；00:00–22:59 用当日日柱。
  const hours = [];
  for (let h = 0; h < 24; h++) {
    const target = h === 23 ? next : { y, m, d };
    const dayGz = dayGanzhiByFormula(target.y, target.m, target.d).ganzhi;
    const b = hourBranchIndex(h);
    const formula = hourGanzhiByFormula(STEMS.indexOf(dayGz.charAt(0)), b);
    const lunar = Solar.fromYmdHms(y, m, d, h, 30, 0).getLunar();
    hours.push({
      hour: h,
      timeGanzhi: formula,
      libraryTimeGanzhi: lunar.getTimeInGanZhi(),
      dayGanzhi: dayGz,
      libraryDayGanzhiExact: lunar.getDayInGanZhiExact(),
      dayGanzhiExact: lunar.getDayInGanZhiExact(),
      dayGanzhiExact2: lunar.getDayInGanZhiExact2(),
      agrees: formula === lunar.getTimeInGanZhi() && dayGz === lunar.getDayInGanZhiExact()
        && BRANCHES.charAt(b) === lunar.getTimeZhi(),
    });
  }
  const allHoursAgree = hours.every((x) => x.agrees);
  const out = {
    ok: true,
    date: dateText,
    calendar: cal,
    hours,
    checks: {
      ziLibrary: hours[0].libraryTimeGanzhi,
      lateZiLibrary: hours[23].libraryTimeGanzhi,
      ziAgrees: hours[0].agrees,
      lateZiAgrees: hours[23].agrees,
      allHoursAgree,
      libraryDayGanzhi: cal.ganzhi.day,
    },
  };
  // 可选第二参 HH:MM：附当前时柱块（与 day 命令的 hour 相同）。
  if (args.length > 1 && args[1] !== '') out.hour = buildHour(y, m, d, String(args[1]), cal);
  return out;
}

function cmdVersion() {
  return {
    ok: true,
    engine: ENGINE,
    lunarVersion: LUNAR_VERSION,
    adviceVersion: adviceLib.ADVICE_VERSION,
    node: process.version,
  };
}

function main() {
  const argv = process.argv.slice(2);
  const cmd = argv[0];
  const rest = argv.slice(1);
  let out;
  if (cmd === 'day') out = cmdDay(rest);
  else if (cmd === 'advice') out = cmdAdvice(rest);
  else if (cmd === 'range') out = cmdRange(rest);
  else if (cmd === 'shichen') out = cmdShichen(rest);
  else if (cmd === 'version') out = cmdVersion();
  else throw new Error('unknown command: ' + String(cmd));
  process.stdout.write(JSON.stringify(out) + '\n');
}

try {
  const problems = adviceLib.validateLibrary();
  if (problems.length) throw new Error('advice library invalid: ' + problems[0]);
  main();
} catch (err) {
  process.stderr.write('almanac_engine: ' + (err && err.message ? err.message : String(err)) + '\n');
  process.exitCode = 2;
}
