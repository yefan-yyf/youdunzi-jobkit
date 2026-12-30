'use strict';

/**
 * liuyao_professional.js —— 六爻「专业盘解」确定性扩展（task-94）
 * ---------------------------------------------------------------------------
 * 只读取 oracle_liuyao.js 已生成的 chart（vendor/liuyao 排盘结果），不联网、不读
 * 文件、不用随机数、不修改 chart/analysis/rule_tags。输入问题只用于把问事主题
 * 映射为六亲用神，不回显、不改写问题原文。
 *
 * 问事口径（options.question_profile，或第三参传 'job' / 'general'）：
 *   - 'job'（默认，向后兼容）：求职专用口径（原有六类细目）。
 *   - 'general'：通用问事口径（财运、感情、学业、事业、健康、竞争合作、子女作品、
 *     官司、失物等）；空问题或未命中时暂取官鬼为通用参考用神。
 *
 * 统一输出（board.professional）：
 *   { version, title, school, sections:[{id,title,items,kind}], highlights, notes,
 *     disclaimer, useSpirit, spiritRelations, candidates, dynamics, hexagramHint }
 *
 * 文本只作传统规则的机械提示，每个结论都带「非命结论」边界，不给分数/概率/录用承诺。
 */

const PROFESSIONAL_VERSION = '1.0.0';
const PROFESSIONAL_SCHEMA_VERSION = '1.0.0';
const PROFESSIONAL_TITLE = '六爻专业盘解';
const PROFESSIONAL_SCHOOL = '京房八宫纳甲（传统六爻规则，本地确定性推导）';

const HARD = '〔规则机械推导，口径明确；非命结论〕';
const SOFT = '〔规则机械推导，口径有流派差异；非命结论〕';
const BOUNDARY = '〔规则边界说明，机械推导；非命结论〕';
const HL = '〔规则推导；非命结论〕';

const WUXING = Object.freeze(['木', '火', '土', '金', '水']);
const SHENG = Object.freeze({ 木: '火', 火: '土', 土: '金', 金: '水', 水: '木' });
const KE = Object.freeze({ 木: '土', 土: '水', 水: '火', 火: '金', 金: '木' });
const CHONG = Object.freeze({
  子: '午', 午: '子', 丑: '未', 未: '丑', 寅: '申', 申: '寅',
  卯: '酉', 酉: '卯', 辰: '戌', 戌: '辰', 巳: '亥', 亥: '巳',
});
// 地支六合（双向映射）；仅地支六合，用于应期候选，不与三合/半合混用。
const LIU_HE = Object.freeze({
  子: '丑', 丑: '子', 寅: '亥', 亥: '寅', 卯: '戌', 戌: '卯',
  辰: '酉', 酉: '辰', 巳: '申', 申: '巳', 午: '未', 未: '午',
});
// 触发地支的固定排序：子丑寅卯辰巳午未申酉戌亥。
const BRANCH_ORDER = Object.freeze(['子', '丑', '寅', '卯', '辰', '巳', '午', '未', '申', '酉', '戌', '亥']);
const STRENGTH = Object.freeze({ 旺: 3, 相: 2, 休: 1, 囚: 0, 死: 0 });

// 应期候选机制表（固定顺序）。只列地支触发条件，不是日期预测、不保证应验。
// 每项：id、label（简短标签）、condition（规则说明）。
const TIMING_MECHANISMS = Object.freeze([
  {
    id: 'void_fill',
    label: '旬空填实',
    condition: '用神明爻逢旬空时，传统上关注该爻地支值支（填实）之支作为触发条件。',
  },
  {
    id: 'void_clash',
    label: '冲空填实',
    condition: '用神明爻逢旬空时，传统上关注冲动旬空之支（冲空填实）之支作为触发条件。',
  },
  {
    id: 'month_break_value',
    label: '月破值月',
    condition: '用神明爻逢月破时，传统上关注该爻地支值支（临月建）之支作为触发条件。',
  },
  {
    id: 'month_break_harmony',
    label: '月破逢合',
    condition: '用神明爻逢月破时，传统上关注与该爻地支六合（合解月破）之支作为触发条件。',
  },
  {
    id: 'month_break_exit',
    label: '出月/冲月建',
    condition: '用神明爻逢月破时，传统上关注冲去月令月建之支（出月、冲去月破）作为触发条件。',
  },
  {
    id: 'moving_value',
    label: '动爻值支',
    condition: '本卦用神明爻为动爻时，传统上关注该爻地支值支作为触发条件。',
  },
  {
    id: 'moving_harmony',
    label: '动爻逢合',
    condition: '本卦用神明爻为动爻时，传统上关注与该爻地支六合（合动爻）之支作为触发条件。',
  },
  {
    id: 'hidden_void_fill',
    label: '伏神旬空填实',
    condition: '用神伏神逢旬空时，传统上关注伏神地支值支（填实）之支作为触发条件。',
  },
  {
    id: 'hidden_void_clash',
    label: '伏神冲空填实',
    condition: '用神伏神逢旬空时，传统上关注冲动伏神旬空之支（冲空填实）之支作为触发条件。',
  },
  {
    id: 'hidden_release',
    label: '冲飞露伏',
    condition: '用神伏神伏于飞神之下时，传统上关注冲动飞神地支（冲开飞神、伏神得出）之支作为触发条件。',
  },
]);
const TIMING_MECHANISM_BY_ID = Object.freeze(TIMING_MECHANISMS.reduce((acc, m) => {
  acc[m.id] = m;
  return acc;
}, {}));
const TIMING_RULE = '应期候选口径：只对用神相关的明爻与伏神，按固定传统规则列出“若应验时传统上常关注的地支触发条件”；只列地支触发条件，不换算日期，不是日期预测，不保证应验。'
  + '动爻条件只取本卦用神明爻的明动，暗动不列入本候选规则；变卦化出爻不单独按动爻计；六合只取地支六合，不取三合或半合。';

const POSITION_NAMES = Object.freeze(['', '初爻', '二爻', '三爻', '四爻', '五爻', '上爻']);
const POSITION_HINTS = Object.freeze({
  1: '初爻动：事情处于起步、基层或开端，变化多先落在方向与行动上。',
  2: '二爻动：内部执行、岗位落实或合作面起变化，多与具体事务有关。',
  3: '三爻动：内卦之末，过程推进到转折点，注意内外衔接与节奏。',
  4: '四爻动：外卦之初，外部环境、对接环节或门面展示易有变化。',
  5: '五爻动：君位、主导位或核心条件动，关注负责人、决策与关键门槛。',
  6: '上爻动：事情收尾或远层变化，关注结果、后续安排与退场节奏。',
});

const TRIGRAM_INFO = Object.freeze({
  乾: { name: '乾', nature: '天', element: '金', image: '刚健、主动、开创' },
  坤: { name: '坤', nature: '地', element: '土', image: '承载、包容、稳守' },
  震: { name: '震', nature: '雷', element: '木', image: '发动、惊醒、行动' },
  巽: { name: '巽', nature: '风', element: '木', image: '渗透、渐进、传达' },
  坎: { name: '坎', nature: '水', element: '水', image: '险阻、流动、智慧' },
  离: { name: '离', nature: '火', element: '火', image: '光明、展示、依附' },
  艮: { name: '艮', nature: '山', element: '土', image: '停止、边界、积累' },
  兑: { name: '兑', nature: '泽', element: '金', image: '沟通、喜悦、表达' },
});

const DARK_MOVE_MONTH_STATES = Object.freeze(['旺', '相']);

const SANHE_GROUPS = Object.freeze([
  { element: '水', branches: ['申', '子', '辰'], center: '子' },
  { element: '木', branches: ['亥', '卯', '未'], center: '卯' },
  { element: '火', branches: ['寅', '午', '戌'], center: '午' },
  { element: '金', branches: ['巳', '酉', '丑'], center: '酉' },
]);

// 固定优先级；同一问题命中多个类别时取数组中更靠前的一类为主用神。
const QUESTION_CATEGORIES = Object.freeze([
  {
    id: 'salary',
    label: '薪资待遇',
    liuqin: '妻财',
    keywords: ['薪资', '工资', '薪水', '薪酬', '待遇', '报酬', '收入', '奖金', '提成', '涨薪', '调薪', '年薪', '月薪', '底薪', '发薪', '福利', '津贴'],
    rule: '薪资、报酬、奖金与到手待遇取妻财（我克者为妻财，主薪资、资源与可支配成果）。',
  },
  {
    id: 'document',
    label: '文书/通知/合同/流程/表现',
    liuqin: '父母',
    keywords: ['通知', '合同', '协议', 'offer', '简历', '文书', '材料', '证书', '证明', '作品集', '笔试', '申请', '审批', '流程', '进展', '反馈', '回复', '结果', '表现', '背调', '背景调查', '录用函', '录取函', '入职手续'],
    rule: '通知、合同、offer、简历、文书、流程材料及面试表现取父母（生我者为父母，主文书、证明、表达与承载）。',
  },
  {
    id: 'competition',
    label: '竞争/同行/同事',
    liuqin: '兄弟',
    keywords: ['竞争', '对手', '同行', '竞争者', '比拼', '内卷', '比较', '排名', '同事', 'pk'],
    rule: '竞争、同行、同事与同类比较取兄弟（同我者为兄弟，主同类、竞争与分夺）。',
  },
  {
    id: 'learning',
    label: '培训/学习/表达',
    liuqin: '父母',
    keywords: ['培训', '学习', '课程', '考试', '表达', '演讲', '汇报', '沟通', '能力', '技能', '经验', '成长'],
    rule: '培训、学习、考试、表达与汇报取父母（主知识、文书与表达载体）；本版不以子孙为用，若要问发挥状态、才艺或身心状态，应另取用神。',
  },
  {
    id: 'position',
    label: '岗位/职位/面试/录取',
    liuqin: '官鬼',
    keywords: ['岗位', '职位', '面试官', '面试', '录取', '录用', '入职', '跳槽', '求职', '工作机会', '机会', '工作', '职场'],
    rule: '岗位、职位、面试官、面试、录取与工作机会取官鬼（克我者为官鬼，主职位、管束、录用与考核）。',
  },
  {
    id: 'company',
    label: '公司/平台/团队',
    liuqin: '父母',
    keywords: ['公司', '企业', '单位', '雇主', '团队', '平台', '组织', '事业部', '业务线'],
    rule: '公司、平台与团队实体取父母（主承载、契约与组织文书）；若具体问岗位本身，仍以官鬼为主。',
  },
]);

const CATEGORY_PRIORITY_TEXT = '薪资待遇 → 文书/通知/合同/流程/表现 → 竞争/同行/同事 → 培训/学习/表达 → 岗位/职位/面试/录取 → 公司/平台/团队';
const DEFAULT_USE_RULE = '问题为空或未命中细分关键词时，按求职默认口径取官鬼为用（主职位、面试、录取与工作机会）。';
const ROLE_USE_MEANING = Object.freeze({
  兄弟: '主同类、竞争、同事、协作与分夺。',
  父母: '主文书、通知、合同、学习、表达、证明与承载。',
  子孙: '主发挥、输出、解忧与生财之源；本版未把它作为求职主用神类别。',
  妻财: '主薪资、资源、成果与可支配待遇。',
  官鬼: '主职位、面试/考核、管束、录取与工作机会。',
});
const LIUQIN_RELATION = Object.freeze({
  兄弟: '同我者为兄弟',
  父母: '生我者为父母',
  子孙: '我生者为子孙',
  妻财: '我克者为妻财',
  官鬼: '克我者为官鬼',
});

// ---------------------------------------------------------------------------
// 通用问事口径（不限求职）：常见事类 → 六亲用神。与 'job' 口径分开维护，互不影响。
// 说明：六爻取用有流派差异，且感情类按传统男占取妻财、女占取官鬼；本口径未采集
// 性别，感情类暂以妻财列示并在规则文案中明确提示，请使用者按实际占问核对。
// ---------------------------------------------------------------------------
const GENERAL_QUESTION_CATEGORIES = Object.freeze([
  {
    id: 'wealth',
    label: '财运/收入/报酬',
    liuqin: '妻财',
    keywords: ['财运', '收入', '赚钱', '投资', '理财', '奖金', '报酬', '回报', '薪资', '工资', '薪水', '薪酬', '待遇', '利润', '收益', '提成', '涨薪', '中奖', '偏财', '正财', '外快', '财'],
    rule: '财运、收入、报酬、投资理财与可支配财物取妻财（我克者为妻财，主钱财、资源与成果）。',
  },
  {
    id: 'relationship',
    label: '感情/婚姻/伴侣',
    liuqin: '妻财',
    keywords: ['感情', '婚姻', '恋爱', '对象', '伴侣', '结婚', '相亲', '复合', '暗恋', '桃花', '分手', '暧昧', '男朋友', '女朋友', '男友', '女友', '喜欢的人', '在一起'],
    rule: '感情、婚姻与伴侣关系按传统取用：男占多以妻财为用，女占多以官鬼为用；本口径未采集性别，暂以妻财列示，请按实际占问者性别与流派核对。',
  },
  {
    id: 'study',
    label: '学业/考试/文书',
    liuqin: '父母',
    keywords: ['学业', '考试', '学习', '考研', '考公', '考编', '考证', '成绩', '复习', '备考', '升学', '论文', '课业', '高考', '中考', '文书', '合同', '协议', '通知', '材料', '证书', '证明', '申请', '审批', '简历', 'offer', '流程', '进展', '反馈', '回复', '结果', '表现', '笔试', '课程', '培训'],
    rule: '学业、考试、学习培训、文书、合同、通知与证书材料取父母（生我者为父母，主文书、知识、证明与承载）。',
  },
  {
    id: 'career',
    label: '事业/工作/职位',
    liuqin: '官鬼',
    keywords: ['事业', '工作', '求职', '面试', '职位', '岗位', '录取', '录用', '入职', '跳槽', '升职', '晋升', '职场', '工作机会'],
    rule: '事业、工作、求职、岗位、面试、录取与晋升取官鬼（克我者为官鬼，主职位、事业、考核与外部管束）。',
  },
  {
    id: 'health',
    label: '健康/疾病',
    liuqin: '官鬼',
    keywords: ['健康', '身体', '疾病', '生病', '病情', '康复', '手术', '体检', '症状', '看病', '医生', '医院', '吃药', '失眠', '疼痛', '头疼', '头痛'],
    rule: '健康、疾病、病情与医疗检查取官鬼为病症用神（传统以官鬼为病鬼，子孙为医药/调护参照；本模块只取主用神官鬼）。',
  },
  {
    id: 'competition',
    label: '竞争/合作/同事',
    liuqin: '兄弟',
    keywords: ['竞争', '对手', '同行', '同事', '合作', '合伙', '搭档', '朋友', '同辈', '比拼', '排名', '竞品', '竞争者'],
    rule: '竞争、合作、同事、同行与朋友同辈取兄弟（同我者为兄弟，主同类、竞争、协作与分夺）。',
  },
  {
    id: 'offspring',
    label: '子女/晚辈/下属/作品',
    liuqin: '子孙',
    keywords: ['子女', '孩子', '儿女', '下属', '晚辈', '作品', '创作', '才艺', '发挥', '输出', '宠物', '学生', '学生党'],
    rule: '子女、晚辈、下属、学生、宠物、创作输出与才艺发挥取子孙（我生者为子孙，主晚辈、作品、发挥与解忧）。',
  },
  {
    id: 'lawsuit',
    label: '官司/诉讼/纠纷',
    liuqin: '官鬼',
    keywords: ['官司', '诉讼', '官非', '起诉', '仲裁', '纠纷', '法院', '开庭', '判决', '维权', '被告', '原告'],
    rule: '官司、诉讼、官非与纠纷取官鬼（克我者为官鬼，主官非、规则与外部压力）。',
  },
  {
    id: 'lost',
    label: '失物/寻物',
    liuqin: '妻财',
    keywords: ['失物', '丢失', '找东西', '找回', '寻物', '落下', '不见了'],
    rule: '失物、寻物与找回财物取妻财（主财物、可支配物品）。',
  },
]);
const GENERAL_PRIORITY_TEXT = GENERAL_QUESTION_CATEGORIES.map((c) => c.label).join(' → ');
const GENERAL_DEFAULT_USE_RULE = '问题为空或未命中已收录事类关键词时，按通用参考口径暂取官鬼为用（主事体、规则与外部约束）；请按实际所问核对。';
const GENERAL_ROLE_USE_MEANING = Object.freeze({
  兄弟: '主同类、竞争、合作、同事与分夺。',
  父母: '主文书、合同、通知、学习、考试、表达与承载。',
  子孙: '主子女、晚辈、下属、作品、才艺、发挥与解忧。',
  妻财: '主钱财、收入、资源、成果与可支配财物。',
  官鬼: '主事业、工作、职位、考核、疾病、官司、规则与外部压力。',
});

const QUESTION_PROFILES = Object.freeze({
  job: Object.freeze({
    name: 'job',
    title: '求职专用口径',
    categories: QUESTION_CATEGORIES,
    priorityText: CATEGORY_PRIORITY_TEXT,
    defaultRule: DEFAULT_USE_RULE,
    roleMeaning: ROLE_USE_MEANING,
    defaultCategory: 'job',
    defaultLabel: '求职默认',
    defaultLiuqin: '官鬼',
    fallbackUseText: '按求职默认口径取官鬼为用',
    fallbackLabels: Object.freeze({ empty: '旧记录未填写', unmatched: '问题未命中求职用神关键词' }),
    fallbackBasis: Object.freeze({
      empty: '问题为空或仅空白字符；按固定回退规则取官鬼为用。',
      unmatched: '问题文本未命中任何求职用神关键词；按固定回退规则取官鬼为用。',
    }),
    emptyUncertainty: '未提供问题背景，无法核实用神是否切题；这是规则回退，不是对现实问题的判断。',
    unmatchedUncertainty: '关键词未覆盖该问法，用神可能不贴合原意；这是规则回退，不是对现实问题的判断。',
    matchedUncertainty: '用神由关键词与固定优先级映射，属当代求职语境下的程序化取用；同一问题在不同流派或语境中可能取不同用神，请结合实际所问核对。',
    boundary: Object.freeze({
      useSpirit: '按问题关键词映射六亲，属当代求职场景的程序化简化；同一问题在不同流派或语境下可取不同用神，关键词未覆盖时已回退并在用神区块标明。',
      output: '输出边界：本模块不提供数值打分、概率或录用承诺，不构成心理、医疗、法律、财务或求职决策依据；结果只作传统文化与自我梳理参考。',
      disclaimer: '本结果为传统六爻规则的程序化推演与象意提示，仅供文化研究与自我梳理参考；不构成概率评估、录用承诺、心理/医疗/法律/财务建议或任何现实决策依据，亦不替代对具体事实的核实。',
    }),
    metaUseSpirit: '按问题关键词命中固定优先级的类别取六亲为用；为空或未命中时回退求职默认官鬼。',
  }),
  general: Object.freeze({
    name: 'general',
    title: '通用问事口径',
    categories: GENERAL_QUESTION_CATEGORIES,
    priorityText: GENERAL_PRIORITY_TEXT,
    defaultRule: GENERAL_DEFAULT_USE_RULE,
    roleMeaning: GENERAL_ROLE_USE_MEANING,
    defaultCategory: 'general',
    defaultLabel: '通用默认',
    defaultLiuqin: '官鬼',
    fallbackUseText: '按通用参考口径暂取官鬼为用',
    fallbackLabels: Object.freeze({ empty: '旧记录未填写', unmatched: '问题未命中已收录事类关键词' }),
    fallbackBasis: Object.freeze({
      empty: '问题为空或仅空白字符；按通用参考口径暂取官鬼为用。',
      unmatched: '问题文本未命中已收录事类关键词；按通用参考口径暂取官鬼为用。',
    }),
    emptyUncertainty: '未提供问题背景，无法核实用神是否切题；通用默认只是程序化参考，不是对现实问题的判断。',
    unmatchedUncertainty: '关键词未覆盖该问法，用神可能不贴合原意；这是规则回退，不是对现实问题的判断。',
    matchedUncertainty: '用神由关键词与固定优先级映射，属程序化取用参考；同一问题在不同流派或语境中可能取不同用神，请结合实际所问核对。',
    boundary: Object.freeze({
      useSpirit: '按问题关键词映射六亲，属程序化简化取用；同一问题在不同流派或语境下可取不同用神，关键词未覆盖时已回退并在用神区块标明。',
      output: '输出边界：本模块不提供数值打分、概率或结果承诺，不构成心理、医疗、法律、财务或任何现实决策依据；结果只作传统文化与自我梳理参考。',
      disclaimer: '本结果为传统六爻规则的程序化推演与象意提示，仅供文化研究与自我梳理参考；不构成概率评估、结果承诺、心理/医疗/法律/财务建议或任何现实决策依据，亦不替代对具体事实的核实。',
    }),
    metaUseSpirit: '按问题关键词命中固定优先级的类别取六亲为用；为空或未命中时回退通用默认官鬼（可按实际所问另核）。',
  }),
});

function resolveQuestionProfile(options) {
  if (options && typeof options === 'object' && options.categories && typeof options.name === 'string' && QUESTION_PROFILES[options.name]) {
    return options;
  }
  let name = 'job';
  if (typeof options === 'string') {
    name = options;
  } else if (options && typeof options === 'object') {
    const raw = options.question_profile !== undefined ? options.question_profile
      : (options.questionProfile !== undefined ? options.questionProfile : options.profile);
    if (raw !== undefined && raw !== null) name = raw;
  }
  if (typeof name !== 'string' || !Object.prototype.hasOwnProperty.call(QUESTION_PROFILES, name)) {
    throw new Error('未知问事口径（question_profile）：' + String(name) + '；可选：job、general。');
  }
  return QUESTION_PROFILES[name];
}

const CANDIDATE_RANK_RULE = '排序顺序：不月破 → 不旬空 → 本卦优先于变卦化出 → 持世 → 临应 → 动爻（含暗动）→ 月令旺相 → 日辰生扶 → 爻位自下而上。';

function posName(position) {
  return POSITION_NAMES[position] || ('第' + position + '爻');
}

function finish(text, suffix) {
  return text + (suffix || HARD);
}

function classifyQuestion(question, options) {
  const profile = resolveQuestionProfile(options);
  const raw = typeof question === 'string' ? question.trim() : '';
  const norm = raw.toLowerCase();
  if (!raw) {
    return {
      question_status: 'empty',
      is_fallback: true,
      fallback_reason: 'empty',
      category: profile.defaultCategory,
      category_label: profile.defaultLabel,
      liuqin: profile.defaultLiuqin,
      matched_keywords: [],
      matched_categories: [],
      rule: profile.defaultRule,
      basis: profile.fallbackBasis.empty,
      fallback_text: profile.fallbackLabels.empty + '，' + profile.fallbackUseText,
      uncertainty: profile.emptyUncertainty,
    };
  }
  const matched = [];
  for (const cat of profile.categories) {
    const hit = cat.keywords.filter((k) => norm.includes(k.toLowerCase()));
    if (hit.length) {
      matched.push({ id: cat.id, label: cat.label, liuqin: cat.liuqin, matched_keywords: hit, rule: cat.rule });
    }
  }
  if (!matched.length) {
    return {
      question_status: 'unmatched',
      is_fallback: true,
      fallback_reason: 'unmatched',
      category: profile.defaultCategory,
      category_label: profile.defaultLabel,
      liuqin: profile.defaultLiuqin,
      matched_keywords: [],
      matched_categories: [],
      rule: profile.defaultRule,
      basis: profile.fallbackBasis.unmatched,
      fallback_text: profile.fallbackLabels.unmatched + '，' + profile.fallbackUseText,
      uncertainty: profile.unmatchedUncertainty,
    };
  }
  const primary = matched[0];
  const allKeywords = [];
  for (const cat of matched) {
    for (const k of cat.matched_keywords) {
      if (!allKeywords.includes(k)) allKeywords.push(k);
    }
  }
  const others = matched.slice(1).map((c) => '「' + c.label + '」→' + c.liuqin);
  return {
    question_status: 'matched',
    is_fallback: false,
    fallback_reason: null,
    category: primary.id,
    category_label: primary.label,
    liuqin: primary.liuqin,
    matched_keywords: allKeywords,
    matched_categories: matched.map((c) => ({
      id: c.id, label: c.label, liuqin: c.liuqin, matched_keywords: c.matched_keywords.slice(),
    })),
    rule: primary.rule,
    basis: '命中关键词「' + primary.matched_keywords.join('、') + '」；按固定优先级（' + profile.priorityText + '）取「' + primary.label + '」→ ' + primary.liuqin + '为用。'
      + (others.length ? '同时命中' + others.join('、') + '，因优先级靠后未取为主用神。' : ''),
    fallback_text: '',
    uncertainty: profile.matchedUncertainty,
  };
}

function liuqinElement(palaceElement, liuqin) {
  if (liuqin === '兄弟') return palaceElement;
  if (liuqin === '父母') return WUXING.find((e) => SHENG[e] === palaceElement) || null;
  if (liuqin === '子孙') return SHENG[palaceElement] || null;
  if (liuqin === '官鬼') return WUXING.find((e) => KE[e] === palaceElement) || null;
  if (liuqin === '妻财') return KE[palaceElement] || null;
  return null;
}

function roleElements(useElement) {
  const yuan = WUXING.find((e) => SHENG[e] === useElement);
  const ji = WUXING.find((e) => KE[e] === useElement);
  const chou = WUXING.find((e) => KE[e] === yuan);
  const xian = WUXING.find((e) => ![useElement, yuan, ji, chou].includes(e));
  return [
    { role: 'yuan', label: '原神', element: yuan, relation: '生用神', why: '生用神者为原神，是用神之助力/来源。' },
    { role: 'ji', label: '忌神', element: ji, relation: '克用神', why: '克用神者为忌神。' },
    { role: 'chou', label: '仇神', element: chou, relation: '克原神', why: '克原神、生忌神者为仇神。' },
    { role: 'xian', label: '闲神', element: xian, relation: '其余五行', why: '不属用神、原神、忌神、仇神的其余五行为闲神（此口径下为用神所生之泄神）。' },
  ];
}

function isDarkMoveCandidate(line, chart, darkStates) {
  const states = darkStates || DARK_MOVE_MONTH_STATES;
  return !!(line && !line.moving && line.flags && line.flags.dayClash
    && !line.flags.monthBreak && !line.flags.void && states.includes(line.monthState));
}

function darkNonReasons(line, darkStates) {
  const states = darkStates || DARK_MOVE_MONTH_STATES;
  if (!line || line.moving || !line.flags || !line.flags.dayClash || isDarkMoveCandidate(line, null, states)) return [];
  const reasons = [];
  if (line.flags.monthBreak) reasons.push('月破');
  if (line.flags.void) reasons.push('旬空');
  if (!states.includes(line.monthState)) reasons.push('月令' + line.monthState + '（休囚死）');
  if (!reasons.length) reasons.push('不满足暗动条件');
  return reasons;
}

function makeRef(line, source, chart, darkStates) {
  const isPrimary = source === 'primary';
  const isMoving = isPrimary ? !!line.moving : true;
  const dark = isPrimary && isDarkMoveCandidate(line, chart, darkStates);
  let movingLabel = '静爻';
  if (!isPrimary) movingLabel = '变卦化出';
  else if (line.moving) movingLabel = '动爻';
  else if (dark) movingLabel = '暗动（旺相静爻逢日冲）';
  else if (line.flags && line.flags.dayClash) movingLabel = '静爻逢日冲';
  return {
    source,
    source_label: isPrimary ? '本卦' : '变卦化出',
    position: line.position,
    position_name: posName(line.position),
    liuqin: line.liuqin,
    gan: line.gan || '',
    zhi: line.zhi,
    ganzhi: line.ganzhi || ((line.gan || '') + line.zhi),
    wuxing: line.wuxing,
    is_moving: isMoving,
    is_dark_move: dark,
    moving_label: movingLabel,
    is_shi: isPrimary && line.shiYing === '世',
    is_ying: isPrimary && line.shiYing === '应',
    is_void: !!(line.flags && line.flags.void),
    is_month_break: !!(line.flags && line.flags.monthBreak),
    is_day_clash: !!(line.flags && line.flags.dayClash),
    is_day_value: !!(line.flags && line.flags.dayValue),
    is_day_combine: !!(line.flags && line.flags.dayCombine),
    month_state: line.monthState || '',
    month_relation: line.monthRelationLabel || '',
    month_relation_code: line.monthRelation || '',
    day_relation: line.dayRelationLabel || '',
    day_relation_code: line.dayRelation || '',
  };
}

function shiYingText(ref) {
  if (ref.is_shi) return '，持世';
  if (ref.is_ying) return '，临应';
  return '';
}

function flagsText(ref) {
  const parts = [];
  parts.push(ref.is_month_break ? '月破' : '不月破');
  parts.push(ref.is_void ? '旬空' : '不旬空');
  if (ref.is_day_clash) parts.push('日冲');
  if (ref.is_dark_move) parts.push('暗动');
  parts.push('月令' + ref.month_state);
  if (ref.day_relation) parts.push(ref.day_relation);
  return parts.join('、');
}

function describeRef(ref) {
  return ref.source_label + ref.position_name + ref.liuqin + ref.ganzhi + ref.wuxing
    + '（' + ref.moving_label + shiYingText(ref) + '）';
}

function describeRefState(ref) {
  return describeRef(ref) + '（' + flagsText(ref) + '）';
}

function dayBasis(ref) {
  const arr = [];
  if (ref.is_day_value) arr.push('临日辰');
  if (ref.is_day_combine) arr.push('日合');
  if (ref.is_day_clash) arr.push('日冲');
  const code = ref.day_relation_code;
  const map = {
    dayGeneratesLine: '日生', same: '日扶', dayControlsLine: '日克',
    lineGeneratesDay: '日泄', lineControlsDay: '日耗',
  };
  const label = map[code];
  if (label) {
    const skip = (ref.is_day_value && code === 'same') || (ref.is_day_clash && code === 'same');
    if (!skip) arr.push(label);
  }
  if (!arr.length) arr.push(ref.day_relation || '日辰无生扶');
  return arr;
}

function dayScore(ref) {
  let s = 0;
  const code = ref.day_relation_code;
  if (ref.is_day_value) s += 2;
  if (ref.is_day_clash) s -= 1;
  if (code === 'dayGeneratesLine') s += 2;
  else if (code === 'same') s += 1;
  else if (code === 'dayControlsLine') s -= 1;
  if (ref.is_day_combine) s += 1;
  return s;
}

function rankInfo(ref) {
  const notBreak = !ref.is_month_break;
  const notVoid = !ref.is_void;
  const sourceFirst = ref.source === 'primary';
  const shiRank = ref.is_shi ? 2 : (ref.is_ying ? 1 : 0);
  const active = ref.is_moving || ref.is_dark_move;
  const priority = [
    notBreak ? 1 : 0,
    notVoid ? 1 : 0,
    sourceFirst ? 1 : 0,
    shiRank,
    active ? 1 : 0,
    STRENGTH[ref.month_state] || 0,
    dayScore(ref),
    6 - ref.position,
  ];
  const hits = [];
  hits.push(notBreak ? '不月破' : '月破');
  hits.push(notVoid ? '不旬空' : '旬空');
  hits.push(sourceFirst ? '本卦用神' : '变卦化出');
  if (ref.is_shi) hits.push('持世');
  else if (ref.is_ying) hits.push('临应');
  if (active) hits.push(ref.is_dark_move ? '暗动（按动意计）' : '动爻');
  hits.push('月令' + ref.month_state);
  hits.push.apply(hits, dayBasis(ref));
  return { priority, hits };
}

function makeHidden(h, chart) {
  const voidZhi = (chart.meta && chart.meta.xunKong) || [];
  const isVoid = voidZhi.includes(h.zhi);
  const under = h.under || {};
  const basis = '伏神' + posName(h.position) + h.liuqin + (h.ganzhi || (h.gan || '') + h.zhi) + h.wuxing
    + '，伏于' + posName(under.position) + under.liuqin + (under.ganzhi || (under.gan || '') + under.zhi) + under.wuxing
    + '之下；伏神关系「' + (h.relationLabel || '') + '」' + (isVoid ? '；伏神逢旬空' : '');
  return {
    liuqin: h.liuqin,
    position: h.position,
    position_name: posName(h.position),
    zhi: h.zhi,
    gan: h.gan || '',
    ganzhi: h.ganzhi || ((h.gan || '') + h.zhi),
    wuxing: h.wuxing,
    is_void: isVoid,
    pure_hexagram: h.pureHexagram || '',
    under: {
      position: under.position,
      position_name: posName(under.position),
      liuqin: under.liuqin,
      gan: under.gan || '',
      zhi: under.zhi,
      ganzhi: under.ganzhi || ((under.gan || '') + under.zhi),
      wuxing: under.wuxing,
    },
    relation: h.relation || '',
    relation_label: h.relationLabel || '',
    basis,
  };
}

function hiddenDesc(h) {
  return '伏神' + h.position_name + h.liuqin + h.ganzhi + h.wuxing + '（伏于' + h.under.position_name
    + h.under.liuqin + h.under.ganzhi + h.under.wuxing + '之下，' + h.relation_label
    + (h.is_void ? '，旬空' : '') + '）';
}

// ----------------------------------------------------------------------------
// 应期候选（地支触发条件，仅候选）
// 只对用神相关的明爻与伏神出头；只列地支触发条件，不是日期预测，不保证应验。
// ----------------------------------------------------------------------------
function timingDraft(mechanismId, triggerZhi, appliesTo) {
  const def = TIMING_MECHANISM_BY_ID[mechanismId];
  if (!def || !triggerZhi || !CHONG[triggerZhi]) return null;
  if (!Array.isArray(appliesTo) || !appliesTo.length) return null;
  return {
    mechanism: def.id,
    mechanism_label: def.label,
    trigger_zhi: triggerZhi,
    applies_to: appliesTo.map((a) => Object.assign({}, a)),
    condition: '若应验，传统规则下常关注' + triggerZhi + '支（' + def.label + '）这一地支触发条件（仅候选条件，不是应验日期）',
    basis: '规则：' + def.condition + ' 本候选触发地支为' + triggerZhi + '；仅为地支触发条件候选，不换算日期。',
  };
}

function timingRefAppliesTo(ref) {
  return {
    source: ref.source === 'changed' ? 'changed' : 'primary',
    position_name: ref.position_name || posName(ref.position),
    liuqin: ref.liuqin,
    zhi: ref.zhi,
  };
}

/**
 * 单条用神明爻的应期候选草稿（未去重、未排序）。
 * 规则：
 *   - 旬空 → 值支（填实）与冲空（CHONG[zhi]）
 *   - 月破 → 值支、六合（LIU_HE[zhi]）、冲去月建（CHONG[monthBranch]）
 *   - 动爻 → 只取本卦明动（source==='primary' && is_moving）：值支与六合
 *   - 暗动不列入；变卦化出爻不单独按动爻计
 */
function timingCandidatesForRef(ref, monthBranch) {
  const out = [];
  if (!ref || typeof ref !== 'object' || !ref.zhi || !CHONG[ref.zhi]) return out;
  const apply = timingRefAppliesTo(ref);
  if (ref.is_void) {
    out.push(timingDraft('void_fill', ref.zhi, [apply]));
    out.push(timingDraft('void_clash', CHONG[ref.zhi], [apply]));
  }
  if (ref.is_month_break) {
    out.push(timingDraft('month_break_value', ref.zhi, [apply]));
    out.push(timingDraft('month_break_harmony', LIU_HE[ref.zhi], [apply]));
    if (typeof monthBranch === 'string' && monthBranch && CHONG[monthBranch]) {
      out.push(timingDraft('month_break_exit', CHONG[monthBranch], [apply]));
    }
  }
  if (ref.source === 'primary' && ref.is_moving) {
    out.push(timingDraft('moving_value', ref.zhi, [apply]));
    out.push(timingDraft('moving_harmony', LIU_HE[ref.zhi], [apply]));
  }
  return out.filter(Boolean);
}

/**
 * 单条用神伏神的应期候选草稿（每个伏神用神独立产出）。
 * 规则：伏神旬空 → 值支与冲空；有飞神地支 → 冲开飞神（冲飞露伏）。
 */
function timingCandidatesForHidden(hidden) {
  const out = [];
  if (!hidden || typeof hidden !== 'object' || !hidden.zhi || !CHONG[hidden.zhi]) return out;
  const under = hidden.under && typeof hidden.under === 'object' ? hidden.under : null;
  const apply = {
    source: 'hidden',
    position_name: hidden.position_name || posName(hidden.position),
    liuqin: hidden.liuqin,
    zhi: hidden.zhi,
  };
  if (hidden.is_void) {
    out.push(timingDraft('hidden_void_fill', hidden.zhi, [apply]));
    out.push(timingDraft('hidden_void_clash', CHONG[hidden.zhi], [apply]));
  }
  if (under && under.zhi && CHONG[under.zhi]) {
    out.push(timingDraft('hidden_release', CHONG[under.zhi], [apply]));
  }
  return out.filter(Boolean);
}

function timingMechanismIndex(mechanismId) {
  for (let i = 0; i < TIMING_MECHANISMS.length; i += 1) {
    if (TIMING_MECHANISMS[i].id === mechanismId) return i;
  }
  return TIMING_MECHANISMS.length;
}

function timingEmptyResult(reason, notes) {
  return {
    rule: TIMING_RULE,
    is_candidate_only: true,
    not_a_date_prediction: true,
    no_candidates_reason: reason,
    candidates: [],
    notes: notes.slice(),
  };
}

/**
 * 汇总应期候选。
 * 入参对象：{ useRefs, hiddenUse, monthBranch, isFallback }
 * 输出：{ rule, is_candidate_only, not_a_date_prediction, no_candidates_reason, candidates, notes }
 * 去重键：(mechanism, trigger_zhi)，applies_to 合并列出；
 * 排序：先按机制表固定顺序，再按十二支固定顺序（子丑寅卯辰巳午未申酉戌亥）。
 */
function buildTimingCandidates(options) {
  const opts = options && typeof options === 'object' ? options : {};
  const useRefs = Array.isArray(opts.useRefs) ? opts.useRefs : [];
  const hiddenUse = Array.isArray(opts.hiddenUse) ? opts.hiddenUse : [];
  const monthBranch = typeof opts.monthBranch === 'string' ? opts.monthBranch : '';
  const isFallback = !!opts.isFallback;
  const notes = [
    '仅为地支触发条件候选，不是日期预测，不保证应验。',
    '只列地支，不换算公历日期，不给出具体年月日，也不给吉凶概率或评分。',
    '只对用神明爻（本卦与变卦化出）及伏神中的用神伏神生效；原神、忌神、仇神、闲神及其他六亲不产生候选。',
    '动爻条件只取本卦用神明爻的明动（is_moving）；暗动不列入本候选规则；变卦化出爻不单独按动爻计，避免重复。',
    '六合只取地支六合，不取三合或半合；月破出月条件按冲去月令月建之支（CHONG[monthBranch]）推演，月令以排盘月建为准。',
    '传统应期规则存在流派差异，本版只列固定口径下的候选条件，不据此确定应验时间或现实结果。',
  ];
  if (isFallback) {
    return timingEmptyResult('泛问或未命中明确事类，不列应期候选', notes);
  }
  const drafts = [];
  useRefs.forEach((ref) => {
    timingCandidatesForRef(ref, monthBranch).forEach((d) => drafts.push(d));
  });
  hiddenUse.forEach((h) => {
    timingCandidatesForHidden(h).forEach((d) => drafts.push(d));
  });
  if (!drafts.length) {
    return timingEmptyResult('用神静而不空不破，本规则不列应期候选', notes);
  }
  const merged = new Map();
  drafts.forEach((d) => {
    const key = d.mechanism + '|' + d.trigger_zhi;
    let item = merged.get(key);
    if (!item) {
      item = {
        mechanism: d.mechanism,
        mechanism_label: d.mechanism_label,
        trigger_zhi: d.trigger_zhi,
        applies_to: [],
        condition: d.condition,
        basis: d.basis,
      };
      merged.set(key, item);
    }
    d.applies_to.forEach((a) => {
      const dup = item.applies_to.some((x) => x.source === a.source
        && x.position_name === a.position_name && x.liuqin === a.liuqin && x.zhi === a.zhi);
      if (!dup) item.applies_to.push(Object.assign({}, a));
    });
  });
  const candidates = Array.from(merged.values());
  candidates.sort((a, b) => {
    const ma = timingMechanismIndex(a.mechanism);
    const mb = timingMechanismIndex(b.mechanism);
    if (ma !== mb) return ma - mb;
    const ba = BRANCH_ORDER.indexOf(a.trigger_zhi);
    const bb = BRANCH_ORDER.indexOf(b.trigger_zhi);
    if (ba !== bb) return ba - bb;
    if (a.trigger_zhi !== b.trigger_zhi) return a.trigger_zhi < b.trigger_zhi ? -1 : 1;
    return 0;
  });
  return {
    rule: TIMING_RULE,
    is_candidate_only: true,
    not_a_date_prediction: true,
    no_candidates_reason: null,
    candidates,
    notes: notes.slice(),
  };
}

function timingAppliesText(a) {
  if (a.source === 'hidden') {
    return '用神伏神' + a.position_name + a.liuqin + '（' + a.zhi + '）';
  }
  return (a.source === 'changed' ? '变卦化出' : '本卦') + a.position_name + a.liuqin + '（' + a.zhi + '）';
}

function buildTimingSection(timing) {
  const t = timing && typeof timing === 'object' ? timing : {};
  const candidates = Array.isArray(t.candidates) ? t.candidates : [];
  const items = [finish(t.rule || TIMING_RULE, BOUNDARY)];
  if (!candidates.length) {
    const reason = t.no_candidates_reason || '本次不列应期候选';
    items.push(finish('空候选原因：' + reason + '。仅为地支触发条件候选，不是日期预测，不保证应验，也不换算公历日期。', BOUNDARY));
  } else {
    candidates.forEach((c) => {
      const applies = (Array.isArray(c.applies_to) ? c.applies_to : []).map(timingAppliesText).join('；');
      items.push(finish('触发地支：' + c.trigger_zhi + '；条件：' + c.condition + '；对应：' + applies + '。依据：' + c.basis, SOFT));
    });
    items.push(finish('边界说明：以上只为地支触发条件候选，不是日期预测，不换算公历日期，不保证应验，也不构成吉凶评分、行动建议或现实决策依据。', BOUNDARY));
  }
  return {
    id: 'timing-candidates',
    title: '应期候选（地支触发条件，仅候选）',
    kind: 'interpretive',
    items,
  };
}

function buildProfessional(chart, question, options) {
  const profile = resolveQuestionProfile(options);
  const opts = options && typeof options === 'object' ? options : {};
  const darkStates = Array.isArray(opts.darkMoveMonthStates) && opts.darkMoveMonthStates.length
    ? opts.darkMoveMonthStates.slice()
    : DARK_MOVE_MONTH_STATES.slice();
  const meta = chart.meta || {};
  const primary = chart.primary;
  const changed = chart.changed || null;

  const q = classifyQuestion(question, profile);
  const useElement = liuqinElement(primary.palaceElement, q.liuqin);
  const primaryRefs = primary.lines.map((line) => makeRef(line, 'primary', chart, darkStates));
  const changedRaw = changed ? changed.lines.filter((line) => line.fromMoving) : [];
  const changedRefs = changedRaw.map((line) => makeRef(line, 'changed', chart, darkStates));
  const allRefs = primaryRefs.concat(changedRefs);
  const hiddenAll = (primary.hidden || []).map((h) => makeHidden(h, chart));
  const hiddenUse = hiddenAll.filter((h) => h.liuqin === q.liuqin);
  const nullValue = null;

  // ------------------------------------------------------------------ 用神候选
  const useRefs = allRefs.filter((r) => r.liuqin === q.liuqin);
  // ------------------------------------------------------------------ 应期候选（仅地支触发条件）
  const timing = buildTimingCandidates({
    useRefs,
    hiddenUse,
    monthBranch: meta.monthBranch || '',
    isFallback: q.is_fallback || q.category === 'general',
  });
  const ranked = useRefs.map((ref) => {
    const info = rankInfo(ref);
    return { ref, priority: info.priority, hits: info.hits };
  });
  ranked.sort((a, b) => {
    for (let i = 0; i < a.priority.length; i += 1) {
      if (a.priority[i] !== b.priority[i]) return b.priority[i] - a.priority[i];
    }
    return 0;
  });
  const candidates = ranked.map((item, i) => {
    const ref = item.ref;
    return {
      rank: i + 1,
      rank_label: i === 0 ? '首选' : '备选',
      selected: i === 0,
      source: ref.source,
      source_label: ref.source_label,
      position: ref.position,
      position_name: ref.position_name,
      liuqin: ref.liuqin,
      gan: ref.gan,
      zhi: ref.zhi,
      ganzhi: ref.ganzhi,
      wuxing: ref.wuxing,
      is_moving: ref.is_moving,
      is_dark_move: ref.is_dark_move,
      moving_label: ref.moving_label,
      is_shi: ref.is_shi,
      is_ying: ref.is_ying,
      is_void: ref.is_void,
      is_month_break: ref.is_month_break,
      is_day_clash: ref.is_day_clash,
      month_state: ref.month_state,
      day_relation: ref.day_relation,
      rank_basis: item.hits.slice(),
      basis: item.hits.join('、'),
      note: ref.source === 'changed'
        ? '系本卦同位动爻所变，作为化出参考；不另起一爻。'
        : '本卦明爻。',
    };
  });
  const primaryCount = candidates.filter((c) => c.source === 'primary').length;
  const changedCount = candidates.filter((c) => c.source === 'changed').length;
  const candidateStatus = candidates.length === 0 ? 'none' : (candidates.length === 1 ? 'single' : 'multiple');

  // ------------------------------------------------------------------ 原神/忌神/仇神/闲神
  const roleDefs = roleElements(useElement);
  const roles = roleDefs.map((def) => {
    const refs = allRefs.filter((r) => r.wuxing === def.element);
    const hiddenRole = hiddenAll.filter((h) => h.wuxing === def.element);
    const status = refs.length === 0 ? 'missing' : (refs.length === 1 ? 'single' : 'multiple');
    const statusLabel = status === 'missing' ? '不现（缺）' : (status === 'single' ? '单现' : '多见');
    let basis;
    if (refs.length) {
      basis = def.label + '（' + def.element + '，' + def.relation + '）：' + statusLabel + '，共' + refs.length + '处。'
        + refs.map(describeRefState).join('；') + '。';
      if (hiddenRole.length) {
        basis += '伏神中另有' + hiddenRole.map((h) => hiddenDesc(h)).join('、') + '，属伏藏、未计入明爻。';
      } else {
        basis += '伏神中未见' + def.element + '爻。';
      }
    } else {
      basis = def.label + '（' + def.element + '，' + def.relation + '）：不现（缺），共0处。'
        + '本卦六爻与变卦动爻化出中均未见' + def.element + '爻；'
        + (hiddenRole.length
          ? '伏神中有' + hiddenRole.map((h) => hiddenDesc(h)).join('、') + '，但伏藏未透，不计入明爻。'
          : '伏神中亦无' + def.element + '爻。');
    }
    return {
      role: def.role,
      label: def.label,
      element: def.element,
      relation_to_use: def.relation,
      why: def.why,
      lines: refs,
      count: refs.length,
      status,
      status_label: statusLabel,
      hidden: hiddenRole,
      hidden_count: hiddenRole.length,
      basis,
      uncertainty: '角色只按用神五行做生克归类，是机械标签，不对应现实中的具体人物、机构或事件，也不单独判断吉凶；明爻不现（缺）不等于该因素在现实中不存在，伏神是否可用需结合所问与流派另核。',
    };
  });

  // ------------------------------------------------------------------ 暗动
  const darkCandidates = [];
  const darkNot = [];
  primary.lines.forEach((line, i) => {
    if (!line.flags || !line.flags.dayClash || line.moving) return;
    const ref = primaryRefs[i];
    if (isDarkMoveCandidate(line, chart, darkStates)) {
      darkCandidates.push(Object.assign({}, ref, {
        reasons: [],
        basis: '静爻、非月破、不旬空、月令' + line.monthState + '（旺/相）、日辰' + meta.dayBranch + '冲' + line.zhi
          + '；按本版口径取暗动（有动意而未见明动）。',
      }));
    } else {
      const reasons = darkNonReasons(line, darkStates);
      darkNot.push(Object.assign({}, ref, {
        reasons,
        basis: '静爻逢日冲；' + reasons.join('、') + '；按本版口径不取暗动。',
      }));
    }
  });
  const darkMove = {
    rule: '仅取本卦静爻；要求非月破、不旬空、月令为旺或相，且被日辰地支所冲。月破、休囚死或旬空之静爻逢日冲，按日破/空冲/弱冲提示，不轻断为暗动。',
    candidates: darkCandidates,
    not_dark: darkNot,
    count: darkCandidates.length,
  };

  // ------------------------------------------------------------------ 反吟 / 伏吟
  const transformDesc = (line) => {
    const ch = line.change;
    return posName(line.position) + line.liuqin + line.ganzhi + line.wuxing + '动化'
      + ch.liuqin + ch.ganzhi + ch.wuxing;
  };
  const lineFan = primary.lines
    .filter((l) => l.moving && l.change && CHONG[l.zhi] === l.change.zhi)
    .map((l) => ({
      position: l.position,
      position_name: posName(l.position),
      from: { liuqin: l.liuqin, zhi: l.zhi, ganzhi: l.ganzhi, wuxing: l.wuxing },
      to: { liuqin: l.change.liuqin, zhi: l.change.zhi, ganzhi: l.change.ganzhi, wuxing: l.change.wuxing },
      description: transformDesc(l),
      basis: '本卦动爻地支' + l.zhi + '与变出地支' + l.change.zhi + '六冲。',
    }));
  const lineFu = primary.lines
    .filter((l) => l.moving && l.change && l.zhi === l.change.zhi)
    .map((l) => ({
      position: l.position,
      position_name: posName(l.position),
      from: { liuqin: l.liuqin, zhi: l.zhi, ganzhi: l.ganzhi, wuxing: l.wuxing },
      to: { liuqin: l.change.liuqin, zhi: l.change.zhi, ganzhi: l.change.ganzhi, wuxing: l.change.wuxing },
      description: transformDesc(l),
      basis: '本卦动爻地支' + l.zhi + '与变出地支' + l.change.zhi + '同支。',
    }));
  const primaryBranches = primary.lines.map((l) => l.zhi);
  const changedBranches = changed ? changed.lines.map((l) => l.zhi) : [];
  const hexFanMatched = !!(changed && primaryBranches.every((z, i) => CHONG[z] === changedBranches[i]));
  const hexFuMatched = !!(changed && primaryBranches.every((z, i) => z === changedBranches[i]));
  const hexStructure = (matched, kind) => ({
    matched,
    primary_name: primary.name,
    changed_name: changed ? changed.name : null,
    primary_branches: primaryBranches.slice(),
    changed_branches: changedBranches.slice(),
    moving_positions: (primary.movingPositions || []).slice(),
    basis: changed
      ? (kind === 'fan'
        ? '六位本卦地支与变卦地支逐位六冲。'
        : '六位本卦地支与变卦地支逐位相同（包含未动之位，仅作提示）。')
      : '本卦无动爻，不变卦。',
  });
  const fanYin = {
    rule: '爻反吟＝本卦动爻地支与变出地支六冲；卦反吟＝六位本卦地支与变卦地支逐位六冲。只按纳甲地支相冲判定，不展开古典卦变反吟的全部流派说法。',
    line: lineFan,
    hexagram: hexStructure(hexFanMatched, 'fan'),
    matched: lineFan.length > 0 || hexFanMatched,
  };
  const fuYin = {
    rule: '爻伏吟＝本卦动爻地支与变出地支同支；卦伏吟＝六位本卦地支与变卦地支逐位相同。六位比较包含未动之位，仅作提示，不展开古典卦伏吟的全部流派说法。',
    line: lineFu,
    hexagram: hexStructure(hexFuMatched, 'fu'),
    matched: lineFu.length > 0 || hexFuMatched,
  };

  // ------------------------------------------------------------------ 三合
  const sanheGroups = SANHE_GROUPS.map((g) => {
    const present = allRefs.filter((r) => g.branches.includes(r.zhi));
    const presentBranches = g.branches.filter((b) => present.some((r) => r.zhi === b));
    const missing = g.branches.filter((b) => !presentBranches.includes(b));
    let status;
    if (presentBranches.length === 3) status = 'full';
    else if (presentBranches.length === 2 && presentBranches.includes(g.center)) status = 'half';
    else if (presentBranches.length === 0) status = 'none';
    else status = 'incomplete';
    let statusLabel;
    if (status === 'full') statusLabel = '三合成局（三支齐全）';
    else if (status === 'half') statusLabel = '半合（两支且含中神' + g.center + '，未成全局）';
    else if (status === 'incomplete') {
      statusLabel = presentBranches.length === 2
        ? '缺中神' + g.center + '，未成局（按破局提示；缺' + missing.join('、') + '）'
        : '缺' + missing.join('、') + '，未成局（按破局提示）';
    } else statusLabel = '三支皆缺，未成局（按破局提示；缺' + missing.join('、') + '）';
    const missingInDayMonth = missing.map((z) => {
      const sources = [];
      if (meta.monthBranch === z) sources.push('月建');
      if (meta.dayBranch === z) sources.push('日辰');
      return { zhi: z, sources };
    }).filter((x) => x.sources.length > 0);
    const dayMonthHint = missingInDayMonth.length
      ? '缺失支' + missingInDayMonth.map((x) => x.zhi + '（' + x.sources.join('、') + '）').join('、')
        + '见于月建/日辰，仅作条件提示；本版不据此补支成局。'
      : '';
    return {
      element: g.element,
      name: g.element + '局',
      branches: g.branches.slice(),
      center: g.center,
      present,
      present_branches: presentBranches,
      missing_branches: missing,
      status,
      status_label: statusLabel,
      complete: status === 'full',
      half: status === 'half',
      broken: status === 'incomplete' || status === 'none',
      missing_in_day_month: missingInDayMonth,
      day_month_hint: dayMonthHint,
    };
  });
  const sanhe = {
    rule: '只按真实存在的支核算：合并本卦六爻（含动、静爻）与变卦动爻化出之支；三支齐全为三合成局，两支且含中神为半合，缺支或两支无中神为未成局（按破局提示）。月建、日辰所见的缺失支只作条件提示，本版不据此补支成局；不把变卦静位复制支计入。',
    groups: sanheGroups,
    full: sanheGroups.filter((g) => g.status === 'full').map((g) => g.element),
    half: sanheGroups.filter((g) => g.status === 'half').map((g) => g.element),
    incomplete: sanheGroups.filter((g) => g.status === 'incomplete').map((g) => g.element),
    none: sanheGroups.filter((g) => g.status === 'none').map((g) => g.element),
  };

  // ------------------------------------------------------------------ 旬空 / 月破 / 日冲 / 动变
  const xunKong = meta.xunKong || [];
  const voidPrimary = primary.lines
    .map((line, i) => ({ line, ref: primaryRefs[i] }))
    .filter((x) => x.ref.is_void)
    .map((x) => Object.assign({}, x.ref, {
      basis: describeRef(x.ref) + '；支' + x.line.zhi + '落入旬空（' + (meta.xunName || '') + '空' + xunKong.join('、') + '）。',
    }));
  const voidChanged = changedRefs.filter((r) => r.is_void).map((r) => Object.assign({}, r, {
    basis: describeRef(r) + '；变出支' + r.zhi + '落入旬空（化空）。',
  }));
  const voidHidden = hiddenAll.filter((h) => h.is_void).map((h) => Object.assign({}, h));

  const monthBreakPrimary = primaryRefs.filter((r) => r.is_month_break).map((r) => Object.assign({}, r, {
    basis: describeRef(r) + '；支' + r.zhi + '被月建' + meta.monthBranch + '所冲（月破）。',
  }));
  const monthBreakChanged = changedRefs.filter((r) => r.is_month_break).map((r) => Object.assign({}, r, {
    basis: describeRef(r) + '；变出支' + r.zhi + '被月建' + meta.monthBranch + '所冲（化月破）。',
  }));
  const dayClashPrimary = primaryRefs.filter((r) => r.is_day_clash).map((r) => Object.assign({}, r, {
    basis: describeRef(r) + '；支' + r.zhi + '被日辰' + meta.dayBranch + '所冲（日冲，不等同暗动）。',
  }));
  const dayClashChanged = changedRefs.filter((r) => r.is_day_clash).map((r) => Object.assign({}, r, {
    basis: describeRef(r) + '；变出支' + r.zhi + '被日辰' + meta.dayBranch + '所冲（化出逢日冲）。',
  }));

  const changes = primary.lines
    .filter((line) => line.moving && line.change)
    .map((line) => {
      const ch = line.change;
      const changedRef = changedRefs.find((r) => r.position === line.position) || null;
      const huaKong = !!(ch.void || (changedRef && changedRef.is_void));
      const huaMonthBreak = !!(changedRef && changedRef.is_month_break);
      const relation = ch.relation || '';
      const flags = [];
      if (relation === 'huitouSheng') flags.push('回头生');
      if (relation === 'huitouKe') flags.push('回头克');
      if (relation === 'huaJin') flags.push('化进神');
      if (relation === 'huaTui') flags.push('化退神');
      if (relation === 'huaXie') flags.push('化泄');
      if (relation === 'huaHao') flags.push('化耗');
      if (relation === 'biHe') flags.push('化比和');
      if (huaKong) flags.push('化空');
      if (huaMonthBreak) flags.push('化月破');
      const basis = posName(line.position) + line.liuqin + line.ganzhi + line.wuxing + '动化'
        + ch.liuqin + ch.ganzhi + ch.wuxing + '，化变关系「' + (ch.relationLabel || '') + '」'
        + (huaKong ? '；变出支' + ch.zhi + '落入旬空（化空）' : '；变出支不空')
        + (huaMonthBreak ? '；变出支逢月破' : '') + '。';
      return {
        position: line.position,
        position_name: posName(line.position),
        from: { liuqin: line.liuqin, zhi: line.zhi, ganzhi: line.ganzhi, wuxing: line.wuxing },
        to: {
          liuqin: ch.liuqin, zhi: ch.zhi, ganzhi: ch.ganzhi, wuxing: ch.wuxing,
          is_void: huaKong, is_month_break: huaMonthBreak,
        },
        relation,
        relation_label: ch.relationLabel || '',
        flags,
        is_return_generate: relation === 'huitouSheng',
        is_return_control: relation === 'huitouKe',
        is_advance: relation === 'huaJin',
        is_retreat: relation === 'huaTui',
        is_hua_kong: ch.void === true || huaKong,
        is_hua_month_break: huaMonthBreak,
        basis,
      };
    });

  const voids = {
    xun_kong: xunKong.slice(),
    xun_name: meta.xunName || '',
    primary: voidPrimary,
    changed: voidChanged,
    hidden: voidHidden,
    has_any: voidPrimary.length + voidChanged.length + voidHidden.length > 0,
  };
  const monthBreak = { month_branch: meta.monthBranch || '', primary: monthBreakPrimary, changed: monthBreakChanged };
  const dayClash = { day_branch: meta.dayBranch || '', primary: dayClashPrimary, changed: dayClashChanged };

  const dynamics = {
    dark_move: darkMove,
    fan_yin: fanYin,
    fu_yin: fuYin,
    sanhe,
    voids,
    month_break: monthBreak,
    day_clash: dayClash,
    changes,
  };

  // ------------------------------------------------------------------ 卦象提示
  const lowerInfo = TRIGRAM_INFO[primary.lowerTrigram] || { name: primary.lowerTrigram, nature: '', element: '', image: '' };
  const upperInfo = TRIGRAM_INFO[primary.upperTrigram] || { name: primary.upperTrigram, nature: '', element: '', image: '' };
  const changedLower = changed ? (TRIGRAM_INFO[changed.lowerTrigram] || { name: changed.lowerTrigram, nature: '', element: '', image: '' }) : null;
  const changedUpper = changed ? (TRIGRAM_INFO[changed.upperTrigram] || { name: changed.upperTrigram, nature: '', element: '', image: '' }) : null;
  const relationFlags = primary.relations || {};
  const movingPositions = (primary.movingPositions || []).slice();
  const movingLinesHint = movingPositions.map((p) => {
    const line = primary.lines[p - 1];
    return {
      position: p,
      position_name: posName(p),
      yin_yang: line ? line.yinYang : '',
      liuqin: line ? line.liuqin : '',
      zhi: line ? line.zhi : '',
      hint: POSITION_HINTS[p] || '',
    };
  });
  const hexagramHint = {
    primary: {
      name: primary.name,
      upper: upperInfo,
      lower: lowerInfo,
      palace: primary.palace,
      palace_element: primary.palaceElement,
      stage: primary.stage,
      shi: primary.shi,
      ying: primary.ying,
      shi_position_name: posName(primary.shi),
      ying_position_name: posName(primary.ying),
      is_liu_chong: !!relationFlags.liuChong,
      is_liu_he: !!relationFlags.liuHe,
      moving_positions: movingPositions,
    },
    changed: changed ? {
      name: changed.name,
      upper: changedUpper,
      lower: changedLower,
      palace: changed.palace,
      palace_element: changed.palaceElement,
      stage: changed.stage,
    } : null,
    moving_lines: movingLinesHint,
    static_note: movingPositions.length === 0 ? '本卦六爻皆静，无动爻位置可提示。' : '',
    text_included: false,
    text_note: '本版不收录《周易》卦辞、爻辞原文：未取得可逐字核实的可靠文本来源，不做猜补或改写；仅提供卦名、上下卦八卦象意、宫位世应与动爻位置等确定信息提示。',
  };

  // ------------------------------------------------------------------ sections
  const sections = [];

  // 1 用神
  const useItems = [];
  if (q.is_fallback) {
    useItems.push(finish('问事分类：' + profile.defaultLabel + '（回退：' + (q.fallback_reason === 'empty' ? profile.fallbackLabels.empty : profile.fallbackLabels.unmatched) + '）。', HARD));
  } else {
    useItems.push(finish('问事分类：' + q.category_label + '；命中关键词：' + q.matched_keywords.join('、') + '。', HARD));
  }
  useItems.push(finish('取用规则：' + q.rule, HARD));
  useItems.push(finish('用神落点：取「' + q.liuqin + '」为用神，五行属' + useElement + '；以本卦' + primary.palace + '宫五行「' + primary.palaceElement + '」为「我」，' + LIUQIN_RELATION[q.liuqin] + '。' + q.liuqin + profile.roleMeaning[q.liuqin], HARD));
  useItems.push(finish('取用依据：' + q.basis, HARD));
  useItems.push(finish('不确定性与边界：' + q.uncertainty + ' 本区块只做用神定位，不判断事情成败。', SOFT));
  sections.push({ id: 'use-spirit', title: '用神取用（按问题动态）', kind: 'rule', items: useItems });

  // 2 原神 / 忌神 / 仇神 / 闲神
  const roleItems = [
    finish('角色口径：以用神五行「' + useElement + '」为中心——生用神者为原神，克用神者为忌神，克原神者为仇神，其余五行为闲神；只统计本卦六爻与变卦动爻化出之明爻，伏神另注、不计入明爻。', HARD),
  ];
  roles.forEach((role) => roleItems.push(finish(role.basis, HARD)));
  roleItems.push(finish('不确定性与边界：角色只按用神五行做生克归类，是机械标签，不对应现实中的具体人物、机构或事件，也不单独判断吉凶；明爻不现（缺）不等于该因素在现实中不存在，伏神是否可用需结合所问与流派另核。 本区块只做五行角色归类，不判断事情成败。', SOFT));
  sections.push({ id: 'spirit-relations', title: '原神 / 忌神 / 仇神 / 闲神', kind: 'rule', items: roleItems });

  // 3 候选
  const candidateItems = [
    finish('候选口径：只统计本卦六爻及变卦动爻化出之爻；变卦只取动爻所化（fromMoving），不重复统计静爻复制位，也不把伏神混入明爻候选。' + CANDIDATE_RANK_RULE, HARD),
  ];
  if (candidates.length === 0) {
    candidateItems.push(finish('用神不现：本卦六爻与变卦动爻化出中均无「' + q.liuqin + '」明爻；' + (hiddenUse.length ? '伏神中见「' + q.liuqin + '」，见下条伏神参考。' : '伏神记录中亦无「' + q.liuqin + '」。') + ' 用神不现只表示明爻缺口，不等于事情无望。', SOFT));
  } else if (candidates.length === 1) {
    candidateItems.push(finish('用神单现：共1处（本卦' + primaryCount + '处、变卦化出' + changedCount + '处）；首选为' + describeRef(candidates[0]) + '。', SOFT));
  } else {
    const first = candidates[0];
    const rest = candidates.slice(1).map((c) => describeRef(c) + '（第' + c.rank + '候选）').join('、');
    candidateItems.push(finish('用神多现：共' + candidates.length + '处（本卦' + primaryCount + '处、变卦化出' + changedCount + '处）；按本版排序规则首选' + describeRef(first) + '（' + first.basis + '）；备选：' + rest + '。', SOFT));
  }
  candidates.forEach((c) => {
    const label = c.rank_label + '（第' + c.rank + '候选）';
    candidateItems.push(finish(label + '：' + c.source_label + c.position_name + c.liuqin + c.ganzhi + c.wuxing + '，' + c.moving_label + shiYingText(c) + '；' + flagsText(c) + '。排序依据：' + c.basis + '。' + c.note, SOFT));
  });
  if (hiddenUse.length) {
    hiddenUse.forEach((h) => {
      candidateItems.push(finish('伏神参考：' + hiddenDesc(h) + '；' + h.basis + '。伏神只作伏藏参考，不单独参与明爻排序；伏神能否引出需结合所问与用神旺衰另核。', SOFT));
    });
  } else if (candidates.length === 0) {
    candidateItems.push(finish('伏神参考：本卦伏神记录中未见「' + q.liuqin + '」。', SOFT));
  }
  sections.push({ id: 'use-spirit-candidates', title: '用神多现与候选取舍', kind: 'interpretive', items: candidateItems });

  // 4 暗动
  const darkItems = [
    finish('暗动口径：' + darkMove.rule + ' 暗动属传统取动意向的规则提示，不等于现实事件已发生。', SOFT),
  ];
  darkCandidates.forEach((d) => darkItems.push(finish('暗动：' + describeRef(d) + '；月令' + d.month_state + '、' + d.day_relation + '，被日辰' + meta.dayBranch + '所冲；' + d.basis, SOFT)));
  darkNot.forEach((d) => darkItems.push(finish('日冲不取暗动：' + describeRef(d) + '；' + d.basis + ' 该爻仍列入日冲清单，不因不取暗动而抹去日冲信息。', SOFT)));
  if (!darkCandidates.length && !darkNot.length) {
    darkItems.push(finish('本盘无静爻被日辰所冲，故不列暗动。', SOFT));
  } else if (!darkCandidates.length) {
    darkItems.push(finish('本盘没有满足「旺相、非月破、不旬空之静爻逢日冲」的暗动命中；上面已列日冲但不取暗动之爻。', SOFT));
  }
  sections.push({ id: 'dark-move', title: '暗动（旺相静爻逢日冲）', kind: 'interpretive', items: darkItems });

  // 5 反吟 / 伏吟
  const fanParts = [];
  if (fanYin.line.length) {
    fanParts.push('爻反吟：' + fanYin.line.map((x) => x.description + '（' + x.from.zhi + '↔' + x.to.zhi + '六冲）').join('；'));
  }
  if (fanYin.hexagram.matched) {
    fanParts.push('卦反吟：本卦「' + fanYin.hexagram.primary_name + '」六位地支（' + fanYin.hexagram.primary_branches.join('、') + '）与变卦「' + fanYin.hexagram.changed_name + '」（' + fanYin.hexagram.changed_branches.join('、') + '）逐位六冲');
  }
  const fanText = fanParts.length ? fanParts.join('；') + '。' : '本盘未见爻反吟，也未见卦反吟。';
  const fuParts = [];
  if (fuYin.line.length) {
    fuParts.push('爻伏吟：' + fuYin.line.map((x) => x.description + '（' + x.from.zhi + '↔' + x.to.zhi + '同支）').join('；'));
  }
  if (fuYin.hexagram.matched) {
    fuParts.push('卦伏吟：本卦「' + fuYin.hexagram.primary_name + '」六位地支（' + fuYin.hexagram.primary_branches.join('、') + '）与变卦「' + fuYin.hexagram.changed_name + '」（' + fuYin.hexagram.changed_branches.join('、') + '）逐位相同');
  }
  const fuText = fuParts.length ? fuParts.join('；') + '。' : '本盘未见爻伏吟，也未见卦伏吟。';
  const fanFuItems = [
    finish('反吟口径：' + fanYin.rule, SOFT),
    finish('伏吟口径：' + fuYin.rule, SOFT),
    finish('反吟：' + fanText, SOFT),
    finish('伏吟：' + fuText, SOFT),
  ];
  sections.push({ id: 'fan-fu-yin', title: '反吟 / 伏吟（提示性口径）', kind: 'interpretive', items: fanFuItems });

  // 6 三合
  const sanheItems = [finish(sanhe.rule, SOFT)];
  sanheGroups.forEach((g) => {
    const presentDesc = g.present.length
      ? g.present.map(describeRefState).join('；')
      : '本卦六爻与变卦动爻化出中均未见' + g.branches.join('、');
    const missingDesc = g.missing_branches.length ? '缺支：' + g.missing_branches.join('、') + '。' : '三支齐全。';
    sanheItems.push(finish(g.name + '（' + g.branches.join('') + '，中神' + g.center + '）：' + g.status_label + '。现支：' + presentDesc + '。' + missingDesc + (g.day_month_hint ? g.day_month_hint : ''), SOFT));
  });
  sections.push({ id: 'sanhe', title: '三合成局 / 半合 / 缺支', kind: 'interpretive', items: sanheItems });

  // 7 月破 / 旬空 / 日冲 / 回头生克与化进退化空
  const vcItems = [
    finish('统计口径：旬空、月破、日冲按本卦六爻全部（含动爻、静爻）列出，变卦只列动爻化出之支；化空、回头生克、化进退化空取自变爻关系字段。本盘' + (meta.xunName || '') + '，空支为' + (xunKong.length ? xunKong.join('、') : '无') + '。', HARD),
  ];
  const voidParts = [];
  voidParts.push('本卦旬空：' + (voidPrimary.length ? voidPrimary.map((v) => describeRef(v)).join('；') : '无'));
  voidParts.push('变卦动爻化出旬空（化空）：' + (voidChanged.length ? voidChanged.map((v) => describeRef(v)).join('；') : '无'));
  voidParts.push('伏神旬空：' + (voidHidden.length ? voidHidden.map((v) => hiddenDesc(v)).join('；') : '无'));
  vcItems.push(finish('旬空：' + voidParts.join('；') + '。旬空只表示空亡状态，出空/逢冲/填实如何论需结合所问与流派，本版不据此单独断成败。', HARD));
  const mbParts = [];
  mbParts.push('本卦：' + (monthBreakPrimary.length ? monthBreakPrimary.map((v) => describeRef(v)).join('；') : '无'));
  mbParts.push('变卦动爻化出：' + (monthBreakChanged.length ? monthBreakChanged.map((v) => describeRef(v)).join('；') : '无'));
  vcItems.push(finish('月破（月建' + meta.monthBranch + '所冲）：' + mbParts.join('；') + '。' + (monthBreakPrimary.length + monthBreakChanged.length === 0 ? '本盘未见月破之爻。' : '月破之爻力量受冲减，是否可用需结合动静与日月另核。'), HARD));
  const dcParts = [];
  dcParts.push('本卦：' + (dayClashPrimary.length ? dayClashPrimary.map((v) => describeRef(v)).join('；') : '无'));
  dcParts.push('变卦动爻化出：' + (dayClashChanged.length ? dayClashChanged.map((v) => describeRef(v)).join('；') : '无'));
  vcItems.push(finish('日冲（日辰' + meta.dayBranch + '所冲，含动爻与静爻；暗动另见专节）：' + dcParts.join('；') + '。' + (dayClashPrimary.length + dayClashChanged.length === 0 ? '本盘未见日冲之爻。' : '日冲只表示当日地支相冲，不直接等同于吉凶或暗动。'), HARD));
  if (!changes.length) {
    vcItems.push(finish('动变关系：本卦无动爻（六爻皆静），无回头生克、化进退化空可列。', HARD));
  } else {
    changes.forEach((c) => vcItems.push(finish('动变关系：' + c.basis + '本版标注：' + (c.flags.length ? c.flags.join('、') : '无特殊关系') + '。', HARD)));
  }
  sections.push({ id: 'voids-and-changes', title: '月破 / 旬空 / 日冲 / 回头生克与化进退化空', kind: 'rule', items: vcItems });

  // 8 卦象
  const hexItems = [];
  const primaryRelWords = [];
  if (hexagramHint.primary.is_liu_he) primaryRelWords.push('六合卦');
  if (hexagramHint.primary.is_liu_chong) primaryRelWords.push('六冲卦');
  hexItems.push(finish('本卦「' + primary.name + '」：上卦' + upperInfo.name + '（' + upperInfo.nature + '，象意' + upperInfo.image + '），下卦' + lowerInfo.name + '（' + lowerInfo.nature + '，象意' + lowerInfo.image + '）；属' + primary.palace + '宫' + primary.palaceElement + '，' + primary.stage + '卦，世在' + posName(primary.shi) + '、应在' + posName(primary.ying) + (primaryRelWords.length ? '，为' + primaryRelWords.join('、') : '') + '。', SOFT));
  if (changed) {
    hexItems.push(finish('变卦「' + changed.name + '」：上卦' + changedUpper.name + '（' + changedUpper.nature + '，象意' + changedUpper.image + '），下卦' + changedLower.name + '（' + changedLower.nature + '，象意' + changedLower.image + '）；属' + changed.palace + '宫' + changed.palaceElement + '，' + changed.stage + '卦。变卦只作动爻变化后的参考。', SOFT));
  } else {
    hexItems.push(finish('变卦：本卦六爻皆静，无变卦。', SOFT));
  }
  if (movingLinesHint.length) {
    hexItems.push(finish('动爻位置提示：' + movingLinesHint.map((m) => m.position_name + '（' + m.liuqin + m.zhi + '）—' + m.hint).join(' '), SOFT));
  } else {
    hexItems.push(finish('动爻位置提示：本卦六爻皆静，无动爻位置可提示。', SOFT));
  }
  hexItems.push(finish('卦辞/爻辞：' + hexagramHint.text_note + ' 上述象意是八卦自然取象的通说提示，不是卦辞、爻辞或逐爻断语。', BOUNDARY));
  sections.push({ id: 'hexagram-image', title: '卦象提示（不含卦爻辞原文）', kind: 'interpretive', items: hexItems });

  // 9 应期候选（仅地支触发条件）
  sections.push(buildTimingSection(timing));

  // 9 边界
  const limitsItems = [
    finish('起卦信息：本模块只按已给定的爻值或掷币结果与时间排盘，不评估起卦过程、信息真实性或诚心；排盘无误不等于推断成立。', BOUNDARY),
    finish('用神取法：' + profile.boundary.useSpirit, BOUNDARY),
    finish('旺衰、暗动、反吟伏吟、三合成局等均为固定口径下的机械推导；真实断卦需结合日月、动变、空破、先后天与具体事项综合取舍，本模块不做吉凶定论。', BOUNDARY),
    finish('卦爻辞：本版不收录《周易》卦辞、爻辞原文，亦不猜补或改写；如需原文请以可靠校勘本为准。', BOUNDARY),
    finish(profile.boundary.output, BOUNDARY),
  ];
  sections.push({ id: 'limits', title: '确定性与边界说明', kind: 'boundary', items: limitsItems });

  // ------------------------------------------------------------------ highlights
  const highlights = [];
  if (q.is_fallback) {
    highlights.push('用神回退：' + q.fallback_text + '；回退只表示缺少可用问事信息或关键词未命中，不表示现实结果。' + HL);
  } else {
    highlights.push('用神：' + q.category_label + ' → ' + q.liuqin + '（' + useElement + '）；依据：' + q.basis + HL);
  }
  if (candidates.length === 0) {
    highlights.push('用神不现：明爻中无' + q.liuqin + (hiddenUse.length ? '，伏神见' + hiddenUse.map((h) => h.position_name + h.ganzhi + h.wuxing + '（' + h.relation_label + '）').join('、') + '，伏藏未透' : '，伏神中亦无') + '；需结合所问谨慎核对。' + HL);
  } else if (candidates.length === 1) {
    highlights.push('用神单现：' + describeRef(candidates[0]) + '；排序依据：' + candidates[0].basis + '。' + HL);
  } else {
    highlights.push('用神多现：共' + candidates.length + '处（本卦' + primaryCount + '、变卦化出' + changedCount + '）；首选' + describeRef(candidates[0]) + '；备选' + candidates.slice(1).map((c) => describeRef(c)).join('、') + '。' + HL);
  }
  highlights.push('角色分布：' + roles.map((r) => r.label + '（' + r.element + '）' + r.status_label + '共' + r.count + '处').join('；') + '。' + HL);
  if (darkCandidates.length) {
    highlights.push('暗动：' + darkCandidates.map((d) => describeRef(d)).join('、') + '（旺相静爻逢日冲，仅作动意提示）。' + HL);
  } else if (darkNot.length) {
    highlights.push('日冲不取暗动：' + darkNot.map((d) => describeRef(d) + '（' + d.reasons.join('、') + '）').join('、') + '。' + HL);
  }
  const fanFuBits = [];
  if (fanYin.matched) fanFuBits.push('反吟（' + (fanYin.hexagram.matched ? '卦反吟' : '爻反吟') + (fanYin.line.length && fanYin.hexagram.matched ? '兼爻反吟' : '') + '）');
  if (fuYin.matched) fanFuBits.push('伏吟（' + (fuYin.hexagram.matched ? '卦伏吟' : '爻伏吟') + (fuYin.line.length && fuYin.hexagram.matched ? '兼爻伏吟' : '') + '）');
  if (fanFuBits.length) highlights.push('反吟/伏吟：' + fanFuBits.join('、') + '，详见专节。' + HL);
  const sanheBits = [];
  if (sanhe.full.length) sanheBits.push('成局：' + sanhe.full.map((e) => e + '局').join('、'));
  if (sanhe.half.length) sanheBits.push('半合：' + sanhe.half.map((e) => e + '局').join('、'));
  if (sanhe.incomplete.length) sanheBits.push('缺支未成局：' + sanhe.incomplete.map((e) => e + '局').join('、'));
  if (sanhe.none.length) sanheBits.push('三支皆缺：' + sanhe.none.map((e) => e + '局').join('、'));
  highlights.push('三合成局：' + sanheBits.join('；') + '。' + HL);
  const voidBits = [];
  if (voidPrimary.length) voidBits.push('本卦旬空' + voidPrimary.map((v) => v.position_name + v.liuqin + v.zhi).join('、'));
  if (voidChanged.length) voidBits.push('化空' + voidChanged.map((v) => v.position_name + v.zhi).join('、'));
  if (voidHidden.length) voidBits.push('伏神旬空' + voidHidden.map((h) => h.position_name + h.zhi).join('、'));
  if (voidBits.length) highlights.push('旬空：' + voidBits.join('；') + '。' + HL);
  if (monthBreakPrimary.length || monthBreakChanged.length) {
    highlights.push('月破：' + monthBreakPrimary.concat(monthBreakChanged).map((v) => v.position_name + v.liuqin + v.zhi).join('、') + '（被月建所冲）。' + HL);
  }
  if (dayClashPrimary.length || dayClashChanged.length) {
    highlights.push('日冲：' + dayClashPrimary.concat(dayClashChanged).map((v) => v.position_name + v.liuqin + v.zhi).join('、') + '（含动爻/静爻，暗动另判）。' + HL);
  }
  const notable = changes.filter((c) => c.flags.length);
  if (notable.length) {
    highlights.push('动变：' + notable.map((c) => c.position_name + c.from.liuqin + c.from.zhi + '化' + c.to.liuqin + c.to.zhi + '（' + (c.flags.length ? c.flags.join('、') : '无特殊关系') + '）').join('；') + '。' + HL);
  }
  if (timing.candidates.length) {
    const byTrigger = [];
    timing.candidates.forEach((c) => {
      let hit = byTrigger.find((x) => x.zhi === c.trigger_zhi);
      if (!hit) {
        hit = { zhi: c.trigger_zhi, labels: [] };
        byTrigger.push(hit);
      }
      if (!hit.labels.includes(c.mechanism_label)) hit.labels.push(c.mechanism_label);
    });
    highlights.push('应期候选（仅触发条件，非日期）：' + byTrigger.map((x) => x.zhi + '（' + x.labels.join('、') + '）').join('、') + '；只列地支触发条件，不换算日期，不保证应验。' + HL);
  } else {
    highlights.push('应期候选：' + (timing.no_candidates_reason || '本次不列应期候选') + '。' + HL);
  }

  // ------------------------------------------------------------------ notes
  const notes = [
    '确定性：本专业区块由本地规则引擎按固定口径机械推导，不含随机成分，不使用问题原文生成断语；所有结论均为传统文化提示，非命结论。',
    '用神取用：只看问题关键词与固定优先级，不回显、不改写问题原文；同一问题命中多类时按固定优先级取第一类为主用神，其余命中类别仅作对照。',
    '变卦范围：只统计动爻化出之爻（fromMoving）；变卦静位复制支不计入用神候选、原神/忌神/仇神/闲神、旬空/月破/日冲或动变关系；三合另按本卦六爻与变卦动爻化出支合并核算。',
    '排序限制：候选顺序只反映本版固定规则下的取舍优先级，不代表现实结果的确定先后，也不表示备选爻无效。',
    '经典文本：本版不收录《周易》卦辞、爻辞原文，不猜补、不改写；只提供卦名、上下卦八卦象意、宫位世应与动爻位置等确定信息提示。',
  ];
  if (q.is_fallback) {
    notes.push('回退提示：' + q.fallback_text + '；回退命中的用神契合度需自行核对，不等于所问事项的真实焦点。');
  }
  notes.push('应期候选：只对用神明爻与用神伏神列出地支触发条件候选，不是日期预测、不换算公历日期、不保证应验；暗动不列入该候选规则，变卦化出爻不单独按动爻计。'
    + (timing.no_candidates_reason ? '本盘：' + timing.no_candidates_reason + '。' : ''));

  const disclaimer = profile.boundary.disclaimer;

  return {
    version: PROFESSIONAL_VERSION,
    title: PROFESSIONAL_TITLE,
    school: PROFESSIONAL_SCHOOL,
    sections,
    highlights,
    notes,
    disclaimer,
    useSpirit: {
      question_status: q.question_status,
      is_fallback: q.is_fallback,
      fallback_reason: q.fallback_reason,
      category: q.category,
      category_label: q.category_label,
      matched_keywords: q.matched_keywords.slice(),
      matched_categories: q.matched_categories.map((c) => ({
        id: c.id, label: c.label, liuqin: c.liuqin, matched_keywords: c.matched_keywords.slice(),
      })),
      liuqin: q.liuqin,
      element: useElement,
      relation_to_palace: LIUQIN_RELATION[q.liuqin],
      meaning: profile.roleMeaning[q.liuqin],
      rule: q.rule,
      basis: q.basis,
      uncertainty: q.uncertainty,
      occurrence: {
        primary_count: primaryCount,
        changed_count: changedCount,
        count: candidates.length,
        status: candidateStatus,
      },
      hidden: hiddenUse,
    },
    spiritRelations: {
      rule: '生用神者为原神，克用神者为忌神，克原神者为仇神，其余五行为闲神；只统计本卦六爻与变卦动爻化出之明爻，伏神另注不计入。',
      use: { liuqin: q.liuqin, element: useElement },
      roles,
    },
    candidates,
    dynamics,
    hexagramHint,
    timing,
  };
}

function professionalMeta(options) {
  const profile = resolveQuestionProfile(options);
  return {
    schema_version: PROFESSIONAL_SCHEMA_VERSION,
    rules_version: PROFESSIONAL_VERSION,
    module: 'oracle_liuyao.js + liuyao_professional.js',
    deterministic: true,
    question_dependent: true,
    question_echoed: false,
    default_output: true,
    question_profile: profile.name,
    category_priority: profile.categories.map((c) => ({ id: c.id, label: c.label, liuqin: c.liuqin })),
    rule_summary: {
      use_spirit: profile.metaUseSpirit,
      spirit_roles: '原神=生用神，忌神=克用神，仇神=克原神，闲神=其余五行；只计本卦六爻+变卦动爻化出。',
      changed_scope: '变卦只统计动爻化出（fromMoving），不重复统计静爻复制位。',
      candidate_ranking: CANDIDATE_RANK_RULE,
      dark_move: '只取本卦静爻、非月破、不旬空、月令旺/相且逢日冲；其余日冲不轻断暗动。',
      fan_fu_yin: '爻反吟=本支与变支六冲，爻伏吟=变支同支；卦反吟=六位全冲，卦伏吟=六位全同；均仅提示。',
      sanhe: '本卦六爻+变卦动爻化出支；三支齐成局，两支含中神半合，缺支或无中神未成局；月日缺失支仅提示、不补局。',
      classic_text: '不收录卦辞/爻辞原文，仅卦名、八卦象意、宫位世应与动爻位置提示。',
      timing_candidates: '应期候选只对用神明爻与用神伏神，按旬空/月破/本卦明动/伏神伏藏四类固定规则列地支触发条件候选；六合取地支六合，出月取冲月建；暗动不列入，变卦化出爻不单独按动爻计；只列地支、不换算日期、不保证应验；泛问或未命中明确事类时不列。',
      boundaries: '每个结论标注确定性与非命结论；不输出分数、概率、保证性判断或录用承诺。',
    },
  };
}

module.exports = {
  buildProfessional,
  professionalMeta,
  PROFESSIONAL_VERSION,
  PROFESSIONAL_SCHEMA_VERSION,
  PROFESSIONAL_TITLE,
  PROFESSIONAL_SCHOOL,
  QUESTION_CATEGORIES,
  GENERAL_QUESTION_CATEGORIES,
  QUESTION_PROFILES,
  resolveQuestionProfile,
  classifyQuestion,
  DARK_MOVE_MONTH_STATES,
  SANHE_GROUPS,
  LIU_HE,
  TIMING_MECHANISMS,
  buildTimingCandidates,
  timingCandidatesForRef,
  timingCandidatesForHidden,
  buildTimingSection,
};
